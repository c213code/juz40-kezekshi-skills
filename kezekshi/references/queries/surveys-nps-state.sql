-- id: surveys-nps-state
-- params: :user_id — id ученика или родителя из student-by-contact
-- что даёт: одна строка — почему у этого аккаунта не выходит NPS.
--   is_parent — аккаунт родителя (роль PARENT без STUDENT); kids — для родителя число живых детей
--     (users.parent_id), для ученика 1.
--   Все nps_* — из одного опроса: последний уже начавшийся NPS для роли аккаунта (start_time <= now),
--     закончившийся не раньше 45 дней назад: nps_running — идёт сейчас (is_active и now между start_time
--     и end_time), nps_ended — уже закончился (end_time < now), nps_end — конец (UTC),
--     nps_answered — когда этот аккаунт ответил (survey_processes COMPLETED; у родителя ответ лежит под его id),
--     in_nps — ученик (у родителя — хотя бы один ребёнок) входит в аудиторию этого опроса.
-- логика: SurveyProcessRepository.findStudentNpsSurveys, StudentSurveyGroupRepository.findActiveGroupsForSurveys,
--         SurveyAudienceService.filterGroupsForSurvey, ParentSurveyQueryService (как surveys-nps-audience).
--         juz40, origin/master.
-- время: в UTC, Алматы +5
with me as (
    select u.id, 'PARENT' = any (u.roles) and not ('STUDENT' = any (u.roles)) as is_parent
      from users u where u.id = :user_id
),
kids as (
    select me.id from me where not me.is_parent
    union
    select c.id from users c join me on c.parent_id = me.id where me.is_parent and not c.deleted
),
nps as (
    select s.id, s.start_time, s.end_time,
           s.is_active and (now() at time zone 'utc') between s.start_time and s.end_time as running,
           s.end_time < (now() at time zone 'utc') as ended,
           array(select p.product_type from surveys_product_types p where p.survey_id = s.id) as products
      from surveys s, me
     where s.type = 'NPS' and not s.deleted
       and s.user_role = case when me.is_parent then 'PARENT' else 'STUDENT' end
       and s.start_time <= (now() at time zone 'utc')
       and s.end_time > (now() at time zone 'utc') - interval '45 days'
     order by s.start_time desc
     limit 1
),
grp as (
    select gs.user_id as kid, st.type as stream_type,
           g.deleted as group_deleted, st.is_course_finished, c.deleted as course_deleted,
           c.is_hide_from_student, 'HIDE_COURSE_ACCESS' = any (ku.permissions) as hide_access,
           exists (select 1 from payment_histories ph
                     join payment_histories_streams phs on phs.payment_history_id = ph.id
                    where ph.student_id = gs.user_id and phs.stream_id = st.id
                      and ph.status = 'SUCCESS' and ph.old_payment_history_id is null
                      and (ph.prepayment_kind is distinct from 'BOOKING'
                           or exists (select 1 from student_credits sc
                                       where sc.source_payment_id = ph.id and sc.type = 'BOOKING'
                                         and sc.consumed_at is null and not sc.deleted))) as paid,
           (select min(spd.payment_accessible_to) from stream_payment_dates spd
             where spd.stream_id = st.id
               and not exists (select 1 from student_group_monthly_payments m
                                 join payment_histories ph on ph.id = m.payment_history_id
                                where m.payment_date_id = spd.id and m.student_id = gs.user_id
                                  and ph.status = 'SUCCESS' and ph.student_id = gs.user_id
                                  and ph.old_payment_history_id is null)) as unpaid_access_to
      from groups_students gs
      join users ku on ku.id = gs.user_id
      join groups g on g.id = gs.group_id
      join streams st on st.id = g.stream_id
      left join courses c on c.id = g.course_id
     where gs.user_id in (select kids.id from kids) and gs.excluded_from_group_time is null
)
select me.is_parent,
       (select count(*) from kids) as kids,
       (select nps.running from nps) as nps_running,
       (select nps.ended from nps) as nps_ended,
       (select nps.end_time from nps) as nps_end,
       (select max(sp.created_at) from survey_processes sp, nps
         where sp.survey_id = nps.id and sp.student_id = me.id and not sp.deleted
           and sp.status = 'COMPLETED') as nps_answered,
       exists (select 1 from grp, nps
                where grp.paid and not grp.group_deleted and not grp.is_course_finished
                  and grp.course_deleted is false
                  and (grp.is_hide_from_student is false or grp.hide_access)
                  and grp.stream_type <> 'GENERAL_ENGLISH_STAFF'
                  and (grp.unpaid_access_to is null or grp.unpaid_access_to >= nps.start_time)
                  and (case when cardinality(nps.products) = 0
                            then grp.stream_type in ('SMART', 'JUNIOR', 'TURBO', 'TOEFL', 'GENERAL_ENGLISH', 'IELTS')
                            else grp.stream_type = any (nps.products) end)) as in_nps
  from me;
