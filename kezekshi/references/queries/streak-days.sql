-- id: streak-days
-- params: :student_id
-- что даёт: журнал серии за последние 30 дней: статус дня, кем закрыт, прощён ли (break_waived),
--           покрыт ли день записью журнала прощений (in_waiver), норма дня (сделано/нужно, просроченные).
-- время: date — день по Алматы; MISSED за вчера появляется после 00:00 по Алматы (ночной расчёт, раз в минуту батчами)
select d.date, d.status, d.day_closed_by, d.break_waived,
       exists (select 1 from student_streak_waivers w
                where w.student_id = d.student_id and not w.deleted
                  and d.date between w.waived_from and w.waived_to) as in_waiver,
       d.goal_level, d.goal_completed, d.goal_required,
       d.goal_overdue_completed, d.goal_overdue_required
from student_streak_days d
where d.student_id = :student_id and not d.deleted
  and d.date >= (now() at time zone 'Asia/Almaty')::date - 30
order by d.date desc;
