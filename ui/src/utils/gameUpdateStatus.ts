// SPDX-License-Identifier: GPL-3.0-or-later
// The quiet update line beside the version in Game Detail ("Up to date ·
// checked 2 hours ago") and the text beside the footer's update button.
import { t, tCountPlain } from "../i18n/index.ts";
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
  const version = game.latestVersion.trim();
  if (hasNewerVersion(game.version, game.latestVersion, "")) {
    return game.archived
      ? { state: "archived", text: t("game.check.archived"), title: t("game.check.archived_hint", { version }) }
      : null;
  }
  const checkedAt = timeOf(game.checkedAt);
  const failedAt = timeOf(game.failedAt);
  const checked = lastCheckText(game.checkedAt, nowMs);
  if (failedAt > checkedAt) {
    const failed = lastCheckText(game.failedAt, nowMs);
    return {
      state: "failed",
      text: t("game.check.failed", { ago: failed.text }),
      title: checkedAt
        ? t("game.check.failed_hint", { time: failed.full, earlier: checked.full })
        : t("game.check.failed_never_hint", { time: failed.full }),
    };
  }
  if (!checkedAt) {
    return { state: "never", text: t("game.check.never"), title: t("game.check.never_hint") };
  }
  if (failedAt === checkedAt) {
    return {
      state: "partial",
      text: t("game.check.partly", { ago: checked.text }),
      title: t("game.check.partly_hint", { time: checked.full }),
    };
  }
  if (!normalizeVersion(game.latestVersion)) {
    return { state: "no-version", text: t("game.check.no_version", { ago: checked.text }), title: t("game.check.no_version_hint", { time: checked.full }) };
  }
  return { state: "current", text: t("game.check.current", { ago: checked.text }), title: t("game.check.current_hint", { time: checked.full, version }) };
};

/** What stays and what changes when the update is installed: every mod that is on is turned off (docs/game-mods.md). */
export const updateKeepsText = (enabledMods: number): string =>
  enabledMods > 0 ? tCountPlain("game.update.mods_off", enabledMods) : t("game.update.saves_kept");

/** The same for a place with more room: also how the mods come back. */
export const updateModsNote = (enabledMods: number): string =>
  enabledMods > 0
    ? tCountPlain("game.update.mods_note", enabledMods)
    : "";
