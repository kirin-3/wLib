// SPDX-License-Identifier: GPL-3.0-or-later
// After setup hands off to a library workflow, queued browser extension
// requests wait until that workflow lets go: its dialog closes, or the user
// leaves the page it opened.
import type { LibraryActionRelease } from "./onboarding.ts";

export interface HandoffEnv {
  /** Visible modal dialogs. */
  modalCount: () => number;
  currentPath: () => string;
  /** Call `listener` on any DOM or route change; returns the unsubscribe. */
  subscribe: (listener: () => void) => () => void;
  setTimer: (run: () => void, ms: number) => () => void;
}

/** How long a dialog may take to open before the hand-off counts as released. */
export const DIALOG_APPEAR_MS = 1500;

export function waitForRelease(
  release: LibraryActionRelease,
  targetPath: string,
  env: HandoffEnv,
  appearMs = DIALOG_APPEAR_MS,
): Promise<void> {
  if (release === "none") return Promise.resolve();
  return new Promise<void>((resolve) => {
    let seenDialog = false;
    let done = false;
    let stopTimer = () => {};
    let unsubscribe = () => {};
    const finish = () => {
      if (done) return;
      done = true;
      stopTimer();
      unsubscribe();
      resolve();
    };
    const check = () => {
      if (release === "route") {
        if (env.currentPath() !== targetPath) finish();
        return;
      }
      const open = env.modalCount() > 0;
      if (open) {
        seenDialog = true;
        stopTimer();
      } else if (seenDialog) {
        finish();
      }
    };
    unsubscribe = env.subscribe(check);
    if (release === "dialog") {
      // A dialog that never opens (the view refused it) releases at once.
      stopTimer = env.setTimer(() => {
        if (!seenDialog) finish();
      }, appearMs);
    }
    check();
  });
}
