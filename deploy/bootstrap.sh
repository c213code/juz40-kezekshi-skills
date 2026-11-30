#!/usr/bin/env bash
# Подготовка VM под Кезекші: пакеты, группа, папки, окружение, таймер обновления кода.
# Запуск:   sudo bash deploy/bootstrap.sh
# Повторный запуск безопасен: существующее не перезаписывается.
# Секреты (пароль базы, токен GitLab) этот скрипт НЕ спрашивает и не пишет:
# их вводит владелец отдельными шагами из docs/vm-deploy.md.
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "Запусти через sudo."; exit 1; }

ROOT=/srv/kezekshi
ETC=/etc/kezekshi
GROUP=kezekshi
GIT_USER=kezekshi-git

echo "== 1. Размер машины"
mem_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
disk_gb=$(df -BG --output=avail / | tail -1 | tr -dc '0-9')
echo "память: ${mem_mb} МБ, свободно на диске: ${disk_gb} ГБ"
[ "$mem_mb" -ge 3500 ] || echo "ВНИМАНИЕ: памяти меньше 4 ГБ, агенту может не хватить."
[ "$disk_gb" -ge 25 ] || echo "ВНИМАНИЕ: свободного диска меньше 25 ГБ."

echo "== 2. Пакеты"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq git python3 tmux curl netcat-openbsd ca-certificates >/dev/null

echo "== 3. Группа, служебный пользователь, папки"
groupadd -f "$GROUP"
id "$GIT_USER" >/dev/null 2>&1 || adduser --system --ingroup "$GROUP" \
    --home /var/lib/kezekshi-git --shell /bin/bash "$GIT_USER" >/dev/null
mkdir -p "$ROOT"/{repos,skills,cases,work} "$ETC"
chown root:"$GROUP" "$ROOT" "$ROOT"/skills "$ROOT"/work "$ETC"
chmod 755 "$ROOT" "$ROOT"/skills "$ROOT"/work
chown "$GIT_USER":"$GROUP" "$ROOT"/repos && chmod 755 "$ROOT"/repos
chown root:"$GROUP" "$ROOT"/cases && chmod 2775 "$ROOT"/cases   # дежурные пишут только сюда
chmod 750 "$ETC"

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

echo "== 5. Таймер обновления кода (каждые 15 минут)"
cat > /etc/systemd/system/kezekshi-fetch.service <<EOF
[Unit]
Description=Kezekshi: git fetch копий кода

[Service]
Type=oneshot
User=$GIT_USER
ExecStart=/bin/sh -c 'for r in $ROOT/repos/*/.git; do [ -d "\$r" ] && git -C "\$(dirname "\$r")" fetch --all --prune --quiet; done; true'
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

cat <<EOF

Готово. Дальше по docs/vm-deploy.md:
  1) вписать KIBANA_URL в $ETC/env
  2) склонировать три репозитория под пользователем $GIT_USER (токен вводит владелец)
  3) склонировать скилл в $ROOT/skills
  4) добавить дежурных:  sudo bash deploy/add-duty-user.sh <имя> <файл с открытым ключом>
  5) установить Claude Code и подключить базу (пароль вводит владелец)
  6) проверить:          bash deploy/check.sh
EOF
