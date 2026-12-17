// SPDX-License-Identifier: GPL-3.0-or-later
// The catalog match review: background suggestions for unlinked games.
import { MATCH_SITE_LABELS } from "./gameMatch.ts";
import type {
  GameMatchEvidence,
  GameRecord,
  MatchReviewApproveItem,
  MatchReviewFailure,
  MatchReviewRow,
} from "../services/api.ts";

export const MATCH_EVIDENCE_LABELS: Record<GameMatchEvidence, string> = {
  id: "Same work ID",
  group: "Linked in the catalog",
  name: "Same name",
  similar_name: "Similar name",
};

/** Plain words for what found a candidate ("" when unknown). */
export function formatMatchEvidence(evidence: GameMatchEvidence | undefined): string {
  return evidence ? (MATCH_EVIDENCE_LABELS[evidence] ?? "") : "";
}

/** Rejections retain hidden identities, but disabled sources stay out of the UI. */
export function visibleRejections(keys: readonly string[], off: readonly string[]): string[] {
  return keys.flatMap(key => {
    const split = key.indexOf(":");
    const site = key.slice(0, split);
    if (split < 1 || off.includes(site)) return [];
    return [`${MATCH_SITE_LABELS[site] ?? site} ${key.slice(split + 1)}`];
  });
}

export interface MatchReviewEntry {
  revision: string;
  game: GameRecord;
  folder: string;
  result: MatchReviewRow["result"];
}

/**
 * Review rows as dialog entries. A row whose game is not in the library list
 * (deleted since the pass) is left out.
 */
export function reviewEntries(
  rows: readonly MatchReviewRow[],
  games: ReadonlyMap<number, GameRecord>,
): MatchReviewEntry[] {
  const entries: MatchReviewEntry[] = [];
  for (const row of rows) {
    const game = games.get(row.game_id);
    if (!game) continue;
    entries.push({ game, revision: row.revision, folder: row.folder, result: row.result });
  }
  return entries;
}

/** The entries without one rejected candidate; a row with no usable candidate goes. */
export function withoutCandidate<T extends MatchReviewEntry>(
  entries: readonly T[],
  gameId: number,
  key: string,
  revision?: string,
): T[] {
  const next: T[] = [];
  for (const entry of entries) {
    if (entry.game.id !== gameId) {
      next.push(entry);
      continue;
    }
    const candidates = entry.result.candidates.filter((cand) => cand.key !== key);
    if (!candidates.some((cand) => !cand.conflict)) continue;
    const match = entry.result.match?.key === key ? null : entry.result.match;
    next.push({
      ...entry,
      revision: revision ?? entry.revision,
      result: {
        ...entry.result,
        candidates,
        match,
        status: match ? entry.result.status : "unsure",
      },
    });
  }
  return next;
}

/** The entries without one game's row. */
export function withoutGame<T extends MatchReviewEntry>(entries: readonly T[], gameId: number): T[] {
  return entries.filter((entry) => entry.game.id !== gameId);
}

export interface ReviewPick {
  revision: string;
  game: { id: number };
  key: string;
  selected: string[];
}

/** Approve items for the picked rows; a row with no selected link is left out. */
export function approveItems(picks: readonly ReviewPick[]): MatchReviewApproveItem[] {
  return picks
    .filter((pick) => pick.key && pick.selected.length)
    .map((pick) => ({ game_id: pick.game.id, revision: pick.revision, key: pick.key, selected: [...pick.selected] }));
}

const plural = (count: number, one: string, many: string): string =>
  `${count} ${count === 1 ? one : many}`;

/** Toast text after an approval. */
export function formatApproveOutcome(applied: number, failed: readonly MatchReviewFailure[]): string {
  const parts: string[] = [];
  if (applied) parts.push(`Linked ${plural(applied, "game", "games")}`);
  if (failed.length) {
    const first = failed[0]?.error ?? "";
    const tail = failed.length === 1 && first ? `: ${first}` : "";
    parts.push(`${plural(failed.length, "suggestion", "suggestions")} not applied${tail}`);
  }
  return parts.length ? `${parts.join(". ")}.` : "Nothing was linked.";
}

/** Toast text after Undo. */
export function formatUndoOutcome(restored: number, kept: readonly MatchReviewFailure[]): string {
  const parts: string[] = [];
  if (restored) parts.push(`Unlinked ${plural(restored, "game", "games")}`);
  if (kept.length) parts.push(`${plural(kept.length, "game", "games")} changed since and kept the newer links`);
  return parts.length ? `${parts.join(". ")}.` : "Nothing to undo.";
}

/** Label of the library entry that opens the review. */
export function reviewButtonLabel(count: number): string {
  return count === 1 ? "1 suggested match" : `${count} suggested matches`;
}
