-- id: payments-by-contact
-- params: :contact — почта (как в username) или телефон в виде +7XXXXXXXXXX из обращения
-- что даёт: успешные платежи за 90 дней (сумма > 0, не платёж-замена), где эта почта или телефон стоит в самом
--           платеже (payment_histories.mail, phone_number — их вводят при создании ссылки) или это логин или
--           телефон аккаунта, на который платёж записан. По строке: paid_at (UTC), amount (₸), kaspi_order
--           («—», если не Kaspi), account — логин аккаунта, на который записан платёж; own — это аккаунт с этой
--           почтой или телефоном; streams — потоки платежа («ағымсыз», если связки нет); account_studies —
--           тот аккаунт сейчас в живой группе одного из этих потоков (перенос лишит его курса, 2-14).
--           Сверху чужие аккаунты (own = false), внутри — от новых к старым.
-- логика: деньги привязаны к payment_histories.student_id; ссылку, выписанную на чужой логин, оплачивают
--         на тот аккаунт (1-12, 1-13, 2-14). total_price — varchar, сумма считается как в миграции
--         2026/10/05/002 (backfill-ledger-history). juz40, origin/master.
-- время: paid_at = coalesce(payment_date, created_at) в UTC, Алматы +5
with acc as (
    select u.id from users u where lower(u.username) = lower(:contact) or u.phone_number = :contact
),
p as (
    select ph.id, ph.student_id, coalesce(ph.payment_date, ph.created_at) as paid_at,
           case when replace(ph.total_price, ' ', '') ~ '^[0-9]+([.,][0-9]+)?$'
                then replace(replace(ph.total_price, ' ', ''), ',', '.')::numeric else 0 end as amount,
           ph.kaspi_order_number
      from payment_histories ph
     where ph.status = 'SUCCESS' and not coalesce(ph.deleted, false) and ph.old_payment_history_id is null
       and coalesce(ph.payment_date, ph.created_at) > (now() at time zone 'utc') - interval '90 days'
       and (lower(ph.mail) = lower(:contact) or ph.phone_number = :contact
            or ph.student_id in (select acc.id from acc))
)
select p.paid_at, p.amount,
       coalesce(cast(p.kaspi_order_number as text), '—') as kaspi_order,
       a.username as account,
       coalesce(lower(a.username) = lower(:contact) or a.phone_number = :contact, false) as own,
       coalesce((select string_agg(s.name, ', ' order by s.name)
                   from payment_histories_streams x join streams s on s.id = x.stream_id
                  where x.payment_history_id = p.id), 'ағымсыз') as streams,
       exists (select 1 from payment_histories_streams x
                 join groups g on g.stream_id = x.stream_id and not g.deleted
                 join groups_students gs on gs.group_id = g.id and gs.user_id = p.student_id
                                        and gs.excluded_from_group_time is null
                where x.payment_history_id = p.id) as account_studies
  from p
  join users a on a.id = p.student_id
 where p.amount > 0
 order by own, p.paid_at desc;
