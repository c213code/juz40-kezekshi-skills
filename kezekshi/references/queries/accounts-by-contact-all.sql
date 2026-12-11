-- id: accounts-by-contact-all
-- params: :contact — почта (как в username) или телефон в виде +7XXXXXXXXXX
-- что даёт: все аккаунты по контакту, ВКЛЮЧАЯ удалённые (users.deleted, BaseEntity.deleted —
--           juz40 origin/master, src/main/java/kz/juz40/juz40/domain/baseEntity/model/BaseEntity.java:49).
--           Сверху живые, внутри — от новых к старым: первая строка удалённая, только если живых нет.
--           Живых больше одного — несколько аккаунтов, уточнить (в условиях: count(alias, "deleted", False) > 1);
--           живой + удалённый дубль — это один живой аккаунт. Для сценариев, где удалённый аккаунт — ответ
--           («аккаунт өшірілген», восстановление сотрудника); остальным — student-by-contact (только живые).
-- время: created_at в UTC, Алматы +5
select u.id, u.username, u.firstname, u.lastname, u.phone_number,
       u.roles, u.deleted, u.is_soft_registration, u.parent_id,
       u.created_at
from users u
where lower(u.username) = lower(:contact)
   or u.phone_number = :contact
order by u.deleted, u.created_at desc;
