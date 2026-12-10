-- id: lessons-locks-state
-- params: :student_id — id ученика из student-by-contact
-- что даёт: одна строка — почему у ученика сейчас могут быть закрыты уроки, по живым группам:
--           active_groups — живых групп (0 — это вопрос доступа, а не замка);
--           gate_* — недельный замок интерактивного видео (DV-9755, courses.interactive_video_week_gate_enabled):
--             текущая неделя курса закрыта, пока не SUCCESS все интерактивы (INTERACTIVE или INTERACTIVE_BEINE)
--             прошлой недели; замок снимается сам во вторник 22:00 по Алматы недели, которую он закрывает.
--             gate_unfinished — незавершённых интерактивов прошлой недели в закрытых сейчас группах,
--             gate_course, gate_lesson, gate_unlock — из одной строки: курс, урок и когда замок снимется сам (UTC);
--           theory_* — недельный замок по теории (courses.weekly_theory_gate_enabled): ҮЖ, квиз и др. типы из
--             weekly_theory_gated_rating_task_types открываются после всех «Теориялық сабақ» недели.
--             theory_unfinished — не пройденных (нет прогресса или CREATED) ТС текущей недели, theory_course — пример;
--           next_* — ближайшая тема курса ученика, которая откроется в ближайшие 24 часа (themes.start_time);
--           ps_zero — интерактивных уроков (ПС) ученика за 30 дней со статусом SUCCESS и баллом 0 (так куратор
--             «закрывает» ПС: сбросить его кнопкой нельзя, validateLessonType пропускает только QUIZ и экзамены);
--             ps_zero_id, ps_zero_lesson — эта строка прогресса и урок, если она одна; ps_zero_deps — сколько у неё
--             зависимых строк (comments, student_works, progresses_submissions, progresses_viewed_materials).
-- логика: недели — как InteractiveVideoWeekAccessRepository.findBlockedThemeIds (уроки только из тем курса,
--         без кураторских и персональных; условия о дате вступления и о прошлом месяце — как там);
--         замок теории — как LessonRepository.WEEKLY_THEORY_LOCKED_QUERY. Текущая неделя — последняя по (month, week),
--         у которой первая тема уже началась. Даты тем группы от куратора не учитываются. juz40 origin/master.
-- время: *_unlock и next_start в UTC, Алматы +5
with ag as (
    select g.id as group_id, g.course_id, c.name as course, gs.added_to_group_time as joined_at,
           c.interactive_video_week_gate_enabled as ivg, c.weekly_theory_gate_enabled as twg
      from groups_students gs
      join groups g on g.id = gs.group_id
      join courses c on c.id = g.course_id
     where gs.user_id = :student_id and gs.excluded_from_group_time is null
       and not g.deleted and not c.deleted
),
wk as (
    select ag.group_id, t.month, t.week, min(t.start_time) as first_start
      from ag
      join themes t on t.course_id = ag.course_id and not t.deleted
     where t.month is not null and t.week is not null
     group by ag.group_id, t.month, t.week
),
ord as (
    select w.*,
           lag(w.month) over (partition by w.group_id order by w.month, w.week) as prev_month,
           lag(w.week) over (partition by w.group_id order by w.month, w.week) as prev_week,
           lag(w.first_start) over (partition by w.group_id order by w.month, w.week) as prev_start
      from wk w
),
cur as (
    select distinct on (o.group_id) o.*,
           cast(o.first_start at time zone 'UTC' at time zone 'Asia/Almaty' as date) as first_date
      from ord o
     where o.first_start <= (now() at time zone 'utc')
     order by o.group_id, o.month desc, o.week desc
),
gate as (
    select ag.course, ag.group_id, l.name as lesson,
           ((cur.first_date + ((2 - cast(extract(isodow from cur.first_date) as integer) + 7) % 7) + time '22:00')
               at time zone 'Asia/Almaty') at time zone 'UTC' as unlock_utc
      from ag
      join cur on cur.group_id = ag.group_id
      join themes t on t.course_id = ag.course_id and not t.deleted
                   and t.month = cur.prev_month and t.week = cur.prev_week
      join lessons l on l.theme_id = t.id and not l.deleted and l.is_published and l.parent_id is null
                    and (l.lesson_type = 'INTERACTIVE' or l.rating_task_type = 'INTERACTIVE_BEINE')
     where ag.ivg
       and (ag.joined_at is null or ag.joined_at <= least(cur.prev_start, cur.first_start))
       and (cur.prev_month = cur.month
            or exists (select 1 from progresses pm
                         join lessons lm on lm.id = pm.lesson_id
                         join themes tm on tm.id = lm.theme_id
                        where pm.student_id = :student_id and pm.group_id = ag.group_id
                          and pm.deleted is false and pm.status <> 'CREATED' and tm.month = cur.prev_month))
       and not exists (select 1 from progresses p
                        where p.lesson_id = l.id and p.student_id = :student_id and p.group_id = ag.group_id
                          and coalesce(p.is_total_result, true) and p.deleted is false and p.status = 'SUCCESS')
       and (now() at time zone 'utc')
           < ((cur.first_date + ((2 - cast(extract(isodow from cur.first_date) as integer) + 7) % 7) + time '22:00')
                 at time zone 'Asia/Almaty') at time zone 'UTC'
),
gate1 as (
    -- пример для ответа: курс, урок и срок из одной строки (замок, который снимется раньше всех)
    select course, lesson, unlock_utc from gate order by unlock_utc, course, lesson limit 1
),
theory as (
    select ag.course, l.id
      from ag
      join cur on cur.group_id = ag.group_id
      join themes t on t.course_id = ag.course_id and not t.deleted and t.month = cur.month and t.week = cur.week
      join lessons l on l.theme_id = t.id and not l.deleted and l.is_published and l.parent_id is null
                    and l.rating_task_type = 'TEORIYALYK_TAPSYRMA'
      left join progresses p on p.lesson_id = l.id and p.student_id = :student_id and p.group_id = ag.group_id
                            and p.is_total_result and p.deleted is false
     where ag.twg and (p.status is null or p.status = 'CREATED')
),
nxt as (
    select ag.course, t.name as theme, t.start_time
      from ag
      join themes t on t.course_id = ag.course_id and not t.deleted
     where t.start_time > (now() at time zone 'utc')
       and t.start_time <= (now() at time zone 'utc') + interval '24 hours'
     order by t.start_time
     limit 1
),
ps as (
    select p.id, l.name
      from progresses p
      join lessons l on l.id = p.lesson_id
     where p.student_id = :student_id and p.deleted is false and l.lesson_type = 'INTERACTIVE'
       and p.status = 'SUCCESS' and p.score = 0
       and p.updated_at >= (now() at time zone 'utc') - interval '30 days'
)
select
    (select count(*) from ag) as active_groups,
    (select count(*) from gate) as gate_unfinished,
    (select course from gate1) as gate_course,
    (select lesson from gate1) as gate_lesson,
    (select unlock_utc from gate1) as gate_unlock,
    (select count(*) from theory) as theory_unfinished,
    (select min(course) from theory) as theory_course,
    (select course from nxt) as next_course,
    (select theme from nxt) as next_theme,
    (select start_time from nxt) as next_start,
    (select count(*) from ps) as ps_zero,
    (select case when count(*) = 1 then min(id::text) end from ps) as ps_zero_id,
    (select case when count(*) = 1 then min(name) end from ps) as ps_zero_lesson,
    (select (select count(*) from comments c where c.progress_id = ps.id)
          + (select count(*) from student_works w where w.progress_id = ps.id)
          + (select count(*) from progresses_submissions s where s.progress_id = ps.id)
          + (select count(*) from progresses_viewed_materials v where v.progress_id = ps.id)
       from ps where (select count(*) from ps) = 1) as ps_zero_deps;
