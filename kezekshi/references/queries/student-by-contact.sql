-- id: student-by-contact
-- params: :contact — почта (как в username) или телефон в виде +7XXXXXXXXXX, иностранный +998…/+996… — как хранится, +<цифры>
-- что даёт: живой (не удалённый) аккаунт по контакту; строк больше одной — у человека несколько живых аккаунтов, уточнить.
--           Удалённые аккаунты не возвращаются: платформа их не видит (User: @Where(clause = "deleted=false"),
--           juz40 origin/master, src/main/java/kz/juz40/juz40/domain/user/model/User.java:46), поэтому только удалённый
--           аккаунт = «аккаунт не найден», а живой + удалённый дубль = один аккаунт. Где удалённый аккаунт важен
--           (вход, восстановление сотрудника, форма менеджера) — accounts-by-contact-all.
-- время: created_at в UTC, Алматы +5
select u.id, u.username, u.firstname, u.lastname, u.phone_number,
       u.roles, u.deleted, u.is_soft_registration, u.parent_id,
       u.created_at
from users u
where (lower(u.username) = lower(:contact) or u.phone_number = :contact)
  and not u.deleted
order by u.created_at desc;
