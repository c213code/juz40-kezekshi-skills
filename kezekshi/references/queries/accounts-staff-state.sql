-- id: accounts-staff-state
-- params: :user_id — id аккаунта из student-by-contact (поиск по почте сотрудника)
-- что даёт: одна строка — состояние аккаунта сотрудника перед открытием или сменой роли:
--           deleted — аккаунт удалён (мягко): не входит и не виден в «Қолданушылар»;
--           has_password — регистрация завершена (User.isRegistered); без неё роль менять рано;
--           created_at — когда аккаунт создан (UTC);
--           roles_kk — роли по-казахски через запятую; is_admin, is_student, is_staff (роль из RoleEnum.getStaffRoles:
--             MANAGER, INTERNAL_MANAGER, HEAD_TEACHER, METHODIST, CURATOR, CAREER_ADVISOR, ADMIN);
--           is_head_teacher, subjects — предметов завуча (headteachers_subjects): каталог завуча строится только
--             по ним (/v2/headteacher/streams), при 0 он пустой; задаются при регистрации, формы правки нет;
--           curator_groups — живых групп, где аккаунт основной куратор (groups.curator_id): если снять роль CURATOR,
--             эти группы куратору не откроются.
-- логика: роли меняет только PUT /v1/users/{id}/roles (ADMIN): назначить ADMIN и изменить роли админа нельзя
--         (UserAppService.changeUserRoles: cannot_assign_admin_role, cannot_change_admin_roles); во фронте ручки нет.
--         Форма «Қолданушы қосу» (POST /v1/users, ADMIN и HEAD_TEACHER) роли ADMIN не предлагает. juz40, origin/master.
-- время: created_at в UTC, Алматы +5
select u.deleted,
       u.password is not null as has_password,
       u.created_at,
       array_to_string(array(
           select case r when 'ADMIN' then 'админ' when 'CURATOR' then 'куратор' when 'HEAD_TEACHER' then 'завуч'
                         when 'METHODIST' then 'әдіскер' when 'TEACHER' then 'мұғалім'
                         when 'MANAGER' then 'сыртқы менеджер' when 'INTERNAL_MANAGER' then 'ішкі менеджер'
                         when 'STUDENT' then 'оқушы' when 'PARENT' then 'ата-ана'
                         when 'CAREER_ADVISOR' then 'профориентолог' when 'STORY_AUTHOR' then 'сторис авторы'
                         else lower(r) end
             from unnest(u.roles) r), ', ') as roles_kk,
       'ADMIN' = any(u.roles) as is_admin,
       'STUDENT' = any(u.roles) as is_student,
       u.roles && array['MANAGER', 'INTERNAL_MANAGER', 'HEAD_TEACHER', 'METHODIST', 'CURATOR',
                        'CAREER_ADVISOR', 'ADMIN']::varchar[] as is_staff,
       'HEAD_TEACHER' = any(u.roles) as is_head_teacher,
       (select count(*) from headteachers_subjects hs where hs.headteacher_id = u.id) as subjects,
       (select count(*) from groups g where g.curator_id = u.id and not g.deleted) as curator_groups
from users u
where u.id = :user_id;
