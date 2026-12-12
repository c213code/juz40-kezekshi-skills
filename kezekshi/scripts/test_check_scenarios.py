import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from build_playbooks import write_scenario_index  # noqa: E402
from check_playbooks import check_scenario, check_tree  # noqa: E402
from scenario import Fix, InputSpec, Outcome, Scenario, Step  # noqa: E402

QUERIES = {"student-by-contact", "groups-student-memberships", "fix-precheck", "fix-verify"}

FIX = Fix(
    sql="BEGIN;\nUPDATE group_students SET active = true WHERE student_id = :student_id;\nCOMMIT;",
    params={"student_id": "student.id"},
    tables=["group_students"],
    precheck="fix-precheck",
    expected_rows="rows(groups)",
    verify="fix-verify",
)

GOOD = Scenario(
    id="lessons-not-visible",
    title="Ученик не видит урок",
    area="lessons",
    signs=["сабақ ашылмай тұр", "урок не открывается"],
    inputs=[InputSpec("contact", "email_or_phone", True)],
    steps=[
        Step("student-by-contact", "student", {"contact": "input.contact"}),
        Step("groups-student-memberships", "groups", {"student_id": "student.id"}),
    ],
    outcomes=[
        Outcome("rows(student) == 0", "Бұл пошта бойынша аккаунт табылмады. Логинді тексеріп жіберіңіз.",
                "ничего, отправь ответ", None, None, None),
        Outcome("rows(groups) == 0", "{student.name}, сіздің топқа қосылмағаныңыз анықталды.",
                "группа пуста у {input.contact}, с {student.created|date}", "data", None, None),
        Outcome("otherwise", None, "", None, "agent", None),
    ],
    examples=["обезличенное обращение, user1@example.com, +77000000001"],
    verified={"date": "2026-12-10"},
    path=Path("lessons/lessons-not-visible.yaml"),
)


def with_outcomes(*outcomes, **kw):
    return replace(GOOD, outcomes=list(outcomes), **kw)


LAST = Outcome("otherwise", None, "", None, "agent", None)


def joined(s, tables=None):
    return "\n".join(check_scenario(s, QUERIES, tables or set()))


def evict_outcome(key, risk="data"):
    return Outcome("rows(groups) == 0", "Кеш тазаланды.", "", risk, None, None, key)


class CheckEvictTests(unittest.TestCase):
    def test_good_evict_clean(self):
        for key in ("userProfileCache::{student.id}",
                    "studentLessonAndProgressCache::*_{student.id}",
                    "studentDailyGoalCacheV4::{student.id}"):
            s = with_outcomes(evict_outcome(key), LAST)
            self.assertEqual(joined(s), "", key)

    def test_fix_and_evict_in_one_outcome_rejected(self):
        o = Outcome("rows(groups) == 0", "Қосылды.", "", "data", None, FIX, "userProfileCache::{student.id}")
        s = with_outcomes(o, LAST)
        self.assertIn("fix и evict в одном исходе нельзя", joined(s, {"group_students"}))

    def test_evict_needs_risk_data(self):
        for risk in (None, "money"):
            s = with_outcomes(evict_outcome("userProfileCache::{student.id}", risk), LAST)
            self.assertIn("evict требует risk: data", joined(s))

    def test_evict_without_key_rejected(self):
        for key in ("studentLessonAndProgressCache::", "studentLessonAndProgressCache::*", "userProfileCache::*_"):
            s = with_outcomes(evict_outcome(key), LAST)
            self.assertIn("evict", joined(s), key)

    def test_evict_forbidden_cache(self):
        for cache in ("userSessionCache", "jwtDeviceCache", "studentQuizAnswersCache"):
            s = with_outcomes(evict_outcome(f"{cache}::{{student.id}}"), LAST)
            self.assertIn("нельзя", joined(s), cache)

    def test_evict_must_end_with_substitution(self):
        s = with_outcomes(evict_outcome("userProfileCache::{student.id}_x"), LAST)
        self.assertIn("заканчиваться подстановкой", joined(s))

    def test_evict_cache_name_must_be_literal(self):
        s = with_outcomes(evict_outcome("{student.id}::{student.id}"), LAST)
        self.assertIn("буквальным", joined(s))

    def test_evict_non_ascii(self):
        s = with_outcomes(evict_outcome("userProfileCacheй::{student.id}"), LAST)
        self.assertIn("ASCII", joined(s))
        s = with_outcomes(evict_outcome("userProfileCache::ё_{student.id}"), LAST)
        self.assertIn("ASCII", joined(s))

    def test_evict_without_cache_separator(self):
        s = with_outcomes(evict_outcome("{student.id}"), LAST)
        self.assertIn("evict", joined(s))

    def test_evict_unknown_alias_and_input(self):
        s = with_outcomes(evict_outcome("userProfileCache::{nope.id}"), LAST)
        self.assertIn("нет шага с as: nope", joined(s))
        s = with_outcomes(evict_outcome("userProfileCache::{input.nope}"), LAST)
        self.assertIn("input.nope", joined(s))

    def test_evict_wildcard_in_the_middle(self):
        s = with_outcomes(evict_outcome("studentLessonAndProgressCache::{student.id}_*_{groups.id}"), LAST)
        self.assertIn("evict", joined(s))


class CheckScenarioTests(unittest.TestCase):
    def test_same_query_twice_rejected(self):
        steps = GOOD.steps + [Step("groups-student-memberships", "groups2", {"student_id": "student.id"})]
        out = joined(replace(GOOD, steps=steps))
        self.assertIn("groups-student-memberships", out)
        self.assertIn("больше одного раза", out)

    def test_good_scenario_clean(self):
        self.assertEqual(check_scenario(GOOD, QUERIES, set()), [])

    def test_good_scenario_with_fix_clean(self):
        s = with_outcomes(Outcome("rows(groups) == 0", "Тобыңыз қосылды.", "", "data", None, FIX), LAST)
        self.assertEqual(check_scenario(s, QUERIES, {"group_students"}), [])

    def test_last_must_be_otherwise(self):
        s = with_outcomes(Outcome("rows(student) == 0", "Аккаунт жоқ.", "", None, None, None))
        self.assertIn("последний исход должен быть otherwise", joined(s))

    def test_last_when_must_be_exactly_otherwise(self):
        s = with_outcomes(Outcome("rows(student) == 0 or otherwise", None, "", None, "agent", None))
        self.assertIn("последний исход должен быть otherwise", joined(s))

    def test_otherwise_in_the_middle(self):
        s = with_outcomes(Outcome("otherwise", "Жауап.", "", None, None, None), LAST)
        self.assertIn("otherwise только последним", joined(s))

    def test_outcome_needs_answer_or_fallback(self):
        s = with_outcomes(Outcome("rows(student) == 0", None, "x", None, None, None), LAST)
        self.assertIn("исход 0: нет ни answer, ни fallback", joined(s))

    def test_fallback_outcome_without_answer_ok(self):
        s = with_outcomes(Outcome("rows(student) == 0", None, "", None, "agent", None), LAST)
        self.assertEqual(check_scenario(s, QUERIES, set()), [])

    def test_bad_risk_value(self):
        s = with_outcomes(Outcome("rows(student) == 0", "Жоқ.", "", "huge", None, None), LAST)
        self.assertIn("risk huge", joined(s))

    def test_fix_needs_risk_data(self):
        for risk in (None, "money"):
            s = with_outcomes(Outcome("rows(groups) == 0", "Қосылды.", "", risk, None, FIX), LAST)
            self.assertIn("fix требует risk: data", joined(s, {"group_students"}))

    def test_fix_table_not_allowed(self):
        fix = replace(FIX, tables=["users"])
        s = with_outcomes(Outcome("rows(groups) == 0", "Қосылды.", "", "data", None, fix), LAST)
        self.assertIn("таблица users не в write-tables.txt", joined(s))

    def fix_text(self, sql, tables=("group_students",), allowed=("group_students",)):
        fix = replace(FIX, sql=sql, tables=list(tables))
        s = with_outcomes(Outcome("rows(groups) == 0", "Қосылды.", "", "data", None, fix), LAST)
        return joined(s, set(allowed))

    def test_fix_ddl_rejected(self):
        for stmt in ("ALTER TABLE users ADD COLUMN x int", "drop table users", "TRUNCATE users",
                     "GRANT ALL ON users TO x", "revoke all on users from x", "COPY users TO '/tmp/x'",
                     "CREATE TABLE t (id int)", "SET ROLE postgres", "LOCK TABLE users", "VACUUM users",
                     "CALL p()", "REFRESH MATERIALIZED VIEW v", "SELECT pg_terminate_backend(1)",
                     "SELECT 1", "WITH x AS (SELECT 1) DELETE FROM users WHERE true"):
            sql = f"BEGIN;\nUPDATE group_students SET a = 1 WHERE id = 1;\n{stmt};\nCOMMIT;"
            self.assertIn("оператор не разрешён", self.fix_text(sql), stmt)

    def test_fix_ddl_word_in_literal_or_comment_is_ok(self):
        ok = ("BEGIN;\n-- drop table users\nUPDATE group_students SET note = 'drop table; copy of' "
              "WHERE student_id = :student_id; -- alter table\nCOMMIT;")
        self.assertEqual(self.fix_text(ok), "")
        self.assertEqual(self.fix_text("BEGIN; UPDATE public.group_students SET n = 'it''s -- x' WHERE id = 1; COMMIT"), "")
        self.assertEqual(self.fix_text("begin; insert into group_students (a) values ('x'); commit;"), "")

    def test_fix_probes_hidden_behind_literals_and_comments(self):
        probes = [
            "UPDATE group_students SET note = '--' WHERE id = 1; DROP TABLE users; "
            "UPDATE group_students SET note = 'x' WHERE id = 2;",
            "BEGIN; UPDATE group_students SET note = $$'$$ WHERE id = 1; DROP TABLE users; "
            "UPDATE group_students SET note = $$'$$ WHERE id = 2; COMMIT;",
            "BEGIN; /* ' */ DROP TABLE users; /* ' */ UPDATE group_students SET a = 1 WHERE id = 1; COMMIT;",
            "BEGIN; UPDATE group_students SET note = E'\\'' WHERE id = 1; DROP TABLE users; "
            "UPDATE group_students SET a = E'x' WHERE id = 1; COMMIT;",
            "BEGIN; UPDATE group_students SET a = 'x\\' WHERE id = 1; DROP TABLE users; COMMIT;",
            'BEGIN; UPDATE "group_students" SET a = 1 WHERE id = 1; COMMIT;',
            "BEGIN; UPDATE group_students SET a = 'unterminated WHERE id = 1; COMMIT;",
            "BEGIN; DO $$ BEGIN EXECUTE 'DROP TABLE users'; END $$; COMMIT;",
        ]
        for sql in probes:
            self.assertNotEqual(self.fix_text(sql), "", sql)

    def test_fix_execute_and_pg_functions(self):
        for stmt in ("UPDATE group_students SET a = pg_sleep(1) WHERE id = 1",
                     "UPDATE group_students SET a = set_config('x', 'y', false) WHERE id = 1",
                     "UPDATE group_students SET a = (SELECT 1) WHERE EXECUTE = 1",
                     "UPDATE group_students SET a = dblink('x') WHERE id = 1"):
            self.assertIn("запрещен", self.fix_text(f"BEGIN; {stmt}; COMMIT;"), stmt)

    def test_fix_tables_must_cover_targets(self):
        sql = "BEGIN; UPDATE users SET role = 'ADMIN' WHERE id = 1; COMMIT;"
        self.assertIn("fix.tables пуст", self.fix_text(sql, tables=(), allowed=()))
        self.assertIn("пишет в таблицу users, а её нет в fix.tables", self.fix_text(sql, tables=(), allowed=()))
        sql = "BEGIN; DELETE FROM payments WHERE true; COMMIT;"
        self.assertIn("пишет в таблицу payments", self.fix_text(sql))
        sql = "BEGIN; UPDATE users SET a = 1 WHERE id = 1; COMMIT;"
        self.assertIn("таблица users не в write-tables.txt",
                      self.fix_text(sql, tables=("users",), allowed=("group_students",)))

    def test_fix_needs_begin_and_commit(self):
        for sql in ("UPDATE group_students SET a = 1 WHERE id = 1;",
                    "BEGIN; UPDATE group_students SET a = 1 WHERE id = 1;",
                    "UPDATE group_students SET a = 1 WHERE id = 1; COMMIT;",
                    "BEGIN; COMMIT;"):
            self.assertIn("вне транзакции", self.fix_text(sql), sql)

    def test_fix_delete_update_without_where(self):
        for stmt in ("DELETE FROM group_students", "UPDATE group_students SET a = 1"):
            self.assertIn("без WHERE", self.fix_text(f"BEGIN; {stmt}; COMMIT;"), stmt)

    def test_fix_round2_probes_each_yield_violation(self):
        upd = "UPDATE group_students SET a = 1 WHERE id = 1"
        probes = {
            "bare CR ends a comment": f"BEGIN;\n{upd}; -- x\rDROP TABLE users;\nCOMMIT;",
            "CR inside literal": f"BEGIN; UPDATE group_students SET a = 'x\ry' WHERE id = 1; COMMIT;",
            "dotless i in begin": f"begın; {upd}; COMMIT;",
            "dotless i in commit": f"BEGIN; {upd}; commıt;",
            "dblink_exec": "BEGIN; UPDATE group_students SET a = dblink_exec('x', 'DROP TABLE users') WHERE id = 1; COMMIT;",
            "dblink_connect": "BEGIN; UPDATE group_students SET a = dblink_connect('x') WHERE id = 1; COMMIT;",
            "setval": "BEGIN; UPDATE group_students SET a = setval('s', 1) WHERE id = 1; COMMIT;",
            "lo_unlink": "BEGIN; UPDATE group_students SET a = lo_unlink(1) WHERE id = 1; COMMIT;",
            "name and paren split by comment": "BEGIN; UPDATE group_students SET a = setval -- x\n('s', 1) WHERE id = 1; COMMIT;",
            "RETURNING subquery WHERE": "BEGIN; DELETE FROM group_students RETURNING (SELECT 1 WHERE true); COMMIT;",
            "FROM subquery WHERE": "BEGIN; UPDATE group_students SET a = 5 FROM (SELECT 1 WHERE true) s; COMMIT;",
            "USING subquery WHERE": "BEGIN; DELETE FROM group_students USING (SELECT 1 WHERE true) s; COMMIT;",
            "WHERE after RETURNING": "BEGIN; DELETE FROM group_students RETURNING id WHERE id = 1; COMMIT;",
            "UPDATE ONLY": f"BEGIN; UPDATE ONLY group_students SET a = 1 WHERE id = 1; COMMIT;",
            "DELETE FROM ONLY": "BEGIN; DELETE FROM ONLY group_students WHERE id = 1; COMMIT;",
            "INSERT INTO ONLY": "BEGIN; INSERT INTO ONLY group_students (a) VALUES (1); COMMIT;",
            "other schema": "BEGIN; UPDATE other.group_students SET a = 1 WHERE id = 1; COMMIT;",
            "spaces around dot": "BEGIN; UPDATE public . group_students SET a = 1 WHERE id = 1; COMMIT;",
            "non-ascii identifier": "BEGIN; UPDATE group_students SET а = 1 WHERE id = 1; COMMIT;",
            "control char": "BEGIN; UPDATE group_students SET a = 1 WHERE id = 1\x0b; COMMIT;",
            "data-modifying CTE in INSERT": "BEGIN; INSERT INTO group_students WITH d AS (DELETE FROM users RETURNING id) SELECT id FROM d; COMMIT;",
            "unbalanced paren": "BEGIN; UPDATE group_students SET a = 1) WHERE id = 1; COMMIT;",
        }
        for label, sql in probes.items():
            self.assertNotEqual(self.fix_text(sql), "", label)

    def test_fix_round2_positive(self):
        for sql in (
            "BEGIN; UPDATE group_students SET a = coalesce(a, now()) WHERE id IN (1, 2) AND (b = 1 OR c = 2); COMMIT;",
            "BEGIN; INSERT INTO group_students (a, b) VALUES (1, 'x'); COMMIT;",
            "BEGIN; INSERT INTO public.group_students (a) VALUES (lower('X')); COMMIT;",
            "BEGIN; UPDATE group_students SET note = 'Қазақ тілі, русский' WHERE id = 1; COMMIT;",
            "BEGIN; UPDATE group_students g SET a = 1 FROM other o WHERE g.id = o.id; COMMIT;",
            "BEGIN; DELETE FROM group_students WHERE id = 1 RETURNING id; COMMIT;",
            "BEGIN;\n\tUPDATE group_students SET a = 1\n\tWHERE id IN (SELECT id FROM x WHERE y = 1);\nCOMMIT;",
        ):
            self.assertEqual(self.fix_text(sql), "", sql)

    def test_fix_write_outside_transaction(self):
        fix = replace(FIX, sql="UPDATE group_students SET active = true WHERE student_id = :student_id")
        s = with_outcomes(Outcome("rows(groups) == 0", "Қосылды.", "", "data", None, fix), LAST)
        self.assertIn("вне транзакции", joined(s, {"group_students"}))

    def test_fix_unknown_precheck_and_verify(self):
        fix = replace(FIX, precheck="nope-1", verify="nope-2")
        s = with_outcomes(Outcome("rows(groups) == 0", "Қосылды.", "", "data", None, fix), LAST)
        text = joined(s, {"group_students"})
        self.assertIn("запроса nope-1 нет", text)
        self.assertIn("запроса nope-2 нет", text)

    def test_fix_params_must_reference_known(self):
        fix = replace(FIX, params={"student_id": "ghost.id", "x": "input.nothing"})
        s = with_outcomes(Outcome("rows(groups) == 0", "Қосылды.", "", "data", None, fix), LAST)
        text = joined(s, {"group_students"})
        self.assertIn("ghost", text)
        self.assertIn("input.nothing", text)

    def test_fix_params_executor_user_id(self):
        sql = ("BEGIN;\nUPDATE group_students SET active = true, updated_by = cast(:duty_user_id as uuid)"
               " WHERE student_id = :student_id;\nCOMMIT;")
        fix = replace(FIX, sql=sql, params={"student_id": "student.id", "duty_user_id": "executor.user_id"})
        s = with_outcomes(Outcome("rows(groups) == 0", "Қосылды.", "", "data", None, fix), LAST)
        self.assertEqual(check_scenario(s, QUERIES, {"group_students"}), [])
        bad = replace(fix, params={"student_id": "student.id", "duty_user_id": "executor.name"})
        s = with_outcomes(Outcome("rows(groups) == 0", "Қосылды.", "", "data", None, bad), LAST)
        self.assertIn("executor.user_id", joined(s, {"group_students"}))
        step = replace(GOOD, steps=GOOD.steps + [Step("fix-precheck", "pre", {"user_id": "executor.user_id"})])
        self.assertIn("только в fix.params", joined(step))
        alias = replace(GOOD, steps=GOOD.steps + [Step("fix-precheck", "executor", {"student_id": "student.id"})])
        self.assertIn("alias executor", joined(alias))

    def test_fix_executor_param_only_in_uuid_cast(self):
        def problems(sql):
            fix = replace(FIX, sql=sql, params={"student_id": "student.id", "duty_user_id": "executor.user_id"})
            s = with_outcomes(Outcome("rows(groups) == 0", "Қосылды.", "", "data", None, fix), LAST)
            return joined(s, {"group_students"})
        base = "BEGIN;\nUPDATE group_students SET updated_by = %s WHERE student_id = :student_id;\nCOMMIT;"
        self.assertNotIn("cast(:duty_user_id as uuid)", problems(base % "CAST( :duty_user_id  AS UUID )"))
        dash = "BEGIN;\nUPDATE group_students SET a = '-- ', updated_by = :duty_user_id WHERE x = 1;\nCOMMIT;"
        self.assertIn("cast(:duty_user_id as uuid)", problems(dash))
        for bad in (":duty_user_id", ":duty_user_id::uuid", "cast(:duty_user_id as text)",
                    "coalesce(:duty_user_id, 'x')"):
            self.assertIn("cast(:duty_user_id as uuid)", problems(base % bad), bad)

    def test_fix_expected_rows_syntax(self):
        fix = replace(FIX, expected_rows="rows(ghost)")
        s = with_outcomes(Outcome("rows(groups) == 0", "Қосылды.", "", "data", None, fix), LAST)
        self.assertIn("expected_rows", joined(s, {"group_students"}))

    def test_unknown_query(self):
        s = replace(GOOD, steps=[Step("no-such-query", "student", {})])
        s = with_outcomes(Outcome("rows(student) == 0", "Жоқ.", "", None, None, None), LAST, steps=s.steps)
        self.assertIn("запроса no-such-query нет в references/queries", joined(s))

    def test_step_param_unknown_alias(self):
        steps = [Step("student-by-contact", "student", {"c": "input.contact"}),
                 Step("groups-student-memberships", "groups", {"student_id": "later.id"}),
                 Step("fix-precheck", "later", {})]
        self.assertIn("later", joined(replace(GOOD, steps=steps)))

    def test_step_param_undeclared_input(self):
        steps = [Step("student-by-contact", "student", {"c": "input.phone"})]
        self.assertIn("input.phone", joined(replace(GOOD, steps=steps)))

    def test_step_param_bad_form(self):
        steps = [Step("student-by-contact", "student", {"c": "contact"})]
        self.assertIn("contact", joined(replace(GOOD, steps=steps)))

    def test_when_syntax_error(self):
        s = with_outcomes(Outcome("rows(ghost) == 0", "Жоқ.", "", None, None, None), LAST)
        self.assertIn("исход 0: условие", joined(s))

    def test_fill_unknown_alias(self):
        s = with_outcomes(Outcome("rows(student) == 0", "Төлем {payments.sum} бар.", "", None, None, None), LAST)
        self.assertIn("payments", joined(s))

    def test_fill_undeclared_input(self):
        s = with_outcomes(Outcome("rows(student) == 0", "Сіз {input.email} деп жаздыңыз.", "", None, None, None), LAST)
        self.assertIn("input.email", joined(s))

    def test_fill_unknown_filter(self):
        s = with_outcomes(Outcome("rows(student) == 0", "Күні {student.created|upper}.", "", None, None, None), LAST)
        self.assertIn("фильтр upper", joined(s))

    def test_fill_in_duty_checked(self):
        s = with_outcomes(Outcome("rows(student) == 0", "Жоқ.", "см. {ghost.x}", None, None, None), LAST)
        self.assertIn("ghost", joined(s))

    def test_fill_malformed(self):
        s = with_outcomes(Outcome("rows(student) == 0", "Бар {student}.", "", None, None, None), LAST)
        self.assertIn("подстановка {student}", joined(s))

    def test_answer_too_long(self):
        s = with_outcomes(Outcome("rows(student) == 0", "Бір. Екі. Үш.", "", None, None, None), LAST)
        self.assertIn("длиннее 2 предложений", joined(s))

    def test_answer_too_many_chars(self):
        s = with_outcomes(Outcome("rows(student) == 0", "Ж" * 251, "", None, None, None), LAST)
        self.assertIn("длиннее 250 символов", joined(s))

    def test_answer_filler(self):
        s = with_outcomes(Outcome("rows(student) == 0", "Сәлеметсіз бе. Жоқ.", "", None, None, None), LAST)
        self.assertIn("вода в ответе", joined(s))

    def test_placeholder_dots_are_not_sentence_ends(self):
        s = with_outcomes(Outcome("rows(student) == 0", "{student.name}, {student.lastname} табылды.",
                                  "", None, None, None), LAST)
        self.assertEqual(check_scenario(s, QUERIES, set()), [])

    def test_answer_none_skips_length_checks(self):
        s = with_outcomes(Outcome("rows(student) == 0", None, "а. б. в. г.", None, "agent", None), LAST)
        self.assertEqual(check_scenario(s, QUERIES, set()), [])

    def test_real_email_in_examples(self):
        s = replace(GOOD, examples=["куратор написал ivan@gmail.com"])
        self.assertTrue(any("почта" in v for v in check_scenario(s, QUERIES, set())))

    def test_real_email_in_answer_and_duty(self):
        s = with_outcomes(Outcome("rows(student) == 0", "Жазыңыз: ivan@gmail.com.", "пиши +77011234567",
                                  None, None, None), LAST)
        text = joined(s)
        self.assertIn("почта", text)
        self.assertIn("телефон", text)

    def test_example_com_allowed(self):
        s = replace(GOOD, examples=["user1@example.com, +77000000009"])
        self.assertEqual(check_scenario(s, QUERIES, set()), [])

    def test_example_com_lookalike_rejected(self):
        s = replace(GOOD, examples=["user@example.com.evil.kz", "+77000000091"])
        self.assertIn("персональные данные", joined(s))

    def test_foreign_test_phone_allowed(self):
        s = replace(GOOD, examples=["user1@example.com өзбек нөмірі +998900000001, +99890000000X"])
        self.assertEqual(check_scenario(s, QUERIES, set()), [])

    def test_foreign_real_phone_rejected(self):
        for bad in ("+998901234567", "+998900000011", "+996555123456"):
            s = replace(GOOD, examples=["user1@example.com " + bad])
            self.assertIn("персональные данные", joined(s), bad)

    def test_fix_sql_param_missing_from_fix_params(self):
        fix = replace(FIX, sql="BEGIN;\nUPDATE group_students SET active = true WHERE student_id = :student_id"
                               " AND group_id = :group_id AND note <> ':not_a_param' AND x::text = 'a';\n"
                               "-- :in_comment\nCOMMIT;")
        s = with_outcomes(Outcome("rows(groups) == 0", "Қосылды.", "", "data", None, fix), LAST)
        problems = [p for p in check_scenario(s, QUERIES, {"group_students"}) if "fix.params" in p]
        self.assertEqual(len(problems), 1, problems)
        self.assertIn(":group_id", problems[0])

    def test_fix_precheck_and_verify_params_need_a_source(self):
        s = with_outcomes(Outcome("rows(groups) == 0", "Қосылды.", "", "data", None, FIX), LAST)
        qp = {"fix-precheck": {"student_id", "contact"}, "fix-verify": {"student_id", "day"}}
        text = "\n".join(check_scenario(s, QUERIES, {"group_students"}, qp))
        self.assertIn("fix.precheck: запросу fix-precheck нужен :contact", text)
        self.assertIn("fix.verify: запросу fix-verify нужен :day", text)
        qp_ok = {"fix-precheck": {"student_id"}, "fix-verify": set()}
        self.assertEqual(check_scenario(s, QUERIES, {"group_students"}, qp_ok), [])

    def test_contact_of_an_account_not_allowed_in_answer(self):
        for field in ("username", "account", "phone_number", "parent_email", "hang_username", "mail"):
            s = with_outcomes(Outcome("rows(groups) == 0", f"Төлем ({{student.{field}}}) аккаунтына түскен.",
                                      f"аккаунт {{student.{field}}}", None, None, None), LAST)
            out = joined(s)
            self.assertIn(f"answer: подстановка {{student.{field}}}", out, field)
            self.assertNotIn("duty: подстановка", out, field)
        ok = with_outcomes(Outcome("rows(groups) == 0", "Нөмір {input.contact}, {student.accounts} аккаунт.",
                                   "", None, None, None), LAST)
        self.assertEqual(joined(ok), "")

    def test_input_alias_reserved(self):
        steps = [Step("student-by-contact", "input", {})]
        self.assertIn("alias input зарезервирован", joined(replace(GOOD, steps=steps)))


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


YAML = """id: {id}
title: Тест | труба
area: lessons
signs: ["белгі | бір", "признак два"]
steps:
  - query: student-by-contact
    as: student
outcomes:
  - when: otherwise
    fallback: agent
"""


class CheckTreeScenarioTests(unittest.TestCase):
    def tree(self, *ids):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "repo" / "kezekshi" / "references"
        write(root, "queries/student-by-contact.sql",
              "-- id: student-by-contact\n-- params: contact\nselect 1")
        write(root, "scenarios/README.md", "# x\n")
        write(root, "scenarios/write-tables.txt", "# шапка\n\n# ещё\n")
        for sid in ids:
            write(root, f"scenarios/lessons/{sid}.yaml", YAML.format(id=sid))
        return root

    def test_clean_tree_with_index(self):
        root = self.tree("a-one", "b-two")
        write_scenario_index(root)
        self.assertEqual(check_tree(root), [])

    def test_index_text_format(self):
        root = self.tree("a-one")
        write_scenario_index(root)
        text = (root / "scenarios" / "INDEX.md").read_text(encoding="utf-8")
        self.assertIn("| a-one | Тест \\| труба | белгі \\| бір; признак два |", text)

    def test_index_missing(self):
        root = self.tree("a-one")
        self.assertTrue(any("scenarios/INDEX.md" in v for v in check_tree(root)))

    def test_index_out_of_date(self):
        root = self.tree("a-one")
        write_scenario_index(root)
        write(root, "scenarios/lessons/b-two.yaml", YAML.format(id="b-two"))
        self.assertTrue(any("b-two" in v and "оглавлении" in v for v in check_tree(root)))

    def test_index_orphan_row(self):
        root = self.tree("a-one", "b-two")
        write_scenario_index(root)
        (root / "scenarios/lessons/b-two.yaml").unlink()
        self.assertTrue(any("b-two" in v and "оглавлении" in v for v in check_tree(root)))

    def test_index_row_stale(self):
        root = self.tree("a-one")
        write_scenario_index(root)
        write(root, "scenarios/lessons/a-one.yaml", YAML.format(id="a-one").replace("Тест", "Новое"))
        self.assertTrue(any("a-one" in v and "устарела" in v for v in check_tree(root)))

    def test_load_error_is_a_violation_not_a_crash(self):
        root = self.tree("a-one")
        write(root, "scenarios/lessons/bad.yaml", "id: bad\ntitle: x\nzzz: 1\n")
        violations = check_tree(root)
        self.assertTrue(any("bad.yaml" in v and "неизвестный ключ" in v for v in violations))

    def test_scenario_violations_reach_check_tree(self):
        root = self.tree()
        write(root, "scenarios/lessons/ghost.yaml", YAML.format(id="ghost").replace("student-by-contact", "nope"))
        write_scenario_index(root)
        self.assertTrue(any("запроса nope нет" in v for v in check_tree(root)))

    def test_write_tables_comments_skipped(self):
        root = self.tree("a-one")
        write(root, "scenarios/write-tables.txt", "# шапка\n\ngroup_students\n")
        s = YAML.format(id="a-one").replace(
            "  - when: otherwise\n    fallback: agent\n",
            "  - when: otherwise\n    risk: data\n    fallback: agent\n    fix:\n"
            "      sql: \"BEGIN; UPDATE group_students SET a = 1 WHERE id = :id; COMMIT;\"\n"
            "      tables: [group_students, users]\n"
            "      precheck: student-by-contact\n      expected_rows: \"1\"\n"
            "      verify: student-by-contact\n")
        write(root, "scenarios/lessons/a-one.yaml", s)
        write_scenario_index(root)
        violations = check_tree(root)
        self.assertTrue(any("таблица users не в write-tables.txt" in v for v in violations))
        self.assertFalse(any("таблица group_students" in v for v in violations))

    def test_duplicate_ids_across_areas(self):
        root = self.tree("a-one")
        write(root, "scenarios/pay/a-one.yaml", YAML.format(id="a-one").replace("area: lessons", "area: pay"))
        write_scenario_index(root)
        self.assertTrue(any("повторяется" in v for v in check_tree(root)))

    def test_tree_checks_precheck_params(self):
        root = self.tree("a-one")
        write(root, "queries/fix-check.sql", "-- id: fix-check\n-- params: :user_id, :day\n"
                                              "select 1 where :user_id = :day::text")
        s = YAML.format(id="a-one").replace(
            "  - when: otherwise\n    fallback: agent\n",
            "  - when: otherwise\n    risk: data\n    fallback: agent\n    fix:\n"
            "      sql: \"BEGIN; UPDATE t SET a = 1 WHERE id = :user_id; COMMIT;\"\n"
            "      params: {user_id: student.id}\n      tables: [t]\n"
            "      precheck: fix-check\n      expected_rows: \"1\"\n"
            "      verify: student-by-contact\n")
        write(root, "scenarios/lessons/a-one.yaml", s)
        write(root, "scenarios/write-tables.txt", "t\n")
        write_scenario_index(root)
        violations = check_tree(root)
        self.assertTrue(any("fix.precheck: запросу fix-check нужен :day" in v for v in violations), violations)
        self.assertFalse(any(":user_id" in v for v in violations), violations)

    def test_eval_scenarios_parameter_accepted(self):
        root = self.tree("a-one")
        write_scenario_index(root)
        self.assertEqual(check_tree(root, eval_scenarios=root / "nowhere"), [])
        self.assertEqual(check_tree(root, None), [])

    def test_real_tree_clean(self):
        real = Path(__file__).resolve().parent.parent / "references"
        self.assertEqual(check_tree(real), [])


if __name__ == "__main__":
    unittest.main()
