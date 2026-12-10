-- id: groups-move-state
-- params: :student_id — id ученика из student-by-contact
-- что даёт: одна строка — где ученик по группам и что с ним случилось, для обращений «нет в группе куратора»,
--           «попал в Зерттеу», «перевести к другому куратору»:
--           active_groups — живых кураторских групп, где он активен (без «Зерттеу»); grp — одна из них (последняя
--             по времени добавления);
--           dup_streams — потоков, где он активен сразу в двух и более живых группах (не «Зерттеу»), dup_stream — пример;
--           zertteu — активных записей в живых группах «Зерттеу»; z_stream, z_added, z_by_system — из одной
--             (последней) такой записи: поток, когда добавлен, добавила ли автоматика после оплаты (added_by пуст);
--           deleted_streams — незавершённых потоков, где его группа удалена (активная запись или только прогресс
--             в удалённой группе) и живой записи в потоке нет; del_stream — пример;
--           lost_streams — незавершённых потоков, где за 30 дней его исключили и живой записи в потоке нет;
--             x_stream, x_grp, x_time, x_by_system, x_by, x_paid — из одной (последней) такой записи: поток, группа,
--             когда (UTC), исключила ли система (excluded_by пуст), кто исключил (логин сотрудника), есть ли у потока
--             связка успешной оплаты; x_reason — причина: STAFF — сотрудник; OPEN_WEEK — поток типа OPEN_WEEK, шедулер
--             снял после пробной недели (SoftRegistrationCleanupScheduler.removeExpiredOpenWeekStudents);
--             BOOKING — по потоку была только бронь, бронь погашена или сгорела (StudentCreditService
--             .leaveUnpaidBookedGroups, как StudentCreditRepository.unpaidBookedStreamIds: нет SUCCESS-связки
--             не-брони); PAYMENT — иначе (форма «Төлемді түзету», возврат, перенос денег, кредит);
--           no_link_groups — живых кураторских групп, где у ученика нет связки оплаты с потоком: такого ученика
--             куратор не видит в «Оқушылар» (UserRepository.findStudentsBoughtDateByGroupIdAndStudentIds,
--             inner join на payment_histories_streams), no_link_grp — пример.
-- логика: GroupAppService.removeUserFromGroupRel / addUserToGroupRel, CommerceOperationsService (excluded_by пуст),
--         GroupAppService.deleteCourseGroup (активные строки удаляются, прогресс остаётся). juz40, origin/master.
-- время: в UTC, Алматы +5
with r as (
    select gs.group_id, gs.added_to_group_time, gs.added_by, gs.excluded_from_group_time, gs.excluded_by,
           g.name as grp, g.deleted as group_deleted, g.stream_id, g.name = 'Зерттеу' as is_zertteu,
           s.name as stream, s.is_course_finished, s.type as stream_type,
           exists (select 1 from payment_histories ph
                     join payment_histories_streams phs on phs.payment_history_id = ph.id
                    where ph.student_id = :student_id and phs.stream_id = g.stream_id
                      and ph.status = 'SUCCESS' and ph.old_payment_history_id is null) as has_link
      from groups_students gs
      join groups g on g.id = gs.group_id
      join streams s on s.id = g.stream_id
     where gs.user_id = :student_id
),
live as (
    select * from r where r.excluded_from_group_time is null and not r.group_deleted
),
cur as (
    select * from live where not live.is_zertteu order by live.added_to_group_time desc limit 1
),
z as (
    select * from live where live.is_zertteu order by live.added_to_group_time desc limit 1
),
dup as (
    select live.stream_id, min(live.stream) as stream from live
     where not live.is_zertteu group by live.stream_id having count(*) > 1
),
del as (
    select distinct g.stream_id, s.name as stream
      from groups g
      join streams s on s.id = g.stream_id
     where g.deleted and not s.is_course_finished
       and g.id in (select x.group_id from groups_students x
                     where x.user_id = :student_id and x.excluded_from_group_time is null
                    union
                    select p.group_id from progresses p
                     where p.student_id = :student_id and p.deleted is false and p.group_id is not null)
       and not exists (select 1 from live where live.stream_id = g.stream_id)
),
lost as (
    select r.* from r
     where r.excluded_from_group_time is not null
       and r.excluded_from_group_time > (now() at time zone 'utc') - interval '30 days'
       and not r.is_course_finished and not r.is_zertteu
       and not exists (select 1 from live where live.stream_id = r.stream_id)
),
x as (
    select * from lost order by lost.excluded_from_group_time desc limit 1
),
nolink as (
    select * from live where not live.is_zertteu and not live.has_link
)
select (select count(*) from live where not live.is_zertteu) as active_groups,
       (select cur.grp from cur) as grp,
       (select count(*) from dup) as dup_streams,
       (select min(dup.stream) from dup) as dup_stream,
       (select count(*) from live where live.is_zertteu) as zertteu,
       (select z.stream from z) as z_stream,
       (select z.added_to_group_time from z) as z_added,
       (select z.added_by is null from z) as z_by_system,
       (select count(*) from del) as deleted_streams,
       (select min(del.stream) from del) as del_stream,
       (select count(distinct lost.stream_id) from lost) as lost_streams,
       (select x.stream from x) as x_stream,
       (select x.grp from x) as x_grp,
       (select x.excluded_from_group_time from x) as x_time,
       (select x.excluded_by is null from x) as x_by_system,
       (select case when x.excluded_by is not null then 'STAFF'
                    when x.stream_type = 'OPEN_WEEK' then 'OPEN_WEEK'
                    when exists (select 1 from student_credits sc
                                   join payment_histories_streams l on l.payment_history_id = sc.source_payment_id
                                  where sc.student_id = :student_id and sc.type = 'BOOKING'
                                    and sc.consumed_at is not null and l.stream_id = x.stream_id)
                         and not exists (select 1 from payment_histories_streams l2
                                           join payment_histories p2 on p2.id = l2.payment_history_id
                                          where l2.stream_id = x.stream_id and p2.student_id = :student_id
                                            and p2.status = 'SUCCESS'
                                            and p2.prepayment_kind is distinct from 'BOOKING') then 'BOOKING'
                    else 'PAYMENT' end
          from x) as x_reason,
       (select u.username from x join users u on u.id = x.excluded_by) as x_by,
       (select x.has_link from x) as x_paid,
       (select count(*) from nolink) as no_link_groups,
       (select min(nolink.grp) from nolink) as no_link_grp;
