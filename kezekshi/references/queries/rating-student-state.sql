-- id: rating-student-state
-- params: :student_id — id ученика из student-by-contact
-- что даёт: одна строка — почему баллов ученика может не быть в рейтинге курса (новый рейтинг студента, studentrating).
--   active_groups — живых участий (excluded_from_group_time пуст) в неудалённых группах;
--   graded_30d — уроков с оценённой попыткой (SUCCESS / FAILED, is_total_result не false) за 30 дней, в любой группе;
--   in_review_30d — уроков, сданных за 30 дней и ещё не проверенных (IN_REVIEW): в рейтинг идёт только оценённое;
--   counted_30d — из graded_30d уроки, которые рейтинг считает: «Рейтингке қосу» (is_rating), опубликован, в теме
--     с месяцем и неделей 1–4, PRACTICAL — только с встречей этой группы, попытка в живой группе ученика;
--   nonrating_30d — из graded_30d уроки без «Рейтингке қосу» (их балл в рейтинг не идёт; часто так задумано,
--     например лекции без рейтинга);
--   odd_nonrating_30d, odd_lesson — из них опубликованные уроки, чья серия в курсе (то же название без цифр,
--     тот же тип, хотя бы 3 других опубликованных урока) отмечена «Рейтингке қосу» не меньше чем на 80 %:
--     возможно, флаг забыли. Серии ҚОСЫМША, ҚАТЕМЕН ЖҰМЫС, ҰБТ ПРАКТИКАСЫ, ЖҰПТЫҚ исключены — там смесь
--     с флагом и без него задумана (прод 12.12). Только подсказка дежурному, решает методист; пример — последний;
--   other_group_30d — рейтинговые уроки, чья попытка записана не в живую группу ученика (старая группа после
--     перевода): рейтинг группы берёт только попытки с её group_id;
--   missed_months, late_course, late_subject (предмет, name_kz), late_joined_almaty — у живого участия без перевода из другой группы того же курса
--     (с наибольшим числом пропущенных месяцев): сколько месяцев курса с темами закончилось (начался следующий
--     месяц) до входа ученика в группу — в них рейтинг пишет «Қосылмаған»; курс и дата входа;
--   transferred_missed — живых участий после перевода из другой группы курса, где до входа были такие месяцы
--     (они видны, только если прогресс переехал — разбор дежурным).
-- логика: StudentRatingReadRepository (SCOPE_CTE, MEMBERS_CTE, BEST_CTE), MonthSummaryAssembler.notParticipatingState,
--         RatingCalendar (juz40, origin/master). Оплату (v_paid_windows) запрос не проверяет: ученик с оценённой
--         работой месяца в нём участвует при любой оплате.
-- время: в базе UTC, *_almaty уже +5
with mem as (
    select gs.group_id, g.course_id, gs.added_to_group_time,
           exists (select 1
                     from groups_students prev
                     join groups pg on pg.id = prev.group_id and pg.course_id = g.course_id
                    where prev.user_id = gs.user_id and prev.group_id <> gs.group_id
                      and prev.added_to_group_time < gs.added_to_group_time) as transferred
      from groups_students gs
      join groups g on g.id = gs.group_id and not g.deleted
     where gs.user_id = :student_id and gs.excluded_from_group_time is null
),
mstart as (
    select t.course_id, t.month, min(t.start_time) as start_time
      from themes t
     where t.course_id in (select course_id from mem) and not t.deleted
       and t.month >= 1 and t.week between 1 and 4 and t.start_time is not null
     group by t.course_id, t.month
),
missed as (
    select m.course_id, m.added_to_group_time, m.transferred,
           (select count(*) from mstart a
             where a.course_id = m.course_id
               and exists (select 1 from mstart b
                            where b.course_id = a.course_id and b.month > a.month
                              and b.start_time <= m.added_to_group_time)) as months
      from mem m
),
pr as (
    select p.lesson_id, p.group_id, p.course_id, p.status, coalesce(p.is_total_result, true) as total,
           l.name, coalesce(l.is_rating, false) as is_rating, l.is_published, l.lesson_type,
           t.month, t.week, t.course_id as theme_course_id,
           coalesce(p.finish_time, p.submission_time, p.updated_at) as done_at
      from progresses p
      join lessons l on l.id = p.lesson_id and not l.deleted
      left join themes t on t.id = l.theme_id and not t.deleted
     where p.student_id = :student_id and p.deleted is false
       and p.updated_at >= (now() at time zone 'utc') - interval '30 days'
       and p.status in ('SUCCESS', 'FAILED', 'IN_REVIEW')
),
graded as (
    select pr.*,
           pr.group_id in (select group_id from mem) as live_group,
           pr.is_rating and pr.is_published and pr.month >= 1 and pr.week between 1 and 4
             and (pr.lesson_type <> 'PRACTICAL'
                  or exists (select 1 from video_meetings vm
                               join meeting_groups mg on mg.meeting_id = vm.id
                              where vm.lesson_id = pr.lesson_id and mg.group_id = pr.group_id and not vm.deleted))
             as eligible
      from pr
     where pr.status in ('SUCCESS', 'FAILED') and pr.total
),
odd as (
    select g.lesson_id, g.name, g.done_at
      from graded g
     where not g.is_rating and g.is_published and g.theme_course_id is not null
       and upper(g.name) not like '%ҚОСЫМША%' and upper(g.name) not like '%ҚАТЕМЕН ЖҰМЫС%'
       and upper(g.name) not like '%ҰБТ ПРАКТИКАСЫ%' and upper(g.name) not like '%ЖҰПТЫҚ%'
       and (select count(*) >= 3 and avg(case when coalesce(l.is_rating, false) then 1.0 else 0 end) >= 0.8
              from themes t
              join lessons l on l.theme_id = t.id and not l.deleted and l.is_published
             where t.course_id = g.theme_course_id and not t.deleted and l.lesson_type = g.lesson_type
               and l.id <> g.lesson_id
               and upper(regexp_replace(l.name, '[0-9]+', '#', 'g')) = upper(regexp_replace(g.name, '[0-9]+', '#', 'g')))
),
late as (
    select ms.course_id, ms.added_to_group_time, ms.months
      from missed ms
     where not ms.transferred and ms.months > 0
     order by ms.months desc, ms.added_to_group_time desc
     limit 1
)
select (select count(*) from mem) as active_groups,
       (select count(distinct lesson_id) from graded) as graded_30d,
       (select count(distinct pr.lesson_id) from pr
         where pr.status = 'IN_REVIEW'
           and not exists (select 1 from graded g where g.lesson_id = pr.lesson_id)) as in_review_30d,
       (select count(distinct lesson_id) from graded where eligible and live_group) as counted_30d,
       (select count(distinct lesson_id) from graded where not is_rating) as nonrating_30d,
       (select count(distinct lesson_id) from odd) as odd_nonrating_30d,
       (select o.name from odd o order by o.done_at desc limit 1) as odd_lesson,
       (select count(distinct g.lesson_id) from graded g
         where g.eligible and not g.live_group
           and not exists (select 1 from graded h where h.lesson_id = g.lesson_id and h.eligible and h.live_group))
           as other_group_30d,
       coalesce((select late.months from late), 0) as missed_months,
       (select c.name from late join courses c on c.id = late.course_id) as late_course,
       (select sj.name_kz from late join courses c on c.id = late.course_id
          join subjects sj on sj.id = c.subject_id) as late_subject,
       (select late.added_to_group_time + interval '5 hours' from late) as late_joined_almaty,
       (select count(*) from missed ms where ms.transferred and ms.months > 0) as transferred_missed;
