// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
  BADGE_TEXTS, badgeView, calendarStep, calendarTarget, calendarWeeks, chooseStatsPeriod, firstWeekday, localToday, monthLabels, monthText, monthTotals,
  periodText, restoreStatsPeriod, shareText, shownPeriod, statsDayText, statsPeriod, steppedPeriod, timeText, weekdayNames, yearBeforeText, type ShownPeriod,
} from "./playStats.ts";
import type { StatsBadge } from "../services/api.ts";

const HOUR = 3600;
const TODAY = "2028-05-20";
const FIRST = "2026-03";
const month = (year: number, value: number): ShownPeriod => ({ kind: "month", year, month: value });
const year = (value: number): ShownPeriod => ({ kind: "year", year: value, month: 0 });
const reset = () => restoreStatsPeriod(null);

test("the page starts with All time, and Month and Year with the current one", () => {
  reset();
  assert.deepEqual(shownPeriod(statsPeriod, TODAY), { kind: "all", year: 0, month: 0 });
  statsPeriod.kind = "month";
  assert.deepEqual(shownPeriod(statsPeriod, TODAY), month(2028, 5));
  statsPeriod.kind = "year";
  assert.deepEqual(shownPeriod(statsPeriod, TODAY), year(2028));
});

test("a period goes back to the first month with play and forward to today", () => {
  const back = steppedPeriod(year(2028), -1, FIRST, TODAY);
  assert.deepEqual(back, year(2027));
  assert.deepEqual(steppedPeriod(year(2027), -1, FIRST, TODAY), year(2026));
  assert.equal(steppedPeriod(year(2026), -1, FIRST, TODAY), null);
  assert.equal(steppedPeriod(year(2028), 1, FIRST, TODAY), null);
  assert.deepEqual(steppedPeriod(month(2027, 1), -1, FIRST, TODAY), month(2026, 12));
  assert.deepEqual(steppedPeriod(month(2026, 12), 1, FIRST, TODAY), month(2027, 1));
  assert.equal(steppedPeriod(month(2026, 3), -1, FIRST, TODAY), null);
  assert.equal(steppedPeriod(month(2028, 5), 1, FIRST, TODAY), null);
  assert.equal(steppedPeriod({ kind: "all", year: 0, month: 0 }, 1, FIRST, TODAY), null);
});

test("the current period moves on with the date, an older one stays", () => {
  reset();
  chooseStatsPeriod(month(2028, 5), TODAY);
  assert.deepEqual(shownPeriod(statsPeriod, "2028-06-01"), month(2028, 6));
  chooseStatsPeriod(month(2028, 4), TODAY);
  assert.deepEqual(shownPeriod(statsPeriod, "2028-06-01"), month(2028, 4));
  chooseStatsPeriod(year(2027), TODAY);
  assert.deepEqual(shownPeriod(statsPeriod, TODAY), year(2027));
  // Month kept its own choice.
  statsPeriod.kind = "month";
  assert.deepEqual(shownPeriod(statsPeriod, TODAY), month(2028, 4));
});

test("only a valid kept period comes back", () => {
  restoreStatsPeriod(JSON.parse(JSON.stringify({ kind: "year", year: 2027, month: { year: 2026, month: 12 } })));
  assert.deepEqual({ ...statsPeriod, month: { ...statsPeriod.month } }, { kind: "year", year: 2027, month: { year: 2026, month: 12 } });
  for (const value of [undefined, 5, [], { kind: "week", year: "2027", month: 3 }, { kind: "all", year: 0, month: { year: 2027, month: 13 } }]) {
    restoreStatsPeriod(value);
    assert.deepEqual({ ...statsPeriod }, { kind: "all", year: null, month: null });
  }
});

test("today is the day on this computer's clock", () => {
  assert.equal(localToday(new Date(2028, 0, 2, 0, 5)), "2028-01-02");
  assert.equal(localToday(new Date(2028, 11, 31, 23, 55)), "2028-12-31");
});

test("times and shares", () => {
  const cases: [number, string][] = [[0, "0 min"], [40, "Under 1 min"], [60, "1 min"], [2 * HOUR + 600, "2 h 10 min"], [HOUR, "1 h"], [HOUR - 1, "59 min"]];
  for (const [seconds, text] of cases) assert.equal(timeText(seconds), text);
  assert.deepEqual([0, 0.004, 0.755, 0.999, 1].map(shareText), ["0 %", "under 1 %", "76 %", "over 99 %", "100 %"]);
  assert.equal(yearBeforeText(30 * HOUR, 25 * HOUR, 2027), "5 h more than in 2026");
  assert.equal(yearBeforeText(HOUR, 3 * HOUR, 2027), "2 h less than in 2026");
  assert.equal(yearBeforeText(HOUR, HOUR + 5, 2027), "As much as in 2026");
  assert.equal(yearBeforeText(HOUR, null, 2027), "");
});

test("days keep their date in every time zone", () => {
  assert.equal(statsDayText("2027-03-04", "en-US"), "Thu, Mar 4, 2027");
  assert.equal(monthText("2027-03", "en-US"), "March 2027");
  assert.equal(periodText(month(2027, 3), "en-US"), "March 2027");
  assert.equal(periodText(year(2027)), "2027");
  assert.equal(periodText({ kind: "all", year: 0, month: 0 }), "All time");
});

const badge = (id: StatsBadge["id"], levels: number[], value: number): StatsBadge => ({ id, levels, value, level: levels.filter((level) => value >= level).length });

test("a badge shows its level and the way to the next one", () => {
  const hours = [10 * HOUR, 50 * HOUR, 200 * HOUR];
  const between = badgeView(badge("time_well_spent", hours, 32 * HOUR));
  assert.deepEqual([between.earned, between.state, between.progress, between.share], [true, "Level 1 of 3", "32 of 50 hours", 0.64]);
  const highest = badgeView(badge("time_well_spent", hours, 240 * HOUR));
  assert.deepEqual([highest.state, highest.progress, highest.share], ["Level 3 of 3", "", 1]);
  const none = badgeView(badge("around_the_block", [5, 15, 40], 3));
  assert.deepEqual([none.earned, none.state, none.progress], [false, "Not earned yet", "3 of 5 games"]);
  assert.equal(badgeView(badge("around_the_block", [5, 15, 40], 16)).progress, "16 of 40 games");
  // Never rounded up to a goal that is not reached.
  assert.equal(badgeView(badge("time_well_spent", hours, 10 * HOUR - 1)).progress, "9 of 10 hours");
  assert.match(badgeView(badge("one_more_scene", [2 * HOUR, 4 * HOUR], 2 * HOUR - 1)).progress, /^1[.,]9 of 2 hours$/);
});

test("a badge with one step", () => {
  assert.deepEqual(Object.values(badgeView(badge("night_owl", [10], 6))).slice(-3), ["Not earned yet", "6 of 10 sessions", 0.6]);
  assert.deepEqual(Object.values(badgeView(badge("night_owl", [10], 12))).slice(-3), ["Earned", "", 1]);
  assert.deepEqual(Object.values(badgeView(badge("old_flame", [1], 0))).slice(-3), ["Not earned yet", "", 0]);
  assert.deepEqual(Object.values(badgeView(badge("old_flame", [1], 2))).slice(-3), ["Earned", "", 1]);
});

test("every badge of the backend has a name and a rule with its levels", () => {
  const source = readFileSync(new URL("../../../core/play_stats.py", import.meta.url), "utf8");
  const rules = source.slice(source.indexOf("def _badges("), source.indexOf("# ── The parts of an answer"));
  const levels = new Map([...rules.matchAll(/\(\s*"([a-z_]+)",\s*(?:_hours)?\(([\d, ]+)\)/g)].map((match) => [match[1]!, match[2]!.split(",").map((item) => item.trim()).filter(Boolean)]));
  assert.deepEqual([...levels.keys()].sort(), Object.keys(BADGE_TEXTS).sort());
  assert.equal(levels.size, 10);
  for (const [id, text] of Object.entries(BADGE_TEXTS)) {
    assert.ok(text.name && text.rule.endsWith("."), id);
    for (const level of levels.get(id)!) if (level !== "1" || id === "happy_ending") assert.match(text.rule, new RegExp(`\\b${level}\\b`), id);
  }
});

test("calendar steps", () => {
  assert.deepEqual([0, 1, 3599, 3600, 7199, 7200, 14_399, 14_400].map(calendarStep), [0, 1, 1, 2, 2, 3, 3, 4]);
});

test("weeks of years that start on each weekday, and of leap years", () => {
  const seen = new Set<number>();
  for (let value = 2020; value < 2048; value++) {
    const start = `${value}-01-01`;
    const count = new Date(Date.UTC(value, 1, 29)).getUTCMonth() === 1 ? 366 : 365;
    for (const weekday of [0, 1, 6]) {
      const weeks = calendarWeeks(start, `${value}-12-31`, [], "2100-01-01", weekday);
      const days = weeks.flat().filter((day) => day !== null);
      assert.equal(days.length, count);
      assert.equal(days[0]!.date, start);
      assert.equal(days.at(-1)!.date, `${value}-12-31`);
      assert.ok(weeks.every((week) => week.length === 7));
      // Each place of a week is one weekday.
      weeks.forEach((week) => week.forEach((day, place) => {
        if (day) assert.equal(new Date(`${day.date}T00:00:00Z`).getUTCDay(), (weekday + place) % 7);
      }));
    }
    seen.add(new Date(`${start}T00:00:00Z`).getUTCDay());
  }
  assert.equal(seen.size, 7);
});

test("a calendar day knows its time and whether it is still to come", () => {
  const weeks = calendarWeeks("2028-02-01", "2028-02-29", [{ date: "2028-02-29", seconds: 2 * HOUR }], "2028-02-28", 1);
  const days = weeks.flat().filter((day) => day !== null);
  assert.equal(days.length, 29);
  assert.deepEqual(days.at(-1), { date: "2028-02-29", number: 29, seconds: 2 * HOUR, step: 3, future: true });
  assert.equal(days.at(-2)!.future, false);
});

test("the first weekday follows the region", () => {
  assert.equal(firstWeekday("en-US"), 0);
  assert.equal(firstWeekday("de-DE"), 1);
  assert.equal(firstWeekday("not a locale"), 1);
  assert.deepEqual(weekdayNames(1, "en-US"), ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]);
  assert.equal(weekdayNames(0, "en-US")[0], "Sun");
});

test("month names keep room for each other", () => {
  const labels = monthLabels(calendarWeeks("2027-05-21", "2028-05-20", [], TODAY, 1), "en-US");
  labels.slice(1).forEach((label, index) => assert.ok(label.week - labels[index]!.week >= 3));
  // The rest of May gives way to June.
  assert.equal(labels[0]!.text, "Jun");
  assert.equal(monthLabels(calendarWeeks("2027-01-01", "2027-12-31", [], TODAY, 1), "en-US").length, 12);
});

test("keys move by day and week, and stop at the ends", () => {
  const go = (key: string, layout: "month" | "strip", date = "2027-03-10") => calendarTarget(key, date, "2027-03-01", "2027-03-31", layout);
  assert.deepEqual(["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].map((key) => go(key, "month")), ["2027-03-09", "2027-03-11", "2027-03-03", "2027-03-17"]);
  assert.deepEqual(["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].map((key) => go(key, "strip")), ["2027-03-03", "2027-03-17", "2027-03-09", "2027-03-11"]);
  assert.deepEqual([go("Home", "strip"), go("End", "strip"), go("a", "strip")], ["2027-03-01", "2027-03-31", null]);
  assert.equal(go("ArrowUp", "strip", "2027-03-01"), null);
  assert.equal(go("ArrowDown", "month", "2027-03-28"), null);
});

test("the list gives the time of each month, the newest first", () => {
  assert.deepEqual(monthTotals([{ date: "2027-01-31", seconds: 5 }, { date: "2027-02-01", seconds: 7 }, { date: "2027-01-01", seconds: 1 }]), [
    { month: "2027-02", seconds: 7 }, { month: "2027-01", seconds: 6 },
  ]);
});
