// SPDX-License-Identifier: GPL-3.0-or-later

// Each status poll is a bridge round trip that wakes Python, Qt and the
// renderer, so polls slow down while nobody looks at the window. A slow poll,
// not a stopped one, keeps the app working if focus reporting is wrong.
export const INACTIVE_POLL_MS = 30_000;

export function windowActive(): boolean {
  if (typeof document === "undefined") return true;
  return document.visibilityState === "visible" && document.hasFocus();
}

// Slow polls run on shared ticks. Each poll on its own time would wake Python,
// Qt and the renderer again; together they wake them once.
export const POLL_TICK_MS = 5000;
// A timer can fire a moment before its tick. The next wait must not end there.
const EARLY_MS = 500;

export function pollDelay(baseMs: number, active: boolean, now = performance.now()): number {
  const delay = active ? baseMs : Math.max(baseMs, INACTIVE_POLL_MS);
  if (delay < POLL_TICK_MS) return delay;
  const early = delay - (now % POLL_TICK_MS);
  return early < EARLY_MS ? early + POLL_TICK_MS : early;
}

/** Adds and removes an event listener (a window or a document). */
export interface ActivationSource {
  addEventListener(type: string, listener: () => void): void;
  removeEventListener(type: string, listener: () => void): void;
}

/**
 * Calls `onActivated` when the window becomes active (focus, or the page
 * becoming visible) after an inactive period (blur, hidden, or inactive at
 * the start). Returns a function that removes the listeners.
 */
export function watchActivation(
  win: ActivationSource,
  doc: ActivationSource,
  isActive: () => boolean,
  onActivated: () => void,
): () => void {
  let inactive = !isActive();
  const check = () => {
    if (!isActive()) {
      inactive = true;
      return;
    }
    if (!inactive) return;
    inactive = false;
    onActivated();
  };
  win.addEventListener("focus", check);
  win.addEventListener("blur", check);
  doc.addEventListener("visibilitychange", check);
  return () => {
    win.removeEventListener("focus", check);
    win.removeEventListener("blur", check);
    doc.removeEventListener("visibilitychange", check);
  };
}

export type ActivationSubscribe = (callback: () => void) => () => void;

const activationCallbacks = new Set<() => void>();
let stopActivationWatch: (() => void) | null = null;

/**
 * Calls `callback` each time the window becomes active after an inactive
 * period (design D7): the "current data after hidden" signal. Returns an
 * unsubscribe function. Without a browser window it does nothing.
 */
export const onWindowActivated: ActivationSubscribe = (callback) => {
  if (typeof window === "undefined" || typeof document === "undefined") return () => {};
  activationCallbacks.add(callback);
  stopActivationWatch ??= watchActivation(window, document, windowActive, () => {
    for (const run of [...activationCallbacks]) {
      try {
        run();
      } catch (error) {
        console.error("Window activation handler failed", error);
      }
    }
  });
  return () => {
    activationCallbacks.delete(callback);
    if (activationCallbacks.size === 0 && stopActivationWatch) {
      stopActivationWatch();
      stopActivationWatch = null;
    }
  };
};

export interface Poller {
  /** Polls now, unless a poll is already running, and restarts the wait. */
  runNow(): void;
  stop(): void;
}

/**
 * Runs `task` repeatedly, waiting `baseMs()` between runs (longer while the
 * window is inactive). It also runs at once when the window becomes active
 * after an inactive period, so the view is current without a reload.
 */
export function startPoller(
  task: () => unknown,
  baseMs: () => number,
  isActive: () => boolean = windowActive,
  activation: ActivationSubscribe = onWindowActivated,
): Poller {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let running = false;
  let stopped = false;
  let unsubscribe: () => void = () => {};
  const schedule = () => {
    if (stopped) return;
    timer = setTimeout(run, pollDelay(baseMs(), isActive()));
  };
  const run = async () => {
    timer = undefined;
    if (running || stopped) return;
    running = true;
    try {
      await task();
    } catch (error) {
      console.error("Poll failed", error);
    } finally {
      running = false;
      schedule();
    }
  };
  const runNow = () => {
    if (stopped || running) return;
    if (timer) clearTimeout(timer);
    void run();
  };
  schedule();
  unsubscribe = activation(runNow);
  return {
    runNow,
    stop() {
      stopped = true;
      if (timer) clearTimeout(timer);
      timer = undefined;
      unsubscribe();
    },
  };
}
