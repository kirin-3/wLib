// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import { holdBackendEvents } from "./earlyEvents.ts";

test("events of the backend wait until the app listens, in order", () => {
  const target = new EventTarget() as unknown as Window;
  const heard: string[] = [];
  const release = holdBackendEvents(target);
  target.addEventListener("resize", () => heard.push("resize"));
  target.dispatchEvent(new CustomEvent("wlib-launch-error", { detail: { error: "x" } }));
  target.dispatchEvent(new Event("resize"));
  target.dispatchEvent(new Event("wlib-refresh-library"));
  assert.deepEqual(heard, ["resize"]);

  target.addEventListener("wlib-launch-error", (event) => heard.push((event as CustomEvent<{ error: string }>).detail.error));
  target.addEventListener("wlib-refresh-library", () => heard.push("refresh"));
  release();
  assert.deepEqual(heard, ["resize", "x", "refresh"]);
  target.dispatchEvent(new Event("wlib-refresh-library"));
  release();
  assert.deepEqual(heard, ["resize", "x", "refresh", "refresh"]);
  assert.equal(Object.hasOwn(target, "dispatchEvent"), false);
});
