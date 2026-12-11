-- id: interactive-student-state
-- params: :student_id — id ученика из student-by-contact
-- что даёт: одна строка — последний интерактивный урок (ПС, lesson_type INTERACTIVE) ученика за 14 дней в живой группе:
--   сначала незавершённый (CREATED), иначе последний изменённый. Пусто в lesson — за 14 дней прогресса по ПС нет.
--   active_groups — живых участий в неудалённых группах; open_14d — незавершённых ПС за 14 дней;
--   lesson, lesson_id, group_id, lesson_status (CREATED — идёт; SUCCESS — сдан), score (текстом: 18 или 17.5), max_score,
--     touched_almaty (последнее изменение строки), period ('4-ай 2-апта' по теме, 'без темы' у урока куратора), deadline_almaty, deadline_passed;
--   cache_only — CREATED без interactive_lesson_passing: ответы ещё только в quiz-Redis, в базе их нет;
--   group_done, group_done_48h, group_open — одногруппники по этому уроку: сдали всего / за 48 ч / в процессе;
--   lesson_done_48h, lesson_touched_48h — по уроку во всех группах (выборка до 3000 строк прогресса):
--     сдали за 48 ч / меняли строку за 48 ч; lesson_checked — размер выборки; lesson_done_sample — сдавших (SUCCESS)
--     в выборке за всё время; lesson_rarely_done — сдавших в выборке меньше 10 % (ночная синхронизация 03:30 трогает
--     открытые строки, поэтому «трогали, но не сдали за 48 ч» само по себе не значит, что урок сломан).
-- логика: незавершённый ПС живёт в quiz-Redis (studentInteractiveLessonPassingCache, ключ
--         <student>_<group>_<lesson>, TTL 5 дней); InteractiveLessonProgressAppService.flushOrCache пишет в базу
--         на финише, InteractiveLessonProgressSyncScheduler — ночью 03:30 по Алматы. Поэтому база может отставать
--         от того, что видит ученик (juz40, origin/master).
-- время: в базе UTC, *_almaty уже +5
with mem as (
    select gs.group_id
      from groups_students gs
      join groups g on g.id = gs.group_id and not g.deleted
     where gs.user_id = :student_id and gs.excluded_from_group_time is null
),
ia as (
    select p.lesson_id, p.group_id, p.status, p.score, p.updated_at, p.interactive_lesson_passing is null as no_passing,
           l.name, l.max_score, l.deadline, l.with_deadline, t.month, t.week
      from progresses p
      join lessons l on l.id = p.lesson_id and l.lesson_type = 'INTERACTIVE' and not l.deleted
      left join themes t on t.id = l.theme_id
     where p.student_id = :student_id and p.deleted is false
       and coalesce(p.is_total_result, true)
       and p.group_id in (select group_id from mem)
       and p.updated_at >= (now() at time zone 'utc') - interval '14 days'
),
pick as (
    select * from ia order by (status = 'CREATED') desc, updated_at desc limit 1
),
peers as (
    select x.status, x.updated_at
      from progresses x, pick
     where x.lesson_id = pick.lesson_id and x.deleted is false and coalesce(x.is_total_result, true)
       and x.student_id <> :student_id
     limit 3000
)
select (select count(*) from mem) as active_groups,
       (select count(*) from ia where status = 'CREATED') as open_14d,
       pick.name as lesson, pick.lesson_id, pick.group_id, pick.status as lesson_status,
       case when pick.score is null then null
            when pick.score = floor(pick.score) then cast(cast(pick.score as integer) as text)
            else cast(round(cast(pick.score as numeric), 1) as text) end as score, pick.max_score,
       pick.updated_at + interval '5 hours' as touched_almaty,
       case when pick.lesson_id is null then null
            when pick.month is null then 'без темы'
            else pick.month || '-ай ' || coalesce(pick.week::text, '?') || '-апта' end as period,
       case when pick.with_deadline then pick.deadline + interval '5 hours' end as deadline_almaty,
       coalesce(pick.with_deadline and pick.deadline < (now() at time zone 'utc'), false) as deadline_passed,
       coalesce(pick.status = 'CREATED' and pick.no_passing, false) as cache_only,
       (select count(*) from progresses g, pick
         where g.group_id = pick.group_id and g.lesson_id = pick.lesson_id and g.deleted is false
           and g.status = 'SUCCESS' and g.student_id <> :student_id) as group_done,
       (select count(*) from progresses g, pick
         where g.group_id = pick.group_id and g.lesson_id = pick.lesson_id and g.deleted is false
           and g.status = 'SUCCESS' and g.student_id <> :student_id
           and g.updated_at >= (now() at time zone 'utc') - interval '48 hours') as group_done_48h,
       (select count(*) from progresses g, pick
         where g.group_id = pick.group_id and g.lesson_id = pick.lesson_id and g.deleted is false
           and g.status = 'CREATED' and g.student_id <> :student_id) as group_open,
       (select count(*) from peers
         where status = 'SUCCESS' and updated_at >= (now() at time zone 'utc') - interval '48 hours') as lesson_done_48h,
       (select count(*) from peers
         where updated_at >= (now() at time zone 'utc') - interval '48 hours') as lesson_touched_48h,
       (select count(*) from peers) as lesson_checked,
       (select count(*) from peers where status = 'SUCCESS') as lesson_done_sample,
       (select count(*) filter (where status = 'SUCCESS') * 10 < count(*) from peers) as lesson_rarely_done
from (select 1) one
left join pick on true;
