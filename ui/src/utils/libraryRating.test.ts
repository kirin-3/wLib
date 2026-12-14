// SPDX-License-Identifier: GPL-3.0-or-later
import { strict as assert } from "node:assert";
import { test } from "node:test";
import { emptyFilterSet, type FilterableGame, type LibraryFilterSet } from "./libraryFilters.ts";
import {
  countGamesWithoutRatingData,
  filterSetWithoutMinRating,
  formatUnratedExcludedNote,
} from "./libraryRating.ts";

const makeGame = (overrides: Partial<FilterableGame> = {}): FilterableGame => ({
  exe_path: "/games/a/game.exe",
  is_favorite: 0,
  version: "1.0",
  latest_version: "1.0",
  skipped_version: "",
  last_played_version: "1.0",
  finished_version: "",
  last_played: null,
  play_status: "Playing",
  status: "",
  f95_url: "https://f95zone.to/threads/a.1/",
  lc_url: "",
  links: [],
  thread_completed: 0,
  thread_onhold: 0,
  thread_abandoned: 0,
  rating: "4.5/5 (120 reviews)",
  rating_count: 120,
  engine: "Unity",
  tags: "rpg",
  developer: "Studio",
  language: "English",
  ...overrides,
});

const withRules = (overrides: Partial<LibraryFilterSet>): LibraryFilterSet => ({
  ...emptyFilterSet(),
  ...overrides,
});

test("countGamesWithoutRatingData returns 0 when no rating filter is active", () => {
  const games = [
    makeGame({ rating: "", rating_count: null }),
    makeGame({ rating: "4.6/5 (133 reviews)", rating_count: null }),
  ];
  assert.equal(countGamesWithoutRatingData(games, emptyFilterSet()), 0);
  assert.equal(countGamesWithoutRatingData(games, withRules({ filterStatuses: ["Playing"] })), 0);
});

test("countGamesWithoutRatingData counts only candidates matching other filters that lack rating data", () => {
  const ratedHigh = makeGame({ play_status: "Playing", rating: "4.6/5", rating_count: 200 });
  const ratedLow = makeGame({ play_status: "Playing", rating: "3.1/5", rating_count: 200 });
  const noCount = makeGame({ play_status: "Playing", rating: "4.6/5", rating_count: null });
  const unrated = makeGame({ play_status: "Playing", rating: "", rating_count: null });
  const otherStatusNoCount = makeGame({ play_status: "Completed", rating: "4.8/5", rating_count: null });

  const all = [ratedHigh, ratedLow, noCount, unrated, otherStatusNoCount];

  // Playing + 4.0+: only the 2 Playing games without rating_count are counted (not ratedLow, not Completed).
  assert.equal(
    countGamesWithoutRatingData(all, withRules({ filterStatuses: ["Playing"], filterMinRating: "4.0" })),
    2,
  );
  // All + 4.0+: 3 games lack rating_count.
  assert.equal(
    countGamesWithoutRatingData(all, withRules({ filterMinRating: "4.0" })),
    3,
  );
});

test("countGamesWithoutRatingData respects smart collection rating rules and extra user filters", () => {
  const playingRated = makeGame({ play_status: "Playing", engine: "Unity", rating: "4.5", rating_count: 100 });
  const playingUnratedUnity = makeGame({ play_status: "Playing", engine: "Unity", rating: "4.5", rating_count: null });
  const playingUnratedRpgm = makeGame({ play_status: "Playing", engine: "RPGM", rating: "", rating_count: null });
  const completedUnratedUnity = makeGame({ play_status: "Completed", engine: "Unity", rating: "", rating_count: null });

  const games = [playingRated, playingUnratedUnity, playingUnratedRpgm, completedUnratedUnity];
  const smartRules = withRules({ filterStatuses: ["Playing"], filterMinRating: "4.0" });

  // Smart tab alone: 2 Playing games lack rating data.
  assert.equal(countGamesWithoutRatingData(games, emptyFilterSet(), smartRules), 2);
  // Smart tab + ad-hoc engine=Unity filter: only 1 candidate lacks rating data.
  assert.equal(countGamesWithoutRatingData(games, withRules({ filterEngines: ["Unity"] }), smartRules), 1);
  // Smart tab without rating rule + user rating filter: respects smart status rule.
  const smartNoRating = withRules({ filterStatuses: ["Playing"] });
  assert.equal(countGamesWithoutRatingData(games, withRules({ filterMinRating: "4.0" }), smartNoRating), 2);
});

test("countGamesWithoutRatingData skips unrated games that another OR group shows", () => {
  const playingUnrated = makeGame({ play_status: "Playing", rating: "", rating_count: null });
  const completedUnrated = makeGame({ play_status: "Completed", rating: "", rating_count: null });
  const games = [playingUnrated, completedUnrated];
  const groups = [
    withRules({ filterStatuses: ["Playing"], filterMinRating: "4.0" }),
    withRules({ filterStatuses: ["Completed"] }),
  ];
  // Group 2 shows the Completed game, so only the Playing game is hidden by the rating rule.
  assert.equal(countGamesWithoutRatingData(games, groups), 1);
  // The same holds for the groups of a smart collection.
  assert.equal(countGamesWithoutRatingData(games, emptyFilterSet(), groups), 1);
});

test("filterSetWithoutMinRating clears only filterMinRating", () => {
  const rules = withRules({ filterStatuses: ["Playing"], filterMinRating: "4.5" });
  const stripped = filterSetWithoutMinRating(rules);
  assert.equal(stripped.filterMinRating, "");
  assert.deepEqual(stripped.filterStatuses, ["Playing"]);
  assert.equal(rules.filterMinRating, "4.5");
});

test("formatUnratedExcludedNote handles zero, singular, and plural", () => {
  assert.equal(formatUnratedExcludedNote(0), "");
  assert.equal(formatUnratedExcludedNote(-2), "");
  assert.equal(formatUnratedExcludedNote(1), "1 game has no rating data and is not included.");
  assert.equal(formatUnratedExcludedNote(7), "7 games have no rating data and are not included.");
});
