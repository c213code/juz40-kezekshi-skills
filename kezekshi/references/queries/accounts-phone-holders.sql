-- id: accounts-phone-holders
-- params: :digits — номер только цифрами: казахстанский как 7XXXXXXXXXX (11 цифр), иностранный целиком с кодом страны
-- что даёт: все аккаунты, у которых этот номер в users.phone_number в любом написании (+7…, 8…, 7…, с пробелами),
--           включая удалённые: уникальный индекс users_phone_number_unique действует и на них.
--           groups и payments = 0 у аккаунта — это пустой дубликат.
-- время: created_at в UTC, Алматы +5
select u.id, u.username, u.phone_number, u.roles::text as roles, u.deleted, u.is_soft_registration,
       (select count(*) from groups_students gs where gs.user_id = u.id) as groups,
       (select count(*) from payment_histories p where p.student_id = u.id) as payments,
       u.created_at
from users u
where regexp_replace(coalesce(u.phone_number, ''), '\D', '', 'g') = :digits
   or (left(:digits, 1) = '7' and length(:digits) = 11
       and regexp_replace(coalesce(u.phone_number, ''), '\D', '', 'g') = '8' || substr(:digits, 2))
order by u.deleted, u.created_at;
