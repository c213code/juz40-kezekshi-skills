-- id: content-display-state
-- params: :student_id — id ученика из student-by-contact
-- что даёт: одна строка — что может портить показ формул, картинок и текста у ученика:
--           lessons_14d — уроков (вариантов), где прогресс ученика менялся за 14 дней;
--           mc_questions — вопросов этих уроков, где в тексте вопроса или варианта ответа формула с жёстким цветом
--             (атрибут mathcolor из Word/MathType): в тёмной теме такая формула не видна. 07.12.2026 цвет убран из всех
--             вопросов (5614) и ответов (856), копии bak_mathcolor_q_20261207 и bak_mathcolor_a_20261207, поэтому
--             находка здесь — формула, вставленная заново;
--           mc_lesson — урок, где таких вопросов больше всего (из той же строки, что и счёт), mc_lesson_id — его id;
--           app_version, app_latest, app_old, app_recent — как в platform-access-state: версия приложения ученика,
--             самая частая версия за 7 дней, ниже ли версия ученика, открывал ли он приложение за 30 дней.
-- логика: урок ученика — вариант, если он есть (progresses.varianted_lesson_id), иначе сам урок; вопросы урока —
--         lesson_questions, а не quiz_questions.quiz_lesson_id; ответы — test_quiz_answers.test_quiz_question_id.
--         Прогресс ищется по student_id через частичный индекс idx_progresses_student_course (WHERE deleted IS FALSE):
--         условие пишется ровно `p.deleted is false`, `not p.deleted` под предикат индекса не подходит. juz40, origin/master.
-- время: окна считаются от now() в UTC
with t as (
    select distinct coalesce(p.varianted_lesson_id, p.lesson_id) as lesson_id
      from progresses p
     where p.student_id = :student_id and p.deleted is false
       and p.updated_at >= (now() at time zone 'utc') - interval '14 days'
),
mc as (
    select t.lesson_id, count(distinct q.id) as n
      from t
      join lesson_questions lq on lq.lesson_id = t.lesson_id and not lq.deleted
      join quiz_questions q on q.id = lq.question_id and not q.deleted
     where q.question_text like '%mathcolor=%'
        or exists (select 1 from test_quiz_answers a
                    where a.test_quiz_question_id = q.id and not a.deleted
                      and a.answer_text like '%mathcolor=%')
     group by t.lesson_id
),
top as (
    select mc.lesson_id, l.name, mc.n
      from mc
      join lessons l on l.id = mc.lesson_id
     order by mc.n desc, l.name
     limit 1
),
latest as (
    select mode() within group (order by u2.app_version) as v
      from users u2
     where u2.app_version ~ '^[0-9]+([.][0-9]+)*$'
       and jsonb_typeof(u2.browsers) = 'array'
       and exists (select 1 from jsonb_array_elements(u2.browsers) b
                    where b->>'type' = 'Dart'
                      and (b->>'lastUseAt')::timestamp >= (now() at time zone 'utc') - interval '7 days')
),
app as (
    select max((b->>'lastUseAt')::timestamp) as last_use
      from users u, jsonb_array_elements(case when jsonb_typeof(u.browsers) = 'array'
                                              then u.browsers else '[]'::jsonb end) b
     where u.id = :student_id and b->>'type' = 'Dart'
)
select (select count(*) from t) as lessons_14d,
       coalesce((select sum(mc.n) from mc), 0) as mc_questions,
       top.name as mc_lesson,
       top.lesson_id as mc_lesson_id,
       u.app_version,
       latest.v as app_latest,
       coalesce(u.app_version ~ '^[0-9]+([.][0-9]+)*$' and latest.v is not null
                and string_to_array(u.app_version, '.')::int[] < string_to_array(latest.v, '.')::int[], false) as app_old,
       coalesce(app.last_use >= (now() at time zone 'utc') - interval '30 days', false) as app_recent
from users u
cross join latest
cross join app
left join top on true
where u.id = :student_id;
