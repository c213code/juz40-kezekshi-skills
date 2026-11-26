import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from check_playbooks import check_text, check_tree  # noqa: E402

GOOD = """---
id: 1-01
section: commerce-credit
title: "Начислить кредит вручную"
seen: 5
---
# Начислить кредит вручную

- **Признак:** «кредит қосып беру керек»
- **Причина:** готовой ручки нет.
- **Как проверить:** посмотреть кредиты.
```sql
select 1 from student_credits where student_id = '<student_id>';
```
- **Решение:** дежурный разработчик через SQL.
- **Ответ в чат:** «Кредит қосылды».
"""

INDEX = """# Оглавление

## commerce-credit

| id | название | встречалось | признаки |
|---|---|---|---|
| 1-01 | Начислить кредит вручную | 5 | «кредит қосып беру керек» |
"""


class CheckTextTest(unittest.TestCase):
    def test_clean_playbook_passes(self):
        self.assertEqual(check_text("1-01.md", GOOD), [])

    def test_email_phone_iin_are_flagged(self):
        for bad in ("student@gmail.com", "+77011234567", "87011234567", "+998901234567", "791230401774"):
            self.assertTrue(check_text("1-01.md", GOOD + "\n" + bad), bad)

    def test_violation_names_file_and_line(self):
        found = check_text("1-01.md", GOOD + "student@gmail.com\n")
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].startswith("1-01.md:17: "), found[0])

    def test_placeholders_are_allowed(self):
        self.assertEqual(check_text("1-01.md", GOOD + "\nwhere mail = '<email>' and id = '<student_id>'"), [])

    def test_uuid_and_timestamp_are_not_mistaken_for_phone_or_iin(self):
        extra = "\nid = '45907299-1c4e-475e-8976-008ab57b37b6' at 2026-11-24 19:00:00, sum 140000000000.5"
        self.assertEqual(check_text("1-01.md", GOOD + extra), [])

    def test_write_sql_needs_transaction(self):
        block = "```sql\nUPDATE users SET deleted = true WHERE id = '<student_id>';\n```"
        self.assertTrue(check_text("1-01.md", GOOD + "\n" + block))
        ok = "```sql\nBEGIN;\nUPDATE users SET deleted = true WHERE id = '<student_id>';\nCOMMIT;\n```"
        self.assertEqual(check_text("1-01.md", GOOD + "\n" + ok), [])

    def test_do_block_counts_as_transaction(self):
        # DO выполняется одним оператором: либо весь, либо ничего
        block = "```sql\nDO $$ DECLARE n int; BEGIN\n  UPDATE users SET deleted = true WHERE id = '<student_id>';\nEND $$;\n```"
        self.assertEqual(check_text("1-01.md", GOOD + "\n" + block), [])

    def test_write_keyword_inside_string_literal_is_not_write_sql(self):
        block = "```sql\nselect 'insert into progresses select * from x' as restore_sql from progresses;\n```"
        self.assertEqual(check_text("1-01.md", GOOD + "\n" + block), [])

    def test_select_mentioning_updated_column_is_not_write_sql(self):
        block = "```sql\nselect updated_at, deleted from users where id = '<student_id>';\n```"
        self.assertEqual(check_text("1-01.md", GOOD + "\n" + block), [])

    def test_evict_with_open_prefix_is_flagged(self):
        for bad in (
            "evicting?prefix=studentLessonAndProgressCache::",
            "evicting?prefix=x::$(echo)",
            "evicting?prefix=",
        ):
            self.assertTrue(check_text("1-01.md", GOOD + "\n" + bad), bad)
        self.assertEqual(check_text("1-01.md", GOOD + "\nevicting?prefix=userCache::<student_id>"), [])

    def test_reviewed_whole_cache_prefix_is_allowed(self):
        # у кеша лендинга всего четыре ключа и нет ключей по ученикам
        self.assertEqual(check_text("1-01.md", GOOD + "\nevicting?prefix=streamsLandingInfo::"), [])
        self.assertTrue(check_text("1-01.md", GOOD + "\nevicting?prefix=userCache::"))

    def test_evict_wildcards_variables_and_encodings_are_flagged(self):
        for bad in (
            "evicting?prefix=userCache::*",
            "evicting?prefix=userCache::*_",
            "evicting?prefix=userCache",
            "evicting?prefix=userCache%3A%3A<student_id>",
            "evicting?prefix=userCache::$S",
            "evicting?prefix=userCache::${S}_${G}_*",
            'B="https://api/v1/test/evicting?prefix"; curl -X POST "$B=userCache::"',
            "затем evicting `userCache::`",
        ):
            self.assertTrue(check_text("1-01.md", GOOD + "\n" + bad), bad)

    def test_evict_exact_key_student_prefix_and_lesson_pattern_are_allowed(self):
        for ok in (
            "evicting?prefix=studentLessonAndProgressCache::<student_id>_<group_id>_<lesson_id>",
            "evicting?prefix=studentLessonAndProgressCache::<student_id>_",
            "evicting?prefix=studentLessonAndProgressCache::*_<lesson_id>",
            "общий вид: evicting?prefix=<cache>::<id>",
            'B="https://api/v1/test/evicting?prefix"',
        ):
            self.assertEqual(check_text("1-01.md", GOOD + "\n" + ok), [], ok)

    def test_write_sql_is_checked_in_any_fence_and_inline(self):
        stmt = "UPDATE users SET deleted = true WHERE id = '<student_id>';"
        for fence in ("```postgresql", "```pgsql", "```", "~~~sql", "```bash"):
            close = "~~~" if fence.startswith("~~~") else "```"
            self.assertTrue(check_text("1-01.md", GOOD + f"\n{fence}\n{stmt}\n{close}"), fence)
        self.assertTrue(check_text("1-01.md", GOOD + f"\nдежурный делает `{stmt}`"))
        self.assertTrue(check_text("1-01.md", GOOD + "\n`BEGIN; " + stmt + " -- 1 row; COMMIT;`"))

    def test_inline_keyword_mentions_and_rollback_hints_are_not_flagged(self):
        for ok in (
            "под прогонял changeset с `ALTER TABLE lessons ADD COLUMN IF NOT EXISTS …`",
            "бэкап-таблицы потом удалить (`drop table`)",
            "в истории есть `INSERT INTO student_credits`",
            "Откат: `update groups_students set excluded_by = null where id = '<id>'`",
        ):
            self.assertEqual(check_text("1-01.md", GOOD + "\n" + ok), [], ok)

    def test_more_write_forms_are_recognised(self):
        for stmt in (
            "UPDATE users u SET deleted = true WHERE u.id = '<student_id>';",
            "TRUNCATE student_credits;",
            "ALTER TABLE users ADD COLUMN x int;",
            "DROP TABLE users;",
        ):
            self.assertTrue(check_text("1-01.md", GOOD + "\n```sql\n" + stmt + "\n```"), stmt)

    def test_write_outside_transaction_bounds_is_flagged(self):
        before = "```sql\nUPDATE users SET deleted = true WHERE id = '<student_id>';\nBEGIN;\nCOMMIT;\n```"
        self.assertTrue(check_text("1-01.md", GOOD + "\n" + before))
        after_do = ("```sql\nDO $$ BEGIN\n  UPDATE users SET deleted = true WHERE id = '<student_id>';\nEND $$;\n"
                    "UPDATE users SET deleted = false WHERE id = '<student_id>';\n```")
        self.assertTrue(check_text("1-01.md", GOOD + "\n" + after_do))
        commented = after_do.replace("UPDATE users SET deleted = false", "-- откат: UPDATE users SET deleted = false")
        self.assertEqual(check_text("1-01.md", GOOD + "\n" + commented), [])

    def test_update_or_delete_without_where_is_flagged(self):
        for stmt in ("UPDATE users SET deleted = true;", "DELETE FROM comments;"):
            block = "```sql\nBEGIN;\n" + stmt + "\nCOMMIT;\n```"
            self.assertTrue(check_text("1-01.md", GOOD + "\n" + block), stmt)

    def test_text_fence_is_prose_not_code(self):
        block = "```text\n-- ФРАГМЕНТ, не выполнять\nupdate users set deleted = true where id = '<student_id>';\n```"
        self.assertEqual(check_text("1-01.md", GOOD + "\n" + block), [])

    def test_phone_with_separators_is_flagged(self):
        for bad in ("+7 (775) 666 55 33", "+7 775 666-55-33", "+996 555 123 456", "8 (775) 666-55-33"):
            self.assertTrue(check_text("1-01.md", GOOD + "\n" + bad), bad)
        for ok in ("version = version + 1", "+ interval '5 hours'", "UTC+6", "now() - 3"):
            self.assertEqual(check_text("1-01.md", GOOD + "\n" + ok), [], ok)

    def test_missing_field_and_bad_front_matter(self):
        self.assertTrue(check_text("1-01.md", GOOD.replace("- **Решение:**", "- **Итог:**")))
        self.assertTrue(check_text("1-02.md", GOOD))
        self.assertTrue(check_text("1-01.md", GOOD.replace("seen: 5\n", "")))

    def test_auxiliary_files_skip_template_checks_but_not_personal_data(self):
        self.assertEqual(check_text("_pitfalls.md", "- Не начислять кредит дважды.\n"), [])
        self.assertEqual(check_text("glossary.md", "- БТ: пробный ҰБТ\n"), [])
        self.assertTrue(check_text("pitfalls.md", "написать на student@gmail.com\n"))


class CheckTreeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "references"
        section = self.root / "playbooks" / "commerce-credit"
        section.mkdir(parents=True)
        (section / "1-01.md").write_text(GOOD, encoding="utf-8")
        (self.root / "playbooks" / "INDEX.md").write_text(INDEX, encoding="utf-8")
        (self.root / "pitfalls.md").write_text("- Время в базе в UTC.\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_clean_tree_passes(self):
        self.assertEqual(check_tree(self.root), [])

    def test_tree_index_must_match_files(self):
        section = self.root / "playbooks" / "commerce-credit"
        (section / "1-02.md").write_text(GOOD.replace("id: 1-01", "id: 1-02"), encoding="utf-8")
        self.assertTrue(any("1-02" in v for v in check_tree(self.root)))
        (section / "1-02.md").unlink()
        (section / "1-01.md").unlink()
        self.assertTrue(any("1-01" in v for v in check_tree(self.root)))

    def test_tree_reports_personal_data_in_any_file(self):
        (self.root / "pitfalls.md").write_text("позвонить +77011234567\n", encoding="utf-8")
        self.assertTrue(any(v.startswith("pitfalls.md:1: ") for v in check_tree(self.root)))


if __name__ == "__main__":
    unittest.main()
