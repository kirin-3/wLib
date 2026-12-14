// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";

import {
  STARTUP_GATE_IDLE_TIMEOUT_MS,
  STARTUP_GATE_MAX_WAIT_MS,
  waitForStartupGate,
} from "./startupGate.ts";

const flushMicrotasks = () => new Promise<void>((resolve) => setImmediate(resolve));

test("startup gate settles after first load succeeds and then one idle callback", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  let resolveLoad!: (value: boolean) => void;
  const firstLoad = new Promise<boolean>((resolve) => {
    resolveLoad = resolve;
  });

  const idleCalls: { callback: () => void; timeout: number | undefined }[] = [];
  let opened = false;
  const gate = waitForStartupGate(firstLoad, {
    requestIdle: (callback, options) => {
      idleCalls.push({ callback, timeout: options?.timeout });
      return idleCalls.length;
    },
  }).then(() => {
    opened = true;
  });

  // Not settled before load finishes or time limit passes.
  t.mock.timers.tick(STARTUP_GATE_MAX_WAIT_MS - 1);
  await flushMicrotasks();
  assert.equal(idleCalls.length, 0);
  assert.equal(opened, false);

  // First load resolves: idle callback is scheduled with 500 ms timeout.
  resolveLoad(true);
  await flushMicrotasks();
  assert.equal(idleCalls.length, 1);
  assert.equal(idleCalls[0]?.timeout, STARTUP_GATE_IDLE_TIMEOUT_MS);
  assert.equal(opened, false);

  // Gate opens once the idle callback fires.
  idleCalls[0]!.callback();
  await gate;
  assert.equal(opened, true);
});

test("startup gate still opens when the first load fails", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  let rejectLoad!: (reason?: unknown) => void;
  const firstLoad = new Promise<boolean>((_resolve, reject) => {
    rejectLoad = reject;
  });

  let idleCallback: (() => void) | null = null;
  let opened = false;
  const gate = waitForStartupGate(firstLoad, {
    requestIdle: (callback) => {
      idleCallback = callback;
      return 1;
    },
  }).then(() => {
    opened = true;
  });

  rejectLoad(new Error("db offline"));
  await flushMicrotasks();
  assert.ok(idleCallback !== null);
  assert.equal(opened, false);

  idleCallback();
  await gate;
  assert.equal(opened, true);
});

test("startup gate opens after the 3 s time limit when first load hangs", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const neverSettles = new Promise<boolean>(() => {});

  const idleCalls: { callback: () => void; timeout: number | undefined }[] = [];
  let opened = false;
  const gate = waitForStartupGate(neverSettles, {
    requestIdle: (callback, options) => {
      idleCalls.push({ callback, timeout: options?.timeout });
      return idleCalls.length;
    },
  }).then(() => {
    opened = true;
  });

  t.mock.timers.tick(STARTUP_GATE_MAX_WAIT_MS - 1);
  await flushMicrotasks();
  assert.equal(idleCalls.length, 0);
  assert.equal(opened, false);

  t.mock.timers.tick(1);
  await flushMicrotasks();
  assert.equal(idleCalls.length, 1);
  assert.equal(idleCalls[0]?.timeout, STARTUP_GATE_IDLE_TIMEOUT_MS);
  assert.equal(opened, false);

  idleCalls[0]!.callback();
  await gate;
  assert.equal(opened, true);
});
