# Общее для раздела groups-access

Опорные таблицы, которые встречаются почти в каждом случае ниже (по запросам, реально выполненным в материале):
- `groups` — `id, name, description, curator_id, stream_id, course_id, deleted, created_at`. Группа обычно называется по куратору («<имя> тобы»); группа «Зерттеу» — без куратора.
- `groups_students` — `group_id, user_id, added_to_group_time, excluded_from_group_time, added_by, excluded_by, created_at, updated_at, level, completed_at`. Первичный ключ `(group_id, user_id)`. Исключение не удаляет строку, а заполняет `excluded_from_group_time`.
- `streams` — `id, name, type, year, month, price, is_active, is_course_finished, is_only_logged, start_date, deleted`.
- `progresses` — `student_id, group_id, lesson_id, course_id, theme_id, status, score, is_total_result, finish_time, deleted`; `lessons.theme_id` → `themes.month, themes.course_id, themes.start_time`.
- Платёжная часть: `payment_histories` (`student_id, author_id, manager_id, status, total_price, grant_reason, applied_credit, type, mail, old_payment_history_id`), `payment_allocations` (`payment_history_id, stream_id, kind, paid, base, billed_year, billed_month`), `payment_histories_streams` (`payment_history_id, stream_id`), `stream_payment_dates` (окна оплаты), `student_group_monthly_payments` (`stream_id, student_id, payment_date_id, payment_history_id, payment_amount`).
- Все времена в БД в UTC, Алматы = UTC+5.
