-- id: parents-offer-attempts
-- params: :parent_id — id родителя (у ученика это users.parent_id)
-- что даёт: подписана ли оферта (sigex_signed, manual_signed), корректен ли ИИН в профиле родителя
--           (iin_valid: 12 цифр, месяц 01–12, день 01–31, контрольная цифра), и попытки за 3 дня по порядку:
--           статус, код ошибки, способ (EGOV / CMS), совпадает ли ИИН попытки с профилем. Сам ИИН не выводится.
-- логика: ParentOfferAppService.start / egovStatus / submitCms, ParentOfferEgovService.inspect (juz40, origin/master)
-- время: в базе UTC, *_almaty уже +5
with p as (
    select u.id, u.iin, u.deleted from users u where u.id = :parent_id
),
c as (
    select p.*,
           p.iin ~ '^\d{12}$' as fmt,
           case when p.iin ~ '^\d{12}$' then
               (select sum(substr(p.iin, i, 1)::int * i) % 11 from generate_series(1, 11) i) end as s1,
           case when p.iin ~ '^\d{12}$' then
               (select sum(substr(p.iin, i, 1)::int * ((i + 1) % 11 + 1)) % 11 from generate_series(1, 11) i) end as s2
    from p
)
select c.deleted as parent_deleted,
       c.iin is not null as has_iin,
       c.fmt and substr(c.iin, 3, 2) between '01' and '12' and substr(c.iin, 5, 2) between '01' and '31'
         and (case when c.s1 < 10 then c.s1 when c.s2 < 10 then c.s2 end) = substr(c.iin, 12, 1)::int as iin_valid,
       exists (select 1 from parent_offer_signatures s
                where s.parent_id = c.id and not s.deleted and s.sigex_sign_id is not null) as sigex_signed,
       exists (select 1 from parent_offer_signatures s
                where s.parent_id = c.id and not s.deleted and s.created_by is not null) as manual_signed,
       (select count(*) from parent_offer_attempts a
         where a.parent_id = c.id and not a.deleted and a.created_at > (now() at time zone 'utc') - interval '3 days') as attempts_3d,
       (select string_agg(a.status || coalesce(':' || a.failure_code, '')
                          || case when a.operation_id is null then ' CMS' else ' EGOV' end
                          || case when a.iin = c.iin then '' else ' iin≠профиль' end
                          || ' @' || to_char(a.created_at + interval '5 hours', 'DD.MM HH24:MI'), ', ' order by a.created_at)
          from parent_offer_attempts a
         where a.parent_id = c.id and not a.deleted and a.created_at > (now() at time zone 'utc') - interval '3 days') as attempts
from c;
