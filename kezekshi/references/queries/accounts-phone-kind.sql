-- id: accounts-phone-kind
-- params: :digits — новый номер из обращения (+7XXXXXXXXXX, +998XXXXXXXXX, +996XXXXXXXXX); всё, кроме цифр, отбрасывается
-- что даёт: одна строка — admin_ok: номер пройдёт проверку @ValidKzPhone, то есть его можно сменить в админке
--           (POST /v1/admin/users/{id}/change, AdminProfileUpdateDto.phoneNumber): казахстанский номер с кодом
--           оператора 700–709, 747, 750, 751, 760–764, 770, 771, 775–778. Иначе (иностранный, в том числе +7 9xx
--           России) — admin_ok = false, сменить можно только SQL (4-01, исход 7).
-- логика: ValidKzPhoneValidator.OPERATOR_CODES и PhoneUtil.normalizeKzPhone (juz40, origin/master 4c0fc6803a).
-- время: не используется
select regexp_replace(:digits, '\D', '', 'g')
       ~ '^[78](70[0-9]|747|75[01]|76[0-4]|77[0156-8])[0-9]{7}$' as admin_ok;
