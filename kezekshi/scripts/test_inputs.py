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


if __name__ == "__main__":
    unittest.main()
