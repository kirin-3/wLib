// SPDX-License-Identifier: GPL-3.0-or-later
import { strict as assert } from "node:assert";
import { test } from "node:test";
import { emptyFilterSet, type LibraryFilterSet } from "./libraryFilters.ts";
import { engineFilterKey, tagFilterKey } from "./libraryGames.ts";
import {
  installPillDisplay,
  isQuickFilterLocked,
  ownershipPillDisplay,
  pinnedTagKeysWithLocked,
  ratingPillDisplay,
  statusPillDisplay,
  threadStatePillDisplay,
  triStatePillDisplay,
} from "./smartCollectionDisplay.ts";

const withRules = (overrides: Partial<LibraryFilterSet>): LibraryFilterSet => ({
  ...emptyFilterSet(),
  ...overrides,
});

test("locked smart collection rules override pill display and cannot be cleared from the pane", () => {
  const rules = withRules({
    filterCollection: "Favorites",
    filterStatuses: ["Playing"],
    filterOwnership: "owned",
    filterInstallState: "installed",
    filterMinRating: "4.0",
    filterThreadStates: ["finished"],
    filterSources: ["f95"],
    filterExcludedSources: ["dlsite"],
    filterEngines: ["Unity"],
    filterExcludedEngines: ["RPGM"],
    filterTags: ["RPG"],
    filterExcludedTags: ["Netorare"],
  });

  assert.equal(isQuickFilterLocked(withRules({ filterCollection: "Update checks off" }), "Update checks off"), true);
  assert.equal(isQuickFilterLocked(rules, "Favorites"), true);
  assert.equal(isQuickFilterLocked(rules, "Updates available"), false);
  assert.equal(isQuickFilterLocked(null, "Favorites"), false);
  assert.equal(isQuickFilterLocked(emptyFilterSet(), "All"), false);

  assert.deepEqual(statusPillDisplay(rules, [], "playing"), { state: "include", locked: true });
  assert.deepEqual(statusPillDisplay(rules, ["Completed"], "Completed"), { state: "include", locked: false });
  assert.deepEqual(statusPillDisplay(rules, [], "Completed"), { state: "neutral", locked: false });

  assert.deepEqual(ownershipPillDisplay(rules, "", "owned"), { state: "include", locked: true });
  assert.deepEqual(ownershipPillDisplay(rules, "wishlist", "wishlist"), { state: "include", locked: false });

  assert.deepEqual(installPillDisplay(rules, "", "installed"), { state: "include", locked: true });
  assert.deepEqual(installPillDisplay(rules, "not_installed", "not_installed"), { state: "include", locked: false });

  assert.deepEqual(ratingPillDisplay(rules, "", "4.0"), { state: "include", locked: true });
  assert.deepEqual(ratingPillDisplay(rules, "4.5", "4.5"), { state: "include", locked: false });

  assert.deepEqual(threadStatePillDisplay(rules, [], "finished"), { state: "include", locked: true });
  assert.deepEqual(threadStatePillDisplay(rules, ["ongoing"], "ongoing"), { state: "include", locked: false });

  assert.deepEqual(triStatePillDisplay(rules.filterSources, rules.filterExcludedSources, [], [], "f95"), {
    state: "include",
    locked: true,
  });
  assert.deepEqual(triStatePillDisplay(rules.filterSources, rules.filterExcludedSources, [], [], "dlsite"), {
    state: "exclude",
    locked: true,
  });
  assert.deepEqual(triStatePillDisplay(rules.filterSources, rules.filterExcludedSources, ["lc"], [], "lc"), {
    state: "include",
    locked: false,
  });

  assert.deepEqual(
    triStatePillDisplay(rules.filterEngines, rules.filterExcludedEngines, [], [], "Unity", engineFilterKey),
    { state: "include", locked: true },
  );
  assert.deepEqual(
    triStatePillDisplay(rules.filterEngines, rules.filterExcludedEngines, [], [], "RPGM", engineFilterKey),
    { state: "exclude", locked: true },
  );

  assert.deepEqual(
    triStatePillDisplay(rules.filterTags, rules.filterExcludedTags, [], [], "rpg", tagFilterKey),
    { state: "include", locked: true },
  );
  assert.deepEqual(
    triStatePillDisplay(rules.filterTags, rules.filterExcludedTags, [], [], "netorare", tagFilterKey),
    { state: "exclude", locked: true },
  );
});

test("pinnedTagKeysWithLocked pins locked smart tags alongside ad-hoc tags without duplicates", () => {
  const rules = withRules({
    filterTags: ["RPG"],
    filterExcludedTags: ["Netorare"],
  });
  assert.deepEqual(
    pinnedTagKeysWithLocked(rules, ["Sandbox", "rpg"], ["Horror"]),
    ["rpg", "sandbox", "horror", "netorare"],
  );
  assert.deepEqual(pinnedTagKeysWithLocked(null, ["Sandbox"], []), ["sandbox"]);
});
