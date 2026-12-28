// SPDX-License-Identifier: GPL-3.0-or-later
/**
 * A paste of several links in Add game: one game or separate games.
 *
 * Nothing is written until the user picks a grouping and confirms. In
 * "separate" mode each chosen row is added on its own; a row that was added
 * is locked, so a retry sends only the rows that failed.
 */
import { t } from "../i18n/index.ts";
import type { AddGameLookupResponse, AddGameLookupRow, GameMatchCandidate } from "../services/api";
import { siteLabel } from "./addGameLookup.ts";

export type PasteMode = "one" | "separate";
export type PasteRowStatus = "idle" | "saving" | "added" | "failed";

export interface PasteRow {
  row: AddGameLookupRow;
  /** The row takes part (an identity row) or is saved (a confirmed bookmark). */
  selected: boolean;
  /** Separate mode: the new game's title. */
  title: string;
  status: PasteRowStatus;
  error: string;
  /** The added game, or the library game that has this link. */
  gameId: number | null;
}

const candidateOf = (row: AddGameLookupRow): GameMatchCandidate | null => row.candidate ?? null;

/** A row that can be chosen at all: a usable link not already in the library. */
export function rowUsable(row: AddGameLookupRow): boolean {
  if (row.kind === "bookmark") return true;
  return row.kind === "identity" && !!row.identity?.enabled && !row.existing && !candidateOf(row)?.conflict;
}

/** The preview rows: usable links start chosen; a bookmark needs confirmation. */
export function initialPasteRows(rows: readonly AddGameLookupRow[]): PasteRow[] {
  return rows.map((row) => ({
    row,
    selected: row.kind === "identity" && rowUsable(row),
    title: candidateOf(row)?.title ?? "",
    status: "idle",
    error: "",
    gameId: row.existing?.id ?? candidateOf(row)?.conflict?.id ?? null,
  }));
}

/** Recheck a corrected line without disturbing successful rows or accepting a bookmark. */
export function correctedPasteRow(
  items: readonly PasteRow[],
  current: PasteRow,
  text: string,
  reply: AddGameLookupResponse | null,
): PasteRow | string {
  if (!reply?.success || (reply.kind !== "identity" && reply.kind !== "bookmark")) {
    return reply?.error || t("add.paste.enter_one_game_link");
  }
  const row: AddGameLookupRow = {
    index: current.row.index, text, kind: reply.kind,
    ...(reply.identity && { identity: reply.identity }),
    ...(reply.bookmark && { bookmark: reply.bookmark }),
    existing: reply.existing ?? null,
    candidate: reply.candidate ?? null,
    ...(reply.error && { error: reply.error }),
  };
  if (items.some((item) => item !== current && (
    (row.identity && item.row.identity?.key === row.identity.key) ||
    (row.bookmark && item.row.bookmark?.url === row.bookmark.url)
  ))) return t("add.paste.this_link_is_already");
  const next = initialPasteRows([row])[0]!;
  if (current.title.trim() && current.title !== current.row.candidate?.title) next.title = current.title;
  return next;
}

/** Whether the row's checkbox can change in `mode`. Added rows are locked. */
export function rowSelectable(item: PasteRow, mode: PasteMode | ""): boolean {
  if (item.status === "added" || item.status === "saving" || !rowUsable(item.row)) return false;
  // A bookmark belongs to a game; it can only join the one game.
  return item.row.kind !== "bookmark" || mode !== "separate";
}

/** What a row shows when it cannot take part. */
export function rowNote(item: PasteRow, mode: PasteMode | ""): string {
  const { row } = item;
  if (item.status === "added") return t("add.paste.added");
  if (row.kind === "repeat") return row.error || t("add.paste.this_link_is_already");
  if (row.kind === "bookmark") {
    return mode === "separate" ? t("add.paste.bookmark_needs_a_game_choose") : t("add.paste.unknown_site_saved");
  }
  if (row.existing) return t("add.lookup.already_as", { title: row.existing.title });
  const conflict = candidateOf(row)?.conflict;
  if (conflict) return t("add.lookup.already_as", { title: conflict.title });
  if (row.kind !== "identity") return row.error || t("add.paste.this_line");
  if (row.identity && !row.identity.enabled) return row.error || t("add.lookup.site_off", { site: row.identity.label });
  return "";
}

/**
 * Problems that block the confirm button, by row index.
 *
 * One game: two chosen links of the same site with different IDs, or a link
 * of a site the draft already has. Separate games: a chosen row without a
 * title.
 */
export function pasteProblems(
  items: readonly PasteRow[],
  mode: PasteMode | "",
  draft: readonly { site: string; id: string }[] = [],
): Map<number, string> {
  const problems = new Map<number, string>();
  const chosen = items.filter((item) => item.selected && item.row.kind === "identity" && item.status !== "added");
  if (mode === "one") {
    const bySite = new Map<string, Set<string>>();
    for (const item of chosen) {
      const identity = item.row.identity;
      if (!identity) continue;
      const ids = bySite.get(identity.site) ?? new Set<string>();
      ids.add(identity.id.toLowerCase());
      bySite.set(identity.site, ids);
    }
    for (const item of chosen) {
      const identity = item.row.identity;
      if (!identity) continue;
      const label = siteLabel(identity.site);
      if ((bySite.get(identity.site)?.size ?? 0) > 1) {
        problems.set(item.row.index, t("add.paste.choose_one_link", { site: label }));
      } else if (draft.some((own) => own.site === identity.site && own.id.toLowerCase() !== identity.id.toLowerCase())) {
        problems.set(item.row.index, t("add.paste.has_link", { site: label }));
      }
    }
  } else if (mode === "separate") {
    for (const item of chosen) {
      if (!item.title.trim()) problems.set(item.row.index, t("add.paste.enter_a_title"));
    }
  }
  return problems;
}

/** The rows a confirm sends now: chosen and not added yet (failed rows again on retry). */
export function rowsToSubmit(items: readonly PasteRow[], mode: PasteMode | ""): PasteRow[] {
  return items.filter(
    (item) =>
      item.selected &&
      rowSelectable(item, mode) &&
      (item.row.kind === "identity" || (mode === "one" && item.row.kind === "bookmark")) &&
      (item.status === "idle" || item.status === "failed"),
  );
}

export function pasteReady(items: readonly PasteRow[], mode: PasteMode | "", draft: readonly { site: string; id: string }[] = []): boolean {
  if (!mode) return false;
  if (items.some((item) => item.status === "saving")) return false;
  return rowsToSubmit(items, mode).length > 0 && pasteProblems(items, mode, draft).size === 0;
}

/** Separate mode is done when nothing chosen is left to add. */
export function pasteFinished(items: readonly PasteRow[]): boolean {
  const chosen = items.filter((item) => item.selected && item.row.kind === "identity");
  return chosen.length > 0 && chosen.every((item) => item.status === "added");
}
