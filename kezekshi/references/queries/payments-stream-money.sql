-- id: payments-stream-money
-- params: :student_id — id ученика из student-by-contact
-- что даёт: одна строка — что будет с деньгами, если снять ученика с потока или месяца:
--           streams_in_group — потоков, где ученик сейчас в живой группе;
--           streams_money — потоков, где за текущий и будущие месяцы (по Алматы) в леджере лежат деньги (нетто > 0,
--             без FORGIVEN, CREDIT, MARKER); money_total — их сумма, ₸; money_stream — пример такого потока;
--           not_family — потоков ученика в живой группе с типом не SMART, JUNIOR, TURBO (SMART PRO), JUNIOR_PRO: revoke их
--             не снимает (CohortStreamUtils.FAMILY_TYPES, ManagerEnrollService.revoke; 3-15, тип TOEFL и др.).
-- логика: снятие с деньгами на потоке revoke блокирует, деньги уходят кредитом или возвратом только формой
--         «Төлемді түзету» (ADMIN). juz40 origin/master.
-- время: текущий месяц — по Алматы (now() + 5 часов)
with cur as (
    select cast(extract(year from (now() at time zone 'utc') + interval '5 hour') as integer) * 12
         + cast(extract(month from (now() at time zone 'utc') + interval '5 hour') as integer) as ym
),
m as (
    select s.name as stream, sum(pa.paid) as money
      from payment_allocations pa
      join payment_histories ph on ph.id = pa.payment_history_id
      join streams s on s.id = pa.stream_id
     where ph.student_id = :student_id and ph.status = 'SUCCESS' and not pa.deleted
       and pa.kind not in ('FORGIVEN', 'CREDIT', 'MARKER') and pa.billed_year is not null
       and pa.billed_year * 12 + pa.billed_month >= (select ym from cur)
     group by s.name
    having sum(pa.paid) > 0
),
g as (
    select distinct s.id, s.type
      from groups_students gs
      join groups g on g.id = gs.group_id
      join streams s on s.id = g.stream_id
     where gs.user_id = :student_id and gs.excluded_from_group_time is null and not g.deleted
)
select (select count(*) from g) as streams_in_group,
       (select count(*) from m) as streams_money,
       (select coalesce(sum(money), 0) from m) as money_total,
       (select min(stream) from m) as money_stream,
       (select count(*) from g where coalesce(g.type, '') not in ('SMART', 'JUNIOR', 'TURBO', 'JUNIOR_PRO')) as not_family;
