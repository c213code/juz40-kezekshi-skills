-- id: unt-student-appeals
-- params: :student_id
-- что даёт: апелляции ученика по пробному ҰБТ: статус, тип, текст ученика и ответ методиста без HTML,
--           кто и когда ответил, балл результата, и как по этому же вопросу ответили другим ученикам
--           (если чаще APPROVED, а здесь REJECTED — довод, что отклонили по ошибке).
-- время: created/reviewed в базе UTC; *_almaty — по Алматы
select a.id as appeal_id, a.status, a.type,
       a.created_at + interval '5 hour' as created_almaty,
       a.reviewed_at + interval '5 hour' as reviewed_almaty,
       a.reviewer_role,
       left(regexp_replace(a.text, '<[^>]+>', '', 'g'), 120) as student_text,
       left(regexp_replace(a.review_text, '<[^>]+>', '', 'g'), 300) as review_text,
       a.review_photo_file_id is not null as review_has_photo,
       coalesce(u.name, 'Жаттығу ҰБТ') as unt_name,
       r.score, r.correct_questions_count, r.deleted as result_deleted,
       a.result_id, a.question_id,
       (select count(*) filter (where o.status = 'APPROVED') from unt_appeals o
         where o.question_id = a.question_id and o.id <> a.id and not o.deleted) as same_question_approved,
       (select count(*) filter (where o.status = 'REJECTED') from unt_appeals o
         where o.question_id = a.question_id and o.id <> a.id and not o.deleted) as same_question_rejected
from unt_appeals a
join unt_results r on r.id = a.result_id
left join unts u on u.id = r.unt_id
where a.student_id = :student_id and not a.deleted
order by a.created_at desc;
