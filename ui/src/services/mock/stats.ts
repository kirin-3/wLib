// SPDX-License-Identifier: GPL-3.0-or-later
// Browser-preview mock of the Stats page (core/play_stats.py). It makes a play
// history of two years up to today for the games in "wlib-mock-games" and for
// some removed games, the same on each load. Sessions stay within one day.
//   "wlib-mock-stats": "" the full history, "few" four games and seven sessions,
//     "empty" no play at all.
//   "wlib-mock-stats-fail": "read", "forget" or both make these calls fail.
//   "wlib-mock-stats-delay": {"year": 500} answers for that period later (ms).
//   "wlib-mock-stats-forgotten": the forgotten games (written by the mock).
import { readMockGames } from "./games";
import { readMockSettings } from "./settings";
import type { GameRecord, PlayStats, StatsBadge, StatsBadgeId, StatsGameRef, StatsPeriodKind, StatsStreak, StatsTag } from "../api";
import { gameTags } from "../../utils/libraryGames";
import { gameOwnership } from "../../utils/ownership";
import { normalizePlayStatus } from "../../utils/playStatus";

const statusOf = (record: GameRecord): string => normalizePlayStatus(record.play_status, record.status);

const HOUR = 3600;
const DAY_MS = 86_400_000;
const MIN_PLAY = 300;

interface MockGame extends StatsGameRef {
  uid: string;
  tags: string[];
  completed: boolean;
  completedAt: string;
  removedAt: string;
  undated: number;
  record: GameRecord | null;
}
interface Play { game: MockGame; day: string; seconds: number }

const mode = (): string => localStorage.getItem("wlib-mock-stats") || "";
const forgotten = (): string[] => JSON.parse(localStorage.getItem("wlib-mock-stats-forgotten") || "[]") as string[];
const dayText = (time: number): string => new Date(time).toISOString().slice(0, 10);
const todayTime = (): number => {
  const now = new Date();
  return Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
};

const REMOVED: [string, string][] = [
  ["The Long Summer at Grandmother's House and Other Stories", "sandbox, romance, 3dcg"],
  ["Neon Harbor", "sandbox, management, 2dcg"],
  ["Old Prototype", ""],
];

export const mockRemovedGames = (): MockGame[] => {
  if (mode()) return [];
  const gone = new Set(forgotten());
  return REMOVED.map(([title, tags], index): MockGame => ({
    game_id: null, title, removed: true, uid: String(index + 1).repeat(32), tags: gameTags({ tags }), completed: index === 0, completedAt: "",
    removedAt: `${dayText(todayTime() - (index + 1) * 30 * DAY_MS)}T18:00:00+00:00`, undated: 0, record: null,
  })).filter((game) => !gone.has(game.uid));
};

const libraryGames = (): MockGame[] => readMockGames().map((record): MockGame => ({
  game_id: record.id, title: record.title, removed: false, uid: "", tags: gameTags(record),
  completed: statusOf(record) === "Completed" || Boolean(record.completed_at), completedAt: (record.completed_at ?? "").slice(0, 10),
  removedAt: "", undated: 0, record,
}));

/** Small numbers that look random and are the same on each load. */
const randomNumbers = (seed: number) => () => {
  seed = (seed * 48_271) % 2_147_483_647;
  return seed / 2_147_483_647;
};

const history = (games: MockGame[]): Play[] => {
  const today = todayTime();
  if (mode() === "empty" || !games.length) return [];
  if (mode() === "few") {
    return [0, 1, 1, 5, 9, 40, 41].map((back, index) => ({ game: games[index % Math.min(4, games.length)]!, day: dayText(today - back * DAY_MS), seconds: (index + 1) * 900 }));
  }
  const random = randomNumbers(7);
  const plays: Play[] = [];
  // Forgetting one game must not move the play of the others.
  const slots = [...games.filter((game) => game.game_id !== null), ...REMOVED.map((_, index) => games.find((game) => game.uid.startsWith(String(index + 1))) ?? null)];
  for (let back = 760; back >= 0; back--) {
    if (random() > 0.45) continue;
    const slot = Math.floor(random() ** 1.6 * slots.length);
    const seconds = Math.round(random() ** 2 * 5.5 * HOUR) + 60;
    const game = slots[slot];
    if (game) plays.push({ game, day: dayText(today - back * DAY_MS), seconds });
  }
  const imported = games.find((game) => game.game_id !== null);
  if (imported) imported.undated = 40 * HOUR;
  return plays;
};

const sum = (values: number[]): number => values.reduce((total, value) => total + value, 0);
const best = <T>(items: T[], value: (item: T) => number): T | null =>
  items.reduce<T | null>((top, item) => (top === null || value(item) > value(top) ? item : top), null);
const reference = ({ game_id, title, removed }: MockGame): StatsGameRef => ({ game_id, title, removed });

const byDay = (plays: Play[]): Map<string, number> => {
  const days = new Map<string, number>();
  for (const play of plays) days.set(play.day, (days.get(play.day) ?? 0) + play.seconds);
  return days;
};
const streaks = (days: Map<string, number>): StatsStreak[] => {
  const found: StatsStreak[] = [];
  for (const day of [...days].filter(([, seconds]) => seconds >= MIN_PLAY).map(([name]) => name).sort()) {
    const last = found.at(-1);
    if (last && Date.parse(day) - Date.parse(last.end) === DAY_MS) { last.days++; last.end = day; }
    else found.push({ days: 1, start: day, end: day });
  }
  return found;
};
const busiest = (days: Map<string, number>) => {
  const months = new Map<string, number>();
  for (const [day, seconds] of days) months.set(day.slice(0, 7), (months.get(day.slice(0, 7)) ?? 0) + seconds);
  const top = best([...months], ([, seconds]) => seconds);
  return top ? { month: top[0], seconds: top[1] } : null;
};

const badges = (games: MockGame[], plays: Play[], total: (game: MockGame) => number): StatsBadge[] => {
  const hours = (...values: number[]) => values.map((value) => value * HOUR);
  const rows: [StatsBadgeId, number[], number][] = [
    ["time_well_spent", hours(10, 50, 200), sum(games.map(total))],
    ["around_the_block", [5, 15, 40], games.filter((game) => total(game) >= MIN_PLAY).length],
    ["going_steady", hours(5, 15, 40), Math.max(0, ...games.map(total))],
    ["regular", [3, 7, 30], Math.max(0, ...streaks(byDay(plays)).map((streak) => streak.days))],
    ["one_more_scene", hours(2, 4, 8), Math.max(0, ...plays.map((play) => play.seconds))],
    ["night_owl", [10], Math.min(6, plays.length)],
    ["happy_ending", [1, 10, 25], games.filter((game) => game.completed).length],
    ["patch_notes_fan", [3, 5, 10], plays.length ? 2 : 0],
    ["old_flame", [1], plays.length > 50 ? 1 : 0],
    ["backlog_buster", [1], 0],
  ];
  return rows.map(([id, levels, value]) => ({ id, levels, value, level: levels.filter((level) => value >= level).length }));
};

const tagStats = (games: MockGame[], seconds: (game: MockGame) => number, playtime: number): PlayStats["tags"] => {
  const tagged = games.filter((game) => game.tags.length);
  const played = tagged.filter((game) => seconds(game) >= MIN_PLAY);
  const taggedSeconds = sum(tagged.map(seconds));
  const names = [...new Set(tagged.flatMap((game) => game.tags))];
  const rows = names.map((name) => {
    const having = tagged.filter((game) => game.tags.includes(name));
    return {
      name, seconds: sum(having.map(seconds)), share: 0, library_share: having.length / tagged.length,
      played_games: having.filter((game) => played.includes(game)).length, in_library: having.some((game) => game.game_id !== null),
    } satisfies StatsTag;
  });
  const missing = Math.max(0, 5 - played.length);
  return {
    top: rows.filter((tag) => tag.seconds).map((tag) => ({ ...tag, share: tag.seconds / playtime })).sort((a, b) => b.seconds - a.seconds).slice(0, 10),
    standout: missing ? [] : rows.map((tag) => ({ ...tag, share: tag.seconds / taggedSeconds }))
      .filter((tag) => tag.played_games >= 3 && tag.share - tag.library_share >= 0.1)
      .sort((a, b) => b.share - b.library_share - (a.share - a.library_share)).slice(0, 8),
    games_missing: missing,
  };
};

const stats = (kind: StatsPeriodKind, year: number, month: number): PlayStats => {
  const games = [...libraryGames(), ...mockRemovedGames()];
  const plays = history(games);
  const today = dayText(todayTime());
  const prefix = kind === "all" ? "" : kind === "year" ? String(year) : `${year}-${String(month).padStart(2, "0")}`;
  const inPeriod = (day: string) => day.startsWith(prefix);
  const shown = plays.filter((play) => inPeriod(play.day));
  const secondsOf = (list: Play[]) => (game: MockGame) => sum(list.filter((play) => play.game === game).map((play) => play.seconds));
  const total = (game: MockGame) => secondsOf(plays)(game) + game.undated;
  const seconds = kind === "all" ? total : secondsOf(shown);
  const undated = kind === "all" ? sum(games.map((game) => game.undated)) : 0;
  const playtime = sum(games.map(seconds));
  const days = byDay(shown);
  const ranked = games.filter((game) => seconds(game) >= MIN_PLAY).map((game) => ({ ...reference(game), seconds: seconds(game) })).sort((a, b) => b.seconds - a.seconds);
  const completed = games.filter((game) => (kind === "all" ? game.completed : game.completedAt !== "" && inPeriod(game.completedAt)));
  const tags = tagStats(games, seconds, playtime);
  const allStreaks = streaks(days);
  const longest = best(allStreaks, (streak) => streak.days);
  const last = allStreaks.at(-1);
  const longestPlay = best(shown.filter((play) => play.seconds >= MIN_PLAY), (play) => play.seconds);
  const bestDay = best([...days], ([, value]) => value);

  const end = kind === "all" ? today : kind === "year" ? `${prefix}-12-31` : dayText(Date.UTC(year, month, 0));
  const lastYear = new Date(todayTime());
  lastYear.setUTCFullYear(lastYear.getUTCFullYear() - 1);
  const start = kind === "all" ? dayText(lastYear.getTime() + DAY_MS) : kind === "year" ? `${prefix}-01-01` : `${prefix}-01`;
  const library = games.flatMap((game) => (game.record ? [{ game, record: game.record }] : []));
  const statuses = new Map<string, number>();
  for (const { record } of library) statuses.set(statusOf(record), (statuses.get(statusOf(record)) ?? 0) + 1);
  const before = sum(plays.filter((play) => play.day.startsWith(String(year - 1))).map((play) => play.seconds));
  return {
    success: true,
    period: { kind, year, month },
    today,
    first_month: (plays.map((play) => play.day).sort()[0] ?? today).slice(0, 7),
    played_ever: plays.length > 0,
    totals: {
      seconds: playtime, sessions: shown.filter((play) => play.seconds >= MIN_PLAY).length, games: ranked.length,
      completed: completed.length, undated_seconds: undated,
    },
    calendar: { start, end, days: [...byDay(plays)].filter(([day]) => day >= start && day <= end).map(([date, value]) => ({ date, seconds: value })) },
    games: ranked.slice(0, 10),
    tags,
    records: {
      longest_session: longestPlay ? { ...reference(longestPlay.game), seconds: longestPlay.seconds, date: longestPlay.day } : null,
      longest_streak: longest,
      best_day: bestDay && bestDay[1] >= MIN_PLAY ? { date: bestDay[0], seconds: bestDay[1] } : null,
      busiest_month: kind === "month" ? null : busiest(days),
      current_streak: kind !== "all" ? null : last && Date.parse(today) - Date.parse(last.end) <= DAY_MS ? last.days : 0,
    },
    recap: kind !== "year" ? null : {
      finished: String(year) < today.slice(0, 4),
      seconds: playtime, seconds_before: before || null, top_games: ranked.slice(0, 5), tags: tags.standout,
      first_played: games.filter((game) => !game.undated && seconds(game) >= MIN_PLAY && !plays.some((play) => play.game === game && play.day < start)).map(reference),
      completed: completed.map(reference), longest_streak: longest, busiest_month: busiest(days),
    },
    library: {
      games: library.length,
      installed: library.filter(({ record }) => record.exe_path.trim()).length,
      wishlisted: library.filter(({ record }) => gameOwnership(record) === "wishlist").length,
      never_played: library.filter(({ game }) => total(game) < MIN_PLAY).length,
      statuses: [...statuses].map(([status, count]) => ({ status, games: count })).sort((a, b) => b.games - a.games),
    },
    badges: badges(games, plays, total),
    removed: games.filter((game) => game.game_id === null).map((game) => ({ uid: game.uid, title: game.title, seconds: total(game), removed_at: game.removedAt })),
  };
};

export const mockPlayStats = async (method: string, args: unknown[]): Promise<unknown> => {
  const failing = localStorage.getItem("wlib-mock-stats-fail") || "";
  if (method === "get_play_stats") {
    const kind = args[0] as StatsPeriodKind;
    const delay = (JSON.parse(localStorage.getItem("wlib-mock-stats-delay") || "{}") as Partial<Record<StatsPeriodKind, number>>)[kind] ?? 0;
    if (delay) await new Promise((resolve) => setTimeout(resolve, delay));
    if (!readMockSettings().stats_enabled) return { success: false, mock: true, error: "Stats is turned off", error_code: "stats_off" };
    if (failing.includes("read")) return { success: false, mock: true, error: "The play history could not be read: disk I/O error", error_code: "read_failed" };
    return stats(kind, Number(args[1]), Number(args[2]));
  }
  if (failing.includes("forget")) return { success: false, mock: true, error: "The history could not be deleted: database is locked", error_code: "write_failed" };
  const kept = mockRemovedGames().map((game) => game.uid);
  const wanted = method === "forget_removed_game" ? kept.filter((uid) => uid === args[0]) : kept;
  if (method === "forget_removed_game" && !wanted.length) return { success: false, mock: true, error: "This history is already gone", error_code: "not_found" };
  localStorage.setItem("wlib-mock-stats-forgotten", JSON.stringify([...forgotten(), ...wanted]));
  return { success: true, mock: true, forgotten: wanted.length };
};
