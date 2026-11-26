# Общее для раздела surveys

Общая механика (из материала, для всех случаев ниже):
- `surveys`: `id, name, type` (`NPS`, `PERSON`), `user_role` (`STUDENT` или родительский), `is_active, start_time, end_time, deleted, year, months`. Время в UTC: старт 10:00 UTC = 15:00 по Алматы.
- `surveys_product_types (survey_id, product_type)`: на каких продуктах (SMART, JUNIOR, TOEFL, TURBO, COMMUNITY, GENERAL_E…) показывается опрос.
- `survey_processes`: одна строка = одна пройденная анкета. Колонки: `survey_id, student_id, status` (`COMPLETED`), `created_at, updated_at, survey_target_user_id, group_id, stream_id, course_id, survey_type, process_type` (например `CURATOR`), `additional_info` (jsonb, массив `streams[]` с `groupId, streamId, targetUserId, targetUserFirstName, targetUserLastName`). **В родительском опросе в `student_id` лежит id родителя.** У NPS-опросов `stream_id` и `group_id` пустые, поток есть только в `additional_info->'streams'`. У PERSON-опроса `group_id` заполнен.
- `survey_question_answers (survey_process_id, …)`: сами ответы.
- Связь родителя и ребёнка: `users.parent_id` у ребёнка. Роль пользователя хранится в `users.roles` (например `{STUDENT}`).
- Приглашение родителю: `whatsapp_delivery_attempts (parent_id, survey_id, template = 'PARENT_NPS', status, failure_reason, provider_error_code, recipient_phone, short_url_id)`.
- Классы: `ParentSurveyQueryService.getPendingNpsSurveys` (родительский NPS показывается, пока не пройден), `SurveyAudienceService` (аудитория), `SurveyRepository.findByTypeAndRange` (история опросов у куратора), `SurveyProcessRepository.findTeachersByGroupIds` (учителя для PERSON-опроса), `StudentProlongStatusRepository.findOpenCoursesForStudent` (опрос продления).
- Опросы месяца в материале: «NPS САУАЛНАМАСЫ (ҚАРАША 5-АЙ)» (ученики), «АТА-АНА САУАЛНАМАСЫ (ҚАРАША 5-АЙ)» (родители), «КУРАТОР ЖӘНЕ МҰҒАЛІМ БОЙЫНША ҚАРАША САУАЛНАМАСЫ» (тип PERSON, ученики).

Активные опросы и их сроки (начинать с этого запроса, сроки опросов продлевали):

```sql
select s.id, s.name, s.type, s.user_role, s.is_active,
       s.start_time + interval '5 hours' start_almaty,
       s.end_time   + interval '5 hours' end_almaty,
       (select count(*) from survey_processes sp where sp.survey_id = s.id) done,
       (select max(sp.created_at) + interval '5 hours' from survey_processes sp where sp.survey_id = s.id) last_almaty
from surveys s
where not s.deleted and s.end_time > now()
order by s.start_time;
```
