# Родители

Знания о системе: как устроено, где в коде. Без случаев и ответов: они в плейбуках.
Код — juz40, origin/master, если не сказано иное. Время в базе в UTC, Алматы +5.

## Связь родителя и ребёнка

- Родитель — отдельный пользователь с ролью `PARENT` в `users.roles`; у ребёнка `users.parent_id` = id родителя. Детей родителя ищут по `parent_id` (`ParentService.getStudents`).
- Номер родителя меняют из профиля ученика: если родитель уже привязан, `relinkOrChangeParentPhone` меняет телефон **этому** родителю и задевает его других детей. Сначала отвязать, потом вписывать другой номер.

## Отчёт родителю в WhatsApp

- Рассылки планируются в понедельник 00:30 по Алматы на закрытую неделю, уходят в среду 10:00 по Алматы (`parent_report_dispatches.scheduled_at` = 05:00 UTC). Типы `WEEKLY` и `MONTHLY`. Код: `ParentReportScheduler`, `ParentReportDispatchService.planWeek`.
- Отчёт (`parent_reports`) строится только ученику с родителем (`parent_id`), активной группой, рейтинговым уроком в окне 21 дня и хотя бы одной оплаченной группой; потоки только IELTS / General English не учитываются. Отчёт всегда виден в кабинете родителя во вкладке «Рейтинг».
- WhatsApp: `ParentReportDeliveryService.enqueueDue` раз в минуту берёт отправленные отчёты без доставки, только если шаблон включён (`feature_toggles`: `Notification.WhatsApp.Template.PARENT_REPORT_WEEKLY.Enabled` / `…MONTHLY…`) и отчёт не старше 48 часов. Позже включённый шаблон старые отчёты не досылает.
- Доставка — строка `parent_report_deliveries` (связь с `whatsapp_delivery_attempts` через `attempt_id`). Без родителя или нормализуемого номера — сразу `FAILED` с `NO_PARENT` / `NO_PHONE`, без попытки. Код: `ParentReportDeliveryWriter.enqueue`.
- Статусы доставки `PENDING → SENT → DELIVERED → READ` или `FAILED`; в `failure_reason` попадает код Meta. `131026` — сообщение недоставляемо (нет WhatsApp, старое приложение, не приняты условия, номер заблокировал JUZ40); `131042` — проблема оплаты бизнес-аккаунта Meta (наша сторона).
- Резервной SMS у отчёта нет намеренно (решение проекта, `docs/structure/modules/parentreport/whatsapp.md`): `WhatsAppOutboxService.sendFallback` ставит `FALLBACK_FAILED` и `NO_FALLBACK`. Повторной отправки отчёта нет.
- На 30.11.2026 WhatsApp-шаблон недельного отчёта выключен (с 24.11 23:20 по Алматы), месячного — не включался: отчёты только в кабинете.
- Запрос: `queries/parents-report-delivery.sql`.

## Публичная оферта

- Родитель подписывает оферту через Sigex: eGov Mobile по QR (`EGOV`) или ЭЦП с компьютера (`CMS`). Попытки — `parent_offer_attempts` (`PENDING, SIGNED, FAILED, CANCELED, EXPIRED`, `failure_code`), подписи — `parent_offer_signatures`. Код: `ParentOfferAppService`, `ParentOfferEgovService`.
- ИИН берётся из профиля родителя (`users.iin`); фронт спрашивает его, только если поле пустое (`parent-offer-signing.component.ts`, juz40-front). Бэкенд проверяет лишь 12 цифр (`updateIin`), дату рождения и контрольную цифру не проверяет. С ошибочным ИИН каждая попытка падает: из родителей с отказами и без подписи за 30 дней примерно у 60 % ИИН некорректен.
- Коды: без кода `FAILED` — eGov/Sigex вернул `fail` (`ParentOfferEgovService.inspect`), ответ Sigex в базе не хранится, только в логах; `SIGNATURE_ID_MISMATCH` — id подписи от Sigex не совпал (`submitCms`, `finishEgov`), чаще всего тоже при неверном ИИН; `SIGNER_IIN_MISMATCH` — подписал человек с другим ИИН.
- QR одноразовый и с ограниченным сроком; истёкшая попытка хранится как `EXPIRED`, но фронту отдаётся как `FAILED`, и родитель видит ошибку. Новая попытка (`POST /v1/parent/offer/attempts`) выдаёт новый QR.
- Норма: родителей с `FAILED` без кода за сутки 10–20 % от числа подписавших. Больше, чем подписавших, — массовый сбой.
- Ручная отметка: куратор и админ ставят «подписано» во вкладке «Оферта» ученика (`PATCH /v1/users/{studentId}/parent-offer/{documentId}`); это подпись с пустым `sigex_sign_id` и заполненным `created_by`. Электронную подпись снять нельзя.
- Скрин eGov «Сәтті қол қойылды» не доказательство: подпись есть, только если есть строка в `parent_offer_signatures`.
- Запросы: `queries/parents-offer-attempts.sql` (родитель), `queries/parents-offer-failures.sql` (общая картина за сутки).

## Родительский NPS

См. `domain/surveys.md`, раздел «NPS ученика и родителя».
