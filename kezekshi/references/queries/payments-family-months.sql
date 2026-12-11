-- id: payments-family-months
-- params: :student_id — id ученика из student-by-contact
-- что даёт: одна строка — какие направления (SMART, JUNIOR, TURBO, JUNIOR_PRO) уже оплачены ученику
--           с текущего месяца (по Алматы) и дальше; правило «бір айда бір бағыт» проверяется по ним:
--           paid_months — сколько таких месяцев;
--           fam_month (месяц по-казахски строчными), fam_year, fam_type, fam_stream — самый ранний из них,
--             его направление и поток
--             (одна строка оплаты, первая по месяцу и имени потока);
--           mixed_months — месяцев, где оплачено больше одного направления; mix_month, mix_year — первый из них.
--             Такой месяц собирается только формой ADMIN «Төлемді түзету» (гостевые предметы SMART в месяце JUNIOR:
--             орыс тілі, орыс әдебиеті, геометрия — commerce.family-substitutions, канал PAYMENT_FORM).
-- логика: оплаченное — как вторая часть PaymentHistoryRepository.findPaidSubjectsByBilledMonth:
--         student_group_monthly_payments → платёж SUCCESS без old_payment_history_id, предоплата только
--         RENEWAL_SECURED, grant_reason не PRE_ENTRY_ACCESS, поток не завершён и семейного типа
--         (CohortStreamUtils.FAMILY_TYPES); творческие и пробные потоки (ШЫҒАРМАШЫЛЫҚ, ПРОБНЫЙ в имени) не считаются,
--         как FamilyPolicy.Item.inMonthFamily и фильтр hasTrialToken. Первая часть того запроса (месяц по когорте
--         для платежей без строк окна) здесь не повторена. juz40, origin/master.
-- время: текущий месяц по Алматы (UTC +5)
with cur as (
    select extract(year from (now() at time zone 'utc') + interval '5 hour')::int * 12
         + extract(month from (now() at time zone 'utc') + interval '5 hour')::int as ym
),
paid as (
    select distinct spd.billed_year * 12 + spd.billed_month as ym,
           spd.billed_year, spd.billed_month, s.type, s.name
      from student_group_monthly_payments m
      join payment_histories ph on ph.id = m.payment_history_id
      join streams s on s.id = m.stream_id
      join stream_payment_dates spd on spd.id = m.payment_date_id
     where ph.student_id = :student_id
       and not coalesce(m.deleted, false)
       and ph.status = 'SUCCESS'
       and ph.old_payment_history_id is null
       and (ph.prepayment_kind is null or ph.prepayment_kind = 'RENEWAL_SECURED')
       and (ph.grant_reason is null or ph.grant_reason <> 'PRE_ENTRY_ACCESS')
       and not s.is_course_finished
       and s.type in ('SMART', 'JUNIOR', 'TURBO', 'JUNIOR_PRO')
       and upper(s.name) not like '%ШЫҒАРМАШЫЛЫҚ%'
       and upper(s.name) not like '%ПРОБНЫЙ%'
       and spd.billed_year is not null and spd.billed_month is not null
       and spd.billed_year * 12 + spd.billed_month >= (select ym from cur)
),
first_paid as (
    select * from paid order by ym, name limit 1
),
mixed as (
    select ym, min(billed_year) as billed_year, min(billed_month) as billed_month
      from paid
     group by ym
    having count(distinct type) > 1
),
first_mixed as (
    select * from mixed order by ym limit 1
)
select (select count(distinct ym) from paid) as paid_months,
       case f.billed_month when 1 then 'қаңтар' when 2 then 'ақпан' when 3 then 'наурыз' when 4 then 'сәуір'
            when 5 then 'мамыр' when 6 then 'маусым' when 7 then 'шілде' when 8 then 'тамыз'
            when 9 then 'қыркүйек' when 10 then 'қазан' when 11 then 'қараша' when 12 then 'желтоқсан' end as fam_month,
       f.billed_year as fam_year,
       f.type as fam_type,
       f.name as fam_stream,
       (select count(*) from mixed) as mixed_months,
       case x.billed_month when 1 then 'қаңтар' when 2 then 'ақпан' when 3 then 'наурыз' when 4 then 'сәуір'
            when 5 then 'мамыр' when 6 then 'маусым' when 7 then 'шілде' when 8 then 'тамыз'
            when 9 then 'қыркүйек' when 10 then 'қазан' when 11 then 'қараша' when 12 then 'желтоқсан' end as mix_month,
       x.billed_year as mix_year
from (select 1) one
left join first_paid f on true
left join first_mixed x on true;
