-- id: parents-offer-state
-- params: :user_id — id из student-by-contact: родитель (роль PARENT без STUDENT) или ученик (тогда берётся
--         привязанный родитель users.parent_id)
-- что даёт: одна строка о подписи оферты этим родителем. ИИН не выводится.
--   parent_linked — родитель есть и не удалён; parent_login — его логин;
--   signed — подписано по правилу ParentOfferSigningStatusService.isSigned: если последний активный документ
--     required — подпись именно на нём, иначе любая подпись; signed_at, manual — из этой (последней) подписи:
--     когда (UTC) и ручная ли отметка куратора (created_by заполнен);
--   signed_old — не подписано по правилу, но есть подпись на прежнюю версию (новая версия required);
--   attempts_3d — попыток подписи за 3 дня; last_status, last_code, last_at, last_iin_valid, last_egov — из одной
--     (последней) попытки за 3 дня: статус (PENDING, SIGNED, FAILED, CANCELED, EXPIRED), код ошибки, когда (UTC),
--     корректен ли введённый в попытке ИИН (12 цифр, месяц 01–12, день 01–31, контрольная цифра; null — ИИН пуст),
--     через eGov Mobile (operation_id) или ЭЦП (CMS);
--   iin_mismatch_3d, sig_mismatch_3d — попыток за 3 дня с кодами SIGNER_IIN_MISMATCH (подписал человек
--     с другим ИИН) и SIGNATURE_ID_MISMATCH (подпись не совпала с документом, обычно ЭЦП с компьютера).
-- логика: ParentOfferAppService, ParentOfferEgovService, ParentOfferSigningStatusService,
--         ParentOfferDocumentRepository.findFirstByActiveTrueOrderByCreatedAtDesc (juz40, origin/master);
--         проверка ИИН — как в parents-offer-attempts.
-- время: в UTC, Алматы +5
with me as (
    select u.id, u.parent_id, 'PARENT' = any (u.roles) and not ('STUDENT' = any (u.roles)) as is_parent
      from users u where u.id = :user_id
),
par as (
    select p.id, p.username, p.deleted
      from users p, me
     where p.id = case when me.is_parent then me.id else me.parent_id end
),
doc as (
    select d.id, d.required from parent_offer_documents d where d.active order by d.created_at desc limit 1
),
sig as (
    select s.signed_at, s.created_by from parent_offer_signatures s, par
     where s.parent_id = par.id
       and (not coalesce((select doc.required from doc), false) or s.document_id = (select doc.id from doc))
     order by s.signed_at desc
     limit 1
),
att as (
    select a.status, a.failure_code, a.created_at, a.operation_id, a.iin
      from parent_offer_attempts a, par
     where a.parent_id = par.id and not a.deleted
       and a.created_at > (now() at time zone 'utc') - interval '3 days'
),
last as (
    select att.*,
           att.iin ~ '^\d{12}$' as fmt,
           case when att.iin ~ '^\d{12}$' then
               (select sum(substr(att.iin, i, 1)::int * i) % 11 from generate_series(1, 11) i) end as s1,
           case when att.iin ~ '^\d{12}$' then
               (select sum(substr(att.iin, i, 1)::int * ((i + 1) % 11 + 1)) % 11 from generate_series(1, 11) i) end as s2
      from att
     order by att.created_at desc
     limit 1
)
select exists (select 1 from par where not par.deleted) as parent_linked,
       (select par.username from par) as parent_login,
       exists (select 1 from sig) as signed,
       (select sig.signed_at from sig) as signed_at,
       (select sig.created_by is not null from sig) as manual,
       not exists (select 1 from sig)
         and exists (select 1 from parent_offer_signatures s, par where s.parent_id = par.id) as signed_old,
       (select count(*) from att) as attempts_3d,
       (select last.status from last) as last_status,
       (select last.failure_code from last) as last_code,
       (select last.created_at from last) as last_at,
       (select case when last.iin is null then null
                    when not last.fmt then false
                    else coalesce(substr(last.iin, 3, 2) between '01' and '12'
                                  and substr(last.iin, 5, 2) between '01' and '31'
                                  and (case when last.s1 < 10 then last.s1 when last.s2 < 10 then last.s2 end)
                                      = substr(last.iin, 12, 1)::int, false) end
          from last) as last_iin_valid,
       (select last.operation_id is not null from last) as last_egov,
       (select count(*) from att where att.failure_code = 'SIGNER_IIN_MISMATCH') as iin_mismatch_3d,
       (select count(*) from att where att.failure_code = 'SIGNATURE_ID_MISMATCH') as sig_mismatch_3d;
