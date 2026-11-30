-- id: payments-zero-grants
-- params: :date_from, :date_to — даты по Алматы включительно, вида '2026-11-01'
-- что даёт: выгрузку «добавлены за 0 ₸»: строка = выданный месяц предмета (SURCHARGE 0/0) на выдаче сотрудника.
--           is_renewal — месяц позже месяца потока (продление), иначе вход в поток.
-- логика: выдача = SUCCESS-платёж 0 ₸ с человеческой причиной (GrantStubs.requireHumanReason) или ручной V1
--         (LEGACY_MANUAL, MANUAL_V1), есть сотрудник (manager_id или author_id). Системные причины (FUNNEL, BONUS,
--         PRE_ENTRY_ACCESS, CREDIT_RESTORE, REVOKE) и замены (SWAP_*) не попадают. juz40, origin/master.
-- внимание: колонки с комментариями хук datagrip-readonly через MCP не пропускает — запускать в DataGrip руками.
-- время: период переводится из Алматы в UTC (−5 часов), created_almaty выводится по Алматы
select s.name as stream, s.type as stream_type,
       pa.billed_year * 100 + pa.billed_month as billed,
       (pa.billed_year * 12 + pa.billed_month) > (s.year * 12 + s.month) as is_renewal,
       u.username as student_login, u.firstname || ' ' || u.lastname as student_name, u.phone_number as student_phone,
       coalesce(mg.username, au.username) as staff_login,
       coalesce(mg.firstname || ' ' || mg.lastname, au.firstname || ' ' || au.lastname) as staff_name,
       ph.grant_reason,
       ph.created_at + interval '5 hour' as created_almaty,
       s.price as stream_price,
       ph.comment as payment_comment,
       g.comment as gift_comment,
       link.comment as link_comment
from payment_histories ph
join payment_allocations pa on pa.payment_history_id = ph.id and not pa.deleted
     and pa.kind = 'SURCHARGE' and pa.paid = 0 and pa.base = 0
join streams s on s.id = pa.stream_id
join users u on u.id = ph.student_id
left join users mg on mg.id = ph.manager_id
left join users au on au.id = ph.author_id
left join payment_link_gifts g on g.executed_payment_id = ph.id and not g.deleted
left join payment_histories link on link.id = g.payment_history_id
where ph.status = 'SUCCESS' and not coalesce(ph.deleted, false)
  and ph.total_price ~ '^\s*0+(\.0+)?\s*$'
  and ph.grant_reason in ('LATE_ENTRY_TEST', 'GROUP_TRANSFER', 'SELECTION', 'SPONSORED', 'SERVICE', 'OTHER',
                          'LEGACY_MANUAL', 'MANUAL_V1')
  and coalesce(ph.manager_id, ph.author_id) is not null
  and s.type in ('SMART', 'JUNIOR', 'TURBO', 'JUNIOR_PRO', 'TOEFL')
  and ph.created_at >= :date_from::timestamp - interval '5 hour'
  and ph.created_at <  :date_to::timestamp + interval '1 day' - interval '5 hour'
order by ph.created_at, s.name;
