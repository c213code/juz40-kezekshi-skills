# Сценарии v3: план работ

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Заменить слабые плейбуки исполняемыми сценариями: код находит входные данные, выполняет запросы, выбирает исход по условиям и заполняет казахский шаблон; сценарии покрывают не меньше 60% обращений из экспорта рабочих чатов.

**Architecture:** Сценарий — YAML-файл в `kezekshi/references/scenarios/<area>/<id>.yaml`. Четыре модуля в `kezekshi/scripts/`: загрузка и проверка формата, вычисление условий через белый список узлов `ast`, извлечение email/телефона из текста, прогон сценария с подставляемым исполнителем запросов. Прогон не знает, откуда берутся строки базы: на ноутбуке их кладёт в JSON агент через DataGrip MCP, в тестах — фикстуры, на VM (следующий план) — роль только на чтение.

**Tech Stack:** Python 3.10+, стандартная библиотека + PyYAML 6, `unittest`.

**Spec:** [docs/2026-12-10-autonomous-duty-agent-design.md](../../2026-12-10-autonomous-duty-agent-design.md), разделы «Сценарии v3», «Когда звать человека», «Правки по кнопке и SQL-ревьюер» (только формат `fix`; выполнение — отдельный план).

Это план 1 из нескольких. Следующие, отдельными документами: исполнитель на VM; правки в Support; правки по кнопке и SQL-ревьюер; этап автономии 2.

## Global Constraints

- Python 3.10+; зависимости: только стандартная библиотека и `PyYAML>=6.0` (в `requirements.txt`).
- Тесты — `unittest`, как в `kezekshi/scripts/test_*.py`. Полный прогон: `python3 -m unittest discover -s kezekshi/scripts -p 'test_*.py' && python3 -m unittest discover -s eval -p 'test_*.py' && python3 -m unittest discover -s tools/tg_export -p 'test_*.py'`.
- Комментарии и сообщения проверок — на русском, как в существующих скриптах.
- «Ответ в чат» в шаблоне: не больше 2 предложений и 250 символов, без слов из `CHAT_FILLER` (`check_playbooks.py`).
- Запросы — только из `references/queries/`, только `SELECT`/`WITH` (существующий `check_query`).
- Последний исход каждого сценария — `when: otherwise`.
- Исход с `fix` обязан иметь `risk: data`; исход про оплату, возвраты, цены — `risk: money`. Допустимые `risk`: `money`, `data`, `mass`.
- Персональные данные никогда не попадают в репозиторий. Экспорт чатов и всё, что из него получено, лежит только в `~/juz40-folder/kezekshi-data/`.
- В фикстурах и примерах — только `@example.com` и телефоны `+7700000000X`.
- Каждый шаг «Коммит» выполняется только после слова владельца.

## Review Focus

1. В сообщении две разные почты или два телефона (ученик и родитель) — сценарий не угадывает, а отдаёт случай агенту с причиной «неоднозначный контакт». Тест в задаче 4.
2. Подстановка ссылается на поле пустого результата — шаблон с пустым местом не уходит, случай уходит агенту. Тест в задаче 4.
3. Телефон в любом из форматов `8701…`, `+7 701 …`, `8 (701) 123-45-67` нормализуется в одно и то же `+7XXXXXXXXXX`. Тест в задаче 3.
4. Условие обращается к полю, которого в строке нет (схему поменяли в релизе) — не падение и не тихое `False`, а уход к агенту с причиной. Тесты в задачах 2 и 4.
5. Настоящая почта или телефон в фикстуре или `examples` — `check_playbooks.py` ловит. Тест в задаче 5.

---

### Task 1: Формат сценария и загрузка

**Files:**
- Create: `requirements.txt`
- Create: `kezekshi/scripts/scenario.py`
- Create: `kezekshi/references/scenarios/README.md`
- Test: `kezekshi/scripts/test_scenario.py`

**Interfaces:**
- Produces:
  - `class ScenarioError(Exception)`
  - `@dataclass InputSpec(name: str, kind: str, required: bool)`; `kind` ∈ `{"email", "phone", "email_or_phone", "uuid"}`
  - `@dataclass Step(query: str, alias: str, params: dict[str, str])`; значение параметра — ссылка `input.<имя>` или `<alias>.<поле>` (поле первой строки)
  - `@dataclass Fix(sql: str, params: dict[str, str], tables: list[str], precheck: str, expected_rows: str, verify: str)`; `precheck`/`verify` — id запросов, `expected_rows` — выражение условия (задача 2), дающее число
  - `@dataclass Outcome(when: str, answer: str | None, duty: str, risk: str | None, fallback: str | None, fix: Fix | None)`
  - `@dataclass Scenario(id: str, title: str, area: str, signs: list[str], inputs: list[InputSpec], steps: list[Step], outcomes: list[Outcome], examples: list[str], verified: dict, path: Path)`
  - `load(path: Path) -> Scenario` — бросает `ScenarioError` с именем файла и путём к полю
  - `load_all(root: Path) -> list[Scenario]` — все `scenarios/*/*.yaml`

- [ ] **Step 1: Тесты**

```python
class LoadTest(unittest.TestCase):
    def test_loads_minimal(self):
        s = load(write(tmp, "lessons/lessons-not-visible.yaml", MINIMAL))
        self.assertEqual(s.id, "lessons-not-visible")
        self.assertEqual(s.area, "lessons")
        self.assertEqual(s.inputs[0], InputSpec("contact", "email_or_phone", True))
        self.assertEqual(s.steps[1].params, {"student_id": "student.id"})
        self.assertEqual(s.outcomes[-1].when, "otherwise")
        self.assertEqual(s.outcomes[-1].fallback, "agent")

    def test_area_must_match_folder(self):
        with self.assertRaisesRegex(ScenarioError, "area"):
            load(write(tmp, "payments/x.yaml", MINIMAL))   # area: lessons

    def test_unknown_key_rejected(self):
        with self.assertRaisesRegex(ScenarioError, r"outcomes\[0\]\.anser"):
            load(write(tmp, "lessons/x.yaml", MINIMAL_WITH_TYPO))

    def test_unknown_input_kind_rejected(self): ...   # kind: iin → ScenarioError «kind»
```

`MINIMAL` — сценарий из спеки (раздел «Сценарии v3») с `id: lessons-not-visible`, `area: lessons`.

- [ ] **Step 2: Запустить — падает.** `python3 -m unittest discover -s kezekshi/scripts -p 'test_scenario.py'` → `ModuleNotFoundError: No module named 'scenario'`
- [ ] **Step 3: Реализовать `scenario.py`.** `yaml.safe_load`; неизвестные ключи на любом уровне — ошибка с путём вида `outcomes[0].anser`. `requirements.txt`: `PyYAML>=6.0`. `scenarios/README.md`: формат с примером из спеки, синтаксис условий (задача 2), подстановок (задача 4), правила `risk`.
- [ ] **Step 4: Запустить — проходит**
- [ ] **Step 5: Коммит** (по слову владельца) `git add requirements.txt kezekshi/scripts/scenario.py kezekshi/scripts/test_scenario.py kezekshi/references/scenarios/README.md && git commit -m "Сценарии v3: формат и загрузка"`

### Task 2: Условия исходов

**Files:**
- Create: `kezekshi/scripts/conditions.py`
- Test: `kezekshi/scripts/test_conditions.py`

**Interfaces:**
- Produces:
  - `class ConditionError(Exception)`
  - `check_syntax(expr: str, aliases: set[str]) -> list[str]` — проблемы без вычисления
  - `evaluate(expr: str, results: dict[str, list[dict]]) -> bool | int`

Разрешено, всё остальное — `ConditionError`: литерал `otherwise` (всегда `True`); `and`, `or`, `not`; сравнения `== != < <= > >= in not in`; константы, списки и кортежи констант; функции `rows(alias)` → число строк, `first(alias).<поле>`, `count(alias, "поле", значение)` → число строк с таким значением, `any_row(alias, "поле", значение)` → bool. Аргумент-имя функции — известный alias. Разбор — `ast.parse(expr, mode="eval")` и обход с белым списком типов узлов; `eval`/`exec` не используются.

- [ ] **Step 1: Тесты**

```python
R = {"student": [{"id": "u1", "deleted": False}], "groups": [], "pays": [{"status": "SUCCESS"}, {"status": "FAILED"}]}

def test_rows(self):         self.assertTrue(evaluate("rows(groups) == 0", R))
def test_first_field(self):  self.assertTrue(evaluate("first(student).deleted == False", R))
def test_count(self):        self.assertEqual(evaluate('count(pays, "status", "FAILED")', R), 1)
def test_bool_ops(self):     self.assertTrue(evaluate('rows(student) == 1 and not any_row(pays, "status", "REFUND")', R))
def test_otherwise(self):    self.assertTrue(evaluate("otherwise", R))
def test_rejects_import(self):
    with self.assertRaises(ConditionError): evaluate("__import__('os').system('id')", R)
def test_rejects_dunder(self):
    with self.assertRaises(ConditionError): evaluate("first(student).__class__", R)
def test_missing_field_raises(self):          # Review Focus 4
    with self.assertRaisesRegex(ConditionError, r"student\.status"): evaluate("first(student).status == 'X'", R)
def test_first_of_empty_raises(self):
    with self.assertRaisesRegex(ConditionError, "groups"): evaluate("first(groups).id == 'g'", R)
def test_check_syntax_unknown_alias(self):
    self.assertEqual(check_syntax("rows(payments) == 0", {"student"}), ["неизвестный результат: payments"])
```

- [ ] **Step 2: Запустить — падает**
- [ ] **Step 3: Реализовать `conditions.py`**
- [ ] **Step 4: Запустить — проходит**
- [ ] **Step 5: Коммит** (по слову владельца) `git commit -m "Сценарии v3: безопасные условия исходов"`

### Task 3: Входные данные из текста

**Files:**
- Create: `kezekshi/scripts/inputs.py`
- Test: `kezekshi/scripts/test_inputs.py`

**Interfaces:**
- Consumes: `InputSpec` (задача 1)
- Produces:
  - `normalize_phone(raw: str) -> str | None` — `+7XXXXXXXXXX` или `None`
  - `extract(text: str, specs: list[InputSpec]) -> dict[str, list[str]]` — на каждый вход список различных найденных значений в порядке появления; email в нижнем регистре, телефоны нормализованы

- [ ] **Step 1: Тесты**

```python
def test_phone_formats(self):                   # Review Focus 3
    for raw in ("87011234567", "+77011234567", "+7 701 123 45 67", "8 (701) 123-45-67", "7011234567"):
        self.assertEqual(normalize_phone(raw), "+77011234567")
def test_iin_is_not_phone(self):  self.assertIsNone(normalize_phone("123456789012"))
def test_email_lowercased(self):
    self.assertEqual(extract("логин Aidana.K@Example.com", [InputSpec("contact", "email_or_phone", True)]),
                     {"contact": ["aidana.k@example.com"]})
def test_two_contacts_kept(self):               # Review Focus 1
    got = extract("оқушы a@example.com, ата-анасы b@example.com", [InputSpec("contact", "email", True)])
    self.assertEqual(got["contact"], ["a@example.com", "b@example.com"])
def test_same_contact_deduplicated(self): ...   # a@example.com дважды → один элемент
def test_uuid(self): ...                        # находит uuid, приводит к нижнему регистру
```

- [ ] **Step 2: Запустить — падает**
- [ ] **Step 3: Реализовать `inputs.py`**
- [ ] **Step 4: Запустить — проходит**
- [ ] **Step 5: Коммит** (по слову владельца) `git commit -m "Сценарии v3: email и телефон из текста"`

### Task 4: Прогон сценария и шаблон ответа

**Files:**
- Create: `kezekshi/scripts/run_scenario.py`
- Test: `kezekshi/scripts/test_run_scenario.py`

**Interfaces:**
- Consumes: `Scenario`, `Step`, `Outcome` (1); `evaluate`, `ConditionError` (2); `extract` (3)
- Produces:
  - `Executor = Callable[[str, dict[str, str]], list[dict]]` — id запроса и параметры → строки
  - `class FillError(Exception)`
  - `fill(template: str, results: dict[str, list[dict]], inputs: dict[str, str]) -> str` — подстановки `{alias.поле}` (первая строка) и `{input.имя}`; фильтры `|date` → `16.11`, `|almaty` → время UTC + 5 ч в виде `16.11 21:51`
  - `@dataclass Result(scenario_id: str, outcome: int | None, answer: str | None, duty: str, risk: str | None, fallback: str | None, fix_params: dict | None, results: dict[str, list[dict]], reason: str)`
  - `MISSING_CONTACT = "Оқушының логинін (пошта немесе телефон) жіберіңізші."`
  - `run(s: Scenario, text: str, execute: Executor) -> Result`

Порядок `run`: извлечь входы → обязательный вход не найден: `answer=MISSING_CONTACT`, `outcome=None`, `fallback=None` → найдено больше одного значения: `fallback="agent"`, `reason="неоднозначный контакт: …"` → шаги по порядку, параметры по ссылкам → исходы по порядку, первый `True` выигрывает → `fill`; если у исхода есть `fix`, его `params` разрешаются по тем же ссылкам в `fix_params`, а `expected_rows` вычисляется и кладётся туда же под ключом `expected_rows`. Любая `ConditionError`, `FillError` или исключение исполнителя → `fallback="agent"`, в `reason` текст ошибки, уже полученные `results` сохраняются.

- [ ] **Step 1: Тесты** (исполнитель — словарь `{query_id: rows}`)

```python
def test_first_matching_outcome(self):
    r = run(S, "логин a@example.com", fake({"student-by-contact": [], "groups-student-memberships": []}))
    self.assertEqual(r.outcome, 0)
    self.assertEqual(r.answer, S.outcomes[0].answer)
def test_params_from_previous_step(self):
    calls = []; run(S, "a@example.com", recording(calls, STUDENT_AND_GROUPS))
    self.assertEqual(calls[1], ("groups-student-memberships", {"student_id": "u1"}))
def test_missing_contact(self):
    r = run(S, "сабақ ашылмай тұр", fake({}))
    self.assertEqual((r.outcome, r.answer, r.fallback), (None, MISSING_CONTACT, None))
def test_two_contacts_go_to_agent(self):        # Review Focus 1
    r = run(S, "a@example.com b@example.com", fake({}))
    self.assertEqual(r.fallback, "agent"); self.assertIn("неоднозначный контакт", r.reason)
def test_empty_fill_goes_to_agent(self):        # Review Focus 2
    r = run(S_FILL_GROUP_NAME, "a@example.com", fake({"student-by-contact": [U1], "groups-student-memberships": []}))
    self.assertEqual(r.fallback, "agent"); self.assertIn("groups", r.reason)
def test_missing_field_goes_to_agent(self): ... # Review Focus 4: условие first(student).status без поля → agent, reason содержит "student.status"
def test_executor_error_goes_to_agent(self): ...
def test_fill_almaty(self):
    self.assertEqual(fill("{x.at|almaty}", {"x": [{"at": "2026-11-16T16:51:00"}]}, {}), "16.11 21:51")
def test_otherwise_agent(self): ...             # ни одно условие не подошло → последний исход, fallback "agent"
```

- [ ] **Step 2: Запустить — падает**
- [ ] **Step 3: Реализовать `run_scenario.py`**
- [ ] **Step 4: Запустить — проходит**
- [ ] **Step 5: Коммит** (по слову владельца) `git commit -m "Сценарии v3: прогон и заполнение ответа"`

### Task 5: Проверка сценариев и оглавление

**Files:**
- Modify: `kezekshi/scripts/check_playbooks.py` (`check_tree`, `main`)
- Modify: `kezekshi/scripts/build_playbooks.py` (новая функция рядом с `write_index`, флаг `--scenarios` в `main`)
- Create: `kezekshi/references/scenarios/write-tables.txt` — шапка-комментарий, таблиц нет; заполняется только после ответа владельца на открытый вопрос спеки
- Test: `kezekshi/scripts/test_check_scenarios.py`

**Interfaces:**
- Consumes: `load_all`, `ScenarioError` (1); `check_syntax` (2)
- Produces:
  - `check_scenario(s: Scenario, query_ids: set[str], write_tables: set[str]) -> list[str]` в `check_playbooks.py`
  - `write_scenario_index(root: Path) -> None` в `build_playbooks.py` — пишет `scenarios/INDEX.md`, строка на сценарий: `| <id> | <title> | <signs через «; »> |`
  - `check_tree` дополнительно проверяет `scenarios/` и сверяет `scenarios/INDEX.md`

Правила `check_scenario`: запросы шагов и `fix.precheck`/`fix.verify` существуют; `check_syntax` чист для всех `when` и `expected_rows` (aliases — из шагов); последний исход `otherwise`; у исхода нет ни `answer`, ни `fallback` — ошибка; `fix` без `risk: data` — ошибка; `fix.tables` ⊆ `write-tables.txt`; в `fix.sql` нет `CREATE`, `ALTER`, `DROP`, `TRUNCATE`, `GRANT`, `REVOKE`, `COPY` плюс существующие `_write_sql_problems`; подстановки `{…}` в `answer` ссылаются на alias шагов или объявленные входы; ответ проходит правила длины и `CHAT_FILLER`; персональные данные (`_personal_data`) в `answer` и `examples` запрещены, кроме `@example.com` и `+7700000000X`.

- [ ] **Step 1: Тесты**

```python
def test_good_scenario_clean(self):     self.assertEqual(check_scenario(GOOD, QUERIES, set()), [])
def test_last_must_be_otherwise(self):  self.assertIn("последний исход должен быть otherwise", "\n".join(check_scenario(NO_OTHERWISE, QUERIES, set())))
def test_fix_needs_risk_data(self): ...
def test_fix_table_not_allowed(self): ...   # tables: [users], список пуст → «таблица users не в write-tables.txt»
def test_fix_ddl_rejected(self): ...        # ALTER TABLE в fix.sql → нарушение
def test_unknown_query(self): ...
def test_fill_unknown_alias(self): ...      # {payments.sum} без шага payments
def test_answer_too_long(self): ...         # 3 предложения → нарушение
def test_real_email_in_examples(self):      # Review Focus 5
    self.assertTrue(any("почта" in v for v in check_scenario(WITH_REAL_EMAIL, QUERIES, set())))
def test_example_com_allowed(self): ...
def test_index_out_of_date(self): ...       # check_tree: сценарий без строки в INDEX → нарушение
```

- [ ] **Step 2: Запустить — падает**
- [ ] **Step 3: Реализовать**
- [ ] **Step 4: Полный прогон тестов (Global Constraints); `python3 kezekshi/scripts/check_playbooks.py` → «нарушений нет»**
- [ ] **Step 5: Коммит** (по слову владельца) `git commit -m "Сценарии v3: проверка и оглавление"`

### Task 6: Фикстуры сценариев в eval

**Files:**
- Create: `eval/scenarios/README.md`
- Create: `eval/test_scenarios.py`
- Modify: `kezekshi/scripts/check_playbooks.py` — проверка персональных данных и в `eval/scenarios/**/*.yaml`

**Interfaces:**
- Consumes: `load_all` (1), `run`, `Result` (4)
- Produces: формат фикстуры `eval/scenarios/<scenario-id>/<имя>.yaml`:

```yaml
text: "a@example.com сабақ ашылмай тұр"     # обезличенный текст обращения
results: {student-by-contact: [...], groups-student-memberships: [...]}
expect: {outcome: 1}                       # или {fallback: agent}, или {missing_contact: true}
```

`test_scenarios.py` для каждой фикстуры строит исполнитель из `results`, вызывает `run` и сверяет `expect`; отдельный тест требует фикстуру на каждый исход каждого сценария, кроме `otherwise`.

- [ ] **Step 1: Тест покрытия исходов** — сценарий с двумя исходами и одной фикстурой → «<id>: нет фикстуры на исход 1»
- [ ] **Step 2: Запустить — падает**
- [ ] **Step 3: Реализовать `test_scenarios.py`, README и проверку персональных данных**
- [ ] **Step 4: Полный прогон тестов**
- [ ] **Step 5: Коммит** (по слову владельца) `git commit -m "Сценарии v3: фикстуры в eval"`

### Task 7: Сценарии в нынешнем скилле на ноутбуке

**Files:**
- Modify: `kezekshi/scripts/run_scenario.py` (CLI `main`)
- Modify: `kezekshi/SKILL.md`, `kezekshi/steps/01-triage.md`, `kezekshi/steps/03-diagnose.md`, `kezekshi/steps/04-respond.md`
- Test: `kezekshi/scripts/test_run_scenario.py`

**Interfaces:**
- Consumes: `load`, `run`
- Produces: `python3 kezekshi/scripts/run_scenario.py <id> --text <файл> --results <файл.json>` печатает ответ в формате скилла («Ответ в чат» / «Тебе» / «Причина»); если в `results` нет нужного запроса — печатает `нужен запрос: <id> <параметры JSON>` и выходит с кодом 3

Сессия на ноутбуке читает `scenarios/INDEX.md`, выбирает сценарий, выполняет запросы через DataGrip MCP только на чтение, складывает строки в `results.json` папки случая и получает исход от кода, а не толкует условия сама. Сценарий не нашёлся или прогон вернул `fallback: agent` — скилл работает как сейчас, по плейбукам. Тексты шагов остаются на казахском.

- [ ] **Step 1: Тест CLI** — неполный `results.json` → вывод `нужен запрос: groups-student-memberships {"student_id": "u1"}`, код 3; полный → первая строка `**Ответ в чат**`
- [ ] **Step 2: Запустить — падает**
- [ ] **Step 3: Реализовать CLI, поправить шаги скилла**
- [ ] **Step 4: Полный прогон тестов**
- [ ] **Step 5: Коммит** (по слову владельца) `git commit -m "kezekshi: сценарии v3 в разборе на ноутбуке"`

### Task 8: Пары «вопрос → ответ» из экспорта

**Files:**
- Create: `tools/tg_export/pairs.py`
- Test: `tools/tg_export/test_pairs.py`

**Interfaces:**
- Produces:
  - `@dataclass Pair(chat: str, question_id: int, question: str, question_at: str, has_photo: bool, answer: str, answer_at: str)`
  - `extract_pairs(export: dict, owner_id: str, since: str) -> list[Pair]` — пара = сообщение владельца с `reply_to_message_id` на сообщение не владельца, обе даты ≥ `since`; текст из списка сущностей Telegram склеивается
  - CLI: `python3 tools/tg_export/pairs.py <export.json>... [--owner-id <id>] --since 2026-09-01 --out <файл.jsonl>`; если `--out` внутри репозитория — отказ с кодом 2

`from_id` в экспорте имеет вид `user<число>`. Без `--owner-id` CLI берёт число из поля `owner_id` в `~/.claude/tg-inbox/config.json` и больше ничего из этого файла не читает и не печатает.

- [ ] **Step 1: Тесты** на синтетическом экспорте: ответ владельца на чужое → пара; владелец отвечает сам себе → нет пары; ответ без текста → нет пары; вопрос-фото без текста → `has_photo=True`, `question=""`; `--out` внутри репозитория → код 2
- [ ] **Step 2: Запустить — падает**
- [ ] **Step 3: Реализовать**
- [ ] **Step 4: Прогон на настоящем экспорте:** `python3 tools/tg_export/pairs.py ~/juz40-folder/kezekshi-data/result*.json --since 2026-09-01 --out ~/juz40-folder/kezekshi-data/pairs.jsonl`. Ожидается около 1050 пар (в спеке 689 + 130 + 236 ответов владельца); расхождение больше 10% — разобраться до следующей задачи.
- [ ] **Step 5: Коммит** (по слову владельца) только кода и теста: `git add tools/tg_export && git commit -m "Пары вопрос-ответ из экспорта Telegram"`

### Task 9: Список сценариев по частоте

Аналитическая задача; выполняет агент на Mac владельца. Все файлы, кроме скрипта покрытия, — в `~/juz40-folder/kezekshi-data/`, не в репозитории.

**Files:**
- Create: `tools/tg_export/coverage.py`
- Test: `tools/tg_export/test_coverage.py`

**Interfaces:**
- Consumes: `pairs.jsonl` (задача 8)
- Produces:
  - `labels.jsonl` (вне репозитория): `{"chat": str, "question_id": int, "scenario": str | null}` на каждую пару; `"not-a-request"` для благодарностей и организационных сообщений
  - `coverage(labels: list[dict], scenarios: set[str]) -> dict[str, float]` — доля по каждому чату и `"всего"`; `not-a-request` не входит в знаменатель
  - CLI: `python3 tools/tg_export/coverage.py <labels.jsonl> (--top N | --scenarios <папка сценариев>)`

- [ ] **Step 1:** Агент читает `pairs.jsonl`, группирует пары по симптому и пишет `clusters.md`: «предлагаемый id сценария | симптом | число пар по каждому чату | пример вопроса своими словами | какие нынешние плейбуки поглощает».
- [ ] **Step 2:** Агент пишет `labels.jsonl` по этим группам.
- [ ] **Step 3: Тест `coverage`** — метки `[a, a, null, not-a-request]`, сценарии `{a}` → `всего == 66.7` (округление до 0,1)
- [ ] **Step 4: Запустить — падает; реализовать; запустить — проходит**
- [ ] **Step 5:** Подобрать N, при котором `--top N` даёт ≥ 60%. Показать владельцу список N сценариев с цифрами. **Остановиться и ждать, пока он утвердит список.**
- [ ] **Step 6: Коммит** (по слову владельца) только `tools/tg_export/coverage.py` и теста.

### Task 10: Написание сценариев, пачками по 5

Повторяется, пока не написаны все сценарии утверждённого списка, от самых частых к редким.

На каждый сценарий:
- [ ] **Step 1:** Взять пары сценария из `labels.jsonl`. Исходы — по тому, что владелец на самом деле отвечал; шаблоны — из его ответов, сжатые до 1–2 предложений.
- [ ] **Step 2:** Запросы — существующие из `queries/` или новые туда же по `queries/README.md`. Каждый новый запрос выполнить на проде через DataGrip MCP по правилам скилла `datagrip-readonly` и убедиться, что колонки, на которые ссылаются условия, существуют.
- [ ] **Step 3:** Если исход требует правки — раздел `fix` с `tables`, `precheck`, `expected_rows`, `verify`; SQL взять из соответствующего старого плейбука и проверить на dev-базе (`test-dev@localhost`). Таблицы из `fix.tables` выписать в список к открытому вопросу владельцу о `write-tables.txt`; сам файл без его ответа не менять (до ответа такие сценарии не проходят `check_playbooks.py` — держать их в отдельной пачке).
- [ ] **Step 4:** Фикстура на каждый исход (задача 6); тексты — обезличенные пересказы реальных вопросов.
- [ ] **Step 5:** `verified: {date: <сегодня>, juz40: <хеш origin/master>, juz40-front: <хеш origin/main>}`. В старых плейбуках, которые сценарий поглощает, в шапку `replaced_by: <id>`; сами плейбуки не удалять.
- [ ] **Step 6:** `python3 kezekshi/scripts/build_playbooks.py --scenarios`, полный прогон тестов, `check_playbooks.py` → «нарушений нет».

На пачку:
- [ ] **Step 7:** Показать владельцу казахские тексты всех исходов пачки одним списком. **Ждать его правок или «ок».**
- [ ] **Step 8: Коммит** (по слову владельца) `git commit -m "Сценарии v3: <id1>, <id2>, …"`

### Task 11: Итоговый замер

- [ ] **Step 1:** `python3 tools/tg_export/coverage.py ~/juz40-folder/kezekshi-data/labels.jsonl --scenarios kezekshi/references/scenarios` → «всего» ≥ 60%.
- [ ] **Step 2:** Прогон `eval/` по `eval/README.md` (12 случаев) со скиллом после задачи 7; сравнить с `eval/results/2026-11-30-after.md`. Итог — `eval/results/<дата>-scenarios-v3.md`, без персональных данных.
- [ ] **Step 3:** Записать в спеку (раздел «Этапы работ», этап 1) фактическое покрытие и число сценариев.
- [ ] **Step 4: Коммит** (по слову владельца) `git commit -m "Сценарии v3: замер покрытия и eval"`
