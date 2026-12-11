-- id: parents-report-state
-- params: :user_id — id из student-by-contact: ученик или родитель (роль PARENT без STUDENT; тогда берётся
--         его ребёнок — живой аккаунт с users.parent_id = родитель, самый новый)
-- что даёт: одна строка о последнем отчёте родителю (WEEKLY / MONTHLY) и его судьбе в WhatsApp. Контакты не выводятся.
--   is_parent — контакт родительский; children — сколько живых детей привязано к этому родителю (0, если контакт
--     ученика); has_parent — у ученика (или выбранного ребёнка) есть живой родитель;
--   last_type, last_kk ('апталық' / 'айлық'), last_sent_almaty — последний отправленный отчёт ученика
--     (по sent_at, при равенстве WEEKLY раньше MONTHLY); days_since_last — сколько полных суток прошло; пусто — отчётов нет;
--   delivery_status (PENDING, SENT, DELIVERED, READ, FAILED), failure_reason (NO_PHONE, NO_FALLBACK, код Meta),
--     provider_error_code, attempt_almaty — строка доставки этого отчёта и попытка WhatsApp; delivery_status пуст —
--     WhatsApp по отчёту не ставился;
--   phone_differs — отчёт ушёл не на тот номер, что сейчас у родителя (последние 10 цифр);
--   ready_now — сейчас WhatsApp-рассылка этого типа включена (канал и шаблон); weekly_on — включена ли апталық;
--   silent — отчёт из «тихой» рассылки (parent_report_dispatches.silent): в WhatsApp такие не ставятся никогда;
--   queue_pending — доставки нет, рассылка не тихая, тоггл включён и отчёту меньше 48 часов: его ещё поставит
--     планировщик (findSentWithoutDeliveryAfter: dispatch.silent = false, sent_at >= now - 48 ч).
-- логика: ParentReportRecipientRepository.findRecipients (кому отчёт), ParentReportDeliveryService.enqueueDue,
--         readyTypes, QUEUE_WINDOW 48 ч, ParentReportDeliveryWriter.enqueue (juz40, origin/master).
--         Готовность шаблона (WhatsAppProperties.isTemplateReady, env WHATSAPP_READY_TEMPLATES, по умолчанию
--         PARENT_REPORT_* там нет) в базе не видна: ready_now и queue_pending учитывают только тогглы.
-- время: в базе UTC, *_almaty уже +5
with me as (
    select u.id, u.parent_id, 'PARENT' = any (u.roles) and not ('STUDENT' = any (u.roles)) as is_parent
      from users u
     where u.id = :user_id
),
kids as (
    select c.id, c.parent_id, c.created_at
      from users c, me
     where me.is_parent and c.parent_id = me.id and not c.deleted
),
st as (
    select coalesce((select k.id from kids k order by k.created_at desc limit 1),
                    case when me.is_parent then null else me.id end) as id,
           me.is_parent,
           case when me.is_parent then (select count(*) from kids) else 0 end as children
      from me
),
rep as (
    select r.id, r.type, r.sent_at, r.dispatch_id
      from parent_reports r, st
     where r.student_id = st.id and not r.deleted and r.sent_at is not null
     order by r.sent_at desc, r.type desc
     limit 1
),
tg as (
    select coalesce(bool_or(t.is_enabled) filter (where t.name = 'Notification.WhatsApp.Enabled'), false) as channel_on,
           coalesce(bool_or(t.is_enabled) filter (where t.name = 'Notification.WhatsApp.Template.PARENT_REPORT_WEEKLY.Enabled'), false) as weekly_tpl,
           coalesce(bool_or(t.is_enabled) filter (where t.name = 'Notification.WhatsApp.Template.PARENT_REPORT_MONTHLY.Enabled'), false) as monthly_tpl
      from feature_toggles t
     where t.name in ('Notification.WhatsApp.Enabled',
                      'Notification.WhatsApp.Template.PARENT_REPORT_WEEKLY.Enabled',
                      'Notification.WhatsApp.Template.PARENT_REPORT_MONTHLY.Enabled')
)
select st.is_parent, st.children,
       p.id is not null as has_parent,
       rep.type as last_type,
       case rep.type when 'WEEKLY' then 'апталық' when 'MONTHLY' then 'айлық' end as last_kk,
       rep.sent_at + interval '5 hours' as last_sent_almaty,
       cast(extract(day from (now() at time zone 'utc') - rep.sent_at) as integer) as days_since_last,
       d.status as delivery_status, d.failure_reason, a.provider_error_code,
       a.created_at + interval '5 hours' as attempt_almaty,
       case when a.id is not null
            then right(regexp_replace(coalesce(a.recipient_phone, ''), '\D', '', 'g'), 10)
                 <> right(regexp_replace(coalesce(p.phone_number, ''), '\D', '', 'g'), 10)
            else false end as phone_differs,
       tg.channel_on and case rep.type when 'WEEKLY' then tg.weekly_tpl when 'MONTHLY' then tg.monthly_tpl else false end as ready_now,
       tg.channel_on and tg.weekly_tpl as weekly_on,
       coalesce(dp.silent, false) as silent,
       d.id is null and rep.id is not null and not coalesce(dp.silent, false)
           and rep.sent_at >= (now() at time zone 'utc') - interval '48 hours'
           and tg.channel_on and case rep.type when 'WEEKLY' then tg.weekly_tpl when 'MONTHLY' then tg.monthly_tpl else false end
           as queue_pending
from st
cross join tg
left join users s on s.id = st.id
left join users p on p.id = s.parent_id and not p.deleted
left join rep on true
left join parent_report_dispatches dp on dp.id = rep.dispatch_id
left join lateral (select x.id, x.status, x.failure_reason, x.attempt_id
                     from parent_report_deliveries x
                    where x.report_id = rep.id and not x.deleted
                    order by x.created_at desc
                    limit 1) d on true
left join whatsapp_delivery_attempts a on a.id = d.attempt_id;
