// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { discoverCountText, mergeTasteTags, nextTasteChoice, reasonText, tasteChoiceOf, tasteIsEmpty, tasteTiles } from "./discoverTaste.ts";
import { defaultDiscoverView, discoverQuery, normalizeDiscoverView } from "./discoverView.ts";
import { discoverCardDate } from "./discoverFacts.ts";
import { applySavedSearch, matchesSavedSearch, savedFiltersOf } from "./discoverSearches.ts";
import { EMPTY_HIDDEN_LIST } from "./discoverHidden.ts";
import type { DiscoverCard } from "../services/api.ts";

const none = new Set<string>();

test("each kind of reason has its own words", () => {
  assert.equal(reasonText({ kind: "liked", title: "Game X", tags: [] }), "Because you liked Game X");
  assert.equal(reasonText({ kind: "played", title: "Game Y", tags: [] }), "Because you played Game Y");
  assert.equal(reasonText({ kind: "developer", title: "Game Z", tags: [] }), "By the developer of Game Z");
  assert.equal(reasonText({ kind: "tags", title: "", tags: ["strategy", "turn based combat", "3dcg"] }), "Strategy · Turn based combat · 3dcg");
  assert.equal(reasonText({ kind: "tags", title: "", tags: ["strategy"] }), "Strategy");
  assert.equal(reasonText(undefined), "");
});

test("a long title stays whole: the card cuts the line and shows the text on hover", () => {
  const title = "A".repeat(300);
  assert.equal(reasonText({ kind: "liked", title, tags: [] }), `Because you liked ${title}`);
});

test("the count says that For you leaves out the user's games", () => {
  assert.equal(discoverCountText(31204, 12, true), "31,204 games · without your games · 12 hidden");
  assert.equal(discoverCountText(1, 0, true), "1 game · without your games");
  assert.equal(discoverCountText(31204, 12, false), "31,204 games · 12 hidden");
  assert.equal(discoverCountText(0, 0, false), "0 games");
});

test("a tag is boosted, ignored or normal, in any spelling", () => {
  const taste = { boost: ["Turn-Based Combat"], ignore: ["sandbox"] };
  assert.equal(tasteChoiceOf(taste, "turn based combat"), "boost");
  assert.equal(tasteChoiceOf(taste, "Sandbox"), "ignore");
  assert.equal(tasteChoiceOf(taste, "rpg"), "normal");
  assert.equal(tasteIsEmpty(taste), false);
  assert.equal(tasteIsEmpty({ boost: [], ignore: [] }), true);
});

test("a second click takes a choice back; the other button changes it", () => {
  assert.equal(nextTasteChoice("normal", "boost"), "boost");
  assert.equal(nextTasteChoice("boost", "boost"), "normal");
  assert.equal(nextTasteChoice("boost", "ignore"), "ignore");
  assert.equal(nextTasteChoice("ignore", "ignore"), "normal");
});

const strongest = [
  { key: "strategy", name: "strategy", strength: 1 },
  { key: "sandbox", name: "sandbox", strength: 0.333 },
  { key: "netorare", name: "netorare", strength: 0.2 },
  { key: "horror", name: "horror", strength: 0 },
];
const catalog = [{ name: "sandbox", count: 900 }, { name: "sandbox building", count: 2000 }, { name: "horror", count: 40 }, { name: "netorare", count: 70 }];

test("the tiles keep the order of the taste and leave out hidden tags", () => {
  const tiles = tasteTiles(strongest, { boost: ["strategy"], ignore: ["horror"] }, catalog, new Set(["netorare"]), "  ");
  assert.deepEqual(tiles.map((tile) => [tile.name, tile.percent, tile.state]), [["strategy", 100, "Boosted"], ["sandbox", 33, ""], ["horror", 0, "Ignored"]]);
  assert.equal(tiles[0]?.label, "strategy, boosted, strength 100%");
  assert.equal(tiles[1]?.label, "sandbox, strength 33%");
});

test("a search finds every catalog tag, also one that no game of the user has", () => {
  const tiles = tasteTiles(strongest, { boost: [], ignore: [] }, catalog, new Set(["netorare"]), "sandbox");
  assert.deepEqual(tiles.map((tile) => [tile.name, tile.percent]), [["sandbox building", null], ["sandbox", 33]]);
  assert.equal(tiles[0]?.label, "sandbox building");
  assert.deepEqual(tasteTiles(strongest, { boost: [], ignore: [] }, catalog, new Set(["netorare"]), "netorare"), []);
});

test("a taste of one tag", () => {
  assert.equal(tasteTiles(strongest.slice(0, 1), { boost: [], ignore: [] }, [], none, "").length, 1);
});

test("after a change each tile keeps its place and new ones go last", () => {
  const merged = mergeTasteTags(strongest.slice(0, 3), [
    { key: "sandbox", name: "sandbox", strength: 1 },
    { key: "rpg", name: "rpg", strength: 0.9 },
    { key: "strategy", name: "strategy", strength: 0.5 },
  ]);
  assert.deepEqual(merged.map((tag) => [tag.key, tag.strength]), [["strategy", 0.5], ["sandbox", 1], ["netorare", 0], ["rpg", 0.9]]);
});

test("a saved search and the stored view keep the sort; an unknown sort is the default", () => {
  const view = { ...defaultDiscoverView(), sort: "for_you" as const, statuses: ["completed" as const] };
  const entry = { name: "Mine", search: "", filters: savedFiltersOf(view) };
  const loaded = applySavedSearch(defaultDiscoverView(), entry, EMPTY_HIDDEN_LIST);
  assert.equal(loaded.sort, "for_you");
  assert.deepEqual(loaded.statuses, ["completed"]);
  assert.equal(matchesSavedSearch(entry, loaded, "", EMPTY_HIDDEN_LIST), true);
  const stored = { version: 1, ...defaultDiscoverView(), sort: "for_you" };
  assert.equal(normalizeDiscoverView(stored).sort, "for_you");
  assert.equal(normalizeDiscoverView({ ...stored, sort: "from_a_newer_wlib" }).sort, "updated");
  const query = discoverQuery(normalizeDiscoverView(stored), "");
  assert.equal(query.sort, "for_you");
  assert.equal("ranking" in query, false);
});

test("a For you card shows its last update", () => {
  const card = { updated_ts: Date.parse("2026-12-20T00:00:00Z") / 1000, released_at: "2020-01-01" } as DiscoverCard;
  assert.equal(discoverCardDate(card, "for_you", Date.parse("2026-12-25T00:00:00Z"))?.kind, "updated");
});
