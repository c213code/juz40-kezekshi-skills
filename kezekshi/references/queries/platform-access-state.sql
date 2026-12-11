-- id: platform-access-state
-- params: :student_id — id ученика из student-by-contact
-- что даёт: одна строка — работает ли платформа у ученика и у его групп:
--           active_groups — живых групп ученика (0 — курсов нет, это вопрос доступа, а не загрузки);
--           seen_last, seen_type — когда и с чего клиент ученика последний раз загрузил профиль (UTC; один элемент
--             массива browsers: type — браузер сайта или 'Dart' для мобилки). Профиль запрашивают сайт и приложение
--             при открытии (GET /v1/users/profile → UserAppService.trackBrowser, с 19.05.2026), поэтому это
--             «платформа у ученика открылась»; прогресс для этого не годится — его меняет и куратор, и пересчёт;
--             seen_24h — это было за последние сутки;
--           peers — других учеников в живых группах ученика (всего);
--           peers_checked — сколько из них проверено: не больше 60, первые по id (в SMART-потоках соседей
--             десятки тысяч, проверка всех не укладывается в statement_timeout 30 с);
--           peers_active_2h — сколько из проверенных меняли прогресс урока за последние 2 часа,
--           peers_active_day_ago — сколько из проверенных меняли прогресс в то же время сутки назад (окно 26–22 ч
--             назад; строка прогресса перезаписывается, поэтому это нижняя оценка вчерашней активности),
--           peers_active_24h — сколько из проверенных меняли прогресс за сутки;
--           app_version — версия мобильного приложения, с которой ученик последний раз открывал приложение
--             (мобилка шлёт PATCH /v1/users/app-version при каждом старте сессии, SessionRepository.getSession);
--           app_latest — самая частая версия у тех, кто открывал приложение за 7 дней;
--           app_old — версия ученика ниже самой частой (сравнение по числам через точку);
--           app_last_use — когда приложение последний раз запрашивало профиль: запись browsers с type = 'Dart'
--             (GET /v1/users/profile → UserAppService.trackBrowser, BrowserDetectorService: UA мобилки «Dart/…»),
--             app_recent — это было за 30 дней;
--           web_browser, web_last_use — последний браузер сайта по той же записи browsers (один элемент массива).
-- логика: прогресс ищется по student_id через частичный индекс idx_progresses_student_course
--         (WHERE deleted IS FALSE), поэтому условие пишется ровно `p.deleted is false`: `not p.deleted`
--         под предикат индекса не подходит, и планировщик идёт по всей unique_progress_total_result_constraint;
--         прогресс проверенных одногруппников читается один раз (CTE pa) для всех трёх окон;
--         app_latest считается по users целиком (проход по таблице с разбором jsonb browsers). juz40, origin/master.
-- время: seen_last, app_last_use, web_last_use в UTC, Алматы +5; окна считаются от now() в UTC
with grp as (
    select gs.group_id
      from groups_students gs
      join groups g on g.id = gs.group_id
     where gs.user_id = :student_id and gs.excluded_from_group_time is null and not g.deleted
),
peers as (
    select distinct gs.user_id
      from groups_students gs
      join grp on grp.group_id = gs.group_id
     where gs.excluded_from_group_time is null and gs.user_id <> :student_id
),
checked as (
    select pe.user_id from peers pe order by pe.user_id limit 60
),
pa as (
    select pe.user_id, max(p.updated_at) as last_at,
           bool_or(p.updated_at < (now() at time zone 'utc') - interval '22 hours') as day_ago
      from checked pe
      join progresses p on p.student_id = pe.user_id and p.deleted is false
     where p.updated_at >= (now() at time zone 'utc') - interval '26 hours'
     group by pe.user_id
),
latest as (
    select mode() within group (order by u2.app_version) as v
      from users u2
     where u2.app_version ~ '^[0-9]+([.][0-9]+)*$'
       and jsonb_typeof(u2.browsers) = 'array'
       and exists (select 1 from jsonb_array_elements(u2.browsers) b
                    where b->>'type' = 'Dart'
                      and (b->>'lastUseAt')::timestamp >= (now() at time zone 'utc') - interval '7 days')
),
br as (
    select b->>'type' as type, (b->>'lastUseAt')::timestamp as last_use
      from users u, jsonb_array_elements(case when jsonb_typeof(u.browsers) = 'array'
                                              then u.browsers else '[]'::jsonb end) b
     where u.id = :student_id
),
seen as (
    select br.type, br.last_use from br order by br.last_use desc nulls last limit 1
),
web as (
    select br.type, br.last_use from br where br.type <> 'Dart' order by br.last_use desc nulls last limit 1
)
select (select count(*) from grp) as active_groups,
       seen.last_use as seen_last,
       seen.type as seen_type,
       coalesce(seen.last_use >= (now() at time zone 'utc') - interval '24 hours', false) as seen_24h,
       (select count(*) from peers) as peers,
       (select count(*) from checked) as peers_checked,
       (select count(*) from pa where pa.last_at >= (now() at time zone 'utc') - interval '2 hours') as peers_active_2h,
       (select count(*) from pa where pa.day_ago) as peers_active_day_ago,
       (select count(*) from pa where pa.last_at >= (now() at time zone 'utc') - interval '24 hours') as peers_active_24h,
       u.app_version,
       latest.v as app_latest,
       coalesce(u.app_version ~ '^[0-9]+([.][0-9]+)*$' and latest.v is not null
                and string_to_array(u.app_version, '.')::int[] < string_to_array(latest.v, '.')::int[], false) as app_old,
       (select max(br.last_use) from br where br.type = 'Dart') as app_last_use,
       coalesce((select max(br.last_use) from br where br.type = 'Dart')
                >= (now() at time zone 'utc') - interval '30 days', false) as app_recent,
       web.type as web_browser,
       web.last_use as web_last_use
from users u
cross join latest
left join seen on true
left join web on true
where u.id = :student_id;
