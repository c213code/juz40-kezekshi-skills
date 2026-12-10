# Сценарии v3

Сценарий — один YAML-файл на симптом: `scenarios/<area>/<id>.yaml`. Выполняет его код (`scenario.py` загружает, остальные модули считают условия и подставляют значения); модель условия не толкует. `area` должна совпадать с именем папки, `id` — с именем файла без `.yaml`. Неизвестный ключ на любом уровне — ошибка загрузки с путём к полю (например `outcomes[0].anser`).

## Формат

```yaml
id: lessons-not-visible
title: Ученик не видит урок
area: lessons
signs: ["сабақ ашылмай тұр", "урок не открывается"]
inputs:
  contact: {from: text, kind: email_or_phone, required: true}
steps:
  - query: student-by-contact          # файл из references/queries/
    as: student
  - query: groups-student-memberships
    as: groups
    params: {student_id: student.id}   # input.<имя> или <alias>.<поле> первой строки
outcomes:
  - when: "rows(student) == 0"
    answer: "Бұл пошта/телефон бойынша аккаунт табылмады. Логинді тексеріп жіберіңіз."
    duty: "ничего, отправь ответ"
  - when: "rows(groups) == 0"
    answer: "..."
    duty: "..."
    risk: money
  - when: otherwise
    fallback: agent
examples: ["обезличенное обращение, user1@example.com"]
verified: {date: "2026-12-10"}
```

Обязательные поля: `id`, `title`, `area`, `signs`, `steps`, `outcomes`. Необязательные: `inputs`, `examples`, `verified`.

- `inputs.<имя>`: `from: text`, `kind` из `email`, `phone`, `email_or_phone`, `uuid`, `required` (по умолчанию `true`).
- `steps`: `query` — имя запроса, `as` — алиас результата (уникальный), `params` — значения параметров запроса: `input.<имя>` или `<alias>.<поле>` (поле первой строки).
- `outcomes`: проверяются по порядку, срабатывает первый подходящий. Последний — всегда `when: otherwise`. Поля: `when`, `answer`, `duty`, `risk`, `fallback`, `fix`.
- `fix` (раздел «Правка», выполняется кнопкой): `sql`, `params`, `tables`, `precheck` (id запроса-предпроверки), `expected_rows` (выражение условия, дающее число), `verify` (id проверочного запроса).
- В примерах только обезличенные данные: почты `@example.com`, телефоны `+7700000000X`.

## Условия (`when`)

Выражение над результатами шагов. Результат шага — список строк.

- Функции: `rows(alias)` — список строк; `count(alias)` — число строк; `first(alias).поле` — поле первой строки; `any_row(alias, поле == значение)` — есть ли строка, где условие истинно.
- Сравнения: `==`, `!=`, `<`, `<=`, `>`, `>=`; значения — числа, строки в кавычках, `true`, `false`, `null`.
- Связки: `and`, `or`, `not`, скобки.
- `otherwise` — исход по умолчанию, только последним.

Примеры: `count(student) == 0`, `first(groups).active == false and not any_row(payments, status == "PAID")`.

## Подстановки в `answer` и `duty`

- `{alias.field}` — поле первой строки результата шага; `{input.name}` — введённое значение.
- Фильтры: `{alias.field|date}` — дата как `16.11`; `{alias.field|almaty}` — время UTC+5 как `16.11 21:51`.
- Каждая подстановка должна быть объявлена: алиас есть в `steps`, вход — в `inputs`.
- Ответ — 1–2 предложения на казахском. Модель выравнивает текст, но смысл не меняет.

## Правила `risk`

- Исход, где речь о деньгах (оплата, возврат, доплата, продление) или о правке данных, всегда помечается `risk` (`money` или `data`) и идёт только дежурному, автоответ не отправляется.
- Исход без `risk` может уйти автоматически, когда включена автономность по этому сценарию.
- `fix` допустим только с `risk`.
