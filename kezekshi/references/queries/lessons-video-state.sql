-- id: lessons-video-state
-- params: :student_id — id ученика из student-by-contact
-- что даёт: одна строка — видео у ученика и у его группы:
--           last_activity — последний заход ученика (UTC), app_version — версия приложения;
--           active_groups — живых групп ученика (0 — видео ему не откроется вообще, это вопрос доступа);
--           own_video_7d — уроков с видео (LECTURE, INTERACTIVE), где прогресс ученика менялся за 7 дней
--             (просмотр пишет таймкоды в progresses при каждом отрезке: applyLectureTiming);
--           peers — других учеников в живых группах ученика (всего);
--           peers_checked — сколько из них проверено: не больше 100, первые по id (в SMART-потоках соседей
--             десятки тысяч, проверка всех не укладывается в statement_timeout 30 с);
--           peers_watching_24h — сколько из проверенных за последние сутки меняли прогресс урока с видео.
--           peers_checked > 0 и peers_watching_24h = 0 — у проверенных одногруппников видео тоже не идёт:
--             похоже на общий сбой (Kinescope).
-- логика: прогресс ищется по student_id через частичный индекс idx_progresses_student_course
--         (WHERE deleted IS FALSE), поэтому условие пишется ровно `p.deleted is false`: `not p.deleted`
--         под предикат индекса не подходит, и планировщик идёт по всей unique_progress_total_result_constraint.
-- время: last_activity в UTC, Алматы +5; окна считаются от now() в UTC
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
    select pe.user_id from peers pe order by pe.user_id limit 100
)
select u.last_activity, u.app_version,
       (select count(*) from grp) as active_groups,
       (select count(*) from progresses p join lessons l on l.id = p.lesson_id
         where p.student_id = :student_id and p.deleted is false
           and l.lesson_type in ('LECTURE', 'INTERACTIVE')
           and p.updated_at >= (now() at time zone 'utc') - interval '7 days') as own_video_7d,
       (select count(*) from peers) as peers,
       (select count(*) from checked) as peers_checked,
       (select count(*) from checked pe
         where exists (select 1 from progresses p join lessons l on l.id = p.lesson_id
                        where p.student_id = pe.user_id and p.deleted is false
                          and l.lesson_type in ('LECTURE', 'INTERACTIVE')
                          and p.updated_at >= (now() at time zone 'utc') - interval '24 hours')) as peers_watching_24h
from users u
where u.id = :student_id;
