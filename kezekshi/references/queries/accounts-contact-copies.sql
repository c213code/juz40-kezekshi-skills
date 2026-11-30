-- id: accounts-contact-copies
-- params: :student_id
-- что даёт: где ещё лежит номер ученика, кроме users.phone_number, и сколько копий расходится с ним.
--           Казахстанский номер админка и куратор меняют сами вместе с копиями (UserContactUpdateService);
--           иностранный — только SQL, и копии тогда правятся вручную.
--           phone_is_kz: номер в виде +7XXXXXXXXXX; login_is_phone: вход по номеру, а не по почте.
select u.phone_number,
       u.phone_number ~ '^\+7\d{10}$' as phone_is_kz,
       u.username !~ '@' as login_is_phone,
       (select count(*) from payment_histories p where p.student_id = u.id) as payments,
       (select count(*) from payment_histories p where p.student_id = u.id
           and p.phone_number is distinct from u.phone_number) as payments_other_phone,
       (select count(*) from notification_delivery_whitelist w where w.user_id = u.id and not w.deleted) as whitelist_rows,
       (select count(*) from discount_user_details d where d.student_id = u.id and not d.deleted
           and d.username !~ '@') as discount_rows_by_phone,
       (select wc.status from whatsapp_consents wc where wc.phone_number = u.phone_number and not wc.deleted
         order by wc.updated_at desc limit 1) as whatsapp_consent
from users u
where u.id = :student_id;
