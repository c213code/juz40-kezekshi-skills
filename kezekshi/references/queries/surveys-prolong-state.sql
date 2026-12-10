-- id: surveys-prolong-state
-- params: :user_id — id ученика из student-by-contact
-- что даёт: одна строка — почему у ученика не выходит опрос продления «Қаламын / Ойланамын», по активным записям
--   в группах, где сейчас открыто окно оплаты (у родителя всё 0, is_parent = true):
--   pr_windows — таких курсов; pr_paid — из них текущее окно уже оплачено; pr_prev_unpaid — не оплачено ни
--   текущее, ни прошлое окно (не первое окно потока); pr_open, pr_answered, pr_left — курс в опросе (прошлое
--   окно оплачено или первое, текущее не оплачено, поток не завершён, курс не скрыт, группа и курс живы) и
--   последний ответ пуст / есть и не LEFT / LEFT («Шықты» от куратора); pr_left_stream, pr_prev_stream — примеры.
-- логика: StudentProlongStatusRepository.findOpenCoursesForStudent (как open-payment-windows). juz40, origin/master.
-- время: окна сравниваются с now() в UTC
with me as (
    select u.id, 'PARENT' = any (u.roles) and not ('STUDENT' = any (u.roles)) as is_parent
      from users u where u.id = :user_id
),
w as (
    select g.stream_id, s.name as stream, s.is_course_finished, c.is_hide_from_student,
           g.deleted as group_deleted, c.deleted as course_deleted, gs.group_id,
           spd.id as window_id,
           (select prev.id from stream_payment_dates prev
             where prev.stream_id = g.stream_id and not prev.deleted
               and prev.payment_accessible_from < spd.payment_accessible_from
             order by prev.payment_accessible_from desc limit 1) as prev_id
      from me
      join groups_students gs on gs.user_id = me.id and gs.excluded_from_group_time is null
      join groups g on g.id = gs.group_id
      join streams s on s.id = g.stream_id
      left join courses c on c.id = g.course_id
      join stream_payment_dates spd
        on spd.stream_id = g.stream_id and not spd.deleted
       and spd.payment_accessible_from <= (now() at time zone 'utc')
       and spd.payment_accessible_to > (now() at time zone 'utc')
     where not me.is_parent
),
wp as (
    select w.*,
           exists (select 1 from student_group_monthly_payments m
                     join payment_histories ph on ph.id = m.payment_history_id
                    where m.student_id = :user_id and m.payment_date_id = w.window_id
                      and m.stream_id = w.stream_id and ph.status = 'SUCCESS'
                      and ph.old_payment_history_id is null) as this_paid,
           w.prev_id is null or exists (select 1 from student_group_monthly_payments m
                     join payment_histories ph on ph.id = m.payment_history_id
                    where m.student_id = :user_id and m.payment_date_id = w.prev_id
                      and m.stream_id = w.stream_id and ph.status = 'SUCCESS'
                      and ph.old_payment_history_id is null) as prev_ok,
           (select st.prolong_decision from student_prolong_statuses st
             where st.student_id = :user_id and st.group_id = w.group_id
               and st.stream_payment_date_id = w.window_id and not st.deleted
             order by st.created_at desc limit 1) as decision,
           not w.is_course_finished and not coalesce(w.is_hide_from_student, false)
             and not w.group_deleted and not coalesce(w.course_deleted, false) as course_ok
      from w
)
select me.is_parent,
       (select count(*) from wp) as pr_windows,
       (select count(*) from wp where wp.this_paid) as pr_paid,
       (select count(*) from wp where not wp.this_paid and not wp.prev_ok) as pr_prev_unpaid,
       (select min(wp.stream) from wp where not wp.this_paid and not wp.prev_ok) as pr_prev_stream,
       (select count(*) from wp where not wp.this_paid and wp.prev_ok and wp.course_ok
           and wp.decision is null) as pr_open,
       (select count(*) from wp where not wp.this_paid and wp.prev_ok and wp.course_ok
           and wp.decision is not null and wp.decision <> 'LEFT') as pr_answered,
       (select count(*) from wp where not wp.this_paid and wp.prev_ok and wp.course_ok
           and wp.decision = 'LEFT') as pr_left,
       (select min(wp.stream) from wp where not wp.this_paid and wp.prev_ok and wp.course_ok
           and wp.decision = 'LEFT') as pr_left_stream
  from me;
