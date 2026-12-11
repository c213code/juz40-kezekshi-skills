-- id: accounts-staff-restore-precheck
-- params: :user_id — id удалённого аккаунта сотрудника
-- что даёт: предпроверка правки staff-account-role «восстановить удалённый аккаунт сотрудника»: строки users,
--           которые изменит правка. Условия повторяют WHERE правки один в один: аккаунт удалён, у него есть роль
--           сотрудника (RoleEnum.getStaffRoles без ADMIN), роли ADMIN нет (админа кнопкой не восстанавливаем),
--           живого аккаунта с тем же логином нет. Ожидается ровно одна строка.
-- время: не используется
select u.id, u.username, u.roles::text as roles, u.updated_at
from users u
where u.id = :user_id
  and u.deleted
  and ('MANAGER' = any(u.roles) or 'INTERNAL_MANAGER' = any(u.roles) or 'HEAD_TEACHER' = any(u.roles)
       or 'METHODIST' = any(u.roles) or 'CURATOR' = any(u.roles) or 'CAREER_ADVISOR' = any(u.roles))
  and not ('ADMIN' = any(u.roles))
  and not exists (select 1 from users x
                   where lower(x.username) = lower(u.username) and x.id <> u.id and not x.deleted);
