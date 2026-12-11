-- id: streak-restore-plan
-- params: :student_id
-- что даёт: одна строка — план «Правки» сценария streak-restore для последнего обрыва серии
--           (обрыв, обход назад и вперёд — те же, что в streak-last-break):
--           gap_to, unwaived_from — непрощённые MISSED-дни обрыва, которые прощает правка (хвост «склейки»);
--           tail_ok — в обрыве есть прощённые дни, и все непрощённые идут после них (обычная склейка: к прощённому
--                     обрыву примкнул новый пропуск); иначе правка склейки не годится;
--           head_uncovered — прощённых (break_waived) дней обрыва без записи в журнале прощений: при > 0 серия на экране
--                     не «мостит» обрыв (StreakContinuityResolver.isBridged читает журнал), правка не поможет;
--           waived_by — кто прощал этот обрыв раньше: последняя по waived_at запись журнала, пересекающая обрыв
--             (для справки дежурному; запись «Правки» пишется от имени нажавшего кнопку, fix.params executor.user_id);
--           streak_before — закрытые дни подряд до обрыва (streakBefore в StreakWaiveBreakAppService, пишется в журнал);
--           restore_to — серия после прощения (restoredStreak), cur_streak — student_streaks.current_streak сейчас;
--           back_stop_date, back_stop_recent — где остановилась цепочка до обрыва; recent = там непрощённый MISSED
--                     не старше 14 дней (ранний обрыв, кнопка его не прощает);
--           waiver_rows, day_rows, streak_rows — сколько строк изменит каждый оператор правки (условия повторяют WHERE
--                     правки), total — сумма; правка счётчика без дней меняет только streak_rows.
--           last_closed_date — student_streaks.last_closed_date (от него экран считает «мост» до сегодня);
--           shown_streak — число, которое сейчас видят ученик и куратор (LiveStreakReader.read): current_streak, если он > 0,
--                     last_closed_date есть и каждый день строго между last_closed_date и сегодня покрыт записью журнала
--                     прощений (не удалённой); иначе 0. Закрыт вчера или сегодня — мост не нужен (сегодня ещё идёт);
--           counter_live — shown_streak = cur_streak (число из student_streaks можно называть как «қазір»);
--           live_after_waive — тот же мост, если последний обрыв (gap_from..gap_to) будет в журнале: после кнопки или правки
--                     экран покажет новое число, а не 0;
--           chain_if_waived — закрытые дни подряд назад от сегодня (если закрыт) или от вчера через прощённые дни и дни
--                     последнего обрыва (как будто он прощён) — v_new старого SQL 9-04; restore_to = chain_if_waived значит,
--                     что цепочка после обрыва и есть живая цепочка (нет несведённого дня между обрывом и сегодня).
-- логика: StreakBreakResolver.findLastBreak / canWaiveReason, StreakWaiveBreakAppService.waiveLastBreak (juz40, origin/master).
--         экран: LiveStreakReader.java:45-56 (stored <= 0 → 0; resolve), StreakContinuityResolver.java:41-55 (lastClosed null → 0),
--         :73-82 isBridged (дни строго между lastClosed и сегодня, каждый в диапазоне записи журнала), :91-94 isWaived;
--         журнал без удалённых — StudentStreakWaiver.java:37 (@Where deleted=false); сегодня — StreakClock.java:33,43 (Asia/Almaty);
--         кнопка пишет запись журнала на весь обрыв — StreakWaiveBreakAppService.java:120-135; цепочка 9-04 — playbooks 9-04.md:136-150
--         (всё — juz40 d1586c935c).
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
s as (select current_streak, last_closed_date from student_streaks where student_id = :student_id and not deleted),
open_days as (select o.dt,
                     exists (select 1 from wv where o.dt between wv.waived_from and wv.waived_to) as in_journal,
                     exists (select 1 from g where o.dt between g.gap_from and g.gap_to) as in_gap
                from (select gs.d::date as dt
                        from s, t, generate_series(s.last_closed_date + 1, t.today - 1, interval '1 day') as gs(d)
                       where s.last_closed_date is not null) o),
bridge as (select count(*) filter (where not o.in_journal) as open_now,
                  count(*) filter (where not o.in_journal and not o.in_gap) as open_after
             from open_days o),
start as (select case when exists (select 1 from days x where x.date = t.today and x.status = 'CLOSED')
                      then t.today else t.today - 1 end as dt
            from t),
chain as (select st.dt, 0 as n from start st
          union all
          select c.dt - 1, c.n + case when x.status = 'CLOSED' then 1 else 0 end
            from chain c join days x on x.date = c.dt
           where x.status = 'CLOSED' or x.break_waived
              or exists (select 1 from g where x.date between g.gap_from and g.gap_to)),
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
           s.last_closed_date,
           case when s.current_streak > 0 and s.last_closed_date is not null and bridge.open_now = 0
                then s.current_streak else 0 end as shown_streak,
           coalesce(s.last_closed_date is not null and bridge.open_after = 0, false) as live_after_waive,
           (select max(n) from chain) as chain_if_waived,
           stop.dt as back_stop_date,
           coalesce((select x.status from days x where x.date = stop.dt) = 'MISSED'
                    and stop.dt >= t.today - 14, false) as back_stop_recent
      from t
      left join g on true
      left join head on true
      left join tail on true
      left join s on true
      left join stop on true
      left join bridge on true
),
c as (
    select p.*,
           coalesce(p.shown_streak = p.cur_streak, false) as counter_live,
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
       c.last_closed_date, c.shown_streak, c.counter_live, c.live_after_waive, c.chain_if_waived,
       c.waiver_rows, c.day_rows, c.streak_rows,
       c.waiver_rows + c.day_rows + c.streak_rows as total
from c;
