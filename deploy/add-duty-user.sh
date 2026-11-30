#!/usr/bin/env bash
# Заводит дежурного на VM: пользователь Linux, вход по ключу, группа kezekshi, скилл.
# Запуск:   sudo bash deploy/add-duty-user.sh <имя> <файл с открытым SSH-ключом>
# Пароль не задаётся: вход только по ключу. Права sudo не выдаются.
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "Запусти через sudo."; exit 1; }
[ $# -eq 2 ] || { echo "Нужно: <имя> <файл с открытым ключом>"; exit 1; }

NAME=$1
KEY_FILE=$2
SKILL=/srv/kezekshi/skills/juz40-kezekshi-skills/kezekshi

case "$NAME" in
    *[!a-z0-9_-]*|"") echo "Имя: только строчные латинские буквы, цифры, - и _"; exit 1 ;;
esac
[ -f "$KEY_FILE" ] || { echo "Нет файла $KEY_FILE"; exit 1; }
grep -qE '^(ssh-ed25519|ssh-rsa|ecdsa-sha2-)' "$KEY_FILE" || {
    echo "В $KEY_FILE не открытый SSH-ключ. Закрытый ключ сюда давать нельзя."; exit 1; }
[ -d "$SKILL" ] || { echo "Сначала склонируй скилл в /srv/kezekshi/skills (docs/vm-deploy.md, шаг 5)"; exit 1; }

id "$NAME" >/dev/null 2>&1 || adduser --disabled-password --gecos "" "$NAME" >/dev/null
usermod -aG kezekshi "$NAME"

HOME_DIR=$(getent passwd "$NAME" | cut -d: -f6)
install -d -m 700 -o "$NAME" -g "$NAME" "$HOME_DIR/.ssh"
touch "$HOME_DIR/.ssh/authorized_keys"
grep -qxF "$(cat "$KEY_FILE")" "$HOME_DIR/.ssh/authorized_keys" || cat "$KEY_FILE" >> "$HOME_DIR/.ssh/authorized_keys"
chown "$NAME":"$NAME" "$HOME_DIR/.ssh/authorized_keys" && chmod 600 "$HOME_DIR/.ssh/authorized_keys"

install -d -o "$NAME" -g "$NAME" "$HOME_DIR/.claude" "$HOME_DIR/.claude/skills"
[ -e "$HOME_DIR/.claude/skills/kezekshi" ] || sudo -u "$NAME" ln -s "$SKILL" "$HOME_DIR/.claude/skills/kezekshi"

loginctl enable-linger "$NAME"   # чтобы его служба Remote Control жила без открытого SSH

cat <<EOF
Дежурный $NAME добавлен. Ему осталось самому, под своим пользователем:
  cd /srv/kezekshi/work && tmux new -s kezekshi
  claude                  # войти под своим аккаунтом Claude
  claude remote-control   # показать QR-код для приложения
EOF
