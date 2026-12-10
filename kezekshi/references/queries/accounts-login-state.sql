-- id: accounts-login-state
-- params: :student_id — id аккаунта из student-by-contact
-- что даёт: одна строка — почему аккаунт не входит.
--           has_password = false: регистрация не завершена, вход отвечает «тіркелуді әлі аяқтамадыңыз» (User.isRegistered).
--           login_has_upper: в логине заглавные буквы; вход переводит введённое в нижний регистр
--             (UserService.findUserByUsernameIgnoreCaseOrPhoneNumber), а UserRepository.findFirstByUsernameOrPhoneNumber
--             сравнивает точно, поэтому по почте не войти, только по номеру.
--           lower_login_taken: логин в нижнем регистре уже занят другим аккаунтом (в том числе удалённым) — менять логин нельзя.
--           is_soft_registration: аккаунт мягкой регистрации (лид с сайта). juz40, origin/master.
-- время: last_activity_almaty по Алматы (+5)
select u.id, u.username, u.deleted, u.is_soft_registration,
       u.password is not null as has_password,
       u.username <> lower(u.username) as login_has_upper,
       exists (select 1 from users x
                where lower(x.username) = lower(u.username) and x.id <> u.id) as lower_login_taken,
       'PARENT' = any(u.roles) as is_parent,
       u.last_activity + interval '5 hour' as last_activity_almaty
from users u
where u.id = :student_id;
