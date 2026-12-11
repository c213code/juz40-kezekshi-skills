import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from build_playbooks import read_front_matter, write_index  # noqa: E402
from check_playbooks import _progresses_deleted_problems, check_query, check_text, check_tree, check_v2, stale  # noqa: E402

V2 = """---
id: 8-09
format: 2
section: surveys
title: "Опрос продления не показывается"
seen: 3
signs: ["қаламын/ойланамын шықпай тұр", "опрос продления не выходит"]
inputs: ["email"]
queries: ["student-by-contact"]
fills: ["ай"]
code: ["juz40:src/A.java"]
logs: ["--user <почта> --at <время> --minutes 30 --errors"]
verified: {"date": "2026-11-30", "juz40": "abc1234"}
---
# Опрос продления не показывается

## Проверка

1. `student-by-contact` по почте.

## Исходы

| № | Если | Исход |
|---|---|---|
| 1 | окно этого месяца оплачено | оплачено |
| 2 | иначе | не по плейбуку |

## Ответы

### 1

Ответ в чат: «Оқушы <ай> айының төлемін жасап қойған, сондықтан сұрақ шықпайды.»
Тебе: ничего, отправь ответ.

## Правка

Не нужна.

## Почему

`domain/surveys.md`
"""

QUERIES = {"student-by-contact"}


class FrontMatterTest(unittest.TestCase):
    def test_json_lists_and_objects(self):
        meta = read_front_matter(V2)
        self.assertEqual(meta["signs"][1], "опрос продления не выходит")
        self.assertEqual(meta["verified"]["juz40"], "abc1234")
        self.assertEqual(meta["format"], "2")


class CheckV2Test(unittest.TestCase):
    def test_valid_passes(self):
        self.assertEqual(check_v2("8-09.md", V2, QUERIES), [])

    def test_three_sentences_flagged(self):
        bad = V2.replace("сұрақ шықпайды.»", "сұрақ шықпайды. Бұл қалыпты. Рахмет.»")
        self.assertTrue(check_v2("8-09.md", bad, QUERIES))

    def test_long_answer_flagged(self):
        bad = V2.replace("сұрақ шықпайды.»", "сұрақ шықпайды " + "өте " * 60 + ".»")
        self.assertTrue(check_v2("8-09.md", bad, QUERIES))

    def test_greeting_and_we_checked_flagged(self):
        for start in ("Қайырлы кеш! ", "Тексердік: "):
            bad = V2.replace("Ответ в чат: «Оқушы", "Ответ в чат: «" + start + "Оқушы")
            self.assertTrue(any("вода" in v for v in check_v2("8-09.md", bad, QUERIES)), start)

    def test_more_sentence_and_layout_tricks_flagged(self):
        cases = {
            "semicolons": V2.replace("сұрақ шықпайды.»", "сұрақ шықпайды; бұл қалыпты; рахмет.»"),
            "no space after dot": V2.replace("сұрақ шықпайды.»", "сұрақ шықпайды.Бұл қалыпты.Рахмет.»"),
            "wrapped answer": V2.replace("сұрақ шықпайды.»", "сұрақ шықпайды.\nБұл қалыпты. Рахмет.»"),
            "second chat line": V2.replace("Тебе: ничего", "Ответ в чат: «Тағы.»\nТебе: ничего"),
            "empty chat": V2.replace("Ответ в чат: «Оқушы <ай> айының төлемін жасап қойған, сондықтан сұрақ шықпайды.»", "Ответ в чат:"),
            "tebe after blank": V2.replace("Тебе: ничего, отправь ответ.", "Тебе: ничего,\n\nотправь ответ."),
            "duplicate row": V2.replace("| 2 | иначе |", "| 1 | ещё | дубль |\n| 2 | иначе |"),
        }
        for label, text in cases.items():
            self.assertTrue(check_v2("8-09.md", text, QUERIES), label)

    def test_otherwise_with_punctuation_and_case_is_accepted(self):
        for word in ("Иначе", "иначе.", "«иначе»"):
            self.assertEqual(check_v2("8-09.md", V2.replace("| 2 | иначе |", f"| 2 | {word} |"), QUERIES), [], word)

    def test_logs_key_required_and_must_be_logs_py_arguments(self):
        no_logs = V2.replace('logs: ["--user <почта> --at <время> --minutes 30 --errors"]\n', "")
        self.assertTrue(any("logs" in v for v in check_v2("8-09.md", no_logs, QUERIES)))
        bad = V2.replace('"--user <почта> --at <время> --minutes 30 --errors"', '"посмотри логи"')
        self.assertTrue(any("logs" in v for v in check_v2("8-09.md", bad, QUERIES)))
        none = V2.replace('["--user <почта> --at <время> --minutes 30 --errors"]', '[]')
        self.assertTrue(any("logs" in v for v in check_v2("8-09.md", none, QUERIES)))

    def test_two_line_tebe_flagged(self):
        bad = V2.replace("Тебе: ничего, отправь ответ.", "Тебе: ничего,\nотправь ответ.")
        self.assertTrue(check_v2("8-09.md", bad, QUERIES))

    def test_last_row_must_be_otherwise(self):
        bad = V2.replace("| 2 | иначе | не по плейбуку |", "| 2 | окна нет | нечего спрашивать |")
        self.assertTrue(check_v2("8-09.md", bad, QUERIES))

    def test_outcome_without_answer_flagged(self):
        bad = V2.replace("| 2 | иначе |", "| 2 | окна нет | нет окна |\n| 3 | иначе |")
        self.assertTrue(any("исход 2" in v for v in check_v2("8-09.md", bad, QUERIES)))

    def test_undeclared_fill_flagged(self):
        bad = V2.replace("<ай> айының", "<курс> курсының")
        self.assertTrue(any("<курс>" in v for v in check_v2("8-09.md", bad, QUERIES)))

    def test_unknown_query_flagged(self):
        self.assertTrue(check_v2("8-09.md", V2, set()))

    def test_missing_section_flagged(self):
        self.assertTrue(check_v2("8-09.md", V2.replace("## Почему", "## Зачем"), QUERIES))


class QueryTest(unittest.TestCase):
    GOOD = "-- id: student-by-contact\n-- params: :contact\nselect id from users where username = :contact;\n"

    def test_valid_query_passes(self):
        self.assertEqual(check_query("student-by-contact.sql", self.GOOD), [])

    def test_query_progresses_deleted_must_match_partial_index(self):
        bad = "-- id: x\n-- params: :s\nselect count(*) from progresses p where p.student_id = :s and not p.deleted;\n"
        self.assertTrue(any("p.deleted is false" in v for v in check_query("x.sql", bad)))
        eq = bad.replace("not p.deleted", "p.deleted = false")
        self.assertTrue(check_query("x.sql", eq))
        good = bad.replace("not p.deleted", "p.deleted is false")
        self.assertEqual(check_query("x.sql", good), [])
        other = "-- id: x\n-- params: :s\nselect count(*) from groups g where not g.deleted;\n"
        self.assertEqual(check_query("x.sql", other), [])

    def test_query_progresses_deleted_scope_is_one_statement(self):
        multi = ("select 1 from progresses p where p.student_id = :s and p.deleted is false;\n"
                 "select 1 from payment_histories p where not p.deleted;\n")
        self.assertEqual(_progresses_deleted_problems(multi), [])
        do_block = ("do $$ begin\n  perform 1 from progresses where deleted is false;\n"
                    "  perform 1 from groups where not deleted;\nend $$;\n")
        self.assertEqual(_progresses_deleted_problems(do_block), [])
        real = ("select 1 from groups g where not g.deleted;\n"
                "select 1 from progresses p where p.student_id = :s and not p.deleted;\n")
        self.assertTrue(any("только для progresses" in v for v in _progresses_deleted_problems(real)))

    def test_statement_scope_ignores_comments_and_literals(self):
        in_comment = "select 1 from progresses p where p.a = 1 -- ; \n and not p.deleted;\n"
        self.assertTrue(any("только для progresses" in v for v in _progresses_deleted_problems(in_comment)))
        apostrophe = ("select 1 from progresses p where p.a = 1 -- it's\n and not p.deleted;\n"
                      "select 1 from groups g where g.n = 'x';\n")
        self.assertTrue(any("только для progresses" in v for v in _progresses_deleted_problems(apostrophe)))
        literal = "select 1 from progresses p where p.a = ';' and p.deleted is false;\n"
        self.assertEqual(_progresses_deleted_problems(literal), [])

    def test_query_progresses_deleted_forms_and_scope(self):
        head = "-- id: x\n-- params: :s\n"
        for cond in ("not (p.deleted)", "p.deleted is not true", "p.deleted <> true"):
            sql = head + f"select 1 from progresses p where p.student_id = :s and {cond};\n"
            self.assertTrue(check_query("x.sql", sql), cond)
        bare = head + "select 1 from users u join progresses on progresses.student_id = u.id where not deleted;\n"
        self.assertTrue(any("только для progresses" in v for v in check_query("x.sql", bare)))
        bare_ok = bare.replace("not deleted", "deleted is false")
        self.assertEqual(check_query("x.sql", bare_ok), [])
        # тот же алиас у другой таблицы в соседнем подзапросе — не progresses, не ругаемся
        other = head + ("select (select count(*) from progresses p where p.student_id = :s and p.deleted is false),"
                        " (select count(*) from payment_histories p where p.student_id = :s and not p.deleted);\n")
        self.assertEqual(check_query("x.sql", other), [])
        only_other = head + "select count(*) from payment_histories p where not p.deleted;\n"
        self.assertEqual(check_query("x.sql", only_other), [])
        nested = head + ("select 1 from progresses p where p.deleted is false and exists"
                         " (select 1 from payment_histories p where not p.deleted);\n")
        self.assertEqual(check_query("x.sql", nested), [])
        playbook = "# x\n\n```sql\nselect 1 from progresses p where p.student_id = 'x' and not p.deleted;\n```\n"
        self.assertTrue(any("только для progresses" in v for v in check_text("lessons-progress/x.md", playbook)))
        self.assertFalse(any("только для progresses" in v
                             for v in check_text("lessons-progress/x.md", playbook.replace("not p.deleted",
                                                                                          "p.deleted is false"))))
        correlated = head + ("select 1 from groups g where exists"
                             " (select 1 from progresses p where p.group_id = g.id and not p.deleted);\n")
        self.assertTrue(check_query("x.sql", correlated))

    def test_write_flagged(self):
        self.assertTrue(check_query("x.sql", "-- id: x\n-- params:\nupdate users set deleted = true where id = 1;\n"))

    def test_id_must_match_file(self):
        self.assertTrue(check_query("other.sql", self.GOOD))

    def test_two_statements_flagged(self):
        self.assertTrue(check_query("student-by-contact.sql", self.GOOD + "select 1;\n"))


class TreeV2Test(unittest.TestCase):
    def test_tree_with_v1_and_v2(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "references"
            (root / "playbooks" / "surveys").mkdir(parents=True)
            (root / "queries").mkdir()
            (root / "queries" / "student-by-contact.sql").write_text(QueryTest.GOOD, encoding="utf-8")
            (root / "playbooks" / "surveys" / "8-09.md").write_text(V2, encoding="utf-8")
            write_index(root / "playbooks")
            index = (root / "playbooks" / "INDEX.md").read_text(encoding="utf-8")
            self.assertIn("опрос продления не выходит", index)
            self.assertIn("v2", index)
            self.assertEqual(check_tree(root), [])


class StaleTest(unittest.TestCase):
    def test_changed_code_file_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            repos = Path(tmp) / "repos"
            repo = repos / "juz40"
            repo.mkdir(parents=True)
            git = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True).stdout.strip()
            git("init", "-q", "-b", "master")
            git("config", "user.email", "t@t")
            git("config", "user.name", "t")
            (repo / "src").mkdir()
            (repo / "src" / "A.java").write_text("a")
            git("add", ".")
            git("commit", "-q", "-m", "one")
            first = git("rev-parse", "--short", "HEAD")
            git("update-ref", "refs/remotes/origin/master", "HEAD")
            root = Path(tmp) / "references"
            (root / "playbooks" / "surveys").mkdir(parents=True)
            (root / "playbooks" / "surveys" / "8-09.md").write_text(V2.replace("abc1234", first), encoding="utf-8")
            self.assertEqual(stale(root, repos), [])
            (repo / "src" / "A.java").write_text("b")
            git("commit", "-q", "-am", "two")
            git("update-ref", "refs/remotes/origin/master", "HEAD")
            found = stale(root, repos)
            self.assertTrue(found and "8-09" in found[0] and "A.java" in found[0])


if __name__ == "__main__":
    unittest.main()
