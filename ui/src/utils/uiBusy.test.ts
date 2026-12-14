// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { isUiBusy, onUiBusyChange, trackUiWork } from "./uiBusy.ts";

test("nested work keeps the UI busy until the last one settles", async () => {
  const changes: boolean[] = [];
  const stop = onUiBusyChange((busy) => changes.push(busy));
  let finishOuter: () => void = () => {};
  let failInner: (error: Error) => void = () => {};
  const outer = trackUiWork(() => new Promise<void>((resolve) => { finishOuter = resolve; }));
  const inner = trackUiWork(() => new Promise<void>((_resolve, reject) => { failInner = reject; }));
  assert.equal(isUiBusy(), true);
  failInner(new Error("bulk action failed"));
  await assert.rejects(inner);
  assert.equal(isUiBusy(), true, "a failed inner run still leaves the outer one");
  finishOuter();
  await outer;
  assert.equal(isUiBusy(), false);
  assert.deepEqual(changes, [true, false], "one change per busy period");
  stop();
});
