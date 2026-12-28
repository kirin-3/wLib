// SPDX-License-Identifier: GPL-3.0-or-later
import { t, tCountPlain } from "../i18n/index.ts";

export interface OwnershipReviewEvidence {
  id: number;
  title: string;
  developer: string;
  play_status: string;
  version: string;
  playtime_seconds: number;
  session_count: number;
  last_installed_at: string;
}

const formatPlaytimeShort = (seconds: number): string => {
  const total = Math.max(0, Math.floor(seconds));
  if (total <= 0) return "";
  if (total < 60) return t("add.ownership_review.played_under_a_minute");
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  if (hours > 0 && minutes > 0) return t("add.ownership_review.played_hours_minutes", { hours, minutes });
  if (hours > 0) return t("add.ownership_review.played_hours", { hours });
  return t("add.ownership_review.played_minutes", { minutes });
};

const formatInstallDate = (raw: string): string => {
  const text = raw.trim();
  if (!text) return "";
  const isoDate = /^(\d{4}-\d{2}-\d{2})/.exec(text);
  if (isoDate?.[1]) return t("add.ownership_review.installed", { date: isoDate[1] });
  return t("add.ownership_review.installed", { date: text });
};

export const formatOwnershipEvidence = (candidate: OwnershipReviewEvidence): string[] => {
  const parts: string[] = [];
  const playtime = formatPlaytimeShort(candidate.playtime_seconds);
  if (playtime) parts.push(playtime);
  if (candidate.session_count > 0) {
    parts.push(tCountPlain("add.ownership_review.sessions", candidate.session_count));
  }
  const installed = formatInstallDate(candidate.last_installed_at);
  if (installed) parts.push(installed);
  return parts;
};

export const ownershipReviewBannerSummary = (count: number): string =>
  tCountPlain("add.ownership_review.found", count);

export const toggleReviewSelection = (
  selected: ReadonlySet<number>,
  gameId: number,
): Set<number> => {
  const next = new Set(selected);
  if (next.has(gameId)) {
    next.delete(gameId);
  } else {
    next.add(gameId);
  }
  return next;
};

export const selectAllReviewCandidates = (
  candidates: readonly { id: number }[],
): Set<number> => new Set(candidates.map((candidate) => candidate.id));

export const pruneReviewSelection = (
  selected: ReadonlySet<number>,
  candidates: readonly { id: number }[],
): Set<number> => {
  const allowed = new Set(candidates.map((candidate) => candidate.id));
  const next = new Set<number>();
  for (const id of selected) {
    if (allowed.has(id)) next.add(id);
  }
  return next;
};
