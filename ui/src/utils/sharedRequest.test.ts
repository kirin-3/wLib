// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { createSharedRequest, shouldInvalidateSharedSettings } from "./sharedRequest.ts";

interface Deferred<T> {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (reason?: unknown) => void;
}

const deferred = <T>(): Deferred<T> => {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
};

test("concurrent callers join an in-flight read and each receives its own clone", async () => {
  const shared = createSharedRequest<{ theme: string; nested: { items: string[] } }>();
  const pending = deferred<{ theme: string; nested: { items: string[] } }>();
  let calls = 0;
  const load = () => {
    calls += 1;
    return pending.promise;
  };

  const first = shared.run(load);
  const second = shared.run(load);
  assert.equal(calls, 1);

  pending.resolve({ theme: "dark", nested: { items: ["a"] } });
  const [a, b] = await Promise.all([first, second]);
  assert.deepEqual(a, { theme: "dark", nested: { items: ["a"] } });
  assert.deepEqual(b, { theme: "dark", nested: { items: ["a"] } });
  assert.notEqual(a, b);
  assert.notEqual(a.nested, b.nested);

  a.theme = "light";
  a.nested.items.push("mutated");
  assert.equal(b.theme, "dark");
  assert.deepEqual(b.nested.items, ["a"]);
});

test("invalidation starts a fresh read while an older read is still running", async () => {
  const shared = createSharedRequest<{ value: string }>();
  const firstPending = deferred<{ value: string }>();
  const secondPending = deferred<{ value: string }>();
  let calls = 0;
  const load = () => {
    calls += 1;
    return calls === 1 ? firstPending.promise : secondPending.promise;
  };

  const first = shared.run(load);
  shared.invalidate();
  const second = shared.run(load);
  const third = shared.run(load);
  assert.equal(calls, 2);

  // Settling the older read does not clear or overwrite the newer shared read.
  firstPending.resolve({ value: "old" });
  assert.deepEqual(await first, { value: "old" });

  const fourth = shared.run(load);
  assert.equal(calls, 2);

  secondPending.resolve({ value: "saved" });
  assert.deepEqual(await second, { value: "saved" });
  assert.deepEqual(await third, { value: "saved" });
  assert.deepEqual(await fourth, { value: "saved" });
});

test("a read after the previous answer always runs again", async () => {
  const shared = createSharedRequest<{ count: number }>();
  let calls = 0;
  const load = async () => ({ count: ++calls });

  const first = await shared.run(load);
  const second = await shared.run(load);
  assert.deepEqual(first, { count: 1 });
  assert.deepEqual(second, { count: 2 });
  assert.equal(calls, 2);
});

test("a failed read is not reused by later callers", async () => {
  const shared = createSharedRequest<{ ok: boolean }>();
  const firstPending = deferred<{ ok: boolean }>();
  let calls = 0;
  const load = () => {
    calls += 1;
    return calls === 1 ? firstPending.promise : Promise.resolve({ ok: true });
  };

  const first = shared.run(load);
  const joined = shared.run(load);
  assert.equal(calls, 1);

  firstPending.reject(new Error("read failed"));
  await assert.rejects(first, /read failed/);
  await assert.rejects(joined, /read failed/);

  const retry = await shared.run(load);
  assert.deepEqual(retry, { ok: true });
  assert.equal(calls, 2);
});

test("only non-get_ bridge methods invalidate shared settings reads", () => {
  assert.equal(shouldInvalidateSharedSettings("get_settings"), false);
  assert.equal(shouldInvalidateSharedSettings("get_games"), false);
  assert.equal(shouldInvalidateSharedSettings("save_settings"), true);
  assert.equal(shouldInvalidateSharedSettings("set_tag_color"), true);
  assert.equal(shouldInvalidateSharedSettings("finish_onboarding"), true);
});
