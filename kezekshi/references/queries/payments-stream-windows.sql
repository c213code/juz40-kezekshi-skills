-- id: payments-stream-windows
-- params: :student_id
-- что даёт: по каждому потоку ученика (активная группа или связка с оплатой) — каждое окно оплаты:
--           закрыто ли, оплачено ли так, как считает карточка кабинета, и так, как считает доступ к урокам,
--           есть ли за месяц позиция в леджере, видит ли кабинет поток вообще.
-- логика: «Курс төленбеген» = closestNonPayedSpd в GroupRepository.getAllInfoByStudentId (paid_cabinet);
--         доступ к урокам = вью v_paid_windows (paid_view); позиции = PaymentAllocationRepository.accessPositions
--         без проверки снятия REVOKE (поэтому has_position — подсказка, а не приговор);
--         карточка в «Менің курстарым» = PaymentHistoryRepository.existsMainSuccessLink (cabinet_link). juz40, origin/master.
-- время: окна выводятся по Алматы (+5), сравнение с now() в UTC
with st as (
    select g.stream_id
      from groups_students gs
      join groups g on g.id = gs.group_id
     where gs.user_id = :student_id and gs.excluded_from_group_time is null
    union
    select x.stream_id
      from payment_histories_streams x
      join payment_histories ph on ph.id = x.payment_history_id
     where ph.student_id = :student_id and ph.status = 'SUCCESS'
),
pos as (
    select pa.stream_id, pa.billed_year * 12 + pa.billed_month as ym
      from payment_allocations pa
      join payment_histories ph on ph.id = pa.payment_history_id and ph.status = 'SUCCESS'
     where ph.student_id = :student_id and pa.stream_id is not null and pa.billed_year is not null
       and pa.kind not in ('FORGIVEN', 'CREDIT', 'MARKER')
     group by 1, 2
    having sum(pa.paid) > 0
        or bool_or(pa.kind = 'SURCHARGE' and ph.grant_reason in
                   ('LATE_ENTRY_TEST', 'GROUP_TRANSFER', 'SELECTION', 'SPONSORED', 'SERVICE', 'OTHER'))
)
select s.name as stream, s.type as stream_type,
       exists (select 1 from groups_students gs join groups g on g.id = gs.group_id
                where gs.user_id = :student_id and g.stream_id = s.id
                  and gs.excluded_from_group_time is null) as in_group,
       exists (select 1 from payment_histories ph
                 join payment_histories_streams x on x.payment_history_id = ph.id
                where ph.student_id = :student_id and x.stream_id = s.id and ph.status = 'SUCCESS'
                  and ph.old_payment_history_id is null and not coalesce(ph.deleted, false)) as cabinet_link,
       (select count(*) from pos where pos.stream_id = s.id) as stream_positions,
       spd.billed_year, spd.billed_month,
       spd.payment_accessible_from + interval '5 hour' as window_from_almaty,
       spd.payment_accessible_to + interval '5 hour' as window_to_almaty,
       spd.payment_accessible_to < (now() at time zone 'utc') as closed,
       exists (select 1 from student_group_monthly_payments m
                 join payment_histories ph on ph.id = m.payment_history_id
                where m.payment_date_id = spd.id and m.student_id = :student_id
                  and ph.student_id = :student_id and ph.status = 'SUCCESS'
                  and ph.old_payment_history_id is null) as paid_cabinet,
       exists (select 1 from v_paid_windows v
                where v.student_id = :student_id and v.payment_date_id = spd.id) as paid_view,
       exists (select 1 from pos where pos.stream_id = s.id
                  and pos.ym = spd.billed_year * 12 + spd.billed_month) as has_position,
       coalesce((spd.billed_year * 12 + spd.billed_month)
                < (select min(pos.ym) from pos where pos.stream_id = s.id), false) as before_first_position
from st
join streams s on s.id = st.stream_id
left join stream_payment_dates spd on spd.stream_id = s.id and not coalesce(spd.deleted, false)
order by s.name, spd.payment_accessible_from;
