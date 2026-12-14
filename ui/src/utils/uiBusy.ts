// SPDX-License-Identifier: GPL-3.0-or-later

// Counts user work that runs in the page (library batches, imports, bulk
// actions). While any runs, the backend does not freeze the hidden page
// (design D6), so the work can finish while the window is minimized.

type BusyListener = (busy: boolean) => void;

let running = 0;
const listeners = new Set<BusyListener>();

export function isUiBusy(): boolean {
  return running > 0;
}

function notify(): void {
  const busy = isUiBusy();
  for (const listener of [...listeners]) {
    try {
      listener(busy);
    } catch (error) {
      console.error("UI busy listener failed", error);
    }
  }
}

/** Runs `work` and counts it as user work until it settles. */
export async function trackUiWork<T>(work: () => Promise<T>): Promise<T> {
  running++;
  if (running === 1) notify();
  try {
    return await work();
  } finally {
    running--;
    if (running === 0) notify();
  }
}

/** Calls `listener` when the UI becomes busy or idle. Returns an unsubscribe function. */
export function onUiBusyChange(listener: BusyListener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
