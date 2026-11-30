-- id: unt-lesson-question
-- params: :lesson_id — урок или вариант теста (из ссылки), :position — номер вопроса в уроке (как видит методист)
-- что даёт: вопрос урока по номеру: где лежит картинка (встроена base64 в question_text, ссылкой, или в quiz_question_images),
--           длина текста (для защиты правки), в банке ли вопрос и в скольких уроках он используется (правка меняет все),
--           субтопик вопроса. Вопросы урока берутся из lesson_questions, а не из quiz_questions.quiz_lesson_id.
-- время: не используется
select lq.position, q.id as question_id, q.quiz_question_type, q.in_bank, q.subtopic_id, q.topic_id,
       left(regexp_replace(regexp_replace(q.question_text, 'src="data:[^"]+"', 'src="…"', 'g'), '<[^>]+>', '', 'g'), 100) as text_start,
       (length(q.question_text) - length(replace(q.question_text, 'src="data:image', ''))) / length('src="data:image') as inline_base64_images,
       substring(q.question_text from 'src="data:(image/[a-zA-Z+.-]+);base64') as inline_mime,
       (length(q.question_text) - length(replace(q.question_text, 'src="http', ''))) / length('src="http') as linked_images,
       q.question_image_url is not null as has_question_image_url,
       (select count(*) from quiz_question_images i where i.question_id = q.id) as attached_images,
       length(q.question_text) as text_length,
       (select count(*) from lesson_questions x where x.question_id = q.id and not x.deleted) as used_in_lessons,
       q.updated_at + interval '5 hour' as updated_almaty
from lesson_questions lq
join quiz_questions q on q.id = lq.question_id
where lq.lesson_id = :lesson_id and lq.position = :position and not lq.deleted;
