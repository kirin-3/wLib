// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import type { DiscoverFiltersResponse, DiscoverHiddenList, DiscoverStatusResponse } from "../services/api";
import { discoverQuery, defaultDiscoverView, discoverFilterChips } from "./discoverView.ts";
import { gameMatchesFilterSet } from "./libraryFilters.ts";
import {
  createDiscoverLookup,
  discoverFilterView,
  dropFilter,
  filterLinkItems,
  filterLinkName,
  filterMessage,
  handOverFilter,
  libraryFilterSet,
  lookupInLibrary,
  takeFilter,
  type FilterLink,
  type FilterLookup,
} from "./filterLinks.ts";

const link: FilterLink = { page: "discover", target: { kind: "tag", value: "sandbox" }, values: ["Sandbox"] };
const found: FilterLookup = { state: "found", values: ["x"] };

test("the hand-over is taken once, and only by its page", () => {
  assert.equal(takeFilter("discover"), null);
  handOverFilter(link);
  assert.equal(takeFilter("library"), null);
  assert.deepEqual(takeFilter("discover"), link);
  assert.equal(takeFilter("discover"), null);
  handOverFilter(link);
  dropFilter();
  assert.equal(takeFilter("discover"), null);
});

test("messages and link names", () => {
  assert.equal(filterMessage({ kind: "tag", value: "sandbox" }), "Showing games with the tag “sandbox”.");
  assert.equal(filterMessage({ kind: "developer", value: "Studio X" }), "Showing games by “Studio X”.");
  assert.equal(filterMessage({ kind: "engine", value: "Unity" }), "Showing games made with “Unity”.");
  assert.equal(filterLinkName({ kind: "tag", value: "sandbox" }), "sandbox, show games with this tag");
});

test("an entry that is off says why", () => {
  const labels = (library: FilterLookup, discover: FilterLookup) =>
    filterLinkItems(library, discover).map((item) => [item.label, item.disabled]);
  assert.deepEqual(labels(found, found), [["Show in Library", false], ["Search in Discover", false]]);
  assert.deepEqual(labels({ state: "missing" }, { state: "missing" }), [["Not in your library", true], ["Not in Discover", true]]);
  assert.deepEqual(labels(found, { state: "loading" })[1], ["Search in Discover", true]);
  assert.deepEqual(labels(found, { state: "hidden" })[1], ["Hidden in Discover", true]);
  assert.deepEqual(labels(found, { state: "unavailable" })[1], ["Discover is not available", true]);
});

const games = [
  { id: 1, tags: "Big Tits, sandbox", developer: "Studio X", engine: "Unity" },
  { id: 2, tags: ["big-tits"], developer: "STUDIO-X", engine: "unity" },
  { id: 3, tags: "big tits, 日本", developer: "Studio X Team", engine: "" },
  { id: 4, tags: "", developer: " ", engine: "Video" },
];

test("the library lookup finds every spelling", () => {
  assert.deepEqual(lookupInLibrary({ kind: "tag", value: "big-tits" }, games), { state: "found", values: ["Big Tits", "big-tits"] });
  assert.deepEqual(lookupInLibrary({ kind: "tag", value: "日本" }, games), { state: "found", values: ["日本"] });
  assert.deepEqual(lookupInLibrary({ kind: "developer", value: "studio x" }, games), { state: "found", values: ["Studio X", "STUDIO-X"] });
  assert.deepEqual(lookupInLibrary({ kind: "engine", value: "UNITY" }, games), { state: "found", values: ["Unity", "unity"] });
  for (const kind of ["tag", "developer", "engine"] as const) {
    assert.deepEqual(lookupInLibrary({ kind, value: "nothing" }, games), { state: "missing" });
    // A blank value never matches the games without one.
    assert.deepEqual(lookupInLibrary({ kind, value: " " }, games), { state: "missing" });
  }
});

test("the library filter: several spellings match any of them", () => {
  const matching = (kind: "tag" | "developer" | "engine", values: string[]) => {
    const set = libraryFilterSet(kind, values);
    return games.filter((game) => gameMatchesFilterSet(game as unknown as Parameters<typeof gameMatchesFilterSet>[0], set)).map((game) => game.id);
  };
  assert.deepEqual(matching("tag", ["Big Tits", "big-tits"]), [1, 2, 3]);
  assert.equal(libraryFilterSet("tag", ["Big Tits", "big-tits"]).filterTagMatch, "any");
  assert.equal(libraryFilterSet("tag", ["sandbox"]).filterTagMatch, "all");
  assert.deepEqual(matching("developer", ["Studio X"]), [1]);
  assert.deepEqual(matching("developer", ["Studio X", "STUDIO-X"]), [1, 2]);
  assert.deepEqual(matching("engine", ["Video"]), [4]);
});

test("the Discover view keeps only the value, the sort and the pane", () => {
  const view = { ...defaultDiscoverView(), includeTags: ["other"], hideLibrary: true, sort: "title" as const, filtersOpen: false };
  const next = discoverFilterView(view, "developer", ["Studio X"]);
  assert.deepEqual(next, { ...defaultDiscoverView(), includeDevelopers: ["Studio X"], sort: "title", filtersOpen: false });
  assert.deepEqual(discoverQuery(discoverFilterView(view, "engine", ["Unity"]), "").engines, ["Unity"]);
  assert.deepEqual(discoverFilterChips(discoverFilterView(view, "tag", ["sandbox"])).map((chip) => chip.label), ["sandbox"]);
});

const lookup = (options: { status?: DiscoverStatusResponse; hidden?: Partial<DiscoverHiddenList>; fail?: boolean } = {}) => {
  const state = {
    status: options.status ?? { success: true, ready: true, built_at: "1" } as DiscoverStatusResponse,
    fail: options.fail ?? false,
    calls: 0,
  };
  const answer = (): DiscoverFiltersResponse => ({
    success: true,
    tags: [{ key: "bigtits", name: "big tits", count: 3 }],
    engines: [{ name: "Ren'Py", count: 2 }],
  });
  const discover = createDiscoverLookup({
    status: () => Promise.resolve(state.status),
    filters: () => {
      state.calls += 1;
      return Promise.resolve(state.fail ? { success: false, error: "database is locked" } : answer());
    },
    developers: () => Promise.resolve({ success: true, developers: [{ name: "Studio X Team", count: 9 }, { name: "STUDIO-X", count: 1 }] }),
    hidden: () => Promise.resolve({ games: [], developers: [], tags: [], ...options.hidden }),
  });
  return { ...discover, state };
};

test("the Discover lookup gives Discover's spelling", async () => {
  const { lookup: find } = lookup();
  assert.deepEqual(await find({ kind: "tag", value: "Big-Tits" }), { state: "found", values: ["big tits"] });
  assert.deepEqual(await find({ kind: "engine", value: "ren'py" }), { state: "found", values: ["Ren'Py"] });
  // The exact developer among similar ones.
  assert.deepEqual(await find({ kind: "developer", value: "Studio X" }), { state: "found", values: ["STUDIO-X"] });
  assert.deepEqual(await find({ kind: "developer", value: "Studio" }), { state: "missing" });
  assert.deepEqual(await find({ kind: "tag", value: "my own tag" }), { state: "missing" });
  assert.deepEqual(await find({ kind: "tag", value: "!!" }), { state: "missing" });
  assert.deepEqual(await find({ kind: "engine", value: " " }), { state: "missing" });
});

test("a hidden value, and Discover that is off, building or failing", async () => {
  const hiding = lookup({ hidden: { tags: ["Big Tits"], developers: ["studio x"] } }).lookup;
  assert.deepEqual(await hiding({ kind: "tag", value: "big-tits" }), { state: "hidden" });
  assert.deepEqual(await hiding({ kind: "developer", value: "Studio X" }), { state: "hidden" });
  const off = lookup({ status: { success: true, enabled: false, ready: false } }).lookup;
  assert.deepEqual(await off({ kind: "tag", value: "big tits" }), { state: "unavailable" });
  const broken = createDiscoverLookup({
    status: () => Promise.reject(new Error("no bridge")),
    filters: () => Promise.reject(new Error("no bridge")),
    developers: () => Promise.reject(new Error("no bridge")),
    hidden: () => Promise.reject(new Error("no bridge")),
  });
  assert.deepEqual(await broken.lookup({ kind: "engine", value: "Unity" }), { state: "unavailable" });
});

test("the lists are kept until a full refresh or another catalog; a failure is not kept", async () => {
  const { lookup: find, clear, state } = lookup({ fail: true });
  const tag = { kind: "tag", value: "big tits" } as const;
  assert.deepEqual(await find(tag), { state: "unavailable" });
  state.fail = false;
  assert.equal((await find(tag)).state, "found");
  assert.equal((await find({ kind: "engine", value: "Ren'Py" })).state, "found");
  assert.equal(state.calls, 2);
  clear();
  await find(tag);
  assert.equal(state.calls, 3);
  state.status = { success: true, ready: true, built_at: "2" };
  await find(tag);
  await find(tag);
  assert.equal(state.calls, 4);
});
