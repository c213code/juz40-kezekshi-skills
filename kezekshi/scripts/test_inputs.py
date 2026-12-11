import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from inputs import extract, normalize_phone  # noqa: E402
from scenario import InputSpec  # noqa: E402

CONTACT = [InputSpec("contact", "email_or_phone", True)]


class NormalizePhoneTest(unittest.TestCase):
    def test_phone_formats(self):
        for raw in ("87011234567", "+77011234567", "+7 701 123 45 67",
                    "8 (701) 123-45-67", "7011234567", "77011234567"):
            self.assertEqual(normalize_phone(raw), "+77011234567", raw)

    def test_iin_is_not_phone(self):
        self.assertIsNone(normalize_phone("123456789012"))

    def test_garbage_is_not_phone(self):
        for raw in ("", "abc", "12345", "+1 202 555 0100"):
            self.assertIsNone(normalize_phone(raw), raw)

    def test_foreign_phone_kept_as_stored(self):
        # на проде иностранные номера лежат как +<код страны><цифры>: +998 и +996 — 9 цифр после кода
        for raw, want in (("+998901234567", "+998901234567"), ("+998 90 123 45 67", "+998901234567"),
                          ("+998 (90) 123-45-67", "+998901234567"), ("+996555123456", "+996555123456"),
                          ("+996 555 123 456", "+996555123456")):
            self.assertEqual(normalize_phone(raw), want, raw)

    def test_foreign_phone_needs_plus_and_exact_length(self):
        for raw in ("998901234567", "996555123456", "+99890123456", "+9989012345678",
                    "+976 8812 3456", "+44 7700 900123"):
            self.assertIsNone(normalize_phone(raw), raw)


class ExtractTest(unittest.TestCase):
    def test_email_lowercased(self):
        self.assertEqual(extract("логин Aidana.K@Example.com", CONTACT),
                         {"contact": ["aidana.k@example.com"]})

    def test_two_contacts_kept(self):
        got = extract("оқушы a@example.com, ата-анасы b@example.com",
                      [InputSpec("contact", "email", True)])
        self.assertEqual(got["contact"], ["a@example.com", "b@example.com"])

    def test_same_contact_deduplicated(self):
        got = extract("a@example.com ... A@example.com", [InputSpec("c", "email", True)])
        self.assertEqual(got["c"], ["a@example.com"])

    def test_uuid(self):
        got = extract("id 3F2504E0-4F89-41D3-9A0C-0305E82C3301 жоқ",
                      [InputSpec("id", "uuid", True)])
        self.assertEqual(got["id"], ["3f2504e0-4f89-41d3-9a0c-0305e82c3301"])

    def test_phone_in_text_with_separators(self):
        got = extract("номер 8 (701) 123-45-67, звоните", CONTACT)
        self.assertEqual(got["contact"], ["+77011234567"])

    def test_phone_and_email_order(self):
        got = extract("a@example.com или +7 701 123 45 67", CONTACT)
        self.assertEqual(got["contact"], ["a@example.com", "+77011234567"])

    def test_two_phones_kept_and_deduplicated(self):
        got = extract("87011234567, +77011234567, 87025554433", CONTACT)
        self.assertEqual(got["contact"], ["+77011234567", "+77025554433"])

    def test_phone_kind_ignores_email(self):
        got = extract("a@example.com 87011234567", [InputSpec("p", "phone", True)])
        self.assertEqual(got["p"], ["+77011234567"])

    def test_iin_ignored(self):
        self.assertEqual(extract("ИИН 123456789012", CONTACT), {"contact": []})

    def test_long_digit_run_ignored(self):
        self.assertEqual(extract("код 870112345678901", CONTACT), {"contact": []})

    def test_digits_inside_email_not_phone(self):
        got = extract("u87011234567@example.com", CONTACT)
        self.assertEqual(got["contact"], ["u87011234567@example.com"])

    def test_digits_inside_uuid_not_phone(self):
        got = extract("3f2504e0-4f89-41d3-9a0c-0305e82c3301",
                      [InputSpec("c", "email_or_phone", True), InputSpec("u", "uuid", True)])
        self.assertEqual(got, {"c": [], "u": ["3f2504e0-4f89-41d3-9a0c-0305e82c3301"]})

    def test_trailing_punctuation(self):
        got = extract("пошта: a@example.com.", [InputSpec("c", "email", True)])
        self.assertEqual(got["c"], ["a@example.com"])

    def test_phone_glued_to_word(self):
        for text in ("тел87011234567", "номер+77011234567", "tel+77011234567"):
            self.assertEqual(extract(text, CONTACT), {"contact": ["+77011234567"]}, text)

    def test_two_phones_one_glued(self):
        got = extract("тел87011234567 и 8 702 555 44 33", CONTACT)
        self.assertEqual(got["contact"], ["+77011234567", "+77025554433"])

    def test_digit_glued_still_ignored(self):
        for text in ("870112345678", "1+77011234567", "тел870112345678"):
            self.assertEqual(extract(text, CONTACT), {"contact": []}, text)

    def test_empty(self):
        self.assertEqual(extract("", CONTACT), {"contact": []})

    def test_foreign_phone_in_text(self):
        for text in ("нөмірін +998901234567 осыған ауыстыру керек", "өзбек номер +998 90 123 45 67",
                     "тел+998901234567", "номер: +998 (90) 123-45-67."):
            self.assertEqual(extract(text, CONTACT), {"contact": ["+998901234567"]}, text)
        self.assertEqual(extract("қырғыз номері +996 555 123 456", CONTACT), {"contact": ["+996555123456"]})

    def test_foreign_and_kz_phone_both_kept(self):
        got = extract("ескі 87011234567, жаңа +998901234567", CONTACT)
        self.assertEqual(got["contact"], ["+77011234567", "+998901234567"])

    def test_foreign_digits_without_plus_or_glued_ignored(self):
        # без плюса это может быть сумма или код; цифра вплотную — часть другого числа
        for text in ("сомасы 998901234567", "998 90 123 45 67 теңге", "1+998901234567",
                     "+9989012345678", "+99890123456", "+1 202 555 0100", "+976 8812 3456"):
            self.assertEqual(extract(text, CONTACT), {"contact": []}, text)

    def test_kyrgyz_layouts(self):
        # бишкекская раскладка 3-2-2-2 и код оператора в скобках
        for text in ("+996 555 12 34 56", "+996 (555) 12-34-56", "+996-555-12-34-56", "+996 555 123 456"):
            self.assertEqual(extract(text, CONTACT), {"contact": ["+996555123456"]}, text)

    def test_overlong_number_not_truncated(self):
        # лишняя группа цифр в той же раскладке — номер не тот, обрезать до правильной длины нельзя
        for text in ("+998 90 123 45 67 89", "+7 701 123 45 67 89", "8 701 123 45 67 89",
                     "8-701-123-45-67-89", "+996 555 12 34 56 78", "номер +7 (701) 123-45-67-8"):
            self.assertEqual(extract(text, CONTACT), {"contact": []}, text)

    def test_number_then_amount_kept(self):
        # слитный номер и сумма через пробел — разные числа, номер остаётся
        for text, want in (("87011234567 5000 теңге", "+77011234567"), ("+77011234567 10 000 кредит", "+77011234567"),
                           ("+998901234567 10 000", "+998901234567"), ("8 701 123 45 67, 5000", "+77011234567")):
            self.assertEqual(extract(text, CONTACT), {"contact": [want]}, text)

    def test_spaced_number_then_spaced_amount_kept(self):
        # номер с пробелами и сумма из 3+ цифр через тот же пробел — сумма, а не лишняя группа номера
        for text, want in (("+7 701 123 45 67 5000 кредит", "+77011234567"), ("8 701 123 45 67 5000 теңге", "+77011234567"),
                           ("8-701-123-45-67-12000", "+77011234567"), ("+998 90 123 45 67 5000", "+998901234567")):
            self.assertEqual(extract(text, CONTACT), {"contact": [want]}, text)

    def test_foreign_operator_code_starts_nonzero(self):
        # код оператора не начинается с 0: «+998 (01) …», «+996 055 …» — не номер
        for text in ("+998 (01) 123 45 67", "+998 012 34 56 78", "+996 055 12 34 56"):
            self.assertEqual(extract(text, CONTACT), {"contact": []}, text)
        self.assertEqual(extract("+998 (90) 123 45 67", CONTACT), {"contact": ["+998901234567"]})

    def test_money_still_not_phone(self):
        for text in ("5000 теңге кредит", "45 000 ₸ қайтару", "сумма 140000000000.5", "998 500 ₸"):
            self.assertEqual(extract(text, CONTACT), {"contact": []}, text)


C = "11111111-2222-3333-4444-555555555555"
L = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
L2 = "99999999-8888-7777-6666-555555555555"
T = "12345678-1234-1234-1234-123456789abc"
HOST = "https://juz40-edu.kz"
LESSON = [InputSpec("lesson", "lesson", False)]


def lesson(text):
    return extract(text, LESSON)["lesson"]


class LessonKindTest(unittest.TestCase):
    def test_methodist_link(self):
        self.assertEqual(lesson(f"{HOST}/methodist/course/{C}/{L}"), [L])

    def test_options_and_query(self):
        self.assertEqual(lesson(f"{HOST}/methodist/course/{C}/{L}/options"), [L])
        self.assertEqual(
            lesson(f"{HOST}/methodist/course/{C}/{L}?themeId={T}&month=1&week=2"), [L])

    def test_methodologist_mode(self):
        self.assertEqual(
            lesson(f"{HOST}/headTeacher/subjects/{T}/{C}/methodologist-mode/{C}/{L}"), [L])

    def test_host_variants(self):
        for host in ("http://juz40-edu.kz", "https://www.juz40-edu.kz", "juz40-edu.kz"):
            self.assertEqual(lesson(f"{host}/methodist/course/{C}/{L}"), [L], host)

    def test_not_a_lesson(self):
        self.assertEqual(lesson(f"{HOST}/shorturl/{L}"), [])
        self.assertEqual(lesson(f"{HOST}/methodist/quiz-bank/{C}/{L}"), [])
        self.assertEqual(lesson(f"{HOST}/methodist/quiz-bank/{C}/variants/{L}"), [])
        self.assertEqual(lesson(f"https://example.com/course/{C}/{L}"), [])
        self.assertEqual(lesson(f"{HOST}/methodist/page?lessonId={L}"), [])

    def test_bare_uuid(self):
        self.assertEqual(lesson(f"урок {L} не открывается"), [L])

    def test_bare_plus_other_link(self):
        self.assertEqual(lesson(f"{L} и {HOST}/methodist/course/{C}/{L2}"), [L, L2])

    def test_same_lesson_link_and_bare(self):
        self.assertEqual(lesson(f"{HOST}/methodist/course/{C}/{L} это {L}"), [L])

    def test_uppercase(self):
        self.assertEqual(lesson(f"{HOST}/methodist/course/{C.upper()}/{L.upper()}"), [L])

    def test_uuid_kind_unchanged(self):
        got = extract(f"{HOST}/methodist/course/{C}/{L}", [InputSpec("u", "uuid", True)])
        self.assertEqual(got["u"], [C, L])

    def test_phone_and_link(self):
        text = f"8 701 123 45 67 {HOST}/methodist/course/{C}/{L}"
        got = extract(text, [InputSpec("p", "phone", True), InputSpec("lesson", "lesson", False)])
        self.assertEqual(got, {"p": ["+77011234567"], "lesson": [L]})

    def test_url_uuid_digits_not_phone(self):
        got = extract(f"{HOST}/shorturl/87011234-1234-1234-1234-123456789012", CONTACT)
        self.assertEqual(got["contact"], [])


if __name__ == "__main__":
    unittest.main()
