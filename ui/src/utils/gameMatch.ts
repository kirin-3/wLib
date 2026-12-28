// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from "../i18n/index.ts";
import type {
  GameGuess,
  GameMatchCandidate,
  GameMatchConflict,
  GameMatchIdentity,
  GameMatchReason,
  GameMatchResult,
  ImportGameInput,
  StoreLink,
} from "../services/api.ts";

export const MATCH_CHUNK_SIZE = 500;

export const MATCH_SITE_LABELS: Record<string, string> = {
  f95: "F95",
  lc: "LC",
  dlsite: "DLsite",
  vndb: "VNDB",
  ryuugames: "Ryuugames",
  steam: "Steam",
  itch: "itch.io",
  animesharing: "Anime-Sharing",
  fanza: "FANZA",
};

const GENERIC_FOLDER_NAMES = new Set([
  "game",
  "bin",
  "x64",
  "x86",
  "windows",
  "linux",
  "www",
  "data",
]);

export function formatCandidateSites(sites: readonly string[]): string {
  return sites
    .map((site) => MATCH_SITE_LABELS[site] ?? site)
    .filter(Boolean)
    .join(" · ");
}

export function formatCandidateLabel(
  candidate: Pick<GameMatchCandidate, "title" | "sites" | "score">,
  options?: { includeScore?: boolean },
): string {
  const sitesText = formatCandidateSites(candidate.sites);
  const base = sitesText ? `${candidate.title} · ${sitesText}` : candidate.title;
  if (options?.includeScore) {
    return `${base} (${Math.round(candidate.score * 100)}%)`;
  }
  return base;
}

export const MATCH_REASON_LABELS: Record<GameMatchReason, string> = {
  tie: t("add.match.several_games_have_this_name"),
  close_score: t("add.match.another_game_is_almost"),
  low_score: t("add.match.no_close_name"),
  short_name: t("add.match.name_too_short"),
  conflict: t("add.match.links_or_names_point"),
  several_ids: t("add.match.ids_point_to_different_games"),
  truncated: t("add.match.too_many_similar_names"),
  more_candidates: t("add.match.more_games_match_than_shown"),
  edition: t("add.match.several_editions_of_this_game"),
};

/** Plain words for why an unsure match needs review. */
export function formatMatchReasons(reasons: readonly GameMatchReason[] | undefined): string {
  return (reasons ?? [])
    .map((reason) => MATCH_REASON_LABELS[reason])
    .filter(Boolean)
    .join(" · ");
}

/** A candidate's eligible identities; derived from its links for older payloads. */
export function candidateIdentities(candidate: GameMatchCandidate): GameMatchIdentity[] {
  if (candidate.identities) return candidate.identities;
  const threadId = (url: string) => /\/threads\/(?:[^/]*\.)?(\d+)/.exec(url)?.[1] ?? "";
  const found: GameMatchIdentity[] = [];
  for (const [site, url] of [
    ["f95", candidate.f95_url],
    ["lc", candidate.lc_url],
  ] as const) {
    const id = url ? threadId(url) : "";
    if (id) found.push({ key: `${site}:${id}`, site, id, url });
  }
  for (const link of candidate.links) {
    found.push({ key: `${link.source}:${link.id}`, site: link.source, id: link.id, url: link.url });
  }
  return found;
}

/** The identity keys a preview selects by default for a candidate. */
export function defaultSelection(candidate: GameMatchCandidate | null): string[] {
  if (!candidate) return [];
  if (candidate.selected !== undefined) return candidate.selected ? [candidate.selected] : [];
  const first = candidateIdentities(candidate)[0];
  return first ? [first.key] : [];
}

/** Toggle one identity of `candidate` in `selected`; keys outside the candidate are ignored. */
export function toggleSelection(
  candidate: GameMatchCandidate,
  selected: readonly string[],
  key: string,
): string[] {
  const identities = candidateIdentities(candidate);
  if (!identities.some((identity) => identity.key === key)) return [...selected];
  const next = selected.includes(key)
    ? selected.filter((item) => item !== key)
    : [...selected, key];
  // Keep site order so the payload and the labels are stable.
  return identities.map((identity) => identity.key).filter((item) => next.includes(item));
}

/** `f95_url`, `lc_url` and `links` of only the selected identities. */
export function selectedLinkFields(
  candidate: GameMatchCandidate,
  selected: readonly string[],
): { f95_url: string; lc_url: string; links: StoreLink[] } {
  const chosen = candidateIdentities(candidate).filter((identity) =>
    selected.includes(identity.key),
  );
  const urlFor = (site: string) => chosen.find((identity) => identity.site === site)?.url ?? "";
  return {
    f95_url: urlFor("f95"),
    lc_url: urlFor("lc"),
    links: candidate.links.filter((link) => selected.includes(`${link.source}:${link.id}`)),
  };
}

export function folderNameFromExePath(exePath: string): string {
  const trimmed = (exePath || "").trim();
  if (!trimmed) return "";
  const parts = trimmed.split(/[/\\]/).filter(Boolean);
  for (let i = parts.length - 2; i >= 0; i--) {
    const part = parts[i] ?? "";
    if (!GENERIC_FOLDER_NAMES.has(part.toLowerCase())) {
      return part;
    }
  }
  return "";
}

export interface ImportRowMatchState {
  kind: "linked" | "conflict" | "unsure" | "none";
  chosen: GameMatchCandidate | null;
  candidates: GameMatchCandidate[];
  conflict: GameMatchConflict | null;
  removed: boolean;
  /** Identity keys of `chosen` to store; the rest stay catalog partners. */
  selected: string[];
  reasons: GameMatchReason[];
}

const EMPTY_ROW: ImportRowMatchState = {
  kind: "none",
  chosen: null,
  candidates: [],
  conflict: null,
  removed: false,
  selected: [],
  reasons: [],
};

export function buildImportRowMatchState(result: GameMatchResult | undefined): ImportRowMatchState {
  if (!result || result.status === "none") {
    return { ...EMPTY_ROW };
  }
  const reasons = result.reasons ?? [];
  if (result.status === "sure" && result.match) {
    const conflict = result.conflict ?? result.match.conflict ?? null;
    if (conflict) {
      return {
        ...EMPTY_ROW,
        kind: "conflict",
        candidates: result.candidates,
        conflict,
        reasons,
      };
    }
    return {
      ...EMPTY_ROW,
      kind: "linked",
      chosen: result.match,
      candidates: result.candidates,
      selected: defaultSelection(result.match),
    };
  }
  if (result.candidates.length > 0) {
    return { ...EMPTY_ROW, kind: "unsure", candidates: result.candidates, reasons };
  }
  return { ...EMPTY_ROW };
}

export function removeImportRowMatch(state: ImportRowMatchState): ImportRowMatchState {
  return {
    ...state,
    kind: "none",
    chosen: null,
    removed: true,
    selected: [],
  };
}

/** Select or clear one identity of the row's chosen match. */
export function toggleImportRowIdentity(
  state: ImportRowMatchState,
  key: string,
): ImportRowMatchState {
  if (!state.chosen) return state;
  return { ...state, selected: toggleSelection(state.chosen, state.selected, key) };
}

export function selectImportRowCandidate(
  state: ImportRowMatchState,
  key: string,
): ImportRowMatchState {
  if (!key) {
    return { ...state, chosen: null, selected: [] };
  }
  const found = state.candidates.find((candidate) => candidate.key === key) ?? null;
  if (!found || found.conflict) {
    return state;
  }
  return { ...state, chosen: found, selected: defaultSelection(found) };
}

export function toImportGameInput(
  game: GameGuess,
  state: ImportRowMatchState | undefined,
): ImportGameInput {
  const chosen = state?.chosen;
  if (!chosen || chosen.conflict || !state.selected.length) {
    return { ...game };
  }
  return {
    ...game,
    ...selectedLinkFields(chosen, state.selected),
    catalog_match: { key: chosen.key, selected: [...state.selected] },
  };
}

/** Identities a chosen match would give a game: its catalog key and the selected identities. */
function matchIdentities(candidate: GameMatchCandidate, selected: readonly string[]): string[] {
  if (!selected.length) return [];
  return [`key:${candidate.key}`, ...selected];
}

/**
 * Rows whose chosen match shares a thread or link with an earlier row in `games`.
 * The library holds a thread once, so only the first of these rows keeps the links.
 */
export function sharedMatchRows(
  games: readonly GameGuess[],
  states: Readonly<Record<string, ImportRowMatchState | undefined>>,
): Set<string> {
  const used = new Set<string>();
  const shared = new Set<string>();
  for (const game of games) {
    const state = states[game.exe_path];
    const chosen = state?.chosen;
    if (!chosen || chosen.conflict) continue;
    const identities = matchIdentities(chosen, state.selected);
    if (identities.some((identity) => used.has(identity))) {
      shared.add(game.exe_path);
      continue;
    }
    for (const identity of identities) used.add(identity);
  }
  return shared;
}

/** Import payload for the selected rows; a row in `sharedMatchRows` is added without links. */
export function toImportGameInputs(
  games: readonly GameGuess[],
  states: Readonly<Record<string, ImportRowMatchState | undefined>>,
): ImportGameInput[] {
  const shared = sharedMatchRows(games, states);
  return games.map((game) =>
    toImportGameInput(game, shared.has(game.exe_path) ? undefined : states[game.exe_path]),
  );
}

export interface AddGameLinkFields {
  f95Url: string;
  lcUrl: string;
  otherSitePages: string;
  links: readonly StoreLink[];
}

export interface AddGameLinkFill {
  f95Url: string;
  lcUrl: string;
  otherSitePages: string;
  filledF95: boolean;
  filledLc: boolean;
  addedPages: string[];
}

/**
 * Automatic suggestions fill empty fields. An explicit choice can append a
 * store page. Keep the added URLs separate so edits to other lines survive.
 */
export function computeAddGameFieldFill(
  current: AddGameLinkFields,
  candidate: GameMatchCandidate,
  selected?: readonly string[],
): AddGameLinkFill {
  const picked = selectedLinkFields(candidate, selected ?? defaultSelection(candidate));
  const filledF95 = !current.f95Url.trim() && Boolean(picked.f95_url);
  const filledLc = !current.lcUrl.trim() && Boolean(picked.lc_url);
  const typed = current.otherSitePages.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
  const canAppend = selected !== undefined || (!typed.length && !current.links.length);
  const addedPages = canAppend
    ? picked.links
        .filter(link => !current.links.some(existing => existing.source === link.source))
        .map(link => link.url)
        .filter(url => !typed.includes(url))
    : [];
  return {
    f95Url: filledF95 ? picked.f95_url : current.f95Url,
    lcUrl: filledLc ? picked.lc_url : current.lcUrl,
    otherSitePages: addedPages.length
      ? [current.otherSitePages.trimEnd(), ...addedPages].filter(Boolean).join("\n")
      : current.otherSitePages,
    filledF95,
    filledLc,
    addedPages,
  };
}

export function chunkArray<T>(items: readonly T[], size = MATCH_CHUNK_SIZE): T[][] {
  if (size <= 0) return items.length ? [[...items]] : [];
  const chunks: T[][] = [];
  for (let i = 0; i < items.length; i += size) {
    chunks.push(items.slice(i, i + size));
  }
  return chunks;
}
