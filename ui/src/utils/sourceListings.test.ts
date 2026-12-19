// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";

import type { SourceListing, SourceListingProvider } from "../services/api.ts";
import { buildListingGroups, listingChoiceMessage, otherListingCount } from "./sourceListings.ts";

const listing = (overrides: Partial<SourceListing>): SourceListing => ({
  site: "animesharing",
  external_id: "1",
  key: "animesharing:1",
  url: "https://www.anime-sharing.com/threads/1/",
  relation: "alternative",
  evidence: "work_code",
  language: "",
  own: false,
  ignored: false,
  selectable: true,
  default: false,
  chosen: false,
  replace_key: "",
  ...overrides,
});

const provider = (overrides: Partial<SourceListingProvider>): SourceListingProvider => ({
  site: "animesharing",
  display_name: "Anime-Sharing",
  chosen_id: "",
  dormant: false,
  listings: [],
  ...overrides,
});

test("a single own link needs no extra controls", () => {
  const groups = buildListingGroups([
    provider({ site: "f95", display_name: "F95Zone", listings: [listing({ site: "f95", own: true, relation: "own" })] }),
    provider({ listings: [listing({ default: true }), listing({ external_id: "2", key: "animesharing:2", language: "English" })] }),
    provider({ site: "dlsite", display_name: "DLsite", chosen_id: "RJ09", dormant: true, listings: [listing({ site: "dlsite" })] }),
  ]);
  assert.deepEqual(groups.map((group) => group.site), ["animesharing", "dlsite"]);
  assert.equal(groups[0]?.rows[1]?.label, "Same work · English");
  assert.equal(otherListingCount(groups), 2);
  assert.match(groups[1]?.note ?? "", /not available now/);
  assert.equal(groups[1]?.canReset, true);
});

test("actions follow the listing: use, ignore, restore and replace", () => {
  const [group] = buildListingGroups([
    provider({
      site: "f95",
      display_name: "F95Zone",
      listings: [
        listing({ site: "f95", relation: "own", own: true, default: true, selectable: false }),
        listing({ site: "f95", external_id: "9", key: "f95:9", selectable: false, replace_key: "f95:9" }),
        listing({ site: "f95", external_id: "8", key: "f95:8", relation: "ambiguous", selectable: false, ignored: true, replace_key: "f95:8" }),
      ],
    }),
  ]);
  const [own, other, ambiguous] = group?.rows ?? [];
  assert.deepEqual([own?.canUse, own?.canIgnore, own?.canRestore, own?.canReplace], [false, false, false, false]);
  assert.deepEqual([other?.canUse, other?.canIgnore, other?.canReplace], [false, true, true]);
  assert.equal(ambiguous?.label, "Several works");
  assert.deepEqual([ambiguous?.canIgnore, ambiguous?.canRestore, ambiguous?.canReplace], [false, true, false]);
  const [stores] = buildListingGroups([
    provider({
      listings: [
        listing({ own: true, relation: "own", default: true }),
        listing({ external_id: "2", key: "animesharing:2", own: true, relation: "own", ignored: true, selectable: false }),
        listing({ external_id: "3", key: "animesharing:3" }),
      ],
    }),
  ]);
  const [first, turnedOff, chooseable] = stores?.rows ?? [];
  assert.deepEqual([first?.canUse, first?.canIgnore], [false, true]);
  assert.deepEqual([turnedOff?.canUse, turnedOff?.canRestore], [false, true]);
  assert.equal(chooseable?.canUse, true);
});

test("the undo message names the choice", () => {
  assert.equal(listingChoiceMessage("DLsite", "RJ02"), "DLsite now uses listing RJ02.");
  assert.equal(listingChoiceMessage("DLsite", ""), "DLsite uses the automatic listing again.");
});

test("a lone related listing can be chosen and a missing provider can be reset", () => {
  const [single, missing] = buildListingGroups([
    provider({ listings: [listing({ relation: "canonical" })] }),
    provider({ site: "dlsite", display_name: "DLsite", chosen_id: "RJ09", dormant: true }),
  ]);
  assert.equal(single?.rows[0]?.canUse, true);
  assert.equal(missing?.canReset, true);
  assert.match(missing?.note ?? "", /RJ09/);
  assert.doesNotMatch(missing?.note ?? "", /uses/);
});
