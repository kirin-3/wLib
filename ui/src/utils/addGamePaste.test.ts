// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import type { AddGameLookupRow } from "../services/api";
import {
  correctedPasteRow,
  initialPasteRows,
  pasteFinished,
  pasteProblems,
  pasteReady,
  rowNote,
  rowSelectable,
  rowsToSubmit,
} from "./addGamePaste.ts";

const identityRow = (index: number, site: string, id: string, extra: Partial<AddGameLookupRow> = {}): AddGameLookupRow => ({
  index,
  text: `${site}/${id}`,
  kind: "identity",
  identity: { key: `${site}:${id}`, site, id, url: `https://${site}.example/${id}`, label: site, enabled: true },
  existing: null,
  candidate: null,
  ...extra,
});

test("usable links start chosen; repeats, owned, turned-off and bookmarks do not", () => {
  const rows: AddGameLookupRow[] = [
    identityRow(0, "steam", "1"),
    { index: 1, text: "x", kind: "repeat", repeat_of: 0, error: "This link is already in the list." },
    identityRow(2, "vndb", "v2", { existing: { id: 9, title: "Owned" } }),
    { index: 3, text: "b", kind: "bookmark", bookmark: { url: "https://b.example/", host: "b.example" } },
    identityRow(4, "dlsite", "RJ01", { identity: { key: "dlsite:RJ01", site: "dlsite", id: "RJ01", url: "u", label: "DLsite", enabled: false } }),
  ];
  const items = initialPasteRows(rows);
  assert.deepEqual(items.map((item) => item.selected), [true, false, false, false, false]);
  assert.equal(items[2]?.gameId, 9);
  assert.equal(rowNote(items[1]!, "one"), "This link is already in the list.");
  assert.equal(rowNote(items[2]!, "one"), "Already in your library as Owned");
  assert.match(rowNote(items[4]!, "one"), /turned off/);
  assert.equal(rowSelectable(items[3]!, "one"), true);
  assert.equal(rowSelectable(items[3]!, "separate"), false);
  assert.equal(rowSelectable(items[2]!, "one"), false);
});

test("one game: Steam and VNDB together, two same-site works need a choice", () => {
  const items = initialPasteRows([identityRow(0, "steam", "1"), identityRow(1, "vndb", "v2")]);
  assert.equal(pasteReady(items, ""), false, "a grouping must be chosen");
  assert.equal(pasteReady(items, "one"), true);
  assert.deepEqual(rowsToSubmit(items, "one").map((item) => item.row.index), [0, 1]);

  const twoSteam = initialPasteRows([identityRow(0, "steam", "1"), identityRow(1, "steam", "2")]);
  assert.equal(pasteProblems(twoSteam, "one").size, 2);
  assert.equal(pasteReady(twoSteam, "one"), false);
  // Separate games are fine once each has a title.
  for (const item of twoSteam) item.title = "T";
  assert.equal(pasteReady(twoSteam, "separate"), true);
  twoSteam[1]!.selected = false;
  assert.equal(pasteReady(twoSteam, "one"), true);
});

test("one game refuses a site the draft already has", () => {
  const items = initialPasteRows([identityRow(0, "f95", "10")]);
  const problems = pasteProblems(items, "one", [{ site: "f95", id: "11" }]);
  assert.equal(problems.get(0), "This game already has a F95Zone link.");
  assert.equal(pasteProblems(items, "one", [{ site: "f95", id: "10" }]).size, 0);
});

test("separate games need a title per chosen row", () => {
  const items = initialPasteRows([
    identityRow(0, "steam", "1", { candidate: { key: "g", title: "From catalog", sites: ["steam"], score: 1, f95_url: "", lc_url: "", links: [], conflict: null } }),
    identityRow(1, "vndb", "v2"),
  ]);
  assert.equal(items[0]?.title, "From catalog");
  assert.equal(pasteProblems(items, "separate").get(1), "Enter a title.");
  items[1]!.title = "Typed";
  assert.equal(pasteReady(items, "separate"), true);
});

test("a retry sends only the failed row and never a row that was added", () => {
  const items = initialPasteRows([identityRow(0, "steam", "1"), identityRow(1, "vndb", "v2"), identityRow(2, "itch", "a/b")]);
  for (const item of items) item.title = `Game ${item.row.index}`;
  assert.equal(rowsToSubmit(items, "separate").length, 3);
  items[0]!.status = "added";
  items[1]!.status = "added";
  items[2]!.status = "failed";
  assert.deepEqual(rowsToSubmit(items, "separate").map((item) => item.row.index), [2]);
  assert.equal(rowSelectable(items[0]!, "separate"), false);
  assert.equal(pasteFinished(items), false);
  // While a row is saving, the confirm button waits.
  items[2]!.status = "saving";
  assert.equal(pasteReady(items, "separate"), false);
  items[2]!.status = "added";
  assert.equal(pasteFinished(items), true);
  assert.equal(rowsToSubmit(items, "separate").length, 0);
});

test("a confirmed bookmark is sent only for one game", () => {
  const items = initialPasteRows([
    identityRow(0, "steam", "1"),
    { index: 1, text: "b", kind: "bookmark", bookmark: { url: "https://b.example/", host: "b.example" } },
  ]);
  items[1]!.selected = true;
  assert.deepEqual(rowsToSubmit(items, "one").map((item) => item.row.index), [0, 1]);
  assert.deepEqual(rowsToSubmit(items, "separate").map((item) => item.row.index), [0]);
});

test("correcting a failed row preserves the title, rejects repeats and asks again for bookmarks", () => {
  const items = initialPasteRows([identityRow(0, "steam", "1"), identityRow(1, "steam", "2")]);
  items[0]!.status = "added";
  const failed = items[1]!;
  failed.status = "failed";
  failed.title = "My game";
  assert.equal(correctedPasteRow(items, failed, "bad", { success: true, kind: "text" }), "Enter one game link or code.");
  assert.equal(correctedPasteRow(items, failed, "repeat", { success: true, ...items[0]!.row }), "This link is already in the list.");
  const next = correctedPasteRow(items, failed, "https://b.example/", {
    success: true, kind: "bookmark", bookmark: { url: "https://b.example/", host: "b.example" },
  });
  assert.ok(typeof next !== "string");
  assert.equal(next.selected, false);
  assert.equal(next.title, "My game");
  assert.equal(next.row.index, 1);
  assert.equal(items[0]!.status, "added");
});
