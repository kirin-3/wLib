// SPDX-License-Identifier: GPL-3.0-or-later
// Logic for the Mods tab in Game Detail (components/GameModsTab.vue).
import type { GameMod, GameModAction, GameModPreview, GameModStatus } from "../services/api";
import { formatBytes } from "./gameFiles.ts";
import { normalizeVersion } from "./versionOrder.ts";

export type ModNoteKind = "version" | "update" | "changed";

export interface ModNote {
  kind: ModNoteKind;
  text: string;
}

const files = (count: number): string => (count === 1 ? "1 file" : `${count} files`);
const mods = (count: number): string => (count === 1 ? "1 mod" : `${count} mods`);

/** The notes a mod shows under its name. */
export function modNotes(mod: Pick<GameMod, "made_for" | "note">, gameVersion: string): ModNote[] {
  const notes: ModNote[] = [];
  if (mod.note) {
    const to = mod.note.to_version || gameVersion;
    notes.push({
      kind: "update",
      text: to ? `Turned off after the update to ${to}` : "Turned off after the game update",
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
  if (madeFor && version && normalizeVersion(madeFor) !== normalizeVersion(version)) {
    notes.push({ kind: "version", text: `Made for ${madeFor}, game is ${version}` });
  }
  return notes;
}

/** "Shares 4 files with B" for each other mod that gives some of the same files. */
export function shareSummaries(mod: Pick<GameMod, "shares">): string[] {
  return mod.shares.map((share) => `Shares ${files(share.count)} with ${share.name}`);
}

/** The question before "Turn the same mods on" when mods replace changed files. */
export function restoreConfirmMessage(names: string[]): string {
  const list = names.join(", ");
  const subject = names.length === 1 ? `${list} replaces` : `These mods replace`;
  const tail = names.length === 1 ? "" : `: ${list}`;
  return `${subject} game files that the update changed${tail}. The game can break with old versions of these files. Turn the mods on anyway?`;
}

/** The mods that "Turn the same mods on" turns on, in list order. */
export function restoreMods(list: GameMod[], restoreSet: string[]): GameMod[] {
  const wanted = new Set(restoreSet);
  return list.filter((mod) => wanted.has(mod.id));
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
