// SPDX-License-Identifier: GPL-3.0-or-later
/**
 * The shared Add game input: list options and status text for a reply of
 * `lookup_add_game_input` (see docs/backend.md "Add game lookup").
 */
import type {
  AddGameLookupIdentity,
  AddGameLookupOwner,
  AddGameLookupResponse,
  AddGameLookupResult,
  AddGameLookupRow,
  BookmarkCandidate,
  GameMatchCandidate,
} from "../services/api";

/** Wait this long after the last key before a lookup. */
export const LOOKUP_DEBOUNCE_MS = 200;

export const SITE_LABELS: Record<string, string> = {
  f95: "F95Zone",
  lc: "LewdCorner",
  dlsite: "DLsite",
  steam: "Steam",
  itch: "itch.io",
  fanza: "FANZA / DMM",
  vndb: "VNDB",
  ryuugames: "Ryuugames",
  animesharing: "Anime-Sharing",
};

export const siteLabel = (site: string): string => SITE_LABELS[site] ?? site;

const LIBRARY_LABELS: Record<string, string> = {
  installed: "In library, installed",
  in_library: "In library",
  wishlisted: "On wishlist",
};

interface OptionBase {
  /** Stable DOM id part. */
  id: string;
  label: string;
  detail: string;
  disabled: boolean;
}

export type LookupOption =
  | (OptionBase & {
      kind: "identity";
      identity: AddGameLookupIdentity;
      candidate: GameMatchCandidate | null;
      existing: AddGameLookupOwner | null;
    })
  | (OptionBase & {
      kind: "result";
      candidate: GameMatchCandidate;
      identityKey: string;
      site: string;
      libraryGameId: number | null;
    })
  | (OptionBase & { kind: "title"; title: string })
  | (OptionBase & { kind: "bookmark"; bookmark: BookmarkCandidate })
  | (OptionBase & { kind: "multi"; rows: AddGameLookupRow[] });

const optionId = (text: string): string => text.replace(/[^a-zA-Z0-9_-]/g, "_");

function resultOptions(result: AddGameLookupResult): LookupOption[] {
  const library = result.library ? LIBRARY_LABELS[result.library.state] ?? "In library" : "";
  const developer = result.developer?.trim() ?? "";
  return (result.identities ?? []).map((identity) => ({
    kind: "result" as const,
    id: optionId(`r-${result.key}-${identity.key}`),
    label: result.title,
    detail: [siteLabel(identity.site), developer, library].filter(Boolean).join(" · "),
    disabled: false,
    candidate: result,
    identityKey: identity.key,
    site: identity.site,
    libraryGameId: result.library?.game_id ?? null,
  }));
}

/**
 * The list under the shared input. An exact identity comes before anything
 * else; a title search lists one option per result and site, then "Use as
 * the title". `query` is the text the reply answers.
 */
export function lookupOptions(reply: AddGameLookupResponse | null, query: string): LookupOption[] {
  if (!reply?.success) return [];
  const text = query.trim();
  switch (reply.kind) {
    case "identity": {
      const identity = reply.identity;
      if (!identity) return [];
      const existing = reply.existing ?? null;
      const candidate = reply.candidate ?? null;
      const detail = existing
        ? `Already in your library as ${existing.title}`
        : !identity.enabled
          ? reply.error || `${identity.label} is turned off in Settings.`
          : candidate
            ? `${identity.label} · ${candidate.title}`
            : `${identity.label} · not in the catalog`;
      return [{
        kind: "identity",
        id: optionId(`i-${identity.key}`),
        label: `Add ${identity.label} ${identity.id}`,
        detail,
        disabled: !identity.enabled || !!existing,
        identity,
        candidate,
        existing,
      }];
    }
    case "text": {
      const options = (reply.results ?? []).flatMap(resultOptions);
      if (text) {
        options.push({ kind: "title", id: "use-title", label: `Use “${text}” as the title`, detail: "", disabled: false, title: text });
      }
      return options;
    }
    case "bookmark":
      return reply.bookmark
        ? [{
            kind: "bookmark",
            id: "bookmark",
            label: "Save as personal bookmark",
            detail: reply.bookmark.host,
            disabled: false,
            bookmark: reply.bookmark,
          }]
        : [];
    case "multi": {
      const rows = reply.rows ?? [];
      return [{
        kind: "multi",
        id: "multi",
        label: `Review ${rows.length} pasted links`,
        detail: "Choose one game or separate games",
        disabled: !rows.length,
        rows,
      }];
    }
    default:
      return [];
  }
}

/**
 * The live status line under the input. `looking` is true while a lookup
 * for the current text is in flight.
 */
export function lookupStatus(reply: AddGameLookupResponse | null, looking: boolean, query: string): string {
  if (!query.trim()) return "";
  if (looking) return "Looking up…";
  if (!reply) return "";
  if (!reply.success) return reply.error || "Could not look this up. Enter the details below.";
  switch (reply.kind) {
    case "text": {
      const count = (reply.results ?? []).length;
      if (reply.catalog === "off") return "The game catalog is off. Enter the details below.";
      if (reply.catalog === "not_ready") return "The game catalog is still loading. Enter the details below.";
      if (query.trim().length < 2) return "";
      if (!count) return "No catalog matches. You can still use it as the title.";
      return count === 1 ? "1 catalog match" : `${count} catalog matches`;
    }
    case "identity":
      if (reply.existing) return `Already in your library as ${reply.existing.title}.`;
      if (reply.identity && !reply.identity.enabled) return reply.error || "";
      return reply.candidate ? "Found in the catalog." : "Not in the catalog. You can still add the link.";
    case "bookmark":
      return "wLib does not know this site. You can save it as a personal bookmark.";
    case "unsupported":
    case "invalid":
      return reply.error || "This is not a game page address.";
    case "multi":
      return `${(reply.rows ?? []).length} links pasted${reply.truncated ? " (only the first 50)" : ""}.`;
    default:
      return "";
  }
}

/** The next active option index for an arrow key, skipping disabled options. */
export function moveActive(options: readonly LookupOption[], current: number, step: 1 | -1): number {
  if (!options.length) return -1;
  for (let i = 1; i <= options.length; i++) {
    const next = (current + step * i + options.length * 2) % options.length;
    if (!options[next]?.disabled) return next;
  }
  return -1;
}

/** Whether a selection of `site` is refused because the draft has another one. */
export function siteTaken(site: string, id: string, chosen: readonly { site: string; id: string }[]): boolean {
  return chosen.some((item) => item.site === site && item.id.toLowerCase() !== id.toLowerCase());
}
