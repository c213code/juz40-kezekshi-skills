-- id: accounts-phone-dup-precheck
-- params: :student_id — ученик; :dup_id — пустой дубликат, который держит новый номер (из accounts-phone-holders,
--         только роли ровно {STUDENT}: с сотрудника, учителя и родителя номер не снимается);
--         :dup_phone — номер дубликата как он записан в users.phone_number
-- что даёт: одна строка — план правки contact-change «освободить номер у пустого дубликата и поставить ученику»:
--           сколько строк изменит каждый оператор правки и total — сумма по всем операторам (с ней сверяется
--           число изменённых строк). Условия повторяют WHERE правки один в один.
--           old_phone — текущий номер ученика как в базе, 'none', если номера нет (защита правки от смены номера
--           между проверкой и выполнением; пустое значение подстановка не пропускает).
--           Ожидается dup_rows = 1 и student_rows = 1.
-- время: не используется
with s as (
    select u.id, coalesce(u.phone_number, 'none') as old_phone
      from users u
     where u.id = :student_id
),
c as (
    select
        (select count(*) from users d
          where d.id = :dup_id and d.id <> :student_id and d.phone_number = :dup_phone
            and 'STUDENT' = all(d.roles) and 'STUDENT' = any(d.roles)
            and not exists (select 1 from groups_students g where g.user_id = :dup_id)
            and not exists (select 1 from payment_histories p where p.student_id = :dup_id)) as dup_rows,
        (select count(*) from discount_user_details dd, s
          where dd.student_id = :student_id and not dd.deleted and dd.username = s.old_phone) as discount_rows,
        (select count(*) from payment_histories ph where ph.student_id = :student_id) as payment_rows,
        (select count(*) from notification_delivery_whitelist w
          where w.user_id = :student_id and not w.deleted) as whitelist_rows,
        (select count(*) from users u, s
          where u.id = :student_id and not u.deleted and u.username like '%@%'
            and coalesce(u.phone_number, 'none') = s.old_phone) as student_rows
)
select s.old_phone, c.dup_rows, c.discount_rows, c.payment_rows, c.whitelist_rows, c.student_rows,
       c.dup_rows + c.discount_rows + c.payment_rows + c.whitelist_rows + c.student_rows as total
from s, c;
