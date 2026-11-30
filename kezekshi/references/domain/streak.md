# Серия (стрик, «жұлдыз»)

Знания о системе: как устроено, где в коде. Без случаев и ответов: они в плейбуках. Код — juz40, origin/master; фронт — juz40-front, origin/main.

## Таблицы

- `student_streaks` — счётчик ученика: `current_streak`, `longest_streak`, `total_active_days`, `last_closed_date`, `streak_zero_reason` (`NEW`, `AFTER_LOSS`). Ограничения: при `current_streak = 0` причина обязательна, при `> 0` должна быть `null`; `longest_streak >= current_streak`.
- `student_streak_days` — журнал дней, одна строка на ученика и дату (`date` — день по Алматы): `status` `CLOSED` / `MISSED`, `day_closed_by` (`LESSON`, `ENT` — пробный ҰБТ, `TEST` — тематический тест, `REST` — воскресный отдых), `break_waived`, норма дня `goal_level`, `goal_required`, `goal_completed`, `goal_overdue_required`, `goal_overdue_completed`. `break_waived = true` допустим только у `MISSED`.
- `student_streak_waivers` — журнал прощений: `waived_from`, `waived_to`, `waived_by` (NOT NULL), `waive_reason` (`PLATFORM_ERROR`, `VALID_EXCUSE`), `waive_comment` (не пустой), `streak_restored_to` (серия до обрыва, а не после восстановления). Уникальный индекс (`student_id`, `waived_from`, `waived_to`) среди неудалённых. Схема: `db/changelog/2026/09/14/001-DV-7492-create-daily-streak.sql`.

## Закрытие дня

- День закрывается, когда выполнена норма дня или сдан пробный ҰБТ (`day_closed_by = ENT`). Норма: `DailyGoalCalculator`, данные — `StreakLadderSourceAdapter`. В норму не входят `ORAL`, `PRACTICAL` (живой урок) и парная работа (`rating_task_type = 'ZHUPTYK_ZHUMYS'`): `LessonType.getDailyGoalLessonTypeNames`, `LessonRepository.findOpenLessonsForStreak`.
- `MISSED` за вчера пишет `StreakDaySettlementScheduler.settleFinishedDay` раз в минуту батчами после полуночи по Алматы. Сегодня не бывает `MISSED`: у ученика время до полуночи. Воскресный отдых — отдельный проход `awardRestDay`.
- После прощения `last_closed_date` не двигается. Следующий закрытый день продолжает серию, если все дни между ним и `last_closed_date` покрыты записями `student_streak_waivers` (`StreakContinuityResolver.isBridged`, `StreakDayClosingService`).

## Что видит ученик

- Число серии на экране — `LiveStreakReader.read`: хранимый `current_streak`, но 0, если после `last_closed_date` есть день, не закрытый и не покрытый прощением (`StreakContinuityResolver.resolve`). Прощение без записи в журнале прощений серию на экране не вернёт.
- Счётчик серии не кешируется. Кешируется только цель дня: `studentDailyGoalCacheV4::<student_id>`, 5 минут (`DailyGoalCache`, `CacheName.STUDENT_DAILY_GOAL`).

## Восстановление обрыва

- Кнопка «Қалпына келтіру» во вкладке «Стрик» у куратора группы: `POST /v1/curator/groups/{groupId}/students/{studentId}/streak/waive-break`, только роль `CURATOR` (`CuratorStreakController`).
- Прощает только последний обрыв — последнюю цепочку подряд идущих `MISSED` до вчера включительно (`StreakBreakResolver.findLastBreak`). Ранний обрыв кнопкой не простить.
- Почему кнопка серая — `canWaiveReason` (`StreakBreakResolver.canWaiveReason`), порядок проверки: `NO_BREAK` → `ALREADY_WAIVED` («Бұл үзіліс бұрын қалпына келтірілген», `streak-tab.const.ts`, `kk.json`) → `OUT_OF_WINDOW` (обрыв закончился больше 14 дней назад; ровно 14 — ещё можно).
- Прощение (`StreakWaiveBreakAppService.waiveLastBreak`): дни остаются `MISSED` с `break_waived = true`, пишется запись журнала, серия = закрытые дни подряд до обрыва + закрытые после него до сегодня. Прощённые дни серию не увеличивают, `total_active_days` не растёт.
- С 05.11.2026 (DV-9386) обход назад проходит через ранее прощённые дни (`runBackFrom`). Счётчики, записанные до этого, не пересчитывались: у части учеников `current_streak` меньше цепочки.
- Запрос, повторяющий эту логику: `queries/streak-last-break.sql`; журнал дней — `queries/streak-days.sql`.

## Склейка с прощённым обрывом

- Баг: `findLastBreak` считает обрыв прощённым, если прощён хоть один его день (`anyMatch(isBreakWaived)`). Если к прощённым дням вплотную примкнул новый `MISSED`, весь обрыв получает `ALREADY_WAIVED`, и кнопка заблокирована, хотя новые дни не прощены.
- Признак в данных: в последнем обрыве есть и `break_waived = true`, и `false` (`streak-last-break`: `can_waive_reason = ALREADY_WAIVED`, `gap_unwaived_days > 0`). На проде 30.11.2026 соседние `MISSED`-дни с разным `break_waived` были в журнале у 70 учеников.
- Исправить можно только SQL: простить оставшиеся дни с записью в журнал и поставить счётчик (плейбук 9-04, «Правка»).
