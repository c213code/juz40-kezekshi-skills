# Аккаунты: кеш, служебные ручки, токен, номер телефона

Знания о системе: как устроено, где в коде. Без случаев и ответов: они в плейбуках. Код: juz40 origin/master, juz40-front origin/main.

## Кеш кабинета и профиля (Redis)

- Ключ в Redis: `<кеш>::<ключ>`. Ключи кешей ученика начинаются с его id. Имена кешей: `CacheName.java`, сроки жизни: `CacheConfiguration.java`.

| Кеш | Ключ | Срок | Что на экране |
|---|---|---|---|
| `studentAllInfoCache`, `studentInfoV1Cache`, `studentInfoV3Cache` | `<student_id>` | 15 мин | список курсов «Менің курстарым» (`GroupService`) |
| `userProfileCache` | `<user_id>` | 20 мин | профиль: имя, почта, телефон, родитель (`UserAppService.getCurrentUserDto`) |
| `studentGroupsThemesLessonsProgressesProjection` | `<student_id>_<group_id>` | 2 ч | темы и уроки группы с прогрессом (`LessonService`) |
| `studentCourseFolderCache` | `<student_id>_<group_id>` | 2 ч | папки курса (`StudentCourseAppService`) |
| `studentLessonAndProgressCache` | `<student_id>_<group_id>_<lesson_id>` | 2 ч | страница урока и его прогресс (`StudentCourseAppService`) |
| остальные кеши без своей настройки | — | 60 мин | — |

- `id` группы и урока видны в адресе урока у ученика: `…/<group_id>/<тип урока>/<lesson_id>`. Маршрут `:groupId` в `student.module.ts`, `:lessonId` в `course.routes.ts` (juz40-front).
- Коммерческие операции (перевод, оплата, кредиты, удаление формы оплаты) сами сбрасывают все кеши кабинета ученика: один проход SCAN фоном после коммита. Код: `CacheServiceImpl.evictAllStudentCaches`, вызовы в `CommerceOperationsService`, `PayboxPaymentIntegrationService`, `StudentCreditService`. Профиль (`userProfileCache`) туда не входит.
- Не сбрасывать никогда: `jwtDeviceCache` (токены входа по устройствам, 30 дней) и `userSessionCache` (5 мин) — ученика выбьет из сессии; `*SessionActiveCache`, `*AnswersCache`, `studentInteractiveLessonPassingCache` — там идущие попытки.

## Служебные ручки `/v1/test`

- Весь `TestController` доступен только роли ADMIN с 28.10.2026 (DV-8246). До этого ручки были открыты без токена.
- `POST /v1/test/students/all-info/cache/clear?studentId=<student_id>` сбрасывает только три кеша списка курсов (`studentAllInfoCache`, V1, V3) точным ключом, без прохода по Redis. Остальные кеши кабинета она не трогает. Ответ `{"studentId":…,"cleared":true}`. Код: `TestController.clearStudentAllInfoCache` → `CacheServiceImpl.evictStudentAllInfoCache`.
- `POST /v1/test/evicting` с параметром `prefix` делает Redis `KEYS <prefix>*` и удаляет всё найденное, возвращает число ключей. Каждый вызов — полный проход по всем ключам прода, сколько бы ключей ни нашлось. Пустой или короткий префикс удаляет всё подходящее, включая сессии. Ответ `0`: ключа нет или он истёк. Код: `TestController.evictCache`.

## Админ-токен для curl

- Хост API `https://api.juz40-edu.kz`, без `/api` (`environment.prod.ts`, `baseUrl`). Префикса пути у бэкенда нет.
- Токен доступа живёт сутки (`application-prod.yml`, `jwt.expiration.access-token: 1d`).
- На каждый тип устройства у пользователя один действующий токен: новый вход в веб-админку записывает новый id в `jwtDeviceCache`, и старый токен перестаёт приниматься. Код: `CacheServiceImpl.putDeviceTokenIdForUser`.
- 401 «Full authentication is required…» — токена в запросе нет или он не принят. 403 — у аккаунта нет роли ADMIN.
- 400 «Сұрау параметрлері қате» (`invalid_request_parameters`) — не хватает параметра, параметр не того типа (например, `studentId` не UUID), тело не читается или нет обязательного заголовка. Код: `ErrorHandler.handleRequestBindingException`.

## Номер телефона ученика

- Номер: `users.phone_number`, уникальный индекс `users_phone_number_unique` по точной строке, в том числе у удалённых аккаунтов. Приложение дополнительно считает занятым номер в любом написании (`+7…`, `8…`, `7…`): `UserService.validatePhoneNumberNotTaken`.
- Вход по `username`, это почта. Смена номера логин не меняет (`UserContactUpdateService.applyContacts`). Учеников со входом по номеру единицы.
- Казахстанский номер меняют без разработчика:
  - админка, профиль пользователя (`POST /v1/admin/users/{id}/change`, роли ADMIN, MANAGER, INTERNAL_MANAGER);
  - куратор своего ученика: карточка ученика → кнопка «Жеке ақпарат» (`PATCH /v1/curator/students/{id}/contacts`, `staff-modal.component`, с 21.09.2026, DV-7591).
  Оба пути идут через `UserContactUpdateService`: обновляют копии в `payment_histories` (телефон, почта, ФИО, ИИН) и `discount_user_details.username`, сбрасывают `userProfileCache`.
- Иностранный номер формы не пропускают: `@ValidKzPhone` в `AdminProfileUpdateDto`, `CuratorStudentContactsUpdateRequest`, регистрации; на фронте `kzPhoneValidator`, а маска `+7` очищает чужой номер. Записать его можно только SQL, и копии тогда правятся вручную: `payment_histories.phone_number`, `discount_user_details.username` (если там номер), `notification_delivery_whitelist.phone_number`.
- Восстановление пароля по номеру принимает только казахстанский номер (`PasswordRecoverRequestDto`). С иностранным номером пароль восстанавливают по почте.
- Согласие на WhatsApp хранится по номеру (`whatsapp_consents.phone_number`) и к новому номеру не переходит.
- У аккаунтов мягкой регистрации и лидов в `phone_number` бывает строка вида `<источник>_<цифры>+7…`. Такая строка не занимает номер ни для индекса, ни для проверки приложения.
- Запросы: `queries/accounts-phone-holders.sql` (кто держит номер), `queries/accounts-contact-copies.sql` (где лежат копии номера), `queries/accounts-student-groups.sql` (группы ученика и `group_id` для ключей кеша).
