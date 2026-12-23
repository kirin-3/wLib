// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import type { DiscoverHiddenList } from "../services/api";
import {
  developerKey,
  discoverHideItems,
  focusIndexAfterHide,
  hiddenListRows,
  hiddenReasonOf,
  hiddenReasonText,
  hideMessage,
  listWindow,
  searchTags,
  unhideMessage,
  withoutHiddenTags,
} from "./discoverHidden.ts";
import { defaultDiscoverView } from "./discoverView.ts";

const list = (value: Partial<DiscoverHiddenList>): DiscoverHiddenList => ({ games: [], developers: [], tags: [], ...value });
const game = { title: "Echo Park", ids: ["f95:100", "lc:300"] };

test("developer keys ignore case, accents and punctuation, and keep symbol names", () => {
  assert.equal(developerKey("  STUDIO-x! "), "studio x");
  assert.equal(developerKey("Café"), "cafe");
  assert.equal(developerKey("アパタイト"), "アパタイト");
  assert.equal(developerKey("☆★☆"), "☆★☆");
  assert.equal(developerKey(" "), "");
});

test("messages name the entry, and count the games of a developer or tag", () => {
  assert.equal(hideMessage("game", game, 1), "Echo Park is hidden in Discover.");
  assert.equal(hideMessage("developer", "Studio X", 40), "Developer “Studio X” is hidden in Discover (40 games).");
  assert.equal(hideMessage("tag", "netorare", 1), "Tag “netorare” is hidden in Discover (1 game).");
  assert.equal(hideMessage("tag", "netorare", 12345), "Tag “netorare” is hidden in Discover (12,345 games).");
  assert.equal(hideMessage("developer", "Studio X", 40, false), "Developer “Studio X” is already on the Hidden list.");
  assert.equal(unhideMessage("game", game), "Echo Park is no longer on the Hidden list.");
});

test("a hidden card says why, once per reason", () => {
  assert.equal(
    hiddenReasonText([
      { kind: "game", value: "f95:1", label: "A" },
      { kind: "game", value: "dlsite:RJ1", label: "B" },
      { kind: "developer", value: "Studio X", label: "Studio X" },
      { kind: "tag", value: "netorare", label: "netorare" },
    ]),
    "this game, developer Studio X, tag netorare",
  );
});

test("two entries of one game are named apart, and an item finds its reason", () => {
  const card = {
    developer: "",
    hidden: [
      { kind: "game" as const, value: "f95:1", label: "A" },
      { kind: "game" as const, value: "dlsite:RJ1", label: "B" },
    ],
  };
  assert.deepEqual(discoverHideItems(card).map((item) => item.label), ["Unhide game “A”", "Unhide game “B”"]);
  assert.equal(hiddenReasonOf(card, "unhide-1")?.value, "dlsite:RJ1");
  assert.equal(hiddenReasonOf(card, "hide-game"), undefined);
  assert.equal(hiddenReasonOf(card, "unhide-9"), undefined);
});

test("a hidden tag is removed from the filters and the other filters stay", () => {
  const view = { ...defaultDiscoverView(), includeTags: ["sandbox", "big tits"], excludeTags: ["netorare"], hideLibrary: true };
  const next = withoutHiddenTags(view, list({ tags: ["big-tits", "NTR", "Netorare"] }));
  assert.deepEqual([next.includeTags, next.excludeTags, next.hideLibrary], [["sandbox"], [], true]);
  assert.equal(withoutHiddenTags(view, list({ tags: ["other"] })), view);
  assert.equal(withoutHiddenTags(view, list({})), view);
});

test("focus goes to the card in the same place, else the last, else none", () => {
  assert.equal(focusIndexAfterHide(3, 10), 3);
  assert.equal(focusIndexAfterHide(9, 9), 8);
  assert.equal(focusIndexAfterHide(5, 2), 1);
  assert.equal(focusIndexAfterHide(0, 0), null);
});

test("the window lists the newest entry first and searches every word", () => {
  const hidden = list({ games: [{ title: "Echo Park", ids: ["f95:1"] }, { title: "Night Garden", ids: ["lc:2"] }] });
  const rows = (search: string) => hiddenListRows(hidden, "game", search, null, (entry) => entry.ids.join()).map((row) => [row.type, row.name, row.detail]);
  assert.deepEqual(rows(""), [["entry", "Night Garden", "lc:2"], ["entry", "Echo Park", "f95:1"]]);
  assert.deepEqual(rows("park ECHO"), [["entry", "Echo Park", "f95:1"]]);
  assert.deepEqual(rows("nothing"), []);
});

test("a developer search also lists catalog results and marks the hidden ones", () => {
  const hidden = list({ developers: ["Studio X", "Other"] });
  const results = [{ name: "STUDIO X", count: 12 }, { name: "Studio Y", count: 1 }];
  const rows = hiddenListRows(hidden, "developer", "studio", results, () => "");
  assert.deepEqual(rows.map((row) => [row.type, row.name, row.detail, row.hidden]), [
    ["heading", "On the Hidden list", "", undefined],
    ["entry", "Studio X", "", undefined],
    ["heading", "In the catalog", "", undefined],
    ["result", "STUDIO X", "12 games", true],
    ["result", "Studio Y", "1 game", false],
  ]);
  assert.equal(new Set(rows.map((row) => row.key)).size, rows.length);
  assert.equal(hiddenListRows(hidden, "developer", "zz", null, () => "").at(-1)?.name, "Searching…");
  assert.equal(hiddenListRows(hidden, "developer", "zz", [], () => "").at(-1)?.name, "No developers found in the catalog");
  assert.deepEqual(hiddenListRows(hidden, "developer", "", results, () => "").map((row) => row.type), ["entry", "entry"]);
});

test("a name hidden from the results stays in its row until the search changes", () => {
  const results = [{ name: "Studio D", count: 3 }, { name: "Studio B", count: 1 }];
  const rows = (developers: string[], justHidden: string[]) =>
    hiddenListRows(list({ developers }), "developer", "studio", results, () => "", justHidden).map((row) => [row.type, row.name, row.hidden]);
  const before = rows([], []);
  const after = rows(["Studio D"], ["Studio D"]);
  assert.deepEqual(after.map((row) => row.slice(0, 2)), before.map((row) => row.slice(0, 2)));
  assert.deepEqual(after[1], ["result", "Studio D", true]);
  assert.deepEqual(rows(["Studio D"], [])[1], ["entry", "Studio D", undefined]);
  // Without a search text the list shows every entry.
  assert.equal(hiddenListRows(list({ developers: ["Studio D"] }), "developer", "", [], () => "", ["Studio D"]).length, 1);
});

test("a failed catalog search does not say that nothing was found", () => {
  assert.match(hiddenListRows(list({}), "developer", "zz", "error", () => "").at(-1)?.name ?? "", /^Could not search the catalog/);
});

test("tag search gives the most used tags first", () => {
  const tags = [{ name: "sandbox", count: 5 }, { name: "big tits", count: 9 }, { name: "big ass", count: 20 }];
  assert.deepEqual(searchTags(tags, "BIG").map((tag) => tag.name), ["big ass", "big tits"]);
  assert.deepEqual(searchTags(tags, "big", 1).map((tag) => tag.name), ["big ass"]);
  assert.deepEqual(searchTags(tags, " "), []);
});

test("only the rows near the visible part are in the page", () => {
  assert.deepEqual(listWindow(0, 500, 50, 5000), { start: 0, end: 16 });
  assert.deepEqual(listWindow(100_000, 500, 50, 5000), { start: 1994, end: 2016 });
  assert.deepEqual(listWindow(1_000_000, 500, 50, 5000), { start: 5000, end: 5000 });
  assert.deepEqual(listWindow(0, 500, 0, 5000), { start: 0, end: 30 });
  assert.deepEqual(listWindow(0, 500, 50, 3), { start: 0, end: 3 });
});
