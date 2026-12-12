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


def write_env(text: str, mode: int = 0o600) -> Path:
    d = tempfile.mkdtemp()
    p = Path(d) / "executor.env"
    p.write_text(text, encoding="utf-8")
    p.chmod(mode)
    return p


class ConfigTest(unittest.TestCase):
    def test_missing_var_named(self):
        env = {k: v for k, v in BASE.items() if k != "RO_DSN"}
        with self.assertRaises(ConfigError) as cm:
            Config.from_env(env)
        self.assertIn("RO_DSN", str(cm.exception))

    def test_wide_permissions_rejected(self):
        p = write_env("A=1\n", 0o644)
        with self.assertRaises(ConfigError):
            load_env_file(p)

    def test_comments_and_blank_lines(self):
        p = write_env("# коммент\n\nA=1\n  B = x=y \nC=\"q\"\n")
        self.assertEqual(load_env_file(p), {"A": "1", "B": "x=y", "C": "q"})

    def test_defaults_alert_thresholds(self):
        cfg = Config.from_env(BASE)
        self.assertEqual(cfg.day_alert_usd, 5.0)
        self.assertEqual(cfg.month_alert_usd, 150.0)

    def test_optional_and_mapping(self):
        env = dict(BASE, KEZEKSHI_MIRRORS="/a:/b", LOGS_SERVICE_URL="u",
                   LOGS_SERVICE_TOKEN="t", SENTRY_TOKEN="s", DAY_ALERT_USD="7")
        cfg = Config.from_env(env)
        self.assertEqual(cfg.mirrors, [Path("/a"), Path("/b")])
        self.assertEqual(cfg.logs_env, {"LOGS_SERVICE_URL": "u", "LOGS_SERVICE_TOKEN": "t"})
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
        with self.assertRaises(ConfigError):
            Config.from_env(dict(BASE, DAY_ALERT_USD="много"))

    def test_from_file(self):
        text = "".join(f"{k}={v}\n" for k, v in BASE.items())
        cfg = Config.from_file(write_env(text))
        self.assertEqual(cfg.ro_dsn, BASE["RO_DSN"])


if __name__ == "__main__":
    unittest.main()
