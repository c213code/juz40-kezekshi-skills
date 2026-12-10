-- id: lessons-progress-issues
-- params: :student_id — id ученика из student-by-contact
-- что даёт: одна строка — сводка по заданиям ученика за последние 30 дней:
--           lecture_no_finish — пройденные лекции ТС (LECTURE, TEORIYALYK_TAPSYRMA, SUCCESS) с пустым finish_time
--             и прошедшим дедлайном: фронт (lecture-lesson.component.ts, isDeadlineExpired) при пустом finishTime
--             сравнивает дедлайн с текущим моментом и рисует «Кешікті», хотя видео досмотрено
--             (баг: StudentProgressAppService.applyLectureTiming / updateProgressVideoViewed ставят SUCCESS без finish_time);
--           lecture_fixable — из них последнее изменение не позже дедлайна: их правит «Правка» task-progress-wrong
--             (условия повторяют WHERE правки один в один, 5-06);
--           lecture_minitest_late — лекции ТС, где finish_time (сдача мини-теста) позже дедлайна: «Кешікті» верно;
--           retake_required — задания в состоянии «қайта тапсыру керек» (is_retake_required), изменённые за 30 дней;
--           unfinished_tests — начатые за 30 дней и не сданные тесты (CREATED, quiz_start_time заполнен);
--           *_lesson — пример (название урока) для ответа, пусто, если таких нет.
-- логика: дедлайн — lessons.deadline при with_deadline (как lectureDeadline во фронте); персональный дедлайн
--         группы не учитывается. juz40 origin/master, juz40-front origin/main.
-- время: сравнение с now() в UTC
with p as (
    select p.id, p.status, p.finish_time, p.updated_at, p.is_retake_required, p.quiz_start_time,
           l.name, l.lesson_type, l.rating_task_type, l.with_deadline, l.deadline
      from progresses p
      join lessons l on l.id = p.lesson_id
     where p.student_id = :student_id and p.deleted is false
       and (p.updated_at >= (now() at time zone 'utc') - interval '30 days'
            or l.deadline >= (now() at time zone 'utc') - interval '30 days')
),
lec as (
    select * from p
     where lesson_type = 'LECTURE' and rating_task_type = 'TEORIYALYK_TAPSYRMA' and status = 'SUCCESS'
       and with_deadline and deadline < (now() at time zone 'utc')
       and deadline >= (now() at time zone 'utc') - interval '30 days'
)
select
    (select count(*) from lec where finish_time is null) as lecture_no_finish,
    (select count(*) from lec where finish_time is null and updated_at <= deadline) as lecture_fixable,
    (select count(*) from lec where finish_time > deadline) as lecture_minitest_late,
    (select min(name) from lec where finish_time > deadline) as late_lesson,
    (select count(*) from p where is_retake_required
        and updated_at >= (now() at time zone 'utc') - interval '30 days') as retake_required,
    (select min(name) from p where is_retake_required
        and updated_at >= (now() at time zone 'utc') - interval '30 days') as retake_lesson,
    (select count(*) from p where status = 'CREATED' and quiz_start_time is not null
        and quiz_start_time >= (now() at time zone 'utc') - interval '30 days') as unfinished_tests,
    (select min(name) from p where status = 'CREATED' and quiz_start_time is not null
        and quiz_start_time >= (now() at time zone 'utc') - interval '30 days') as unfinished_lesson;
