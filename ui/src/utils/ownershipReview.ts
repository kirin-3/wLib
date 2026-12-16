// SPDX-License-Identifier: GPL-3.0-or-later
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
  if (total < 60) return "< 1m played";
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  if (hours > 0 && minutes > 0) return `${hours}h ${minutes}m played`;
  if (hours > 0) return `${hours}h played`;
  return `${minutes}m played`;
};

const formatInstallDate = (raw: string): string => {
  const text = raw.trim();
  if (!text) return "";
  const isoDate = /^(\d{4}-\d{2}-\d{2})/.exec(text);
  if (isoDate?.[1]) return `Installed ${isoDate[1]}`;
  return `Installed ${text}`;
};

export const formatOwnershipEvidence = (candidate: OwnershipReviewEvidence): string[] => {
  const parts: string[] = [];
  const playtime = formatPlaytimeShort(candidate.playtime_seconds);
  if (playtime) parts.push(playtime);
  if (candidate.session_count > 0) {
    parts.push(
      candidate.session_count === 1
        ? "1 play session"
        : `${candidate.session_count} play sessions`,
    );
  }
  const installed = formatInstallDate(candidate.last_installed_at);
  if (installed) parts.push(installed);
  return parts;
};

export const ownershipReviewBannerSummary = (count: number): string =>
  count === 1
    ? "1 wishlist game has past play or install history."
    : `${count} wishlist games have past play or install history.`;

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
