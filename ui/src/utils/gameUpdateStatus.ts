// SPDX-License-Identifier: GPL-3.0-or-later
// The quiet update line beside the version in Game Detail ("Up to date ·
// checked 2 hours ago") and the text beside the footer's update button.
import { isUpdateSkipped } from "./libraryGames.ts";
import { lastCheckText } from "./updateCheck.ts";
import { hasNewerVersion, normalizeVersion } from "./versionOrder.ts";

export interface GameCheckInput {
  installed: boolean;
  /** The game has a source that an update check can read. */
  canCheck: boolean;
  checksOff: boolean;
  archived: boolean;
  version: string;
  latestVersion: string;
  skippedVersion: string;
  /** `update_checked_at` and `update_check_failed_at` of the game record. */
  checkedAt: string | null | undefined;
  failedAt: string | null | undefined;
}

export type GameCheckState = "current" | "partial" | "failed" | "never" | "no-version" | "archived";

export interface GameCheckLine {
  state: GameCheckState;
  text: string;
  /** The full times and what the text cannot say in a few words. */
  title: string;
}

const timeOf = (value: string | null | undefined): number => {
  const time = Date.parse((value ?? "").trim());
  return Number.isFinite(time) ? time : 0;
};

/**
 * What wLib knows about the game's updates, or null when another part of the
 * dialog says it (a new version, a skipped version, checks turned off) or
 * there is nothing to know (not installed, no source to check). It says "Up to
 * date" only when the last check read every source and found no newer version.
 */
export const gameCheckLine = (game: GameCheckInput, nowMs = Date.now()): GameCheckLine | null => {
  if (!game.installed || !game.canCheck || game.checksOff) return null;
  if (isUpdateSkipped({ latest_version: game.latestVersion, skipped_version: game.skippedVersion })) return null;
  if (hasNewerVersion(game.version, game.latestVersion, "")) {
    return game.archived
      ? { state: "archived", text: "Updates hidden while archived", title: `The latest known version is ${game.latestVersion.trim()}. Change the play status to see updates.` }
      : null;
  }
  const checkedAt = timeOf(game.checkedAt);
  const failedAt = timeOf(game.failedAt);
  const checked = lastCheckText(game.checkedAt, nowMs);
  if (failedAt > checkedAt) {
    const failed = lastCheckText(game.failedAt, nowMs);
    return {
      state: "failed",
      text: `Last check failed ${failed.text}`,
      title: `The check on ${failed.full} failed. ${checkedAt ? `The last good check was on ${checked.full}.` : "No earlier check worked."}`,
    };
  }
  if (!checkedAt) {
    return { state: "never", text: "No update check yet", title: "wLib has no record of an update check for this game." };
  }
  if (failedAt === checkedAt) {
    return {
      state: "partial",
      text: `Partly checked ${checked.text}`,
      title: `Checked on ${checked.full}. One source of this game could not be read, so it can have a newer version.`,
    };
  }
  if (!normalizeVersion(game.latestVersion)) {
    return { state: "no-version", text: `Checked ${checked.text} · no version to compare`, title: `Checked on ${checked.full}. The sources of this game give no version.` };
  }
  return { state: "current", text: `Up to date · checked ${checked.text}`, title: `Checked on ${checked.full}. The latest version is ${game.latestVersion.trim()}.` };
};

const modCount = (count: number): string => (count === 1 ? "1 mod" : `${count} mods`);

/** What stays and what changes when the update is installed: every mod that is on is turned off (docs/game-mods.md). */
export const updateKeepsText = (enabledMods: number): string =>
  enabledMods > 0 ? `Saves are kept. ${modCount(enabledMods)} will be turned off.` : "Saves are kept";

/** The same for a place with more room: also how the mods come back. */
export const updateModsNote = (enabledMods: number): string =>
  enabledMods > 0
    ? `Saves are kept. The update turns off ${modCount(enabledMods)}. You can turn ${enabledMods === 1 ? "it" : "them"} on again in the Mods tab.`
    : "";
