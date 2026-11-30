-- id: groups-stream-access
-- params: :student_id — id ученика из student-by-contact
-- что даёт: по каждому потоку ученика (из групп и из оплат) — сидит ли он сейчас в живой группе, когда исключён
--           последний раз, есть ли «связка» успешной оплаты с потоком (без неё курс не виден в «Менің курстарым»,
--           условие GroupRepository.getAllInfoByStudentId) и какие месяцы потока оплачены или подарены.
-- время: last_excluded в UTC, Алматы +5; paid_months — расчётные месяцы окон (billed), ГГГГ-ММ
with st as (
    select g.stream_id from groups_students gs join groups g on g.id = gs.group_id where gs.user_id = :student_id
    union
    select phs.stream_id from payment_histories_streams phs
      join payment_histories ph on ph.id = phs.payment_history_id
     where ph.student_id = :student_id
)
select s.id as stream_id, s.name as stream,
       (select string_agg(distinct sub.name_kz, ', ') from courses c join subjects sub on sub.id = c.subject_id
         where c.stream_id = s.id and not c.deleted) as subject,
       s.is_course_finished,
       exists (select 1 from groups_students gs join groups g on g.id = gs.group_id
                where gs.user_id = :student_id and g.stream_id = s.id
                  and gs.excluded_from_group_time is null and not g.deleted) as in_group_now,
       (select max(gs.excluded_from_group_time) from groups_students gs join groups g on g.id = gs.group_id
         where gs.user_id = :student_id and g.stream_id = s.id) as last_excluded,
       exists (select 1 from payment_histories ph
                 join payment_histories_streams phs on phs.payment_history_id = ph.id
                where ph.student_id = :student_id and phs.stream_id = s.id
                  and ph.status = 'SUCCESS' and ph.old_payment_history_id is null) as cabinet_link,
       (select string_agg(distinct spd.billed_year || '-' || lpad(spd.billed_month::text, 2, '0'), ' ')
          from student_group_monthly_payments m
          join stream_payment_dates spd on spd.id = m.payment_date_id
          join payment_histories ph on ph.id = m.payment_history_id
         where m.student_id = :student_id and m.stream_id = s.id and not m.deleted
           and ph.status = 'SUCCESS' and ph.old_payment_history_id is null) as paid_months
from st
join streams s on s.id = st.stream_id
order by subject, s.name;
