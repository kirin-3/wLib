// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  DEFAULT_TAG_POLICY,
  addExclusion,
  automaticTags,
  contributors,
  isDefaultPolicy,
  mergeTags,
  movePreferred,
  normalizePolicy,
  originText,
  preferredOrder,
  removeExclusion,
  sourceStatus,
  tagKey,
  toggleSelected,
  type TagLists,
} from "./tagPolicy.ts";

const lists: TagLists = {
  f95: ["3dcg", "male protagonist"],
  dlsite: ["netorare", "Pure Love"],
  vndb: ["male protagonist", "married heroine"],
  lc: null,
};

test("tag keys ignore case, spaces and punctuation", () => {
  assert.equal(tagKey("Big-Tits"), tagKey("big tits"));
  assert.equal(tagKey("Café"), tagKey("cafe"));
  assert.notEqual(tagKey("純愛"), "");
  assert.notEqual(tagKey("любимое 2"), tagKey("другое 2"));
  assert.notEqual(tagKey("★"), "");
});

test("all sources contribute; the switch gates all but F95", () => {
  assert.deepEqual(contributors(DEFAULT_TAG_POLICY, lists, true), ["f95", "lc", "dlsite", "vndb", "steam", "itch"]);
  assert.deepEqual(contributors(DEFAULT_TAG_POLICY, lists, false), ["f95"]);
  const selected = toggleSelected(DEFAULT_TAG_POLICY, "dlsite", true);
  assert.deepEqual(contributors(selected, lists, false), []);
});

test("a preferred source falls back to the next with tags", () => {
  const policy = normalizePolicy({ mode: "preferred", sources: ["lc", "vndb"], exclude: [] });
  // LC has no list: VNDB gives the tags.
  assert.deepEqual(contributors(policy, lists, true), ["vndb"]);
  assert.deepEqual(automaticTags(lists, policy, true), ["male protagonist", "married heroine"]);
  // With the switch off only F95 is left.
  assert.deepEqual(contributors(policy, lists, false), ["f95"]);
});

test("one tag from two sources stays one tag; exclusions compare by key", () => {
  assert.deepEqual(automaticTags(lists, DEFAULT_TAG_POLICY, true), [
    "3dcg",
    "male protagonist",
    "netorare",
    "Pure Love",
    "married heroine",
  ]);
  const excluded = addExclusion(DEFAULT_TAG_POLICY, "pure-love");
  assert.ok(excluded);
  assert.ok(!automaticTags(lists, excluded, true).includes("Pure Love"));
  assert.equal(addExclusion(DEFAULT_TAG_POLICY, "a, b"), null);
  assert.ok(isDefaultPolicy(removeExclusion(excluded, "Pure Love")));
});

test("removals stay out and additions stay in", () => {
  const merged = mergeTags(lists, toggleSelected(DEFAULT_TAG_POLICY, "f95", true), true, ["3dcg"], ["My Pick"]);
  assert.deepEqual(merged, ["male protagonist", "My Pick"]);
});

test("moving a preferred source keeps every source in the order", () => {
  const moved = movePreferred(DEFAULT_TAG_POLICY, "vndb", -1);
  assert.deepEqual(preferredOrder(moved).slice(0, 4), ["f95", "lc", "vndb", "dlsite"]);
  assert.equal(moved.mode, "preferred");
  assert.equal(movePreferred(moved, "f95", -1), moved);
});

test("source status and origin labels", () => {
  assert.equal(sourceStatus({ has_list: true, tags: ["a"], contributing: true, gated: false }), "gives");
  assert.equal(sourceStatus({ has_list: true, tags: ["a"], contributing: false, gated: false }), "left-out");
  assert.equal(sourceStatus({ has_list: true, tags: ["a"], contributing: false, gated: true }), "gated");
  assert.equal(sourceStatus({ has_list: false, tags: [], contributing: true, gated: false }), "no-list");
  const names = { f95: "F95Zone", vndb: "VNDB", dlsite: "DLsite" };
  assert.equal(originText({ sources: ["f95", "vndb", "dlsite"], personal: false }, names), "From F95Zone, VNDB and DLsite");
  assert.equal(originText({ sources: [], personal: true }, names), "Yours");
});
