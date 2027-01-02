// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test, { mock } from "node:test";
import { followGlide, startScrollGlideTracking } from "./scrollGlide.ts";

let now = 1000;
mock.method(performance, "now", () => now);
const page = new EventTarget();
startScrollGlideTracking(page as unknown as Window);
const send = (name: string) => { page.dispatchEvent(new Event(name)); };
const later = (ms: number) => { now += ms; };

test("the rest of a scroll is ignored until it ends", () => {
  later(1000);
  send("wheel");
  later(10);
  const rest = followGlide();
  for (let frame = 0; frame < 9; frame++) { later(16); send("scroll"); assert.equal(rest(), true); }
  // A scroll after a pause is a new one.
  later(400);
  send("scroll");
  assert.equal(rest(), false);
  later(16);
  send("scroll");
  assert.equal(rest(), false);
});

test("a menu that opens while the page glides, long after the wheel", () => {
  later(1000);
  send("wheel");
  for (let frame = 0; frame < 20; frame++) { later(16); send("scroll"); }
  const rest = followGlide();
  later(16);
  send("scroll");
  assert.equal(rest(), true);
});

test("a menu that opens on a still page closes at the first scroll", () => {
  later(1000);
  const rest = followGlide();
  later(16);
  send("scroll");
  assert.equal(rest(), false);
});

test("a new wheel notch, key, press or touch ends the exception", () => {
  for (const input of ["wheel", "keydown", "pointerdown", "touchmove"]) {
    later(1000);
    send("wheel");
    later(16);
    const rest = followGlide();
    later(16);
    send("scroll");
    assert.equal(rest(), true, input);
    send(input);
    later(16);
    send("scroll");
    assert.equal(rest(), false, input);
  }
});
