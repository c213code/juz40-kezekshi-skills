"""Тесты извлечения пар «вопрос → ответ владельца» на синтетическом экспорте."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pairs

OWNER = "user100"
SCRIPT = Path(pairs.__file__).resolve()


def msg(mid, date, from_id, text="", reply=None, **extra):
    m = {"id": mid, "type": "message", "date": date, "from": "Имя",
         "from_id": from_id, "text": text}
    if reply is not None:
        m["reply_to_message_id"] = reply
    m.update(extra)
    return m


def export(messages):
    return {"name": "Чат Тест", "type": "private_group", "id": 1, "messages": messages}


class ExtractPairsTest(unittest.TestCase):
    def test_reply_to_other_makes_pair(self):
        e = export([
            msg(1, "2026-10-01T10:00:00", "user200", "Не работает вход? a@example.com"),
            msg(2, "2026-10-01T10:05:00", OWNER, "Проверил, всё ок", reply=1),
        ])
        res = pairs.extract_pairs(e, OWNER, "2026-09-01")
        self.assertEqual(len(res), 1)
        p = res[0]
        self.assertEqual(p.chat, "Чат Тест")
        self.assertEqual(p.question_id, 1)
        self.assertEqual(p.question, "Не работает вход? a@example.com")
        self.assertEqual(p.question_at, "2026-10-01T10:00:00")
        self.assertFalse(p.has_photo)
        self.assertEqual(p.answer, "Проверил, всё ок")
        self.assertEqual(p.answer_at, "2026-10-01T10:05:00")

    def test_owner_replies_to_self_no_pair(self):
        e = export([
            msg(1, "2026-10-01T10:00:00", OWNER, "Заметка"),
            msg(2, "2026-10-01T10:05:00", OWNER, "Дополнение", reply=1),
        ])
        self.assertEqual(pairs.extract_pairs(e, OWNER, "2026-09-01"), [])

    def test_answer_without_text_no_pair(self):
        e = export([
            msg(1, "2026-10-01T10:00:00", "user200", "Вопрос"),
            msg(2, "2026-10-01T10:05:00", OWNER, "", reply=1),
            msg(3, "2026-10-01T10:06:00", OWNER, [], reply=1),
            msg(4, "2026-10-01T10:07:00", OWNER, "   ", reply=1),
        ])
        self.assertEqual(pairs.extract_pairs(e, OWNER, "2026-09-01"), [])

    def test_photo_question_without_text(self):
        e = export([
            msg(1, "2026-10-01T10:00:00", "user200", "", photo="photos/a.jpg"),
            msg(2, "2026-10-01T10:05:00", OWNER, "Вижу, исправим", reply=1),
        ])
        res = pairs.extract_pairs(e, OWNER, "2026-09-01")
        self.assertEqual(len(res), 1)
        self.assertTrue(res[0].has_photo)
        self.assertEqual(res[0].question, "")

    def test_media_type_photo_counts(self):
        e = export([
            msg(1, "2026-10-01T10:00:00", "user200", "Смотри", media_type="photo"),
            msg(2, "2026-10-01T10:05:00", OWNER, "Ок", reply=1),
        ])
        res = pairs.extract_pairs(e, OWNER, "2026-09-01")
        self.assertTrue(res[0].has_photo)
        self.assertEqual(res[0].question, "Смотри")

    def test_non_photo_media_without_text_skipped(self):
        # вопрос без текста и без фото (стикер и т.п.) ничего не даёт
        e = export([
            msg(1, "2026-10-01T10:00:00", "user200", "", media_type="sticker"),
            msg(2, "2026-10-01T10:05:00", OWNER, "Ок", reply=1),
        ])
        self.assertEqual(pairs.extract_pairs(e, OWNER, "2026-09-01"), [])

    def test_entities_text_joined(self):
        e = export([
            msg(1, "2026-10-01T10:00:00", "user200",
                ["Смотри ", {"type": "link", "text": "https://example.com"}, " тут"]),
            msg(2, "2026-10-01T10:05:00", OWNER,
                [{"type": "bold", "text": "Готово"}, ", ", "проверь"], reply=1),
        ])
        p = pairs.extract_pairs(e, OWNER, "2026-09-01")[0]
        self.assertEqual(p.question, "Смотри https://example.com тут")
        self.assertEqual(p.answer, "Готово, проверь")

    def test_reply_target_missing_no_pair(self):
        e = export([msg(2, "2026-10-01T10:05:00", OWNER, "Ответ", reply=999)])
        self.assertEqual(pairs.extract_pairs(e, OWNER, "2026-09-01"), [])

    def test_since_filters_both_dates(self):
        e = export([
            msg(1, "2026-08-31T23:00:00", "user200", "Старый вопрос"),
            msg(2, "2026-09-01T09:00:00", OWNER, "Ответ на старый", reply=1),
            msg(3, "2026-09-01T10:00:00", "user200", "Новый вопрос"),
            msg(4, "2026-09-01T10:05:00", OWNER, "Ответ на новый", reply=3),
            msg(5, "2026-08-01T10:00:00", "user200", "Q"),
            msg(6, "2026-08-01T10:05:00", OWNER, "A", reply=5),
        ])
        res = pairs.extract_pairs(e, OWNER, "2026-09-01")
        self.assertEqual([p.question_id for p in res], [3])

    def test_service_and_channel_messages(self):
        e = export([
            {"id": 1, "type": "service", "date": "2026-10-01T10:00:00",
             "actor": "x", "action": "join_group"},
            msg(2, "2026-10-01T10:01:00", "channel300", "Пост канала"),
            msg(3, "2026-10-01T10:05:00", OWNER, "Ответ", reply=2),
        ])
        res = pairs.extract_pairs(e, OWNER, "2026-09-01")
        self.assertEqual(len(res), 1)


class CliTest(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args],
                              capture_output=True, text=True)

    def write_export(self, d):
        path = Path(d) / "result.json"
        path.write_text(json.dumps(export([
            msg(1, "2026-10-01T10:00:00", "user200", "Вопрос"),
            msg(2, "2026-10-01T10:05:00", OWNER, "Ответ", reply=1),
        ]), ensure_ascii=False), encoding="utf-8")
        return path

    def test_out_inside_repo_exit_2(self):
        repo = SCRIPT.parent.parent.parent
        with tempfile.TemporaryDirectory() as d:
            src = self.write_export(d)
            out = repo / "tools" / "tg_export" / "_should_not_exist.jsonl"
            r = self.run_cli(str(src), "--owner-id", "100",
                             "--since", "2026-09-01", "--out", str(out))
            self.assertEqual(r.returncode, 2)
            self.assertIn("репозитор", r.stderr)
            self.assertFalse(out.exists())

    def test_out_symlink_into_repo_exit_2(self):
        repo = SCRIPT.parent.parent.parent
        with tempfile.TemporaryDirectory() as d:
            src = self.write_export(d)
            link = Path(d) / "link"
            os.symlink(repo, link)
            r = self.run_cli(str(src), "--owner-id", "100", "--since", "2026-09-01",
                             "--out", str(link / "x.jsonl"))
            self.assertEqual(r.returncode, 2)

    def test_out_inside_other_repo_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            src = self.write_export(d)
            other = Path(d) / "other-repo"
            (other / ".git").mkdir(parents=True)
            out = other / "sub" / "pairs.jsonl"
            r = self.run_cli(str(src), "--owner-id", "100", "--since", "2026-09-01", "--out", str(out))
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertIn("репозитор", r.stderr)
            self.assertFalse(out.exists())

    def test_out_inside_worktree_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            src = self.write_export(d)
            wt = Path(d) / "worktree"
            wt.mkdir()
            (wt / ".git").write_text("gitdir: /somewhere/.git/worktrees/x\n", encoding="utf-8")
            out = wt / "pairs.jsonl"
            r = self.run_cli(str(src), "--owner-id", "100", "--since", "2026-09-01", "--out", str(out))
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertFalse(out.exists())

    def test_out_inside_repo_without_git_binary_exit_2(self):
        repo = SCRIPT.parent.parent.parent
        with tempfile.TemporaryDirectory() as d:
            src = self.write_export(d)
            out = repo / "tools" / "tg_export" / "_should_not_exist_nogit.jsonl"
            env = dict(os.environ, PATH=d)  # git не найти
            r = subprocess.run([sys.executable, str(SCRIPT), str(src), "--owner-id", "100",
                                "--since", "2026-09-01", "--out", str(out)],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertFalse(out.exists())

    def test_out_outside_repo_writes_jsonl(self):
        with tempfile.TemporaryDirectory() as d:
            src = self.write_export(d)
            out = Path(d) / "pairs.jsonl"
            r = self.run_cli(str(src), "--owner-id", "100",
                             "--since", "2026-09-01", "--out", str(out))
            self.assertEqual(r.returncode, 0, r.stderr)
            lines = out.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            row = json.loads(lines[0])
            self.assertEqual(row["question"], "Вопрос")
            self.assertEqual(row["answer"], "Ответ")
            self.assertIn("Вопрос", lines[0])  # ensure_ascii=False


if __name__ == "__main__":
    unittest.main()
