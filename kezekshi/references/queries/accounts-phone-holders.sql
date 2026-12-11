-- id: accounts-phone-holders
-- params: :digits — номер: казахстанский как 7XXXXXXXXXX (11 цифр) или +7XXXXXXXXXX, иностранный целиком с кодом страны;
--         всё, кроме цифр, запрос отбрасывает сам
-- что даёт: все аккаунты, у которых этот номер в users.phone_number в любом написании (+7…, 8…, 7…, с пробелами),
--           включая удалённые: уникальный индекс users_phone_number_unique действует и на них.
--           groups и payments = 0 у аккаунта — это пустой дубликат, но снимать с него номер можно, только
--           если only_student: роли ровно {STUDENT} (users.roles — varchar[], User.java:185; роли сотрудника —
--           RoleEnum.getStaffRoles, RoleEnum.java:57, juz40 origin/master). Сотрудник в groups_students как ученик
--           не числится, поэтому groups = payments = 0 у него обычное дело — это не дубликат.
-- время: created_at в UTC, Алматы +5
with num as (select regexp_replace(:digits, '\D', '', 'g') as d)
select u.id, u.username, u.phone_number, u.roles::text as roles, u.deleted, u.is_soft_registration,
       ('STUDENT' = all(u.roles) and 'STUDENT' = any(u.roles)) as only_student,
       (select count(*) from groups_students gs where gs.user_id = u.id) as groups,
       (select count(*) from payment_histories p where p.student_id = u.id) as payments,
       u.created_at
from users u, num
where regexp_replace(coalesce(u.phone_number, ''), '\D', '', 'g') = num.d
   or (left(num.d, 1) = '7' and length(num.d) = 11
       and regexp_replace(coalesce(u.phone_number, ''), '\D', '', 'g') = '8' || substr(num.d, 2))
order by u.deleted, u.created_at;
