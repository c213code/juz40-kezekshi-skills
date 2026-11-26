# Общее для раздела commerce-payments

Общие таблицы раздела (как они встречались в рабочих запросах):
- `payment_histories` — платежи и ссылки: `status` (`CREATED`/`SUCCESS`/`CANCELLED`), `deleted`, `total_price` (**строка**, не число), `type` (`KASPI`/`PAYBOX`), `grant_reason` (`LEGACY_MANUAL`, `MANUAL_V1`, `OTHER`, `FUNNEL`, `SERVICE`, `SPONSORED`, `PRE_ENTRY_ACCESS`), `prepayment_kind` (`RENEWAL`, `RENEWAL_REST`), `applied_credit`, `old_payment_history_id`, `refund_status`, `author_id`, `manager_id`, `payer_id`, `payer_role`, `payment_date`, `created_at`, `discount_user_detail_names`, `discount_user_detail_ids`, `kaspi_order_number`, `txn_id`, `payment_link`, `late_entry`, `mail`, `student_id`, `comment`.
- `payment_allocations` — леджер: `payment_history_id`, `stream_id`, `subject_id`, `billed_year`, `billed_month`, `kind` (`SURCHARGE`, `LADDER`, `CONCESSION`, `FLAT`, `SWAP_IN`, `SWAP_OUT`, `CREDIT`, `REFUND`, `MARKER`, `FORGIVEN`), `base`, `paid`, `origin` (`BACKFILL`), `note`, `deleted`.
- `stream_payment_dates` — окна оплаты потока: `stream_id`, `billed_year`, `billed_month`, `payment_accessible_from`, `payment_accessible_to` (UTC), `deleted`.
- `student_group_monthly_payments` (sgmp) — «окно оплачено»: `student_id`, `stream_id`, `payment_date_id`, `payment_history_id`, `payment_amount` (**varchar**), `deleted`, `version`.
- `student_credits` — баланс: `type` (`RENEWAL_PREPAYMENT`, `REFUND_CREDIT`), `amount`, `remaining`, `expires_at`, `consumed_at`, `consumed_by_payment_id`, `source_payment_id`, `source_request_id`, `burn_operation_id`, `mail`.
- `payment_histories_streams` (`payment_history_id`, `stream_id`, `created_at`, `updated_at`), `streams` (`type`, `year`, `month`, `price`, `name`, `short_name`, `is_active`), `commerce_requests` (`student_id`, `summary`, `status`), `payment_link_gifts` (`executed_payment_id`, `payment_history_id`, `manager_id`, `comment`, `deleted`), `discount_user_details`, `discounts`.

---
