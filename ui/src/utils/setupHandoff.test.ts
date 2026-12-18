// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import { waitForRelease, type HandoffEnv } from "./setupHandoff.ts";

function fakeEnv(path = "/") {
  const listeners = new Set<() => void>();
  const timers: Array<() => void> = [];
  const state = { modals: 0, path };
  const env: HandoffEnv = {
    modalCount: () => state.modals,
    currentPath: () => state.path,
    subscribe: (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    setTimer: (run) => {
      timers.push(run);
      return () => {
        const index = timers.indexOf(run);
        if (index >= 0) timers.splice(index, 1);
      };
    },
  };
  const emit = () => {
    for (const listener of [...listeners]) listener();
  };
  return { env, state, emit, timers, listeners };
}

const settled = async (promise: Promise<void>): Promise<boolean> => {
  let done = false;
  void promise.then(() => (done = true));
  for (let i = 0; i < 5; i++) await Promise.resolve();
  return done;
};

test("none releases at once", async () => {
  const { env } = fakeEnv();
  assert.equal(await settled(waitForRelease("none", "/", env)), true);
});

test("dialog waits for the dialog to open and close again", async () => {
  const { env, state, emit, listeners } = fakeEnv();
  const waiting = waitForRelease("dialog", "/", env);
  state.modals = 1;
  emit();
  assert.equal(await settled(waiting), false);
  state.modals = 0;
  emit();
  assert.equal(await settled(waiting), true);
  assert.equal(listeners.size, 0);
});

test("a dialog that never opens releases after the timer", async () => {
  const { env, timers } = fakeEnv();
  const waiting = waitForRelease("dialog", "/", env);
  assert.equal(await settled(waiting), false);
  timers[0]?.();
  assert.equal(await settled(waiting), true);
});

test("route waits until the user leaves the opened page", async () => {
  const { env, state, emit } = fakeEnv("/import-export");
  const waiting = waitForRelease("route", "/import-export", env);
  emit();
  assert.equal(await settled(waiting), false);
  state.path = "/";
  emit();
  assert.equal(await settled(waiting), true);
});
