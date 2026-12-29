// SPDX-License-Identifier: GPL-3.0-or-later
import { formatFixed, formatNumber, t, tCountPlain } from "../i18n/index.ts";
import type {
  PlatformCapabilities,
  StorageCleanupAction,
  StorageCleanupActionId,
  StorageCleanupPreviewResponse,
  StorageCategoryReport,
  StorageCleanupRunResponse,
  StorageCleanupTier,
  StorageGameRow,
} from "../services/api";
import type { ConfirmOptions } from "./confirm";

export interface StorageFlag {
  kind: "unsafe" | "uncertain" | "unavailable" | "changed" | "shared";
  label: string;
  tone: "danger" | "warn" | "info";
}

export interface StoragePartItem {
  key: keyof StorageGameRow["parts"];
  label: string;
  bytes: number;
}

const UNITS = ["b", "kb", "mb", "gb", "tb"] as const;

export function formatStorageBytes(bytes: number): string {
  const safe = Number.isFinite(bytes) ? Math.max(0, bytes) : 0;
  if (safe < 1024) return t("common.units.b", { number: formatFixed(Math.round(safe)) });
  let value = safe;
  let unitIndex = 0;
  while (value >= 1024 && unitIndex < UNITS.length - 1) {
    value /= 1024;
    unitIndex += 1;
  }
  const decimals = value >= 100 ? 0 : 1;
  return t(`common.units.${UNITS[unitIndex]!}`, { number: formatFixed(value, decimals) });
}

export function formatRelativeAge(epochSeconds: number, nowMs = Date.now()): string {
  if (!Number.isFinite(epochSeconds) || epochSeconds <= 0) return t("common.age.recently");
  const diffSec = Math.max(0, Math.floor(nowMs / 1000 - epochSeconds));
  if (diffSec < 45) return t("common.age.just_now");
  const mins = Math.round(diffSec / 60);
  if (mins < 60) return tCountPlain("common.age.minutes", mins);
  const hours = Math.round(diffSec / 3600);
  if (hours < 24) return tCountPlain("common.age.hours", hours);
  const days = Math.round(diffSec / 86400);
  if (days < 30) return tCountPlain("common.age.days", days);
  const months = Math.round(days / 30);
  return tCountPlain("common.age.months", months);
}

/** Report parts that only exist where Wine and Proton run (Linux). */
const WINE_PROTON_CATEGORIES = new Set(["proton_builds", "wine_prefixes", "shared_wine_prefix"]);
const WINE_PROTON_ACTIONS = new Set(["proton_builds"]);

/**
 * The report's categories with their labels in the language in use. Drops the
 * empty Wine and Proton categories on a platform without Wine and Proton. A
 * category that holds data always stays visible.
 */
export function visibleStorageCategories(
  categories: readonly StorageCategoryReport[],
  wineProton: boolean,
): StorageCategoryReport[] {
  return categories
    .filter((cat) => wineProton || cat.bytes > 0 || !WINE_PROTON_CATEGORIES.has(cat.id))
    .map((cat) => ({ ...cat, label: CATEGORY_LABELS[cat.id] ?? cat.label }));
}

/** Drop the empty Proton cleanup on a platform without Wine and Proton. */
export function visibleStorageActions(
  actions: readonly StorageCleanupAction[],
  wineProton: boolean,
): StorageCleanupAction[] {
  if (wineProton) return [...actions];
  return actions.filter(
    (action) => action.bytes > 0 || action.count > 0 || !WINE_PROTON_ACTIONS.has(action.id),
  );
}

/** Categories largest first; equal sizes keep the report's order. */
export function sortedStorageCategories(
  categories: readonly StorageCategoryReport[],
): StorageCategoryReport[] {
  return categories
    .map((cat, index) => ({ cat, index }))
    .sort((a, b) => b.cat.bytes - a.cat.bytes || a.index - b.index)
    .map(({ cat }) => cat);
}

export function sortedStorageGames(games: Record<string, StorageGameRow>): StorageGameRow[] {
  return Object.values(games).sort((a, b) => {
    if (b.total_bytes !== a.total_bytes) return b.total_bytes - a.total_bytes;
    return a.title.localeCompare(b.title);
  });
}

export interface GroupedStorageCategories {
  /** Categories that get their own row and bar segment, largest first. */
  main: StorageCategoryReport[];
  /** Small and empty categories folded into one "Other" row, largest first. */
  other: StorageCategoryReport[];
  otherBytes: number;
  otherPercent: number;
}

/**
 * Keep the largest categories (at most `maxMain`, each at least `minPercent`
 * of the total) as their own rows and fold the rest into one "Other" group.
 * A group of one is not worth a fold, so that category stays a row of its own.
 */
export function groupStorageCategories(
  categories: readonly StorageCategoryReport[],
  maxMain = 6,
  minPercent = 1,
): GroupedStorageCategories {
  const sorted = sortedStorageCategories(categories);
  let mainCount = 0;
  while (
    mainCount < sorted.length
    && mainCount < maxMain
    && (sorted[mainCount]?.bytes ?? 0) > 0
    && (sorted[mainCount]?.percent ?? 0) >= minPercent
  ) {
    mainCount += 1;
  }
  if (sorted.length - mainCount <= 1) {
    return { main: sorted, other: [], otherBytes: 0, otherPercent: 0 };
  }
  const other = sorted.slice(mainCount);
  return {
    main: sorted.slice(0, mainCount),
    other,
    otherBytes: other.reduce((sum, cat) => sum + Math.max(0, cat.bytes), 0),
    otherPercent: other.reduce((sum, cat) => sum + Math.max(0, cat.percent), 0),
  };
}

export interface LargestGamesView {
  /** Rows shown before "Show all": the largest measured games. */
  top: StorageGameRow[];
  /** Rows behind "Show all": smaller games, then games with no measured size. */
  rest: StorageGameRow[];
  /** How many of the rest have no measured size (0 B). */
  restNotCounted: number;
}

/**
 * Split the games (already sorted largest first) into the top `limit`
 * measured games and the rest. Games with no measured size never take a top
 * place; they wait behind "Show all".
 */
export function splitLargestGames(
  ordered: readonly StorageGameRow[],
  limit = 10,
): LargestGamesView {
  const top: StorageGameRow[] = [];
  const rest: StorageGameRow[] = [];
  for (const row of ordered) {
    if (top.length < limit && row.total_bytes > 0) top.push(row);
    else rest.push(row);
  }
  return { top, rest, restNotCounted: rest.filter((row) => row.total_bytes <= 0).length };
}

export function gameRowFlags(row: StorageGameRow): StorageFlag[] {
  const flags: StorageFlag[] = [];
  if (row.unsafe) {
    flags.push({ kind: "unsafe", label: t("storage.flag.unsafe"), tone: "danger" });
  }
  if (row.uncertain) {
    flags.push({ kind: "uncertain", label: t("storage.flag.uncertain"), tone: "warn" });
  }
  if (row.unavailable) {
    flags.push({ kind: "unavailable", label: t("storage.flag.unavailable"), tone: "warn" });
  }
  if (row.changed) {
    flags.push({ kind: "changed", label: t("storage.flag.changed"), tone: "info" });
  }
  if (row.shared_with.length > 0) {
    flags.push({
      kind: "shared",
      label: t("storage.flag.shared", { names: row.shared_with.join(t("common.list_separator")) }),
      tone: "info",
    });
  }
  return flags;
}

/**
 * One line that says why a game row is flagged and what to do, or "" when
 * nothing needs the user. The worst problem wins.
 */
export function gameRowHint(row: StorageGameRow): string {
  if (row.unsafe) {
    const reason = row.unsafe_reason || t("storage.hint.unsafe_reason");
    return `${reason} ${t("storage.hint.unsafe")}`;
  }
  if (row.unavailable) {
    return t("storage.hint.unavailable");
  }
  if (row.uncertain) {
    return t("storage.hint.uncertain");
  }
  return "";
}

const PART_LABELS: readonly [keyof StorageGameRow["parts"], string][] = [
  ["game", t("storage.part.game")],
  ["saves", t("storage.part.saves")],
  ["player", t("storage.part.player")],
  ["sandbox", t("storage.part.sandbox")],
  ["prefix", t("storage.part.prefix")],
];

export const otherVersionBytes = (row: StorageGameRow): number =>
  row.versions?.reduce((sum, version) => sum + version.bytes, 0) ?? 0;

/** The row without the versions that `isRemoved` names, in the list and in the sizes. */
export function withoutVersions(row: StorageGameRow, isRemoved: (targetId: number) => boolean): StorageGameRow {
  const kept = row.versions?.filter((version) => !isRemoved(version.target_id)) ?? [];
  if (kept.length === (row.versions?.length ?? 0)) return row;
  const freed = otherVersionBytes(row) - otherVersionBytes({ ...row, versions: kept });
  return {
    ...row,
    versions: kept,
    parts: { ...row.parts, game: row.parts.game - freed },
    total_bytes: row.total_bytes - freed,
  };
}

export function gameRowParts(row: StorageGameRow): StoragePartItem[] {
  const items: StoragePartItem[] = [];
  for (const [key, label] of PART_LABELS) {
    const bytes = (row.parts[key] ?? 0) - (key === "game" ? otherVersionBytes(row) : 0);
    if (bytes > 0) items.push({ key, label, bytes });
  }
  return items;
}

export function stoppedScanNote(reason: "" | "user" | "game", hasPreviousReport: boolean): string {
  if (!reason) return "";
  if (reason === "game") {
    return hasPreviousReport
      ? t("storage.stopped.game_previous")
      : t("storage.stopped.game");
  }
  return hasPreviousReport
    ? t("storage.stopped.user_previous")
    : t("storage.stopped.user");
}

export function skippedEntriesNote(skipped: number): string {
  if (skipped <= 0) return "";
  return tCountPlain("storage.skipped_entries", skipped, { number: formatNumber(skipped) });
}

export function isCleanupActionAvailable(action: StorageCleanupAction): boolean {
  if (action.blocked_reason) return false;
  return action.count > 0 || action.bytes > 0;
}

/** The labels of the report's categories; the report file holds them in English. */
const CATEGORY_LABELS: Readonly<Record<string, string>> = {
  games: t("storage.category.games"),
  download_archives: t("storage.category.download_archives"),
  torrent_data: t("storage.category.torrent_data"),
  proton_builds: t("storage.category.proton_builds"),
  wine_prefixes: t("storage.category.wine_prefixes"),
  shared_wine_prefix: t("storage.category.shared_wine_prefix"),
  save_backups: t("storage.category.save_backups"),
  web_player: t("storage.category.web_player"),
  sandboxes: t("storage.category.sandboxes"),
  removed_game_data: t("storage.category.removed_game_data"),
  cover_cache: t("storage.category.cover_cache"),
  user_files: t("storage.category.user_files"),
  other_caches: t("storage.category.other_caches"),
  catalog: t("storage.category.catalog"),
  catalog_optional: t("storage.category.catalog_optional"),
  logs_and_backups: t("storage.category.logs_and_backups"),
};

/** The labels as they read inside a sentence: "data of removed games", "Proton builds". */
const CATEGORY_IN_SENTENCE = {
  download_archives: t("storage.category_in_sentence.download_archives"),
  removed_game_data: t("storage.category_in_sentence.removed_game_data"),
  save_backups: t("storage.category_in_sentence.save_backups"),
  proton_builds: t("storage.category_in_sentence.proton_builds"),
  cover_cache: t("storage.category_in_sentence.cover_cache"),
} as const;
const ACTION_IN_SENTENCE: Readonly<Record<StorageCleanupActionId, string>> = {
  download_archives: t("storage.action_in_sentence.download_archives"),
  unpack_leftovers: t("storage.action_in_sentence.unpack_leftovers"),
  removed_game_data: t("storage.action_in_sentence.removed_game_data"),
  save_backups: t("storage.action_in_sentence.save_backups"),
  proton_builds: t("storage.action_in_sentence.proton_builds"),
  cover_cache: t("storage.action_in_sentence.cover_cache"),
  bepinex_cache: t("storage.action_in_sentence.bepinex_cache"),
  catalog_optional: t("storage.action_in_sentence.catalog_optional"),
};

/** The report category that holds the same files as each cleanup action. */
const ACTION_CATEGORIES: Partial<Record<StorageCleanupActionId, keyof typeof CATEGORY_IN_SENTENCE>> = {
  download_archives: "download_archives",
  removed_game_data: "removed_game_data",
  save_backups: "save_backups",
  proton_builds: "proton_builds",
  cover_cache: "cover_cache",
};

/**
 * When an action frees only part of its category, say how much of it, so
 * the two sizes on the page match up. "" when they are the same.
 */
export function cleanupActionScopeNote(
  action: Pick<StorageCleanupAction, "id" | "bytes">,
  categories: readonly StorageCategoryReport[],
): string {
  const categoryId = ACTION_CATEGORIES[action.id];
  if (!categoryId || !(action.bytes > 0)) return "";
  const category = categories.find((cat) => cat.id === categoryId);
  if (!category) return "";
  const actionText = formatStorageBytes(action.bytes);
  const categoryText = formatStorageBytes(category.bytes);
  if (category.bytes <= action.bytes || actionText === categoryText) return "";
  return t("storage.cleanup.frees_part", { size: actionText, total: categoryText, label: CATEGORY_IN_SENTENCE[categoryId] });
}

/**
 * The items a preview names, one per line, largest first, with "and N more"
 * when the preview left some out. "" when the preview names none.
 */
export function previewItemLines(
  preview: Pick<StorageCleanupPreviewResponse, "items" | "more_items">,
): string {
  const items = preview.items ?? [];
  if (items.length === 0) return "";
  const lines = items.map((item) => t("storage.confirm.item", { label: item.label, size: formatStorageBytes(item.bytes) }));
  const more = Math.max(0, preview.more_items ?? 0);
  if (more > 0) lines.push(tCountPlain("storage.confirm.more_items", more, { number: formatNumber(more) }));
  return lines.join("\n");
}

export function buildCleanupConfirmOptions(preview: StorageCleanupPreviewResponse): ConfirmOptions {
  const sizeText = formatStorageBytes(preview.bytes ?? 0);
  const count = preview.count ?? 0;
  const values = { number: formatNumber(count), size: sizeText };
  const itemLines = previewItemLines(preview);
  const lines = [
    itemLines
      ? `${tCountPlain("storage.confirm.delete_these", count, values)}\n${itemLines}`
      : tCountPlain("storage.confirm.delete", count, values),
  ];
  if (preview.warning) lines.push(preview.warning);
  if (preview.what_stays) lines.push(preview.what_stays);
  lines.push(t("storage.confirm.no_undo"));
  return {
    title: preview.action ? t("storage.confirm.title", { label: ACTION_IN_SENTENCE[preview.action] }) : t("storage.confirm.title_storage"),
    message: lines.join("\n\n"),
    confirmLabel: t("storage.confirm.button", { size: sizeText }),
    // Safe items come back by themselves; anything else is gone for good.
    danger: cleanupActionTier({ tier: preview.tier ?? "risky" }) !== "safe",
  };
}

/** How long the backend keeps a cleanup preview. */
export const CLEANUP_PREVIEW_TTL_MS = 15 * 60 * 1000;
/** Treat a preview as expired a little early, so a slow run does not race the backend. */
const PREVIEW_EXPIRY_MARGIN_MS = 30 * 1000;

export const PREVIEW_EXPIRED_MESSAGE =
  t("storage.cleanup.preview_expired");

/** True when a preview made at `previewedAtMs` may have expired by `nowMs`. */
export function cleanupPreviewExpired(previewedAtMs: number, nowMs = Date.now()): boolean {
  return nowMs - previewedAtMs >= CLEANUP_PREVIEW_TTL_MS - PREVIEW_EXPIRY_MARGIN_MS;
}

/** The error to show for a failed cleanup run. */
export function cleanupRunError(result: Pick<StorageCleanupRunResponse, "code" | "error">): string {
  if (result.code === "preview_expired") return PREVIEW_EXPIRED_MESSAGE;
  return result.error || t("storage.cleanup.failed");
}

/**
 * Why a Clean button cannot run now, or "" when it can. The button keeps
 * keyboard focus (aria-disabled) and this text describes it.
 */
export function cleanupActionBlockedReason(
  action: StorageCleanupAction,
  busy: StorageCleanupBusy,
): string {
  if (busy) {
    return busy === action.id ? t("storage.cleanup.is_running") : t("storage.cleanup.wait");
  }
  if (action.blocked_reason) return action.blocked_reason;
  if (!isCleanupActionAvailable(action)) return NOTHING_TO_FREE;
  return "";
}

/**
 * Whether the Wine and Proton parts of the report apply. Until the platform
 * is known (or when it cannot be read) the answer is no: only Wine and Proton
 * rows that hold data show, so no empty row flashes up on Windows or macOS.
 */
export function storageWineProton(
  capabilities: Pick<PlatformCapabilities, "wine_proton"> | null | undefined,
): boolean {
  return capabilities?.wine_proton === true;
}

export function formatCleanupResult(result: StorageCleanupRunResponse): string {
  const freed = formatStorageBytes(result.freed_bytes ?? 0);
  const failed = result.failed ?? 0;
  const skipped = result.skipped ?? 0;
  const parts = [t("storage.result.freed", { size: freed })];
  if (failed > 0) {
    parts.push(
      tCountPlain("storage.result.failed", failed, { number: formatNumber(failed) }),
    );
  }
  if (skipped > 0) {
    parts.push(
      tCountPlain("storage.result.in_use", skipped, { number: formatNumber(skipped) }),
    );
  }
  return parts.join(" ");
}

// ── Risk tiers ──────────────────────────────────────────────────────────

/** The cleanup that runs now: one action, "safe" for all Safe actions, or "" for none. */
export type StorageCleanupBusy = StorageCleanupActionId | "safe" | "";

export const NOTHING_TO_FREE = t("storage.cleanup.nothing_to_free");

export interface StorageCleanupTierInfo {
  tier: StorageCleanupTier;
  label: string;
  description: string;
}

/** Tiers in display order: the least risk first. */
export const CLEANUP_TIERS: readonly StorageCleanupTierInfo[] = [
  {
    tier: "safe",
    label: t("storage.tier.safe.label"),
    description: t("storage.tier.safe.description"),
  },
  {
    tier: "review",
    label: t("storage.tier.review.label"),
    description: t("storage.tier.review.description"),
  },
  {
    tier: "risky",
    label: t("storage.tier.risky.label"),
    description: t("storage.tier.risky.description"),
  },
];

const TIER_IDS = new Set<string>(CLEANUP_TIERS.map((info) => info.tier));

/** The action's tier; an unknown value counts as risky. */
export function cleanupActionTier(action: Pick<StorageCleanupAction, "tier">): StorageCleanupTier {
  return TIER_IDS.has(action.tier) ? action.tier : "risky";
}

export interface StorageCleanupTierGroup extends StorageCleanupTierInfo {
  actions: StorageCleanupAction[];
  bytes: number;
}

/** Actions largest first; equal sizes keep the backend order. */
function sortedByBytes(actions: readonly StorageCleanupAction[]): StorageCleanupAction[] {
  return actions
    .map((action, index) => ({ action, index }))
    .sort((a, b) => b.action.bytes - a.action.bytes || a.index - b.index)
    .map(({ action }) => action);
}

function actionBytes(actions: readonly StorageCleanupAction[]): number {
  return actions.reduce((sum, action) => sum + Math.max(0, action.bytes || 0), 0);
}

/**
 * Group the actions by tier (Safe, Review, Risky), each tier largest first,
 * with the tier's total. Tiers without actions are left out.
 */
export function groupCleanupActionsByTier(
  actions: readonly StorageCleanupAction[],
): StorageCleanupTierGroup[] {
  const groups: StorageCleanupTierGroup[] = [];
  for (const info of CLEANUP_TIERS) {
    const inTier = actions.filter((action) => cleanupActionTier(action) === info.tier);
    if (inTier.length === 0) continue;
    groups.push({ ...info, actions: sortedByBytes(inTier), bytes: actionBytes(inTier) });
  }
  return groups;
}

/** Bytes each tier can free, from the saved report. */
export function cleanupTierTotals(
  actions: readonly StorageCleanupAction[],
): Record<StorageCleanupTier, number> {
  const totals: Record<StorageCleanupTier, number> = { safe: 0, review: 0, risky: 0 };
  for (const action of actions) {
    totals[cleanupActionTier(action)] += Math.max(0, action.bytes || 0);
  }
  return totals;
}

export interface SkippedCleanup {
  label: string;
  reason: string;
}

export interface SafeCleanupPlan {
  /** Safe actions to preview and run, largest first. */
  ready: StorageCleanupAction[];
  /** Safe actions left out, with the reason. */
  skipped: SkippedCleanup[];
  bytes: number;
}

/** Pick the Safe actions that "Clean all safe items" runs; blocked or empty ones are skipped. */
export function planSafeCleanup(actions: readonly StorageCleanupAction[]): SafeCleanupPlan {
  const ready: StorageCleanupAction[] = [];
  const skipped: SkippedCleanup[] = [];
  const safe = sortedByBytes(actions.filter((action) => cleanupActionTier(action) === "safe"));
  for (const action of safe) {
    if (action.blocked_reason) {
      skipped.push({ label: action.label, reason: action.blocked_reason });
    } else if (!(action.bytes > 0)) {
      skipped.push({ label: action.label, reason: NOTHING_TO_FREE });
    } else {
      ready.push(action);
    }
  }
  return { ready, skipped, bytes: actionBytes(ready) };
}

function itemCountText(count: number): string {
  return tCountPlain("storage.confirm.items", count, { number: formatNumber(count) });
}

/** One confirmation for every previewed Safe action, with each size and the skipped actions. */
export function buildSafeCleanupConfirmOptions(
  previews: readonly StorageCleanupPreviewResponse[],
  skipped: readonly SkippedCleanup[],
): ConfirmOptions {
  const totalBytes = previews.reduce((sum, preview) => sum + Math.max(0, preview.bytes ?? 0), 0);
  const totalCount = previews.reduce((sum, preview) => sum + Math.max(0, preview.count ?? 0), 0);
  const sizeText = formatStorageBytes(totalBytes);
  const blocks = [tCountPlain("storage.confirm.delete_these", totalCount, { number: formatNumber(totalCount), size: sizeText })];
  const rows = previews.map((preview) => {
    const line = t("storage.confirm.safe_line", { label: preview.label || t("storage.confirm.storage"), size: formatStorageBytes(preview.bytes ?? 0), items: itemCountText(preview.count ?? 0) });
    const notes = [preview.warning, preview.what_stays].filter(Boolean).join(" ");
    return notes ? `${line} ${notes}` : line;
  });
  blocks.push(...rows);
  // An action with nothing to free is not news here (its row already says so);
  // only actions that could not run are named, as in the result line.
  const notRun = skipped.filter((item) => item.reason !== NOTHING_TO_FREE);
  if (notRun.length > 0) {
    blocks.push(
      `${t("storage.confirm.skipped")}\n${notRun.map((item) => `${item.label}: ${item.reason}`).join("\n")}`,
    );
  }
  blocks.push(t("storage.confirm.no_undo"));
  return {
    title: t("storage.confirm.title_safe"),
    message: blocks.join("\n\n"),
    confirmLabel: t("storage.confirm.button", { size: sizeText }),
    // Safe items come back by themselves: no danger style.
    danger: false,
  };
}

export interface SafeCleanupRun {
  label: string;
  result: StorageCleanupRunResponse;
}

/**
 * One summary for all the runs of "Clean all safe items". Skipped actions
 * that had nothing to free are not named again.
 */
export function formatSafeCleanupResult(
  runs: readonly SafeCleanupRun[],
  skipped: readonly SkippedCleanup[] = [],
): { message: string; error: string } {
  let freed = 0;
  let failed = 0;
  let inUse = 0;
  const errors: string[] = [];
  for (const { label, result } of runs) {
    if (!result.success) {
      errors.push(`${label}: ${result.error || t("storage.cleanup.failed")}`);
      continue;
    }
    freed += Math.max(0, result.freed_bytes ?? 0);
    failed += Math.max(0, result.failed ?? 0);
    inUse += Math.max(0, result.skipped ?? 0);
  }
  const ok = runs.length - errors.length;
  let message = "";
  if (ok > 0) {
    message = formatCleanupResult({ success: true, freed_bytes: freed, failed, skipped: inUse });
    const notRun = skipped.filter((item) => item.reason !== NOTHING_TO_FREE);
    if (notRun.length > 0) {
      message += ` ${t("storage.result.skipped", { names: notRun.map((item) => item.label).join(t("common.list_separator")) })}`;
    }
  }
  return { message, error: errors.join(" ") };
}

