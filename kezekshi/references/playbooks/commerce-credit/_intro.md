# Общее для раздела commerce-credit

Источник: месячное дежурство, обращения 0–257 (28.10–23.11.2026). Все id, почты, телефоны и имена заменены заглушками. Хост API `https://api.juz40-edu.kz` взят из материала. Токен всегда передаётся как `$TOKEN`, его значение в чат не вставлять.

Общее для раздела:
- Баланс ученика — это строки `student_credits` (колонки: `id, created_at, updated_at, deleted, version, mail, student_id, type, amount, remaining, expires_at, source_payment_id, source_request_id, manager_id, consumed_at, consumed_by_payment_id, burn_operation_id`). `mail` NOT NULL, `source_*`, `manager_id`, `expires_at` nullable. Типы в материале: `REFUND_CREDIT` (бессрочный, доступ не трогает), `RENEWAL_PREPAYMENT` (предоплата, сгорает), `BOOKING`.
- Леджер — `payment_allocations` (`payment_history_id, stream_id, subject_id, billed_year, billed_month, kind, base, paid, origin, note`). Виды `kind` в материале: `LADDER, SWAP_IN, SWAP_OUT, REFUND, CORRECTION, CREDIT, FORGIVEN, CONCESSION`.
- Правило в `StudentCreditService`: сумма CREDIT-строк леджера ученика равна живому остатку его кредитов.
- Проверка, что подключение боевое: `select count(*) from groups where id = '<prod_marker_group_id>';` → 1.

---
