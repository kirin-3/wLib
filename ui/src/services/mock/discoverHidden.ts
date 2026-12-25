// SPDX-License-Identifier: GPL-3.0-or-later
// Browser-preview mock of the Discover Hidden list (get_discover_hidden,
// hide_in_discover, unhide_in_discover, restore_discover_hidden,
// search_discover_developers). The list is kept in localStorage
// "wlib-mock-discover-hidden". "wlib-mock-discover-hidden-fail" set to "1"
// makes each write fail.
import type {
  DiscoverHiddenEntry,
  DiscoverHiddenGame,
  DiscoverHiddenKind,
  DiscoverHiddenList,
  DiscoverHiddenReason,
} from "../api";

export const MOCK_HIDDEN_KEY = "wlib-mock-discover-hidden";
const FAIL_KEY = "wlib-mock-discover-hidden-fail";

export interface MockHideableEntry {
  key: string;
  title: string;
  developer: string;
  tags: string[];
  f95_id: number | null;
  lc_id: number | null;
  dlsite_id: string;
  vndb_id: string;
  ryuu_id: number | null;
  steam_id: number | null;
  itch_id: string;
  animesharing_id: number | null;
}

const nameKey = (name: string): string => name.toLowerCase().split(/[^\p{L}\p{N}]+/u).filter(Boolean).join(" ") || name.toLowerCase().trim();
const tagKey = (name: string): string => name.toLowerCase().replace(/[^a-z0-9]/g, "");

const ownIds = (entry: MockHideableEntry): string[] =>
  ([
    ["f95", entry.f95_id], ["lc", entry.lc_id], ["dlsite", entry.dlsite_id], ["vndb", entry.vndb_id],
    ["ryuugames", entry.ryuu_id], ["steam", entry.steam_id], ["itch", entry.itch_id], ["animesharing", entry.animesharing_id],
  ] as const).flatMap(([site, id]) => (id === null || id === "" ? [] : [`${site}:${id}`]));

const read = (): DiscoverHiddenList => {
  try {
    const value = JSON.parse(localStorage.getItem(MOCK_HIDDEN_KEY) || "null") as Partial<DiscoverHiddenList> | null;
    return { games: value?.games ?? [], developers: value?.developers ?? [], tags: value?.tags ?? [] };
  } catch {
    return { games: [], developers: [], tags: [] };
  }
};
const failing = (): boolean => {
  try {
    return localStorage.getItem(FAIL_KEY) === "1";
  } catch {
    return false;
  }
};

export class MockDiscoverHidden {
  private readonly catalog: readonly MockHideableEntry[];

  constructor(catalog: readonly MockHideableEntry[]) {
    this.catalog = catalog;
  }

  /** The reasons that hide one game, for the current list. */
  matcher(list = read()): (entry: MockHideableEntry) => DiscoverHiddenReason[] {
    const games = new Map(list.games.flatMap((game) => game.ids.map((id) => [id, game] as const)));
    const developers = new Map(list.developers.map((name) => [nameKey(name), name]));
    const tags = new Map(list.tags.map((name) => [tagKey(name), name]));
    return (entry) => {
      const reasons: DiscoverHiddenReason[] = [];
      for (const game of new Set(ownIds(entry).flatMap((id) => games.get(id) ?? []))) {
        reasons.push({ kind: "game", value: game.ids[0]!, label: game.title });
      }
      const developer = developers.get(nameKey(entry.developer));
      if (developer) reasons.push({ kind: "developer", value: developer, label: developer });
      const own = new Set(entry.tags.map(tagKey));
      for (const [key, name] of tags) if (own.has(key)) reasons.push({ kind: "tag", value: name, label: name });
      return reasons;
    };
  }

  hiddenTags(): readonly string[] {
    return read().tags;
  }

  respond(method: string, args: unknown[], ready: boolean): unknown {
    const kind = args[0] as DiscoverHiddenKind;
    switch (method) {
      case "get_discover_hidden":
        return { success: true, mock: true, hidden: read() };
      case "hide_in_discover": {
        if (!ready) return { success: false, error: "The game catalog is still loading", error_code: "not_ready" };
        let entry: DiscoverHiddenEntry = String(args[1] ?? "").trim();
        if (kind === "game") {
          const card = this.catalog.find((item) => item.key === args[1]);
          if (!card) return { success: false, error: "This game is no longer in the catalog", error_code: "unknown_game" };
          entry = { title: card.title, ids: ownIds(card) };
        }
        const result = this.add(kind, entry);
        if (!result.success) return result;
        const alone = this.matcher({
          games: kind === "game" ? [entry as DiscoverHiddenGame] : [],
          developers: kind === "developer" ? [entry as string] : [],
          tags: kind === "tag" ? [entry as string] : [],
        });
        return { ...result, matched: this.catalog.filter((item) => alone(item).length).length };
      }
      case "unhide_in_discover": {
        if (failing()) return { success: false, error: "database is locked" };
        const list = read();
        const value = String(args[1] ?? "");
        const same = (item: DiscoverHiddenEntry): boolean =>
          typeof item === "string"
            ? (kind === "tag" ? tagKey(item) === tagKey(value) : nameKey(item) === nameKey(value))
            : item.ids.includes(value);
        const entries = this.entries(list, kind);
        const removed = entries.find(same) ?? null;
        return { success: true, mock: true, hidden: this.save(list, kind, entries.filter((item) => item !== removed)), removed };
      }
      case "restore_discover_hidden":
        return this.add(kind, args[1] as DiscoverHiddenEntry);
      case "search_discover_developers": {
        if (!ready) return { success: false, error: "The game catalog is still loading", error_code: "not_ready" };
        const text = nameKey(String(args[0] ?? ""));
        const counts = new Map<string, number>();
        for (const item of this.catalog) if (item.developer) counts.set(item.developer, (counts.get(item.developer) ?? 0) + 1);
        const developers = [...counts]
          .map(([name, count]) => ({ name, count }))
          .filter((item) => text && nameKey(item.name).includes(text))
          .sort((a, b) => Number(nameKey(b.name).startsWith(text)) - Number(nameKey(a.name).startsWith(text)) || b.count - a.count || a.name.localeCompare(b.name))
          .slice(0, 50);
        return { success: true, mock: true, developers };
      }
      default:
        return undefined;
    }
  }

  private entries(list: DiscoverHiddenList, kind: DiscoverHiddenKind): DiscoverHiddenEntry[] {
    return kind === "game" ? list.games : kind === "developer" ? list.developers : list.tags;
  }

  private add(kind: DiscoverHiddenKind, entry: DiscoverHiddenEntry): Record<string, unknown> & { success: boolean } {
    if (failing()) return { success: false, error: "database is locked" };
    const list = read();
    const entries = this.entries(list, kind);
    const known = entries.find((item) =>
      typeof item === "string" || typeof entry === "string"
        ? typeof item === "string" && typeof entry === "string" && (kind === "tag" ? tagKey(item) === tagKey(entry) : nameKey(item) === nameKey(entry))
        : item.ids.some((id) => entry.ids.includes(id)));
    if (known) return { success: true, mock: true, hidden: list, entry: known, added: false };
    return { success: true, mock: true, hidden: this.save(list, kind, [...entries, entry]), entry, added: true };
  }

  private save(list: DiscoverHiddenList, kind: DiscoverHiddenKind, entries: DiscoverHiddenEntry[]): DiscoverHiddenList {
    const field = kind === "game" ? "games" : kind === "developer" ? "developers" : "tags";
    const next = { ...list, [field]: entries };
    localStorage.setItem(MOCK_HIDDEN_KEY, JSON.stringify(next));
    return next;
  }
}
