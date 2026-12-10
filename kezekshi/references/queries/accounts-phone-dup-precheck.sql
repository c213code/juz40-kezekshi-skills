-- id: accounts-phone-dup-precheck
-- params: :student_id — ученик; :dup_id — пустой дубликат, который держит новый номер (из accounts-phone-holders);
--         :dup_phone — номер дубликата как он записан в users.phone_number
-- что даёт: предпроверка правки contact-change «освободить номер у пустого дубликата и поставить ученику»:
--           строки users, которые изменит правка. Ожидается две: дубликат (без групп, платежей и роли PARENT,
--           номер совпадает) и ученик (живой, вход по почте).
-- время: не используется
select u.id, u.username, u.phone_number, u.deleted,
       u.id = :dup_id as is_duplicate
from users u
where (u.id = :dup_id and u.id <> :student_id and u.phone_number = :dup_phone
       and not ('PARENT' = any(u.roles))
       and not exists (select 1 from groups_students g where g.user_id = u.id)
       and not exists (select 1 from payment_histories p where p.student_id = u.id))
   or (u.id = :student_id and not u.deleted and u.username like '%@%');
