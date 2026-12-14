// SPDX-License-Identifier: GPL-3.0-or-later
import type {
  GameGuess,
  GameMatchCandidate,
  GameMatchConflict,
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
}

export function buildImportRowMatchState(result: GameMatchResult | undefined): ImportRowMatchState {
  if (!result || result.status === "none") {
    return { kind: "none", chosen: null, candidates: [], conflict: null, removed: false };
  }
  if (result.status === "sure" && result.match) {
    const conflict = result.conflict ?? result.match.conflict ?? null;
    if (conflict) {
      return {
        kind: "conflict",
        chosen: null,
        candidates: result.candidates,
        conflict,
        removed: false,
      };
    }
    return {
      kind: "linked",
      chosen: result.match,
      candidates: result.candidates,
      conflict: null,
      removed: false,
    };
  }
  if (result.candidates.length > 0) {
    return {
      kind: "unsure",
      chosen: null,
      candidates: result.candidates,
      conflict: null,
      removed: false,
    };
  }
  return { kind: "none", chosen: null, candidates: [], conflict: null, removed: false };
}

export function removeImportRowMatch(state: ImportRowMatchState): ImportRowMatchState {
  return {
    ...state,
    kind: "none",
    chosen: null,
    removed: true,
  };
}

export function selectImportRowCandidate(
  state: ImportRowMatchState,
  key: string,
): ImportRowMatchState {
  if (!key) {
    return { ...state, chosen: null };
  }
  const found = state.candidates.find((candidate) => candidate.key === key) ?? null;
  if (!found || found.conflict) {
    return state;
  }
  return { ...state, chosen: found };
}

export function toImportGameInput(
  game: GameGuess,
  state: ImportRowMatchState | undefined,
): ImportGameInput {
  const chosen = state?.chosen;
  if (!chosen || chosen.conflict) {
    return { ...game };
  }
  return {
    ...game,
    f95_url: chosen.f95_url,
    lc_url: chosen.lc_url,
    links: chosen.links,
  };
}

/** Identities a chosen match would give a game: its catalog key, threads and store links. */
function matchIdentities(candidate: GameMatchCandidate): string[] {
  return [
    `key:${candidate.key}`,
    ...(candidate.f95_url ? [`f95:${candidate.f95_url}`] : []),
    ...(candidate.lc_url ? [`lc:${candidate.lc_url}`] : []),
    ...candidate.links.map((link) => `link:${link.source}:${link.id}`),
  ];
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
    const chosen = states[game.exe_path]?.chosen;
    if (!chosen || chosen.conflict) continue;
    const identities = matchIdentities(chosen);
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
  filledSitePages: boolean;
}

export function computeAddGameFieldFill(
  current: AddGameLinkFields,
  candidate: GameMatchCandidate,
): AddGameLinkFill {
  const filledF95 = !current.f95Url.trim() && Boolean(candidate.f95_url);
  const filledLc = !current.lcUrl.trim() && Boolean(candidate.lc_url);
  const filledSitePages =
    !current.otherSitePages.trim() &&
    current.links.length === 0 &&
    candidate.links.length > 0;
  return {
    f95Url: filledF95 ? candidate.f95_url : current.f95Url,
    lcUrl: filledLc ? candidate.lc_url : current.lcUrl,
    otherSitePages: filledSitePages
      ? candidate.links.map((link) => link.url).join("\n")
      : current.otherSitePages,
    filledF95,
    filledLc,
    filledSitePages,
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
