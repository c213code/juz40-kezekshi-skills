-- id: groups-student-memberships
-- params: :student_id — id ученика из student-by-contact
-- что даёт: все группы ученика, в том числе исключённые записи и группы, где остался только прогресс
--           (запись удалили вместе с группой). По каждой: поток, предмет, курс, куратор, удалена ли группа,
--           состояние записи (active / excluded / no_row), кто и когда добавил и исключил, строк прогресса.
--           added_by = 'система' — автозапись после оплаты; excluded_by = 'система/ПФ' — исключила оплата
--           (форма «Төлемді түзету», возврат, перенос денег), автора искать в payment_histories.
-- время: *_time в UTC, Алматы +5
with ids as (
    select gs.group_id from groups_students gs where gs.user_id = :student_id
    union
    select pr.group_id from progresses pr
     where pr.student_id = :student_id and pr.deleted is false and pr.group_id is not null
)
select s.id as stream_id, s.name as stream, sub.name_kz as subject, g.course_id,
       g.id as group_id, g.name as grp,
       nullif(trim(coalesce(cu.firstname, '') || ' ' || coalesce(cu.lastname, '')), '') as curator,
       g.name = 'Зерттеу' as is_zertteu,
       g.deleted as group_deleted,
       case when gs.user_id is null then 'no_row'
            when gs.excluded_from_group_time is null then 'active'
            else 'excluded' end as row_state,
       gs.added_to_group_time,
       case when gs.user_id is not null then coalesce(ab.username, 'система') end as added_by,
       gs.excluded_from_group_time,
       case when gs.excluded_from_group_time is not null then coalesce(eb.username, 'система/ПФ') end as excluded_by,
       (select count(*) from progresses pr
         where pr.student_id = :student_id and pr.group_id = g.id and pr.deleted is false) as progress_rows
from ids
join groups g on g.id = ids.group_id
join streams s on s.id = g.stream_id
left join courses c on c.id = g.course_id
left join subjects sub on sub.id = coalesce(c.subject_id, s.subject_id)
left join users cu on cu.id = g.curator_id
left join groups_students gs on gs.group_id = g.id and gs.user_id = :student_id
left join users ab on ab.id = gs.added_by
left join users eb on eb.id = gs.excluded_by
order by sub.name_kz, s.name, (gs.user_id is not null and gs.excluded_from_group_time is null) desc,
         gs.added_to_group_time desc;
