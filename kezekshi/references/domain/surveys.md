# Опросы

Знания о системе: как устроено, где в коде. Без случаев и ответов: они в плейбуках.

## Опрос продления «Қаламын / Ойланамын»

- Курс попадает в опрос, если по его группе сейчас открыто окно оплаты, прошлое окно оплачено (или это первое окно потока), текущее ещё не оплачено, и куратор не отметил «Шықты» (`LEFT`). Код: `StudentProlongStatusRepository.findOpenCoursesForStudent` (juz40, origin/master).
- Не попадают: завершённый поток (`streams.is_course_finished`), скрытый курс (`courses.is_hide_from_student`), удалённые группа или курс, ученик исключён из группы.
- Окно на экране ученика открывается, только если есть курс без ответа (`prolong-status.trigger.ts`, juz40-front, origin/main). Если ответ уже есть, окно не показывается; изменить ответ можно кнопкой «Статусты өзгерту» в блоке «Менің курстарым».
- Если опрос не обязательный и ученик закрыл окно, оно не появится до конца сеанса браузера (`sessionStorage`, ключ `ProlongStatusPromptDismissed`).
- Ответы: `student_prolong_statuses` (`prolong_decision`: `WILL_STAY`, `THINKING`, `LEFT` и др.), берётся последний по `created_at`. У менеджеров своя таблица `manager_prolong_statuses`.
- Окна оплаты: `stream_payment_dates.payment_accessible_from/to`, хранятся в UTC (10:00 по Алматы = 05:00 UTC).
- Запрос, который повторяет эту логику: `queries/open-payment-windows.sql`.

## NPS ученика и родителя

- Два отдельных опроса типа `NPS` на один период: `surveys.user_role = STUDENT` («Оқушылар NPS») и `PARENT` («Ата-аналар NPS»). Аудиторию после создания не меняют. Код: `SurveyService.resolveUserRole`, `SurveyType.getProcessTypesForAudience`.
- Ответ — одна строка `survey_processes` со `status = COMPLETED` (`process_type` `NPS` или `NPS_PARENT`). У родителя в `student_id` лежит **id родителя**, дети — в `additional_info->'streams'[].studentId`. Повторно анкета не открывается: список отбрасывает опросы, где всё пройдено (`SurveyProgressMapper.toProgressList`), ответ родителя идемпотентен (`ParentSurveyAppService`).
- Опрос виден, пока `is_active` и `now` (UTC) между `start_time` и `end_time`, и `user_role` входит в `users.roles` (`SurveyProcessRepository.findStudentNpsSurveys`). Сроки продлевают: смотреть `end_time` в базе.
- Аудитория ученика: есть группа, где оплата `SUCCESS` по потоку (`BOOKING` — только пока кредит не израсходован), ученик не исключён, группа и курс не удалены, поток не завершён, курс не скрыт (или есть право `HIDE_COURSE_ACCESS`), тип потока входит в продукты опроса (`surveys_product_types`; пусто — белый список SMART, JUNIOR, TURBO, TOEFL, GENERAL_ENGLISH, IELTS), и самое раннее неоплаченное окно оплаты закрывается не раньше старта опроса. Код: `StudentSurveyGroupRepository.findActiveGroupsForSurveys` + `SurveyAudienceService.filterGroupsForSurvey`. Месяц старта потока для NPS не важен (только для PERSON).
- Родитель видит NPS, если хотя бы один ребёнок (`users.parent_id`) проходит то же правило против родительского опроса (`ParentSurveyQueryService.getPendingNpsSurveys`). Нет привязанных детей — опроса нет.
- Где показывается: ученику — окно опросов на главной (`GET /v2/student/surveys`, juz40-front `student-surveys.service.ts`); родителю — карточка NPS на главной кабинета (`GET /v1/parent/surveys`, `parent-nps-card.component.ts`).
- Список NPS кешируется в Redis на 15 минут по id пользователя (`surveyActiveNpsSurveysListCache`, `SurveyQueryService.getStudentNpsSurveys`): в первые минуты после старта или ответа список может быть старым.
- Приглашение родителю: WhatsApp-шаблон `PARENT_NPS` с личной короткой ссылкой, запись в `whatsapp_delivery_attempts` (`parent_id`, `survey_id`, `short_url_id`); перед отправкой повторно проверяется, что опрос идёт и родитель не ответил, иначе `SUPPRESSED` (`ParentNpsInvitationEligibilityService`).
- Запросы: `queries/surveys-nps-status.sql` (опросы, ответ, дети), `queries/surveys-nps-audience.sql` (входит ли группа в аудиторию).
