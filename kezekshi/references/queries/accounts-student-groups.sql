-- id: accounts-student-groups
-- params: :student_id
-- что даёт: группы ученика с group_id для ключей кеша (studentLessonAndProgressCache::<student_id>_<group_id>_<lesson_id>
--           и др.), курс и поток, когда добавлен и исключён, удалены ли группа или курс, скрыт ли курс.
-- время: added/excluded в UTC, Алматы +5
select gs.group_id, g.name as group_name, s.name as stream, c.name as course,
       gs.added_to_group_time, gs.excluded_from_group_time,
       g.deleted as group_deleted, c.deleted as course_deleted,
       c.is_hide_from_student, s.is_course_finished
from groups_students gs
join groups g on g.id = gs.group_id
join streams s on s.id = g.stream_id
left join courses c on c.id = g.course_id
where gs.user_id = :student_id
order by gs.excluded_from_group_time is not null, coalesce(gs.added_to_group_time, gs.created_at) desc;
