// SPDX-License-Identifier: GPL-3.0-or-later

import { t, tCountPlain } from "../i18n/index.ts";
import type {
  BulkUpdateResultItem,
  CheckSourceFailure,
  GameRecord,
  SourceHealthRow,
  SourceHealthState,
} from "../services/api";
import { PROVIDER_ORDER, siteLabel } from "./gameSources.ts";

export interface SourceFailureLine {
  site: string;
  siteName: string;
  operation: string;
  state: SourceHealthState;
  code: string;
  message: string;
  affectedCount: number;
  gameIds: number[];
  retryGameIds: number[];
  retryAt: string;
  failedAt: string;
  endedFailed: boolean;
  fromRecord: boolean;
}

export interface SiteHealthStatusLine {
  site: string;
  state: SourceHealthState;
  message: string;
  failedAt: string;
  timeLabel: string;
  /** Where the user fixes it; null when there is nothing to do but wait. */
  action: SiteHealthAction | null;
}

/** `route` is a page of wLib; `url` opens in the user's browser. */
export type SiteHealthAction = { label: string; route: string } | { label: string; url: string };

const SITE_PAGES: Record<string, string> = {
  f95: "https://f95zone.to/",
  lc: "https://lewdcorner.com/",
  dlsite: "https://www.dlsite.com/",
  vndb: "https://vndb.org/",
  steam: "https://store.steampowered.com/",
  itch: "https://itch.io/",
  ryuugames: "https://www.ryuugames.com/",
  animesharing: "https://www.anime-sharing.com/",
};

const healthAction = (site: string, state: SourceHealthState): SiteHealthAction | null => {
  if (state === "extension_required") return { label: t("common.source_health.set_up_the_extension"), route: "/extension" };
  if (state !== "sign_in_required" && state !== "browser_check") return null;
  const url = SITE_PAGES[site];
  return url ? { label: t("common.source_health.open", { site: siteLabel(site) }), url } : { label: t("common.source_health.open_the_extension_page"), route: "/extension" };
};

const PROVIDER_INDEX = new Map<string, number>(
  PROVIDER_ORDER.map((site, index) => [site, index]),
);

const siteRank = (site: string): number =>
  PROVIDER_INDEX.get(site.toLowerCase()) ?? PROVIDER_ORDER.length;

const parseIsoMs = (iso: string | null | undefined): number | null => {
  const trimmed = (iso ?? "").trim();
  if (!trimmed) return null;
  const ms = Date.parse(trimmed);
  return Number.isFinite(ms) ? ms : null;
};

export const formatWaitSeconds = (seconds: number): string => {
  const clamped = Math.max(1, Math.ceil(seconds));
  if (clamped < 60) {
    return tCountPlain("common.source_health.seconds", clamped);
  }
  const minutes = Math.ceil(clamped / 60);
  return tCountPlain("common.source_health.minutes", minutes);
};

export const formatHealthTime = (iso: string | null | undefined): string => {
  const ms = parseIsoMs(iso);
  if (ms === null) return "";
  const date = new Date(ms);
  const hh = String(date.getHours()).padStart(2, "0");
  const mm = String(date.getMinutes()).padStart(2, "0");
  return `${hh}:${mm}`;
};

export const sourceStateText = (
  site: string,
  state: SourceHealthState,
  retryAt?: string | null,
  nowMs = Date.now(),
): string => {
  const name = siteLabel(site);
  switch (state) {
    case "cooldown": {
      const retryMs = parseIsoMs(retryAt);
      if (retryMs !== null && retryMs > nowMs) {
        const wait = formatWaitSeconds((retryMs - nowMs) / 1000);
        return t("common.source_health.limited_requests_try_again", { name, wait });
      }
      return t("common.source_health.limited_requests_try_again_later", { name });
    }
    case "sign_in_required":
      return t("common.source_health.sign", { name });
    case "extension_required":
      return t("common.source_health.connect_the_wlib_browser_extension", { name });
    case "browser_check":
      return t("common.source_health.showed_a_browser_check_open", { name });
    case "unreachable":
      return t("common.source_health.did_not_answer_check", { name });
    case "server_error":
      return t("common.source_health.has_a_server_problem_try", { name });
  }
};

const uniqueIds = (ids: readonly number[]): number[] => {
  const seen = new Set<number>();
  const out: number[] = [];
  for (const id of ids) {
    if (Number.isInteger(id) && id > 0 && !seen.has(id)) {
      seen.add(id);
      out.push(id);
    }
  }
  return out;
};

export const sourceFailureLines = (
  checkSummary: readonly CheckSourceFailure[],
  record: readonly SourceHealthRow[],
  games: readonly Pick<GameRecord, "id">[],
  nowMs = Date.now(),
): SourceFailureLine[] => {
  const libraryIds = new Set(games.map((g) => g.id));
  const bySite = new Map<string, SourceFailureLine>();

  // Group recorded rows per site so we know which sites currently have a failure
  // and which were cleared by a later success.
  const recordBySite = new Map<string, SourceHealthRow[]>();
  for (const row of record) {
    const site = row.site.trim().toLowerCase();
    if (!site) continue;
    const list = recordBySite.get(site) ?? [];
    list.push(row);
    recordBySite.set(site, list);
  }

  // 1. Add every failure from the current check (including recovered ones so
  //    their failed rows stay folded under one provider line).
  for (const item of checkSummary) {
    const site = item.site.trim().toLowerCase();
    if (!site) continue;
    const siteRows = recordBySite.get(site) ?? [];
    const matchingFailRow = siteRows.find((r) => r.state !== "");
    const gameIds = uniqueIds(item.game_ids);
    const retryGameIds =
      libraryIds.size > 0 ? gameIds.filter((id) => libraryIds.has(id)) : gameIds;
    const retryAt = item.retry_at || (item.ended_failed ? matchingFailRow?.retry_at || "" : "");
    const failedAt = matchingFailRow?.last_failed_at || "";
    const siteName = siteLabel(site);
    bySite.set(site, {
      site,
      siteName,
      operation: item.operation,
      state: item.state,
      code: item.code,
      message: sourceStateText(site, item.state, retryAt, nowMs),
      affectedCount: gameIds.length,
      gameIds,
      retryGameIds,
      retryAt,
      failedAt,
      endedFailed: item.ended_failed,
      fromRecord: false,
    });
  }

  // 2. Merge recorded failures from earlier checks or before a restart.
  //    A site whose recorded rows are all cleared (state === "") does not show.
  for (const [site, rows] of recordBySite.entries()) {
    if (bySite.has(site)) continue;
    const failedRows = rows.filter((r): r is SourceHealthRow & { state: SourceHealthState } => r.state !== "");
    if (failedRows.length === 0) continue;
    // Prefer the most recently failed row (or versions over values on tie).
    const primary = [...failedRows].sort((a, b) => {
      const timeDiff = (parseIsoMs(b.last_failed_at) ?? 0) - (parseIsoMs(a.last_failed_at) ?? 0);
      if (timeDiff !== 0) return timeDiff;
      return a.operation === "versions" ? -1 : b.operation === "versions" ? 1 : 0;
    })[0]!;
    const mergedRawIds = uniqueIds(failedRows.flatMap((r) => r.game_ids));
    const filteredIds =
      libraryIds.size > 0 ? mergedRawIds.filter((id) => libraryIds.has(id)) : mergedRawIds;
    const retryAt = failedRows.find((r) => r.retry_at)?.retry_at || "";
    const siteName = siteLabel(site);
    bySite.set(site, {
      site,
      siteName,
      operation: primary.operation,
      state: primary.state,
      code: primary.code,
      message: sourceStateText(site, primary.state, retryAt, nowMs),
      affectedCount: filteredIds.length > 0 ? filteredIds.length : mergedRawIds.length,
      gameIds: filteredIds,
      retryGameIds: filteredIds,
      retryAt,
      failedAt: primary.last_failed_at,
      endedFailed: true,
      fromRecord: true,
    });
  }

  return [...bySite.values()].sort(
    (a, b) => siteRank(a.site) - siteRank(b.site) || a.site.localeCompare(b.site),
  );
};

export const foldedResultIds = (
  line: Pick<SourceFailureLine, "site">,
  results: readonly BulkUpdateResultItem[],
): number[] => {
  const siteKey = line.site.trim().toLowerCase();
  const ids: number[] = [];
  for (const result of results) {
    if (!result.error || !result.source_state) continue;
    if ((result.site ?? "").trim().toLowerCase() !== siteKey) continue;
    ids.push(result.id);
  }
  return ids;
};

export const isSilentProviderLine = (
  line: Pick<SourceFailureLine, "site" | "operation">,
  foldedCount: number,
): boolean => {
  if (foldedCount > 0) return false;
  const site = line.site.trim().toLowerCase();
  return site === "vndb" || site === "steam" || site === "ryuugames" || line.operation === "values";
};

export const retryDisabledReason = (
  line: Pick<SourceFailureLine, "site" | "siteName" | "retryAt" | "retryGameIds">,
  running: boolean,
  nowMs = Date.now(),
): string => {
  if (running) {
    return t("common.source_health.update_check_is_already_running");
  }
  if (line.retryGameIds.length === 0) {
    return t("common.source_health.none_of_the_affected_games");
  }
  const retryMs = parseIsoMs(line.retryAt);
  if (retryMs !== null && retryMs > nowMs) {
    const wait = formatWaitSeconds((retryMs - nowMs) / 1000);
    return t("common.source_health.asked_wlib_to_wait_try", { site_name: line.siteName, wait });
  }
  return "";
};

export const siteHealthStatusLine = (
  site: string,
  rows: readonly SourceHealthRow[],
  siteOff: boolean,
  nowMs = Date.now(),
): SiteHealthStatusLine | null => {
  if (siteOff) return null;
  const siteKey = site.trim().toLowerCase();
  const failedRows = rows.filter(
    (row): row is SourceHealthRow & { state: SourceHealthState } =>
      row.site.trim().toLowerCase() === siteKey && row.state !== "",
  );
  if (failedRows.length === 0) return null;
  const primary = [...failedRows].sort(
    (a, b) => (parseIsoMs(b.last_failed_at) ?? 0) - (parseIsoMs(a.last_failed_at) ?? 0),
  )[0]!;
  return {
    site: siteKey,
    state: primary.state,
    message: sourceStateText(siteKey, primary.state, primary.retry_at, nowMs),
    failedAt: primary.last_failed_at,
    timeLabel: formatHealthTime(primary.last_failed_at),
    action: healthAction(siteKey, primary.state),
  };
};
