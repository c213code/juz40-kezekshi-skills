-- id: student-by-contact
-- params: :contact — почта (как в username) или телефон в виде +7XXXXXXXXXX
-- что даёт: аккаунт ученика; если строк больше одной — у человека несколько аккаунтов, уточнить
-- время: created_at в UTC, Алматы +5
select u.id, u.username, u.firstname, u.lastname, u.phone_number,
       u.roles, u.deleted, u.is_soft_registration, u.parent_id,
       u.created_at
from users u
where lower(u.username) = lower(:contact)
   or u.phone_number = :contact
order by u.deleted, u.created_at desc;
