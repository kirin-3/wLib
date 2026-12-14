// SPDX-License-Identifier: GPL-3.0-or-later
// The `wlib-refresh-library` event and its optional detail (design D8): a
// change that names its games (`changed_game_ids`) asks for a partial
// refresh, any other change for a full one.

export const LIBRARY_REFRESH_EVENT = "wlib-refresh-library";

/** More games than this in one batch become a full refresh: one full load is cheaper. */
export const LIBRARY_BATCH_PARTIAL_MAX = 200;

/** Detail of a partial refresh event. A full refresh has no detail. */
export interface LibraryRefreshDetail {
  gameIds: number[];
}

/**
 * The games a successful library change names, or null when it does not name
 * them (then the whole library is reloaded). An empty list means that nothing
 * changed.
 */
export const changedGameIds = (result: unknown): number[] | null => {
  if (!result || typeof result !== "object") return null;
  const ids = (result as { changed_game_ids?: unknown }).changed_game_ids;
  if (!Array.isArray(ids) || !ids.every((id) => Number.isInteger(id))) return null;
  return [...new Set(ids as number[])];
};

/** Collects the changes of a library batch into one refresh. */
export class LibraryChangeCollector {
  private changed = false;
  private full = false;
  private readonly ids = new Set<number>();

  add(ids: readonly number[] | null): void {
    if (ids === null) {
      this.changed = true;
      this.full = true;
      return;
    }
    if (!ids.length) return;
    this.changed = true;
    for (const id of ids) this.ids.add(id);
    if (this.ids.size > LIBRARY_BATCH_PARTIAL_MAX) this.full = true;
  }

  /** The refresh to send: undefined for none, null for a full one, or the changed ids. */
  take(): number[] | null | undefined {
    if (!this.changed) return undefined;
    const result = this.full ? null : [...this.ids];
    this.changed = false;
    this.full = false;
    this.ids.clear();
    return result;
  }
}

/** The refresh event: partial with `ids`, full with null. An empty list sends nothing. */
export const libraryRefreshEvent = (ids: readonly number[] | null): Event | null => {
  if (ids === null) return new Event(LIBRARY_REFRESH_EVENT);
  if (!ids.length) return null;
  return new CustomEvent<LibraryRefreshDetail>(LIBRARY_REFRESH_EVENT, { detail: { gameIds: [...ids] } });
};

/** The games a refresh event names, or null for a full refresh. */
export const refreshEventGameIds = (event: Event): number[] | null => {
  const detail = (event as CustomEvent<unknown>).detail;
  if (!detail || typeof detail !== "object") return null;
  const ids = (detail as { gameIds?: unknown }).gameIds;
  if (!Array.isArray(ids) || !ids.length || !ids.every((id) => Number.isInteger(id))) return null;
  return ids as number[];
};
