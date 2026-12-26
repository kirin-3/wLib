// SPDX-License-Identifier: GPL-3.0-or-later
import { ref, shallowRef, type Ref, type ShallowRef } from "vue";

interface Identified {
  id: number;
}

/**
 * Build the new list, keeping the previous object for every game whose data
 * did not change. A card whose game object is the same does not render again.
 * `snapshots` holds the JSON text each kept object was last loaded with.
 */
export const reconcileGames = <T extends Identified>(
  previous: readonly T[],
  loaded: readonly T[],
  snapshots: WeakMap<object, string>,
): T[] => {
  const previousById = new Map(previous.map((game) => [game.id, game]));
  return loaded.map((game) => {
    const text = JSON.stringify(game);
    const old = previousById.get(game.id);
    if (old && snapshots.get(old) === text) return old;
    snapshots.set(game, text);
    return game;
  });
};

/** The bridge's failure shape (`{success: false, error}`), used in place of the list. */
export interface FailedGamesLoad {
  success: false;
  error?: string;
}

const isFailedLoad = (value: unknown): value is FailedGamesLoad =>
  typeof value === "object" && value !== null && !Array.isArray(value) && (value as { success?: unknown }).success === false;

/**
 * The cause of a failed library load as one short line, or "" when there is
 * none to show. Takes a thrown error (the bridge rejects with an Error or an
 * object with a message) or the bridge's `{success: false, error}` result.
 */
export const loadFailureMessage = (failure: unknown): string => {
  let text = "";
  if (typeof failure === "string") text = failure;
  else if (isFailedLoad(failure)) text = typeof failure.error === "string" ? failure.error : "";
  else if (typeof failure === "object" && failure !== null && typeof (failure as { message?: unknown }).message === "string") {
    text = (failure as { message: string }).message;
  }
  // A Python traceback can follow the message; the first line names the cause.
  return text.trim().split("\n", 1)[0]?.trim() ?? "";
};

class GamesLoadFailure extends Error {}

/** The bridge answer of `get_games`. Without `games` the list is still the one of the asked revision. */
export interface GamesListAnswer<T> {
  revision: string;
  games?: T[];
}

/** The bridge answer of `get_games_by_ids`. */
export interface GamesByIdsResult<T> {
  success?: boolean;
  error?: string;
  games?: T[];
  /** Ids of games that no longer exist. */
  missing?: number[];
}

/** More changed games than this load the whole list: one full load is cheaper. */
export const PARTIAL_REFRESH_MAX = 200;

export interface GamesStore<T extends Identified> {
  /** Shallow: replace a game object to change it (see `patch`), never edit it in place. */
  games: ShallowRef<T[]>;
  /** True after the first successful load. */
  loaded: Ref<boolean>;
  /** The cause of the last failed load ("" after a successful one, or when the cause is unknown). */
  error: Ref<string>;
  /** Load the library; resolves false when the load failed (the old list stays). */
  refresh: () => Promise<boolean>;
  /**
   * Load only these games and merge them by id (design D8): changed games get
   * new objects, `missing` ones leave the list, new ones join it, every other
   * game keeps its object. Without a by-id loader, or for more than
   * PARTIAL_REFRESH_MAX ids, it loads the whole list.
   */
  refreshGames: (ids: readonly number[]) => Promise<boolean>;
  /** Change fields of one game locally, before or without a reload. */
  patch: (id: number, fields: Partial<T>) => void;
}

interface PartialLoad {
  ids: Set<number>;
  slot: Promise<boolean>;
  /** A full load requested before this one started; it covers these ids. */
  replacedBy: Promise<boolean> | null;
}

/**
 * One library list for every view. Calls to `refresh` made in the same tick
 * share one load. A call made while a load runs gets one more load after it,
 * because the running one may have read the library before the change.
 *
 * Full and partial loads run one after another in one chain. Each takes a
 * generation number when it starts; a partial result is merged only if no
 * full load that started later has finished. A full load requested while a
 * partial one waits replaces it.
 */
export const createGamesStore = <T extends Identified>(
  fetchGames: (known: string) => Promise<T[] | GamesListAnswer<T> | FailedGamesLoad | null | undefined>,
  onLoaded: (games: T[]) => void = () => {},
  fetchGamesByIds?: (ids: number[]) => Promise<GamesByIdsResult<T> | null | undefined>,
): GamesStore<T> => {
  const games = shallowRef<T[]>([]) as ShallowRef<T[]>;
  const loaded = ref(false);
  const error = ref("");
  const snapshots = new WeakMap<object, string>();
  let scheduled: Promise<boolean> | null = null;
  let scheduledPartial: PartialLoad | null = null;
  let last: Promise<boolean> = Promise.resolve(true);
  let generation = 0;
  // The start generation of the newest full load that finished.
  let fullFinished = 0;
  // The revision of the list in `games`; "" when it is not known, or when a
  // patch or a partial load changed the list since.
  let revision = "";

  const fetchList = async (known: string): Promise<GamesListAnswer<T>> => {
    const result = await fetchGames(known);
    if (isFailedLoad(result)) throw new GamesLoadFailure(loadFailureMessage(result));
    return Array.isArray(result) || !result ? { revision: "", games: result || [] } : result;
  };

  const load = async (): Promise<boolean> => {
    scheduled = null;
    const started = ++generation;
    try {
      const known = revision;
      let answer = await fetchList(known);
      // A patch changed the list while this load ran, so "still the same" is not enough.
      if (!answer.games && revision !== known) answer = await fetchList("");
      if (answer.games) {
        const next = reconcileGames(games.value, answer.games, snapshots);
        const unchanged =
          next.length === games.value.length && next.every((game, index) => game === games.value[index]);
        if (!unchanged) games.value = next;
        revision = answer.revision;
      }
      loaded.value = true;
      error.value = "";
      fullFinished = Math.max(fullFinished, started);
      onLoaded(games.value);
      return true;
    } catch (failure) {
      console.error("Failed to load games", failure);
      error.value = loadFailureMessage(failure);
      return false;
    }
  };

  const loadPartial = async (entry: PartialLoad): Promise<boolean> => {
    if (scheduledPartial === entry) scheduledPartial = null;
    if (entry.replacedBy || !fetchGamesByIds) return true;
    const started = ++generation;
    try {
      const result = await fetchGamesByIds([...entry.ids]);
      if (!result || result.success === false || !Array.isArray(result.games)) {
        throw new GamesLoadFailure(loadFailureMessage(result));
      }
      // A full load that started after this one has the newer list.
      if (fullFinished > started) return true;
      const changed = reconcileGames(
        games.value.filter((game) => entry.ids.has(game.id)),
        result.games,
        snapshots,
      );
      const changedById = new Map(changed.map((game) => [game.id, game]));
      const missing = new Set(result.missing ?? []);
      const next: T[] = [];
      for (const game of games.value) {
        if (missing.has(game.id) && !changedById.has(game.id)) continue;
        const updated = changedById.get(game.id);
        changedById.delete(game.id);
        next.push(updated ?? game);
      }
      // A game added since the last load joins the list.
      next.push(...changedById.values());
      const unchanged =
        next.length === games.value.length && next.every((game, index) => game === games.value[index]);
      if (!unchanged) {
        games.value = next;
        revision = "";
      }
      onLoaded(games.value);
      return true;
    } catch (failure) {
      // Not awaited: this load is part of the chain the full load waits on.
      console.error("Failed to load changed games; loading the library", failure);
      void refresh();
      return false;
    }
  };

  const refresh = (): Promise<boolean> => {
    const waiting = scheduledPartial;
    scheduledPartial = null;
    if (!scheduled) {
      scheduled = last.then(load);
      last = scheduled;
    }
    if (waiting) waiting.replacedBy = scheduled;
    return scheduled;
  };

  const refreshGames = (ids: readonly number[]): Promise<boolean> => {
    const wanted = ids.filter((id) => Number.isInteger(id));
    if (!fetchGamesByIds) return refresh();
    if (!wanted.length) return Promise.resolve(true);
    // A full load that has not started yet already covers these games.
    if (scheduled) return scheduled;
    let entry = scheduledPartial;
    if (!entry) {
      const created: PartialLoad = { ids: new Set(), slot: Promise.resolve(true), replacedBy: null };
      created.slot = last.then(() => loadPartial(created));
      last = created.slot;
      scheduledPartial = created;
      entry = created;
    }
    for (const id of wanted) entry.ids.add(id);
    if (entry.ids.size > PARTIAL_REFRESH_MAX) return refresh();
    const current = entry;
    return current.slot.then((ok) => current.replacedBy ?? ok);
  };

  const patch = (id: number, fields: Partial<T>): void => {
    if (!games.value.some((game) => game.id === id)) return;
    revision = "";
    games.value = games.value.map((game) => (game.id === id ? { ...game, ...fields } : game));
  };

  return { games, loaded, error, refresh, refreshGames, patch };
};
