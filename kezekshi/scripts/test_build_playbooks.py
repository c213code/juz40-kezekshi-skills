import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from build_playbooks import build, parse_cases, write_index  # noqa: E402

SRC = """# Заметка

## Словарь сокращений из чатов

- БТ: пробный ҰБТ

## Общие ловушки

### Время

- Время в базе в UTC.

## Действующие правила дежурства (на момент сессии)

- База только на чтение.

## 1. Коммерция: кредит, баланс, возвраты

Общая таблица раздела: `student_credits`.

### 1.1 Начислить кредит вручную (встречалось 5 раз)
- **Признак:**
  - «кредит қосып беру керек»
  - «кредит қайтарып бересіздер ме»
  - «третий признак»
- **Причина:** готовой ручки нет.
- **Как проверить:** посмотреть кредиты.
```sql
select 1 from student_credits where student_id = '<student_id>';
```
- **Решение:** дежурный разработчик через SQL.
- **Ответ в чат:** «Кредит қосылды».

### 1.2 Убрать кредит с баланса
- **Признак:** «баланстан алып тастау»
- **Причина:** кредит начислен по ошибке.
- **Как проверить:** сверить платежи.
- **Решение:** снять кредит скриптом.
- **Ответ в чат:** «Кредит алынды».

### Ловушки раздела 1

- Не начислять кредит дважды.

## 8. Опросы: NPS, опрос об учителе

### 8.1 NPS родителя не выходит (встречалось 2 раза)
- **Признак:** «NPS шықпай тұр»
- **Причина:** опрос уже пройден.
- **Как проверить:** посмотреть ответы.
- **Ответ в чат:** «Сауалнама өтілген».
"""

SRC_VARIANTS = """## 4. Аккаунты

### 4.1 Смена телефона
- **Признак:** «номер ауыстыру»
- **Причина (в коде):** уникальный индекс.
- **Как проверить:** запрос.
- **Решение:** скрипт.
- **Ответ в чат** (если номер занят): «Нөмір бос емес».
"""


class ParseTest(unittest.TestCase):
    def test_parse_ids_sections_titles_seen(self):
        cases = parse_cases(SRC)
        self.assertEqual([c.id for c in cases], ["1-01", "1-02", "8-01"])
        self.assertEqual(cases[0].section, "commerce-credit")
        self.assertEqual(cases[2].section, "surveys")
        self.assertEqual(cases[0].title, "Начислить кредит вручную")
        self.assertEqual((cases[0].seen, cases[1].seen), (5, 1))

    def test_missing_field_is_reported_not_dropped(self):
        self.assertEqual(parse_cases(SRC)[2].missing, ["Решение"])

    def test_label_variants_count_as_present(self):
        self.assertEqual(parse_cases(SRC_VARIANTS)[0].missing, [])

    def test_seen_with_trailing_note_is_parsed(self):
        src = SRC.replace("(встречалось 5 раз)", "(встречалось 5 раз, из них 2 на dev)")
        case = parse_cases(src)[0]
        self.assertEqual((case.seen, case.title), (5, "Начислить кредит вручную"))

    def test_pitfalls_block_is_not_part_of_last_case(self):
        self.assertNotIn("Не начислять кредит дважды", parse_cases(SRC)[1].body)

    def test_heading_inside_code_block_does_not_split_case(self):
        src = SRC.replace("select 1 from student_credits", "### 9.9 не заголовок\nselect 1 from student_credits")
        self.assertEqual([c.id for c in parse_cases(src)], ["1-01", "1-02", "8-01"])


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.src_path = root / "duty-cases.md"
        self.src_path.write_text(SRC, encoding="utf-8")
        self.out = root / "references" / "playbooks"

    def tearDown(self):
        self.tmp.cleanup()

    def test_build_writes_tree(self):
        build(self.src_path, self.out)
        first = (self.out / "commerce-credit" / "1-01.md").read_text(encoding="utf-8")
        self.assertTrue(first.startswith("---\nid: 1-01\n"))
        self.assertIn("section: commerce-credit\n", first)
        self.assertIn("seen: 5\n", first)
        pitfalls = (self.out / "commerce-credit" / "_pitfalls.md").read_text(encoding="utf-8")
        self.assertIn("Не начислять кредит дважды", pitfalls)
        self.assertIn("| 1-01 |", (self.out / "INDEX.md").read_text(encoding="utf-8"))
        self.assertIn("UTC", (self.out.parent / "pitfalls.md").read_text(encoding="utf-8"))
        self.assertIn("БТ", (self.out.parent / "glossary.md").read_text(encoding="utf-8"))

    def test_body_is_copied_verbatim(self):
        build(self.src_path, self.out)
        text = (self.out / "commerce-credit" / "1-01.md").read_text(encoding="utf-8")
        self.assertIn("select 1 from student_credits", text)

    def test_index_lists_first_two_signs_and_sorts_by_seen(self):
        build(self.src_path, self.out)
        index = (self.out / "INDEX.md").read_text(encoding="utf-8")
        row = next(line for line in index.splitlines() if line.startswith("| 1-01 |"))
        self.assertIn("кредит қосып беру керек", row)
        self.assertIn("кредит қайтарып бересіздер ме", row)
        self.assertNotIn("третий признак", row)
        self.assertLess(index.index("| 1-01 |"), index.index("| 1-02 |"))

    def test_section_intro_and_rules_are_kept(self):
        build(self.src_path, self.out)
        intro = (self.out / "commerce-credit" / "_intro.md").read_text(encoding="utf-8")
        self.assertIn("Общая таблица раздела", intro)
        rules = (self.out.parent / "duty-rules.md").read_text(encoding="utf-8")
        self.assertIn("База только на чтение", rules)

    def test_rebuild_keeps_hand_edited_files_unless_forced(self):
        build(self.src_path, self.out)
        target = self.out / "commerce-credit" / "1-01.md"
        target.write_text(target.read_text(encoding="utf-8") + "\nручная правка\n", encoding="utf-8")
        build(self.src_path, self.out)
        self.assertIn("ручная правка", target.read_text(encoding="utf-8"))
        build(self.src_path, self.out, force=True)
        self.assertNotIn("ручная правка", target.read_text(encoding="utf-8"))

    def test_index_only_rebuilds_from_tree(self):
        build(self.src_path, self.out)
        (self.out / "commerce-credit" / "1-02.md").unlink()
        write_index(self.out)
        self.assertNotIn("| 1-02 |", (self.out / "INDEX.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
