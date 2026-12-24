// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { crossesRow, directionalCandidates, pickNext, primaryCandidate, focusCandidates } from "./spatialFocus.ts";
const rect = (left: number, top: number) => ({ left, top, right: left + 10, bottom: top + 10 });
test("moves in a grid and stays at the edge", () => {
  const center = rect(20, 20), up = rect(20, 0), down = rect(20, 40), left = rect(0, 20), right = rect(40, 20);
  const all = [up, down, left, right];
  assert.equal(pickNext(center, all, "up"), up);
  assert.equal(pickNext(center, all, "down"), down);
  assert.equal(pickNext(center, all, "left"), left);
  assert.equal(pickNext(center, all, "right"), right);
  assert.equal(pickNext(right, [center], "right"), null);
});
test("a move up or down that jumps over a row crosses it", () => {
  const sort = rect(300, 0), row = rect(0, 20), card = rect(300, 40);
  assert.equal(crossesRow(sort, card, row), true);
  assert.equal(crossesRow(card, sort, row), true);
  assert.equal(crossesRow(card, rect(300, 80), row), false);
  assert.equal(crossesRow(rect(0, 0), sort, row), false);
  assert.equal(crossesRow(sort, row, row), false);
});
test("prefers aligned controls and the marked initial focus", () => {
  const row = rect(0, 0), aligned = rect(30, 0), diagonal = rect(20, 20);
  assert.equal(pickNext(row, [diagonal, aligned], "right"), aligned);
  const options = [{ primary: false }, { primary: true }];
  assert.equal(primaryCandidate(options), options[1]);
  assert.equal(primaryCandidate([options[0]!]), options[0]);
  assert.equal(primaryCandidate([]), null);
});
test("a wide adjacent input wins over a diagonally closer button", () => {
  const browse = { left: 787, right: 871, top: 357, bottom: 397 };
  const input = { left: 329, right: 779, top: 357, bottom: 397 };
  const cancel = { left: 710, right: 806, top: 437, bottom: 477 };
  assert.equal(pickNext(browse, [cancel, input], "left"), input);
});

test("an opened wide row of options wins over the next section toggle below", () => {
  // Game details (real layout): a narrow section toggle, the opened section's
  // full-width mode row and the next section's toggle further down.
  const toggle = { left: 217, right: 425, top: 362, bottom: 398 };
  const modes = { left: 217, right: 1063, top: 464, bottom: 501 };
  const nextToggle = { left: 217, right: 471, top: 836, bottom: 872 };
  assert.equal(pickNext(toggle, [nextToggle, modes], "down"), modes);
  const tracking = { left: 217, right: 471, top: 422, bottom: 458 };
  const version = { left: 217, right: 1063, top: 546, bottom: 582 };
  const downloads = { left: 217, right: 416, top: 856, bottom: 892 };
  assert.equal(pickNext(tracking, [downloads, version], "down"), version);
  // Within one row the control in line still wins.
  const below = { left: 0, right: 200, top: 140, bottom: 170 };
  const beside = { left: 600, right: 800, top: 140, bottom: 170 };
  assert.equal(pickNext({ left: 0, right: 200, top: 0, bottom: 30 }, [beside, below], "down"), below);
});
test("a full-width field below wins over a nearer button off to the side", () => {
  // Add game: Ownership, the sticky footer's Cancel button (overlapping, off
  // center) and the next full-width field below.
  const ownership = { left: 409, right: 871, top: 604, bottom: 641 };
  const cancel = { left: 667, right: 742, top: 635, bottom: 671 };
  const developer = { left: 409, right: 871, top: 711, bottom: 749 };
  assert.equal(pickNext(ownership, [cancel, developer], "down"), developer);
  // The lookup field: two half-width bookmark fields, then the title field.
  const lookup = { left: 409, right: 871, top: 212, bottom: 250 };
  const url = { left: 409, right: 636, top: 344, bottom: 382 };
  const label = { left: 644, right: 805, top: 344, bottom: 382 };
  const title = { left: 409, right: 871, top: 428, bottom: 466 };
  assert.equal(pickNext(lookup, [url, label, title], "down"), title);
});

test("visible toast controls are directional focus candidates", () => {
  const button = { getClientRects: () => [1], matches: () => false, closest: () => null };
  const root = { querySelectorAll: () => [button] };
  Object.assign(globalThis, { getComputedStyle: () => ({ visibility: "visible" }) });
  assert.deepEqual(focusCandidates(root as unknown as HTMLElement), [button]);
});

test("keyboard-only skip controls are no directional focus candidates", () => {
  const button = { getClientRects: () => [1], matches: () => false, closest: () => null };
  const skip = { getClientRects: () => [1], matches: (selector: string) => selector.includes("[data-controller-skip]"), closest: () => null };
  const root = { querySelectorAll: () => [skip, button] };
  Object.assign(globalThis, { getComputedStyle: () => ({ visibility: "visible" }) });
  assert.deepEqual(focusCandidates(root as unknown as HTMLElement), [button]);
});

test("a focusable wrapper of the focused control is never a direction target", () => {
  // Game details: a link in a Sources row, its row's button far to the right,
  // and a focusable scroll region that holds both.
  type Node = { name: string; children: Node[]; contains(other: Node): boolean };
  const node = (name: string, children: Node[] = []): Node => ({
    name,
    children,
    contains(other) { return other === this || this.children.some(child => child.contains(other)); },
  });
  const link = node("link"), button = node("Make primary"), region = node("region", [link, button]);
  assert.deepEqual(directionalCandidates(link, [region, link, button]).map(item => item.name), ["Make primary"]);
  // Without the filter the wrapper would win: its box starts behind the link.
  const linkBox = { left: 290, top: 576, right: 393, bottom: 612 };
  const regionBox = { left: 217, top: 265, right: 1063, bottom: 1235 };
  const buttonBox = { left: 868, top: 576, right: 972, bottom: 612 };
  assert.equal(pickNext(linkBox, [regionBox, buttonBox], "right"), regionBox);
  assert.equal(pickNext(linkBox, [buttonBox], "right"), buttonBox);
  // The wrapper itself still moves focus to what it holds.
  assert.deepEqual(directionalCandidates(region, [region, link, button]).map(item => item.name), ["link", "Make primary"]);
});
