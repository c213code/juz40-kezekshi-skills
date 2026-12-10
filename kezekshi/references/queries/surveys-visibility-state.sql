-- id: surveys-visibility-state
-- params: :user_id — id ученика или родителя из student-by-contact
-- что даёт: одна строка — почему у этого аккаунта не выходит NPS или опрос продления «Қаламын / Ойланамын».
--   is_parent — аккаунт родителя (роль PARENT без STUDENT); kids — для родителя число живых детей
--     (users.parent_id), для ученика 1.
--   NPS (последний опрос типа NPS для роли аккаунта, закончившийся не раньше 45 дней назад; все поля из него):
--     nps_running — идёт сейчас (is_active и now между start_time и end_time), nps_end — конец (UTC),
--     nps_answered — когда этот аккаунт ответил (survey_processes COMPLETED; у родителя ответ лежит под его id),
--     in_nps — ученик (у родителя — хотя бы один ребёнок) входит в аудиторию этого опроса.
--   Продление (только ученик; по активным записям в группах, где сейчас открыто окно оплаты):
--     pr_windows — таких курсов; pr_paid — из них текущее окно уже оплачено; pr_prev_unpaid — не оплачено ни
--     текущее, ни прошлое окно (не первое окно потока); pr_open, pr_answered, pr_left — курс в опросе (прошлое
--     окно оплачено или первое, текущее не оплачено, поток не завершён, курс не скрыт, группа и курс живы) и
--     последний ответ пуст / есть и не LEFT / LEFT («Шықты» от куратора); pr_left_stream, pr_prev_stream — примеры.
-- логика: NPS — SurveyProcessRepository.findStudentNpsSurveys, StudentSurveyGroupRepository.findActiveGroupsForSurveys,
--         SurveyAudienceService.filterGroupsForSurvey, ParentSurveyQueryService (как surveys-nps-audience);
--         продление — StudentProlongStatusRepository.findOpenCoursesForStudent (как open-payment-windows).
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
           array(select p.product_type from surveys_product_types p where p.survey_id = s.id) as products
      from surveys s, me
     where s.type = 'NPS' and not s.deleted
       and s.user_role = case when me.is_parent then 'PARENT' else 'STUDENT' end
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
),
w as (
    select g.stream_id, s.name as stream, s.is_course_finished, c.is_hide_from_student,
           g.deleted as group_deleted, c.deleted as course_deleted, gs.group_id,
           spd.id as window_id,
           (select prev.id from stream_payment_dates prev
             where prev.stream_id = g.stream_id and not prev.deleted
               and prev.payment_accessible_from < spd.payment_accessible_from
             order by prev.payment_accessible_from desc limit 1) as prev_id
      from me
      join groups_students gs on gs.user_id = me.id and gs.excluded_from_group_time is null
      join groups g on g.id = gs.group_id
      join streams s on s.id = g.stream_id
      left join courses c on c.id = g.course_id
      join stream_payment_dates spd
        on spd.stream_id = g.stream_id and not spd.deleted
       and spd.payment_accessible_from <= (now() at time zone 'utc')
       and spd.payment_accessible_to > (now() at time zone 'utc')
     where not me.is_parent
),
wp as (
    select w.*,
           exists (select 1 from student_group_monthly_payments m
                     join payment_histories ph on ph.id = m.payment_history_id
                    where m.student_id = :user_id and m.payment_date_id = w.window_id
                      and m.stream_id = w.stream_id and ph.status = 'SUCCESS'
                      and ph.old_payment_history_id is null) as this_paid,
           w.prev_id is null or exists (select 1 from student_group_monthly_payments m
                     join payment_histories ph on ph.id = m.payment_history_id
                    where m.student_id = :user_id and m.payment_date_id = w.prev_id
                      and m.stream_id = w.stream_id and ph.status = 'SUCCESS'
                      and ph.old_payment_history_id is null) as prev_ok,
           (select st.prolong_decision from student_prolong_statuses st
             where st.student_id = :user_id and st.group_id = w.group_id
               and st.stream_payment_date_id = w.window_id and not st.deleted
             order by st.created_at desc limit 1) as decision,
           not w.is_course_finished and not coalesce(w.is_hide_from_student, false)
             and not w.group_deleted and not coalesce(w.course_deleted, false) as course_ok
      from w
)
select me.is_parent,
       (select count(*) from kids) as kids,
       (select nps.running from nps) as nps_running,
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
                            else grp.stream_type = any (nps.products) end)) as in_nps,
       (select count(*) from wp) as pr_windows,
       (select count(*) from wp where wp.this_paid) as pr_paid,
       (select count(*) from wp where not wp.this_paid and not wp.prev_ok) as pr_prev_unpaid,
       (select min(wp.stream) from wp where not wp.this_paid and not wp.prev_ok) as pr_prev_stream,
       (select count(*) from wp where not wp.this_paid and wp.prev_ok and wp.course_ok
           and wp.decision is null) as pr_open,
       (select count(*) from wp where not wp.this_paid and wp.prev_ok and wp.course_ok
           and wp.decision is not null and wp.decision <> 'LEFT') as pr_answered,
       (select count(*) from wp where not wp.this_paid and wp.prev_ok and wp.course_ok
           and wp.decision = 'LEFT') as pr_left,
       (select min(wp.stream) from wp where not wp.this_paid and wp.prev_ok and wp.course_ok
           and wp.decision = 'LEFT') as pr_left_stream
  from me;
