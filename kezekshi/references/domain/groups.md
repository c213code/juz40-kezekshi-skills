# Группы, кураторы, перевод и «Зерттеу»

Знания о системе: как устроено, где в коде. Без случаев и ответов: они в плейбуках. Код: juz40 origin/master, juz40-front origin/main. Время в базе UTC, Алматы +5.

## Членство в группе

- Куратор = группа: `groups.curator_id`, имя группы обычно «<имя> тобы». Группа принадлежит потоку и курсу (`groups.stream_id`, `groups.course_id`).
- Членство: `groups_students`, первичный ключ `(group_id, user_id)`. Исключение не удаляет строку, а ставит `excluded_from_group_time` и `excluded_by`. Код: `GroupAppService.removeUserFromGroupRel`.
- Повторное добавление в группу, где есть старая исключённая строка, работает: `addUserToGroupRel` сохраняет запись с тем же ключом, JPA делает `merge`, и строка оживает (исключение снимается, `added_to_group_time` новое, `created_at` старое). SQL для этого не нужен. Код: `GroupAppService.addUserToGroupRel`, `GroupStudentRelService.save`. На проде таких оживших строк тысячи.
- `added_by` пустой — запись сделала автоматика после оплаты. `excluded_by` пустой — исключила оплата: форма «Төлемді түзету», возврат, перенос денег, кредит (`removeUserFromStreamGroupRels(..., null)` в `CommerceOperationsService`, `StudentCreditService`). Автора искать в `payment_histories.author_id` / `manager_id` в ту же секунду.
- Запрос по всем группам ученика, с исключёнными и удалёнными: `queries/groups-student-memberships.sql`.

## Перевод между группами

- `POST /v1/manager/commerce/enroll/transfer` (роли ADMIN, HEAD_TEACHER), тело `{"studentId","streamId","fromGroupId","toGroupId"}`. Код: `ManagerEnrollService.transfer` → `GroupAppService.studentSwapGroupInStream`.
- Условия: обе группы одного потока и одного курса, ученик активен в `fromGroupId`. Иначе ошибки `group_streams_are_different`, `group_courses_are_different`, `student_is_not_in_group`.
- Перевод исключает из старой группы, добавляет в новую и переносит прогресс курса в новую группу (`ProgressRepository.changeStudentOldProgresses`). Денег и оплат не касается.
- `fromGroupId = null` — посадка в группу, если поток у ученика есть (оплата, выдача или оплаченный месяц не раньше текущего), а в живой группе этого курса его нет. Если нет «связки» оплаты с потоком, создаётся выдача 0 ₸ со связкой. Ответ «Оқушы бұл курстың тобында бар» — ученик уже в живой группе курса, нужен обычный перевод. Код: `ManagerEnrollService.transfer`, `ownsStream`, `ensureCabinetLink`.
- Тот же перевод без API: `PATCH /v1/admin|headteacher/streams/<stream_id>/students/<student_id>/swapgroup`, в интерфейсе завуча и админа это страница распределения потока по группам (`catalogue-divide-stream.component.ts`, juz40-front).
- Сменить куратора у всей группы (`groups.curator_id`) значит сменить его всем её ученикам; для одного ученика это перевод.
- Запрос по группам потока с наполненностью: `queries/groups-stream-groups.sql`.

## Удалённая группа

- Сущность `Group` с `@Where(deleted=false)`: удалённую группу API не находит, перевод из неё падает. Выход — посадка (`fromGroupId = null`) в живую группу или восстановление группы в БД (`groups.deleted = false`).
- Удаление группы из админки (`GroupAppService.deleteCourseGroup`) удаляет активные строки `groups_students` физически и ставит `deleted = true`. Прогресс остаётся со старым `group_id`, поэтому `groups-student-memberships` показывает такую группу как `no_row`. Удалённые другим путём группы могут хранить активные строки.
- Кабинет удалённые группы не показывает (`getAllInfoByStudentId`, условие `not g.deleted`).

## Курс в «Менің курстарым»

- Курс виден, только если есть успешная оплата (`status = 'SUCCESS'`, `old_payment_history_id is null`), связанная с потоком в `payment_histories_streams`, и запись в группе не исключена. Код: `GroupRepository.getAllInfoByStudentId`.
- Прямая вставка в `groups_students` связку не создаёт: курс не появится. Перенос денег на другой поток снимает связку и исключает из групп старого потока (`PaymentHistoryRepository.unlinkStudentStreams`).
- Запрос по потокам ученика: в группе ли он, есть ли связка, какие месяцы оплачены: `queries/groups-stream-access.sql`.

## Форма «Төлемді түзету» (ru «Правка оплаты»)

- Только роль ADMIN (`AdminPaymentFormController`). Куратор и менеджер её не проводят.
- Месяц на строке потока: ячейка «ұзарту»; цена 0 ₸ проводится сразу («0 ₸ — сілтеме жоқ, бірден жүргізіледі»). При продлении своего потока можно выбрать группу («Топ»), туда ученика посадят сразу (`PaymentFormGroupSeating`).
- Подарок месяца, который у предмета уже занят другим потоком ученика (повтор: отучился месяц в одном потоке и повторяет в другом), форма проводит предупреждением `GIFT_REPEAT`, а не отказом. Оплатить такой месяц второй раз нельзя. Код: `CompositionWaivers.Rule`, `StudentGroupMonthlyPaymentAppService.validateManualGrant`.

## Автозапись после оплаты

- Группу выбирает `GroupRepository.findGroupForAutoEnrollment`: сначала группа с «default group» в имени, затем наименее заполненная живая группа курса, при равенстве меньший `id`. Вызовы: `GroupAppService.enrollIntoStream`, `enrollIntoCourse`.
- Исключения для «Зерттеу» в коде нет. На проде автозапись в «Зерттеу» продолжается (сотни записей за месяц, 30.11.2026).

## Группы «Зерттеу»

- Служебные группы для исследовательских и тестовых аккаунтов, имя ровно `Зерттеу`, `curator_id` пустой (на проде все такие). Учеников в них мало, поэтому их выбирает автозапись.
- Выдача и форма проходят проверку состава `validateManualGrant`: потолок 4 предмета в месяц не снимается ничем; лимит 3 потока SMART одной когорты, «предмет занят», МС-гейт снимаются в форме ADMIN предупреждением. Поэтому тестера на все потоки когорты сажают в «Зерттеу» прямо в БД.
- `POST /v1/manager/commerce/enroll/grant` (ADMIN) создаёт выдачу 0 ₸ со связкой, но добавляет ещё бонусные потоки.
- Запрос по покрытию когорты группами «Зерттеу» и членству аккаунтов: `queries/groups-zertteu-coverage.sql`.
