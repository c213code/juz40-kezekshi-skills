#!/usr/bin/env bash
# Проверка готовности VM. Запускает дежурный или владелец под своим пользователем:
#   bash deploy/check.sh                 обычная проверка
#   bash deploy/check.sh --smoke-agent   плюс запуск агента (Agent SDK) и продолжение его сессии, стоит до $0.10
# Проверки служебных пользователей идут через sudo -n (или напрямую от root); без sudo они
# пропускаются с пометкой «?». Ничего не меняет. Код выхода 0, если всё обязательное в порядке.
set -uo pipefail

SMOKE=0
for arg in "$@"; do
    case "$arg" in
        --smoke-agent) SMOKE=1 ;;
        *) echo "Неизвестный параметр: $arg (есть только --smoke-agent)"; exit 2 ;;
    esac
done

ROOT=/srv/kezekshi
ETC=/etc/kezekshi
VAR=/var/lib/kezekshi
PY=/opt/kezekshi/venv/bin/python
FIX_PY=/opt/kezekshi-fix/venv/bin/python
EXEC_REPO=/opt/kezekshi/repo
FIX_REPO=/opt/kezekshi-fix/repo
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
    python3 "$SKILL/scripts/logs.py" --check >/dev/null 2>&1 && ok "логи отвечают" || bad "логи недоступны: проверь ES_URL / KIBANA_URL и сеть"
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

# --- Дежурный-агент: исполнитель kezekshi и процесс правок kezekshi-fix -------------------

# Команда от имени служебного пользователя. Секреты читает уже Python сам из env-файла и не печатает.
HAVE_SUDO=0
if [ "$(id -u)" -eq 0 ] || sudo -n true 2>/dev/null; then HAVE_SUDO=1; fi
as_user() {
    local u=$1; shift
    if [ "$(id -u)" -eq 0 ]; then runuser -u "$u" -- "$@"; else sudo -n -u "$u" -- "$@"; fi
}

echo "Исполнитель и процесс правок"
if [ ! -e "$ETC/executor.env" ]; then
    warn "нет $ETC/executor.env: bootstrap.sh ещё не запускали"
elif [ "$HAVE_SUDO" -eq 0 ]; then
    warn "нужен sudo без пароля (или root) для проверок под kezekshi и kezekshi-fix: пропущено"
elif ! id kezekshi >/dev/null 2>&1 || ! id kezekshi-fix >/dev/null 2>&1; then
    bad "нет пользователя kezekshi или kezekshi-fix: запусти bootstrap.sh"
else
    # Python-часть читает env-файл как служебный пользователь и печатает только «ok ...» / «НЕТ ...».
    # Импорт из копии кода нужного пользователя: проверяем то, что реально запустят службы.

    # 1. Реплика отвечает ролью только на чтение
    out=$(as_user kezekshi "$PY" -I - "$EXEC_REPO" "$ETC/executor.env" 2>&1 <<'PYEOF'
import sys; sys.path.insert(0, sys.argv[1] + "/duty")
from config import load_env_file
import psycopg
env = load_env_file(sys.argv[2])
try:
    with psycopg.connect(env["RO_DSN"], connect_timeout=10) as c:
        row = c.execute("select current_user, pg_is_in_recovery(), "
                        "current_setting('default_transaction_read_only'), "
                        "has_table_privilege(current_user, 'public.users', 'UPDATE')").fetchone()
except Exception as e:
    print("НЕТ реплика недоступна: " + type(e).__name__); sys.exit(1)
user, replica, ro, can_write = row
problems = []
if not replica: problems.append("это не реплика")
if ro != "on": problems.append("default_transaction_read_only не on")
if can_write: problems.append("есть право UPDATE на users")
if problems:
    print("НЕТ роль " + user + ": " + "; ".join(problems)); sys.exit(1)
print("ok роль " + user + ": реплика, только чтение")
PYEOF
    ) && ok "${out#ok }" || bad "реплика с ролью RO: ${out#НЕТ }"

    # 2. kezekshi не читает fixer.env; kezekshi-fix не читает executor.env
    if [ ! -e "$ETC/fixer.env" ]; then
        bad "нет $ETC/fixer.env"
    else
        as_user kezekshi head -c1 "$ETC/fixer.env" >/dev/null 2>&1 \
            && bad "kezekshi читает fixer.env: пароль записи доступен исполнителю" \
            || ok "kezekshi не читает fixer.env"
        as_user kezekshi-fix head -c1 "$ETC/executor.env" >/dev/null 2>&1 \
            && bad "kezekshi-fix читает executor.env" \
            || ok "kezekshi-fix не читает executor.env"
        as_user kezekshi-fix head -c1 "$ETC/fixer.env" >/dev/null 2>&1 \
            && ok "kezekshi-fix читает свой fixer.env" || bad "kezekshi-fix не читает свой fixer.env"
        for f in executor.env fixer.env; do
            mode=$(stat -c %a "$ETC/$f"); [ "$mode" = 600 ] && ok "$f: режим 0600" || bad "$f: режим $mode, нужен 0600"
        done
    fi

    # 3. kezekshi-fix читает fixes, но не пишет; kezekshi пишет
    fx_mode=$(stat -c '%a %U:%G' "$VAR/fixes" 2>/dev/null || echo "нет")
    [ "$fx_mode" = "2750 kezekshi:kezekshi-fix" ] && ok "fixes: $fx_mode" || bad "fixes: $fx_mode, нужно 2750 kezekshi:kezekshi-fix"
    probe="$VAR/fixes/.write-probe-$$"
    if as_user kezekshi-fix sh -c ": > '$probe'" 2>/dev/null; then
        as_user kezekshi-fix rm -f "$probe"; bad "kezekshi-fix пишет в fixes"
    else
        ok "kezekshi-fix не пишет в fixes"
    fi
    as_user kezekshi-fix ls "$VAR/fixes" >/dev/null 2>&1 && ok "kezekshi-fix читает fixes" || bad "kezekshi-fix не читает fixes"
    if as_user kezekshi sh -c ": > '$probe'" 2>/dev/null; then
        as_user kezekshi rm -f "$probe"; ok "kezekshi пишет в fixes"
    else
        bad "kezekshi не пишет в fixes"
    fi

    # 3б. venv обеих служб не изменяемы служебными пользователями; состояние fixer закрыто
    for venv in /opt/kezekshi/venv /opt/kezekshi-fix/venv; do
        if [ ! -d "$venv" ]; then bad "нет $venv"; continue; fi
        [ "$(stat -c %U "$venv")" = root ] && ok "$venv принадлежит root" || bad "$venv не принадлежит root"
        for u in kezekshi kezekshi-fix; do
            if as_user "$u" sh -c ": > '$venv/.write-probe-$$'" 2>/dev/null; then
                as_user "$u" rm -f "$venv/.write-probe-$$"; bad "$u пишет в $venv"
            elif as_user "$u" find "$venv" -maxdepth 4 -writable -print -quit 2>/dev/null | grep -q .; then
                bad "$u может писать внутри $venv"
            else
                ok "$u не пишет в $venv"
            fi
        done
    done
    st_mode=$(stat -c '%a %U' "$VAR/fixer-state" 2>/dev/null || echo "нет")
    [ "$st_mode" = "700 kezekshi-fix" ] && ok "fixer-state: $st_mode" || bad "fixer-state: $st_mode, нужно 700 kezekshi-fix"
    as_user kezekshi ls "$VAR/fixer-state" >/dev/null 2>&1 && bad "kezekshi читает fixer-state" || ok "kezekshi не читает fixer-state"
    ah_mode=$(stat -c '%a %U' "$VAR/agent-home" 2>/dev/null || echo "нет")
    [ "$ah_mode" = "700 kezekshi" ] && ok "agent-home: $ah_mode" || bad "agent-home: $ah_mode, нужно 700 kezekshi"

    # 4. Support отвечает на heartbeat обоими токенами
    hb() {  # $1 пользователь, $2 копия кода, $3 env, $4 имя переменной с токеном
        as_user "$1" "$5" -I - "$2" "$3" "$4" 2>&1 <<'PYEOF'
import sys; sys.path.insert(0, sys.argv[1] + "/duty")
from config import load_env_file
import httpx
from support import SupportClient, SupportError
env = load_env_file(sys.argv[2])
try:
    with httpx.Client(timeout=10) as h:
        SupportClient(env["SUPPORT_URL"], env[sys.argv[3]], h).heartbeat()
except SupportError as e:
    print("НЕТ " + str(e)); sys.exit(1)
except KeyError as e:
    print("НЕТ не задано " + str(e)); sys.exit(1)
print("ok")
PYEOF
    }
    r=$(hb kezekshi "$EXEC_REPO" "$ETC/executor.env" SUPPORT_EXECUTOR_TOKEN "$PY") && ok "heartbeat с токеном исполнителя" || bad "heartbeat исполнителя: ${r#НЕТ }"
    fixes=$(as_user kezekshi grep -E '^KEZEKSHI_FIXES=' "$ETC/executor.env" 2>/dev/null | tail -1 | cut -d= -f2- | tr 'A-Z' 'a-z')
    if [ "$fixes" = "off" ]; then
        ok "правки кнопкой выключены (KEZEKSHI_FIXES=off): процесс правок не нужен, его heartbeat не проверяю"
    else
        r=$(hb kezekshi-fix "$FIX_REPO" "$ETC/fixer.env" SUPPORT_FIXER_TOKEN "$FIX_PY") && ok "heartbeat с токеном fixer" || bad "heartbeat fixer: ${r#НЕТ }"
    fi

    # 4б. Логи с окружением исполнителя (ES_URL / LOGS_SERVICE_*), как их увидит агент
    r=$(as_user kezekshi "$PY" -I - "$EXEC_REPO" "$ETC/executor.env" 2>&1 <<'PYEOF'
import os, subprocess, sys; sys.path.insert(0, sys.argv[1] + "/duty")
from config import load_env_file
env = load_env_file(sys.argv[2])
keys = ("ES_URL", "ES_AUTH", "LOGS_SERVICE_URL", "LOGS_SERVICE_TOKEN")
run_env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": os.environ.get("HOME", "/tmp")}
run_env.update({k: env[k] for k in keys if env.get(k)})
if not any(env.get(k) for k in ("ES_URL", "LOGS_SERVICE_URL")):
    print("SKIP"); sys.exit(0)
res = subprocess.run([sys.executable, sys.argv[1] + "/kezekshi/scripts/logs.py", "--check"],
                     env=run_env, capture_output=True, text=True, timeout=30)
if res.returncode != 0:
    print("НЕТ " + (res.stderr.strip().splitlines() or ["код " + str(res.returncode)])[-1][:200]); sys.exit(1)
print("ok " + res.stdout.strip()[:200])
PYEOF
    ) || true
    case "$r" in
        SKIP) warn "логи исполнителя: ES_URL и LOGS_SERVICE_URL не заданы, агент будет без логов" ;;
        ok*) ok "логи исполнителя: ${r#ok }" ;;
        *) bad "логи исполнителя: ${r#НЕТ }" ;;
    esac

    # 5. Копии кода не содержат ссылок наружу: через ссылку агент мог бы выйти из разрешённых папок
    mirrors=$(as_user kezekshi grep -E '^KEZEKSHI_MIRRORS=' "$ETC/executor.env" 2>/dev/null | head -1 | cut -d= -f2-)
    [ -n "$mirrors" ] || bad "KEZEKSHI_MIRRORS пуст в executor.env"
    IFS=: read -r -a mirror_list <<<"$mirrors"
    for m in "${mirror_list[@]}"; do
        [ -d "$m" ] || { bad "копия $m не найдена"; continue; }
        real_m=$(realpath "$m")
        outside=0
        while IFS= read -r -d '' link; do
            target=$(realpath -m "$link")
            case "$target" in "$real_m"|"$real_m"/*) ;; *) outside=$((outside+1)); echo "        $link -> $target" ;; esac
        done < <(find "$m" -type l -print0 2>/dev/null)
        [ "$outside" -eq 0 ] && ok "$m: ссылок наружу нет" || bad "$m: ссылок наружу: $outside"
    done

    # 6. Agent SDK без окна и продолжение сессии (по флагу, платный: до $0.10)
    if [ "$SMOKE" -eq 1 ]; then
        tmp=$(as_user kezekshi mktemp -d /tmp/kezekshi-smoke.XXXXXX)
        r=$(as_user kezekshi "$PY" -I - "$EXEC_REPO" "$ETC/executor.env" "$tmp" 2>&1 <<'PYEOF'
import sys; sys.path.insert(0, sys.argv[1] + "/duty")
from config import load_env_file
import asyncio, struct, zlib
from pathlib import Path
from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query
env = load_env_file(sys.argv[2])
work = Path(sys.argv[3])

def png(path):  # сплошной красный квадрат 32x32, без внешних библиотек
    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * 32 for _ in range(32))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 32, 32, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))

png(work / "pic.png")
(work / "note.txt").write_text("кодовое слово: тест-47")

# Та же домашняя папка, что у исполнителя (duty/agent.py agent_env): там SDK хранит сессии.
home = env.get("KEZEKSHI_AGENT_HOME") or "/var/lib/kezekshi/agent-home"

async def ask(prompt, resume=None):
    opts = ClaudeAgentOptions(model="claude-sonnet-5-5", max_budget_usd=0.05, max_turns=4,
                              tools=["Read"], allowed_tools=["Read"], setting_sources=[],
                              cwd=work, resume=resume,
                              env={"ANTHROPIC_API_KEY": env["ANTHROPIC_API_KEY"],
                                   "HOME": home, "CLAUDE_CONFIG_DIR": home})
    res = None
    async for m in query(prompt=prompt, options=opts):
        if isinstance(m, ResultMessage):
            res = m
    return res

res = asyncio.run(ask("Прочитай файлы note.txt и pic.png. Ответь одной строкой: кодовое слово из "
                      "note.txt и цвет картинки (по-английски одним словом)."))
if res is None or res.is_error:
    print("НЕТ агент не вернул результат"); sys.exit(1)
text = (res.result or "").lower()
cost = res.total_cost_usd
problems = []
if cost is None: problems.append("нет total_cost_usd")
if "47" not in text: problems.append("текстовый файл не прочитан")
if "red" not in text: problems.append("картинка не прочитана")
if problems:
    print("НЕТ " + "; ".join(problems)); sys.exit(1)
# Продолжение сессии, как у уточнений: без записываемой домашней папки оно падает.
again = asyncio.run(ask("Какое кодовое слово ты назвал? Ответь только им, файлы не читай.",
                        resume=res.session_id))
if again is None or again.is_error or "47" not in (again.result or ""):
    print("НЕТ продолжение сессии не сработало: проверь %s (владелец kezekshi, 0700)" % home); sys.exit(1)
cost += again.total_cost_usd or 0.0
print("ok агент ответил, картинка прочитана, сессия продолжена, стоимость $%.4f" % cost)
PYEOF
        ) && ok "${r#ok }" || bad "агент (Agent SDK): ${r#НЕТ }"
        as_user kezekshi rm -rf "$tmp"
    else
        warn "Agent SDK не проверялся: запусти с --smoke-agent (до \$0.10)"
    fi
fi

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
