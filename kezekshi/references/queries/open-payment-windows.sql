-- id: open-payment-windows
-- params: :student_id
-- что даёт: по каждой группе ученика — открыто ли сейчас окно оплаты, оплачено ли прошлое и текущее окно,
--           последний ответ на опрос продления и флаги, из-за которых курс не попадает в опрос.
-- логика та же, что в StudentProlongStatusRepository.findOpenCoursesForStudent (juz40, origin/master).
-- время: окна сравниваются с now() в UTC, как в соседних плейбуках; Алматы +5
with g as (
    select gs.group_id, g.stream_id, g.deleted as group_deleted,
           s.name as stream, s.is_course_finished,
           c.id as course_id, c.deleted as course_deleted, c.is_hide_from_student,
           coalesce(c.subject_id, s.subject_id) as subject_id
    from groups_students gs
    join groups g on g.id = gs.group_id
    join streams s on s.id = g.stream_id
    left join courses c on c.id = g.course_id
    where gs.user_id = :student_id
      and gs.excluded_from_group_time is null
),
w as (
    select g.*,
           spd.id as window_id, spd.payment_accessible_from as window_from, spd.payment_accessible_to as window_to,
           (select prev.id from stream_payment_dates prev
             where prev.stream_id = g.stream_id and not prev.deleted
               and prev.payment_accessible_from < spd.payment_accessible_from
             order by prev.payment_accessible_from desc limit 1) as previous_window_id
    from g
    left join stream_payment_dates spd
           on spd.stream_id = g.stream_id and not spd.deleted
          and spd.payment_accessible_from <= (now() at time zone 'utc')
          and spd.payment_accessible_to > (now() at time zone 'utc')
)
select w.stream, sub.name_kz as subject,
       w.window_from, w.window_to,
       w.window_id is not null as window_open,
       w.previous_window_id is null as first_window,
       exists (select 1 from student_group_monthly_payments m
                 join payment_histories ph on ph.id = m.payment_history_id
                where m.student_id = :student_id and m.payment_date_id = w.previous_window_id
                  and m.stream_id = w.stream_id and ph.status = 'SUCCESS'
                  and ph.old_payment_history_id is null) as previous_paid,
       exists (select 1 from student_group_monthly_payments m
                 join payment_histories ph on ph.id = m.payment_history_id
                where m.student_id = :student_id and m.payment_date_id = w.window_id
                  and m.stream_id = w.stream_id and ph.status = 'SUCCESS'
                  and ph.old_payment_history_id is null) as this_paid,
       (select st.prolong_decision from student_prolong_statuses st
         where st.student_id = :student_id and st.group_id = w.group_id
           and st.stream_payment_date_id = w.window_id and not st.deleted
         order by st.created_at desc limit 1) as decision,
       w.is_course_finished, w.is_hide_from_student, w.group_deleted, w.course_deleted
from w
left join subjects sub on sub.id = w.subject_id
order by w.window_id is null, w.stream;
