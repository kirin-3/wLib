// SPDX-License-Identifier: GPL-3.0-or-later

// With the idle wait (at most STARTUP_GATE_IDLE_TIMEOUT_MS) the delayed work
// starts no later than 3 s after the backend is reachable.
export const STARTUP_GATE_MAX_WAIT_MS = 2500;
export const STARTUP_GATE_IDLE_TIMEOUT_MS = 500;

export type IdleScheduler = (callback: () => void, options?: { timeout?: number }) => number;

export interface StartupGateOptions {
  maxWaitMs?: number | undefined;
  idleTimeoutMs?: number | undefined;
  requestIdle?: IdleScheduler | undefined;
}

const defaultIdleScheduler = (): IdleScheduler => {
  const globalIdle = (globalThis as { requestIdleCallback?: IdleScheduler }).requestIdleCallback;
  if (typeof globalIdle === "function") {
    return (callback, options) => globalIdle(callback, options);
  }
  return (callback) => Number(setTimeout(callback, 0));
};

/**
 * Wait until `firstLoad` settles (success or failure) or `maxWaitMs` passes,
 * then wait one idle period (with `idleTimeoutMs` timeout) so the initial
 * Library render and cover requests go ahead of delayed startup work.
 */
export const waitForStartupGate = (
  firstLoad: Promise<unknown>,
  options: StartupGateOptions = {},
): Promise<void> => {
  const maxWaitMs = options.maxWaitMs ?? STARTUP_GATE_MAX_WAIT_MS;
  const idleTimeoutMs = options.idleTimeoutMs ?? STARTUP_GATE_IDLE_TIMEOUT_MS;
  const scheduleIdle = options.requestIdle ?? defaultIdleScheduler();

  const settledOrTimedOut = new Promise<void>((resolve) => {
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      resolve();
    };
    const timer = setTimeout(finish, maxWaitMs);
    firstLoad.then(finish, finish);
  });

  return settledOrTimedOut.then(
    () =>
      new Promise<void>((resolve) => {
        scheduleIdle(() => resolve(), { timeout: idleTimeoutMs });
      }),
  );
};
