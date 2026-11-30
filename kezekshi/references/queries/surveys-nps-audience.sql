-- id: surveys-nps-audience
-- params: :student_id — id ученика (для родителя — id каждого ребёнка по очереди)
-- что даёт: по каждой группе ученика — флаги, из-за которых группа не попадает в аудиторию NPS,
--           и итог: входит ли группа в последний ученический (in_student_nps) и родительский (in_parent_nps) NPS.
--           Ученик (и его родитель) видит NPS, если хотя бы одна строка даёт true.
-- логика как в StudentSurveyGroupRepository.findActiveGroupsForSurveys + SurveyAudienceService (juz40, origin/master):
--           оплата SUCCESS по потоку (BOOKING — только пока кредит не израсходован), не исключён, группа и курс живые,
--           поток не завершён, курс не скрыт (или есть право HIDE_COURSE_ACCESS), продукт опроса,
--           и самое раннее неоплаченное окно не закрылось до старта опроса.
-- время: в UTC, unpaid_access_to_almaty уже +5
with nps as (
    select distinct on (s.user_role) s.id, s.user_role, s.start_time,
           array(select p.product_type from surveys_product_types p where p.survey_id = s.id) as products
    from surveys s
    where s.type = 'NPS' and not s.deleted and s.user_role in ('STUDENT', 'PARENT')
    order by s.user_role, s.start_time desc
),
grp as (
    select g.id as group_id, g.deleted as group_deleted, gs.excluded_from_group_time is not null as excluded,
           st.id as stream_id, st.name as stream, st.type as stream_type, st.is_course_finished,
           c.deleted as course_deleted, c.is_hide_from_student,
           'HIDE_COURSE_ACCESS' = any (u.permissions) as hide_access,
           exists (select 1 from payment_histories ph
                     join payment_histories_streams phs on phs.payment_history_id = ph.id
                    where ph.student_id = :student_id and phs.stream_id = st.id
                      and ph.status = 'SUCCESS' and ph.old_payment_history_id is null
                      and (ph.prepayment_kind is distinct from 'BOOKING'
                           or exists (select 1 from student_credits sc
                                       where sc.source_payment_id = ph.id and sc.type = 'BOOKING'
                                         and sc.consumed_at is null and not sc.deleted))) as paid,
           (select min(spd.payment_accessible_to) from stream_payment_dates spd
             where spd.stream_id = st.id
               and not exists (select 1 from student_group_monthly_payments m
                                 join payment_histories ph on ph.id = m.payment_history_id
                                where m.payment_date_id = spd.id and m.student_id = :student_id
                                  and ph.status = 'SUCCESS' and ph.student_id = :student_id
                                  and ph.old_payment_history_id is null)) as unpaid_access_to
    from groups_students gs
    join users u on u.id = gs.user_id
    join groups g on g.id = gs.group_id
    join streams st on st.id = g.stream_id
    left join courses c on c.id = g.course_id
    where gs.user_id = :student_id
),
ok as (
    select grp.*,
           paid and not excluded and not group_deleted and not is_course_finished
             and course_deleted is false and (is_hide_from_student is false or hide_access)
             and stream_type <> 'GENERAL_ENGLISH_STAFF' as base_ok
    from grp
)
select stream, stream_type, paid, excluded, group_deleted, is_course_finished, course_deleted,
       is_hide_from_student, hide_access,
       unpaid_access_to + interval '5 hours' as unpaid_access_to_almaty,
       (select base_ok and (unpaid_access_to is null or unpaid_access_to >= n.start_time)
               and (case when cardinality(n.products) = 0
                         then stream_type in ('SMART', 'JUNIOR', 'TURBO', 'TOEFL', 'GENERAL_ENGLISH', 'IELTS')
                         else stream_type = any (n.products) end)
          from nps n where n.user_role = 'STUDENT') as in_student_nps,
       (select base_ok and (unpaid_access_to is null or unpaid_access_to >= n.start_time)
               and (case when cardinality(n.products) = 0
                         then stream_type in ('SMART', 'JUNIOR', 'TURBO', 'TOEFL', 'GENERAL_ENGLISH', 'IELTS')
                         else stream_type = any (n.products) end)
          from nps n where n.user_role = 'PARENT') as in_parent_nps
from ok
order by in_student_nps desc nulls last, stream;
