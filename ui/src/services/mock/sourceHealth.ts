// SPDX-License-Identifier: GPL-3.0-or-later
import type {
  BulkUpdateResultItem,
  CheckSourceFailure,
  DiagnosticsSourceStatus,
  GameRecord,
  MarkSourceHealthSeenResponse,
  SourceHealthResponse,
  SourceHealthRow,
  UpdateStatusResponse,
} from "../api";
import { PROVIDER_ORDER, siteLabel } from "../../utils/gameSources.ts";

const MODE_KEY = "wlib-mock-source-health";
const SEEN_KEY = "wlib-mock-source-health-seen";
const RETRY_KEY = "wlib-mock-source-health-retry";

function getMode(): string {
  try {
    return localStorage.getItem(MODE_KEY) || "";
  } catch {
    return "";
  }
}

function isSeen(): boolean {
  try {
    return localStorage.getItem(SEEN_KEY) === "1";
  } catch {
    return false;
  }
}

function retryIso(defaultSecondsFromNow: number): string {
  try {
    const override = localStorage.getItem(RETRY_KEY);
    if (override === "past") {
      return new Date(Date.now() - 60_000).toISOString().replace(/\.\d{3}Z$/, "Z");
    }
    if (override === "none") {
      return "";
    }
    if (override && /^\d+$/.test(override)) {
      return new Date(Date.now() + Number(override) * 1000).toISOString().replace(/\.\d{3}Z$/, "Z");
    }
  } catch {
    // Ignore storage read errors.
  }
  return new Date(Date.now() + defaultSecondsFromNow * 1000).toISOString().replace(/\.\d{3}Z$/, "Z");
}

function makeIds(games: GameRecord[], count: number): number[] {
  const ids = games.map((g) => g.id);
  const out: number[] = [];
  for (let i = 0; i < count; i += 1) {
    const existing = ids[i];
    out.push(existing !== undefined ? existing : 1000 + i);
  }
  return out;
}

export function mockSourceHealthResponse(games: GameRecord[]): SourceHealthResponse {
  const mode = getMode();
  const seen = isSeen();
  const nowIso = "2026-12-20T14:02:00Z";

  if (!mode || mode === "none") {
    return { success: true, rows: [], pending: false };
  }

  if (mode === "rate-limit") {
    const ids = makeIds(games, 143);
    const rows: SourceHealthRow[] = [
      {
        site: "f95",
        operation: "versions",
        state: "cooldown",
        code: "rate_limited",
        first_failed_at: nowIso,
        last_failed_at: nowIso,
        last_success_at: "2026-12-20T12:00:00Z",
        retry_at: retryIso(45),
        game_ids: ids,
        pending: !seen,
      },
    ];
    return { success: true, rows, pending: !seen };
  }

  if (mode === "recovered") {
    const rows: SourceHealthRow[] = [
      {
        site: "f95",
        operation: "versions",
        state: "",
        code: "",
        first_failed_at: "",
        last_failed_at: "",
        last_success_at: nowIso,
        retry_at: "",
        game_ids: [],
        pending: false,
      },
    ];
    return { success: true, rows, pending: false };
  }

  if (mode === "vndb-note") {
    const ids = makeIds(games, 34);
    const rows: SourceHealthRow[] = [
      {
        site: "vndb",
        operation: "values",
        state: "unreachable",
        code: "vndb_unreachable",
        first_failed_at: nowIso,
        last_failed_at: nowIso,
        last_success_at: "2026-12-19T10:00:00Z",
        retry_at: "",
        game_ids: ids,
        pending: !seen,
      },
    ];
    return { success: true, rows, pending: !seen };
  }

  if (mode === "record-only" || mode === "lc-signin") {
    const lcIds = games.slice(0, Math.min(3, games.length)).map((g) => g.id);
    const rows: SourceHealthRow[] = [
      {
        site: "lc",
        operation: "versions",
        state: "sign_in_required",
        code: "lc_login_required",
        first_failed_at: nowIso,
        last_failed_at: nowIso,
        last_success_at: "2026-12-19T08:30:00Z",
        retry_at: "",
        game_ids: lcIds.length > 0 ? lcIds : [1, 2, 3],
        pending: !seen,
      },
      {
        site: "vndb",
        operation: "values",
        state: "",
        code: "",
        first_failed_at: "",
        last_failed_at: "",
        last_success_at: "2026-12-20T13:50:00Z",
        retry_at: "",
        game_ids: [],
        pending: false,
      },
    ];
    return { success: true, rows, pending: !seen };
  }

  return { success: true, rows: [], pending: false };
}

export function mockMarkSourceHealthSeen(): MarkSourceHealthSeenResponse {
  try {
    localStorage.setItem(SEEN_KEY, "1");
  } catch {
    // Ignore storage errors.
  }
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent("wlib-source-health", { detail: { pending: false } }));
  }
  return { success: true, updated: 1, pending: false };
}

export function mockUpdateStatusForSourceHealth(
  games: GameRecord[],
): UpdateStatusResponse | null {
  const mode = getMode();
  if (!mode || mode === "none" || mode === "record-only" || mode === "lc-signin") {
    return null;
  }

  if (mode === "rate-limit") {
    const ids = makeIds(games, 143);
    const retryAt = retryIso(45);
    const results: BulkUpdateResultItem[] = [];
    for (let i = 0; i < 143; i += 1) {
      const id = ids[i] ?? 1000 + i;
      const g = games.find((item) => item.id === id);
      results.push({
        id,
        title: g?.title || `Rate-Limited Game ${i + 1}`,
        current_version: g?.version || "1.0",
        latest_version: "",
        has_update: false,
        error: "Rate limited by F95Zone",
        error_code: "rate_limited",
        site: "f95",
        source_state: "cooldown",
      });
    }
    // One per-game failure (deleted thread) outside the F95 provider line.
    results.push({
      id: 9001,
      title: "Deleted Thread Game",
      current_version: "0.5",
      latest_version: "",
      has_update: false,
      error: "Thread not found; it may have been deleted or moved",
      error_code: "not_found",
      site: "f95",
    });
    for (let i = 0; i < 56; i += 1) {
      results.push({
        id: 2000 + i,
        title: `Checked Game ${i + 1}`,
        current_version: "1.0",
        latest_version: "1.0",
        has_update: false,
        error: "",
        error_code: "",
      });
    }
    const sourceFailures: CheckSourceFailure[] = [
      {
        site: "f95",
        operation: "versions",
        state: "cooldown",
        code: "rate_limited",
        game_ids: ids,
        retry_at: retryAt,
        ended_failed: true,
      },
    ];
    return {
      running: false,
      cancelling: false,
      outcome: "failed",
      error: "Some games could not be checked; see results for details",
      total: 200,
      checked: 200,
      current: "",
      results,
      source_failures: sourceFailures,
      delay_seconds: 2,
    };
  }

  if (mode === "recovered") {
    const ids = makeIds(games, 40);
    const results: BulkUpdateResultItem[] = ids.map((id, i) => {
      const g = games.find((item) => item.id === id);
      return {
        id,
        title: g?.title || `Recovered F95 Game ${i + 1}`,
        current_version: g?.version || "1.0",
        latest_version: "",
        has_update: false,
        error: "Rate limited by F95Zone",
        error_code: "rate_limited",
        site: "f95",
        source_state: "cooldown",
      };
    });
    for (let i = 0; i < 10; i += 1) {
      results.push({
        id: 3000 + i,
        title: `Later Ok Game ${i + 1}`,
        current_version: "1.0",
        latest_version: "1.0",
        has_update: false,
        error: "",
        error_code: "",
      });
    }
    return {
      running: false,
      cancelling: false,
      outcome: "failed",
      error: "Some games could not be checked; see results for details",
      total: 50,
      checked: 50,
      current: "",
      results,
      source_failures: [
        {
          site: "f95",
          operation: "versions",
          state: "cooldown",
          code: "rate_limited",
          game_ids: ids,
          retry_at: "",
          ended_failed: false,
        },
      ],
      delay_seconds: 2,
    };
  }

  if (mode === "vndb-note") {
    const ids = makeIds(games, 34);
    const results: BulkUpdateResultItem[] = games.slice(0, 4).map((g) => ({
      id: g.id,
      title: g.title,
      current_version: g.version || "1.0",
      latest_version: g.version || "1.0",
      has_update: false,
      error: "",
      error_code: "",
    }));
    return {
      running: false,
      cancelling: false,
      outcome: "completed",
      error: "",
      total: results.length,
      checked: results.length,
      current: "",
      results,
      source_failures: [
        {
          site: "vndb",
          operation: "values",
          state: "unreachable",
          code: "vndb_unreachable",
          game_ids: ids,
          retry_at: "",
          ended_failed: true,
        },
      ],
      delay_seconds: 2,
    };
  }

  return null;
}

// Like core/diagnostics.py: itch.io and Anime-Sharing give only catalog values;
// DLsite is read live (purchases), but never by update checks.
const CATALOG_ONLY_SITES = new Set(["itch", "animesharing"]);
const NOT_UPDATE_CHECKED_SITES = new Set(["dlsite"]);

export function mockDiagnosticsSourceStatus(
  games: GameRecord[],
  sitesOff: readonly string[],
  localOnly: boolean,
): DiagnosticsSourceStatus[] {
  const health = mockSourceHealthResponse(games);
  const bySite = new Map<string, SourceHealthRow[]>();
  for (const row of health.rows) {
    const list = bySite.get(row.site) ?? [];
    list.push(row);
    bySite.set(row.site, list);
  }
  return PROVIDER_ORDER.map((site) => {
    const rows = bySite.get(site) ?? [];
    const catalogOnly = CATALOG_ONLY_SITES.has(site);
    const access: "on" | "off" | "local_only" = sitesOff.includes(site)
      ? "off"
      : localOnly
        ? "local_only"
        : "on";
    const lastSuccess = rows
      .map((r) => r.last_success_at)
      .filter(Boolean)
      .sort()
      .at(-1) ?? "";
    const failed = rows.filter((r) => r.state !== "");
    const primary = failed[0];
    const affected = new Set(failed.flatMap((r) => r.game_ids)).size;
    return {
      site,
      display_name: siteLabel(site),
      access,
      catalog_only: catalogOnly,
      update_checked: !catalogOnly && !NOT_UPDATE_CHECKED_SITES.has(site),
      checked: rows.length > 0,
      last_success_at: lastSuccess,
      state: primary?.state ?? "",
      failed_at: primary?.last_failed_at ?? "",
      retry_at: primary?.retry_at ?? "",
      affected_games: affected,
    };
  });
}
