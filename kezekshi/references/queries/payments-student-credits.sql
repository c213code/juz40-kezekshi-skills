-- id: payments-student-credits
-- params: :student_id — id ученика; :email — его логин (почта), сравнивается без учёта регистра
-- что даёт: все кредиты ученика (бронь, предоплата продления, кредит возврата) и чем каждый закончился:
--           LIVE — живой, зачтётся следующей ссылкой; EXPIRED_WAITING_BURN — срок прошёл, шедулер сожжёт в :15;
--           SPENT — зачтён платежом; BURNED — сгорел (можно «Қолдану»); CLOSED_OTHER — погашен вне кода или форточкой;
--           origin — откуда кредит: BOOKING / RENEWAL_PREPAYMENT — тип как есть; у REFUND_CREDIT по полям источника:
--             REVIVED_PREPAYMENT — есть срок: сгоревшую предоплату продления применили «Қолдану» (reviveBurned),
--               сгорит снова в срок, как предоплата; остальные REFUND_CREDIT бессрочны:
--             CREDIT_SHARE_REFUND — заявка и платёж: возвращена доля платежа, оплаченная кредитом (grantCreditShareRefund);
--             MANAGER_REFUND — только заявка: менеджерский возврат кредитом (grantRefundCredit);
--             RENEWAL_EXCESS — только платёж: излишек предоплаты после оплаты остатка продления (secureRenewalExcess);
--             MANUAL_GRANT — только сотрудник: начислен SQL-ом (1-01); DIRECT_SQL — источников нет, вставлен в БД (1-04).
--           Тратится REFUND_CREDIT как любой кредит: первый успешный чекаут (consumeUpTo), доступ не трогает.
-- логика: живой = consumed_at пуст и expires_at пуст или в будущем; поиск по student_id ИЛИ lower(mail),
--         как StudentCreditRepository.findUnconsumedOfStudent и burnedPrepayments; CreditType, StudentCreditService
--         (juz40, origin/master 4c0fc6803a)
-- время: даты выводятся по Алматы (+5)
select sc.id as credit_id, sc.type, sc.amount, sc.remaining,
       sc.created_at + interval '5 hour' as created_almaty,
       sc.expires_at + interval '5 hour' as expires_almaty,
       sc.consumed_at + interval '5 hour' as consumed_almaty,
       case when sc.consumed_at is null
                 and (sc.expires_at is null or sc.expires_at > (now() at time zone 'utc')) then 'LIVE'
            when sc.consumed_at is null then 'EXPIRED_WAITING_BURN'
            when sc.consumed_by_payment_id is not null then 'SPENT'
            when sc.burn_operation_id is not null then 'BURNED'
            else 'CLOSED_OTHER' end as status,
       case when sc.type <> 'REFUND_CREDIT' then sc.type
            when sc.expires_at is not null then 'REVIVED_PREPAYMENT'
            when sc.source_request_id is not null and sc.source_payment_id is not null then 'CREDIT_SHARE_REFUND'
            when sc.source_request_id is not null then 'MANAGER_REFUND'
            when sc.source_payment_id is not null then 'RENEWAL_EXCESS'
            when sc.manager_id is not null then 'MANUAL_GRANT'
            else 'DIRECT_SQL' end as origin,
       sc.consumed_by_payment_id, sc.source_payment_id, sc.source_request_id,
       sc.manager_id is not null as has_manager
from student_credits sc
where not sc.deleted
  and (sc.student_id = :student_id or lower(sc.mail) = lower(:email))
order by sc.created_at desc;
