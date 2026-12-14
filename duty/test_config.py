import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from config import Config, ConfigError, load_env_file  # noqa: E402

BASE = {
    "SUPPORT_URL": "https://support.example.com",
    "SUPPORT_EXECUTOR_TOKEN": "tok",
    "RO_DSN": "postgresql://ro@replica/db",
    "ANTHROPIC_API_KEY": "key",
    "KEZEKSHI_REPO": "/srv/kezekshi",
    "KEZEKSHI_CASES_DIR": "/var/kezekshi/cases",
    "KEZEKSHI_FIXES_DIR": "/var/kezekshi/fixes",
    "KEZEKSHI_JOURNAL": "/var/kezekshi/journal.sqlite",
}


def write_env(case: unittest.TestCase, text: str, mode: int = 0o600) -> Path:
    d = tempfile.TemporaryDirectory()
    case.addCleanup(d.cleanup)
    p = Path(d.name) / "executor.env"
    p.write_text(text, encoding="utf-8")
    p.chmod(mode)
    return p


class ConfigTest(unittest.TestCase):
    def test_fixes_switch(self):
        self.assertTrue(Config.from_env(BASE).fixes_enabled)
        self.assertTrue(Config.from_env(dict(BASE, KEZEKSHI_FIXES="on")).fixes_enabled)
        self.assertFalse(Config.from_env(dict(BASE, KEZEKSHI_FIXES="OFF")).fixes_enabled)
        with self.assertRaises(ConfigError):
            Config.from_env(dict(BASE, KEZEKSHI_FIXES="no"))

    def test_missing_var_named(self):
        env = {k: v for k, v in BASE.items() if k != "RO_DSN"}
        with self.assertRaises(ConfigError) as cm:
            Config.from_env(env)
        self.assertIn("RO_DSN", str(cm.exception))

    def test_wide_permissions_rejected(self):
        p = write_env(self, "A=1\n", 0o644)
        with self.assertRaises(ConfigError):
            load_env_file(p)

    def test_comments_and_blank_lines(self):
        p = write_env(self, "# коммент\n\nA=1\n  B = x=y \nC=\"q\"\n")
        self.assertEqual(load_env_file(p), {"A": "1", "B": "x=y", "C": "q"})

    def test_defaults_alert_thresholds(self):
        cfg = Config.from_env(BASE)
        self.assertEqual(cfg.day_alert_usd, 5.0)
        self.assertEqual(cfg.month_alert_usd, 150.0)

    def test_agent_home_default_and_override(self):
        self.assertEqual(Config.from_env(BASE).agent_home, Path("/var/lib/kezekshi/agent-home"))
        cfg = Config.from_env(dict(BASE, KEZEKSHI_AGENT_HOME="/tmp/h"))
        self.assertEqual(cfg.agent_home, Path("/tmp/h"))

    def test_optional_and_mapping(self):
        env = dict(BASE, KEZEKSHI_MIRRORS="/a:/b", LOGS_SERVICE_URL="u",
                   LOGS_SERVICE_TOKEN="t", ES_URL="http://es:9200", ES_AUTH="Basic x",
                   SENTRY_TOKEN="s", DAY_ALERT_USD="7")
        cfg = Config.from_env(env)
        self.assertEqual(cfg.mirrors, [Path("/a"), Path("/b")])
        self.assertEqual(cfg.logs_env, {"LOGS_SERVICE_URL": "u", "LOGS_SERVICE_TOKEN": "t",
                                        "ES_URL": "http://es:9200", "ES_AUTH": "Basic x"})
        self.assertEqual(cfg.sentry_token, "s")
        self.assertEqual(cfg.day_alert_usd, 7.0)
        self.assertEqual(cfg.support_token, "tok")
        self.assertEqual(cfg.repo_root, Path("/srv/kezekshi"))

    def test_optional_absent(self):
        cfg = Config.from_env(BASE)
        self.assertEqual(cfg.mirrors, [])
        self.assertEqual(cfg.logs_env, {})
        self.assertIsNone(cfg.sentry_token)

    def test_bad_number(self):
        for bad in ("много", "nan", "inf", "-inf", "0", "-5"):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                Config.from_env(dict(BASE, DAY_ALERT_USD=bad))

    def test_repr_hides_secrets(self):
        secrets = {
            "SUPPORT_EXECUTOR_TOKEN": "sup-secret-1",
            "RO_DSN": "postgresql://u:dsn-secret-2@h/db",
            "ANTHROPIC_API_KEY": "ant-secret-3",
            "SENTRY_TOKEN": "sentry-secret-4",
            "LOGS_SERVICE_TOKEN": "logs-secret-5",
        }
        env = dict(BASE, LOGS_SERVICE_URL="u", **secrets)
        text = repr(Config.from_env(env))
        for value in secrets.values():
            self.assertNotIn(value, text)
        self.assertIn("support_url", text)

    def test_from_file(self):
        text = "".join(f"{k}={v}\n" for k, v in BASE.items())
        cfg = Config.from_file(write_env(self, text))
        self.assertEqual(cfg.ro_dsn, BASE["RO_DSN"])


if __name__ == "__main__":
    unittest.main()
