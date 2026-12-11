-- id: unt-appeal-last-review
-- params: :student_id — id ученика из student-by-contact
-- что даёт: одна строка об апелляциях ученика по ҰБТ (пробный и «Жаттығу ҰБТ») и о последнем ответе методиста.
--   appeals_total — живых апелляций; new_count — ещё без ответа (status NEW, форма ответа открыта только у них);
--   last_* — апелляция с самым поздним reviewed_at: last_appeal_id, last_question_id, last_status (APPROVED / REJECTED),
--     last_reviewed_almaty, last_unt_name, last_reviewer_role, last_result_deleted;
--   reviewed_days_ago — полных суток с этого ответа (пусто — ответов не было);
--   batch_size — сколько апелляций закрыто тем же нажатием: тот же вопрос, тот же reviewed_at (reviewAppeals ставит
--     один now() всем выбранным результатам вопроса), включая эту; > 1 — ответ ушёл сразу нескольким ученикам;
--   same_question_approved, same_question_rejected — как по этому вопросу ответили другим ученикам.
-- логика: MethodistUntAppealAppService.reviewAppeals (статус, текст, reviewed_at всем апелляциям вопроса из запроса;
--         при APPROVED — пересчёт балла, при уже максимальном балле вопроса пересчёта нет) (juz40, origin/master).
--         Таблица ~18 тыс. строк, индекса по question_id нет — подсчёты по вопросу идут полным проходом (миллисекунды).
-- время: в базе UTC, *_almaty уже +5
with mine as (
    select a.id, a.status, a.reviewed_at, a.reviewer_role, a.question_id, a.result_id
      from unt_appeals a
     where a.student_id = :student_id and not a.deleted
),
lst as (
    select m.* from mine m where m.reviewed_at is not null order by m.reviewed_at desc limit 1
)
select (select count(*) from mine) as appeals_total,
       (select count(*) from mine where status = 'NEW') as new_count,
       l.id as last_appeal_id, l.question_id as last_question_id, l.status as last_status,
       l.reviewed_at + interval '5 hours' as last_reviewed_almaty,
       case when l.id is not null then coalesce(u.name, 'Жаттығу ҰБТ') end as last_unt_name,
       l.reviewer_role as last_reviewer_role,
       r.deleted as last_result_deleted,
       cast(extract(day from (now() at time zone 'utc') - l.reviewed_at) as integer) as reviewed_days_ago,
       (select count(*) from unt_appeals o
         where o.question_id = l.question_id and o.reviewed_at = l.reviewed_at and not o.deleted) as batch_size,
       (select count(*) from unt_appeals o
         where o.question_id = l.question_id and o.id <> l.id and o.status = 'APPROVED' and not o.deleted) as same_question_approved,
       (select count(*) from unt_appeals o
         where o.question_id = l.question_id and o.id <> l.id and o.status = 'REJECTED' and not o.deleted) as same_question_rejected
from (select 1) one
left join lst l on true
left join unt_results r on r.id = l.result_id
left join unts u on u.id = r.unt_id;
