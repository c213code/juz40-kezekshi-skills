-- id: groups-zertteu-coverage
-- params: :stream_pattern — шаблон имени потоков когорты, буква Қ/К через «_»: '%SMART _АРАША 11 СЫНЫП 2027';
--         :usernames — почты тестовых аккаунтов массивом в нижнем регистре: '{a@example.kz,b@example.kz}'
-- что даёт: по каждому потоку когорты — сколько живых групп «Зерттеу» (нужна ровно одна), сколько курсов,
--           сколько из этих аккаунтов уже активны в «Зерттеу», сколько сидят в другой группе потока
--           (их скрипт пропустит: это случай «тестер у куратора»), сколько исключены из «Зерттеу».
--           Последняя колонка accounts_found — сколько аккаунтов нашлось из списка.
-- время: не используется
with acc as (select u.id from users u where lower(u.username) = any(:usernames) and not u.deleted)
select s.id as stream_id, s.name as stream,
       (select count(*) from groups g where g.stream_id = s.id and g.name = 'Зерттеу' and not g.deleted) as zertteu_groups,
       (select count(distinct g.course_id) from groups g where g.stream_id = s.id and not g.deleted) as courses,
       (select count(distinct gs.user_id) from groups_students gs join groups g on g.id = gs.group_id
         where g.stream_id = s.id and not g.deleted and g.name = 'Зерттеу'
           and gs.excluded_from_group_time is null and gs.user_id in (select id from acc)) as accounts_in_zertteu,
       (select count(distinct gs.user_id) from groups_students gs join groups g on g.id = gs.group_id
         where g.stream_id = s.id and not g.deleted and g.name <> 'Зерттеу'
           and gs.excluded_from_group_time is null and gs.user_id in (select id from acc)) as accounts_in_other_group,
       (select count(distinct gs.user_id) from groups_students gs join groups g on g.id = gs.group_id
         where g.stream_id = s.id and g.name = 'Зерттеу'
           and gs.excluded_from_group_time is not null and gs.user_id in (select id from acc)) as accounts_excluded_from_zertteu,
       (select count(*) from acc) as accounts_found
from streams s
where s.name ilike :stream_pattern and not s.deleted
order by s.name;
