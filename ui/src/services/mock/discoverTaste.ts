// SPDX-License-Identifier: GPL-3.0-or-later
// Browser-preview mock of the "For you" sort of Discover and its taste
// (get_discover_taste, set_discover_taste, reset_discover_taste,
// restore_discover_taste, and the order and reasons for search_discover).
//
// The taste is made up, not worked out from the mock library. The choices are
// kept in localStorage "wlib-mock-discover-taste". "wlib-mock-discover-taste-fail"
// set to "write" makes each change fail, and "read" makes reading them fail.
// "wlib-mock-discover-taste-few" set to "1" is a library with too little data.
import type { DiscoverCard, DiscoverReason, DiscoverTasteChoices, DiscoverTasteTag } from "../api";

const KEY = "wlib-mock-discover-taste";
const TAGS_MAX = 200;
const STRENGTHS: Record<string, number> = {
  "turn based combat": 1, rpg: 0.86, management: 0.71, "pixel art": 0.55, fantasy: 0.42, adventure: 0.33,
  "monster girl": 0.27, sandbox: 0.2, humor: 0.14, "male protagonist": 0.06,
};
const LIKED = "Summertime Saga";
const PLAYED = "Being a DIK: The Complete First Season with a Very Long Title";
const DEVELOPER = { name: "Studio C", title: "Eternum" };

interface TasteEntry extends DiscoverCard {
  tags: string[];
}
interface Ranking {
  token: string;
  enough: boolean;
  places: Map<string, number>;
  reasons: Map<string, DiscoverReason>;
}

const tagKey = (name: string): string => name.toLowerCase().replace(/[^a-z0-9]/g, "");
const has = (names: readonly string[], tag: string): boolean => names.some((name) => tagKey(name) === tagKey(tag));
const stored = (key: string): string | null => {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
};
const read = (): DiscoverTasteChoices => {
  const value = JSON.parse(stored(KEY) || "null") as Partial<DiscoverTasteChoices> | null;
  return { boost: value?.boost ?? [], ignore: value?.ignore ?? [] };
};
const store = (taste: DiscoverTasteChoices): DiscoverTasteChoices => {
  localStorage.setItem(KEY, JSON.stringify(taste));
  return taste;
};
const fewGames = (): boolean => stored(`${KEY}-few`) === "1";

export class MockDiscoverTaste {
  private readonly catalog: readonly TasteEntry[];
  private kept: Ranking[] = [];
  private sequence = 0;

  constructor(catalog: readonly TasteEntry[]) {
    this.catalog = catalog;
  }

  /** The strength of each tag that counts, by tag key. */
  private strengths(taste: DiscoverTasteChoices): Map<string, number> {
    const strengths = new Map(fewGames() ? [] : Object.entries(STRENGTHS).map(([name, value]) => [tagKey(name), value] as const));
    for (const name of taste.boost) strengths.set(tagKey(name), 1);
    for (const name of taste.ignore) strengths.delete(tagKey(name));
    return strengths;
  }

  private rank(): Ranking {
    const taste = read();
    const enough = !fewGames() || taste.boost.length > 0;
    const strengths = this.strengths(taste);
    const reasons = new Map<string, DiscoverReason>();
    const scores = new Map<string, number>();
    this.catalog.forEach((entry, index) => {
      const shared = entry.tags.filter((tag) => strengths.has(tagKey(tag)));
      const known = !fewGames() && entry.developer === DEVELOPER.name;
      if (!enough || (!shared.length && !known)) return;
      const strongest = shared.sort((a, b) => strengths.get(tagKey(b))! - strengths.get(tagKey(a))!).slice(0, 3);
      scores.set(entry.key, shared.reduce((sum, tag) => sum + strengths.get(tagKey(tag))!, known ? 0.5 : 0) / Math.sqrt(entry.tags.length || 1));
      reasons.set(entry.key,
        !fewGames() && index % 5 === 0 ? { kind: "liked", title: LIKED, tags: [] }
          : !fewGames() && index % 5 === 1 ? { kind: "played", title: PLAYED, tags: [] }
            : known ? { kind: "developer", title: DEVELOPER.title, tags: [] }
              : { kind: "tags", title: "", tags: strongest });
    });
    const keys = [...scores.keys()].sort((a, b) => scores.get(b)! - scores.get(a)! || a.localeCompare(b));
    this.sequence += 1;
    return { token: `mock-${this.sequence}`, enough, places: new Map(keys.map((key, place) => [key, place])), reasons };
  }

  /** The kept order of a token, else a new one. Two are kept, as in the app. */
  ranking(token: string | undefined) {
    let found = this.kept.find((item) => item.token === token);
    if (!found) {
      found = this.rank();
      this.kept = [...this.kept.slice(-1), found];
    }
    const { places, reasons, enough } = found;
    const place = (entry: DiscoverCard): number => places.get(entry.key) ?? Infinity;
    return {
      token: found.token,
      enough,
      compare: (a: DiscoverCard, b: DiscoverCard): number =>
        place(a) === place(b) ? (b.score ?? -1) - (a.score ?? -1) : place(a) - place(b),
      explain: (entry: DiscoverCard): DiscoverCard => {
        const reason = reasons.get(entry.key);
        return reason ? { ...entry, reason } : entry;
      },
    };
  }

  respond(method: string, args: unknown[], ready: boolean, hiddenTags: readonly string[]): unknown {
    const reading = method === "get_discover_taste";
    if (reading && !ready) return { success: false, error: "The game catalog is still loading", error_code: "not_ready" };
    if (stored(`${KEY}-fail`) === (reading ? "read" : "write")) return { success: false, error: "database is locked" };
    const taste = read();
    const refuse = (error: string, error_code: string) => ({ success: false, error, error_code, taste });
    switch (method) {
      case "get_discover_taste": {
        const names = new Map(this.catalog.flatMap((entry) => entry.tags.map((tag) => [tagKey(tag), tag] as const)));
        const strengths = this.strengths(taste);
        const tags: DiscoverTasteTag[] = [...strengths]
          .sort((a, b) => b[1] - a[1])
          .map(([key, strength]) => ({ key, name: names.get(key) ?? key, strength }));
        for (const name of [...taste.boost, ...taste.ignore]) {
          if (!strengths.has(tagKey(name))) tags.push({ key: tagKey(name), name: names.get(tagKey(name)) ?? name, strength: 0 });
        }
        return {
          success: true, mock: true, taste, tags: tags.filter((tag) => !has(hiddenTags, tag.name)),
          games: fewGames() ? 2 : 24, enough: !fewGames() || taste.boost.length > 0,
        };
      }
      case "set_discover_taste": {
        const [tag, choice] = [String(args[0] ?? "").trim(), args[1]];
        if (choice !== "boost" && choice !== "ignore" && choice !== "normal") return refuse("Unknown choice for a tag", "invalid_choice");
        if (!tagKey(tag)) return refuse("This tag cannot be changed", "invalid_tag");
        const next = {
          boost: taste.boost.filter((name) => tagKey(name) !== tagKey(tag)),
          ignore: taste.ignore.filter((name) => tagKey(name) !== tagKey(tag)),
        };
        if (choice !== "normal") {
          if (next[choice].length >= TAGS_MAX) return refuse(`You can ${choice} at most ${TAGS_MAX} tags`, "list_full");
          next[choice].push(tag);
        }
        return { success: true, mock: true, taste: store(next) };
      }
      case "reset_discover_taste":
        return { success: true, mock: true, taste: store({ boost: [], ignore: [] }), removed: taste };
      case "restore_discover_taste": {
        const before = args[0] as DiscoverTasteChoices;
        const changed = [...taste.boost, ...taste.ignore];
        const back = (names: string[]) => names.filter((name) => !has(changed, name));
        const next = { boost: [...taste.boost, ...back(before.boost)], ignore: [...taste.ignore, ...back(before.ignore)] };
        return { success: true, mock: true, taste: store(next) };
      }
      default:
        return undefined;
    }
  }
}
