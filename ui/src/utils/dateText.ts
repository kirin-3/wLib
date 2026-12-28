// SPDX-License-Identifier: GPL-3.0-or-later
// The one date format of the game details view: "Mar 4, 2026" and
// "Mar 4, 2026, 6:05 PM", in the user's own language and order.
import { formatDate, formatLocale } from "../i18n/index.ts";

const parse = (value: string | null | undefined): { raw: string; date: Date | null } => {
  const raw = (value ?? "").trim();
  // A date without a time is a calendar day. `new Date("2026-03-04")` reads it
  // as midnight UTC, which is the day before in the Americas.
  const day = /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw);
  if (day) {
    const [year, month, date] = [Number(day[1]), Number(day[2]) - 1, Number(day[3])];
    const local = new Date(year, month, date);
    return { raw, date: local.getMonth() === month && local.getDate() === date ? local : null };
  }
  // "2026" and "2026-03" are not a day either: they stay as written.
  if (/^\d{4}(-\d{2})?$/.test(raw)) return { raw, date: null };
  const time = Date.parse(raw);
  return { raw, date: Number.isNaN(time) ? null : new Date(time) };
};

/** "Mar 4, 2026". A value that is no date stays as it is; no value gives "". */
export const dayText = (value: string | null | undefined, locale = formatLocale()): string => {
  const { raw, date } = parse(value);
  return date ? formatDate(date, { year: "numeric", month: "short", day: "numeric" }, locale) : raw;
};

/** "Mar 4, 2026, 6:05 PM"; with `seconds` for times that can be close together. */
export const dayTimeText = (
  value: string | null | undefined,
  options: { seconds?: boolean; locale?: string } = {},
): string => {
  const { raw, date } = parse(value);
  if (!date) return raw;
  return date.toLocaleString(options.locale, {
    year: "numeric", month: "short", day: "numeric",
    hour: "numeric", minute: "2-digit", ...(options.seconds ? { second: "2-digit" } : {}),
  });
};
