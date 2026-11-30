-- id: surveys-nps-status
-- params: :user_id — id ученика или родителя (родительская анкета лежит под id родителя)
-- что даёт: NPS-опросы за последние 45 дней: кому (audience), сроки по Алматы, идёт ли сейчас (running_now),
--           совпадает ли аудитория с ролью пользователя (role_matches), ответил ли он и когда (answered_almaty),
--           id детей (для родителя: их проверять запросом surveys-nps-audience).
-- логика: SurveyProcessRepository.findStudentNpsSurveys (juz40, origin/master); список у ученика и родителя
--           показывает только опросы, где status не COMPLETED.
-- время: в базе UTC, *_almaty уже +5
with u as (
    select id, roles from users where id = :user_id
)
select s.name as survey, s.user_role as audience,
       s.start_time + interval '5 hours' as start_almaty,
       s.end_time + interval '5 hours' as end_almaty,
       s.is_active and (now() at time zone 'utc') between s.start_time and s.end_time as running_now,
       s.user_role = any (u.roles) as role_matches,
       sp.status, sp.created_at + interval '5 hours' as answered_almaty,
       (select string_agg(c.id::text, ', ') from users c where c.parent_id = u.id and not c.deleted) as children
from u
join surveys s on s.type = 'NPS' and not s.deleted
              and s.end_time > (now() at time zone 'utc') - interval '45 days'
left join lateral (select p.status, p.created_at from survey_processes p
                    where p.student_id = u.id and p.survey_id = s.id and not p.deleted
                    order by p.created_at desc limit 1) sp on true
order by s.start_time desc, s.user_role;
