-- id: groups-cabinet-visibility
-- params: :student_id — id ученика из student-by-contact
-- что даёт: по потоку на строку (живая группа, связка с успешной оплатой или деньги в леджере) — почему курс
--           виден или не виден в «Менің курстарым»; первой идёт строка с самой важной проблемой (problem):
--           1_no_link_paid — денег на потоке > 0, а связки платёж–поток нет: кабинет курс не видит (2-17, правка А);
--           2_not_in_group — связка есть, а живой группы потока нет: уроков нет, нужно посадить в группу (3-11);
--           3_window_mismatch — есть начавшиеся окна, которые доступ (v_paid_windows) считает оплаченными, а кабинет —
--             нет: отметка окна на платеже замены потока или доплате V1 (old_payment_history_id), на платеже без
--             student_id ученика (2-03, 2-17 исход 3); метка месяца серая или «Курс төленбеген» при открытых уроках;
--           4_future_month — по счёту кабинета оплаченные начавшиеся окна закрылись (или их нет), а оплачено будущее
--             окно (оплачен не тот месяц; в разрыве между окнами тоже сюда);
--           5_finished_paid — поток завершён (is_course_finished, курс в «Архивтегі курстар»), а оплата на текущее
--             или будущее окно есть (3-20);
--           6_no_money — ученик в группе, но ни связки, ни денег на потоке нет (заменён, перенесён, не оплачен);
--           7_unpaid_now — связка и группа есть, а все оплаченные по счёту кабинета окна закрылись и будущих нет;
--           8_ok — связка, группа и текущая оплата по счёту кабинета есть: карточка должна быть (кеш кабинета 15 минут);
--           9_finished — старый завершённый поток без текущей оплаты (архив, норма);
--           9_gone — ни группы, ни связки, ни денег (деньги ушли переносом): кабинет его не покажет, и это верно.
--           money — нетто денег по потоку в леджере (без FORGIVEN, CREDIT, MARKER), link_candidates — успешных
--           основных платежей ученика с положительной строкой леджера по потоку, link_payment_id — такой платёж,
--           если он один (его и связывает правка); paid_through — конец последнего начавшегося окна, оплаченного по
--           счёту кабинета; next_paid_from — начало ближайшего такого окна в будущем; mismatch_windows — число окон
--           3_window_mismatch.
-- логика: карточка = PaymentHistoryRepository.existsMainSuccessLink + живая строка группы
--         (GroupRepository.getAllInfoByStudentId); «оплачено по счёту кабинета» = отметка окна ученика на
--         SUCCESS-платеже с student_id ученика и пустым old_payment_history_id (CTE closestNonPayedSpd, как paid_cabinet
--         в payments-stream-windows); доступ к урокам — вью v_paid_windows. juz40 origin/master.
-- время: paid_through, next_paid_from в UTC, Алматы +5
with st as (
    select g.stream_id
      from groups_students gs join groups g on g.id = gs.group_id
     where gs.user_id = :student_id and gs.excluded_from_group_time is null and not g.deleted
    union
    select x.stream_id
      from payment_histories_streams x join payment_histories ph on ph.id = x.payment_history_id
     where ph.student_id = :student_id and ph.status = 'SUCCESS'
    union
    select pa.stream_id
      from payment_allocations pa join payment_histories ph on ph.id = pa.payment_history_id
     where ph.student_id = :student_id and ph.status = 'SUCCESS' and pa.stream_id is not null
),
cand as (
    select pa.stream_id, ph.id
      from payment_allocations pa
      join payment_histories ph on ph.id = pa.payment_history_id
     where ph.student_id = :student_id and ph.status = 'SUCCESS' and ph.old_payment_history_id is null
       and not coalesce(ph.deleted, false) and not pa.deleted and pa.paid > 0
     group by pa.stream_id, ph.id
),
cab as (
    -- окна, оплаченные по счёту кабинета
    select distinct spd.stream_id, spd.id, spd.payment_accessible_from, spd.payment_accessible_to
      from stream_payment_dates spd
      join student_group_monthly_payments m on m.payment_date_id = spd.id and m.student_id = :student_id
      join payment_histories ph on ph.id = m.payment_history_id
     where ph.student_id = :student_id and ph.status = 'SUCCESS' and ph.old_payment_history_id is null
       and not coalesce(spd.deleted, false)
),
s as (
    select s.id as stream_id, s.name as stream, coalesce(s.is_course_finished, false) as is_course_finished,
           exists (select 1 from groups_students gs join groups g on g.id = gs.group_id
                    where gs.user_id = :student_id and g.stream_id = s.id
                      and gs.excluded_from_group_time is null and not g.deleted) as in_group_now,
           exists (select 1 from payment_histories ph
                     join payment_histories_streams x on x.payment_history_id = ph.id
                    where ph.student_id = :student_id and x.stream_id = s.id and ph.status = 'SUCCESS'
                      and ph.old_payment_history_id is null and not coalesce(ph.deleted, false)) as cabinet_link,
           coalesce((select sum(pa.paid) from payment_allocations pa
                       join payment_histories ph on ph.id = pa.payment_history_id
                      where ph.student_id = :student_id and ph.status = 'SUCCESS' and pa.stream_id = s.id
                        and not pa.deleted and pa.kind not in ('FORGIVEN', 'CREDIT', 'MARKER')), 0) as money,
           (select count(*) from cand where cand.stream_id = s.id) as link_candidates,
           (select case when count(*) = 1 then min(cand.id::text) end from cand where cand.stream_id = s.id)
               as link_payment_id,
           (select max(c.payment_accessible_to) from cab c
             where c.stream_id = s.id and c.payment_accessible_from <= (now() at time zone 'utc')) as paid_through,
           (select min(c.payment_accessible_from) from cab c
             where c.stream_id = s.id and c.payment_accessible_from > (now() at time zone 'utc')) as next_paid_from,
           (select count(distinct v.payment_date_id) from v_paid_windows v
             where v.student_id = :student_id and v.stream_id = s.id
               and v.payment_accessible_from <= (now() at time zone 'utc')
               and not exists (select 1 from cab c where c.id = v.payment_date_id)) as mismatch_windows
      from st
      join streams s on s.id = st.stream_id
)
select s.*,
       case when not s.cabinet_link and s.money > 0 then '1_no_link_paid'
            when s.cabinet_link and not s.in_group_now and not s.is_course_finished then '2_not_in_group'
            when s.cabinet_link and s.mismatch_windows > 0 then '3_window_mismatch'
            when s.cabinet_link and s.next_paid_from is not null
                 and coalesce(s.paid_through < (now() at time zone 'utc'), true) then '4_future_month'
            when s.is_course_finished and (s.paid_through >= (now() at time zone 'utc') or s.next_paid_from is not null)
                then '5_finished_paid'
            when not s.cabinet_link and s.in_group_now then '6_no_money'
            when not s.cabinet_link then '9_gone'
            when s.is_course_finished then '9_finished'
            when coalesce(s.paid_through < (now() at time zone 'utc'), true) then '7_unpaid_now'
            else '8_ok' end as problem
from s
order by problem, s.stream;
