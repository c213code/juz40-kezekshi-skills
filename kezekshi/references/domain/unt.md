# Пробный ҰБТ и вопросы тестов

Знания о системе: как устроено, где в коде. Без случаев и ответов: они в плейбуках. Код — juz40, origin/master; фронт — juz40-front, origin/main. Время в базе UTC, Алматы +5.

## Термины

- «БТ» в жалобах кураторов — пробный ҰБТ (тест-сынақ), «ДТ» — тоже событие ҰБТ (видно в `unts.name`, например «… ДТ»). Ищутся в `unts` / `unt_slots` / `unt_results`, а не в уроках курса.
- «Жаттығу ҰБТ» — тренировочный ҰБТ: результат с пустым `unt_id`. Лимит 4 попытки в месяц, считаются неудалённые результаты по месяцу `start_time` (`UntResultRepository`, CTE `student_attempts`).
- «Қазтест» — урок `lessons.lesson_type = 'QAZTEST'` в курсе QAZTEST (`progresses`), а не `unt_results`.

## Таблицы

- `unts` — событие: `name`, `is_published`, `is_hide`, `is_archived`, `is_no_repeat`.
- `unt_slots` — окно сдачи: `open_time`, `end_time` (UTC), `unt_id`.
- `unt_results` — попытка: `score`, `correct_questions_count`, `status` (`STARTED`, `FINISHED`), `start_time`, `finish_time`, `unt_id`, `unt_slot_id`, ответы в jsonb `question_passing_dtos`, `deleted`. Сущность `UntResult` читается с `@Where(deleted=false)`.
- `unt_appeals` — апелляция на вопрос результата: `result_id`, `question_id`, `student_id`, `type` (`TECHNICAL`, `CONTENT`), `status` (`NEW`, `APPROVED`, `REJECTED`), `text` ученика, `review_text` методиста в HTML, `reviewed_at`, `reviewer_id`, `reviewer_role`, `review_photo_file_id`. Это единственная таблица со ссылкой на `unt_results`.

## Удаление результата

- `DELETE /v1/unts/results/{id}` — только `ADMIN` и `HEAD_TEACHER` (`UntController.deleteUntResult`). У методиста кнопка «Бағаларды жою» в отчёте результата есть, но сервер отвечает 403.
- Удаление мягкое (`deleted = true`). API ещё гасит активную сессию, чистит кеш ответов и варианта и шлёт удаление в аналитику ҰБТ (`UntAppService.deleteUntResult` → `sendDeleteMessage`). SQL этого не делает: результат остаётся в аналитике.
- После удаления ученик может пройти событие заново, пока открыт слот: в список событий не попадают только неудалённые `FINISHED` (`UntResultRepository`, CTE `earliest`, условие `now() < us.end_time`). Удалённый «Жаттығу ҰБТ» возвращает попытку месяца.
- Запрос: `queries/unt-student-results.sql`. Восстановление удалённого — плейбук 6-23.

## Апелляции

- Ответ методиста: `PATCH /v1/methodist/unts/appeals/questions/{questionId}` с `status`, `reviewText`, `untResultIds`, только роль `METHODIST` (`MethodistController`, `MethodistUntAppealAppService.reviewAppeals`). Кнопки «Қабылдау» / «Қабылдамау».
- Форма ответа видна только при `status = NEW` (`methodist-appeal-modal.component.html`). Сервер повторный ответ не запрещает: вернуть апелляцию в `NEW` достаточно, чтобы методист ответил заново.
- При `APPROVED` вопросу ставится максимальный балл, пересчитываются балл предмета, `score` и `correct_questions_count`, чистится кеш варианта, уходит синхронизация в аналитику (`recalculateScoreOnApproval`). Если у вопроса уже максимум, повторное одобрение балл не меняет. При `REJECTED` баллы не меняются. Уведомление ученику уходит при каждом ответе.
- Запрос: `queries/unt-student-appeals.sql`. `review_text` в HTML: искать по тексту ученика через `ILIKE`.

## Картинки в вопросах

- Вопросы урока — в `lesson_questions` (`lesson_id`, `question_id`, `position`), а не в `quiz_questions.quiz_lesson_id`. Варианты урока: `lessons.original_lesson_id`, `parent_id`, `variant`. Вопрос из банка (`in_bank`) может стоять в нескольких уроках, правка меняет его везде.
- Картинка бывает встроена base64 в `question_text`, ссылкой в `question_text`, в `question_image_url` или в `quiz_question_images`.
- При сохранении редактор выгружает встроенные base64-картинки на `https://converter.juz40-edu.kz/v1/files/upload?fileUploadType=QUIZ_QUESTION_IMAGE` (`editor-image-uploader.service.ts`, `questions-helper.service.ts`). Если выгрузка падает, тост «Редактордан суретті жүктеу мүмкін болмады» и вопрос не сохраняется.
- Расширение файла известно только для jpeg, png, webp, svg, gif; остальное уходит как `.bin` (`MIME_TO_EXT`). `subjectId` добавляется к запросу, только если известен (`files.service.ts`): в банке ҰБТ — из адреса страницы, в уроке — `lesson.subjectId`. Без него сервис отвечал 400 «SubjectId is required»; код сервиса выгрузки в репозиториях нет, правило не сверено.
- Логи `converter` в Kibana не попадают; подтвердить ошибку можно через F12 → Network у методиста.
- Кеш урока у ученика `studentLessonAndProgressCache` — 2 часа; вопросы начатой попытки ҰБТ `studentUntQuestionsCache` — 5 часов (`CacheConfiguration`).
- Запрос: `queries/unt-lesson-question.sql`.
