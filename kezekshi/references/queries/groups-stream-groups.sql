-- id: groups-stream-groups
-- params: :stream_id — поток (из groups-student-memberships); :student_id — ученик
-- что даёт: живые группы потока с куратором и числом активных учеников, и есть ли у ученика запись в каждой
--           (active / excluded / none). Сверху группы, где ученик есть; дальше по курсу: сначала группы
--           с куратором, от меньшей к большей. Первая кураторская строка нужного курса — цель перевода,
--           если куратора не назвали.
-- время: не используется
select g.id as group_id, g.name as grp, g.course_id,
       nullif(trim(coalesce(cu.firstname, '') || ' ' || coalesce(cu.lastname, '')), '') as curator,
       g.name = 'Зерттеу' as is_zertteu,
       (select count(*) from groups_students x
         where x.group_id = g.id and x.excluded_from_group_time is null) as active_students,
       case when gs.user_id is null then 'none'
            when gs.excluded_from_group_time is null then 'active'
            else 'excluded' end as student_row
from groups g
left join users cu on cu.id = g.curator_id
left join groups_students gs on gs.group_id = g.id and gs.user_id = :student_id
where g.stream_id = :stream_id and not g.deleted
order by (gs.user_id is null), g.course_id, (g.curator_id is null), active_students, g.id;
