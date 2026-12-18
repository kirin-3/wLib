// SPDX-License-Identifier: GPL-3.0-or-later
import { strict as assert } from "node:assert";
import { test } from "node:test";
import { emptyFilterSet, type FilterableGame, type LibraryFilterSet } from "./libraryFilters.ts";
import {
  MAX_FILTER_GROUPS,
  activeFilterGroupCount,
  activeFilterSectionCount,
  addFilterGroup,
  buildFilterChipUnits,
  deleteFilterGroup,
  dropEmptyFilterGroups,
  effectiveFilterGroups,
  filterGroupsEqual,
  filterGroupsHaveRules,
  gameMatchesFilterGroups,
  removeChipInFilterGroups,
} from "./libraryFilterGroups.ts";
import { matchesGameSearch } from "./libraryGames.ts";

const makeGame = (overrides: Partial<FilterableGame> & { title?: string } = {}): FilterableGame & { title: string } => ({
  title: "Alpha",
  exe_path: "/games/alpha/game.sh",
  is_favorite: 0,
  version: "1.0",
  latest_version: "1.0",
  skipped_version: "",
  last_played_version: "1.0",
  finished_version: "",
  last_played: null,
  play_status: "Playing",
  status: "",
  f95_url: "https://f95zone.to/threads/alpha.1/",
  lc_url: "",
  links: [],
  thread_completed: 0,
  thread_onhold: 0,
  thread_abandoned: 0,
  rating: "4.5 (100 reviews)",
  rating_count: 100,
  engine: "Ren'Py",
  tags: "sandbox, 3dcg",
  developer: "Dev",
  language: "English",
  series: "",
  ...overrides,
});

const withRules = (overrides: Partial<LibraryFilterSet>): LibraryFilterSet => ({
  ...emptyFilterSet(),
  ...overrides,
});

test("two groups: (Installed AND Plan to play) OR (Wishlist AND Not started)", () => {
  const installedPlan = makeGame({ title: "Installed Plan", exe_path: "/a", play_status: "Plan to play" });
  const installedNotStarted = makeGame({ title: "Installed Not started", exe_path: "/b", play_status: "Not started" });
  const wishlistPlan = makeGame({ title: "Wishlist Plan", exe_path: "", play_status: "Plan to play" });
  const wishlistNotStarted = makeGame({ title: "Wishlist Not started", exe_path: "", play_status: "Not started" });

  const groups = [
    withRules({ filterInstallState: "installed", filterStatuses: ["Plan to play"] }),
    withRules({ filterOwnership: "wishlist", filterStatuses: ["Not started"] }),
  ];

  const matched = [installedPlan, installedNotStarted, wishlistPlan, wishlistNotStarted]
    .filter((game) => gameMatchesFilterGroups(game, groups))
    .map((game) => game.title);

  assert.deepEqual(matched, ["Installed Plan", "Wishlist Not started"]);
});

test("game matching both groups is returned once and empty groups are ignored", () => {
  const renpyFav = makeGame({ title: "RenPy Fav", engine: "Ren'Py", is_favorite: 1 });
  const unity = makeGame({ title: "Unity", engine: "Unity", is_favorite: 0 });

  // Matches both groups -> appears once in filter output.
  const bothGroups = [
    withRules({ filterEngines: ["Ren'Py"] }),
    withRules({ filterCollection: "Favorites" }),
  ];
  assert.deepEqual(
    [renpyFav, unity].filter((g) => gameMatchesFilterGroups(g, bothGroups)).map((g) => g.title),
    ["RenPy Fav"],
  );

  // Empty second group is ignored (does not match everything).
  const withEmpty = [withRules({ filterEngines: ["Ren'Py"] }), emptyFilterSet()];
  assert.equal(gameMatchesFilterGroups(renpyFav, withEmpty), true);
  assert.equal(gameMatchesFilterGroups(unity, withEmpty), false);

  // No active group matches every game.
  assert.equal(filterGroupsHaveRules([emptyFilterSet(), emptyFilterSet()]), false);
  assert.equal(gameMatchesFilterGroups(unity, [emptyFilterSet(), emptyFilterSet()]), true);
  assert.equal(gameMatchesFilterGroups(unity, []), true);
});

test("search combines with OR groups across all groups", () => {
  const academyInstalled = makeGame({ title: "Academy Days", exe_path: "/a", play_status: "Plan to play" });
  const academyWishlist = makeGame({ title: "Academy Nights", exe_path: "", play_status: "Not started" });
  const otherInstalled = makeGame({ title: "Forest Tale", exe_path: "/c", play_status: "Plan to play" });
  const groups = [
    withRules({ filterInstallState: "installed", filterStatuses: ["Plan to play"] }),
    withRules({ filterOwnership: "wishlist", filterStatuses: ["Not started"] }),
  ];
  const shown = [academyInstalled, academyWishlist, otherInstalled]
    .filter((g) => matchesGameSearch({ id: 1, ...g }, "academy") && gameMatchesFilterGroups(g, groups))
    .map((g) => g.title);
  assert.deepEqual(shown, ["Academy Days", "Academy Nights"]);
});

test("addFilterGroup appends empty groups up to cap 4 and selects the new group", () => {
  const g1 = withRules({ filterStatuses: ["Plan to play"] });
  let state = addFilterGroup([g1], 0);
  assert.equal(state.groups.length, 2);
  assert.equal(state.selectedIndex, 1);
  assert.deepEqual(state.groups[1], emptyFilterSet());

  state = addFilterGroup(state.groups, state.selectedIndex);
  assert.equal(state.groups.length, 3);
  assert.equal(state.selectedIndex, 2);

  state = addFilterGroup(state.groups, state.selectedIndex);
  assert.equal(state.groups.length, MAX_FILTER_GROUPS);
  assert.equal(state.selectedIndex, 3);

  // Cap at 4: adding again keeps 4 groups.
  const capped = addFilterGroup(state.groups, 1);
  assert.equal(capped.groups.length, 4);
  assert.equal(capped.selectedIndex, 1);
});

test("deleteFilterGroup removes, renumbers, and selects the previous group", () => {
  const g1 = withRules({ filterEngines: ["Ren'Py"] });
  const g2 = withRules({ filterEngines: ["Unity"] });
  const g3 = withRules({ filterEngines: ["RPGM"] });

  // Delete group 2 of 3 -> 2 groups, old group 3 is now group 2, group 1 selected.
  const delMiddle = deleteFilterGroup([g1, g2, g3], 1);
  assert.equal(delMiddle.groups.length, 2);
  assert.deepEqual(delMiddle.groups[0]?.filterEngines, ["Ren'Py"]);
  assert.deepEqual(delMiddle.groups[1]?.filterEngines, ["RPGM"]);
  assert.equal(delMiddle.selectedIndex, 0);

  // Delete group 1 of 2 -> 1 group left, group 1 selected.
  const delFirst = deleteFilterGroup([g1, g2], 0);
  assert.equal(delFirst.groups.length, 1);
  assert.deepEqual(delFirst.groups[0]?.filterEngines, ["Unity"]);
  assert.equal(delFirst.selectedIndex, 0);

  // Delete group 3 of 3 -> group 2 selected.
  const delLast = deleteFilterGroup([g1, g2, g3], 2);
  assert.equal(delLast.groups.length, 2);
  assert.equal(delLast.selectedIndex, 1);

  // Deleting when only 1 group keeps it.
  const delOnly = deleteFilterGroup([g1], 0);
  assert.equal(delOnly.groups.length, 1);
  assert.equal(delOnly.selectedIndex, 0);
});

test("removeChipInFilterGroups removes only that group's chip and drops an emptied group", () => {
  const g1 = withRules({ filterStatuses: ["Playing"], filterEngines: ["Ren'Py"] });
  const g2 = withRules({ filterStatuses: ["Playing"] });

  // Removing Playing from group 2 leaves group 1 untouched and drops now-empty group 2.
  const afterDrop = removeChipInFilterGroups([g1, g2], 1, 1, { kind: "status", value: "Playing", excluded: false });
  assert.equal(afterDrop.groups.length, 1);
  assert.deepEqual(afterDrop.groups[0]?.filterStatuses, ["Playing"]);
  assert.deepEqual(afterDrop.groups[0]?.filterEngines, ["Ren'Py"]);
  assert.equal(afterDrop.selectedIndex, 0);

  // Removing the last chip of group 1 when 2 groups exist removes group 1 and shifts group 2 to index 0.
  const g1Single = withRules({ filterEngines: ["Ren'Py"] });
  const g2Active = withRules({ filterStatuses: ["Playing"] });
  const dropFirst = removeChipInFilterGroups([g1Single, g2Active], 1, 0, { kind: "engine", value: "Ren'Py", excluded: false });
  assert.equal(dropFirst.groups.length, 1);
  assert.deepEqual(dropFirst.groups[0]?.filterStatuses, ["Playing"]);
  assert.equal(dropFirst.selectedIndex, 0);

  // Removing the last chip when only 1 group exists leaves one empty group.
  const singleEmpty = removeChipInFilterGroups([g1Single], 0, 0, { kind: "engine", value: "Ren'Py", excluded: false });
  assert.equal(singleEmpty.groups.length, 1);
  assert.equal(filterGroupsHaveRules(singleEmpty.groups), false);
  assert.equal(singleEmpty.selectedIndex, 0);
});

test("dropEmptyFilterGroups removes empty groups for save", () => {
  const g1 = withRules({ filterEngines: ["Ren'Py"] });
  const g2 = emptyFilterSet();
  const g3 = withRules({ filterTagMatch: "any" }); // match choice alone is not a rule
  const g4 = withRules({ filterExcludedTags: ["netorare"] });

  const kept = dropEmptyFilterGroups([g1, g2, g3, g4]);
  assert.equal(kept.length, 2);
  assert.deepEqual(kept[0]?.filterEngines, ["Ren'Py"]);
  assert.deepEqual(kept[1]?.filterExcludedTags, ["netorare"]);
});

test("activeFilterGroupCount sums active sections over all groups and ignores match choices", () => {
  assert.equal(activeFilterSectionCount(emptyFilterSet()), 0);
  assert.equal(activeFilterSectionCount(withRules({ filterTagMatch: "any", filterSourceMatch: "all" })), 0);

  // Excluded tag + excluded engine = 2 sections.
  assert.equal(
    activeFilterSectionCount(withRules({ filterExcludedTags: ["netorare"], filterExcludedEngines: ["RPGM"] })),
    2,
  );
  // Two tags in one section still count as 1 section.
  assert.equal(
    activeFilterSectionCount(withRules({ filterTags: ["3dcg", "sandbox"], filterExcludedTags: ["netorare"] })),
    1,
  );
  // Two groups with install state + play status each = 4.
  const groups = [
    withRules({ filterInstallState: "installed", filterStatuses: ["Plan to play"] }),
    withRules({ filterOwnership: "wishlist", filterStatuses: ["Not started"] }),
  ];
  assert.equal(activeFilterGroupCount(groups), 4);
});

test("buildFilterChipUnits builds per-group chip units with group-indexed keys and match labels", () => {
  const groups = [
    withRules({ filterInstallState: "installed", filterTags: ["3dcg"], filterTagMatch: "any" }),
    emptyFilterSet(),
  ];
  const units = buildFilterChipUnits(groups, 1, {
    statusLabels: { playing: "Playing" },
    sourceLabels: { f95: "F95Zone" },
  });
  assert.equal(units.length, 2);
  assert.equal(units[0]?.groupNumber, 1);
  assert.equal(units[0]?.selected, false);
  assert.equal(units[0]?.empty, false);
  assert.deepEqual(units[0]?.chips.map((c) => [c.key, c.label, c.groupIndex]), [
    ["g0:install:installed", "Install state: Installed", 0],
    ["g0:tag:3dcg", "Any tag: 3dcg", 0],
  ]);
  assert.equal(units[1]?.groupNumber, 2);
  assert.equal(units[1]?.selected, true);
  assert.equal(units[1]?.empty, true);
  assert.deepEqual(units[1]?.chips, []);
});

test("effectiveFilterGroups swaps only the selected slot and filterGroupsEqual compares deeply", () => {
  const g1 = withRules({ filterEngines: ["Ren'Py"] });
  const g2 = withRules({ filterEngines: ["Unity"] });
  const live = withRules({ filterEngines: ["RPGM"] });
  const effective = effectiveFilterGroups([g1, g2], 1, live);
  assert.equal(filterGroupsEqual(effective, [g1, live]), true);
  assert.equal(filterGroupsEqual(effective, [g1, g2]), false);
});

test("source issues count as one filter group, produce chips, and clear cleanly", () => {
  const twoIssues = withRules({ filterSourceIssues: ["better_source", "source_off"] });
  assert.equal(activeFilterSectionCount(twoIssues), 1);
  assert.equal(activeFilterGroupCount([twoIssues]), 1);
  const units = buildFilterChipUnits([twoIssues], 0, { statusLabels: {}, sourceLabels: {} });
  assert.deepEqual(
    units[0]!.chips.map((c) => c.label),
    ["Source issue: Additional source available", "Source issue: Source turned off"],
  );
  const afterRemove = removeChipInFilterGroups([twoIssues], 0, 0, units[0]!.chips[0]!);
  assert.deepEqual(afterRemove.groups[0]!.filterSourceIssues, ["source_off"]);
  const afterClear = emptyFilterSet();
  assert.deepEqual(afterClear.filterSourceIssues, []);
  assert.equal(activeFilterSectionCount(afterClear), 0);
});


test("ownership-only group starts a clean second group and removing ownership keeps install state", () => {
  const first = withRules({ filterOwnership: "owned", filterInstallState: "not_installed" });
  const added = addFilterGroup([first], 0);
  assert.equal(added.groups.length, 2);
  assert.equal(added.selectedIndex, 1);
  assert.equal(added.groups[0]?.filterOwnership, "owned");
  assert.equal(added.groups[0]?.filterInstallState, "not_installed");
  assert.equal(added.groups[1]?.filterOwnership, "");
  assert.equal(added.groups[1]?.filterInstallState, "");

  const removed = removeChipInFilterGroups(added.groups, 0, 0, {
    kind: "ownership",
    value: "owned",
    excluded: false,
  });
  assert.equal(removed.groups[0]?.filterOwnership, "");
  assert.equal(removed.groups[0]?.filterInstallState, "not_installed");
});
