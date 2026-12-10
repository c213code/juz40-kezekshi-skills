-- id: discounts-student-state
-- params: :contact — почта (как в username) или телефон +7XXXXXXXXXX, как в student-by-contact
-- что даёт: одна строка — персональные скидки (discount_user_details, не удалённые, скидка discounts не удалена)
--           по контакту и аккаунтам с этим контактом, разложенные так, как их видят админка и проверка перед добавлением:
--           own_*     — записи с student_id аккаунта: их показывает вкладка «Жеңілдіктер» профиля ученика
--                       (GET /v1/users/{id}/discounts, DiscountUserDetailsRepository.findAllByUserIdWithProjection);
--           hang_*    — записи на почту или телефон с пустым student_id: в профиле их нет, удалить из профиля нельзя,
--                       но цена их учитывает (getAllByUsernameAndSubjectIdsIfCanBeUsed по почте и по телефону), а проверка
--                       перед добавлением (checkDiscountConflict) из-за них отказывает «… барлық пәнге жеңілдік бар»;
--           foreign_count — записи на эти почту или телефон, привязанные к другому аккаунту (остались после смены контакта).
--           Поля own_* и hang_* — из одной записи своего вида, последней по created_at; own_count, hang_count — всего записей вида.
--           subject — предмет скидки, 'Барлық пәндер' для скидки на все предметы (как в запросах бэкенда).
--           all_percents — проценты действующих скидок «на все предметы» через запятую (менеджер из них видит только до 10%).
-- логика: DiscountAppService.validateDiscountAvailability / checkDiscountConflict / addDiscountToUser,
--         DiscountUserDetailsRepository.existsByUsernameForAllSubjects (juz40, origin/master).
-- время: created_at в UTC; hang_created_almaty — то же +5 часов
with u as (
    select u.id, lower(u.username) as username, u.phone_number
      from users u
     where lower(u.username) = lower(:contact) or u.phone_number = :contact
),
ident as (
    select lower(:contact) as k
    union select u.username from u
    union select lower(u.phone_number) from u where u.phone_number is not null
),
d as (
    select dud.id, dud.created_at, dud.username, dud.student_id, dc.percent,
           coalesce(s.name_kz, 'Барлық пәндер') as subject,
           case when dud.student_id is null then 'HANG'
                when dud.student_id in (select id from u) then 'OWN'
                else 'FOREIGN' end as kind
      from discount_user_details dud
      join discounts dc on dc.id = dud.discount_id and not dc.deleted
      left join subjects s on s.id = coalesce(dud.subject_id, dc.subject_id)
     where not dud.deleted
       and (lower(dud.username) in (select k from ident) or dud.student_id in (select id from u))
),
own as (select * from d where kind = 'OWN' order by created_at desc limit 1),
hang as (select * from d where kind = 'HANG' order by created_at desc limit 1)
select (select count(*) from d where kind = 'OWN') as own_count,
       own.percent as own_percent,
       own.subject as own_subject,
       (select count(*) from d where kind = 'HANG') as hang_count,
       hang.id as hang_id,
       hang.username as hang_username,
       hang.percent as hang_percent,
       hang.subject as hang_subject,
       hang.created_at + interval '5 hours' as hang_created_almaty,
       (select count(*) from d where kind = 'FOREIGN') as foreign_count,
       (select string_agg(x.p::text, ', ' order by x.p)
          from (select distinct dc.percent as p from discounts dc
                 where dc.is_for_all_subjects and not dc.deleted) x) as all_percents
from (select 1) as one
left join own on true
left join hang on true;
