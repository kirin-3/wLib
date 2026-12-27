// SPDX-License-Identifier: GPL-3.0-or-later
import { test } from "node:test";
import assert from "node:assert/strict";
import { addedMessage, isTextTarget, moveOwnItem, ownItems, pastedImages, withOwnOrder } from "./ownScreenshots.ts";

const none = new Set<string>();

test("moves an item among the ones that show", () => {
  assert.deepEqual(moveOwnItem(["a", "b", "c"], none, "c", 0), ["c", "a", "b"]);
  assert.deepEqual(moveOwnItem(["a", "b", "c"], none, "a", 1), ["b", "a", "c"]);
  assert.deepEqual(moveOwnItem(["a", "b", "c"], none, "a", 99), ["b", "c", "a"]);
  assert.equal(moveOwnItem(["a", "b"], none, "a", -1), null);
  assert.equal(moveOwnItem(["a", "b"], none, "x", 1), null);
});

test("a hidden item keeps its place when the others move", () => {
  // "b" waits for its Undo offer: the shown order is a, c, d.
  assert.deepEqual(moveOwnItem(["a", "b", "c", "d"], new Set(["b"]), "d", 0), ["d", "b", "a", "c"]);
  assert.deepEqual(moveOwnItem(["a", "b", "c", "d"], new Set(["b"]), "a", 1), ["c", "b", "a", "d"]);
  assert.equal(moveOwnItem(["a", "b"], new Set(["b"]), "a", 1), null);
  assert.equal(moveOwnItem(["a", "b"], new Set(["b"]), "b", 0), null);
});

test("puts the own images in order and leaves the site images behind them", () => {
  const images = [{ item: "a" }, { item: "b" }, { full: "site" }];
  assert.deepEqual(ownItems(images), ["a", "b"]);
  assert.deepEqual(withOwnOrder(images, ["b", "a"]), [{ item: "b" }, { item: "a" }, { full: "site" }]);
  // An image that the order does not know (just added) is not lost.
  assert.deepEqual(ownItems(withOwnOrder([...images, { item: "c" }], ["b", "a"])), ["b", "a", "c"]);
});

test("reads images from a paste and nothing else", () => {
  const file = (name: string, type: string) => ({ name, type }) as File;
  const files = [file("image.png", "image/png"), file("notes.txt", "text/plain"), file("Game.zip", "application/zip"), file("b.gif", "image/gif")];
  assert.deepEqual(pastedImages({ files } as unknown as DataTransfer).map((item) => item.name), ["image.png", "b.gif"]);
  assert.deepEqual(pastedImages({ files: [] } as unknown as DataTransfer), []);
  assert.deepEqual(pastedImages(null), []);
});

test("a paste into a text field stays there", () => {
  const element = (selector: string, editable = false) => ({
    isContentEditable: editable,
    closest: (wanted: string) => (wanted.split(", ").includes(selector) ? {} : null),
  }) as unknown as EventTarget;
  assert.equal(isTextTarget(element("input")), true);
  assert.equal(isTextTarget(element("textarea")), true);
  assert.equal(isTextTarget(element("div", true)), true);
  assert.equal(isTextTarget(element("button")), false);
  assert.equal(isTextTarget(null), false);
  assert.equal(isTextTarget({} as EventTarget), false);
});

test("says how many were added, how many did not fit and why others were refused", () => {
  assert.deepEqual(addedMessage(1, []), { text: "1 screenshot added.", failed: false });
  assert.deepEqual(addedMessage(4, []), { text: "4 screenshots added.", failed: false });
  const full = { reason: "A game can have at most 50 of your own screenshots.", code: "limit" };
  assert.equal(
    addedMessage(2, [{ name: "c", ...full }, { name: "d", ...full }, { name: "e", ...full }]).text,
    "2 screenshots added. 3 did not fit. A game can have at most 50 of your own screenshots.",
  );
  const bad = { reason: "The file is not a supported image.", code: "failed" };
  assert.deepEqual(addedMessage(3, [{ name: "shot.png", ...bad }]), {
    text: "3 screenshots added. “shot.png” was not added: The file is not a supported image.",
    failed: true,
  });
  assert.match(addedMessage(0, ["1", "2", "3", "4", "5"].map((name) => ({ name, ...bad }))).text, /^“1” .*“3” .* 2 more were not added\.$/);
});
