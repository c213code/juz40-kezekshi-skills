-- id: career-guidance-state
-- params: :student_id — id ученика из student-by-contact
-- что даёт: одна строка — дошёл ли результат профориентационного теста MentorHub до платформы:
--           has_link — есть ссылка на страницу результата (users.career_guidance_link). Только по ней куратор видит
--             активную кнопку «Бағдарлық тест» в карточке ученика (block-role-phone-insta-info, GET
--             /v1/users/{id}/career-guidance/link/exists), а ученик — блок «Сенің нәтижелерің дайын» в профиле
--             (career-guidance-block, /v1/users/career-guidance/link/exists; в мобилке так же, docs/features/CAREER.md);
--           has_result — есть текст результата (users.career_guidance). Текст без ссылки бывает у старых результатов:
--             колонку ссылки добавили 17.07.2026 (миграция 2026/07/17/001); кнопка куратора без ссылки неактивна;
--           is_student — у аккаунта есть роль STUDENT (родителю блок теста не показывается).
-- логика: MentorHub присылает оба поля вебхуком PATCH /webhook/users/{userId}/career-guidance
--         (WebhookController.updateUserCareerGuidance, ключ X-API-Key); ученик начинает тест кнопкой «Тесттен өту»,
--         она открывает Telegram-бота со ссылкой start=uuid_<id ученика> (UserAppService.getCareerGuidanceTelegramLink).
--         Пустая строка из пробелов считается отсутствием, как trim().isEmpty() в UserAppService. juz40, origin/master.
-- время: не используется
select coalesce(length(trim(u.career_guidance_link)) > 0, false) as has_link,
       coalesce(length(trim(u.career_guidance)) > 0, false) as has_result,
       'STUDENT' = any(u.roles) as is_student
from users u
where u.id = :student_id;
