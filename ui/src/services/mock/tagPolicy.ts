// SPDX-License-Identifier: GPL-3.0-or-later
/**
 * Browser mocks for a game's tag sources and tag policy (same payload shapes
 * as core/api_mixins/tag_policy.py).
 *
 * Each game's last source lists come from `wlib-mock-tag-lists`
 * (`{gameId: {site: [tag, ...]}}`) when set, else F95 gives the game's own
 * tags and DLsite and VNDB give sample lists. The state (policy, removals,
 * additions) lives in `wlib-mock-tag-state`.
 */
import type { GameRecord, GameTagPolicy, GameTagSourcesResponse } from "../api";
import {
  DEFAULT_TAG_POLICY,
  TAG_POLICY_MODES,
  TAG_SITES,
  cleanTags,
  contributors,
  isDefaultPolicy,
  isTagSite,
  mergeTags,
  normalizePolicy,
  tagKey,
  type TagLists,
  type TagPolicy,
} from "../../utils/tagPolicy.ts";
import { isFieldLocked } from "../../utils/metadataLocks.ts";
import { isRecord, readMockGames } from "./games";
import { readMockSettings } from "./settings";

const LISTS_KEY = "wlib-mock-tag-lists";
const STATE_KEY = "wlib-mock-tag-state";

const NAMES: Record<string, string> = {
  f95: "F95Zone",
  lc: "LewdCorner",
  dlsite: "DLsite",
  vndb: "VNDB",
  steam: "Steam",
  itch: "itch.io",
};

interface MockTagState {
  policy: TagPolicy;
  policyWritten: boolean;
  removed: string[];
  added: string[];
}

const readJson = (key: string): Record<string, unknown> => {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(key) || "{}");
    return isRecord(raw) && !Array.isArray(raw) ? raw : {};
  } catch {
    return {};
  }
};

const writeJson = (key: string, value: unknown): void => {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Ignore storage errors in restricted previews.
  }
};

const splitTags = (value: unknown): string[] =>
  typeof value === "string" ? cleanTags(value.split(",")) : [];

const stringList = (value: unknown): string[] =>
  Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];

const listsFor = (game: GameRecord): TagLists => {
  const configured = readJson(LISTS_KEY)[String(game.id)];
  if (isRecord(configured)) {
    const lists: TagLists = {};
    for (const site of TAG_SITES) {
      const value = configured[site];
      lists[site] = Array.isArray(value) ? cleanTags(stringList(value)) : null;
    }
    return lists;
  }
  const stored = readJson(STATE_KEY)[String(game.id)];
  const own = isRecord(stored) && Array.isArray(stored.f95) ? stringList(stored.f95) : splitTags(game.tags);
  return {
    f95: own,
    dlsite: ["pure love", "heartwarming"],
    vndb: ["male protagonist", "married heroine"],
  };
};

const othersEnabled = (): boolean => readMockSettings().source_tags_enabled !== false;

const stateFor = (game: GameRecord, lists: TagLists): MockTagState => {
  const stored = readJson(STATE_KEY)[String(game.id)];
  if (isRecord(stored) && isRecord(stored.policy)) {
    const policy = stored.policy;
    const mode = TAG_POLICY_MODES.find((item) => item === policy.mode) ?? "all";
    return {
      policy: normalizePolicy({ mode, sources: stringList(policy.sources), exclude: stringList(policy.exclude) }),
      policyWritten: stored.policyWritten === true,
      removed: stringList(stored.removed),
      added: stringList(stored.added),
    };
  }
  // First read: tags no list has are the user's own.
  const listed = new Set(TAG_SITES.flatMap((site) => (lists[site] ?? []).map(tagKey)));
  return {
    policy: { ...DEFAULT_TAG_POLICY },
    policyWritten: false,
    removed: [],
    added: splitTags(game.tags).filter((tag) => !listed.has(tagKey(tag))),
  };
};

const saveState = (game: GameRecord, lists: TagLists, state: MockTagState): void => {
  const all = readJson(STATE_KEY);
  all[String(game.id)] = { ...state, f95: lists.f95 ?? [] };
  writeJson(STATE_KEY, all);
};

const writeGameTags = (gameId: number, tags: string, state: MockTagState): void => {
  const games = readMockGames().map((game) =>
    game.id === gameId
      ? {
          ...game,
          tags,
          tag_policy: state.policyWritten ? { ...state.policy } : null,
          tag_edits: { removed: [...state.removed], added: [...state.added] },
        }
      : game,
  );
  writeJson("wlib-mock-games", games);
};

const payload = (game: GameRecord, lists: TagLists, state: MockTagState): GameTagSourcesResponse => {
  const enabled = othersEnabled();
  const contributing = contributors(state.policy, lists, enabled);
  const tags = splitTags(game.tags);
  const added = new Set(state.added.map(tagKey));
  const excluded = new Set(state.policy.exclude.map(tagKey));
  const visible = new Set(tags.map(tagKey));
  const listed = new Set(TAG_SITES.flatMap((site) => (lists[site] ?? []).map(tagKey)));
  return {
    success: true,
    policy: { ...state.policy } as GameTagPolicy,
    is_default: isDefaultPolicy(state.policy),
    policy_written: state.policyWritten,
    others_enabled: enabled,
    locked: isFieldLocked(game.metadata_locked, game.locked_fields, "tags"),
    sources: TAG_SITES.map((site) => ({
      site,
      display_name: NAMES[site] ?? site,
      has_list: lists[site] !== null && lists[site] !== undefined,
      tags: [...(lists[site] ?? [])],
      contributing: contributing.includes(site),
      gated: site !== "f95" && !enabled,
    })),
    tags: tags.map((tag) => ({
      tag,
      sources: contributing.filter((site) => (lists[site] ?? []).some((item) => tagKey(item) === tagKey(tag))),
      personal: added.has(tagKey(tag)),
      excluded: excluded.has(tagKey(tag)),
    })),
    removed: state.removed.filter((tag) => listed.has(tagKey(tag)) && !visible.has(tagKey(tag))),
  };
};

const findGame = (gameId: number): GameRecord | undefined => readMockGames().find((game) => game.id === gameId);

const notFound: GameTagSourcesResponse = { success: false, error: "Game not found", error_code: "game_not_found" };

interface UndoEntry {
  gameId: number;
  before: { tags: string; state: MockTagState };
  after: string;
  locked: boolean;
  state: MockTagState;
}
const undoEntries = new Map<string, UndoEntry>();
let undoCounter = 0;

const applyChange = (gameId: number, update: (state: MockTagState) => MockTagState | null): GameTagSourcesResponse => {
  const game = findGame(gameId);
  if (!game) return notFound;
  const lists = listsFor(game);
  const before = stateFor(game, lists);
  const next = update({ ...before, removed: [...before.removed], added: [...before.added] });
  if (!next) return payload(game, lists, before);
  const locked = isFieldLocked(game.metadata_locked, game.locked_fields, "tags");
  const tags = locked
    ? String(game.tags ?? "")
    : mergeTags(lists, next.policy, othersEnabled(), next.removed, next.added).join(", ");
  saveState(game, lists, next);
  writeGameTags(gameId, tags, next);
  const changed = tags !== String(game.tags ?? "") || JSON.stringify(next) !== JSON.stringify(before);
  let token = "";
  if (changed) {
    token = `mock-tag-undo-${++undoCounter}`;
    undoEntries.set(token, { gameId, locked, state: next, before: { tags: String(game.tags ?? ""), state: before }, after: tags });
  }
  const updated = findGame(gameId) ?? game;
  return {
    ...payload(updated, lists, next),
    changed,
    undo_token: token,
    tags_text: tags,
    changed_game_ids: changed ? [gameId] : [],
  };
};

type PolicyParse = { ok: true; policy: TagPolicy } | { ok: false; error: GameTagSourcesResponse };

const parsePolicy = (value: unknown): PolicyParse => {
  if (!isRecord(value)) return { ok: false, error: { success: false, error: "The tag policy must be an object.", error_code: "invalid_policy" } };
  const mode = TAG_POLICY_MODES.find((item) => item === (value.mode ?? "all"));
  if (!mode) return { ok: false, error: { success: false, error: "Choose all, preferred or selected.", error_code: "invalid_mode" } };
  const sources = value.sources ?? [];
  if (!Array.isArray(sources) || !sources.every((site) => typeof site === "string" && isTagSite(site))) {
    return { ok: false, error: { success: false, error: "A source cannot give tags.", error_code: "invalid_sources" } };
  }
  if (new Set(sources).size !== sources.length) {
    return { ok: false, error: { success: false, error: "Each source can be in the list only once.", error_code: "duplicate_source" } };
  }
  const exclude = value.exclude ?? [];
  if (
    !Array.isArray(exclude) ||
    !exclude.every((tag) => typeof tag === "string" && !tag.includes(",") && tag.length <= 100)
  ) {
    return { ok: false, error: { success: false, error: "An excluded tag is not valid.", error_code: "invalid_exclude" } };
  }
  return { ok: true, policy: normalizePolicy({ mode, sources: sources as string[], exclude: exclude as string[] }) };
};

export const mockGetGameTagSources = (gameId: number): GameTagSourcesResponse => {
  const game = findGame(gameId);
  if (!game) return notFound;
  const lists = listsFor(game);
  return payload(game, lists, stateFor(game, lists));
};

export const mockSetGameTagPolicy = (gameId: number, policy: unknown): GameTagSourcesResponse => {
  const parsed = parsePolicy(policy);
  if (!parsed.ok) return parsed.error;
  return applyChange(gameId, (state) => ({ ...state, policy: parsed.policy, policyWritten: true }));
};

export const mockResetGameTagPolicy = (gameId: number): GameTagSourcesResponse =>
  applyChange(gameId, (state) =>
    state.policyWritten || !isDefaultPolicy(state.policy)
      ? { ...state, policy: { ...DEFAULT_TAG_POLICY }, policyWritten: true }
      : null,
  );

export const mockRestoreGameTag = (gameId: number, tag: unknown): GameTagSourcesResponse => {
  if (typeof tag !== "string" || !tagKey(tag)) return { success: false, error: "Invalid tag", error_code: "invalid_tag" };
  const game = findGame(gameId);
  if (game && isFieldLocked(game.metadata_locked, game.locked_fields, "tags")) {
    return { success: false, error: "Unlock the tags before you restore a tag.", error_code: "field_locked" };
  }
  return applyChange(gameId, (state) => ({
    ...state,
    removed: state.removed.filter((item) => tagKey(item) !== tagKey(tag)),
  }));
};

export const mockUndoGameTagChange = (token: unknown): GameTagSourcesResponse => {
  const entry = typeof token === "string" ? undoEntries.get(token) : undefined;
  if (!entry) return { success: false, error: "This change can no longer be undone.", error_code: "undo_expired" };
  undoEntries.delete(String(token));
  const game = findGame(entry.gameId);
  if (!game) return notFound;
  const lists = listsFor(game);
  const locked = isFieldLocked(game.metadata_locked, game.locked_fields, "tags");
  if (locked !== entry.locked || String(game.tags ?? "") !== entry.after ||
      JSON.stringify(stateFor(game, lists)) !== JSON.stringify(entry.state)) {
    return { success: false, error: "The tags changed again since; they were kept.", error_code: "changed_since" };
  }
  const previous = { ...entry.before.state, policyWritten: entry.before.state.policyWritten || entry.state.policyWritten };
  saveState(game, lists, previous);
  writeGameTags(entry.gameId, entry.before.tags, previous);
  const restored = findGame(entry.gameId) ?? game;
  return {
    ...payload(restored, lists, previous),
    changed: true,
    tags_text: entry.before.tags,
    changed_game_ids: [entry.gameId],
  };
};

/**
 * A user's tag edit in the mock (`update_game` with `tags_user_edited`):
 * removed source tags become removals, new tags no source gives become
 * additions.
 */
export const recordMockTagEdit = (gameId: number, previous: string, edited: string): void => {
  const game = findGame(gameId);
  if (!game) return;
  const lists = listsFor({ ...game, tags: previous });
  const state = stateFor({ ...game, tags: previous }, lists);
  const before = new Map(splitTags(previous).map((tag) => [tagKey(tag), tag]));
  const after = new Map(splitTags(edited).map((tag) => [tagKey(tag), tag]));
  const listed = new Set(
    contributors(state.policy, lists, othersEnabled()).flatMap((site) => (lists[site] ?? []).map(tagKey)),
  );
  const excluded = new Set(state.policy.exclude.map(tagKey));
  let removed = [...state.removed];
  let added = [...state.added];
  for (const [key, tag] of before) {
    if (after.has(key)) continue;
    added = added.filter((item) => tagKey(item) !== key);
    if (listed.has(key) && !removed.some((item) => tagKey(item) === key)) removed.push(tag);
  }
  for (const [key, tag] of after) {
    if (before.has(key)) continue;
    removed = removed.filter((item) => tagKey(item) !== key);
    if ((!listed.has(key) || excluded.has(key)) && !added.some((item) => tagKey(item) === key)) added.push(tag);
  }
  saveState(game, lists, { ...state, removed, added });
};
