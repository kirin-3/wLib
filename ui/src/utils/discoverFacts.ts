// SPDX-License-Identifier: GPL-3.0-or-later
// The short facts that Discover shows at a glance: the date on each card (so
// the sort order is clear) and the fact line under the preview's title.
import { t, tCountPlain } from "../i18n/index.ts";
import type { DiscoverCard, DiscoverGameDetails, DiscoverSort } from "../services/api";
import { DISCOVER_STATUS_LABELS, discoverDate } from "./discoverActions.ts";
import { engineLabel } from "./engines.ts";

const DAY_MS = 86_400_000;

/** "3d ago" on the card, "3d" on a narrow one, and "3 days ago" for screen readers. */
export interface DiscoverAge {
  /** "3d" */
  value: string;
  /** "3d ago" */
  long: string;
  spoken: string;
}

const age = (unit: "days" | "weeks" | "months" | "years", count: number): DiscoverAge => ({
  value: t(`discover.age.short.${unit}`, { number: count }),
  long: t(`discover.age.long.${unit}`, { number: count }),
  spoken: tCountPlain(`discover.age.spoken.${unit}`, count),
});

/**
 * A short age: days up to two weeks, then weeks up to eight, then months up
 * to eleven, then years. Less than one day is "today".
 */
export const discoverAge = (days: number): DiscoverAge => {
  const whole = Math.max(0, Math.floor(days));
  const today = t("discover.age.today");
  if (whole < 1) return { value: today, long: today, spoken: today };
  if (whole < 14) return age("days", whole);
  if (whole < 61) {
    const weeks = Math.floor(whole / 7);
    return age("weeks", weeks);
  }
  if (whole < 365) {
    const months = Math.min(11, Math.max(2, Math.floor(whole / 30.44)));
    return age("months", months);
  }
  const years = Math.max(1, Math.floor(whole / 365));
  return age("years", years);
};

/** The date a card shows and the words for it. */
export interface DiscoverCardDate {
  kind: "updated" | "released" | "added";
  /** "3d" and "3d ago"; a future release date shows as the date itself. */
  value: string;
  long: string;
  /** For the card's accessible name: "Updated 3 days ago". */
  spoken: string;
  /** For the hover title: "Last update 2026-09-21". */
  full: string;
}

/** Unix milliseconds for a `YYYY-MM-DD` date; null when it is not one. */
const isoDateMs = (value: string): number | null => {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value.trim());
  if (!match) return null;
  const ms = Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  return Number.isFinite(ms) ? ms : null;
};

/**
 * The date on a Discover card. Under "Latest release" it is the release date,
 * and under "Recently added" the time the catalog first saw the game;
 * under every other sort it is the last update, the fact that tells if an
 * unfinished game is still worked on. Null when that date is unknown.
 */
export const discoverCardDate = (
  card: Pick<DiscoverCard, "updated_ts" | "released_at" | "added_at">,
  sort: DiscoverSort,
  nowMs = Date.now(),
): DiscoverCardDate | null => {
  if (sort === "released") {
    const released = isoDateMs(card.released_at);
    if (released === null) return null;
    const date = card.released_at.trim();
    // A release date that has not come yet: the date, not an age.
    if (released - nowMs >= DAY_MS) {
      const text = t("discover.date.release_date", { date });
      return { kind: "released", value: date, long: date, spoken: text, full: text };
    }
    const age = discoverAge((nowMs - released) / DAY_MS);
    return { kind: "released", value: age.value, long: age.long, spoken: t("discover.date.released", { date: age.spoken }), full: t("discover.date.released", { date }) };
  }
  if (sort === "added") {
    const added = Date.parse(card.added_at);
    if (Number.isNaN(added)) return null;
    const age = discoverAge((nowMs - added) / DAY_MS);
    return { kind: "added", value: age.value, long: age.long, spoken: t("discover.date.added", { date: age.spoken }), full: t("discover.date.added_to_catalog", { date: discoverDate(added / 1000) }) };
  }
  if (!(card.updated_ts > 0)) return null;
  const age = discoverAge((nowMs - card.updated_ts * 1000) / DAY_MS);
  return { kind: "updated", value: age.value, long: age.long, spoken: t("discover.date.updated", { date: age.spoken }), full: t("discover.date.last_update", { date: discoverDate(card.updated_ts) }) };
};

/** One part of the preview's fact line. */
export interface DiscoverFact {
  kind: "status" | "version" | "updated" | "engine";
  text: string;
}

/**
 * The line under the preview's title: "Ongoing · v0.8.1 · Updated 2026-07-30 ·
 * Ren'Py". The version is left out when the installed version line already
 * shows the newest version (`versionShown`), so it is not there twice.
 */
export const discoverFactLine = (
  game: Pick<DiscoverGameDetails, "status" | "version" | "updated_ts" | "engine">,
  versionShown: boolean,
): DiscoverFact[] => {
  const facts: DiscoverFact[] = [];
  const status = game.status ? DISCOVER_STATUS_LABELS[game.status] ?? "" : "";
  if (status) facts.push({ kind: "status", text: status });
  const version = game.version.trim();
  if (version && !versionShown) facts.push({ kind: "version", text: version });
  const updated = discoverDate(game.updated_ts);
  if (updated) facts.push({ kind: "updated", text: t("discover.date.updated", { date: updated }) });
  const engine = game.engine.trim();
  if (engine) facts.push({ kind: "engine", text: engineLabel(engine) });
  return facts;
};
