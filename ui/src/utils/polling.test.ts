// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { INACTIVE_POLL_MS, POLL_TICK_MS, pollDelay, startPoller, watchActivation, type ActivationSource } from "./polling.ts";

test("polls slow down only while the window is inactive", () => {
  assert.equal(pollDelay(5000, true, 0), 5000);
  assert.equal(pollDelay(5000, false, 0), INACTIVE_POLL_MS);
  assert.equal(pollDelay(60_000, false, 0), 60_000);
});

test("slow polls that start at different times meet on the same ticks", () => {
  for (const base of [5000, 10_000, 15_000]) {
    for (const now of [1, 730, 2600, 4400, 4999.8, 5000, 123_456.7]) {
      const delay = pollDelay(base, true, now);
      const offTick = (now + delay) % POLL_TICK_MS;
      assert.ok(Math.min(offTick, POLL_TICK_MS - offTick) < 0.001, `${base} ms from ${now}`);
      assert.ok(delay > base - POLL_TICK_MS && delay <= base + 500, `${base} ms from ${now}: ${delay}`);
      assert.ok(delay >= 500, "never twice for one tick");
    }
  }
});

test("a poll that shows progress keeps its own pace", () => {
  assert.equal(pollDelay(500, true, 4321), 500);
  assert.equal(pollDelay(2000, true, 4321), 2000);
});

test("the poller waits between runs, runs now on request, and stops", (t) => {
  t.mock.method(performance, "now", () => 0);
  t.mock.timers.enable({ apis: ["setTimeout"] });
  let runs = 0, active = true;
  const poller = startPoller(() => { runs++; }, () => 5000, () => active);
  t.mock.timers.tick(4999);
  assert.equal(runs, 0);
  t.mock.timers.tick(1);
  assert.equal(runs, 1);
  return Promise.resolve().then(() => {
    active = false;
    t.mock.timers.tick(5000);
    assert.equal(runs, 2, "the delay is chosen when the wait starts");
  }).then(() => new Promise<void>((resolve) => setImmediate(resolve))).then(() => {
    t.mock.timers.tick(INACTIVE_POLL_MS - 1);
    assert.equal(runs, 2, "inactive: waits the long delay");
    poller.runNow();
    assert.equal(runs, 3, "runNow skips the wait");
    poller.stop();
    t.mock.timers.tick(INACTIVE_POLL_MS * 2);
    assert.equal(runs, 3);
  });
});

test("runNow does not start a second run while one is in flight", async () => {
  let runs = 0;
  let finish: () => void = () => {};
  const poller = startPoller(() => { runs++; return new Promise<void>((resolve) => { finish = resolve; }); }, () => 60_000, () => true);
  poller.runNow();
  poller.runNow();
  assert.equal(runs, 1);
  finish();
  poller.stop();
});

class FakeTarget implements ActivationSource {
  private listeners = new Map<string, Set<() => void>>();
  addEventListener(type: string, listener: () => void): void {
    const set = this.listeners.get(type) ?? new Set<() => void>();
    set.add(listener);
    this.listeners.set(type, set);
  }
  removeEventListener(type: string, listener: () => void): void {
    this.listeners.get(type)?.delete(listener);
  }
  fire(type: string): void {
    for (const listener of this.listeners.get(type) ?? []) listener();
  }
  count(): number {
    let total = 0;
    for (const set of this.listeners.values()) total += set.size;
    return total;
  }
}

test("activation fires only after an inactive period", () => {
  const win = new FakeTarget();
  const doc = new FakeTarget();
  let active = true;
  let activations = 0;
  const stop = watchActivation(win, doc, () => active, () => { activations++; });

  win.fire("focus");
  doc.fire("visibilitychange");
  assert.equal(activations, 0, "no inactive period: no activation");

  active = false;
  win.fire("blur");
  active = true;
  win.fire("focus");
  assert.equal(activations, 1, "focus after blur activates");
  doc.fire("visibilitychange");
  assert.equal(activations, 1, "a second active event does not fire again");

  active = false;
  doc.fire("visibilitychange");
  active = true;
  doc.fire("visibilitychange");
  assert.equal(activations, 2, "visible after hidden activates");

  stop();
  assert.equal(win.count() + doc.count(), 0);
});

test("a window that starts inactive activates on its first focus", () => {
  const win = new FakeTarget();
  const doc = new FakeTarget();
  let active = false;
  let activations = 0;
  watchActivation(win, doc, () => active, () => { activations++; });
  active = true;
  win.fire("focus");
  assert.equal(activations, 1);
});

test("the poller runs at once on activation after an inactive period", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const win = new FakeTarget();
  const doc = new FakeTarget();
  let active = true;
  let runs = 0;
  const activation = (callback: () => void) => watchActivation(win, doc, () => active, callback);
  const poller = startPoller(() => { runs++; }, () => 5000, () => active, activation);

  win.fire("focus");
  assert.equal(runs, 0, "no run without a preceding inactive period");
  active = false;
  win.fire("blur");
  active = true;
  win.fire("focus");
  assert.equal(runs, 1, "activation runs the poll at once");
  poller.stop();
  assert.equal(win.count() + doc.count(), 0, "stop removes the activation listener");
});

test("activation during a running poll does not start a second run", () => {
  const win = new FakeTarget();
  const doc = new FakeTarget();
  let active = true;
  let runs = 0;
  let finish: () => void = () => {};
  const activation = (callback: () => void) => watchActivation(win, doc, () => active, callback);
  const poller = startPoller(
    () => { runs++; return new Promise<void>((resolve) => { finish = resolve; }); },
    () => 60_000,
    () => active,
    activation,
  );
  poller.runNow();
  active = false;
  win.fire("blur");
  active = true;
  win.fire("focus");
  assert.equal(runs, 1);
  finish();
  poller.stop();
});
