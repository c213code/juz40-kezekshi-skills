# База знаний v2. Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** перевести базу знаний скилла `kezekshi` на плейбуки-деревья решений с шаблонами ответов, общими запросами, проверкой и замером качества.

**Architecture:** плейбук v2 — Markdown со строгими разделами и JSON-значениями в шапке; `check_playbooks.py` проверяет схему, длину ответов, запросы и устаревание; скилл идёт по таблице исходов и подставляет шаблон.

**Tech Stack:** Markdown, Python 3 (стандартная библиотека, `unittest`), git.

**Spec:** `docs/2026-11-30-kezekshi-knowledge-base-design.md`

## Global Constraints

- Ответ в чат: не больше 2 предложений и 250 символов; «Тебе»: одна строка, не больше 120 символов.
- Последняя строка таблицы исходов: `иначе`.
- Запросы только читают. Персональных данных в базе нет.
- База на русском, ответы в чат на казахском, тексты скилла на казахском.
- Коммит после каждой задачи; пуш делает владелец.

## Review Focus

1. Шаблон подходит не к тем данным → исход «иначе» обязателен и проверяется.
2. Подстановка в ответе не объявлена → проверка падает.
3. Запрос из `queries/` пишет → проверка падает.
4. Код под плейбуком изменился → `--stale` предупреждает.
5. Плейбук v1 рядом с v2 → проверка не требует от v1 схемы v2.

---

### Task 1: Формат v2 и проверка

**Files:** `kezekshi/scripts/build_playbooks.py` (шапка с JSON-значениями, оглавление из `signs`), `kezekshi/scripts/check_playbooks.py` (`check_v2`, `check_query`, `stale`), тесты в `test_check_playbooks.py`, `test_build_playbooks.py`; `kezekshi/references/queries/README.md`.

**Interfaces:** `read_front_matter(text) -> dict` понимает `[...]` и `{...}` как JSON; `check_query(name, text) -> list[str]`; `stale(root, repos) -> list[str]`; CLI `check_playbooks.py [root] [--stale]`.

Тесты: валидный v2 проходит; ответ из 3 предложений, ответ > 250 символов, «Тебе» в две строки, нет строки `иначе`, исход без ответа, необъявленная подстановка, ссылка на несуществующий запрос — каждое даёт нарушение; запрос с `UPDATE` даёт нарушение; v1 проверяется по-старому; `stale` находит изменённый файл во временном git-репозитории.

### Task 2: Эталон 8-09, общие запросы, знания об области, скилл

**Files:** `references/queries/student-by-contact.sql`, `open-payment-windows.sql`; `references/domain/surveys.md`; `references/playbooks/surveys/8-09.md` (v2); `kezekshi/SKILL.md`, `steps/03-diagnose.md`, `steps/04-respond.md`.

Проверка: запросы выполнены на проде только на чтение; `check_playbooks.py` чист.

### Task 3: Проверочный набор и замер «до»

**Files:** `eval/README.md`, `eval/cases/E01..E12.md`, `eval/score.py` (+ тест), `eval/results/2026-11-30-before.md`.

### Task 4: Перевод 19 частых плейбуков в v2

Список из дизайна. Каждый перепроверяется на проде и по коду прод-ветки. `domain/` и `queries/` пополняются по ходу.

### Task 5: Замер «после», сравнение, итог
