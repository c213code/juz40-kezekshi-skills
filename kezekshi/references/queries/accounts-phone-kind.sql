-- id: accounts-phone-kind
-- params: :digits — новый номер из обращения (+7XXXXXXXXXX, +998XXXXXXXXX, +996XXXXXXXXX); всё, кроме цифр, отбрасывается
-- что даёт: одна строка:
--           admin_ok — номер пройдёт проверку @ValidKzPhone, то есть его можно сменить в админке
--             (POST /v1/admin/users/{id}/change, AdminProfileUpdateDto.phoneNumber): казахстанский номер с кодом
--             оператора 700–709, 747, 750, 751, 760–764, 770, 771, 775–778;
--           foreign — номер не вида 7/8 и 10 цифр (после разбора обращения это +998 или +996): иностранный, сменить
--             можно только SQL (4-01, исход 7).
--           admin_ok = false и foreign = false — номер +7 с некказахстанским кодом оператора: на проде это чаще
--           опечатка или городской номер (87…, 77x вне списка), реже Россия (79…); сначала уточнить номер.
-- логика: ValidKzPhoneValidator.OPERATOR_CODES и PhoneUtil.normalizeKzPhone (juz40, origin/master 4c0fc6803a).
-- время: не используется
with n as (select regexp_replace(:digits, '\D', '', 'g') as d)
select n.d ~ '^[78](70[0-9]|747|75[01]|76[0-4]|77[0156-8])[0-9]{7}$' as admin_ok,
       n.d !~ '^[78][0-9]{10}$' as foreign
  from n;
