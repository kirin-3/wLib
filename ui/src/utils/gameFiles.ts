// SPDX-License-Identifier: GPL-3.0-or-later
// Rules shared by the Uninstall and Move dialogs, the move progress and the summary toast.
import { formatFixed, t, tCountPlain } from "../i18n/index.ts";
import type { GameFilePlanEntry, MoveStatus, MoveSummary } from "../services/api";

/** Why a planned game cannot be uninstalled or moved, or "". */
export const planProblem = (entry: GameFilePlanEntry): string =>
  entry.blocked_reason || (entry.removable ? "" : entry.reason || t("game.files.folder_cannot_be_removed")) || entry.move_reason || "";

export const actionableEntries = (entries: GameFilePlanEntry[]): GameFilePlanEntry[] =>
  entries.filter((entry) => !planProblem(entry));

/** "Back up saves first" shows when a listed game that can go has a saves folder. */
export const showBackupOption = (entries: GameFilePlanEntry[]): boolean =>
  actionableEntries(entries).some((entry) => !!entry.saves_folder || !!entry.versions?.some(v => v.saves_folder));

/** Ticked by default when a listed game that can go has its saves inside its folder. */
export const backupDefault = (entries: GameFilePlanEntry[]): boolean =>
  actionableEntries(entries).some((entry) => entry.saves_inside_root || !!entry.versions?.some(v => v.saves_inside_root));

type FileAction = "uninstall" | "move";

export const hasInUseWarning = (entries: GameFilePlanEntry[]): boolean =>
  entries.some((entry) => !!entry.in_use_warning && !planProblem(entry));

export const confirmLabel = (verb: FileAction, count: number, warn: boolean): string =>
  count > 1
    ? warn
      ? verb === "uninstall" ? tCountPlain("game.files.uninstall_games_anyway", count) : tCountPlain("game.files.move_games_anyway", count)
      : verb === "uninstall" ? tCountPlain("game.files.uninstall_games", count) : tCountPlain("game.files.move_games", count)
    : warn
      ? verb === "uninstall" ? t("game.files.uninstall_anyway") : t("game.files.move_anyway")
      : verb === "uninstall" ? t("common.button.uninstall") : t("common.button.move");

export const footerReason = (entries: GameFilePlanEntry[], reason: string): string => {
  const [entry] = entries;
  return entries.length === 1 && entry && reason === planProblem(entry) ? "" : reason;
};

export const canCheckAgain = (entries: GameFilePlanEntry[]): boolean =>
  entries.some((entry) => !!(entry.blocked_reason || entry.in_use_warning));

/** Why the confirm button is disabled, or "". */
export const confirmReason = (entries: GameFilePlanEntry[], loading: boolean, verb: FileAction): string => {
  if (loading) return t("game.files.checking");
  if (!entries.length) return verb === "move" ? t("game.files.none_to_move") : t("game.files.none_to_uninstall");
  if (!actionableEntries(entries).length) {
    if (entries.length === 1) return planProblem(entries[0]!);
    return verb === "move" ? t("game.files.none_can_move") : t("game.files.none_can_be_uninstalled");
  }
  return "";
};

export const formatBytes = (size: number | null | undefined): string => {
  if (size === null || size === undefined || !Number.isFinite(size)) return "";
  let value = size;
  for (const unit of ["b", "kb", "mb", "gb"] as const) {
    if (value < 1024 || unit === "gb") return t(`common.units.${unit}`, { number: unit === "b" ? formatFixed(Math.round(value)) : formatFixed(value, 1) });
    value /= 1024;
  }
  return "";
};

export interface MoveState {
  state: "" | "moving" | "waiting";
  /** 0-100 while moving; a rename on one drive (no byte total) shows 0. */
  percent: number;
  /** The job copies the game (a folder import) and leaves its original folder. */
  copy: boolean;
}

export const NO_MOVE: MoveState = { state: "", percent: 0, copy: false };

/** Why a game in the queue cannot be used now. */
export const queuedGameNote = (copy: boolean): string =>
  copy
    ? t("game.files.being_copied")
    : t("game.files.being_moved");

/** The progress label on a card or row. */
export const moveLabel = (state: MoveState["state"], percent: number, copy: boolean): string =>
  state === "moving"
    ? copy ? t("game.files.copying_percent", { percent }) : t("game.files.moving_percent", { percent })
    : state === "waiting" ? t("game.files.waiting") : "";

const isCopying = (status: MoveStatus | null): boolean => !!status?.current && status.copies.includes(status.current.game_id);
/** "Copying" while the queue's current game is copied, else "Moving". */
export const currentMoveVerb = (status: MoveStatus | null): string => (isCopying(status) ? t("game.files.copying") : t("game.files.moving"));

export const moveStateFor = (status: MoveStatus | null, gameId: number): MoveState => {
  if (!status) return NO_MOVE;
  const current = status.current;
  const copy = status.copies.includes(gameId);
  if (current && current.game_id === gameId) {
    const percent = current.bytes_total > 0 ? Math.min(100, Math.floor((current.bytes_done / current.bytes_total) * 100)) : 0;
    return { state: "moving", percent, copy };
  }
  return status.waiting.includes(gameId) ? { state: "waiting", percent: 0, copy } : NO_MOVE;
};

export const MOVE_FAST_POLL_MS = 500;
export const MOVE_IDLE_POLL_MS = 5000;

/** 500 ms while moves run, 5 s otherwise. */
export const movePollMs = (status: MoveStatus | null): number => (status?.running ? MOVE_FAST_POLL_MS : MOVE_IDLE_POLL_MS);

/** One summary line for the end of the move queue. */
export const moveSummaryText = (summary: MoveSummary): { text: string; type: "success" | "error" | "info" } => {
  const parts: string[] = [];
  if (summary.moved) parts.push(tCountPlain("game.files.moved", summary.moved));
  if (summary.copied) parts.push(tCountPlain("game.files.copied", summary.copied));
  if (summary.skipped) parts.push(tCountPlain("game.files.skipped", summary.skipped));
  if (summary.cancelled) parts.push(tCountPlain("game.files.cancelled", summary.cancelled));
  if (summary.failed) parts.push(tCountPlain("game.files.failed", summary.failed));
  let text = parts.length ? `${parts.join(t("common.list_separator"))}.` : t("game.files.none_moved");
  if (summary.first_reason && (summary.skipped || summary.failed)) text += ` ${summary.first_reason}`;
  const type = summary.failed ? "error" : summary.moved + summary.copied && !summary.skipped ? "success" : "info";
  return { text, type };
};

/** "1.2 GB of 4.0 GB · 85.0 MB/s" for the queue panel. */
export const moveProgressText = (status: MoveStatus | null): string => {
  const current = status?.current;
  if (!current) return "";
  if (!current.bytes_total) return isCopying(status) ? t("game.files.checking_files") : t("game.files.moving_on_drive");
  const progress = t("common.size_of_total", { done: formatBytes(current.bytes_done), total: formatBytes(current.bytes_total) });
  return current.speed_bps > 0 ? `${progress} · ${t("common.speed", { size: formatBytes(current.speed_bps) })}` : progress;
};
