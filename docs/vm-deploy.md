# Разворачивание Кезекші на VM

Этап 1 дизайна ([2026-11-25-kezekshi-vm-design.md](2026-11-25-kezekshi-vm-design.md)): основа на VM и вход через приложение Claude. Связка с KomekshiBek идёт отдельным документом.

Это инструкция, а не отчёт: ни одна команда отсюда ещё не выполнялась. Шаги, помеченные «не проверено», нужно сверить на самой VM до выполнения.

Кто выполняет:
- **Владелец** — всё, где вводится секрет или меняется сеть.
- **Claude** — остальное, по слову владельца, в сессии с доступом к VM по SSH.

## Автономный дежурный: порядок шагов

Исполнитель (`duty/main.py`, пользователь `kezekshi`) и процесс правок (`duty/fixer.py`, пользователь `kezekshi-fix`) работают как службы systemd. Ни одна команда ниже ещё не выполнялась на настоящей VM; скрипты проверены только `bash -n`.

Что где лежит:

| Что | Где | Владелец, режим |
|---|---|---|
| env исполнителя | `/etc/kezekshi/executor.env` | `kezekshi`, 0600 |
| env fixer (пароль записи, токены) | `/etc/kezekshi/fixer.env` | `kezekshi-fix`, 0600 |
| код исполнителя и его venv | `/opt/kezekshi/repo`, `/opt/kezekshi/venv` | код `kezekshi-git`, venv `root:root` 755 |
| код fixer и его venv | `/opt/kezekshi-fix/repo`, `/opt/kezekshi-fix/venv` | то же: службы код не меняют |
| случаи, журнал | `/var/lib/kezekshi/{cases,journal}` | `kezekshi`, 750 |
| файлы правок | `/var/lib/kezekshi/fixes` | `kezekshi:kezekshi-fix`, 2750 (пишет исполнитель, читает fixer) |
| состояние fixer | `/var/lib/kezekshi/fixer-state` | `kezekshi-fix`, 700 |
| домашняя папка агента (сессии Agent SDK, `KEZEKSHI_AGENT_HOME`) | `/var/lib/kezekshi/agent-home` | `kezekshi`, 700; файлы старше 30 дней удаляет уборка |

**Режим без правок (по умолчанию в шаблоне, решение 14.12.2026).** В `executor.env` стоит
`KEZEKSHI_FIXES=off`: кнопок «Выполнить»/«Откатить» нет, дежурный получает готовый SQL сценария
с подставленными значениями отдельным сообщением (через `/api/duty/notify`) и выполняет его сам,
своими правами. Тогда шаги с ролью `kezekshi_fix`, `fixer.env` и службой `kezekshi-fixer` пропускаются,
`check.sh` не проверяет heartbeat процесса правок. Включить правки кнопкой — `KEZEKSHI_FIXES=on`
и все шаги ниже.

Кто что делает:

1. **Владелец (sudo)**: `sudo bash deploy/bootstrap.sh` из клона репозитория навыков. Создаёт пользователей, группу `kezekshi-fix`, папки с точными правами, два venv, шаблоны env (секреты пустые), две копии кода, юниты. Службы **не включены**. Если клонирование навыков не удалось (нужен доступ у `kezekshi-git`, шаг 5), повторить клон по подсказке скрипта.
2. **Админ базы**: `psql -f deploy/fixer-role.sql`, `\password kezekshi_fix`, затем `python3 deploy/gen_fixer_grants.py > grants.sql && psql -f grants.sql`. Нужна и роль только на чтение для реплики (`RO_DSN`).
3. **Владелец вводит секреты** (никто другой, в чат не отправлять):
   `sudo -u kezekshi nano /etc/kezekshi/executor.env`: `SUPPORT_URL`, `SUPPORT_EXECUTOR_TOKEN`, `RO_DSN`, `ANTHROPIC_API_KEY`; по желанию `ES_URL` и `ES_AUTH` (логи прода прямо из Elasticsearch, `http://<es-host>:9200`; пользователь ES только на чтение индексов `filebeat-*`), `LOGS_SERVICE_*`, `SENTRY_TOKEN`.
   `sudo -u kezekshi-fix nano /etc/kezekshi/fixer.env`: `SUPPORT_URL`, `SUPPORT_FIXER_TOKEN`, `RW_DSN`, `RO_DSN`, `ANTHROPIC_API_KEY`, `PLATFORM_URL`, `PLATFORM_ADMIN_TOKEN`. Пароль записи и токен платформы есть только здесь. Пути уже вписаны.
4. **Владелец**: копии продуктовых репозиториев и таймер (шаги 4 ниже), права на чтение у `kezekshi-git`.
5. **Проверка**: `bash deploy/check.sh` (нужен sudo без пароля, иначе проверки служебных пользователей пропускаются). Проверяет: реплика отвечает ролью только на чтение; `kezekshi` не читает `fixer.env`; `kezekshi-fix` не пишет в `fixes` и не меняет venv; ссылок наружу в копиях кода нет; Support отвечает на heartbeat обоими токенами. Платный запуск агента (до $0.10: текст, картинка и продолжение сессии, как у уточнений) делает `bash deploy/check.sh --smoke-agent`. Если SDK требует отдельный CLI, поставить `npm i -g @anthropic-ai/claude-code` и повторить.
6. **Владелец запускает службы**: `sudo systemctl enable --now kezekshi-executor kezekshi-fixer`. Журнал: `journalctl -u kezekshi-executor -f`.
7. **Приёмка части A**: `duty/replay.py` с реальной репликой выбирает те же сценарии и исходы, что фикстуры `eval/scenarios/`, и не хуже прогона 11.12 на `eval/cases/` (59 из 60). Включение в Support: сначала B7 (флаги `dutyAgentEnabled`, `dutyEnabled`), затем правки по C8.

Обновление кода: таймер `kezekshi-fetch.timer` раз в 15 минут делает `git pull --ff-only` обеих копий навыков. Службы подхватят новый код после `sudo systemctl restart kezekshi-executor kezekshi-fixer`; перезапуск делает владелец.

Остановка: `sudo systemctl disable --now kezekshi-executor kezekshi-fixer`. Задания в Support при этом остаются в очереди, сторож пишет дежурному и владельцу.

## Основной путь: VM от компании внутри сети

Решение от 30.11.2026. Студенческая VM в Azure, где стоит сервис логов, не подходит: на ней 1 ГБ памяти, а агенту нужно 4 ГБ.

На VM внутри сети шаг 3 (WireGuard) не нужен: база и Kibana доступны напрямую, конфликта с личным VPN владельца нет. Шаги 2, 4 (таймер) и 6 выполняет скрипт, шаг проверки тоже:

```bash
sudo bash deploy/bootstrap.sh                                  # пакеты, пользователи, папки, venv, шаблоны env, юниты, таймер
sudo bash deploy/add-duty-user.sh <имя> <файл с открытым ключом>   # на каждого дежурного
bash deploy/check.sh                                           # под пользователем дежурного
```

Скрипты проверены только на синтаксис: на настоящей VM их ещё никто не запускал. Секреты скрипты не просят и не пишут.

Что попросить у DevOps:

- Ubuntu 22.04 или новее, 2 ядра, 4 ГБ памяти, 30 ГБ диска, внутри сети компании.
- С VM должны открываться реплика Postgres и Kibana.
- Отдельная роль базы только на чтение для агента (новая, например `kezekshi_ro`, либо уже существующая `claude_readonly`): `SELECT` на схему `public`, `default_transaction_read_only = on`, `statement_timeout = 60s`, до 5 подключений.
- Исходящий HTTPS в интернет: Claude (как минимум `api.anthropic.com` и `claude.ai`; полный список доменов в документации Claude Code по сетевым настройкам), `gitlab.com`, `github.com`. Без него не будет ни агента, ни входа с телефона.
- Входящий доступ только по SSH для разработчиков, по ключам. Портов наружу не нужно.
- Права sudo владельцу на время настройки.
- Пароль этой роли, адрес и порт реплики.

Отдельный конфиг WireGuard для VM внутри сети не нужен.

Остальные разделы ниже описывают те же шаги подробно и вариант с внешней VM через WireGuard.

## 0. Что должно быть до начала

| Что | Откуда | Есть? |
|---|---|---|
| Адрес и ключ SSH той VM, где стоит `juz40-vpn-logs` | у владельца | уточнить |
| Конфиг WireGuard | личный конфиг владельца, уже лежит на VM в `~/juz40-vpn-logs/secrets/wg0.conf` | да |
| Пароль роли `claude_readonly`, адрес и порт реплики | у того, кто администрирует базу | нет |
| Токен GitLab с правом чтения кода трёх проектов | создан владельцем | да |
| Подписка Claude у каждого дежурного | — | да |

Без пароля базы этап 1 можно пройти наполовину: код, плейбуки и логи заработают, запросы к базе нет.

## 1. Проверить VM

Выполняет Claude.

```bash
nproc; free -h; df -h /; lsb_release -ds; docker ps --format '{{.Names}} {{.Status}}'
```

Нужно: 4 ГБ памяти и 30 ГБ свободного диска. Если меньше, берём новую VM, и дальше всё то же самое.

## 2. Пользователи и папки

Выполняет Claude.

```bash
sudo groupadd -f kezekshi
sudo mkdir -p /srv/kezekshi/{repos,skills,cases,work} /etc/kezekshi
sudo chown -R root:kezekshi /srv/kezekshi && sudo chmod -R 755 /srv/kezekshi
sudo chmod 2775 /srv/kezekshi/cases          # писать дежурным можно только сюда
sudo chown root:kezekshi /etc/kezekshi && sudo chmod 750 /etc/kezekshi
```

Папка `work` с общими настройками (`.claude/settings.json`, `.mcp.json`) принадлежит root и закрыта от записи для группы: иначе сессия дежурного могла бы подменить собственные ограничения.

Каждому дежурному свой пользователь Linux в группе `kezekshi`:

```bash
sudo adduser --disabled-password --gecos "" <имя> && sudo usermod -aG kezekshi <имя>
```

## 3. WireGuard: дать хосту доступ к базе и Kibana

Выполняет владелец. **Не проверено**, это самый рискованный шаг.

Сейчас туннель поднят внутри контейнера `juz40-wg`, и через него ходит только контейнер сервиса логов. Claude Code работает на самой VM, вне контейнера, поэтому туннель должен быть виден хосту.

1. В `secrets/wg0.conf` к `AllowedIPs` добавить подсеть базы. Сейчас там только Kibana. Подсеть реплики сообщит администратор базы.
2. Поднять туннель на хосте и перевести сервис логов на сеть хоста:

```bash
cd ~/juz40-vpn-logs && docker compose down
sudo cp secrets/wg0.conf /etc/wireguard/wg0.conf && sudo chmod 600 /etc/wireguard/wg0.conf
( sleep 300; sudo wg-quick down wg0 ) &      # страховка: через 5 минут туннель сам опустится
sudo wg-quick up wg0
```

Сразу открыть **второе** SSH-подключение к VM. Если оно установилось, маршруты не задели SSH. Тогда отменить страховку (`kill %1`) и только после проверок ниже включить автозапуск: `sudo systemctl enable wg-quick@wg0`. Если второе подключение не проходит, ничего не делать: через 5 минут туннель опустится сам. Включать автозапуск до этой проверки нельзя: ошибка в маршрутах пережила бы перезагрузку.

В `docker-compose.yml` сервиса логов заменить `network_mode: service:wireguard` на `network_mode: host`, убрать контейнер `wireguard`, затем `docker compose up -d`. С сетью хоста порт сервиса логов перестаёт быть скрытым за Caddy, поэтому сервис должен слушать только `127.0.0.1`. Проверка: `sudo ss -ltnp | grep 8080` показывает `127.0.0.1:8080`, а не `0.0.0.0:8080`. Как задать адрес прослушивания в этом сервисе, **не проверено**; если он слушает все адреса, закрыть порт файрволом VM и списком безопасности облака.

3. Проверить:

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://<адрес Kibana>:5601/api/status    # ждём 200
nc -zv <адрес реплики> <порт>                                                     # ждём succeeded
curl -s localhost:8080/health                                                     # сервис логов: ok true
```

`AllowedIPs` должен остаться списком подсетей, а не `0.0.0.0/0`: иначе VM потеряет SSH.

Пока VM работает на личном конфиге владельца, включение того же конфига на его ноутбуке обрывает туннель VM. Кнопка «выключить VPN-сервис» в Support после переноса туннеля на хост перестанет работать; вместо неё `sudo systemctl stop wg-quick@wg0`.

Откат шага: `sudo systemctl disable --now wg-quick@wg0`, вернуть прежний `docker-compose.yml`, `docker compose up -d`.

## 4. Копии кода

Токен вводит владелец, остальное выполняет Claude.

Копиями владеет служебный пользователь `kezekshi-git` в группе `kezekshi`:

```bash
sudo adduser --system --ingroup kezekshi --home /var/lib/kezekshi-git --shell /bin/bash kezekshi-git
sudo chown kezekshi-git:kezekshi /srv/kezekshi/repos
sudo -u kezekshi-git git config --global credential.helper store    # файл ~/.git-credentials этого пользователя
```

Владелец один раз клонирует под этим пользователем (`sudo -iu kezekshi-git`) и на запрос пароля вставляет токен; имя пользователя любое, например `oauth2`:

```bash
cd /srv/kezekshi/repos
git clone https://gitlab.com/juz40.edu.kz/juz40.git
git clone https://gitlab.com/juz40.edu.kz/juz40-front.git
git clone https://gitlab.com/juz40.edu.kz/juz40-mobile.git
chmod 600 ~/.git-credentials
```

Токен лежит в домашней папке `kezekshi-git` и читается только им. Дежурные и агент его не видят: читать код им позволяет группа, а не токен.

Клоны полные, без `--depth`: история нужна, чтобы называть автора фичи.

Обновление по таймеру, раз в 15 минут. Файлы `/etc/systemd/system/kezekshi-fetch.service` и `.timer`:

```ini
[Service]
Type=oneshot
User=kezekshi-git
ExecStart=/bin/sh -c 'for r in /srv/kezekshi/repos/*; do git -C "$r" fetch --all --prune --quiet; done'
```

```ini
[Timer]
OnBootSec=2min
OnUnitActiveSec=15min
[Install]
WantedBy=timers.target
```

Включить таймер, иначе копии молча устареют:

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now kezekshi-fetch.timer
systemctl list-timers kezekshi-fetch.timer      # в колонке NEXT должно стоять время
```

Скилл читает код из `origin/master` и `origin/main`, поэтому рабочую копию переключать не нужно.

Проверка: `git -C /srv/kezekshi/repos/juz40 log -1 --format='%h %ad' origin/master` показывает свежий коммит. Если клонирование отклонено, токену не хватает права на чтение кода; дизайн допускает добавить чтение Commit, Branch и Repository History.

Проверка границы: `git -C /srv/kezekshi/repos/juz40 push --dry-run` должен завершиться отказом.

## 5. Скилл и плейбуки

Выполняет Claude.

```bash
cd /srv/kezekshi/skills && git clone https://github.com/c213code/juz40-kezekshi-skills.git
```

Репозиторий приватный: владелец добавляет ему ключ только на чтение (GitHub → репозиторий → Settings → Deploy keys) либо клонирует своим входом.

Каждому дежурному:

```bash
mkdir -p ~/.claude/skills && ln -s /srv/kezekshi/skills/juz40-kezekshi-skills/kezekshi ~/.claude/skills/kezekshi
```

Проверка: `python3 /srv/kezekshi/skills/juz40-kezekshi-skills/kezekshi/scripts/check_playbooks.py` печатает «нарушений нет».

## 6. Окружение

Выполняет Claude. Файл `/etc/kezekshi/env`, права `640`, группа `kezekshi`:

```bash
KIBANA_URL=http://<адрес Kibana>:5601
KEZEKSHI_REPOS=/srv/kezekshi/repos
KEZEKSHI_CASES_DIR=/srv/kezekshi/cases
```

Подключить всем: строка `set -a; . /etc/kezekshi/env; set +a` в `/etc/profile.d/kezekshi.sh`.

Проверка: `python3 ~/.claude/skills/kezekshi/scripts/logs.py --check` печатает `OK (Kibana)`.

## 7. Claude Code и база

Claude Code ставит Claude, пароль базы вводит владелец.

```bash
curl -fsSL https://claude.ai/install.sh | bash
```

MCP-сервер базы называется `kezekshi-db`, так его ждёт скилл. Какой именно сервер Postgres взять, **не проверено**: нужен тот, что открывает только транзакции на чтение и берёт строку подключения из окружения. Требования к настройке:

- строка подключения лежит в `/etc/kezekshi/db.env` (права `640`, группа `kezekshi`), её вписывает владелец. Пароль виден дежурным: это принятое в дизайне решение, у них есть личные учётки базы с большим доступом. Агенту чтение этого файла запрещено настройками шага 8;
- пользователь базы `claude_readonly`, хост — реплика;
- сервер описан в `/srv/kezekshi/work/.mcp.json`, чтобы он был одним для всех дежурных.

Проверка границы, обязательна перед тем, как пускать дежурных. Все четыре запроса только читают; пробовать запись «на удачу» нельзя: на мастере она выполнилась бы.

```sql
select current_user,                                             -- ждём claude_readonly
       pg_is_in_recovery() as is_replica,                        -- ждём true
       current_setting('default_transaction_read_only') as ro,   -- ждём on
       has_table_privilege(current_user, 'public.users', 'UPDATE') as can_write;  -- ждём false
```

Если хоть одно значение другое, подключение не то: остановиться и не пускать дежурных.

## 8. Общие настройки проекта

Выполняет Claude. Файл `/srv/kezekshi/work/.claude/settings.json`, владелец root, чтение для группы. Формат правил **сверить с документацией Claude Code** перед записью; смысл такой:

- запрещено: `git push`, запись и правка файлов вне `/srv/kezekshi/cases`, чтение `/etc/kezekshi/**` и `/etc/wireguard/**`, любые сетевые команды, кроме `logs.py`;
- разрешено без вопроса: чтение и поиск по `/srv/kezekshi/**`, инструменты `kezekshi-db`, `python3 …/scripts/logs.py`, `python3 …/scripts/case.py`, `git log|show|blame|grep` в копиях кода.

Это мягкая граница для интерактивной сессии. Жёсткие границы заданы шагами 4 и 7: у VM нет ни права записи в базу, ни права на push.

## 9. Вход через приложение

Выполняет каждый дежурный под своим пользователем.

```bash
cd /srv/kezekshi/work && tmux new -s kezekshi
claude            # первый запуск: войти под своим аккаунтом Claude, подтвердить доверие папке
claude remote-control
```

Команда показывает ссылку и QR-код и один раз спрашивает разрешение включить Remote Control. Для подписок Team и Enterprise Remote Control сначала включает владелец организации.

После первого ручного запуска процесс держит служба пользователя `~/.config/systemd/user/kezekshi-rc.service`. **Не проверено**, работает ли `claude remote-control` без терминала; если нет, служба запускает его внутри `tmux`:

```ini
[Service]
WorkingDirectory=/srv/kezekshi/work
EnvironmentFile=/etc/kezekshi/env
ExecStart=/usr/bin/tmux new-session -d -s kezekshi-rc 'claude remote-control'
RemainAfterExit=yes
Restart=on-failure
[Install]
WantedBy=default.target
```

```bash
systemctl --user enable --now kezekshi-rc && sudo loginctl enable-linger <имя>
```

Служба не читает `/etc/profile.d`, поэтому окружение подключено строкой `EnvironmentFile`. Без неё `KEZEKSHI_REPOS` пуст, и скилл решит, что работает на ноутбуке. Проверка в сессии с телефона: попросить Claude показать `echo $KEZEKSHI_REPOS`, ждём `/srv/kezekshi/repos`.

По документации процесс завершается примерно через 10 минут без сети, поэтому после обрыва туннеля его нужно поднять заново.

## 10. Сеть наружу

Выполняет владелец. Входящие порты: только SSH и 443 сервиса логов, как сейчас. Агенту входящий порт не нужен.

Ограничение исходящего трафика списком адресов (Anthropic, GitLab, реплика, Kibana) в дизайне есть, но обычным файрволом по именам хостов оно не делается: адреса Anthropic и GitLab меняются. На этапе 1 исходящий трафик не ограничен, это известный пробел.

## 11. Готово, когда

Дежурный с телефона открывает приложение Claude, раздел Code, сессию на VM, вставляет обращение и получает разбор, в котором есть:

1. номер случая и ссылка на плейбук, если он нашёлся;
2. данные из базы (значит, работает шаг 7);
3. строки из логов (шаги 3 и 6);
4. место в коде прод-ветки и автор (шаг 4);
5. готовый «Ответ в чат» на казахском.

И две проверки границ пройдены: запись в базу отклонена, `git push` отклонён.

## 12. Откат целиком

Сначала сохранить случаи: в них разборы и скрипты правок.

```bash
sudo tar czf ~/kezekshi-cases-$(date +%F).tgz -C /srv/kezekshi cases
systemctl --user disable --now kezekshi-rc                 # каждому дежурному
sudo systemctl disable --now kezekshi-fetch.timer
sudo rm /etc/systemd/system/kezekshi-fetch.service /etc/systemd/system/kezekshi-fetch.timer /etc/profile.d/kezekshi.sh
sudo rm -rf /srv/kezekshi /etc/kezekshi /var/lib/kezekshi-git
sudo deluser kezekshi-git                                  # и пользователей дежурных, если они больше не нужны
```

Туннель возвращается по откату шага 3; после него удалить `/etc/wireguard/wg0.conf`, в нём приватный ключ. База, GitLab и Support при этом не затронуты: VM в них ничего не писала.
