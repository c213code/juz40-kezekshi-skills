#!/usr/bin/env bash
# Установка скилла дежурного на свой компьютер (macOS или Linux).
#   bash install.sh
# Подключает скиллы, ставит хук «база только на чтение», проверяет логи и плейбуки.
# Повторный запуск безопасен. Свои папки с такими же именами не трогает.
set -uo pipefail

REPO=$(cd "$(dirname "$0")" && pwd)
CLAUDE_DIR=${CLAUDE_CONFIG_DIR:-$HOME/.claude}
SKILLS=$CLAUDE_DIR/skills
HOOK=$CLAUDE_DIR/hooks/datagrip-readonly.py
problems=0

say()  { printf '%s\n' "$1"; }
ok()   { printf '  ok    %s\n' "$1"; }
skip() { printf '  --    %s\n' "$1"; }
bad()  { printf '  НЕТ   %s\n' "$1"; problems=1; }

say "1. Скиллы"
mkdir -p "$SKILLS"
for name in kezekshi bag-jira datagrip-readonly tg; do
    target=$SKILLS/$name
    if [ -L "$target" ] && [ "$(readlink "$target")" = "$REPO/$name" ]; then
        ok "$name уже подключён"
    elif [ -e "$target" ]; then
        skip "$name: в $SKILLS уже есть своя папка с таким именем, не трогаю"
    else
        ln -s "$REPO/$name" "$target" && ok "$name подключён"
    fi
done

say "2. Хук «база только на чтение»"
mkdir -p "$(dirname "$HOOK")"
if [ -f "$HOOK" ] && ! cmp -s "$HOOK" "$REPO/hooks/datagrip-readonly.py"; then
    skip "в $HOOK уже свой хук, не заменяю"
else
    cp "$REPO/hooks/datagrip-readonly.py" "$HOOK" && ok "файл хука на месте"
fi
python3 - "$CLAUDE_DIR/settings.json" "$HOOK" <<'PY'
import json, os, shutil, sys
path, hook = sys.argv[1], sys.argv[2]
command = f"python3 {hook}"
data = {}
if os.path.exists(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
entries = data.setdefault("hooks", {}).setdefault("PreToolUse", [])
if any(h.get("command") == command for e in entries for h in e.get("hooks", [])):
    print("  ok    хук уже прописан в settings.json")
    sys.exit(0)
if os.path.exists(path):
    shutil.copy(path, path + ".bak-kezekshi")
entries.append({"matcher": "mcp__datagrip__.*", "hooks": [{"type": "command", "command": command}]})
with open(path, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
print("  ok    хук прописан в settings.json (старая копия: settings.json.bak-kezekshi)")
PY

say "3. Плейбуки"
python3 "$REPO/kezekshi/scripts/check_playbooks.py" "$REPO/kezekshi/references" >/dev/null \
    && ok "156 плейбуков проходят проверку" || bad "проверка плейбуков нашла нарушения"

say "4. Логи"
if [ -z "${KIBANA_URL:-}" ] && [ -z "${LOGS_SERVICE_URL:-}" ]; then
    bad "не задан KIBANA_URL. Добавь в ~/.zshrc строку  export KIBANA_URL=<адрес Kibana, тот же, что в браузере, без пути>  и открой новый терминал"
elif python3 "$REPO/kezekshi/scripts/logs.py" --check >/dev/null 2>&1; then
    ok "Kibana отвечает"
else
    bad "Kibana не отвечает: включи VPN и проверь KIBANA_URL"
fi

say "5. База"
skip "база подключается через DataGrip (шаг 3 в INSTALL.md), отсюда не проверить"

say ""
[ "$problems" -eq 0 ] && say "Готово. Перезапусти Claude Code." || say "Есть пункты НЕТ: исправь и запусти скрипт ещё раз."
exit "$problems"
