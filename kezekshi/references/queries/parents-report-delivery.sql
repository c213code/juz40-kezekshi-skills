-- id: parents-report-delivery
-- params: :student_id — id ученика (отчёт строится по ученику, уходит его родителю)
-- что даёт: последние 6 отчётов родителю (WEEKLY / MONTHLY) и судьба WhatsApp по каждому:
--           has_parent (привязан ли родитель сейчас), строка доставки (delivery_status, failure_reason:
--           NO_PARENT, NO_PHONE или код Meta), попытка WhatsApp (attempt_status, provider_error_code),
--           на какой номер ушло и отличается ли он от текущего номера родителя (phone_differs),
--           включён ли сейчас шаблон WhatsApp этого типа отчёта и когда тоггл меняли.
--           type пуст = отчётов за последние недели нет; delivery_status пуст = WhatsApp по отчёту не ставился.
-- логика: ParentReportDeliveryService.enqueueDue, ParentReportDeliveryWriter.enqueue (juz40, origin/master)
-- время: в базе UTC, *_almaty уже +5
select r.type, r.sent_at + interval '5 hours' as report_sent_almaty,
       r.acknowledged_at is not null as acknowledged, r.acknowledged_source,
       s.parent_id is not null as has_parent,
       d.status as delivery_status, d.failure_reason,
       a.status as attempt_status, a.provider_error_code,
       a.created_at + interval '5 hours' as attempt_almaty,
       a.recipient_phone, p.phone_number as parent_phone_now,
       case when a.id is not null
            then right(regexp_replace(coalesce(a.recipient_phone, ''), '\D', '', 'g'), 10)
                 <> right(regexp_replace(coalesce(p.phone_number, ''), '\D', '', 'g'), 10) end as phone_differs,
       p.updated_at + interval '5 hours' as parent_updated_almaty,
       t.is_enabled as template_on_now, t.updated_at + interval '5 hours' as toggle_changed_almaty
from users s
left join users p on p.id = s.parent_id
left join lateral (select x.id, x.type, x.created_at, x.sent_at, x.acknowledged_at, x.acknowledged_source
                     from parent_reports x
                    where x.student_id = s.id and not x.deleted
                    order by x.created_at desc
                    limit 6) r on true
left join parent_report_deliveries d on d.report_id = r.id and not d.deleted
left join whatsapp_delivery_attempts a on a.id = d.attempt_id
left join feature_toggles t on t.name = 'Notification.WhatsApp.Template.PARENT_REPORT_' || r.type || '.Enabled'
where s.id = :student_id
order by r.created_at desc;
