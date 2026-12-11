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
--             только сотрудник (grantRefundCredit без заявки и платежа) — по 0-операции-носителю того же ученика
--             (lower(mail), ±5 мин от создания кредита, строка CREDIT на сумму кредита):
--               FORGIVEN_RESTORE — CREDIT_RESTORE: списанное вернули кредитом (restoreForgivenAsCredit, ADMIN);
--               MANUAL_SQL — CREDIT_RESTORE со строкой CORRECTION «ops:…»: начислен SQL-ом 1-01;
--               PAYMENT_TRANSFER — без grant_reason, только строка CREDIT: оплату другого ученика перенесли
--                 кредитом (transferPaymentAsCredit);
--               PAST_MONTH_CREDIT — без grant_reason, со SWAP_OUT: свежую оплату прошедшего месяца перевели в кредит
--                 (creditFreshPast);
--               STAFF_OTHER — носителя рядом нет;
--             DIRECT_SQL — источников и сотрудника нет, вставлен в БД (1-04).
--           Тратится REFUND_CREDIT как любой кредит: первый успешный чекаут (consumeUpTo), доступ не трогает.
-- логика: живой = consumed_at пуст и expires_at пуст или в будущем; поиск по student_id ИЛИ lower(mail),
--         как StudentCreditRepository.findUnconsumedOfStudent и burnedPrepayments; CreditType, StudentCreditService,
--         CommerceOperationsService (transferPaymentAsCredit, restoreForgivenAsCredit, creditFreshPast)
--         (juz40, origin/master 4c0fc6803a). Носитель ищется только для кредитов «только сотрудник»:
--         idx_payment_histories_lower_mail, idx_payment_allocations_payment_history.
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
            when sc.manager_id is null then 'DIRECT_SQL'
            when op.id is null then 'STAFF_OTHER'
            when op.grant_reason = 'CREDIT_RESTORE' and op.ops then 'MANUAL_SQL'
            when op.grant_reason = 'CREDIT_RESTORE' then 'FORGIVEN_RESTORE'
            when op.grant_reason is null and op.swap then 'PAST_MONTH_CREDIT'
            when op.grant_reason is null then 'PAYMENT_TRANSFER'
            else 'STAFF_OTHER' end as origin,
       sc.consumed_by_payment_id, sc.source_payment_id, sc.source_request_id,
       sc.manager_id is not null as has_manager
from student_credits sc
left join lateral (
    select ph.id, ph.grant_reason,
           exists (select 1 from payment_allocations o
                    where o.payment_history_id = ph.id and not o.deleted
                      and o.kind = 'CORRECTION' and o.note like 'ops:%') as ops,
           exists (select 1 from payment_allocations o
                    where o.payment_history_id = ph.id and not o.deleted and o.kind = 'SWAP_OUT') as swap
      from payment_histories ph
     where sc.type = 'REFUND_CREDIT' and sc.expires_at is null and sc.manager_id is not null
       and sc.source_request_id is null and sc.source_payment_id is null
       and lower(ph.mail) = lower(sc.mail) and ph.status = 'SUCCESS'
       and ph.created_at between sc.created_at - interval '5 minutes' and sc.created_at + interval '5 minutes'
       and exists (select 1 from payment_allocations pa
                    where pa.payment_history_id = ph.id and not pa.deleted
                      and pa.kind = 'CREDIT' and pa.paid = sc.amount)
     order by abs(extract(epoch from ph.created_at - sc.created_at))
     limit 1) op on true
where not sc.deleted
  and (sc.student_id = :student_id or lower(sc.mail) = lower(:email))
order by sc.created_at desc;
