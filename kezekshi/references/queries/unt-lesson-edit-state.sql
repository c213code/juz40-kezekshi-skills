-- id: unt-lesson-edit-state
-- params: :lesson_id — id урока или варианта теста (uuid из ссылки методиста)
-- что даёт: одна строка по уроку (нет строки — такого живого урока нет: это id курса, банка или вопроса):
--           lesson — название урока или варианта, lesson_type, is_variant — вариант ли (у варианта прогресс и
--           публикация берутся с исходного урока), variants — вариантов у исходного урока;
--           published — опубликован ли исходный урок: опубликованный урок и его вопросы бэкенд менять не даёт
--             (published_lesson_cannot_be_modified, guardPublishedLesson);
--           attempts — строк прогресса учеников по исходному уроку и его кураторским копиям (lessons.parent_id;
--             начали или сдали), finished — из них SUCCESS;
--           questions — вопросов в этом уроке или варианте (lesson_questions);
--           equal_weight, max_score — «тең салмақ» и макс. балл исходного урока: при прогрессе их менять нельзя
--             (attributes_vital_for_progress_changed, QuizLessonScoreRecalculator.wereVitalFieldsChanged).
-- логика: LessonAppService.updateLesson, updateTestQuizQuestion; прогресс варианта пишется на исходный урок
--         (progresses.lesson_id = исходный, varianted_lesson_id = вариант). juz40, origin/master.
-- время: не используется
with l as (
    select l.id, l.name, l.lesson_type,
           l.original_lesson_id is not null as is_variant,
           coalesce(l.original_lesson_id, l.id) as main_id
      from lessons l
     where l.id = :lesson_id and not l.deleted
),
k as (  -- исходный урок и его кураторские или персональные копии (lessons.parent_id)
    select l.main_id as id from l
    union
    select c.id from lessons c, l where c.parent_id = l.main_id and not c.deleted
)
select l.name as lesson, l.lesson_type, l.is_variant,
       (select count(*) from lessons v where v.original_lesson_id = l.main_id and not v.deleted) as variants,
       m.is_published as published,
       (select count(*) from progresses p where p.lesson_id in (select k.id from k) and p.deleted is false) as attempts,
       (select count(*) from progresses p
         where p.lesson_id in (select k.id from k) and p.deleted is false and p.status = 'SUCCESS') as finished,
       (select count(*) from lesson_questions lq where lq.lesson_id = l.id and not lq.deleted) as questions,
       m.is_equal_question_weight as equal_weight, m.max_score
  from l
  join lessons m on m.id = l.main_id;
