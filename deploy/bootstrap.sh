#!/usr/bin/env bash
# Подготовка VM под Кезекші: пакеты, группы, пользователи, папки, окружение, venv,
# копии кода, systemd-юниты, таймер обновления кода.
# Запуск:   sudo bash deploy/bootstrap.sh           (из клона репозитория навыков)
# Повторный запуск безопасен: существующие файлы окружения и клоны не перезаписываются.
# Секреты (пароли базы, токены) этот скрипт НЕ спрашивает и не пишет: шаблоны env
# создаются с пустыми значениями, вводит их владелец (docs/vm-deploy.md).
# Службы исполнителя и процесса правок ставятся, но НЕ включаются и НЕ запускаются.
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "Запусти через sudo."; exit 1; }

ROOT=/srv/kezekshi
ETC=/etc/kezekshi
GROUP=kezekshi
GIT_USER=kezekshi-git
EXEC_USER=kezekshi            # исполнитель дежурного (duty/main.py)
FIX_USER=kezekshi-fix         # процесс правок (duty/fixer.py)
FIX_GROUP=kezekshi-fix
OPT=/opt/kezekshi
OPT_FIX=/opt/kezekshi-fix
VAR=/var/lib/kezekshi
SKILLS_REPO_URL=${SKILLS_REPO_URL:-https://github.com/c213code/juz40-kezekshi-skills.git}
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO_SRC=$(dirname "$HERE")   # клон, из которого запущен скрипт: оттуда юниты и requirements

echo "== 1. Размер машины"
mem_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
disk_gb=$(df -BG --output=avail / | tail -1 | tr -dc '0-9')
echo "память: ${mem_mb} МБ, свободно на диске: ${disk_gb} ГБ"
[ "$mem_mb" -ge 3500 ] || echo "ВНИМАНИЕ: памяти меньше 4 ГБ, агенту может не хватить."
[ "$disk_gb" -ge 25 ] || echo "ВНИМАНИЕ: свободного диска меньше 25 ГБ."

echo "== 2. Пакеты"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq git python3 python3-venv python3-pip tmux curl netcat-openbsd ca-certificates >/dev/null
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' \
    || { echo "Нужен Python 3.10 или новее."; exit 1; }

echo "== 3. Группа, служебный пользователь, папки"
groupadd -f "$GROUP"
id "$GIT_USER" >/dev/null 2>&1 || adduser --system --ingroup "$GROUP" \
    --home /var/lib/kezekshi-git --shell /bin/bash "$GIT_USER" >/dev/null
mkdir -p "$ROOT"/{repos,skills,cases,work} "$ETC"
chown root:"$GROUP" "$ROOT" "$ROOT"/skills "$ROOT"/work "$ETC"
chmod 755 "$ROOT" "$ROOT"/skills "$ROOT"/work
chown "$GIT_USER":"$GROUP" "$ROOT"/repos && chmod 755 "$ROOT"/repos
chown root:"$GROUP" "$ROOT"/cases && chmod 2775 "$ROOT"/cases   # дежурные пишут только сюда
# 751: группа kezekshi (дежурные и исполнитель) видит список; kezekshi-fix (не в группе) только
# проходит к своему fixer.env. Файлы внутри закрыты своими правами (env 0640, executor.env и fixer.env 0600).
chmod 751 "$ETC"

echo "== 4. Окружение"
if [ ! -f "$ETC/env" ]; then
    cat > "$ETC/env" <<'EOF'
# Адрес Kibana внутри сети, например http://<хост>:5601 — вписать вручную
KIBANA_URL=
KEZEKSHI_REPOS=/srv/kezekshi/repos
KEZEKSHI_CASES_DIR=/srv/kezekshi/cases
EOF
    chown root:"$GROUP" "$ETC/env" && chmod 640 "$ETC/env"
    echo "создан $ETC/env — впиши KIBANA_URL"
else
    echo "$ETC/env уже есть, не трогаю"
fi
cat > /etc/profile.d/kezekshi.sh <<'EOF'
# Окружение Кезекші для членов группы kezekshi
if [ -r /etc/kezekshi/env ]; then set -a; . /etc/kezekshi/env; set +a; fi
EOF

echo "== 5. Пользователи исполнителя и процесса правок"
groupadd -f "$FIX_GROUP"
id "$EXEC_USER" >/dev/null 2>&1 || adduser --system --ingroup "$GROUP" \
    --home /nonexistent --no-create-home --shell /usr/sbin/nologin "$EXEC_USER" >/dev/null
id "$FIX_USER" >/dev/null 2>&1 || adduser --system --ingroup "$FIX_GROUP" \
    --home /nonexistent --no-create-home --shell /usr/sbin/nologin "$FIX_USER" >/dev/null
# Пользователи не входят в группы друг друга: исполнитель не читает файлы fixer и наоборот.
for u in "$EXEC_USER" "$FIX_USER"; do
    id -nG "$u" | tr ' ' '\n' | grep -qx sudo && { echo "ОШИБКА: $u в группе sudo"; exit 1; }
done

echo "== 6. Папки данных ($VAR)"
install -d -m 755 -o root -g root "$VAR"
install -d -m 750 -o "$EXEC_USER" -g "$GROUP" "$VAR/cases" "$VAR/journal"
# fixes: пишет исполнитель, читает fixer (группа). setgid 2: файлы наследуют группу kezekshi-fix.
install -d -m 2750 -o "$EXEC_USER" -g "$FIX_GROUP" "$VAR/fixes"
chmod 2750 "$VAR/fixes"   # install -m не всегда сохраняет setgid при повторном запуске
chown "$EXEC_USER":"$FIX_GROUP" "$VAR/fixes"
# Состояние процесса правок: только он сам.
install -d -m 700 -o "$FIX_USER" -g "$FIX_GROUP" "$VAR/fixer-state"
chmod 700 "$VAR/fixer-state"
# Домашняя папка агента (HOME и CLAUDE_CONFIG_DIR процесса Agent SDK): сессии для продолжения
# по уточнениям. В расшифровках данные учеников — только исполнитель; уборка чистит старше 30 дней.
install -d -m 700 -o "$EXEC_USER" -g "$GROUP" "$VAR/agent-home"
chmod 700 "$VAR/agent-home"

echo "== 7. Файлы окружения (шаблоны, значения вводит владелец)"
# Пути уже вписаны, секреты пустые. Существующие файлы не перезаписываются, но права
# и владелец выставляются каждый раз: duty/config.py отказывается читать файл шире 0600.
if [ ! -f "$ETC/executor.env" ]; then
    cat > "$ETC/executor.env" <<'EOF'
# Исполнитель дежурного (пользователь kezekshi). Формат KEY=value, без кавычек и пробелов вокруг "=".
# Адрес Support, например https://<хост>
SUPPORT_URL=
# Токен исполнителя из Support (машинный API /api/duty/*)
SUPPORT_EXECUTOR_TOKEN=
# Строка подключения к РЕПЛИКЕ, роль только на чтение: postgresql://<роль>:<пароль>@<хост>:<порт>/<база>
RO_DSN=
ANTHROPIC_API_KEY=
# Копия репозитория навыков для исполнителя и папки с кодом (через «:», только чтение)
KEZEKSHI_REPO=/opt/kezekshi/repo
KEZEKSHI_MIRRORS=/srv/kezekshi/repos/juz40:/srv/kezekshi/repos/juz40-front:/srv/kezekshi/repos/juz40-mobile
KEZEKSHI_CASES_DIR=/var/lib/kezekshi/cases
KEZEKSHI_FIXES_DIR=/var/lib/kezekshi/fixes
KEZEKSHI_JOURNAL=/var/lib/kezekshi/journal/journal.sqlite
# Домашняя папка процесса агента (сессии Agent SDK)
KEZEKSHI_AGENT_HOME=/var/lib/kezekshi/agent-home
# Правки кнопкой: off — процесс правок не запускается, дежурный получает готовый SQL
# отдельным сообщением и выполняет его сам (роль записи и fixer.env не нужны).
KEZEKSHI_FIXES=off
# Логи (по желанию). Внутри сети — Elasticsearch напрямую: ES_URL=http://<es-host>:9200,
# ES_AUTH="Basic <base64 логин:пароль>" для пользователя только на чтение (пусто, если ES без пароля).
ES_URL=
ES_AUTH=
LOGS_SERVICE_URL=
LOGS_SERVICE_TOKEN=
SENTRY_TOKEN=
# Сигналы расхода в долларах (пусто = 5 и 150)
DAY_ALERT_USD=
MONTH_ALERT_USD=
EOF
    echo "создан $ETC/executor.env — заполнить"
else
    echo "$ETC/executor.env уже есть, содержимое не трогаю"
fi
if [ ! -f "$ETC/fixer.env" ]; then
    cat > "$ETC/fixer.env" <<'EOF'
# Процесс правок (пользователь kezekshi-fix). Эти секреты есть ТОЛЬКО здесь.
SUPPORT_URL=
# Токен fixer из Support (отдельный от токена исполнителя)
SUPPORT_FIXER_TOKEN=
# Роль kezekshi_fix (запись в разрешённые таблицы): postgresql://kezekshi_fix:<пароль>@<мастер>:<порт>/<база>
RW_DSN=
# Реплика только на чтение — для проверки до и после правки
RO_DSN=
ANTHROPIC_API_KEY=
# Платформа juz40: адрес и токен админа (сброс кеша /v1/test/evicting)
PLATFORM_URL=
PLATFORM_ADMIN_TOKEN=
# Своя копия репозитория навыков: SQL правки берётся только отсюда
KEZEKSHI_REPO=/opt/kezekshi-fix/repo
KEZEKSHI_FIXES_DIR=/var/lib/kezekshi/fixes
EOF
    echo "создан $ETC/fixer.env — заполнить"
else
    echo "$ETC/fixer.env уже есть, содержимое не трогаю"
fi
chown "$EXEC_USER":"$GROUP" "$ETC/executor.env" && chmod 600 "$ETC/executor.env"
chown "$FIX_USER":"$FIX_GROUP" "$ETC/fixer.env" && chmod 600 "$ETC/fixer.env"

echo "== 8. Виртуальные окружения Python (два, у каждой службы своё)"
install -d -m 755 -o root -g root "$OPT" "$OPT_FIX"
# Оба venv принадлежат root: служебные пользователи запускают, но не могут изменить.
# Иначе исполнитель (под агентом) мог бы подменить код, который запустит fixer с паролем записи.
for venv in "$OPT/venv" "$OPT_FIX/venv"; do
    [ -d "$venv" ] || python3 -m venv "$venv"
    "$venv/bin/pip" install --quiet --upgrade pip
    "$venv/bin/pip" install --quiet -r "$REPO_SRC/duty/requirements.txt"
    chown -R root:root "$venv" && chmod -R go-w "$venv" && chmod 755 "$venv"
done
# Нужен ли отдельный CLI для Agent SDK на Linux, проверяет check.sh --smoke-agent;
# в пакете SDK CLI обычно идёт внутри. Если нет: npm i -g @anthropic-ai/claude-code (нужен Node.js).
if ! find "$OPT/venv" -path '*claude_agent_sdk*' -name claude -type f 2>/dev/null | grep -q . \
   && ! command -v claude >/dev/null 2>&1; then
    echo "ВНИМАНИЕ: CLI для Agent SDK не найден ни в пакете, ни в PATH. Запусти check.sh --smoke-agent."
fi

echo "== 9. Копии репозитория навыков (исполнителю и процессу правок раздельно)"
# Клонирует служебный пользователь $GIT_USER: код принадлежит ему и для служб только читается,
# исполнитель не может подменить код процесса правок (и наоборот).
for dir in "$OPT/repo" "$OPT_FIX/repo"; do
    if [ -d "$dir/.git" ]; then
        echo "$dir уже есть"
        continue
    fi
    install -d -m 755 -o "$GIT_USER" -g "$GROUP" "$dir"
    if runuser -u "$GIT_USER" -- git clone --quiet "$SKILLS_REPO_URL" "$dir" 2>/dev/null; then
        echo "склонирован $dir"
    else
        echo "ВНИМАНИЕ: не удалось склонировать $SKILLS_REPO_URL в $dir (нужен доступ у $GIT_USER, шаг 5 vm-deploy.md)."
        echo "          Повтори:  sudo -u $GIT_USER git clone <url> $dir"
    fi
done

echo "== 10. systemd-юниты (установлены, НЕ включены)"
for unit in kezekshi-executor.service kezekshi-fixer.service; do
    [ -f "$HERE/$unit" ] || { echo "нет $HERE/$unit"; exit 1; }
    install -m 644 -o root -g root "$HERE/$unit" "/etc/systemd/system/$unit"
done

echo "== 11. Таймер обновления кода (каждые 15 минут)"
cat > /usr/local/sbin/kezekshi-update-code.sh <<EOF
#!/bin/sh
# Копии кода продукта: fetch. Копии репозитория навыков для служб: fast-forward.
# После обновления навыков службы нужно перезапустить вручную (см. docs/vm-deploy.md).
for r in $ROOT/repos/*/.git; do [ -d "\$r" ] && git -C "\$(dirname "\$r")" fetch --all --prune --quiet; done
for d in $OPT/repo $OPT_FIX/repo; do [ -d "\$d/.git" ] && git -C "\$d" pull --ff-only --quiet; done
true
EOF
chmod 755 /usr/local/sbin/kezekshi-update-code.sh
cat > /etc/systemd/system/kezekshi-fetch.service <<EOF
[Unit]
Description=Kezekshi: обновление копий кода

[Service]
Type=oneshot
User=$GIT_USER
ExecStart=/usr/local/sbin/kezekshi-update-code.sh
EOF
cat > /etc/systemd/system/kezekshi-fetch.timer <<'EOF'
[Unit]
Description=Kezekshi: обновлять копии кода

[Timer]
OnBootSec=2min
OnUnitActiveSec=15min

[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable --now kezekshi-fetch.timer >/dev/null
# kezekshi-executor и kezekshi-fixer НЕ включаем: их запускает владелец после заполнения env.

cat <<EOF

Готово. Службы kezekshi-executor и kezekshi-fixer установлены, но НЕ запущены. Дальше по docs/vm-deploy.md:
  1) владелец вписывает значения в $ETC/executor.env и $ETC/fixer.env (sudo -u $EXEC_USER / $FIX_USER, режим 0600)
  2) админ базы выполняет deploy/fixer-role.sql и gen_fixer_grants.py; пароль роли — в fixer.env
  3) копии репозиториев продукта в $ROOT/repos под пользователем $GIT_USER; скилл в $OPT/repo и $OPT_FIX/repo
  4) bash deploy/check.sh            (добавь --smoke-agent: один запуск агента, до \$0.05)
  5) владелец: sudo systemctl enable --now kezekshi-executor kezekshi-fixer
  6) приёмка: duty/replay.py (docs/vm-deploy.md)
Дежурных-людей: sudo bash deploy/add-duty-user.sh <имя> <файл с открытым ключом>
EOF
