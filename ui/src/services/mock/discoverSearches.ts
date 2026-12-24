// SPDX-License-Identifier: GPL-3.0-or-later
// Browser-preview mock of the saved searches of Discover
// (core/api_mixins/discover_searches.py). They are kept in localStorage
// "wlib-mock-discover-searches". "wlib-mock-discover-searches-fail" set to
// "write" makes each change fail, and "read" makes reading them fail.
import type { DiscoverSavedSearch, DiscoverSavedSearches } from "../api";

const KEY = "wlib-mock-discover-searches";
const FAIL_KEY = `${KEY}-fail`;
const SEARCHES_MAX = 50;
const NAME_MAX = 40;

const read = (): DiscoverSavedSearches => {
  const value = JSON.parse(localStorage.getItem(KEY) || "null") as Partial<DiscoverSavedSearches> | null;
  return { searches: value?.searches ?? [], default: value?.default ?? "" };
};
const store = (saved: DiscoverSavedSearches, extra: Record<string, unknown> = {}) => {
  localStorage.setItem(KEY, JSON.stringify(saved));
  return { success: true, mock: true, saved, ...extra };
};

export const mockDiscoverSearches = (method: string, args: unknown[]): unknown => {
  const reading = method === "get_discover_searches";
  if (localStorage.getItem(FAIL_KEY) === (reading ? "read" : "write")) return { success: false, error: "database is locked" };
  const saved = read();
  if (reading) return { success: true, mock: true, saved };

  const { searches } = saved;
  const refuse = (error: string, error_code: string) => ({ success: false, error, error_code, saved });
  const text = (value: unknown) => (typeof value === "string" ? value.trim() : "");
  const usable = (name: string) => name.length > 0 && [...name].length <= NAME_MAX;
  const find = (name: string) => searches.findIndex((item) => item.name.toLowerCase() === name.toLowerCase());
  const badName = () => refuse(`A name needs 1 to ${NAME_MAX} characters`, "invalid_name");
  const inUse = (index: number) => refuse(`The name “${searches[index]?.name}” is in use`, "name_in_use");
  const full = () => refuse(`You can keep at most ${SEARCHES_MAX} saved searches`, "list_full");
  const gone = () => refuse("This saved search no longer exists", "not_found");

  const name = text(args[0]);
  const index = find(name);
  const old = searches[index];
  const replaced = (entry: DiscoverSavedSearch) => searches.map((item) => (item === old ? entry : item));
  switch (method) {
    case "save_discover_search": {
      const [, search, filters, mode] = args as [unknown, string, DiscoverSavedSearch["filters"], string];
      if (!usable(name)) return badName();
      const entry: DiscoverSavedSearch = { name, search: search.trim(), filters };
      if (!old) {
        if (mode === "update") return gone();
        return searches.length >= SEARCHES_MAX ? full() : store({ ...saved, searches: [...searches, entry] });
      }
      if (mode === "create") return inUse(index);
      if (mode === "update") entry.name = old.name;
      return store({ searches: replaced(entry), default: saved.default === old.name ? entry.name : saved.default });
    }
    case "rename_discover_search": {
      const wanted = text(args[1]);
      if (!old) return gone();
      if (!usable(wanted)) return badName();
      const other = find(wanted);
      if (other !== -1 && other !== index) return inUse(other);
      return store({ searches: replaced({ ...old, name: wanted }), default: saved.default === old.name ? wanted : saved.default });
    }
    case "delete_discover_search": {
      if (!old) return gone();
      const was_default = saved.default === old.name;
      return store(
        { searches: searches.filter((item) => item !== old), default: was_default ? "" : saved.default },
        { removed: old, index, was_default },
      );
    }
    case "restore_discover_search": {
      const [entry, place, wasDefault] = args as [DiscoverSavedSearch, number, boolean];
      const used = find(entry.name);
      if (used !== -1) return inUse(used);
      if (searches.length >= SEARCHES_MAX) return full();
      return store({ searches: [...searches.slice(0, place), entry, ...searches.slice(place)], default: saved.default || (wasDefault ? entry.name : "") });
    }
    default:
      if (!name) return store({ ...saved, default: "" });
      return old ? store({ ...saved, default: old.name }) : gone();
  }
};
