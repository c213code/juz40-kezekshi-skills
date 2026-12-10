# Общие запросы

Запросы, которые нужны многим плейбукам. Плейбук v2 ссылается на них по id в поле `queries`.

Формат файла `<id>.sql`:

```sql
-- id: <id>              совпадает с именем файла
-- params: :name — что это
-- что даёт: …
select …;                ровно один запрос, только SELECT или WITH
```

Перед выполнением параметры подставляются вручную: `:student_id` → `'<uuid>'`.
Проверка: `python3 scripts/check_playbooks.py` (одна запись, один оператор, id = имя файла).

## Индексы и время

На проде `statement_timeout = 30s`; цель — меньше 2 с на самом тяжёлом ученике (десятки групп, тысячи соседей).

- `progresses` (~106 млн строк) по `student_id` ищется только через частичный индекс
  `idx_progresses_student_course (student_id, course_id) WHERE deleted IS FALSE`. Условие пишется ровно
  `p.deleted is false`: `not p.deleted` и `p.deleted = false` под этот предикат не подходят (PostgreSQL 14),
  планировщик идёт по `unique_progress_total_result_constraint` целиком — ~10 с или таймаут.
  Столбец `deleted` NOT NULL, смысл не меняется; `check_playbooks.py` ловит `not p.deleted` у `progresses`.
- У остальных таблиц частичные индексы с `WHERE deleted = false` или `WHERE NOT deleted`: обычное `not x.deleted`
  под них подходит (PostgreSQL приводит `deleted = false` к `NOT deleted`).
- Соседей по группам всех не перебирать: в SMART-потоках их десятки тысяч. Брать выборку (`order by user_id limit N`)
  и отдавать её размер (`peers_checked`), чтобы сценарий сравнивал с ней, а не с общим числом.
