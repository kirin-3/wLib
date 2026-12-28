// SPDX-License-Identifier: GPL-3.0-or-later
// Logic for the Mods tab in Game Detail (components/GameModsTab.vue).
import { t, tCountPlain } from "../i18n/index.ts";
import type { GameMod, GameModAction, GameModPreview, GameModRestoreWarning, GameModStatus } from "../services/api";
import { formatBytes } from "./gameFiles.ts";
import { normalizeVersion, sameVersion } from "./versionOrder.ts";

export type ModNoteKind = "version" | "update" | "changed" | "added";

export interface ModNote {
  kind: ModNoteKind;
  text: string;
}

const files = (count: number): string => tCountPlain("common.count.files", count);

/** True when both versions are set and differ by version-order equality. */
export function isMadeForMismatch(madeFor: string, folderVersion: string): boolean {
  if (!normalizeVersion(madeFor) || !normalizeVersion(folderVersion)) return false;
  return !sameVersion(madeFor, folderVersion);
}

/** The notes a mod shows under its name. */
export function modNotes(mod: Pick<GameMod, "made_for" | "note" | "added_by_hand">, gameVersion: string): ModNote[] {
  const notes: ModNote[] = [];
  if (mod.added_by_hand) {
    const version = mod.note?.from_version.trim() || mod.made_for.trim();
    notes.push({
      kind: "added",
      text: version ? t("tools.mods.added_by_hand", { version }) : t("tools.mods.added_by_hand_earlier"),
    });
  }
  if (mod.note) {
    const version = mod.note.to_version || gameVersion;
    notes.push({
      kind: "update",
      // A mod made from added files was never on.
      text: mod.added_by_hand
        ? version ? t("tools.mods.off_after_version", { version }) : t("tools.mods.off_after_update")
        : version ? t("tools.mods.turned_off_after_version", { version }) : t("tools.mods.turned_off_after_update"),
    });
    const changed = mod.note.changed.length;
    if (changed) {
      notes.push({ kind: "changed", text: tCountPlain("tools.mods.replaces_changed", changed) });
    }
  }
  const madeFor = mod.made_for.trim();
  const version = gameVersion.trim();
  if (isMadeForMismatch(madeFor, version)) {
    notes.push({ kind: "version", text: t("tools.mods.made_for_another", { made_for: madeFor, version }) });
  }
  return notes;
}

/** "Shares 4 files with B" for each other mod that gives some of the same files. */
export function shareSummaries(mod: Pick<GameMod, "shares">): string[] {
  return mod.shares.map((share) => tCountPlain("tools.mods.shares", share.count, { name: share.name }));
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

const restoreWarningLine = ({ name, changed_files, made_for }: Pick<GameModRestoreWarning, "name" | "changed_files" | "made_for">): string => {
  if (changed_files && made_for) return t("tools.mods.restore_changed_and_version", { name, version: made_for });
  return changed_files ? t("tools.mods.restore_changed", { name }) : t("tools.mods.restore_version", { name, version: made_for });
};

/** The question before "Turn the same mods on" when mods replace changed files or target another version. */
export function restoreConfirmMessage(
  warnings: Pick<GameModRestoreWarning, "name" | "changed_files" | "made_for">[],
): string {
  const lines = warnings.map((warning) => `• ${restoreWarningLine(warning)}`);
  const intro = tCountPlain("tools.mods.restore_intro", warnings.length);
  return `${intro}\n${lines.join("\n")}\n\n${t("tools.mods.restore_question")}`;
}

/** The mods that "Turn the same mods on" turns on, in list order. */
export function restoreMods(list: GameMod[], restoreSet: string[]): GameMod[] {
  const wanted = new Set(restoreSet);
  return list.filter((mod) => wanted.has(mod.id));
}

/** The Mods tab's notice after an update, for the mods of the restore set. */
export function restoreNotice(list: Pick<GameMod, "name" | "added_by_hand">[]): string {
  const names = (part: typeof list) => part.map((mod) => mod.name).join(t("common.list_separator"));
  const off = list.filter((mod) => !mod.added_by_hand);
  const added = list.filter((mod) => mod.added_by_hand);
  return [
    ...(off.length ? [tCountPlain("tools.mods.update_turned_off", off.length, { names: names(off) })] : []),
    ...(added.length ? [tCountPlain("tools.mods.added_files_kept", added.length, { names: names(added) })] : []),
  ].join(" ");
}

/** The tab text: "Mods", "Mods (3)". */
export function modsTabLabel(count: number): string {
  return count ? t("tools.mods.tab_count", { number: count }) : t("tools.mods.tab");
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
  check: t("tools.mods.checking_file"),
  inspect: t("tools.mods.reading_mod"),
  add: t("tools.mods.adding_mod"),
  enable: t("tools.mods.turning_mod_on"),
  disable: t("tools.mods.turning_mod_off"),
  order: t("tools.mods.changing_order"),
  remove: t("tools.mods.removing_mod"),
  restore: t("tools.mods.turning_mods_on"),
  recipe_check: t("tools.recipes.checking_recipe"),
  recipe_stage: t("tools.recipes.reading_files"),
  recipe_apply: t("tools.recipes.applying"),
};

/** The progress line of a running mod job, or "". */
export function modProgressText(status: Pick<GameModStatus, "running" | "action" | "done" | "total">): string {
  if (!status.running || !status.action) return "";
  if (status.total > 0) {
    const percent = Math.min(99, Math.floor((status.done / status.total) * 100));
    if (status.action === "check") return t("tools.mods.checking_file_percent", { percent });
    if (status.action === "inspect") return t("tools.mods.reading_mod_percent", { percent });
    if (status.action === "recipe_stage") return t("tools.recipes.reading_files_percent", { percent });
  }
  return ACTION_TEXT[status.action];
}

/** "12 new files, 3 replaced game files". */
export function previewCounts(preview: Pick<GameModPreview, "new" | "replaced" | "shared" | "shared_with">): string[] {
  const lines = [
    tCountPlain("tools.mods.new_files", preview.new),
    tCountPlain("tools.mods.replaced_files", preview.replaced),
  ];
  if (preview.shared) {
    const names = preview.shared_with.join(t("common.list_separator"));
    lines.push(names
      ? tCountPlain("tools.mods.shared_files_with", preview.shared, { names })
      : tCountPlain("tools.mods.shared_files", preview.shared));
  }
  return lines;
}

/** The game folder a mod's files go to, for display. */
export function targetLabel(target: string): string {
  return target ? `${target}/` : t("tools.mods.game_folder");
}

/** Where a mod's files go, for its row: "Into the game folder", "Into www/". */
export function targetText(target: string): string {
  return target ? t("tools.mods.into_folder", { folder: target }) : t("tools.mods.into_game_folder");
}

/** "5 files · 18.4 MB". */
export function modSizeText(mod: Pick<GameMod, "file_count" | "size">): string {
  return `${files(mod.file_count)} · ${formatBytes(mod.size)}`;
}

/** The result line after an update turned mods off: "2 mods were turned off". */
export function turnedOffText(count: number): string {
  return tCountPlain("tools.mods.were_turned_off", count);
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
  if (off) lines.push(tCountPlain("tools.mods.were_turned_off_hint", off));
  if (restoreError) {
    lines.push(restoreError);
  } else if (result.kept_version_target) {
    if (moved) lines.push(t("tools.mods.previous_kept_mods"));
  } else if (!result.removed_old && moved) {
    lines.push(t("tools.mods.moved_to_new"));
  }
  return lines;
}
