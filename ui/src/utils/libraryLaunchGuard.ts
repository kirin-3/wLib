// SPDX-License-Identifier: GPL-3.0-or-later
// Pure helpers for protecting the Play/Stop toggle from accidental double-presses
// and for building the Stop confirmation prompt and controller X hint.
import { t } from "../i18n/index.ts";
import { isInstalled } from "./libraryGames.ts";

/** Milliseconds after a launch starts during which a second Play/Stop press is ignored. */
export const LAUNCH_STOP_GUARD_MS = 1500;

export interface LaunchGuard {
  recordLaunch: (gameId: number) => void;
  isGuarded: (gameId: number) => boolean;
  clear: (gameId: number) => void;
  reset: () => void;
}

export function createLaunchGuard(
  windowMs: number = LAUNCH_STOP_GUARD_MS,
  now: () => number = () => Date.now(),
): LaunchGuard {
  const launchedAt = new Map<number, number>();

  const prune = (current: number) => {
    for (const [id, started] of launchedAt) {
      if (current - started >= windowMs || current < started) {
        launchedAt.delete(id);
      }
    }
  };

  return {
    recordLaunch(gameId: number) {
      const current = now();
      prune(current);
      launchedAt.set(gameId, current);
    },
    isGuarded(gameId: number): boolean {
      const started = launchedAt.get(gameId);
      if (started === undefined) return false;
      const elapsed = now() - started;
      if (elapsed >= windowMs || elapsed < 0) {
        launchedAt.delete(gameId);
        return false;
      }
      return true;
    },
    clear(gameId: number) {
      launchedAt.delete(gameId);
    },
    reset() {
      launchedAt.clear();
    },
  };
}

export interface StopGameConfirmOptions {
  title: string;
  message: string;
  confirmLabel: string;
  cancelLabel: string;
  danger: true;
}

export function stopGameConfirmOptions(title?: string | null): StopGameConfirmOptions {
  const label = (title ?? "").trim();
  return {
    title: t("library.launch.stop_game.title"),
    message: label ? t("library.launch.stop_game.message", { label }) : t("library.launch.stop_game.message_unnamed"),
    confirmLabel: t("library.launch.stop_game.confirm_button"),
    cancelLabel: t("common.button.cancel"),
    danger: true,
  };
}

export function focusedGameActionHint(
  game: { id: number; exe_path?: string | null | undefined } | null | undefined,
  runningIds: ReadonlySet<number>,
): string {
  if (!game) return t("library.card.play");
  if (!isInstalled({ exe_path: game.exe_path ?? "" })) return t("library.card.set_up");
  if (runningIds.has(game.id)) return t("library.card.stop");
  return t("library.card.play");
}
