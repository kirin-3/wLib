// SPDX-License-Identifier: GPL-3.0-or-later
// The numbers of the Stats page, asked for when the user clicks it: the old
// page still fades out then, so the wait for the answer overlaps the fade.
import { api, onWebviewReady } from "../services/api";
import { localToday, samePeriod, shownPeriod, statsPeriod, type ShownPeriod } from "../utils/playStats";

type Answer = ReturnType<typeof api.getPlayStats>;

/** An answer that the page did not take in this time is too old to show. */
const AHEAD_MS = 2000;
let ahead: { period: ShownPeriod; at: number; answer: Answer } | null = null;
const drop = () => { ahead = null; };

const ask = ({ kind, year, month }: ShownPeriod): Answer => api.getPlayStats(kind, year, month);

export const askStatsAhead = (): void => {
  onWebviewReady(() => {
    const period = shownPeriod(statsPeriod, localToday());
    const answer = ask(period);
    answer.catch(() => {}); // The page that takes it shows the reason.
    ahead = { period, at: performance.now(), answer };
  });
};

/** The answer that is on its way for this period, once; else a new one. */
export const readStats = (period: ShownPeriod): Answer => {
  const early = ahead;
  ahead = null;
  return early && samePeriod(early.period, period) && performance.now() - early.at < AHEAD_MS ? early.answer : ask(period);
};

if (typeof window !== "undefined") {
  // The numbers can have changed since.
  window.addEventListener("wlib-refresh-library", drop);
  window.addEventListener("wlib-playtime-tick", drop);
}
