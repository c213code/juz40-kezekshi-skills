-- id: parents-offer-failures
-- params: нет
-- что даёт: подпись оферты за последние 24 часа по всем родителям: сколько родителей подписали и сколько
--           получили FAILED без кода (отказ на стороне eGov / Sigex) или с нашим кодом. Норма — FAILED без кода
--           у 10–20 % от числа подписавших; если таких больше, чем подписавших, это массовый сбой.
-- время: окно считается в UTC
select count(distinct a.parent_id) filter (where a.status = 'SIGNED') as signed_parents,
       count(distinct a.parent_id) filter (where a.status = 'FAILED' and a.failure_code is null) as failed_no_code_parents,
       count(distinct a.parent_id) filter (where a.failure_code is not null) as failed_with_code_parents,
       string_agg(distinct a.failure_code, ', ') as codes,
       max(a.created_at) filter (where a.status = 'SIGNED') + interval '5 hours' as last_signed_almaty
from parent_offer_attempts a
where not a.deleted and a.created_at > (now() at time zone 'utc') - interval '24 hours';
