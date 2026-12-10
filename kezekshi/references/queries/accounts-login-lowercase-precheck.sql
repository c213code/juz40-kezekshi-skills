-- id: accounts-login-lowercase-precheck
-- params: :student_id — id аккаунта
-- что даёт: предпроверка правки login-failed «логин в нижний регистр»: строка users, которую изменит правка.
--           Ожидается ровно одна: аккаунт живой, в логине есть заглавные, нижний регистр не занят другим аккаунтом.
-- время: не используется
select u.id, u.username
from users u
where u.id = :student_id
  and not u.deleted
  and u.username <> lower(u.username)
  and not exists (select 1 from users x
                   where lower(x.username) = lower(u.username) and x.id <> u.id);
