// SPDX-License-Identifier: GPL-3.0-or-later
import { NO_TAGS_FILTER } from "./libraryGames.ts";
import test from "node:test";
import assert from "node:assert/strict";

import {
  buildFilterPresetFromGroups,
  chooseSortField,
  presetToFilterGroups,
  sortOrderLabel,
  sortOrderPhrase,
  SORT_FIELD_LABELS,
  VALID_SORT_FIELDS,
  defaultSortDir,
  toggleSortState,
  DEFAULT_FILTER_SECTIONS,
  LEGACY_FILTERS_PANE_STORAGE_KEY,
  LEGACY_FILTER_SECTIONS_STORAGE_KEY,
  LEGACY_LAYOUT_MODE_STORAGE_KEY,
  LIBRARY_PLAY_STATUSES,
  LIBRARY_VIEW_STATE_STORAGE_KEY,
  clearLegacyLibraryViewState,
  hasStatusFilter,
  loadSmartCollections,
  normalizeFilterAndSort,
  normalizeFilterPreset,
  normalizeSourceIssueFilters,
  SOURCE_ISSUE_FILTER_GROUPS,
  SOURCE_ISSUE_FILTER_LABELS,
  normalizeFilterTags,
  normalizeLibraryViewState,
  normalizeSmartCollection,
  presetSortState,
  readLibraryViewState,
  readPresetsForSave,
  restoreSavedLibraryViewState,
  saveLibraryViewState,
  toggleStatusFilter,
  type LibraryFilterPreset,
  type LibraryViewState,
} from "./libraryViewState.ts";

class MemoryStorage implements Storage {
  private readonly store = new Map<string, string>();

  get length(): number {
    return this.store.size;
  }

  clear(): void {
    this.store.clear();
  }

  getItem(key: string): string | null {
    return this.store.get(key) ?? null;
  }

  key(index: number): string | null {
    return [...this.store.keys()][index] ?? null;
  }

  removeItem(key: string): void {
    this.store.delete(key);
  }

  setItem(key: string, value: string): void {
    this.store.set(key, value);
  }
}

test("new collections and sortable table columns survive persistence", () => {
  const storage = new MemoryStorage();
  for (const filterCollection of [
    "Updates available",
    "Update checks off",
    "New since finished",
    "Unplayed update",
    "Recently played",
  ]) {
    for (const sortBy of ["version", "play_status", "engine"]) {
      saveLibraryViewState(storage, normalizeLibraryViewState({ filterCollection, sortBy, layoutMode: "list" }));
      const { state } = readLibraryViewState(storage);
      assert.equal(state.filterCollection, filterCollection);
      assert.equal(state.sortBy, sortBy);
      assert.equal(state.layoutMode, "list");
    }
  }
});

test("banner layout survives persistence", () => {
  const storage = new MemoryStorage();
  saveLibraryViewState(storage, normalizeLibraryViewState({ layoutMode: "banner" }));
  assert.equal(readLibraryViewState(storage).state.layoutMode, "banner");
});

test("recent activity starts with the newest time and survives in saved views and presets", () => {
  const state = chooseSortField({ sortBy: "title", sortDir: "asc" }, "recent_activity");
  assert.deepEqual(state, { sortBy: "recent_activity", sortDir: "desc" });
  assert.equal(sortOrderLabel("recent_activity", "desc"), "Most recent first");
  assert.equal(sortOrderLabel("recent_activity", "asc"), "Least recent first");
  assert.equal(sortOrderPhrase("recent_activity", "asc"), "least recent first");
  assert.equal(sortOrderPhrase("title", "desc"), "Z to A");

  const storage = new MemoryStorage();
  saveLibraryViewState(storage, normalizeLibraryViewState(state));
  const { sortBy, sortDir } = readLibraryViewState(storage).state;
  assert.deepEqual({ sortBy, sortDir }, state);
  const preset = normalizeFilterPreset({ name: "My active games", ...state });
  assert.equal(preset?.sortBy, state.sortBy);
  assert.equal(preset?.sortDir, state.sortDir);
});

test("banner layout is accepted from the legacy layout key", () => {
  const storage = new MemoryStorage();
  storage.setItem(LEGACY_LAYOUT_MODE_STORAGE_KEY, "banner");
  const restored = readLibraryViewState(storage);
  assert.equal(restored.source, "legacy");
  assert.equal(restored.state.layoutMode, "banner");
});

test("ownership and install state filters survive persistence and convert legacy wishlist install filter", () => {
  const storage = new MemoryStorage();
  saveLibraryViewState(
    storage,
    normalizeLibraryViewState({ filterOwnership: "owned", filterInstallState: "not_installed" }),
  );
  const restored = readLibraryViewState(storage).state;
  assert.equal(restored.filterOwnership, "owned");
  assert.equal(restored.filterInstallState, "not_installed");

  // Legacy saved view with filterInstallState="wishlist" + another rule converts cleanly across restart.
  storage.setItem(
    LIBRARY_VIEW_STATE_STORAGE_KEY,
    JSON.stringify({
      version: 1,
      filterInstallState: "wishlist",
      filterStatuses: ["Plan to Play"],
      sortBy: "rating",
      sortDir: "desc",
    }),
  );
  const legacy = readLibraryViewState(storage).state;
  assert.equal(legacy.filterOwnership, "wishlist");
  assert.equal(legacy.filterInstallState, "");
  assert.deepEqual(legacy.filterStatuses, ["Plan to Play"]);
  assert.equal(legacy.sortBy, "rating");
  assert.equal(legacy.sortDir, "desc");
  assert.equal(normalizeLibraryViewState({ filterInstallState: "invalid" }).filterInstallState, "");
});

test("normalizeLibraryViewState falls back on invalid static values", () => {
  const state = normalizeLibraryViewState({
    layoutMode: "poster",
    sortBy: "developer",
    sortDir: "sideways",
    filterCollection: "FavoritesOnly",
    filterStatuses: ["Playing", "Unknown", "Playing", 7],
    filterEngines: ["  Ren'Py  ", "", "Unity", "Unity", 4],
    filterTags: ["  sci-fi  ", "", "tagged", 4],
    isFiltersCollapsed: "sometimes",
    filterSections: {
      collections: false,
      status: "yes",
      engines: "no",
    },
  });

  assert.equal(state.layoutMode, "grid");
  assert.equal(state.sortBy, "title");
  assert.equal(state.sortDir, "asc");
  assert.equal(state.filterCollection, "All");
  assert.deepEqual(state.filterStatuses, ["Playing", "Unknown"]);
  assert.deepEqual(state.filterEngines, ["Ren'Py", "Unity"]);
  assert.deepEqual(state.filterTags, ["sci-fi", "tagged"]);
  assert.equal(state.isFiltersCollapsed, true);
  assert.deepEqual(state.filterSections, {
    ...DEFAULT_FILTER_SECTIONS,
    collections: false,
  });});

test("readLibraryViewState migrates legacy keys when no blob exists", () => {
  const storage = new MemoryStorage();
  storage.setItem(LEGACY_LAYOUT_MODE_STORAGE_KEY, "compact");
  storage.setItem(LEGACY_FILTERS_PANE_STORAGE_KEY, "false");
  storage.setItem(
    LEGACY_FILTER_SECTIONS_STORAGE_KEY,
    JSON.stringify({ collections: false, status: true, tags: false }),
  );

  const restored = readLibraryViewState(storage);

  assert.equal(restored.source, "legacy");
  assert.equal(restored.state.layoutMode, "compact");
  assert.equal(restored.state.isFiltersCollapsed, false);
  assert.deepEqual(restored.state.filterSections, {
    presets: true,
    collections: false,
    status: true,
    ownership: true,
    install: true,
    rating: true,
    threadStates: true,
    sourceIssues: true,
    sources: true,
    engines: true,
    tags: false,
    series: true,
  });

  saveLibraryViewState(storage, restored.state);
  clearLegacyLibraryViewState(storage);

  assert.equal(storage.getItem(LEGACY_LAYOUT_MODE_STORAGE_KEY), null);
  assert.equal(storage.getItem(LEGACY_FILTERS_PANE_STORAGE_KEY), null);
  assert.equal(storage.getItem(LEGACY_FILTER_SECTIONS_STORAGE_KEY), null);
  assert.notEqual(storage.getItem(LIBRARY_VIEW_STATE_STORAGE_KEY), null);
});

test("a failed write reports failure instead of silently dropping the state", () => {
  const storage = new MemoryStorage();
  const state = normalizeLibraryViewState({ layoutMode: "list", sortBy: "rating" });
  assert.equal(saveLibraryViewState(storage, state), true);

  class QuotaStorage extends MemoryStorage {
    override setItem(key: string, value: string): void {
      if (key === LIBRARY_VIEW_STATE_STORAGE_KEY) {
        throw new Error("QuotaExceededError");
      }
      super.setItem(key, value);
    }
  }
  assert.equal(saveLibraryViewState(new QuotaStorage(), state), false);
});

test("legacy keys are only removed once the migrated blob was written", () => {
  const storage = new MemoryStorage();
  storage.setItem(LEGACY_LAYOUT_MODE_STORAGE_KEY, "compact");
  storage.setItem(LEGACY_FILTERS_PANE_STORAGE_KEY, "false");

  const migrated = restoreSavedLibraryViewState(storage);
  assert.equal(migrated.layoutMode, "compact");
  assert.equal(migrated.isFiltersCollapsed, false);
  assert.notEqual(storage.getItem(LIBRARY_VIEW_STATE_STORAGE_KEY), null);
  assert.equal(storage.getItem(LEGACY_LAYOUT_MODE_STORAGE_KEY), null);
  assert.equal(storage.getItem(LEGACY_FILTERS_PANE_STORAGE_KEY), null);

  class QuotaStorage extends MemoryStorage {
    override setItem(key: string, value: string): void {
      if (key === LIBRARY_VIEW_STATE_STORAGE_KEY) {
        throw new Error("QuotaExceededError");
      }
      super.setItem(key, value);
    }
  }
  const failing = new QuotaStorage();
  failing.setItem(LEGACY_LAYOUT_MODE_STORAGE_KEY, "list");
  const restored = restoreSavedLibraryViewState(failing);
  // The in-memory state still applies, but the old keys stay so the migration
  // is retried next launch instead of losing the saved preferences.
  assert.equal(restored.layoutMode, "list");
  assert.equal(failing.getItem(LIBRARY_VIEW_STATE_STORAGE_KEY), null);
  assert.equal(failing.getItem(LEGACY_LAYOUT_MODE_STORAGE_KEY), "list");
});

test("readLibraryViewState prefers current blob and prunes unsupported engines and tags", () => {
  const storage = new MemoryStorage();
  const state: LibraryViewState = {
    version: 1,
    layoutMode: "list",
    cardSize: 2,
    sortBy: "rating",
    sortDir: "desc",
    filterCollection: "Favorites",
    filterStatuses: ["Completed"],
    filterEngines: ["keep-engine", "drop-engine"],
    filterTags: ["keep", "drop"],
    isFiltersCollapsed: false,
    filterSections: { collections: true, status: false, engines: false, tags: true },
    activeCollection: "Backlog",
  };

  saveLibraryViewState(storage, state);
  const restored = readLibraryViewState(storage, {
    validEngines: ["keep-engine"],
    validTags: ["keep"],
    validCollections: ["Backlog"],
  });

  assert.equal(restored.source, "current");
  assert.equal(restored.state.layoutMode, "list");
  assert.equal(restored.state.sortBy, "rating");
  assert.equal(restored.state.filterCollection, "Favorites");
  assert.deepEqual(restored.state.filterStatuses, ["Completed"]);
  assert.deepEqual(restored.state.filterEngines, ["keep-engine"]);
  assert.deepEqual(restored.state.filterTags, ["keep"]);
  assert.equal(restored.state.activeCollection, "Backlog");
  assert.deepEqual(restored.state.filterSections, {
    presets: true,
    collections: true,
    status: false,
    ownership: true,
    install: true,
    rating: true,
    threadStates: true,
    sourceIssues: true,
    sources: true,
    engines: false,
    tags: true,
    series: true,
  });
});

test("active collection restores, falls back to All, and defaults for legacy state", () => {
  const storage = new MemoryStorage();
  saveLibraryViewState(storage, normalizeLibraryViewState({ activeCollection: "Backlog" }));
  assert.equal(readLibraryViewState(storage).state.activeCollection, "Backlog");

  // Unknown names (deleted, renamed, or synced away) fall back to "" = All.
  const pruned = readLibraryViewState(storage, { validCollections: ["Best of"] });
  assert.equal(pruned.state.activeCollection, "");

  // Matching is case-insensitive and keeps the stored spelling.
  const recased = readLibraryViewState(storage, { validCollections: ["backlog"] });
  assert.equal(recased.state.activeCollection, "backlog");

  // Legacy blobs without the field restore as "" without failing.
  storage.setItem(
    LIBRARY_VIEW_STATE_STORAGE_KEY,
    JSON.stringify({ version: 1, layoutMode: "grid" }),
  );
  assert.equal(readLibraryViewState(storage).state.activeCollection, "");
  assert.equal(normalizeLibraryViewState({ activeCollection: 7 }).activeCollection, "");
  assert.equal(normalizeLibraryViewState({ activeCollection: "  " }).activeCollection, "");
});

test("normalizeFilterPreset keeps a valid preset and drops unknown values", () => {
  const valid = normalizeFilterPreset(
    {
      name: " Ren'Py now ",
      filterCollection: "Favorites",
      filterStatuses: ["Playing"],
      filterInstallState: "installed",
      filterEngines: ["Ren'Py"],
      filterTags: ["dating-sim"],
      sortBy: "rating",
      sortDir: "desc",
    },
  );
  assert.deepEqual(valid, {
    name: "Ren'Py now",
    filterSources: [],
    filterCollection: "Favorites",
    filterStatuses: ["Playing"],
    filterOwnership: "",
    filterInstallState: "installed",
    filterMinRating: "",
    filterThreadStates: [],
    filterSourceIssues: [],
    filterEngines: ["Ren'Py"],
    filterTags: ["dating-sim"],
    filterExcludedSources: [],
    filterExcludedEngines: [],
    filterExcludedTags: [],
    filterSeries: [],
    filterExcludedSeries: [],
    filterTagMatch: "all",
    filterSourceMatch: "any",
    orGroups: [],
    sortBy: "rating",
    sortDir: "desc",
  });

  // Unknown engines, tags and enum values are dropped on apply.
  const pruned = normalizeFilterPreset(
    {
      name: "Pruned",
      filterCollection: "FavoritesOnly",
      filterStatuses: ["Playing", "Ghost"],
      filterInstallState: "bogus",
      filterEngines: ["Ren'Py", "Ghost"],
      filterTags: ["dating-sim", "ghost-tag"],
      sortBy: "developer",
      sortDir: "sideways",
    },
    { validEngines: ["Ren'Py"], validTags: ["dating-sim"] },
  );
  assert.deepEqual(pruned, {
    name: "Pruned",
    filterSources: [],
    filterCollection: "All",
    filterStatuses: ["Playing", "Ghost"],
    filterOwnership: "",
    filterInstallState: "",
    filterMinRating: "",
    filterThreadStates: [],
    filterSourceIssues: [],
    filterEngines: ["Ren'Py"],
    filterTags: ["dating-sim"],
    filterExcludedSources: [],
    filterExcludedEngines: [],
    filterExcludedTags: [],
    filterSeries: [],
    filterExcludedSeries: [],
    filterTagMatch: "all",
    filterSourceMatch: "any",
    orGroups: [],
    sortBy: "title",
    sortDir: "asc",
  });

  // Entries without a usable name are refused.
  for (const bad of [null, {}, { name: "" }, { name: "   " }, { name: "x".repeat(41) }, "corrupt"]) {
    assert.equal(normalizeFilterPreset(bad), null);
  }
});

test("normalizeLibraryViewState preserves the expanded supported status set", () => {
  const state = normalizeLibraryViewState({
    filterStatuses: [...LIBRARY_PLAY_STATUSES, "Unknown"],
  });

  assert.deepEqual(state.filterStatuses, [...LIBRARY_PLAY_STATUSES, "Unknown"]);
});

test("unknown statuses are pruned only once the status list is known", () => {
  // Without a list nothing is dropped: restoreLibraryViewState() reads the blob
  // before Settings has loaded, so a real status must survive that window.
  assert.deepEqual(normalizeFilterAndSort({ filterStatuses: ["Playing", "Backlog"] }).filterStatuses, [
    "Playing",
    "Backlog",
  ]);

  // With the live list (custom status renamed or deleted, preset from another
  // device) the stale name goes instead of silently matching nothing. Spelling
  // and case are kept; only exact duplicates collapse.
  assert.deepEqual(
    normalizeFilterAndSort(
      { filterStatuses: ["playing", "Backlog", "Ghost", "Playing", "Backlog"] },
      { validStatuses: ["Playing", "Completed", "Backlog"] },
    ).filterStatuses,
    ["playing", "Backlog", "Playing"],
  );
  assert.deepEqual(
    normalizeFilterAndSort({ filterStatuses: ["Backlog"] }, { validStatuses: [] }).filterStatuses,
    [],
  );
  assert.deepEqual(
    normalizeFilterPreset(
      { name: "Ghost free", filterStatuses: ["Backlog", "Ghost"] },
      { validStatuses: ["Backlog"] },
    )?.filterStatuses,
    ["Backlog"],
  );

  // Case-only differences survive because the status filter itself matches
  // case-insensitively, and the stored spelling is kept.
  assert.deepEqual(
    normalizeFilterAndSort(
      { filterStatuses: ["playing"] },
      { validStatuses: ["Playing"] },
    ).filterStatuses,
    ["playing"],
  );

  // Names past the 40-character status cap can never match and are always dropped.
  assert.deepEqual(
    normalizeFilterAndSort({ filterStatuses: ["Playing", "x".repeat(41)] }).filterStatuses,
    ["Playing"],
  );

  // A non-iterable status list behaves like no list at all.
  assert.doesNotThrow(() =>
    normalizeFilterAndSort(
      { filterStatuses: ["Playing"] },
      { validStatuses: 42 as unknown as Iterable<string> },
    ),
  );
});

test("normalizeActiveCollection and filterAllowedValues handle non-string and non-iterable collections safely", () => {
  // Collections containing null, undefined or numbers do not crash
  const mixedCollections = ["RPG", null as unknown as string, undefined as unknown as string, 42 as unknown as string];
  assert.equal(
    readLibraryViewState(new MemoryStorage(), { validCollections: mixedCollections }).state.activeCollection,
    "",
  );
  // Non-iterable objects do not crash
  assert.doesNotThrow(() => {
    readLibraryViewState(new MemoryStorage(), {
      validCollections: {} as unknown as Iterable<string>,
      validEngines: 123 as unknown as Iterable<string>,
      validTags: null as unknown as Iterable<string>,
    });
  });
});


test("card size round trips without entering filter presets", () => {
  const storage = new MemoryStorage();
  const state = normalizeLibraryViewState({ cardSize: 4, layoutMode: "banner", sortBy: "rating" });
  saveLibraryViewState(storage, state);
  assert.equal(readLibraryViewState(storage).state.cardSize, 4);
  assert.equal("cardSize" in normalizeFilterAndSort(state), false);
  assert.equal("cardSize" in normalizeFilterPreset({ ...state, name: "Favorites" })!, false);
});

test("missing or invalid card sizes retain the other preferences", () => {
  for (const cardSize of [undefined, -1, 5, 2.5, "3"]) {
    const state = normalizeLibraryViewState({ cardSize, layoutMode: "compact", sortBy: "rating", activeCollection: "Backlog" });
    assert.equal(state.cardSize, 2);
    assert.equal(state.layoutMode, "compact");
    assert.equal(state.sortBy, "rating");
    assert.equal(state.activeCollection, "Backlog");
  }
});

test("status filters match and toggle case-insensitively", () => {
  // A restored preset keeps its spelling; the sidebar option uses the canonical one.
  assert.equal(hasStatusFilter(["playing"], "Playing"), true);
  assert.equal(hasStatusFilter(["Playing", "Backlog"], "Backlog"), true);
  assert.equal(hasStatusFilter(["Completed"], "Playing"), false);
  assert.equal(hasStatusFilter([], "Playing"), false);

  // Unchecking removes every spelling so the filter cannot stay applied with an
  // unchecked box; checking replaces the stale spelling with the visible one.
  assert.deepEqual(toggleStatusFilter(["playing", "Playing"], "Playing", false), []);
  assert.deepEqual(toggleStatusFilter(["playing"], "Playing", true), ["Playing"]);
  assert.deepEqual(toggleStatusFilter(["Completed"], "Playing", true), ["Completed", "Playing"]);
  assert.deepEqual(toggleStatusFilter(["Completed"], "Playing", false), ["Completed"]);
  // Toggling a spelling that was not selected only affects the matching name.
  assert.deepEqual(toggleStatusFilter(["backlog", "BACKLOG", "Playing"], "Backlog", false), ["Playing"]);
});

test("tag filters canonicalize casing and drop tags the library no longer has", () => {
  // No list yet: keep the saved spelling so a restore before games load applies.
  assert.deepEqual(normalizeFilterTags(["  Sandbox  ", "sandbox", ""]), ["Sandbox", "sandbox"]);

  // With the live list, use its spelling and collapse case variants.
  assert.deepEqual(
    normalizeFilterTags(["sandbox", "SANDBOX", "Ghost"], ["Sandbox", "Other"]),
    ["Sandbox"],
  );
  assert.deepEqual(normalizeFilterTags(["Sandbox"], []), []);
  assert.deepEqual(
    normalizeFilterAndSort(
      { filterTags: ["sandbox"] },
      { validTags: ["Sandbox"] },
    ).filterTags,
    ["Sandbox"],
  );
  assert.deepEqual(
    normalizeFilterPreset(
      { name: "Sandbox", filterTags: ["sandbox", "Ghost"] },
      { validTags: ["Sandbox"] },
    )?.filterTags,
    ["Sandbox"],
  );
});

test("saving presets reloads the stored list when settings have not loaded", async () => {
  const stored: LibraryFilterPreset[] = [
    {
      name: "Existing",
      filterCollection: "All",
      filterStatuses: [],
      filterInstallState: "",
      filterThreadStates: [],
      filterSources: [],
      filterEngines: [],
      filterTags: [],
      sortBy: "title",
      sortDir: "asc",
    },
  ];
  let reads = 0;

  // An unloaded view must read the stored list before replacing it.
  const fetched = await readPresetsForSave(
    async () => {
      reads += 1;
      return { library_filter_presets: stored };
    },
    [],
    false,
  );
  assert.deepEqual(fetched, { presets: stored, loaded: true });
  assert.equal(reads, 1);

  // Once loaded, sharing the current list needs no extra read.
  const cached = await readPresetsForSave(
    async () => {
      reads += 1;
      return { library_filter_presets: [] };
    },
    stored,
    true,
  );
  assert.deepEqual(cached, { presets: stored, loaded: true });
  assert.equal(reads, 1);

  // A failed read must not report an empty list as loaded.
  const failed = await readPresetsForSave(
    async () => {
      throw new Error("database is locked");
    },
    stored,
    false,
  );
  assert.deepEqual(failed, { presets: stored, loaded: false });
});


test("source filters validate fixed keys and default for older state and presets", () => {
  assert.deepEqual(normalizeLibraryViewState({ filterSources: ["f95", "dlsite", "unknown", "vndb", "ryuugames"] }).filterSources, ["f95", "dlsite", "vndb", "ryuugames"]);
  assert.deepEqual(normalizeFilterPreset({ name: "Old" })?.filterSources, []);
  assert.deepEqual(normalizeFilterPreset({ name: "New", filterSources: ["dlsite", "unknown"] })?.filterSources, ["dlsite"]);
  assert.deepEqual(normalizeLibraryViewState({ filterSections: { presets: false, collections: false, status: true, engines: false, tags: true } }).filterSections,
    { presets: false, collections: false, status: true, ownership: true, install: true, rating: true, threadStates: true, sourceIssues: true, sources: true, engines: false, tags: true, series: true });
});

test("sort menu choice uses the field's default direction and keeps the active field", () => {
  assert.equal(defaultSortDir("title"), "asc");
  assert.equal(defaultSortDir("engine"), "asc");
  assert.equal(defaultSortDir("playtime_seconds"), "desc");
  assert.equal(defaultSortDir("own_rating"), "desc");
  assert.deepEqual(chooseSortField({ sortBy: "title", sortDir: "asc" }, "playtime_seconds"), { sortBy: "playtime_seconds", sortDir: "desc" });
  assert.deepEqual(chooseSortField({ sortBy: "rating", sortDir: "desc" }, "title"), { sortBy: "title", sortDir: "asc" });
  assert.deepEqual(chooseSortField({ sortBy: "title", sortDir: "desc" }, "title"), { sortBy: "title", sortDir: "desc" });
});

test("list header toggle flips the active field and starts others with their default", () => {
  assert.deepEqual(toggleSortState({ sortBy: "title", sortDir: "asc" }, "title"), { sortBy: "title", sortDir: "desc" });
  assert.deepEqual(toggleSortState({ sortBy: "title", sortDir: "asc" }, "last_played"), { sortBy: "last_played", sortDir: "desc" });
  assert.deepEqual(toggleSortState({ sortBy: "rating", sortDir: "desc" }, "version"), { sortBy: "version", sortDir: "asc" });
});

test("excluded filters round-trip, default for older data, and lose to included values", () => {
  const options = { validEngines: ["RPGM", "Ren'Py"], validTags: ["3dcg", "Netorare", "Sandbox"] };
  const saved = normalizeLibraryViewState(
    {
      filterTags: ["3dcg"],
      filterExcludedTags: ["netorare", "ghost-tag"],
      filterExcludedEngines: ["RPGM", "Ghost"],
      filterExcludedSources: ["dlsite", "unknown"],
    },
    options,
  );
  // Unknown excluded values are dropped; known tags take the library's spelling.
  assert.deepEqual(saved.filterExcludedTags, ["Netorare"]);
  assert.deepEqual(saved.filterExcludedEngines, ["RPGM"]);
  assert.deepEqual(saved.filterExcludedSources, ["dlsite"]);
  // Round-trip.
  assert.deepEqual(normalizeLibraryViewState(JSON.parse(JSON.stringify(saved)) as unknown, options), saved);

  // Old state without the keys restores with nothing excluded.
  const old = normalizeLibraryViewState({ filterTags: ["3dcg"], filterEngines: ["RPGM"] }, options);
  assert.deepEqual(old.filterTags, ["3dcg"]);
  assert.deepEqual(old.filterExcludedTags, []);
  assert.deepEqual(old.filterExcludedEngines, []);
  assert.deepEqual(old.filterExcludedSources, []);

  // The same value in both lists stays included only.
  const both = normalizeFilterPreset(
    {
      name: "Both",
      filterTags: ["Sandbox"],
      filterExcludedTags: ["sandbox", "netorare"],
      filterEngines: ["RPGM"],
      filterExcludedEngines: ["RPGM"],
      filterSources: ["dlsite"],
      filterExcludedSources: ["dlsite", "f95"],
    },
    options,
  );
  assert.deepEqual(both?.filterTags, ["Sandbox"]);
  assert.deepEqual(both?.filterExcludedTags, ["Netorare"]);
  assert.deepEqual(both?.filterEngines, ["RPGM"]);
  assert.deepEqual(both?.filterExcludedEngines, []);
  assert.deepEqual(both?.filterExcludedSources, ["f95"]);

  // Without lists (before games load) the casing rule still applies.
  const unloaded = normalizeFilterAndSort({ filterTags: ["Sandbox"], filterExcludedTags: ["sandbox", "rpg"] });
  assert.deepEqual(unloaded.filterExcludedTags, ["rpg"]);
});

test("a saved Abandoned status filter selects Archived", () => {
  assert.deepEqual(
    normalizeFilterAndSort({ filterStatuses: ["abandoned", "Playing", "Archived"] }).filterStatuses,
    ["Archived", "Playing"],
  );
  assert.deepEqual(
    normalizeFilterAndSort({ filterStatuses: ["Abandoned"] }, { validStatuses: LIBRARY_PLAY_STATUSES }).filterStatuses,
    ["Archived"],
  );
});

test("thread state filters are remembered and kept in presets", () => {
  const storage = new MemoryStorage();
  saveLibraryViewState(storage, normalizeLibraryViewState({ filterThreadStates: ["finished", "abandoned"] }));
  const restored = readLibraryViewState(storage).state;
  assert.deepEqual(restored.filterThreadStates, ["finished", "abandoned"]);
  assert.equal(restored.filterSections.threadStates, true);
  assert.deepEqual(
    normalizeFilterPreset({ name: "Binge", filterThreadStates: ["finished", "finished", "bogus", 3] })?.filterThreadStates,
    ["finished"],
  );
  // A preset or state saved before the section existed checks nothing.
  assert.deepEqual(normalizeFilterPreset({ name: "Old" })?.filterThreadStates, []);
  // The short-lived Quick filter collections are not valid collections.
  assert.equal(normalizeFilterAndSort({ filterCollection: "Finished threads" }).filterCollection, "All");
});

test("source issues filter persists, drops unknown values, and round-trips through presets", () => {
  const storage = new MemoryStorage();
  saveLibraryViewState(
    storage,
    normalizeLibraryViewState({
      filterSourceIssues: ["better_source", "source_gone", "bogus", "better_source"],
      filterSections: { ...DEFAULT_FILTER_SECTIONS, sourceIssues: false },
    }),
  );
  const restored = readLibraryViewState(storage).state;
  assert.deepEqual(restored.filterSourceIssues, ["better_source", "source_gone"]);
  assert.equal(restored.filterSections.sourceIssues, false);

  const preset = normalizeFilterPreset({
    name: "Needs migration",
    filterSourceIssues: ["source_gone", "source_off", "unknown", 42, "source_gone"],
  });
  assert.deepEqual(preset?.filterSourceIssues, ["source_gone", "source_off"]);
  assert.deepEqual(presetToFilterGroups(preset!)[0]?.filterSourceIssues, ["source_gone", "source_off"]);

  // A preset saved with the better-source issue keeps it (now "Additional
  // source available") and its other rules; the alias reads the same way.
  const legacy = normalizeFilterPreset({
    name: "Better sources",
    filterSourceIssues: ["better_source"],
    filterSources: ["ryuugames"],
  });
  assert.deepEqual(legacy?.filterSourceIssues, ["better_source"]);
  assert.deepEqual(legacy?.filterSources, ["ryuugames"]);
  assert.deepEqual(
    normalizeFilterPreset({ name: "Alias", filterSourceIssues: ["additional_source"] })?.filterSourceIssues,
    ["better_source"],
  );
  assert.deepEqual(normalizeSourceIssueFilters(["source_off", "additional_source"]), ["better_source", "source_off"]);
  assert.equal(SOURCE_ISSUE_FILTER_LABELS.better_source, "Additional source available");
  assert.deepEqual(
    SOURCE_ISSUE_FILTER_GROUPS.map((group) => [group.label, [...group.values]]),
    [["Suggestions", ["better_source"]], ["Needs attention", ["source_gone", "source_off"]]],
  );

  // Presets saved before the section existed default to empty and expanded.
  assert.deepEqual(normalizeFilterPreset({ name: "Older" })?.filterSourceIssues, []);
  assert.equal(normalizeLibraryViewState({}).filterSections.sourceIssues, true);
});

test("weighted_rating sort defaults to descending and persists in view state", () => {
  assert.equal(defaultSortDir("weighted_rating"), "desc");
  const storage = new MemoryStorage();
  saveLibraryViewState(storage, normalizeLibraryViewState({ sortBy: "weighted_rating", sortDir: "desc" }));
  const restored = readLibraryViewState(storage).state;
  assert.equal(restored.sortBy, "weighted_rating");
  assert.equal(restored.sortDir, "desc");
});

test("filterMinRating and rating section validate four steps, persist, and default for older state and presets", () => {
  const storage = new MemoryStorage();
  // Saved state with a valid step and collapsed rating section persists.
  saveLibraryViewState(
    storage,
    normalizeLibraryViewState({
      filterMinRating: "4.5",
      filterSections: { ...DEFAULT_FILTER_SECTIONS, rating: false },
    }),
  );
  const restored = readLibraryViewState(storage).state;
  assert.equal(restored.filterMinRating, "4.5");
  assert.equal(restored.filterSections.rating, false);

  // Older state without filterMinRating or rating section defaults to "" and expanded.
  storage.setItem(
    LIBRARY_VIEW_STATE_STORAGE_KEY,
    JSON.stringify({
      version: 1,
      layoutMode: "grid",
      filterCollection: "Favorites",
      filterSections: { collections: false, status: true, threadStates: true, sources: true, engines: true, tags: true },
    }),
  );
  const oldState = readLibraryViewState(storage).state;
  assert.equal(oldState.filterCollection, "Favorites");
  assert.equal(oldState.filterMinRating, "");
  assert.equal(oldState.filterSections.rating, true);

  // Invalid steps ("3.0", numbers, etc.) are dropped to "".
  for (const invalid of ["3.0", "5.0", "4.0+", 4.0, null, ["4.0"]]) {
    assert.equal(normalizeLibraryViewState({ filterMinRating: invalid }).filterMinRating, "");
    assert.equal(normalizeFilterPreset({ name: "Bad", filterMinRating: invalid })?.filterMinRating, "");
  }

  // Presets keep valid steps and default to "" when saved before the rating filter existed.
  assert.equal(normalizeFilterPreset({ name: "Good ones", filterMinRating: "4.0" })?.filterMinRating, "4.0");
  assert.equal(normalizeFilterPreset({ name: "Old preset" })?.filterMinRating, "");
});

test("the sort order label matches the field and the direction", () => {
  assert.equal(sortOrderLabel("title", "asc"), "A to Z");
  assert.equal(sortOrderLabel("title", "desc"), "Z to A");
  assert.equal(sortOrderLabel("date_added", "desc"), "Newest first");
  assert.equal(sortOrderLabel("date_added", "asc"), "Oldest first");
  assert.equal(sortOrderLabel("rating", "desc"), "Highest first");
  assert.equal(sortOrderLabel("playtime_seconds", "asc"), "Least played first");
  for (const field of VALID_SORT_FIELDS) {
    assert.ok(SORT_FIELD_LABELS[field]);
    assert.notEqual(sortOrderLabel(field, "asc"), sortOrderLabel(field, "desc"));
  }
});

test("smart collection tab loader keeps unknown engines and tags while applying structural checks", () => {
  const smart = normalizeSmartCollection({
    name: "Wolf games",
    filterEngines: ["Wolf RPG"],
    filterTags: ["rare-tag"],
    filterExcludedTags: ["RARE-TAG", "netorare"],
    filterExcludedEngines: ["Wolf RPG", "RPGM"],
    filterMinRating: "3.0",
    filterSources: ["f95", "unknown-source"],
    filterExcludedSources: ["f95", "dlsite"],
    sortBy: "weighted_rating",
    sortDir: "desc",
  });
  assert.ok(smart);
  // Unknown engine and tag stay literal instead of being dropped.
  assert.deepEqual(smart.rules.filterEngines, ["Wolf RPG"]);
  assert.deepEqual(smart.rules.filterTags, ["rare-tag"]);
  // Unknown rating step becomes Any (""); unknown source is dropped.
  assert.equal(smart.rules.filterMinRating, "");
  assert.deepEqual(smart.rules.filterSources, ["f95"]);
  // Included wins over excluded for sources, engines and tags.
  assert.deepEqual(smart.rules.filterExcludedSources, ["dlsite"]);
  assert.deepEqual(smart.rules.filterExcludedEngines, ["RPGM"]);
  assert.deepEqual(smart.rules.filterExcludedTags, ["netorare"]);
  assert.deepEqual(smart.sort, { sortBy: "weighted_rating", sortDir: "desc" });

  // Missing or invalid sort leaves sort null so the tab uses the user's normal sort.
  assert.equal(presetSortState({ name: "Old" }), null);
  assert.equal(presetSortState({ name: "Bad", sortBy: "bogus", sortDir: "asc" }), null);
  assert.equal(presetSortState({ name: "Half", sortBy: "rating", sortDir: "" }), null);
  assert.equal(normalizeSmartCollection({ name: "Old" })?.sort, null);

  // A smart collection that asks for the better-source issue selects
  // Additional source available and keeps its other rules.
  const issueSmart = normalizeSmartCollection({
    name: "Suggestions",
    filterSourceIssues: ["better_source"],
    filterSources: ["ryuugames"],
  });
  assert.deepEqual(issueSmart?.rules.filterSourceIssues, ["better_source"]);
  assert.deepEqual(issueSmart?.rules.filterSources, ["ryuugames"]);

  // Reserved "All", invalid names, and case-insensitive duplicates are dropped in order.
  const tabs = loadSmartCollections([
    { name: "All", filterCollection: "Favorites" },
    { name: "  " },
    { name: "Ren'Py now", filterEngines: ["Ren'Py"] },
    { name: "ren'py now", filterEngines: ["Unity"] },
    { name: "Binge", filterThreadStates: ["finished"] },
  ]);
  assert.deepEqual(
    tabs.map((tab) => tab.name),
    ["Ren'Py now", "Binge"],
  );
  assert.deepEqual(tabs[0]?.rules.filterEngines, ["Ren'Py"]);
});

test("activeCollectionKind persists and keeps manual and smart tabs apart", () => {
  const storage = new MemoryStorage();

  // Old state without kind defaults to manual and checks manual collections only.
  storage.setItem(
    LIBRARY_VIEW_STATE_STORAGE_KEY,
    JSON.stringify({ version: 1, activeCollection: "Backlog" }),
  );
  const oldManual = readLibraryViewState(storage, {
    validCollections: ["Backlog"],
    validSmartCollections: ["Ren'Py now"],
  }).state;
  assert.equal(oldManual.activeCollection, "Backlog");
  assert.equal(oldManual.activeCollectionKind, "manual");

  // Old state naming a smart-only collection falls back to All (manual).
  const oldMissingManual = readLibraryViewState(storage, {
    validCollections: [],
    validSmartCollections: ["Backlog"],
  }).state;
  assert.equal(oldMissingManual.activeCollection, "");
  assert.equal(oldMissingManual.activeCollectionKind, "manual");

  // Smart tab persists and restores with kind "smart".
  const smartState = normalizeLibraryViewState({
    activeCollection: "Ren'Py now",
    activeCollectionKind: "smart",
  });
  saveLibraryViewState(storage, smartState);
  const restoredSmart = readLibraryViewState(storage, {
    validCollections: ["Backlog"],
    validSmartCollections: ["Ren'Py now"],
  }).state;
  assert.equal(restoredSmart.activeCollection, "Ren'Py now");
  assert.equal(restoredSmart.activeCollectionKind, "smart");

  // Same-name clash: manual and smart selections stay distinct.
  saveLibraryViewState(
    storage,
    normalizeLibraryViewState({ activeCollection: "Backlog", activeCollectionKind: "smart" }),
  );
  const clashSmart = readLibraryViewState(storage, {
    validCollections: ["Backlog"],
    validSmartCollections: ["Backlog"],
  }).state;
  assert.equal(clashSmart.activeCollection, "Backlog");
  assert.equal(clashSmart.activeCollectionKind, "smart");

  // Deleted smart tab falls back to All with kind "manual".
  const deletedSmart = readLibraryViewState(storage, {
    validCollections: ["Backlog"],
    validSmartCollections: ["Ren'Py now"],
  }).state;
  assert.equal(deletedSmart.activeCollection, "");
  assert.equal(deletedSmart.activeCollectionKind, "manual");

  // Invalid kind defaults to manual.
  assert.equal(
    normalizeLibraryViewState({ activeCollection: "Backlog", activeCollectionKind: "bogus" }).activeCollectionKind,
    "manual",
  );
});

test("No site survives a saved filter preset round trip", () => {
  const include = normalizeFilterPreset({ name: "Local games", filterSources: ["none"] });
  const exclude = normalizeFilterPreset({ name: "Linked games", filterExcludedSources: ["none"] });
  assert.deepEqual(normalizeFilterPreset(JSON.parse(JSON.stringify(include)))?.filterSources, ["none"]);
  assert.deepEqual(normalizeFilterPreset(JSON.parse(JSON.stringify(exclude)))?.filterExcludedSources, ["none"]);
});

test("filterGroups, filterSelectedGroup, and match choices round trip, migrate old state, and recover broken lists", () => {
  const storage = new MemoryStorage();

  // Older state with flat filters and no filterGroups loads as 1 group with defaults.
  storage.setItem(
    LIBRARY_VIEW_STATE_STORAGE_KEY,
    JSON.stringify({
      version: 1,
      layoutMode: "grid",
      filterInstallState: "installed",
      filterStatuses: ["Plan to play"],
      filterTags: ["sandbox"],
    }),
  );
  const oldRestored = readLibraryViewState(storage).state;
  assert.equal(oldRestored.filterGroups.length, 1);
  assert.equal(oldRestored.filterSelectedGroup, 0);
  assert.equal(oldRestored.filterTagMatch, "all");
  assert.equal(oldRestored.filterSourceMatch, "any");
  assert.equal(oldRestored.filterGroups[0]?.filterInstallState, "installed");
  assert.deepEqual(oldRestored.filterGroups[0]?.filterStatuses, ["Plan to play"]);
  assert.deepEqual(oldRestored.filterGroups[0]?.filterTags, ["sandbox"]);
  assert.equal(oldRestored.filterGroups[0]?.filterTagMatch, "all");
  assert.equal(oldRestored.filterGroups[0]?.filterSourceMatch, "any");

  // Multi-group state round trips with selected group and per-group match choices;
  // legacy group 2 filterInstallState="wishlist" converts to filterOwnership="wishlist".
  const multi = normalizeLibraryViewState({
    filterGroups: [
      { filterInstallState: "installed", filterStatuses: ["Plan to play"], filterTagMatch: "any" },
      { filterInstallState: "wishlist", filterStatuses: ["Not started"], filterSourceMatch: "all", filterSources: ["f95", "lc"] },
    ],
    filterSelectedGroup: 1,
  });
  saveLibraryViewState(storage, multi);
  const restoredMulti = readLibraryViewState(storage).state;
  assert.equal(restoredMulti.filterGroups.length, 2);
  assert.equal(restoredMulti.filterSelectedGroup, 1);
  assert.equal(restoredMulti.filterOwnership, "wishlist");
  assert.equal(restoredMulti.filterInstallState, "");
  assert.deepEqual(restoredMulti.filterStatuses, ["Not started"]);
  assert.equal(restoredMulti.filterSourceMatch, "all");
  assert.equal(restoredMulti.filterTagMatch, "all");
  assert.equal(restoredMulti.filterGroups[0]?.filterTagMatch, "any");
  assert.equal(restoredMulti.filterGroups[1]?.filterSourceMatch, "all");

  // Selected index is clamped to the valid range and groups are capped at 4.
  const clampedHigh = normalizeLibraryViewState({
    filterGroups: [
      { filterEngines: ["Ren'Py"] },
      { filterEngines: ["Unity"] },
      { filterEngines: ["RPGM"] },
      { filterEngines: ["HTML"] },
      { filterEngines: ["Flash"] },
    ],
    filterSelectedGroup: 99,
  });
  assert.equal(clampedHigh.filterGroups.length, 4);
  assert.equal(clampedHigh.filterSelectedGroup, 3);
  assert.deepEqual(clampedHigh.filterEngines, ["HTML"]);

  const clampedNeg = normalizeLibraryViewState({
    filterGroups: [{ filterEngines: ["Ren'Py"] }, { filterEngines: ["Unity"] }],
    filterSelectedGroup: -2,
  });
  assert.equal(clampedNeg.filterSelectedGroup, 0);

  // Broken group lists load as one empty group (ignoring stale flat fields).
  for (const broken of ["not-an-array", 42, null, [], [null, "bad", 7]]) {
    const recovered = normalizeLibraryViewState({
      filterStatuses: ["Playing"],
      filterGroups: broken,
      filterSelectedGroup: 2,
    });
    assert.equal(recovered.filterGroups.length, 1);
    assert.equal(recovered.filterSelectedGroup, 0);
    assert.deepEqual(recovered.filterStatuses, []);
    assert.equal(recovered.filterTagMatch, "all");
    assert.equal(recovered.filterSourceMatch, "any");
  }

  // Unknown match values fall back to defaults.
  const badMatch = normalizeLibraryViewState({
    filterTagMatch: "some",
    filterSourceMatch: "none",
  });
  assert.equal(badMatch.filterTagMatch, "all");
  assert.equal(badMatch.filterSourceMatch, "any");
});

test("presets round trip OR groups and match choices, drop empty groups, and load older presets as one group", () => {
  // Old preset without filterTagMatch, filterSourceMatch, or orGroups loads as 1 group with defaults.
  const oldPreset = normalizeFilterPreset({
    name: "Legacy",
    filterEngines: ["Ren'Py"],
    sortBy: "title",
    sortDir: "asc",
  });
  assert.ok(oldPreset);
  assert.equal(oldPreset.filterTagMatch, "all");
  assert.equal(oldPreset.filterSourceMatch, "any");
  assert.deepEqual(oldPreset.orGroups, []);
  const oldGroups = presetToFilterGroups(oldPreset);
  assert.equal(oldGroups.length, 1);
  assert.deepEqual(oldGroups[0]?.filterEngines, ["Ren'Py"]);
  assert.equal(oldGroups[0]?.filterTagMatch, "all");
  assert.equal(oldGroups[0]?.filterSourceMatch, "any");

  // Building from groups drops empty groups, keeps group 1 flat, and puts groups 2..4 in orGroups.
  const built = buildFilterPresetFromGroups(
    " Up next ",
    [
      { ...oldGroups[0]!, filterEngines: [], filterInstallState: "installed", filterStatuses: ["Plan to play"], filterTagMatch: "any" },
      { ...oldGroups[0]!, filterEngines: [] }, // empty -> dropped
      { ...oldGroups[0]!, filterEngines: [], filterOwnership: "wishlist", filterInstallState: "", filterStatuses: ["Not started"], filterSourceMatch: "all", filterSources: ["f95", "lc"] },
    ],
    { sortBy: "weighted_rating", sortDir: "desc" },
  );
  assert.equal(built.name, "Up next");
  assert.equal(built.filterInstallState, "installed");
  assert.equal(built.filterTagMatch, "any");
  assert.equal(built.orGroups.length, 1);
  assert.equal(built.orGroups[0]?.filterOwnership, "wishlist");
  assert.equal(built.orGroups[0]?.filterInstallState, "");
  assert.equal(built.orGroups[0]?.filterSourceMatch, "all");

  // Smart collection loader preserves all groups and match choices.
  const smart = normalizeSmartCollection(JSON.parse(JSON.stringify(built)));
  assert.ok(smart);
  assert.equal(smart.groups.length, 2);
  assert.equal(smart.groups[0]?.filterTagMatch, "any");
  assert.equal(smart.groups[1]?.filterSourceMatch, "all");
  assert.deepEqual(smart.groups[1]?.filterSources, ["f95", "lc"]);

  // Malformed orGroups entries are dropped, extra entries beyond 3 are truncated, and bad match values default.
  const sanitized = normalizeFilterPreset({
    name: "Dirty",
    filterEngines: ["Ren'Py"],
    filterTagMatch: "bogus",
    filterSourceMatch: "bogus",
    orGroups: [
      null,
      "bad",
      { filterEngines: ["Unity"], filterTagMatch: "any" },
      { filterEngines: ["RPGM"] },
      { filterEngines: ["HTML"] },
      { filterEngines: ["Flash"] },
    ],
  });
  assert.ok(sanitized);
  assert.equal(sanitized.filterTagMatch, "all");
  assert.equal(sanitized.filterSourceMatch, "any");
  assert.equal(sanitized.orGroups.length, 3);
  assert.deepEqual(sanitized.orGroups.map((g) => g.filterEngines[0]), ["Unity", "RPGM", "HTML"]);
  assert.equal(sanitized.orGroups[0]?.filterTagMatch, "any");
});

test("No tags survives tag validation in the library, OR groups and presets", () => {
  const tags = [NO_TAGS_FILTER, "sandbox", "unknown"];
  assert.deepEqual(normalizeFilterTags(tags, ["Sandbox"]), [NO_TAGS_FILTER, "Sandbox"]);
  assert.deepEqual(normalizeFilterTags(tags, []), [NO_TAGS_FILTER]);
  const group = { filterExcludedTags: tags };
  const options = { validTags: [] };
  const state = normalizeLibraryViewState({ filterGroups: [{ filterTags: tags }, group] }, options);
  assert.deepEqual(state.filterGroups[1]?.filterExcludedTags, [NO_TAGS_FILTER]);
  const preset = normalizeFilterPreset({ name: "Needs tags", filterTags: tags, orGroups: [group] }, options);
  assert.deepEqual(preset?.filterTags, [NO_TAGS_FILTER]);
  assert.deepEqual(preset?.orGroups[0]?.filterExcludedTags, [NO_TAGS_FILTER]);
});
