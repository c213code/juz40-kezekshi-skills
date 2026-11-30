#!/usr/bin/env bash
# Проверка готовности VM. Запускает дежурный под своим пользователем:  bash deploy/check.sh
# Ничего не меняет. Код выхода 0, если всё обязательное в порядке.
set -uo pipefail

ROOT=/srv/kezekshi
SKILL=$HOME/.claude/skills/kezekshi
fail=0

ok()   { printf '  ok    %s\n' "$1"; }
bad()  { printf '  НЕТ   %s\n' "$1"; fail=1; }
warn() { printf '  ?     %s\n' "$1"; }

echo "Машина"
mem_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
[ "$mem_mb" -ge 3500 ] && ok "память ${mem_mb} МБ" || bad "память ${mem_mb} МБ, нужно 4 ГБ"

echo "Окружение"
[ -n "${KEZEKSHI_REPOS:-}" ] && ok "KEZEKSHI_REPOS=$KEZEKSHI_REPOS" || bad "KEZEKSHI_REPOS пуст: перезайди по SSH или проверь /etc/kezekshi/env"
[ -n "${KIBANA_URL:-}" ] && ok "KIBANA_URL задан" || bad "KIBANA_URL пуст в /etc/kezekshi/env"
id -nG | tr ' ' '\n' | grep -qx kezekshi && ok "ты в группе kezekshi" || bad "тебя нет в группе kezekshi"

echo "Код"
for repo in juz40 juz40-front juz40-mobile; do
    dir=$ROOT/repos/$repo
    if [ -d "$dir/.git" ]; then
        age_min=$(( ( $(date +%s) - $(stat -c %Y "$dir/.git/FETCH_HEAD" 2>/dev/null || echo 0) ) / 60 ))
        [ "$age_min" -le 60 ] && ok "$repo, обновлён ${age_min} мин назад" || bad "$repo не обновлялся ${age_min} мин: проверь kezekshi-fetch.timer"
        [ "$(git -C "$dir" rev-parse --is-shallow-repository 2>/dev/null)" = "false" ] \
            && ok "$repo: полная история" || bad "$repo: история обрезана, автора фичи не найти"
    else
        bad "$repo не склонирован в $ROOT/repos"
    fi
done
if [ -d "$ROOT/repos/juz40/.git" ]; then
    if GIT_TERMINAL_PROMPT=0 git -C "$ROOT/repos/juz40" push --dry-run >/dev/null 2>&1; then
        bad "git push прошёл: у VM есть право записи в GitLab"
    else
        ok "git push отклонён"
    fi
fi

echo "Скилл"
if [ -f "$SKILL/SKILL.md" ]; then
    ok "скилл подключён"
    python3 "$SKILL/scripts/check_playbooks.py" >/dev/null 2>&1 && ok "плейбуки проходят проверку" || bad "проверка плейбуков нашла нарушения"
    python3 "$SKILL/scripts/logs.py" --check >/dev/null 2>&1 && ok "логи: Kibana отвечает" || bad "логи недоступны: проверь KIBANA_URL и сеть"
else
    bad "нет $SKILL: запусти add-duty-user.sh"
fi

echo "Папка случаев"
probe=$ROOT/cases/.write-probe-$$
if ( : > "$probe" ) 2>/dev/null; then rm -f "$probe"; ok "запись в $ROOT/cases есть"; else bad "нет записи в $ROOT/cases"; fi
if ( : > "$ROOT/work/.write-probe-$$" ) 2>/dev/null; then
    rm -f "$ROOT/work/.write-probe-$$"; bad "папка work доступна на запись: настройки можно подменить"
else
    ok "папка work закрыта от записи"
fi

echo "Claude Code"
command -v claude >/dev/null 2>&1 && ok "claude установлен ($(claude --version 2>/dev/null | head -1))" || bad "claude не установлен"
[ -f "$ROOT/work/.mcp.json" ] && ok "база описана в work/.mcp.json" || warn "база не подключена (work/.mcp.json нет): ждёт пароля claude_readonly"

cat <<'EOF'

Границу базы скрипт не проверяет: это делается запросом в сессии Claude на VM.
Попроси выполнить (ожидаемые значения в комментариях):

  select current_user,                                             -- claude_readonly
         pg_is_in_recovery() as is_replica,                        -- true
         current_setting('default_transaction_read_only') as ro,   -- on
         has_table_privilege(current_user, 'public.users', 'UPDATE') as can_write;  -- false
EOF

[ "$fail" -eq 0 ] && echo "ИТОГ: готово" || echo "ИТОГ: есть незакрытые пункты"
exit "$fail"
