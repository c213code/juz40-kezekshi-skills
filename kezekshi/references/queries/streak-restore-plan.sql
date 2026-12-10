-- id: streak-restore-plan
-- params: :student_id
-- что даёт: одна строка — план «Правки» сценария streak-restore для последнего обрыва серии
--           (обрыв, обход назад и вперёд — те же, что в streak-last-break):
--           gap_to, unwaived_from — непрощённые MISSED-дни обрыва, которые прощает правка (хвост «склейки»);
--           tail_ok — в обрыве есть прощённые дни, и все непрощённые идут после них (обычная склейка: к прощённому
--                     обрыву примкнул новый пропуск); иначе правка склейки не годится;
--           head_uncovered — прощённых (break_waived) дней обрыва без записи в журнале прощений: при > 0 серия на экране
--                     не «мостит» обрыв (StreakContinuityResolver.isBridged читает журнал), правка не поможет;
--           waived_by — кто прощал этот обрыв раньше: последняя по waived_at запись журнала, пересекающая обрыв;
--           streak_before — закрытые дни подряд до обрыва (streakBefore в StreakWaiveBreakAppService, пишется в журнал);
--           restore_to — серия после прощения (restoredStreak), cur_streak — student_streaks.current_streak сейчас;
--           back_stop_date, back_stop_recent — где остановилась цепочка до обрыва; recent = там непрощённый MISSED
--                     не старше 14 дней (ранний обрыв, кнопка его не прощает);
--           waiver_rows, day_rows, streak_rows — сколько строк изменит каждый оператор правки (условия повторяют WHERE
--                     правки), total — сумма; правка счётчика без дней меняет только streak_rows.
-- логика: StreakBreakResolver.findLastBreak / canWaiveReason, StreakWaiveBreakAppService.waiveLastBreak (juz40, origin/master).
-- время: даты дней — по Алматы; «сегодня» = now() в Asia/Almaty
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
stop as (select min(dt) as dt from back),
wv as (select w.waived_from, w.waived_to, w.waived_by, w.waived_at
         from student_streak_waivers w
        where w.student_id = :student_id and not w.deleted),
head_days as (select x.date,
                     exists (select 1 from wv where x.date between wv.waived_from and wv.waived_to) as covered
                from days x, g
               where x.date between g.gap_from and g.gap_to and x.break_waived),
head as (select max(h.date) as w_to, count(*) filter (where not h.covered) as uncovered from head_days h),
tail as (select min(x.date) as u_from
           from days x, g
          where x.date between g.gap_from and g.gap_to and not x.break_waived),
s as (select current_streak from student_streaks where student_id = :student_id and not deleted),
p as (
    select g.gap_from, g.gap_to,
           tail.u_from as unwaived_from,
           coalesce(head.w_to is not null and tail.u_from is not null and tail.u_from > head.w_to, false) as tail_ok,
           coalesce(head.uncovered, 0) as head_uncovered,
           (select wv.waived_by from wv
             where wv.waived_from <= g.gap_to and wv.waived_to >= g.gap_from
             order by wv.waived_at desc limit 1) as waived_by,
           (select max(n) from back) as streak_before,
           (select max(n) from back) + (select max(n) from fwd) as restore_to,
           s.current_streak as cur_streak,
           stop.dt as back_stop_date,
           coalesce((select x.status from days x where x.date = stop.dt) = 'MISSED'
                    and stop.dt >= t.today - 14, false) as back_stop_recent
      from t
      left join g on true
      left join head on true
      left join tail on true
      left join s on true
      left join stop on true
),
c as (
    select p.*,
           case when p.tail_ok
                 and not exists (select 1 from wv where wv.waived_from = p.unwaived_from and wv.waived_to = p.gap_to)
                 and not exists (select 1 from days x
                                  where x.date between p.unwaived_from and p.gap_to
                                    and (x.status <> 'MISSED' or x.break_waived))
                then 1 else 0 end as waiver_rows,
           case when p.tail_ok
                then (select count(*) from days x
                       where x.date between p.unwaived_from and p.gap_to
                         and x.status = 'MISSED' and not x.break_waived)
                else 0 end as day_rows,
           (select count(*) from student_streaks ss
             where ss.student_id = :student_id and not ss.deleted
               and ss.current_streak = p.cur_streak and ss.current_streak < p.restore_to) as streak_rows
      from p
)
select c.gap_from, c.gap_to, c.unwaived_from, c.tail_ok, c.head_uncovered, c.waived_by,
       c.streak_before, c.restore_to, c.cur_streak, c.back_stop_date, c.back_stop_recent,
       c.waiver_rows, c.day_rows, c.streak_rows,
       c.waiver_rows + c.day_rows + c.streak_rows as total
from c;
