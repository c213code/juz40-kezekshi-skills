# Оплата, окна, выдачи и кредиты

Знания о системе: как устроено, где в коде. Без случаев и ответов: они в плейбуках. Код: juz40 origin/master, juz40-front origin/main. Время в базе UTC, Алматы +5. Полный свод коммерции в самом репозитории: `juz40:docs/context/commerce.md`.

## Таблицы

- `payment_histories` — платёж или ссылка: `status` (`CREATED`, `SUCCESS`, `CANCELLED`), `total_price` строкой (ноль ищется регуляркой `~ '^\s*0+(\.0+)?\s*$'`), `grant_reason`, `applied_credit`, `old_payment_history_id` (доплата V1), `manager_id`, `author_id`, `mail`, `student_id`.
- Почта в `payment_histories.mail` и `student_credits.mail` хранится в разном регистре. Сравнивать только `lower(mail) = lower(:email)`, обычное `=` теряет строки.
- `payment_allocations` — леджер: строка = событие, состояние = `sum(paid)`. Виды (`kind`): `LADDER`, `SURCHARGE`, `SWAP_IN/OUT`, `CORRECTION`, `CREDIT`, `FORGIVEN`, `REFUND`, `MARKER`, `CONCESSION`, `COMPENSATION` и др. Код: `AllocationKind`.
- `stream_payment_dates` — окна оплаты потока (`payment_accessible_from/to`, `billed_year/month`). `student_group_monthly_payments` — отметка «окно оплачено» (ученик × окно × платёж-носитель).
- `payment_histories_streams` — связка платёж ↔ поток: по ней кабинет видит курс.
- Вью `v_paid_windows` — отметка окна SUCCESS-платежа без удалённых; `granted` = выдача. Миграция `db/changelog/2026/10/05/003-JUZ40-paid-windows-view.sql`.

## Карточка курса и «Курс төленбеген»

- Карточка в «Менің курстарым» есть, только если у ученика есть SUCCESS-платёж (`student_id` = ученик, не доплата V1) со связкой на поток. Код: `PaymentHistoryRepository.existsMainSuccessLink`, `GroupRepository.getAllInfoByStudentId`. Подробнее о членстве: `domain/groups.md`.
- После замены или переноса денег (`SWAP_OUT`) связка снимается, а запись в группе иногда остаётся. Карточки нет, и это верно: денег на потоке нет.
- «Курс төленбеген» показывается, когда самое раннее неоплаченное окно потока уже закрылось (`prolongDeadlineTo` в прошлом). Фронт: `student-courses.component.html`, ключ `COURSE_NOT_PAID`.
- Кабинет считает окно оплаченным по своему CTE `closestNonPayedSpd`: отметка ученика, платёж SUCCESS с `student_id` ученика и без `old_payment_history_id`. Доступ к урокам смотрит вью `v_paid_windows`, где доплата V1 считается. Поэтому окно, отмеченное только доплатой V1, даёт «Курс төленбеген» при открытых уроках (на проде 14 таких окон, 30.11.2026).
- Карточки кешируются на 15 минут и читаются с реплики. Сброс: `POST /v1/test/students/all-info/cache/clear?studentId=<id>` (ADMIN, `TestController`). Операции ядра сбрасывают кеш сами.
- Запрос по окнам и связкам ученика: `queries/payments-stream-windows.sql`.

## Сверка доступа

- Правило: в семейном непробном потоке отмечены все окна от месяца входа до последнего месяца с позицией. Позиция месяца — деньги (`sum(paid) > 0` без `FORGIVEN`, `CREDIT`, `MARKER`) или живой подарок (`SURCHARGE` выдачи с человеческой причиной). Окна раньше месяца входа открываются «доступом до входа» (`PRE_ENTRY_ACCESS`). Код: `AccessReconcileService.ensureAccess`, `PaymentAllocationRepository.accessPositions`.
- Сверка идёт сама: при оплате, выдаче, форме ADMIN и ночью в 03:20 UTC (`AccessReconcileScheduler`, только пары с месяцами не старше трёх назад).
- Вручную: `POST /v1/manager/commerce/enroll/reconcile` с телом `{"studentId","streamId"}`, только ADMIN (`ManagerEnrollController`). `reconcile-all` не запускать. Кеш кабинета сверка не сбрасывает.
- Месяц без позиции после входа сверка не трогает: это долг, и «Курс төленбеген» верен.

## Выдача за 0 ₸

- Выдача = SUCCESS-платёж 0 ₸ с `grant_reason`, связкой (для нового потока), отметками окон и строкой леджера `SURCHARGE` 0/0 на каждый предмет месяца. Код: `GrantStubs.saveStub`, `grantDrafts`.
- Человеческие причины: `LATE_ENTRY_TEST`, `GROUP_TRANSFER`, `SELECTION`, `SPONSORED`, `SERVICE`, `OTHER` (с комментарием). Системные (`LEGACY_MANUAL`, `MANUAL_V1`, `FUNNEL`, `BONUS`, `REVOKE`, `PRE_ENTRY_ACCESS`, `CREDIT_RESTORE`, `FORGIVEN_REOPEN`) человеку запрещены. Код: `GrantStubs.requireHumanReason`, `GrantReason`.
- Интерфейс: форма ADMIN «Төлемді түзету» (`/admin/payment-edit`), «+» месяц с суммой 0 проводится сразу. Модалка «Оқушыны отырғызу» во фронте не открывается (кнопки нет), выдача вне формы — только API `POST /v1/manager/commerce/enroll/grant` (ADMIN).
- Подарки внутри платной ссылки менеджера: `payment_link_gifts`, исполняются при оплате ссылки, исполненный стаб — `executed_payment_id`. Живой комментарий менеджера часто лежит там, а не в `payment_histories.comment` стаба.
- `OTHER` без сотрудника на потоках типа `OTHER` — системные бонусные курсы (десятки тысяч в месяц), это не выдачи.
- Выгрузка выдач за период: `queries/payments-zero-grants.sql`.

## Кредиты

- `student_credits`: `BOOKING` (бронь 10 000, со сроком), `RENEWAL_PREPAYMENT` (предоплата продления 5 000, со сроком), `REFUND_CREDIT` (бессрочный, доступ не трогает; исключение — сгоревшая предоплата продления, применённая «Қолдану»: новый `REFUND_CREDIT` со сроком, сгорает снова, `StudentCreditService.reviveBurned`). Откуда кредит — поле `origin` в `payments-student-credits`: по заявке и платежу-источнику, а у кредита «только сотрудник» (`grantRefundCredit` без источников: возврат списанного, перенос оплаты, прошедший месяц, SQL 1-01) — по 0-операции-носителю рядом по времени. Код: `CreditType`, `StudentCredit`.
- Живой кредит: `consumed_at` пуст, `expires_at` пуст или в будущем. Ищется по `student_id` ИЛИ `lower(mail)`. Следующая ссылка зачитывает его сама (`applied_credit`), старейший первым. Код: `StudentCreditService.liveCredits`, `consumeUpTo`, `StudentCreditRepository.findUnconsumedOfStudent`.
- Инвариант: сумма строк `CREDIT` в леджере ученика равна живому остатку. Рождение кредита пишет `CREDIT +N`, зачёт и сгорание `CREDIT −N`. Прямая вставка в `student_credits` без строки леджера его ломает.
- Сгорание просроченного: шедулер каждый час в :15, `consumed_at`, `remaining = 0`, `burn_operation_id` → 0-операция без ученика `CREDIT −N` (поток-якорь) + `FORGIVEN +N`. Сгоревшая предоплата снимает окна, сгоревшая бронь выводит из групп неоплаченных потоков. Код: `StudentCreditService.expireOverdue`, `recordCreditBurn`.
- Ручки удаления или начисления произвольной суммы нет. Законные пути дать кредит:
  - списанное (`FORGIVEN`) → кредит: `GET` и `POST /v1/manager/commerce-requests/desk/forgiven[/restore]`, только ADMIN, во фронте блок недостижим (форма возврата скрыта). Код: `CommerceOperationsService.restoreForgivenAsCredit`.
  - сгоревшая бронь или предоплата → «Қолдану» в корзине менеджера (во фронте только роль MANAGER), живёт до конца дня +5 дней. Код: `StudentCreditService.reviveBurned`.
  - оплаченный месяц → кредит: форма «Төлемді түзету», «−» месяца и «Возврат» на «Кредит (баланс)» (ADMIN).
- Запросы: `queries/payments-student-credits.sql` (каждый кредит и его судьба), `queries/payments-credit-state.sql` (остаток, леджер, открытые ссылки и заявки, списанное).

## Права на операции

- ADMIN: форма «Төлемді түзету», выдача и отзыв, сверка, списанное → кредит, сброс кеша кабинета.
- MANAGER: корзина «Оқушы: сатып алу / ауыстыру», «Қолдану» сгоревшего кредита.
- Возврат денег наружу — только ADMIN и INTERNAL_MANAGER. Код: `@PreAuthorize` в `ManagerEnrollController`, `ManagerCommerceRequestController`.
