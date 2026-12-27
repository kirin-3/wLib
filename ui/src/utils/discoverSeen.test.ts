// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { discoverSeenMessage, discoverSinceText, usableDiscoverSorts, usableDiscoverView } from "./discoverSeen.ts";
import { discoverCountText } from "./discoverTaste.ts";
import {
  activeDiscoverFilterCount,
  clearDiscoverFilters,
  defaultDiscoverView,
  describeDiscoverNoResults,
  discoverFilterChips,
  discoverQuery,
  normalizeDiscoverView,
  removeDiscoverFilter,
  type DiscoverViewState,
} from "./discoverView.ts";

const view = (state: Partial<DiscoverViewState> = {}): DiscoverViewState => ({ ...defaultDiscoverView(), newOnly: true, ...state });

test("New games is a filter with a chip, and Clear all turns it off", () => {
  assert.equal(defaultDiscoverView().newOnly, false);
  assert.equal(discoverQuery(view(), "").new_only, true);
  assert.equal(discoverQuery(defaultDiscoverView(), "").new_only, false);
  const state = view({ statuses: ["ongoing"], hideLibrary: true });
  const chips = discoverFilterChips(state);
  assert.deepEqual(chips.map((chip) => chip.label), ["Ongoing", "New games", "Hide library games"]);
  assert.equal(activeDiscoverFilterCount(state), chips.length);
  const chip = chips.find((item) => item.kind === "newOnly")!;
  assert.equal(chip.removeLabel, "Remove filter: New games");
  assert.deepEqual(removeDiscoverFilter(state, chip), { ...state, newOnly: false });
  assert.equal(clearDiscoverFilters(state).newOnly, false);
});

test("a stored view keeps the filter, and one without the key has it off", () => {
  const stored = (extra: object) => normalizeDiscoverView({ version: 1, ...extra });
  assert.equal(stored({ newOnly: true, sort: "added" }).newOnly, true);
  assert.equal(stored({ sort: "added" }).sort, "added");
  assert.equal(stored({ hideLibrary: true }).newOnly, false);
  assert.equal(stored({ newOnly: 1 }).newOnly, false);
});

test("a catalog without dates leaves the filter and the sort out", () => {
  const state = view({ sort: "added", hideLibrary: true });
  assert.equal(usableDiscoverView(state, true), state);
  const usable = usableDiscoverView(state, false);
  assert.deepEqual([usable.newOnly, usable.sort, usable.hideLibrary], [false, "updated", true]);
  assert.equal(activeDiscoverFilterCount(usable), 1);
  // The stored choices are untouched, and another sort stays.
  assert.deepEqual([state.newOnly, state.sort], [true, "added"]);
  assert.equal(usableDiscoverView(view({ sort: "title" }), false).sort, "title");
  assert.ok(usableDiscoverSorts(true).some((sort) => sort.label === "Recently added"));
  assert.ok(!usableDiscoverSorts(false).some((sort) => sort.key === "added"));
  assert.equal(usableDiscoverSorts(true).length, usableDiscoverSorts(false).length + 1);
});

test("a site turned off in Settings is no filter, and returns with the site", () => {
  const state = view({ newOnly: false, includeSites: ["vndb", "f95"], excludeSites: ["steam"] });
  assert.equal(usableDiscoverView(state, true, ["dlsite"]), state);
  const usable = usableDiscoverView(state, true, ["vndb", "steam"]);
  assert.deepEqual([usable.includeSites, usable.excludeSites], [["f95"], []]);
  assert.deepEqual(discoverFilterChips(usable).map((chip) => chip.value), ["f95"]);
  assert.equal(activeDiscoverFilterCount(usable), 1);
  assert.equal(activeDiscoverFilterCount(usableDiscoverView(view({ newOnly: false, includeSites: ["vndb"] }), true, ["vndb"])), 0);
  assert.deepEqual(state.includeSites, ["vndb", "f95"]);
});

test("no new games, alone and with other filters", () => {
  const texts = (state: DiscoverViewState, search = "", hidden = 0) =>
    describeDiscoverNoResults(search, discoverFilterChips(state), undefined, hidden);
  const later = "New ones appear here after a catalog update.";
  assert.deepEqual(texts(view()), { title: "No new games", detail: later });
  assert.deepEqual(texts(view(), "", 2), { title: "No new games", detail: `2 hidden games match. ${later}` });
  assert.deepEqual(texts(view({ includeTags: ["sandbox"] })), {
    title: "No games match your filters",
    detail: "Filters on: sandbox, New games.",
  });
  assert.deepEqual(texts(view(), "witch"), { title: "No games match “witch”", detail: "Filter on: New games." });
});

test("the count row names the seen date", () => {
  const since = discoverSinceText("2026-12-19T12:00:22Z", "en-GB");
  assert.equal(since, "added since 19 Dec 2026");
  assert.equal(discoverSinceText(""), "");
  assert.equal(discoverSinceText("soon"), "");
  assert.equal(discoverCountText(63, 0, false, since), "63 games · added since 19 Dec 2026");
  assert.equal(discoverCountText(1, 2, true, since), "1 game · added since 19 Dec 2026 · without your games · 2 hidden");
  assert.equal(discoverCountText(63, 0, false), "63 games");
});

test("the message of Mark all as seen", () => {
  assert.equal(discoverSeenMessage(300), "All new games are marked as seen (300 games).");
  assert.equal(discoverSeenMessage(1), "All new games are marked as seen (1 game).");
  // Only hidden games were new.
  assert.equal(discoverSeenMessage(0), "All new games are marked as seen.");
});
