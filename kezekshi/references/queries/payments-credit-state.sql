-- id: payments-credit-state
-- params: :student_id — id ученика; :email — его логин (почта), сравнивается без учёта регистра
-- что даёт: одна строка — живой кредит, сумма CREDIT-строк леджера (должны совпадать, DM-6),
--           открытые ссылки (в т.ч. с зачётом кредита), открытые заявки, нетто списанного (FORGIVEN) и число сгоревших кредитов.
-- логика: StudentCreditService.liveCredits, PaymentAllocationRepository.forgivenPositions / forgivenRestoredWithoutPosition
--         (juz40, origin/master). forgiven_net — оценка: «деньги без позиции» (ORPHAN) сюда не входят,
--         точную сумму к возврату даёт GET /v1/manager/commerce-requests/desk/forgiven.
-- время: now() в UTC
select
    (select coalesce(sum(sc.remaining), 0) from student_credits sc
      where not sc.deleted and sc.consumed_at is null
        and (sc.expires_at is null or sc.expires_at > (now() at time zone 'utc'))
        and (sc.student_id = :student_id or lower(sc.mail) = lower(:email))) as live_credit,
    (select coalesce(sum(pa.paid), 0) from payment_allocations pa
       join payment_histories ph on ph.id = pa.payment_history_id
      where pa.kind = 'CREDIT' and not pa.deleted and ph.status = 'SUCCESS' and not coalesce(ph.deleted, false)
        and (ph.student_id = :student_id or lower(ph.mail) = lower(:email))) as ledger_credit,
    (select count(*) from payment_histories ph
      where ph.status = 'CREATED' and not coalesce(ph.deleted, false)
        and (ph.student_id = :student_id or lower(ph.mail) = lower(:email))) as open_links,
    (select count(*) from payment_histories ph
      where ph.status = 'CREATED' and not coalesce(ph.deleted, false) and coalesce(ph.applied_credit, 0) > 0
        and (ph.student_id = :student_id or lower(ph.mail) = lower(:email))) as open_links_with_credit,
    (select count(*) from commerce_requests cr
      where cr.student_id = :student_id and not cr.deleted
        and cr.status in ('WAITING', 'AWAITING_PAYMENT')) as open_requests,
    (select coalesce(sum(pa.paid), 0) from payment_allocations pa
       join payment_histories ph on ph.id = pa.payment_history_id
      where pa.kind = 'FORGIVEN' and not pa.deleted and ph.status = 'SUCCESS'
        and ph.student_id = :student_id) as forgiven_net,
    (select count(*) from student_credits sc
      where not sc.deleted and sc.consumed_at is not null and sc.consumed_by_payment_id is null
        and sc.burn_operation_id is not null
        and (sc.student_id = :student_id or lower(sc.mail) = lower(:email))) as burned_credits;
