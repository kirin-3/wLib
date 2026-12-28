// SPDX-License-Identifier: GPL-3.0-or-later
// The Stats page: its period, texts and calendar layout. The numbers come from
// core/play_stats.py. Days are "2027-03-04" and are never read as a moment, so
// no time zone moves them.
import { reactive } from "vue";
import type { StatsBadge, StatsBadgeId, StatsDay, StatsMonth, StatsPeriodKind, StatsStreak } from "../services/api";
import { formatDate, formatLocale, formatNumber, t, tCount, type CountName } from "../i18n/index.ts";
import { dayText } from "./dateText.ts";

// --- the period -------------------------------------------------------------

export interface MonthOfYear { year: number; month: number }

/**
 * The choice of the page. It stays until wLib closes (utils/pageAppState.ts keeps it
 * when the page is unloaded in the tray). null is the current month or year.
 */
export const statsPeriod = reactive<{ kind: StatsPeriodKind; month: MonthOfYear | null; year: number | null }>({
  kind: "all", month: null, year: null,
});

const KINDS: readonly StatsPeriodKind[] = ["month", "year", "all"];
const isYear = (value: unknown): value is number => Number.isInteger(value) && Number(value) >= 1 && Number(value) <= 9999;

/** Takes the kept choice of an unloaded page; a value of another shape is left out. */
export const restoreStatsPeriod = (value: unknown): void => {
  const kept = (typeof value === "object" && value !== null ? value : {}) as { kind?: unknown; year?: unknown; month?: unknown };
  const month = (typeof kept.month === "object" && kept.month !== null ? kept.month : {}) as Partial<Record<keyof MonthOfYear, unknown>>;
  statsPeriod.kind = KINDS.find((kind) => kind === kept.kind) ?? "all";
  statsPeriod.year = isYear(kept.year) ? kept.year : null;
  statsPeriod.month = isYear(month.year) && Number.isInteger(month.month) && Number(month.month) >= 1 && Number(month.month) <= 12
    ? { year: month.year, month: Number(month.month) } : null;
};

export interface ShownPeriod { kind: StatsPeriodKind; year: number; month: number }

const two = (value: number): string => String(value).padStart(2, "0");
const four = (value: number): string => String(value).padStart(4, "0");
export const monthKey = ({ year, month }: MonthOfYear): string => `${four(year)}-${two(month)}`;
const parseMonth = (key: string): MonthOfYear => ({ year: Number(key.slice(0, 4)), month: Number(key.slice(5, 7)) });

/** Today on this computer's clock. */
export const localToday = (now = new Date()): string => `${four(now.getFullYear())}-${two(now.getMonth() + 1)}-${two(now.getDate())}`;

/** What to ask the backend for. `today` fills in the current month or year. */
export const shownPeriod = (choice: typeof statsPeriod, today: string): ShownPeriod => {
  if (choice.kind === "all") return { kind: "all", year: 0, month: 0 };
  if (choice.kind === "year") return { kind: "year", year: choice.year ?? Number(today.slice(0, 4)), month: 0 };
  return { kind: "month", ...(choice.month ?? parseMonth(today)) };
};

export const samePeriod = (a: ShownPeriod, b: ShownPeriod): boolean => a.kind === b.kind && a.year === b.year && a.month === b.month;

/** The month or year before (-1) or after (1), or null past the first month with play or past today. */
export const steppedPeriod = (shown: ShownPeriod, step: -1 | 1, firstMonth: string, today: string): ShownPeriod | null => {
  if (shown.kind === "all") return null;
  if (shown.kind === "year") {
    const year = shown.year + step;
    return year < Number(firstMonth.slice(0, 4)) || year > Number(today.slice(0, 4)) ? null : { ...shown, year };
  }
  const index = shown.year * 12 + shown.month - 1 + step;
  const next = { year: Math.floor(index / 12), month: (index % 12) + 1 };
  const key = monthKey(next);
  return key < firstMonth || key > today.slice(0, 7) ? null : { kind: "month", ...next };
};

/** Chooses a month or year; the current one is kept as "current", so it moves on with the date. */
export const chooseStatsPeriod = (period: ShownPeriod, today: string): void => {
  statsPeriod.kind = period.kind;
  if (period.kind === "month") statsPeriod.month = monthKey(period) === today.slice(0, 7) ? null : { year: period.year, month: period.month };
  if (period.kind === "year") statsPeriod.year = period.year === Number(today.slice(0, 4)) ? null : period.year;
};

// --- texts ------------------------------------------------------------------

const utcDate = (day: string): Date => new Date(`${day}T00:00:00Z`);
const inUtc = (day: string, options: Intl.DateTimeFormatOptions, locale = formatLocale()): string =>
  formatDate(utcDate(day), { ...options, timeZone: "UTC" }, locale);

/** "March 2027" for "2027-03". */
export const monthText = (key: string, locale?: string): string => inUtc(`${key}-01`, { year: "numeric", month: "long" }, locale);
/** "Thu, Mar 4, 2027". */
export const statsDayText = (day: string, locale?: string): string =>
  inUtc(day, { weekday: "short", year: "numeric", month: "short", day: "numeric" }, locale);

export const periodText = ({ kind, year, month }: ShownPeriod, locale?: string): string =>
  kind === "all" ? t("stats.period.all") : kind === "year" ? String(year) : monthText(monthKey({ year, month }), locale);

/** "2 h 10 min", "45 min", "Under 1 min", and "0 min" for no time. */
export const timeText = (seconds: number): string => {
  if (seconds <= 0) return t("stats.time.none");
  if (seconds < 60) return t("stats.time.under_minute");
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  if (!hours) return t("stats.time.minutes", { minutes });
  return minutes ? t("stats.time.hours_minutes", { hours: formatNumber(hours), minutes }) : t("stats.time.hours", { hours: formatNumber(hours) });
};

/** "80 %", never "0 %" or "100 %" for a part that is neither. */
export const shareText = (share: number): string => {
  const percent = Math.round(share * 100);
  if (share > 0 && percent === 0) return t("stats.share.below_1");
  if (share < 1 && percent === 100) return t("stats.share.above_99");
  return t("stats.share.percent", { percent });
};

/** "5 h more than in 2026", for the recap. */
export const yearBeforeText = (seconds: number, before: number | null, year: number): string => {
  if (before === null) return "";
  const difference = seconds - before;
  if (Math.abs(difference) < 60) return t("stats.recap.as_much", { year: year - 1 });
  return t(difference > 0 ? "stats.recap.more" : "stats.recap.less", { time: timeText(Math.abs(difference)), year: year - 1 });
};

/** "Mar 4, 2027 to Mar 7, 2027", or the one day. */
export const streakText = ({ start, end }: StatsStreak): string => (start === end ? dayText(start) : t("stats.date_range", { start: dayText(start), end: dayText(end) }));

// --- badges -----------------------------------------------------------------

interface BadgeText {
  name: string;
  rule: string;
  /** The unit of `value` and `levels`; "time" is in seconds and shows hours. */
  unit: "time" | "games" | "days" | "sessions" | "versions";
}

const badgeText = (id: StatsBadgeId, unit: BadgeText["unit"]): BadgeText => ({ name: t(`stats.badges.${id}.name`), rule: t(`stats.badges.${id}.rule`), unit });
export const BADGE_TEXTS: Readonly<Record<StatsBadgeId, BadgeText>> = {
  time_well_spent: badgeText("time_well_spent", "time"),
  around_the_block: badgeText("around_the_block", "games"),
  going_steady: badgeText("going_steady", "time"),
  regular: badgeText("regular", "days"),
  one_more_scene: badgeText("one_more_scene", "time"),
  night_owl: badgeText("night_owl", "sessions"),
  happy_ending: badgeText("happy_ending", "games"),
  patch_notes_fan: badgeText("patch_notes_fan", "versions"),
  old_flame: badgeText("old_flame", "games"),
  backlog_buster: badgeText("backlog_buster", "games"),
};

export interface BadgeView extends BadgeText {
  id: StatsBadgeId;
  earned: boolean;
  /** "Level 1 of 3", "Earned" or "Not earned yet". */
  state: string;
  /** "32 of 50 hours", or "" with no next goal and for a badge of one step. */
  progress: string;
  /** 0 to 1 on the way to the next goal. */
  share: number;
}

// One decimal while the goal is small, and always rounded down: 9.99 hours are not 10.
const hoursText = (seconds: number, goal: number): string => {
  const steps = goal < 10 * 3600 ? 10 : 1;
  return formatNumber(Math.floor((seconds / 3600) * steps) / steps);
};

export const badgeView = ({ id, levels, value, level }: StatsBadge): BadgeView => {
  const text = BADGE_TEXTS[id];
  const goal = levels[level];
  const single = levels.length === 1;
  const earned = level > 0;
  const view = { ...text, id, earned, state: !earned ? t("stats.badges.not_earned") : single ? t("stats.badges.earned") : t("stats.badges.level", { level, levels: levels.length }), progress: "", share: earned ? 1 : 0 };
  if (goal === undefined || goal === 1) return view;
  const time = text.unit === "time";
  const progress = tCount(`stats.badges.progress.${text.unit}` satisfies CountName, time ? goal / 3600 : goal, { done: time ? hoursText(value, goal) : formatNumber(value) });
  return { ...view, progress, share: Math.min(1, value / goal) };
};

// --- the calendar -----------------------------------------------------------

const DAY_MS = 86_400_000;
const addDays = (day: string, days: number): string => new Date(utcDate(day).getTime() + days * DAY_MS).toISOString().slice(0, 10);

/** The color step of a day: none, under 1 h, 1 to 2 h, 2 to 4 h, 4 h and more. */
export const CALENDAR_STEPS: readonly string[] = [
  t("stats.calendar.steps.none"), t("stats.calendar.steps.under_1"), t("stats.calendar.steps.1_to_2"), t("stats.calendar.steps.2_to_4"), t("stats.calendar.steps.4_or_more"),
];
export const calendarStep = (seconds: number): number => (seconds <= 0 ? 0 : seconds < 3600 ? 1 : seconds < 7200 ? 2 : seconds < 14_400 ? 3 : 4);

/** The first day of the week where the user lives: 0 is Sunday. Monday when it is not known. */
export const firstWeekday = (locale = typeof navigator === "undefined" ? "en-GB" : navigator.language): number => {
  try {
    const info = new Intl.Locale(locale) as Intl.Locale & { weekInfo?: { firstDay: number }; getWeekInfo?: () => { firstDay: number } };
    return (info.getWeekInfo?.() ?? info.weekInfo ?? { firstDay: 1 }).firstDay % 7;
  } catch {
    return 1;
  }
};

export interface CalendarDay {
  date: string;
  /** The day of the month. */
  number: number;
  seconds: number;
  step: number;
  /** After today: shown, but nothing to read there. */
  future: boolean;
}

/** Weeks of 7 places; null before the first and after the last day. */
export const calendarWeeks = (start: string, end: string, days: readonly StatsDay[], today: string, weekday: number): (CalendarDay | null)[][] => {
  const seconds = new Map(days.map((day) => [day.date, day.seconds]));
  const count = Math.round((utcDate(end).getTime() - utcDate(start).getTime()) / DAY_MS) + 1;
  const lead = (utcDate(start).getUTCDay() - weekday + 7) % 7;
  return Array.from({ length: Math.ceil((lead + count) / 7) }, (_, week) => Array.from({ length: 7 }, (_, place) => {
    const index = week * 7 + place - lead;
    if (index < 0 || index >= count) return null;
    const date = addDays(start, index);
    const played = seconds.get(date) ?? 0;
    return { date, number: Number(date.slice(8)), seconds: played, step: calendarStep(played), future: date > today };
  }));
};

/** "Mon" to "Sun", from the first day of the week on. */
export const weekdayNames = (weekday: number, locale?: string): string[] =>
  // 2023-01-01 was a Sunday.
  Array.from({ length: 7 }, (_, index) => inUtc(addDays("2023-01-01", weekday + index), { weekday: "short" }, locale));

/** The month names over the weeks: each at the week that holds its first day, or the first week. */
export const monthLabels = (weeks: readonly (readonly (CalendarDay | null)[])[], locale?: string): { week: number; text: string }[] => {
  const labels: { week: number; text: string }[] = [];
  weeks.forEach((week, index) => {
    const day = index === 0 ? week.find((item) => item) : week.find((item) => item?.number === 1);
    if (!day) return;
    // A name needs three weeks of room; the next full month is the better one to show.
    if (index - (labels.at(-1)?.week ?? -9) < 3) labels.pop();
    labels.push({ week: index, text: inUtc(day.date, { month: "short" }, locale) });
  });
  return labels;
};

export type CalendarLayout = "month" | "strip";
const DAY_STEPS: Record<CalendarLayout, Record<string, number>> = {
  // A month has its weeks as rows, the strip has them as columns.
  month: { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 },
  strip: { ArrowLeft: -7, ArrowRight: 7, ArrowUp: -1, ArrowDown: 1 },
};

/** The day that an arrow, Home or End key goes to; null when the key does not move there. */
export const calendarTarget = (key: string, date: string, start: string, end: string, layout: CalendarLayout): string | null => {
  if (key === "Home") return start;
  if (key === "End") return end;
  const step = DAY_STEPS[layout][key];
  if (step === undefined) return null;
  const target = addDays(date, step);
  return target < start || target > end ? null : target;
};

/** The time of each month with play, the newest first. */
export const monthTotals = (days: readonly StatsDay[]): StatsMonth[] => {
  const months = new Map<string, number>();
  for (const { date, seconds } of days) months.set(date.slice(0, 7), (months.get(date.slice(0, 7)) ?? 0) + seconds);
  return [...months].map(([month, seconds]) => ({ month, seconds })).sort((a, b) => (a.month < b.month ? 1 : -1));
};
