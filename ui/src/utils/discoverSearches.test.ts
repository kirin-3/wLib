// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import type { DiscoverHiddenList, DiscoverSavedSearch } from "../services/api";
import {
  activeSavedSearch,
  applySavedSearch,
  discoverIsNeutral,
  findSavedSearch,
  matchesSavedSearch,
  savedFiltersOf,
  savedSearchMenuItems,
  savedSearchText,
  updatedFilters,
  type SavedFilters,
} from "./discoverSearches.ts";
import { defaultDiscoverView, includeSite, normalizeDiscoverView, toggleEngine, type DiscoverViewState } from "./discoverView.ts";

const none: DiscoverHiddenList = { games: [], developers: [], tags: [] };
const hiding = (...tags: string[]): DiscoverHiddenList => ({ ...none, tags });
const entry = (name: string, filters: SavedFilters = {}, search = ""): DiscoverSavedSearch => ({ name, search, filters });
const full: DiscoverViewState = {
  ...defaultDiscoverView(),
  includeSites: ["vndb", "f95"],
  excludeSites: ["steam"],
  includeTags: ["Big Tits", "sandbox"],
  excludeTags: ["ntr"],
  tagMatch: "any",
  statuses: ["completed"],
  includeEngines: ["Ren'Py"],
  includeLanguages: ["English", "Korean"],
  unknownLanguage: true,
  includeDevelopers: ["Studio X"],
  minRating: "4.5",
  newOnly: true,
  hideLibrary: true,
  sort: "rating",
};

test("saving and loading gives the same view, and the pane stays as it is", () => {
  const saved = JSON.parse(JSON.stringify(entry("My VNs", savedFiltersOf(full), "academy"))) as DiscoverSavedSearch;
  const pane = { ...defaultDiscoverView(), filtersOpen: false, sections: { ...defaultDiscoverView().sections, tags: false } };
  const loaded = applySavedSearch({ ...pane, includeTags: ["other"] }, saved, none);
  assert.deepEqual(loaded, { ...full, filtersOpen: false, sections: pane.sections });
  assert.ok(matchesSavedSearch(saved, loaded, " academy ", none));
});

test("an entry holds only the filters that are set, and the sort", () => {
  assert.deepEqual(savedFiltersOf(defaultDiscoverView()), { sort: "updated" });
  assert.deepEqual(savedFiltersOf(includeSite(defaultDiscoverView(), "vndb")), { includeSites: ["vndb"], sort: "updated" });
  assert.deepEqual(Object.keys(savedFiltersOf(full)).sort(), [
    "excludeSites", "excludeTags", "hideLibrary", "includeDevelopers", "includeEngines", "includeLanguages", "includeSites", "includeTags", "minRating", "newOnly", "sort", "statuses", "tagMatch",
    "unknownLanguage",
  ]);
  // The parts of the entry are its own.
  assert.notEqual(savedFiltersOf(full).includeTags, full.includeTags);
});

test("the order of values and the spelling of a tag or developer are no change; every filter is", () => {
  const saved = entry("A", savedFiltersOf(full), "x");
  const other = { ...full, includeSites: ["f95", "vndb"], includeLanguages: ["Korean", "English"], includeTags: ["sandbox", "big-tits"], includeDevelopers: ["STUDIO-X"] } as DiscoverViewState;
  assert.ok(matchesSavedSearch(saved, other, "x", none));
  const changes: Partial<DiscoverViewState>[] = [
    { includeSites: ["vndb"] }, { excludeSites: [] }, { includeTags: ["sandbox"] }, { excludeTags: ["ntr", "x"] }, { tagMatch: "all" },
    { statuses: [] }, { includeEngines: ["Unity"] }, { includeLanguages: ["English"] }, { includeLanguages: [] }, { unknownLanguage: false }, { includeDevelopers: [] }, { includeDevelopers: ["Studio X Team"] }, { minRating: "" }, { hideLibrary: false }, { sort: "title" },
  ];
  for (const change of changes) assert.equal(matchesSavedSearch(saved, { ...full, ...change }, "x", none), false, JSON.stringify(change));
  assert.equal(matchesSavedSearch(saved, full, "y", none), false);
  assert.ok(matchesSavedSearch(saved, { ...full, filtersOpen: false }, "x", none));
});

test("a hidden tag and a value of a newer wLib are left out and are no change", () => {
  const saved = entry("A", { ...savedFiltersOf(full), includeSites: ["vndb", "f95", "newsite"], newKey: 1 });
  const loaded = applySavedSearch(defaultDiscoverView(), saved, hiding("Sandbox"));
  assert.deepEqual(loaded.includeTags, ["Big Tits"]);
  assert.deepEqual(loaded.includeSites, ["vndb", "f95"]);
  assert.deepEqual(activeSavedSearch([saved], "A", loaded, "", hiding("Sandbox")), { name: "A", changed: false });
  // Off the Hidden list, the tag is a filter again.
  assert.deepEqual(applySavedSearch(loaded, saved, none).includeTags, ["Big Tits", "sandbox"]);
  // An unknown sort loads as the default one.
  assert.equal(applySavedSearch(full, entry("B", { sort: "newsort" }), none).sort, "updated");
});

test("Update keeps the tags that are only hidden", () => {
  const saved = entry("A", { includeTags: ["sandbox", "maid"], excludeTags: ["ntr"], includeSites: ["newsite"], sort: "title" });
  const hidden = hiding("sandbox", "NTR");
  const loaded = applySavedSearch(defaultDiscoverView(), saved, hidden);
  const next = updatedFilters(toggleEngine(loaded, "Unity"), saved, hidden);
  assert.deepEqual(next, { includeTags: ["maid", "sandbox"], excludeTags: ["ntr"], includeEngines: ["Unity"], sort: "title" });
  // A tag that the user took out is gone.
  assert.equal(updatedFilters({ ...loaded, includeTags: [] }, saved, none).includeTags, undefined);
});

test("the active pill: the loaded one, else the first equal one", () => {
  const view = includeSite(defaultDiscoverView(), "vndb");
  const list = [entry("Other", { statuses: ["ongoing"], sort: "updated" }), entry("VNDB", savedFiltersOf(view)), entry("Same", savedFiltersOf(view))];
  const active = (loaded: string, state = view, search = "") => activeSavedSearch(list, loaded, state, search, none);
  assert.deepEqual(active(""), { name: "VNDB", changed: false });
  assert.deepEqual(active("same"), { name: "Same", changed: false });
  assert.deepEqual(active("Other"), { name: "Other", changed: true });
  assert.deepEqual(active("Gone"), { name: "VNDB", changed: false });
  assert.deepEqual(active("VNDB", view, "academy"), { name: "VNDB", changed: true });
  assert.equal(active("", view, "academy"), null);
  // Nothing is left to be active, whatever was loaded.
  assert.equal(active("VNDB", { ...defaultDiscoverView(), sort: "title" }, "  "), null);
  assert.equal(activeSavedSearch([entry("Sort only", { sort: "updated" })], "Sort only", defaultDiscoverView(), "", none), null);
});

test("the view that a restart remembers matches its saved search", () => {
  const stored = normalizeDiscoverView(JSON.parse(JSON.stringify({ version: 1, ...full })));
  assert.deepEqual(activeSavedSearch([entry("A", savedFiltersOf(full))], "", stored, "", none), { name: "A", changed: false });
});

test("names, search text and the neutral view", () => {
  const list = [entry("My VNs")];
  assert.equal(findSavedSearch(list, " my vns ")?.name, "My VNs");
  assert.equal(findSavedSearch(list, ""), undefined);
  assert.equal(savedSearchText(`  ${"é".repeat(300)}`), "é".repeat(200));
  assert.ok(matchesSavedSearch(entry("Long", {}, "a".repeat(200)), defaultDiscoverView(), "a".repeat(250), none));
  assert.ok(discoverIsNeutral({ ...defaultDiscoverView(), sort: "title" }, " "));
  assert.ok(!discoverIsNeutral(defaultDiscoverView(), "a"));
  assert.ok(!discoverIsNeutral({ ...defaultDiscoverView(), hideLibrary: true }, ""));
});

test("menu items", () => {
  assert.deepEqual(savedSearchMenuItems(false, false).map((item) => [item.label, item.disabled ?? false]), [
    ["Update", true], ["Rename", false], ["Set as default", false], ["Delete", false],
  ]);
  const items = savedSearchMenuItems(true, true);
  assert.equal(items[0]?.disabled, false);
  assert.equal(items[2]?.label, "Remove as default");
});

test("a saved search keeps New games; an entry of an older version has it off", () => {
  const view = { ...defaultDiscoverView(), newOnly: true };
  const saved = entry("New", savedFiltersOf(view));
  assert.deepEqual(saved.filters, { newOnly: true, sort: "updated" });
  assert.ok(matchesSavedSearch(saved, view, "", none));
  assert.ok(!matchesSavedSearch(saved, { ...view, newOnly: false }, "", none));
  assert.deepEqual(activeSavedSearch([saved], "New", { ...view, hideLibrary: true }, "", none), { name: "New", changed: true });
  assert.equal(applySavedSearch(view, entry("Old", { hideLibrary: true }), none).newOnly, false);
  assert.equal(applySavedSearch(defaultDiscoverView(), entry("Bad", { newOnly: "yes" }), none).newOnly, false);
  assert.ok(!discoverIsNeutral(view, ""));
});

test("the choice for unknown languages counts only with a language", () => {
  const english = { ...defaultDiscoverView(), includeLanguages: ["English"] };
  const saved = entry("English", savedFiltersOf(english));
  assert.deepEqual(saved.filters, { includeLanguages: ["English"], sort: "updated" });
  assert.deepEqual(activeSavedSearch([saved], "English", { ...english, unknownLanguage: true }, "", none), { name: "English", changed: true });
  const both = entry("Both", savedFiltersOf({ ...english, unknownLanguage: true }));
  assert.deepEqual(both.filters, { includeLanguages: ["English"], unknownLanguage: true, sort: "updated" });
  assert.equal(applySavedSearch(defaultDiscoverView(), both, none).unknownLanguage, true);
  // Without a language it is not saved and is no change.
  const vndb = { ...includeSite(defaultDiscoverView(), "vndb"), unknownLanguage: true };
  const site = entry("VNDB", savedFiltersOf(vndb));
  assert.deepEqual(site.filters, { includeSites: ["vndb"], sort: "updated" });
  assert.deepEqual(activeSavedSearch([site], "VNDB", vndb, "", none), { name: "VNDB", changed: false });
  // Loading it turns the choice off, like every filter that is not in it.
  assert.equal(applySavedSearch(vndb, site, none).unknownLanguage, false);
});

test("a language of a newer wLib is left out and is no change", () => {
  const saved = entry("New", { includeLanguages: ["Klingon", "English"], unknownLanguage: true, hideLibrary: true, sort: "title" });
  const loaded = applySavedSearch(defaultDiscoverView(), saved, none);
  assert.deepEqual([loaded.includeLanguages, loaded.unknownLanguage, loaded.hideLibrary, loaded.sort], [["English"], true, true, "title"]);
  assert.deepEqual(activeSavedSearch([saved], "New", loaded, "", none), { name: "New", changed: false });
  // The entry itself keeps the language.
  assert.deepEqual(saved.filters.includeLanguages, ["Klingon", "English"]);
  // Only an unknown language: the search loads without a language filter.
  const only = entry("Only", { includeLanguages: ["Klingon"], unknownLanguage: true, hideLibrary: true, sort: "updated" });
  const without = applySavedSearch(defaultDiscoverView(), only, none);
  assert.ok(matchesSavedSearch(only, without, "", none));
  assert.ok(matchesSavedSearch(only, { ...without, unknownLanguage: false }, "", none));
});
