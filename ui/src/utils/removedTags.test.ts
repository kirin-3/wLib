// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { removedTagsMessage, restoreTag, type RemovedTag } from "./removedTags.ts";

const remove = (tags: string[], tag: string): { tags: string[]; removed: RemovedTag } => ({
  tags: tags.filter((item) => item !== tag),
  removed: { tag, before: tags },
});

test("a removed tag comes back in its place", () => {
  const all = ["a", "b", "c", "d"];
  for (const tag of all) {
    const { tags, removed } = remove(all, tag);
    assert.deepEqual(restoreTag(tags, removed), all);
  }
});

test("tags removed one after the other come back in reverse order", () => {
  const all = ["a", "b", "c", "d"];
  let tags = all;
  const stack: RemovedTag[] = [];
  for (const tag of ["b", "a", "c"]) {
    const step = remove(tags, tag);
    tags = step.tags;
    stack.push(step.removed);
  }
  assert.deepEqual(tags, ["d"]);
  while (stack.length) tags = restoreTag(tags, stack.pop()!);
  assert.deepEqual(tags, all);
});

test("other changes since the removal stay", () => {
  const { removed } = remove(["a", "b", "c"], "b");
  // A new tag at the end, and the neighbor is gone.
  assert.deepEqual(restoreTag(["a", "c", "new"], removed), ["a", "b", "c", "new"]);
  assert.deepEqual(restoreTag(["c", "new"], removed), ["b", "c", "new"]);
  assert.deepEqual(restoreTag([], removed), ["b"]);
  // Already back (added by hand or by a source): no second copy.
  assert.deepEqual(restoreTag(["c", "b"], removed), ["c", "b"]);
});

test("the message names the tag that Undo brings back", () => {
  assert.equal(removedTagsMessage([]), "");
  assert.equal(removedTagsMessage([{ tag: "rpg" }]), "Removed the tag “rpg”.");
  assert.equal(removedTagsMessage([{ tag: "rpg" }, { tag: "3dcg" }]), "Removed 2 tags. Undo brings back “3dcg” first.");
});
