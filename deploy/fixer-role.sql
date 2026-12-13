-- Роль для процесса правок kezekshi-fixer. Выполняет администратор базы вручную, код это не запускает.
-- Без DDL и без суперпользователя: роль только меняет строки таблиц из write-tables.txt
-- и пишет резервные копии в kezekshi_fix_backup.
--
-- Порядок:
--   1. psql -f deploy/fixer-role.sql            (под администратором, в базе juz40)
--   2. \password kezekshi_fix                   (пароль — только в /etc/kezekshi/fixer.env на VM)
--   3. python3 deploy/gen_fixer_grants.py > /tmp/grants.sql && psql -f /tmp/grants.sql
--
-- Три сессии: рабочее подключение правки (выполнение и откат), проверка после правки
-- и уборка старых копий; EXPLAIN на ревью идёт через одно из них. При лимите 2 уборка
-- или проверка, совпавшая по времени с правкой, получала бы отказ подключения.

CREATE ROLE kezekshi_fix LOGIN CONNECTION LIMIT 3
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;

ALTER ROLE kezekshi_fix SET statement_timeout = '10s';
ALTER ROLE kezekshi_fix SET lock_timeout = '2s';
ALTER ROLE kezekshi_fix SET idle_in_transaction_session_timeout = '30s';
-- Имена в шаблонах и в коде правок без схемы: ищем только в public, чужая схема не подставится.
ALTER ROLE kezekshi_fix SET search_path = public;

-- Резервные копии строк: старая и новая строка как jsonb (to_jsonb), хранятся 30 дней
-- (уборку делает fixer.py раз в сутки). Откат правки — 24 ч.
CREATE TABLE IF NOT EXISTS public.kezekshi_fix_backup (
    id bigserial PRIMARY KEY,
    fix_id text NOT NULL,
    table_name text NOT NULL,
    op text NOT NULL,
    pk jsonb NOT NULL,
    old_row jsonb,
    new_row jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS kezekshi_fix_backup_fix_id ON public.kezekshi_fix_backup (fix_id);
CREATE INDEX IF NOT EXISTS kezekshi_fix_backup_created_at ON public.kezekshi_fix_backup (created_at);

SELECT format('GRANT CONNECT ON DATABASE %I TO kezekshi_fix', current_database())
\gexec
GRANT USAGE ON SCHEMA public TO kezekshi_fix;
GRANT SELECT, INSERT, DELETE ON public.kezekshi_fix_backup TO kezekshi_fix;
GRANT USAGE ON SEQUENCE public.kezekshi_fix_backup_id_seq TO kezekshi_fix;

-- Права на таблицы правок — вывод deploy/gen_fixer_grants.py (шаг 3).
--
-- Заметки администратору:
-- * PostgreSQL 14 и старше: по умолчанию у PUBLIC есть CREATE на схеме public, тогда роль
--   сможет создавать объекты (и подменить функцию/оператор). Проверить:
--       SELECT has_schema_privilege('kezekshi_fix', 'public', 'CREATE');
--   если true —  REVOKE CREATE ON SCHEMA public FROM PUBLIC;
--   (с PG 15 так уже по умолчанию).
-- * Подзапросы в WHERE шаблона и проверочный запрос сценария (verify) читают и другие таблицы.
--   Им нужен SELECT: перечислить их в файле и передать генератору —
--       python3 deploy/gen_fixer_grants.py --read-tables read-tables.txt
--   Без этого правка упадёт с ошибкой прав (insufficient_privilege) и откатится целиком.
