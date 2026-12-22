// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { versionSegments } from "./versionText.ts";

const marked = (text: string, versions: (string | null | undefined)[]) =>
  versionSegments(text, versions).map((part) => (part.version ? `[${part.text}]` : part.text)).join("");

test("each known version in a sentence is one segment", () => {
  assert.equal(marked("Made for 0.7, game is 0.8.2", ["0.7", "0.8.2"]), "Made for [0.7], game is [0.8.2]");
  assert.equal(marked("Before the switch from version 0.8.2 to 0.7.5", ["0.8.2", "v0.7.5"]), "Before the switch from version [0.8.2] to [0.7.5]");
  assert.equal(marked("Version v1.0 (beta) skipped", ["v1.0 (beta)"]), "Version [v1.0 (beta)] skipped");
});

test("a part of a longer version or word does not count", () => {
  assert.equal(marked("Made for 1, game is 1.1 and 11", ["1", "1.1"]), "Made for [1], game is [1.1] and 11");
  assert.equal(marked("Turned off after the update to 2.", ["2"]), "Turned off after the update to [2].");
});

test("without versions the text stays whole", () => {
  assert.deepEqual(versionSegments("Made by you", ["", null, undefined]), [{ text: "Made by you", version: false }]);
  assert.deepEqual(versionSegments("", []), []);
});
