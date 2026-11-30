-- id: unt-student-results
-- params: :student_id
-- что даёт: все результаты пробного ҰБТ ученика, включая удалённые: тест (пустой unt_id = «Жаттығу ҰБТ»),
--           балл, статус, длительность, апелляции по результату, открыт ли ещё слот (можно пройти заново после удаления),
--           и сколько попыток «Жаттығу ҰБТ» ученик потратил в текущем месяце (лимит 4, удалённые не считаются).
-- время: start/finish в базе UTC; *_almaty — по Алматы
select r.id as result_id, r.deleted,
       coalesce(u.name, 'Жаттығу ҰБТ') as unt_name, r.unt_id is null as practice,
       r.score, r.correct_questions_count, r.status,
       r.start_time + interval '5 hour' as start_almaty,
       r.finish_time + interval '5 hour' as finish_almaty,
       r.finish_time - r.start_time as duration,
       s.end_time + interval '5 hour' as slot_end_almaty,
       s.end_time > (now() at time zone 'utc') as slot_open,
       (select count(*) from unt_appeals a where a.result_id = r.id and not a.deleted) as appeals,
       (select count(*) from unt_results p
         where p.student_id = r.student_id and p.unt_id is null and not p.deleted
           and date_trunc('month', p.start_time) = date_trunc('month', now())) as practice_attempts_this_month
from unt_results r
left join unts u on u.id = r.unt_id
left join unt_slots s on s.id = r.unt_slot_id
where r.student_id = :student_id
order by r.start_time desc;
