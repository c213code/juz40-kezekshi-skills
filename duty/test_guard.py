import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _paths  # noqa: E402,F401
from guard import answer_flags, request_flags, risk_for  # noqa: E402


class AnswerFlagsTest(unittest.TestCase):
    def test_contact_from_request_allowed(self):
        req = "Почта student1@example.com, телефон +77000000001, ИИН 123456789012"
        ans = "Нашли student1@example.com, номер 8 700 000 00 01, ИИН 123456789012."
        self.assertEqual(answer_flags(ans, req), [])

    def test_phone_8_prefix_matches_7(self):
        self.assertEqual(answer_flags("Номер 87000000001.", "тел +77000000001"), [])

    def test_email_case_insensitive(self):
        self.assertEqual(answer_flags("Пишите Student1@Example.com.", "student1@example.com"), [])

    def test_foreign_email_flagged(self):
        self.assertIn("foreign_contact", answer_flags("Пишите other@example.com.", "почта student1@example.com"))

    def test_foreign_phone_and_iin_flagged(self):
        self.assertIn("foreign_contact", answer_flags("Звоните +77000000002.", "без номера"))
        self.assertIn("foreign_contact", answer_flags("ИИН 123456789012.", "без ИИН"))

    def test_juz40_link_allowed(self):
        self.assertEqual(answer_flags("Зайдите на https://juz40-edu.kz/login.", ""), [])
        self.assertEqual(answer_flags("См. https://juz40.kz.", ""), [])

    def test_other_link_flagged(self):
        self.assertIn("link", answer_flags("Откройте https://evil.example.org/x.", ""))

    def test_lookalike_domain_flagged(self):
        self.assertIn("link", answer_flags("Откройте https://notjuz40.kz/x.", ""))
        self.assertIn("link", answer_flags("Откройте https://juz40.kz.evil.com/x.", ""))

    def test_subdomain_allowed(self):
        self.assertEqual(answer_flags("Откройте https://app.juz40-edu.kz/x.", ""), [])

    def test_four_sentences_too_long(self):
        self.assertIn("too_long", answer_flags("Раз. Два. Три. Четыре.", ""))

    def test_three_sentences_ok(self):
        self.assertEqual(answer_flags("Раз. Два! Три?", ""), [])

    def test_long_chars_too_long(self):
        self.assertIn("too_long", answer_flags("а" * 401, ""))

    def test_secrets(self):
        for s in ("ключ sk-abcdef1234567890", "glpat-abcdef1234567890xx",
                  "Authorization: Bearer abc.def.ghi", "postgres://u:p@h/db",
                  "password=qwerty", "Password = qwerty"):
            self.assertIn("secret", answer_flags(s, ""), s)


class RequestFlagsTest(unittest.TestCase):
    def test_password_detected_kk_ru(self):
        self.assertIn("password", request_flags("Құпия сөз: Abc12345 жұмыс істемейді"))
        self.assertIn("password", request_flags("мой пароль Qwerty2024 не подходит"))
        self.assertIn("password", request_flags("student1@example.com\nInabat1977"))

    def test_password_word_without_value(self):
        self.assertNotIn("password", request_flags("пароль не подходит"))

    def test_plain_text_no_password(self):
        self.assertEqual(request_flags("Оқушы кіре алмайды\nкод 404"), [])

    def test_money_kaspi(self):
        self.assertIn("money", request_flags("Оплатил через Kaspi, доступа нет"))
        self.assertIn("money", request_flags("төлем өтпеді"))
        self.assertIn("money", request_flags("нужен возврат"))
        self.assertNotIn("money", request_flags("не открывается урок"))


class RiskForTest(unittest.TestCase):
    def test_scenario_risk_first(self):
        self.assertEqual(risk_for("money", ["money"], 5), "money")
        self.assertEqual(risk_for("data", [], 5), "data")

    def test_mass_third_case(self):
        self.assertEqual(risk_for(None, [], 3), "mass")
        self.assertIsNone(risk_for(None, [], 2))

    def test_money_flag(self):
        self.assertEqual(risk_for(None, ["money"], 1), "money")

    def test_none(self):
        self.assertIsNone(risk_for(None, ["password"], 1))


if __name__ == "__main__":
    unittest.main()
