-- id: streak-last-break
-- params: :student_id
-- что даёт: одна строка — серия ученика и последний обрыв так, как его видит кнопка «Қалпына келтіру»:
--           границы обрыва, сколько дней в нём уже прощено, почему кнопка недоступна (can_waive_reason),
--           серия до и после обрыва и число, до которого серию вернёт прощение (restore_to),
--           где остановилась цепочка до обрыва (back_stop_*: MISSED без прощения = ещё один обрыв).
-- логика: StreakBreakResolver.findLastBreak / canWaiveReason и StreakWaiveBreakAppService.restoredStreak (juz40, origin/master).
-- время: даты дней серии — по Алматы; «сегодня» = now() в Asia/Almaty
with recursive
t as (select (now() at time zone 'Asia/Almaty')::date as today),
days as (select date, status, break_waived from student_streak_days
          where student_id = :student_id and not deleted),
gap as (select max(d.date) as dt from days d, t where d.status = 'MISSED' and d.date < t.today
        union all
        select x.date from gap g join days x on x.date = g.dt - 1 and x.status = 'MISSED'),
g as (select min(dt) as gap_from, max(dt) as gap_to from gap where dt is not null),
back as (select g.gap_from - 1 as dt, 0 as n from g where g.gap_from is not null
         union all
         select b.dt - 1, b.n + case when x.status = 'CLOSED' then 1 else 0 end
         from back b join days x on x.date = b.dt and (x.status = 'CLOSED' or x.break_waived)),
fwd as (select g.gap_to + 1 as dt, 0 as n from g where g.gap_to is not null
        union all
        select f.dt + 1, f.n + 1
        from fwd f join days x on x.date = f.dt and x.status = 'CLOSED', t where f.dt <= t.today),
stop as (select min(dt) as dt from back)
select s.current_streak, s.longest_streak, s.streak_zero_reason, s.last_closed_date,
       t.today,
       exists (select 1 from days where date = t.today and status = 'CLOSED') as today_closed,
       g.gap_from, g.gap_to, g.gap_to - g.gap_from + 1 as gap_days,
       (select count(*) from days where date between g.gap_from and g.gap_to and break_waived) as gap_waived_days,
       (select count(*) from days where date between g.gap_from and g.gap_to and not break_waived) as gap_unwaived_days,
       t.today - g.gap_to as days_since_gap_end,
       case when g.gap_to is null then 'NO_BREAK'
            when exists (select 1 from days where date between g.gap_from and g.gap_to and break_waived) then 'ALREADY_WAIVED'
            when g.gap_to < t.today - 14 then 'OUT_OF_WINDOW'
       end as can_waive_reason,
       (select max(n) from back) as streak_before,
       (select max(n) from fwd) as streak_after,
       (select max(n) from back) + (select max(n) from fwd) as restore_to,
       stop.dt as back_stop_date,
       (select status from days where date = stop.dt) as back_stop_status,
       (select count(*) from student_streak_waivers w
         where w.student_id = :student_id and not w.deleted) as waivers_total
from t
left join g on true
left join stop on true
left join student_streaks s on s.student_id = :student_id and not s.deleted;
