// SPDX-License-Identifier: GPL-3.0-or-later
// Logic for the Mods tab in Game Detail (components/GameModsTab.vue).
import type { GameMod, GameModAction, GameModPreview, GameModRestoreWarning, GameModStatus } from "../services/api";
import { formatBytes } from "./gameFiles.ts";
import { normalizeVersion, sameVersion } from "./versionOrder.ts";

export type ModNoteKind = "version" | "update" | "changed" | "added";

export interface ModNote {
  kind: ModNoteKind;
  text: string;
}

const files = (count: number): string => (count === 1 ? "1 file" : `${count} files`);
const mods = (count: number): string => (count === 1 ? "1 mod" : `${count} mods`);

/** True when both versions are set and differ by version-order equality. */
export function isMadeForMismatch(madeFor: string, folderVersion: string): boolean {
  if (!normalizeVersion(madeFor) || !normalizeVersion(folderVersion)) return false;
  return !sameVersion(madeFor, folderVersion);
}

/** The notes a mod shows under its name. */
export function modNotes(mod: Pick<GameMod, "made_for" | "note" | "added_by_hand">, gameVersion: string): ModNote[] {
  const notes: ModNote[] = [];
  if (mod.added_by_hand) {
    const from = mod.note?.from_version.trim() || mod.made_for.trim();
    notes.push({ kind: "added", text: `Files added by hand to ${from || "an earlier version"}` });
  }
  if (mod.note) {
    const to = mod.note.to_version || gameVersion;
    notes.push({
      kind: "update",
      // A mod made from added files was never on.
      text: `${mod.added_by_hand ? "Off" : "Turned off"} after ${to ? `the update to ${to}` : "the game update"}`,
    });
    const changed = mod.note.changed.length;
    if (changed) {
      notes.push({
        kind: "changed",
        text: `Replaces ${files(changed)} that the update changed`,
      });
    }
  }
  const madeFor = mod.made_for.trim();
  const version = gameVersion.trim();
  if (isMadeForMismatch(madeFor, version)) {
    notes.push({ kind: "version", text: `Made for ${madeFor}, game is ${version}` });
  }
  return notes;
}

/** "Shares 4 files with B" for each other mod that gives some of the same files. */
export function shareSummaries(mod: Pick<GameMod, "shares">): string[] {
  return mod.shares.map((share) => `Shares ${files(share.count)} with ${share.name}`);
}

/** Mods of the restore set that replace changed files or target another version, in list order. */
export function restoreWarnings(
  list: Pick<GameMod, "id" | "name" | "made_for" | "note">[],
  restoreSet: string[],
  folderVersion: string,
): GameModRestoreWarning[] {
  const wanted = new Set(restoreSet);
  const result: GameModRestoreWarning[] = [];
  for (const mod of list) {
    if (!wanted.has(mod.id)) continue;
    const changedFiles = Boolean(mod.note?.changed.length);
    const versionMismatch = isMadeForMismatch(mod.made_for, folderVersion);
    if (!changedFiles && !versionMismatch) continue;
    result.push({
      id: mod.id,
      name: mod.name,
      changed_files: changedFiles,
      made_for: versionMismatch ? mod.made_for.trim() : "",
    });
  }
  return result;
}

const restoreWarningReason = (warning: Pick<GameModRestoreWarning, "changed_files" | "made_for">): string => {
  const parts: string[] = [];
  if (warning.changed_files) parts.push("replaces files the update changed");
  if (warning.made_for) parts.push(`made for ${warning.made_for}`);
  return parts.join(", ");
};

/** The question before "Turn the same mods on" when mods replace changed files or target another version. */
export function restoreConfirmMessage(
  warnings: Pick<GameModRestoreWarning, "name" | "changed_files" | "made_for">[],
): string {
  const lines = warnings.map((warning) => `• ${warning.name}: ${restoreWarningReason(warning)}`);
  const intro =
    warnings.length === 1
      ? "This mod may not work with the updated game:"
      : "These mods may not work with the updated game:";
  return `${intro}\n${lines.join("\n")}\n\nTurn the mods on anyway?`;
}

/** The mods that "Turn the same mods on" turns on, in list order. */
export function restoreMods(list: GameMod[], restoreSet: string[]): GameMod[] {
  const wanted = new Set(restoreSet);
  return list.filter((mod) => wanted.has(mod.id));
}

/** The Mods tab's notice after an update, for the mods of the restore set. */
export function restoreNotice(list: Pick<GameMod, "name" | "added_by_hand">[]): string {
  const names = (part: typeof list) => part.map((mod) => mod.name).join(", ");
  const off = list.filter((mod) => !mod.added_by_hand);
  const added = list.filter((mod) => mod.added_by_hand);
  return [
    ...(off.length ? [`The game update turned off ${mods(off.length)}: ${names(off)}.`] : []),
    ...(added.length ? [`Files you added by hand were kept as ${added.length === 1 ? "a mod that is" : `${added.length} mods that are`} off: ${names(added)}.`] : []),
  ].join(" ");
}

/** The tab text: "Mods", "Mods (3)". */
export function modsTabLabel(count: number): string {
  return count ? `Mods (${count})` : "Mods";
}

/** The order after moving one mod up (-1) or down (+1); null when it cannot move. */
export function moveInOrder(order: string[], id: string, step: -1 | 1): string[] | null {
  const index = order.indexOf(id);
  const target = index + step;
  if (index === -1 || target < 0 || target >= order.length) return null;
  const next = [...order];
  next.splice(index, 1);
  next.splice(target, 0, id);
  return next;
}

/** The order after dragging the mod at `from` to the place of the mod at `to`. */
export function dropInOrder(order: string[], from: number, to: number): string[] | null {
  if (from === to || from < 0 || to < 0 || from >= order.length || to >= order.length) return null;
  const next = [...order];
  const [moved] = next.splice(from, 1);
  if (moved === undefined) return null;
  next.splice(to, 0, moved);
  return next;
}

const ACTION_TEXT: Record<Exclude<GameModAction, "">, string> = {
  check: "Checking file…",
  inspect: "Reading the mod…",
  add: "Adding the mod…",
  enable: "Turning the mod on…",
  disable: "Turning the mod off…",
  order: "Changing the order…",
  remove: "Removing the mod…",
  restore: "Turning the mods on…",
  recipe_check: "Checking the recipe…",
  recipe_stage: "Reading the recipe files…",
  recipe_apply: "Applying the recipe…",
};

/** The progress line of a running mod job, or "". */
export function modProgressText(status: Pick<GameModStatus, "running" | "action" | "done" | "total">): string {
  if (!status.running || !status.action) return "";
  const base = ACTION_TEXT[status.action];
  if ((status.action === "inspect" || status.action === "check" || status.action === "recipe_stage") && status.total > 0) {
    const percent = Math.min(99, Math.floor((status.done / status.total) * 100));
    return `${base.replace(/…$/, "")} ${percent}%…`;
  }
  return base;
}

/** "12 new files, 3 replaced game files". */
export function previewCounts(preview: Pick<GameModPreview, "new" | "replaced" | "shared" | "shared_with">): string[] {
  const lines = [
    preview.new === 1 ? "1 new file" : `${preview.new} new files`,
    preview.replaced === 1 ? "1 replaced game file" : `${preview.replaced} replaced game files`,
  ];
  if (preview.shared) {
    const names = preview.shared_with.join(", ");
    lines.push(`${files(preview.shared)} that enabled mods also give${names ? ` (${names})` : ""}`);
  }
  return lines;
}

/** The game folder a mod's files go to, for display. */
export function targetLabel(target: string): string {
  return target ? `${target}/` : "The game folder";
}

/** Where a mod's files go, for its row: "Into the game folder", "Into www/". */
export function targetText(target: string): string {
  return target ? `Into ${target}/` : "Into the game folder";
}

/** "5 files · 18.4 MB". */
export function modSizeText(mod: Pick<GameMod, "file_count" | "size">): string {
  return `${files(mod.file_count)} · ${formatBytes(mod.size)}`;
}

/** The result line after an update turned mods off: "2 mods were turned off". */
export function turnedOffText(count: number): string {
  return count === 1 ? "1 mod was turned off" : `${mods(count)} were turned off`;
}

/** The install dialog's lines after an update moved or copied the game's mods. */
export function updateModLines(result: {
  mods_moved?: number | undefined;
  mods_turned_off?: number | undefined;
  removed_old?: boolean | undefined;
  kept_version_target?: object | null | undefined;
  kept_mods_restore_error?: string | undefined;
}): string[] {
  const moved = result.mods_moved ?? 0;
  const restoreError = (result.kept_mods_restore_error || "").trim();
  if (!moved && !restoreError) return [];
  const off = result.mods_turned_off ?? 0;
  const lines: string[] = [];
  if (off) lines.push(`${turnedOffText(off)}. Turn them on again in the Mods tab.`);
  if (restoreError) {
    lines.push(restoreError);
  } else if (result.kept_version_target) {
    if (moved) lines.push("The previous version kept its mods.");
  } else if (!result.removed_old && moved) {
    lines.push("The mods moved to the new version. The old version that was kept has no mods.");
  }
  return lines;
}
