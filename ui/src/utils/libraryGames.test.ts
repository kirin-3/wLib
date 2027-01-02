// SPDX-License-Identifier: GPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import {
  buildTagFilterOptions,
  NO_TAGS_FILTER,
  countUntaggedGames,
  formatCardRating,
  formatLastPlayed,
  formatLibrarySummary,
  formatPlaytime,
  defaultTargetLabel,
  forgetTargetText,
  formatVersionTargetLabel,
  launchTargetVersionBadge,
  getEffectiveLaunchTargets,
  getOrdinaryLaunchTargets,
  getUpdatableLaunchTargets,
  hasAdditionalLaunchTargets,
  isVersionLaunchTarget,
  compareLibraryGames,
  recentActivityTime,
  naturalCompare,
  gameFolder,
  gameSources,
  matchesSourceFilter,
  gameFilterTags,
  gameTags,
  hasAvailableUpdate,
  hasTagFilter,
  hasUnplayedUpdate,
  isUpdateSkipped,
  hasNewSinceFinished,
  isWishlisted,
  matchesGameSearch,
  matchesTagFilter,
  matchesEngineFilter,
  normalizeVersion,
  toggleTagFilter,
  cycleFilterValue,
  filterValueState,
  setFilterValueState,
  toggleIncludedFilterValue,
  toggleExcludedFilterValue,
  tagFilterKey,
  pinnedTagKeysFor,
  orderTagOptions,
} from "./libraryGames.ts";
import type { GameRecord } from "../services/api.ts";

test("updates ignore whitespace, include unknown installed versions, and disappear after marking", () => {
  assert.equal(
    hasAvailableUpdate({ version: "1.0", latest_version: " 1.0 " }),
    false,
  );
  assert.equal(
    hasAvailableUpdate({ version: "1.0", latest_version: " " }),
    false,
  );
  assert.equal(hasAvailableUpdate({ latest_version: "2.0" }), true);
  assert.equal(
    hasAvailableUpdate({ version: "v0.8", latest_version: "0.8 " }),
    false,
  );
  assert.equal(
    hasAvailableUpdate({
      version: "Ch. 2 Final",
      latest_version: "ch.2 final",
    }),
    false,
  );
  assert.equal(
    hasAvailableUpdate({ version: "v0.08", latest_version: "v0.8" }),
    true,
  );
  const game = { version: "1.0", latest_version: "2.0" };
  assert.equal(hasAvailableUpdate(game), true);
  assert.equal(
    hasAvailableUpdate({ ...game, version: game.latest_version }),
    false,
  );
});

test("recent activity orders added, played, installed and thread release times", () => {
  const game: GameRecord = { id: 1, title: "Game", exe_path: "/game", date_added: "2025-11-01" };
  const played = { ...game, id: 2, last_installed_at: "2025-11-02", last_played: "2026-11-26" };
  const installed = { ...game, id: 3, last_installed_at: "2026-11-27" };
  const released = { ...game, id: 4, latest_site: "f95", f95_latest_at: "2026-11-28" };
  const olderInstall = { ...game, id: 5, last_installed_at: "2026-11-19" };
  const games = [game, played, installed, released, olderInstall];

  assert.deepEqual(games.sort((a, b) => compareLibraryGames(a, b, "recent_activity", "desc"))
    .map(({ id }) => id), [4, 3, 2, 5, 1]);
  assert.deepEqual(games.sort((a, b) => compareLibraryGames(a, b, "recent_activity", "asc"))
    .map(({ id }) => id), [1, 5, 2, 3, 4]);
});

test("recent activity reads only the winning site's version time", () => {
  const game: GameRecord = {
    id: 1, title: "Game", exe_path: "", date_added: "2025-11-01",
    f95_latest_at: "2026-11-01", lc_latest_at: "2026-11-02",
  };

  assert.equal(recentActivityTime({ ...game, latest_site: "f95" }), Date.parse("2026-11-01"));
  assert.equal(recentActivityTime({ ...game, latest_site: "lc" }), Date.parse("2026-11-02"));
  assert.equal(recentActivityTime(game), Date.parse("2025-11-01"));
  assert.equal(recentActivityTime({ ...game, latest_site: "f95", f95_latest_at: "" }), Date.parse("2025-11-01"));
});

test("recent activity ignores invalid times and puts games with none last in either direction", () => {
  const unknown: GameRecord = {
    id: 1, title: "Alpha", exe_path: "", date_added: "unreadable", last_played: "",
    last_installed_at: null, latest_site: "lc", lc_latest_at: "1970-01-01T00:00:00Z",
  };
  const known = { ...unknown, id: 2, title: "Beta", last_played: "1969-12-31" };
  const earlierTitle = { ...known, id: 3, title: "Alpha" };
  const laterId = { ...earlierTitle, id: 4 };

  assert.equal(recentActivityTime(unknown), 0);
  assert.equal(recentActivityTime(known), Date.parse("1969-12-31"));
  for (const direction of ["asc", "desc"] as const) {
    const sorted = [known, laterId, unknown, earlierTitle]
      .sort((a, b) => compareLibraryGames(a, b, "recent_activity", direction));
    assert.deepEqual(sorted.map(({ id }) => id), [3, 4, 2, 1]);
  }
});

test("available updates use version order when it can be determined", () => {
  const game = { exe_path: "/games/demo.sh" };
  assert.equal(hasAvailableUpdate({ ...game, version: "1.3.0", latest_version: "1.2.1" }), false);
  assert.equal(hasAvailableUpdate({ ...game, version: "1.2.1", latest_version: "1.3.0" }), true);
  assert.equal(hasAvailableUpdate({
    ...game,
    version: "v1.1a/UNCEN 3.1",
    latest_version: "1.1a(UNCEN 3.1) Final",
  }), false);
  assert.equal(hasAvailableUpdate({ ...game, version: "0.8k", latest_version: "0.75" }), true);
  assert.equal(hasAvailableUpdate({ ...game, latest_version: "1.0" }), true);
  assert.equal(hasAvailableUpdate({
    ...game,
    version: "0.9",
    latest_version: "1.0",
    skipped_version: "1.0 Final",
  }), true);
});

test("games without an executable are wishlisted and have no update indicator", () => {
  assert.equal(isWishlisted({ exe_path: "  " }), true);
  assert.equal(isWishlisted({ exe_path: "/games/demo.sh" }), false);
  assert.equal(
    hasAvailableUpdate({ exe_path: "", version: "1.0", latest_version: "2.0" }),
    false,
  );
  assert.equal(
    hasAvailableUpdate({
      exe_path: "/games/demo.sh",
      version: "1.0",
      latest_version: "2.0",
    }),
    true,
  );
});

test("new since finished matches any normalized difference and skips unfinished games", () => {
  assert.equal(
    hasNewSinceFinished({ version: "0.7", finished_version: "0.5" }),
    true,
  );
  assert.equal(
    hasNewSinceFinished({ version: "0.7", finished_version: "v0.7" }),
    false,
  );
  assert.equal(
    hasNewSinceFinished({ version: "0.7", finished_version: "" }),
    false,
  );
  assert.equal(hasNewSinceFinished({ version: "0.7" }), false);
  assert.equal(
    hasNewSinceFinished({ version: " 0.7 ", finished_version: " V 0.7 " }),
    false,
  );
  // "Differs" includes downgrades; versions are not ordered.
  assert.equal(
    hasNewSinceFinished({ version: "0.5", finished_version: "0.7" }),
    true,
  );
});

test("search includes title, developer, engine and normalized tags in both storage formats", () => {
  const game: GameRecord = {
    id: 1,
    title: "A Game",
    exe_path: "/game/run",
    developer: "Studio",
    engine: "Ren'Py",
    tags: " fantasy, sci-fi, fantasy, ",
  };
  for (const query of ["a game", "STUDIO", " ren'py ", "sci-fi"])
    assert.equal(matchesGameSearch(game, query), true);
  assert.equal(matchesGameSearch(game, "Unity"), false);
  assert.deepEqual(gameTags(game), ["fantasy", "sci-fi"]);
  assert.deepEqual(gameTags({ tags: [" fantasy ", "", "fantasy", "sci-fi"] }), [
    "fantasy",
    "sci-fi",
  ]);
});

test("tag filters treat names case-insensitively and merge casing variants", () => {
  const games = [
    { tags: "Sandbox, RPG" },
    { tags: "sandbox, rpg" },
    { tags: "Other" },
  ];
  const options = buildTagFilterOptions(games);
  assert.deepEqual(options, [
    { label: "Other", count: 1 },
    { label: "RPG", count: 2 },
    { label: "Sandbox", count: 2 },
  ]);
  // One game carrying both spellings still counts once.
  assert.deepEqual(buildTagFilterOptions([{ tags: "Sandbox, sandbox" }]), [
    { label: "Sandbox", count: 1 },
  ]);

  assert.equal(matchesTagFilter({ tags: "Sandbox" }, ["sandbox"]), true);
  assert.equal(matchesTagFilter({ tags: "sandbox" }, ["Sandbox"]), true);
  assert.equal(matchesTagFilter({ tags: "Sandbox" }, ["Sandbox", "rpg"]), false);
  assert.equal(matchesTagFilter({ tags: "Sandbox, RPG" }, ["sandbox", "rpg"]), true);
  assert.equal(matchesTagFilter({ tags: "Sandbox" }, []), true);

  assert.equal(hasTagFilter(["sandbox"], "Sandbox"), true);
  assert.equal(hasTagFilter(["Sandbox"], "sandbox"), true);
  assert.equal(hasTagFilter(["Other"], "Sandbox"), false);
  assert.deepEqual(toggleTagFilter(["sandbox", "Other"], "Sandbox", false), ["Other"]);
  assert.deepEqual(toggleTagFilter(["sandbox"], "Sandbox", true), ["Sandbox"]);
  assert.deepEqual(toggleTagFilter([], "Sandbox", true), ["Sandbox"]);
});

test("versions normalize the same way the Python mirror does, including non-strings", () => {
  // normalize_version() in core/versions.py coerces with str(value or ""); the UI must
  // not throw on a version that arrived as a number or array, or a single bad
  // row breaks the whole library (updateCount and the sort read every game).
  assert.equal(normalizeVersion("v0.8"), "0.8");
  assert.equal(normalizeVersion("  V 0.8 "), "0.8");
  assert.equal(normalizeVersion(1 as unknown as string), "1");
  assert.equal(normalizeVersion(0 as unknown as string), "");
  assert.equal(normalizeVersion(["1.0"] as unknown as string), "1.0");
  assert.doesNotThrow(() => normalizeVersion({} as unknown as string));
  assert.equal(normalizeVersion(null), "");
  assert.equal(normalizeVersion(undefined), "");

  assert.equal(hasAvailableUpdate({ version: 1 as unknown as string, latest_version: "2.0" }), true);
  assert.equal(
    hasAvailableUpdate({ version: "1.0", latest_version: 2 as unknown as string }),
    true,
  );
  assert.equal(
    hasAvailableUpdate({ version: 1 as unknown as string, latest_version: 1 as unknown as string }),
    false,
  );
  assert.equal(hasNewSinceFinished({ version: 1 as unknown as string, finished_version: "0.5" }), true);
});

test("My rating sorts by the average of the rated categories only", () => {
  const games = [
    { id: 1, title: "All threes", rating_graphics: 3, rating_story: 3, rating_fappability: 3, rating_gameplay: 3 },
    { id: 2, title: "Story only", rating_graphics: 0, rating_story: 5, rating_fappability: 0, rating_gameplay: 0 },
    { id: 3, title: "Unrated", rating_graphics: 0, rating_story: 0, rating_fappability: 0, rating_gameplay: 0 },
    { id: 4, title: "All fours", rating_graphics: 4, rating_story: 4, rating_fappability: 4, rating_gameplay: 4 },
  ];
  const order = (direction: "asc" | "desc") =>
    [...games].sort((a, b) => compareLibraryGames(a, b, "own_rating", direction)).map((game) => game.id);
  assert.deepEqual(order("desc"), [2, 4, 1, 3]);
  assert.deepEqual(order("asc"), [1, 4, 2, 3]);
});

test("table sorts versions naturally, statuses through normalization, and recent dates with missing values last", () => {
  const a: GameRecord = {
    id: 1,
    title: "A",
    exe_path: "",
    version: "1.9",
    status: "completed",
    last_played: "2026-10-01",
    playtime_seconds: 60,
  };
  const b: GameRecord = {
    id: 2,
    title: "B",
    exe_path: "",
    version: "1.10",
    play_status: "Playing",
    last_played: "2026-10-03",
    playtime_seconds: 120,
  };
  for (const field of [
    "title",
    "version",
    "play_status",
    "last_played",
    "playtime_seconds",
  ] as const) {
    assert.ok(compareLibraryGames(a, b, field, "asc") < 0);
    assert.ok(compareLibraryGames(a, b, field, "desc") > 0);
  }
  assert.ok(
    compareLibraryGames(
      b,
      { id: 3, title: "C", exe_path: "" },
      "last_played",
      "desc",
    ) < 0,
  );
  assert.ok(
    compareLibraryGames(
      { ...a, engine: "Ren'Py" },
      { ...b, engine: "Unity" },
      "engine",
      "asc",
    ) < 0,
  );
  const unplayed: GameRecord = { id: 4, title: "D", exe_path: "" };
  for (const direction of ["asc", "desc"] as const) {
    assert.ok(compareLibraryGames(unplayed, a, "last_played", direction) > 0);
    assert.ok(
      compareLibraryGames(a, unplayed, "playtime_seconds", direction) < 0,
    );
    assert.ok(
      compareLibraryGames({ ...a, title: "Z" }, a, "engine", direction) > 0,
    );
  }
});

test("sorting by status follows the names on screen", () => {
  const games = ["Playing", "Completed", "Dropped", "Archived"].map((play_status, id): GameRecord => ({ id, title: play_status, exe_path: "", play_status }));
  const order = (direction: "asc" | "desc") => [...games].sort((a, b) => compareLibraryGames(a, b, "play_status", direction)).map((game) => game.play_status);
  // "Completed" is shown as "Finished", so the custom "Dropped" comes before it.
  assert.deepEqual(order("asc"), ["Archived", "Dropped", "Completed", "Playing"]);
  assert.deepEqual(order("desc"), ["Playing", "Completed", "Dropped", "Archived"]);
});

test("natural compare keeps the localeCompare order with numeric collation", () => {
  const values = ["game 10", "Game 2", "game 2", "Émile", "emile", "Zeta", "alpha 1.10", "alpha 1.9", "", " space", "2nd", "10th", "ß", "ss", "Ärger", "arger"];
  for (const a of values)
    for (const b of values)
      assert.equal(Math.sign(naturalCompare(a, b)), Math.sign(a.localeCompare(b, undefined, { numeric: true })), `${a} vs ${b}`);
  assert.ok(naturalCompare("game 2", "game 10") < 0);
});

test("version sorting treats a leading v as the same version", () => {
  const prefixed: GameRecord = { id: 1, title: "Prefixed", exe_path: "", version: "v0.9" };
  const plain: GameRecord = { id: 2, title: "Plain", exe_path: "", version: "0.10" };
  // 0.9 < 0.10 under the same natural-number rule the version column already
  // uses; the "v" prefix must not flip the two.
  assert.ok(compareLibraryGames(prefixed, plain, "version", "asc") < 0);
  assert.ok(compareLibraryGames(prefixed, plain, "version", "desc") > 0);
  const same: GameRecord = {
    id: 9,
    title: "Same",
    exe_path: "",
    version: "v0.10",
  };
  assert.equal(
    compareLibraryGames(same, { ...same, version: "V 0.10 " }, "version", "asc"),
    0,
  );
});

test("folder actions preserve POSIX and Windows roots and reject bare commands", () => {
  assert.equal(gameFolder("/games/title/run.sh"), "/games/title/");
  assert.equal(gameFolder("/run.sh"), "/");
  assert.equal(gameFolder("C:\\Games\\title\\Game.exe"), "C:\\Games\\title\\");
  assert.equal(gameFolder("C:\\Game.exe"), "C:\\");
  assert.equal(gameFolder("game"), "");
});

test("search matches unicode accents and decomposed characters case-insensitively", () => {
  const game: GameRecord = {
    id: 1,
    title: "Pok\u00e9mon Mystery Café", // precomposed é
    exe_path: "/game/run",
    developer: "Développeur",
    engine: "Unity",
    tags: ["Aventure", "Café"],
  };
  // Search without accents
  assert.equal(matchesGameSearch(game, "pokemon"), true);
  assert.equal(matchesGameSearch(game, "cafe"), true);
  assert.equal(matchesGameSearch(game, "developpeur"), true);
  // Search with decomposed accents (e + combining acute)
  assert.equal(matchesGameSearch(game, "Poke\u0301mon"), true);
  assert.equal(matchesGameSearch(game, "Cafe\u0301"), true);
  // Search with uppercase and whitespace
  assert.equal(matchesGameSearch(game, "  POKEMON  "), true);
  // Non-matching query
  assert.equal(matchesGameSearch(game, "digimon"), false);
});

test("table sort breaks ties stably by ID and sinks missing titles", () => {
  const g1: GameRecord = { id: 10, title: "Echoes", exe_path: "", rating: "4.5" };
  const g2: GameRecord = { id: 2, title: "Echoes", exe_path: "", rating: "4.5" };
  // Same field, same title: tie broken by ID
  assert.ok(compareLibraryGames(g1, g2, "rating", "asc") > 0);
  assert.ok(compareLibraryGames(g2, g1, "rating", "asc") < 0);
  // Same title when sorting by title: tie broken by ID
  assert.ok(compareLibraryGames(g1, g2, "title", "asc") > 0);
  assert.ok(compareLibraryGames(g1, g2, "title", "desc") > 0);

  // Missing title sinks to the bottom when tie-breaking
  const gNoTitle: GameRecord = { id: 3, title: "", exe_path: "", rating: "4.5" };
  assert.ok(compareLibraryGames(gNoTitle, g1, "rating", "asc") > 0);
  assert.ok(compareLibraryGames(g1, gNoTitle, "rating", "asc") < 0);

  // Non-string version number does not crash
  const gNumericVersion: GameRecord = { id: 4, title: "NumVer", exe_path: "", version: 1 as unknown as string };
  assert.doesNotThrow(() => compareLibraryGames(gNumericVersion, g1, "version", "asc"));
});

test("unplayed updates require an installed game and two different known versions", () => {
  const base = { exe_path: "/game", version: "0.8", last_played_version: "0.7" };
  assert.equal(hasUnplayedUpdate(base), true);
  assert.equal(hasUnplayedUpdate({ ...base, last_played_version: " V 0.8 " }), false);
  assert.equal(hasUnplayedUpdate({ ...base, last_played_version: "" }), false);
  assert.equal(hasUnplayedUpdate({ ...base, version: "" }), false);
  assert.equal(hasUnplayedUpdate({ ...base, exe_path: "  " }), false);
  // Played on another computer, where 0.8 is installed; the files here are 0.7.
  const behind = { exe_path: "/g/game.sh", version: "0.7", last_played_version: "v0.8", synced_version: "0.8" };
  assert.equal(hasUnplayedUpdate(behind), false);
  assert.equal(hasUnplayedUpdate({ ...behind, last_played_version: "0.6" }), true);
  assert.equal(hasUnplayedUpdate({ ...behind, synced_version: null }), true);
  assert.equal(hasNewSinceFinished({ version: "0.7", finished_version: "0.8", synced_version: "v0.8" }), false);
  assert.equal(hasNewSinceFinished({ version: "0.7", finished_version: "0.6", synced_version: "0.8" }), true);
});

test("skipping hides exactly one normalized release", () => {
  const game = { exe_path: "/game", version: "0.7", latest_version: "0.8", skipped_version: " V 0.8 " };
  assert.equal(isUpdateSkipped(game), true);
  assert.equal(hasAvailableUpdate(game), false);
  assert.equal(hasAvailableUpdate({ ...game, latest_version: "0.9" }), true);
  assert.equal(isUpdateSkipped({ ...game, latest_version: "0.9" }), false);
  assert.equal(isUpdateSkipped({ ...game, skipped_version: "" }), false);
  assert.equal(isUpdateSkipped({ ...game, exe_path: "" }), false);
});


test("library display state waits for the first load even with restored filters", async () => {
  const { libraryDisplayState } = await import("./libraryGames.ts");
  assert.equal(libraryDisplayState(false, null, 0, 0), "loading");
  assert.equal(libraryDisplayState(false, null, 25, 0), "loading");
  assert.equal(libraryDisplayState(false, "Failed", 0, 0), "error");
  assert.equal(libraryDisplayState(true, null, 0, 0), "empty");
  assert.equal(libraryDisplayState(true, null, 25, 0), "no-results");
  assert.equal(libraryDisplayState(true, null, 25, 25), "list");
  assert.equal(libraryDisplayState(true, "Refresh failed", 25, 25), "list");
});


test("game sources derive from F95 and supported store links", () => {
  const link = (source: string) => ({ source, id: "1", url: "https://example.com" });
  assert.deepEqual([...gameSources({ f95_url: " https://f95zone.to/thread ", links: [link("dlsite")] })], ["f95", "dlsite"]);
  assert.deepEqual([...gameSources({ links: [link("ryuugames"), link("dlsite"), link("vndb")] })], ["ryuugames", "dlsite", "vndb"]);
  assert.equal(gameSources({ f95_url: "   " }).size, 0);
  assert.equal(gameSources({ links: [link("patreon"), link("fanza")] }).size, 0);
  // Steam, itch.io and Anime-Sharing are sites: such a game is not "No site".
  const steamOnly = { links: [link("steam")] };
  assert.deepEqual([...gameSources({ links: [link("steam"), link("itch"), link("animesharing")] })], ["steam", "itch", "animesharing"]);
  assert.equal(matchesSourceFilter(steamOnly, ["none"]), false);
  assert.equal(matchesSourceFilter(steamOnly, ["steam"]), true);
  assert.equal(matchesSourceFilter({ links: [link("animesharing")] }, [], ["animesharing"]), false);
});

test("source filters match any selected source or all games when empty", () => {
  const game = { f95_url: "thread", links: [{ source: "dlsite", id: "1", url: "url" }] };
  assert.equal(matchesSourceFilter(game, []), true);
  assert.equal(matchesSourceFilter(game, ["dlsite"]), true);
  assert.equal(matchesSourceFilter(game, ["vndb", "f95"]), true);
  assert.equal(matchesSourceFilter(game, ["vndb", "ryuugames"]), false);
});

test("playtime and last-played formatting", () => {
  assert.equal(formatPlaytime(null), "0.0 hrs");
  assert.equal(formatPlaytime(5400), "1.5 hrs");
  assert.equal(formatLastPlayed(null), "Never");
  assert.equal(formatLastPlayed("not a date"), "Never");
  assert.notEqual(formatLastPlayed("2026-01-02T00:00:00Z"), "Never");
});

test("cover ratings include raw value, adjusted score and source label", () => {
  assert.deepEqual(formatCardRating({ rating: "4.5/5 (138 reviews)", rating_count: 138, rating_site: "dlsite" }), {
    value: "4.5",
    weighted: "4.30",
    site: "DLsite",
    label: "DLsite rating 4.5",
    title: "DLsite rating 4.5 out of 5 from 138 reviews (adjusted 4.30)",
  });
  assert.equal(formatCardRating({ rating: "4.5/5 (138 reviews)", rating_site: "f95" })?.label, "F95 rating 4.5");
  assert.equal(formatCardRating({ rating: "3.69" })?.label, "Rating 3.7");
  // No known source: the badge shows the star and the value only.
  assert.equal(formatCardRating({ rating: "3.69" })?.site, "");
  assert.equal(formatCardRating({ rating: "5/5", rating_count: 1 })?.weighted, "3.27");
  assert.equal(formatCardRating({ rating: "4.0/5 (1,204 reviews)" })?.weighted, "3.98");
  for (const rating of ["", "0", "7.5"]) assert.equal(formatCardRating({ rating }), null);
});

test("library summary counts games and updates", () => {
  assert.equal(formatLibrarySummary(0, 0), "");
  assert.equal(formatLibrarySummary(1, 0), "1 game");
  assert.equal(formatLibrarySummary(25, 4), "25 games · 4 updates");
  assert.equal(formatLibrarySummary(2, 1), "2 games · 1 update");
});

test("launch targets list the default first, then by sort order", () => {
  const targets = getEffectiveLaunchTargets({
    id: 7,
    exe_path: "/g/a.sh",
    launch_targets: [
      { id: 2, game_id: 7, label: "B", exe_path: "/g/b", sort_order: 1 },
      { id: 1, game_id: 7, label: "A", exe_path: "/g/a2", sort_order: 1 },
      { id: 3, game_id: 7, label: "C", exe_path: "/g/c", sort_order: 0 },
    ],
  } as never);
  assert.deepEqual(targets.map((t) => t.id), ["default-7", "target-3", "target-1", "target-2"]);
  assert.equal(targets[0].isDefault, true);
});

test("additional launch targets are hidden while running or wishlisted", () => {
  const target = { id: 1, game_id: 1, label: "A", exe_path: "/a", sort_order: 0 };
  const game = { exe_path: "/g/a.sh", launch_targets: [target] } as never;
  assert.equal(hasAdditionalLaunchTargets(game, false), true);
  assert.equal(hasAdditionalLaunchTargets(game, true), false);
  assert.equal(hasAdditionalLaunchTargets({ exe_path: "", launch_targets: [target] } as never, false), false);
  assert.equal(hasAdditionalLaunchTargets({ exe_path: "/g/a.sh", launch_targets: [] } as never, false), false);
});

test("defaultTargetLabel falls back to Default for empty, blank or missing names", () => {
  assert.equal(defaultTargetLabel(undefined), "Default");
  assert.equal(defaultTargetLabel({}), "Default");
  assert.equal(defaultTargetLabel({ default_target_label: "   " }), "Default");
});

test("defaultTargetLabel returns the trimmed name", () => {
  assert.equal(defaultTargetLabel({ default_target_label: " Season 1 " }), "Season 1");
});

test("getEffectiveLaunchTargets names the default entry", () => {
  const targets = getEffectiveLaunchTargets({
    id: 4,
    exe_path: "/g/s1.sh",
    default_target_label: "Season 1",
    launch_targets: [],
  });
  assert.equal(targets[0]?.label, "Season 1");
  assert.equal(targets[0]?.isDefault, true);
});

test("version targets format default labels and order versions newest first before ordinary targets", () => {
  assert.equal(formatVersionTargetLabel("0.8.2"), "v0.8.2");
  assert.equal(formatVersionTargetLabel("v0.8.2"), "v0.8.2");
  assert.equal(formatVersionTargetLabel(""), "Previous version");

  const targets = getEffectiveLaunchTargets({
    id: 10,
    exe_path: "/g/0.9/Game.sh",
    version: "0.9",
    default_target_label: "",
    launch_targets: [
      { id: 1, game_id: 10, label: "Config", exe_path: "/g/0.9/Config.sh", sort_order: 0 },
      { id: 2, game_id: 10, label: "v0.7", exe_path: "/g/0.7/Game.sh", sort_order: 1, version: "0.7", version_kind: "kept", created_at: "2026-01-01T00:00:00Z" },
      { id: 3, game_id: 10, label: "v0.8", exe_path: "/g/0.8/Game.sh", sort_order: 2, version: "0.8", version_kind: "installed", created_at: "2026-01-02T00:00:00Z" },
    ],
  });
  assert.deepEqual(
    targets.map((t) => ({ label: t.label, isVersion: t.isVersion, sep: t.separatorBefore })),
    [
      { label: "v0.9 (default)", isVersion: undefined, sep: undefined },
      { label: "v0.8", isVersion: true, sep: undefined },
      { label: "v0.7", isVersion: true, sep: undefined },
      { label: "Config", isVersion: false, sep: true },
    ],
  );
  assert.deepEqual(
    getOrdinaryLaunchTargets([
      { id: 1, game_id: 10, label: "Config", exe_path: "/g/Config.sh", sort_order: 0 },
      { id: 2, game_id: 10, label: "v0.8", exe_path: "/g/0.8/Game.sh", sort_order: 1, version: "0.8", version_kind: "kept" },
    ]).map((t) => t.label),
    ["Config"],
  );
});

test("version targets fall back to newest created first when version order is unknown", () => {
  const targets = getEffectiveLaunchTargets({
    id: 11,
    exe_path: "/g/cur/Game.sh",
    version: "",
    default_target_label: "",
    launch_targets: [
      { id: 1, game_id: 11, label: "Alpha", exe_path: "/g/a/Game.sh", sort_order: 0, version: "Alpha", version_kind: "installed", created_at: "2026-01-01T10:00:00Z" },
      { id: 2, game_id: 11, label: "Japanese", exe_path: "/g/jp/Game.sh", sort_order: 1, version: "0.8", version_kind: "installed", created_at: "2026-01-03T10:00:00Z" },
      { id: 3, game_id: 11, label: "Previous version", exe_path: "/g/old/Game.sh", sort_order: 2, version: "", version_kind: "kept", created_at: "2026-01-02T10:00:00Z" },
    ],
  });
  assert.deepEqual(
    targets.map((t) => t.label),
    ["Default", "Japanese", "Previous version", "Alpha"],
  );
  assert.equal(targets.some((t) => t.separatorBefore), false);
});

test("games without version targets keep Default label and exact sort_order without separators", () => {
  const targets = getEffectiveLaunchTargets({
    id: 12,
    exe_path: "/g/Game.sh",
    version: "0.9",
    default_target_label: "",
    launch_targets: [
      { id: 2, game_id: 12, label: "Ep2", exe_path: "/g/Ep2.sh", sort_order: 1 },
      { id: 1, game_id: 12, label: "Config", exe_path: "/g/Config.sh", sort_order: 0 },
    ],
  });
  assert.deepEqual(
    targets.map((t) => t.label),
    ["Default", "Config", "Ep2"],
  );
  assert.equal(targets.some((t) => t.separatorBefore), false);
  assert.equal(isVersionLaunchTarget({ version_kind: "" }), false);
  assert.equal(isVersionLaunchTarget({ version_kind: "kept" }), true);
});

test("automatic developer and language tags filter and search without being stored", () => {
  const game: GameRecord = {
    id: 1,
    title: "A Game",
    exe_path: "",
    developer: "Studio",
    language: "English (Sonnet 5.5 & Opus 5.5), Japanese",
    original_title: "原題のゲーム",
    aliases: ["Other Name"],
    tags: "fantasy, Language: English",
  };
  assert.deepEqual(gameFilterTags(game), [
    "fantasy",
    "Language: English",
    "Developer: Studio",
    "Language: Japanese",
  ]);
  assert.deepEqual(gameTags(game), ["fantasy", "Language: English"]);
  assert.equal(matchesTagFilter(game, ["developer: studio", "Language: Japanese"]), true);
  assert.equal(matchesTagFilter(game, ["Language: German"]), false);
  for (const query of ["原題", "other name", "language: japanese"])
    assert.equal(matchesGameSearch(game, query), true, query);
  const options = buildTagFilterOptions([game, { ...game, id: 2, developer: "Other" }]);
  assert.deepEqual(
    options.map(({ label, count }) => `${label}=${count}`),
    ["Developer: Other=1", "Developer: Studio=1", "fantasy=2", "Language: English=2", "Language: Japanese=2"],
  );
});

test("filter values cycle neutral, include, exclude, neutral", () => {
  let lists = { included: [] as string[], excluded: [] as string[] };
  lists = cycleFilterValue(lists.included, lists.excluded, "sandbox", tagFilterKey);
  assert.deepEqual(lists, { included: ["sandbox"], excluded: [] });
  assert.equal(filterValueState(lists.included, lists.excluded, "Sandbox", tagFilterKey), "include");
  lists = cycleFilterValue(lists.included, lists.excluded, "sandbox", tagFilterKey);
  assert.deepEqual(lists, { included: [], excluded: ["sandbox"] });
  assert.equal(filterValueState(lists.included, lists.excluded, "sandbox", tagFilterKey), "exclude");
  lists = cycleFilterValue(lists.included, lists.excluded, "sandbox", tagFilterKey);
  assert.deepEqual(lists, { included: [], excluded: [] });
  assert.equal(filterValueState([], [], "sandbox", tagFilterKey), "neutral");

  // Engines use the exact trimmed value.
  assert.deepEqual(cycleFilterValue(["RPGM"], [], "RPGM"), { included: [], excluded: ["RPGM"] });
  assert.equal(filterValueState(["rpgm"], [], "RPGM"), "neutral");
});

test("cycling a tag removes every spelling from both lists", () => {
  // Included with two spellings: the next state is exclude, with one spelling.
  assert.deepEqual(
    cycleFilterValue(["Sandbox", "sandbox ", "rpg"], ["SANDBOX"], "sandbox", tagFilterKey),
    { included: ["rpg"], excluded: ["sandbox"] },
  );
  // Excluded with two spellings: the next state is neutral.
  assert.deepEqual(
    cycleFilterValue([], ["Sandbox", "sandbox"], "sandbox", tagFilterKey),
    { included: [], excluded: [] },
  );
  // A value never ends up in both lists.
  let lists = { included: ["a"], excluded: ["A"] };
  for (let step = 0; step < 6; step += 1) {
    lists = cycleFilterValue(lists.included, lists.excluded, "a", tagFilterKey);
    const inBoth = lists.included.some((value) =>
      lists.excluded.some((other) => tagFilterKey(other) === tagFilterKey(value)),
    );
    assert.equal(inBoth, false);
  }
});

test("a pill click toggles include; the exclude control toggles exclude", () => {
  let lists = { included: [] as string[], excluded: [] as string[] };
  lists = toggleIncludedFilterValue(lists.included, lists.excluded, "sandbox", tagFilterKey);
  assert.deepEqual(lists, { included: ["sandbox"], excluded: [] });
  lists = toggleIncludedFilterValue(lists.included, lists.excluded, "Sandbox", tagFilterKey);
  assert.deepEqual(lists, { included: [], excluded: [] });
  lists = toggleExcludedFilterValue(lists.included, lists.excluded, "sandbox", tagFilterKey);
  assert.deepEqual(lists, { included: [], excluded: ["sandbox"] });
  lists = toggleExcludedFilterValue(lists.included, lists.excluded, "sandbox", tagFilterKey);
  assert.deepEqual(lists, { included: [], excluded: [] });
  // An included value switches straight to excluded, and back to included.
  lists = toggleExcludedFilterValue(["sandbox", "rpg"], [], "SANDBOX", tagFilterKey);
  assert.deepEqual(lists, { included: ["rpg"], excluded: ["SANDBOX"] });
  lists = toggleIncludedFilterValue(lists.included, lists.excluded, "sandbox", tagFilterKey);
  assert.deepEqual(lists, { included: ["rpg", "sandbox"], excluded: [] });
  // Engines use the exact trimmed value.
  assert.deepEqual(toggleIncludedFilterValue(["rpgm"], [], "RPGM"), { included: ["rpgm", "RPGM"], excluded: [] });
});

test("setting a filter value state removes every spelling from both lists", () => {
  assert.deepEqual(
    setFilterValueState(["Sandbox", "rpg"], ["sandbox "], "sandbox", "include", tagFilterKey),
    { included: ["rpg", "sandbox"], excluded: [] },
  );
  assert.deepEqual(
    setFilterValueState(["Sandbox"], ["SANDBOX"], "sandbox", "neutral", tagFilterKey),
    { included: [], excluded: [] },
  );
});

test("tag filters hide games with any excluded tag", () => {
  const ntr = { tags: "3dcg, Netorare" };
  const sandbox = { tags: "3dcg, sandbox" };
  const plain = { tags: "3dcg" };
  const other = { tags: "vn" };
  // Exclude only.
  assert.equal(matchesTagFilter(ntr, [], ["netorare"]), false);
  assert.equal(matchesTagFilter(other, [], ["netorare"]), true);
  // Include + exclude.
  const include = ["3dcg"], exclude = ["netorare", "sandbox"];
  assert.equal(matchesTagFilter(ntr, include, exclude), false);
  assert.equal(matchesTagFilter(sandbox, include, exclude), false);
  assert.equal(matchesTagFilter(plain, include, exclude), true);
  assert.equal(matchesTagFilter(other, include, exclude), false);
  // Automatic tag.
  assert.equal(matchesTagFilter({ tags: "", language: "Japanese" }, [], ["Language: Japanese"]), false);
  assert.equal(matchesTagFilter({ tags: "", developer: "Studio X" }, [], ["developer: studio x"]), false);
  // Casing.
  assert.equal(matchesTagFilter({ tags: "sandbox" }, [], ["Sandbox"]), false);
});

test("source filters hide games that match any excluded source", () => {
  const link = (source: string) => ({ source, id: "1", url: "url" });
  const both = { f95_url: "thread", links: [link("dlsite")] };
  const f95 = { f95_url: "thread" };
  const none = { links: [] };
  assert.equal(matchesSourceFilter(both, [], ["dlsite"]), false);
  assert.equal(matchesSourceFilter(f95, [], ["dlsite"]), true);
  assert.equal(matchesSourceFilter(none, [], ["dlsite"]), true);
  assert.equal(matchesSourceFilter(both, ["f95"], ["dlsite"]), false);
  assert.equal(matchesSourceFilter(f95, ["f95"], ["dlsite"]), true);
  assert.equal(matchesSourceFilter(none, ["f95"], ["dlsite"]), false);
});

test("engine filters match any included engine and hide excluded ones", () => {
  assert.equal(matchesEngineFilter({ engine: "RPGM" }, [], []), true);
  assert.equal(matchesEngineFilter({ engine: " RPGM " }, [], ["RPGM"]), false);
  assert.equal(matchesEngineFilter({ engine: "Ren'Py" }, [], ["RPGM"]), true);
  // An empty engine is never hidden by an excluded engine.
  assert.equal(matchesEngineFilter({ engine: "" }, [], ["RPGM"]), true);
  assert.equal(matchesEngineFilter({ engine: "" }, ["RPGM"], []), false);
  assert.equal(matchesEngineFilter({ engine: "Ren'Py" }, ["Ren'Py", "Unity"], ["RPGM"]), true);
  assert.equal(matchesEngineFilter({ engine: "RPGM" }, ["Ren'Py"], ["RPGM"]), false);
});

test("pinned tags list included A-Z, then excluded A-Z, and ignore the search", () => {
  const options = [
    { label: "3dcg", count: 1 },
    { label: "Netorare", count: 1 },
    { label: "rpg", count: 2 },
    { label: "sandbox", count: 3 },
    { label: "vn", count: 1 },
  ];
  const keys = pinnedTagKeysFor(["vn", "3dcg"], ["Netorare"]);
  assert.deepEqual(keys, ["3dcg", "vn", "netorare"]);
  const ordered = orderTagOptions(options, keys, "");
  assert.deepEqual(ordered.pinned.map((option) => option.label), ["3dcg", "vn", "Netorare"]);
  assert.deepEqual(ordered.rest.map((option) => option.label), ["rpg", "sandbox"]);

  const searched = orderTagOptions(options, keys, " SAN ");
  assert.deepEqual(searched.pinned.map((option) => option.label), ["3dcg", "vn", "Netorare"]);
  assert.deepEqual(searched.rest.map((option) => option.label), ["sandbox"]);

  const plain = orderTagOptions(options, pinnedTagKeysFor([], []), "");
  assert.deepEqual(plain.pinned, []);
  assert.deepEqual(plain.rest.map((option) => option.label), ["3dcg", "Netorare", "rpg", "sandbox", "vn"]);
  // A pinned key no game has any more is skipped.
  assert.deepEqual(orderTagOptions(options, ["gone"], "").pinned, []);
});

test("LC source is independent of mode and supports inclusion and exclusion", () => {
  const game = { f95_url: "F95", lc_url: "https://lewdcorner.com/threads/123/", lc_mode: "off" };
  assert.deepEqual([...gameSources(game)], ["f95", "lc"]);
  assert.equal(matchesSourceFilter(game, ["lc"]), true);
  assert.equal(matchesSourceFilter(game, [], ["lc"]), false);
  assert.equal(matchesSourceFilter({ f95_url: "F95" }, ["lc"]), false);
});

test("an Archived game hides its update until it is un-archived", () => {
  const game = { exe_path: "/g", version: "0.5", latest_version: "0.6", skipped_version: "", play_status: "Archived" };
  assert.equal(hasAvailableUpdate({ ...game, play_status: "Playing", update_checks_off: true }), false);
  assert.equal(hasAvailableUpdate(game), false);
  assert.equal(hasAvailableUpdate({ ...game, play_status: "Abandoned" }), false);
  assert.equal(hasAvailableUpdate({ ...game, play_status: "Playing" }), true);
});

test("the Thread state section matches any checked recorded state", async () => {
  const { matchesThreadStateFilter } = await import("./libraryGames.ts");
  const thread = { f95_url: "https://f95zone.to/threads/1/", lc_url: "" };
  const finished = { ...thread, thread_completed: true, thread_onhold: 0, thread_abandoned: 0 };
  const onHold = { ...thread, thread_completed: false, thread_onhold: 1, thread_abandoned: 0 };
  const abandoned = { ...thread, thread_completed: false, thread_onhold: 0, thread_abandoned: 1 };
  const ongoing = { ...thread, thread_completed: false, thread_onhold: 0, thread_abandoned: 0 };
  const unknown = { ...thread, thread_completed: false, thread_onhold: null, thread_abandoned: null };
  const lcOnly = { f95_url: "", lc_url: "https://lewdcorner.com/threads/2/", thread_completed: false };
  const noThread = { f95_url: "", lc_url: "", thread_completed: false };
  const all = [finished, onHold, abandoned, ongoing, unknown, lcOnly, noThread];
  const pick = (...values: ("finished" | "onhold" | "abandoned" | "ongoing")[]) =>
    all.filter((game) => matchesThreadStateFilter(game, values));
  assert.deepEqual(pick("finished"), [finished]);
  assert.deepEqual(pick("onhold"), [onHold]);
  assert.deepEqual(pick("abandoned"), [abandoned]);
  assert.deepEqual(pick("ongoing"), [ongoing, unknown, lcOnly]);
  // Several checked values match any of them; none checked matches every game.
  assert.deepEqual(pick("finished", "abandoned"), [finished, abandoned]);
  assert.deepEqual(pick(), all);
});

test("a version target shows its version once", () => {
  const badge = (label: string, version = "0.7.5", version_kind: "kept" | "" = "kept") =>
    launchTargetVersionBadge({ label, version, version_kind });
  for (const label of ["v0.7.5", "0.7.5", "V0.7.5", ""]) assert.equal(badge(label), "", label);
  assert.equal(badge("Japanese build"), "v0.7.5");
  assert.equal(badge("Old build", ""), "Version");
  assert.equal(badge("", ""), "");
  assert.equal(badge("Part 2", "0.7.5", ""), "", "an ordinary target has no version badge");
});

test("Remove from list says that the files stay, and where", () => {
  const kept = { label: "v0.8", exe_path: "/g/0.8/bin/Game.sh", version: "0.8", version_kind: "kept", install_root: "/g/0.8" } as const;
  const text = forgetTargetText(kept, { fileFound: true, canUninstall: true });
  assert.equal(text.title, 'Remove "v0.8" from the list?');
  assert.match(text.message, /forgets this version\. It deletes no files: they stay in \/g\/0\.8\n/);
  assert.match(text.message, /Uninstall this version…/);
  // A nested version cannot be uninstalled alone: no hint to a button that is not there.
  assert.doesNotMatch(forgetTargetText(kept, { fileFound: true, canUninstall: false }).message, /Uninstall/);
  const part = { label: "Part 2", exe_path: "/g/0.9/Part2.exe" };
  assert.equal(
    forgetTargetText(part, { fileFound: true, canUninstall: false }).message,
    "wLib forgets this launch target. It deletes no files: they stay in /g/0.9/",
  );
  // The file is already gone: nothing "stays" there.
  assert.equal(
    forgetTargetText(part, { fileFound: false, canUninstall: false }).message,
    "wLib forgets this launch target. It deletes no files.",
  );
});

test("weightedRating calculates Bayesian average and returns null for missing or invalid inputs", async () => {
  const { F95_RATING_PRIOR_MEAN, F95_RATING_PRIOR_REVIEWS, weightedRating } = await import("./libraryGames.ts");
  assert.equal(F95_RATING_PRIOR_MEAN, 3.2);
  assert.equal(F95_RATING_PRIOR_REVIEWS, 25);

  // Spec examples: 4.6 with 1,200 reviews -> ~4.57; 5.0 with 5 reviews -> 3.50.
  const many = weightedRating({ rating: "4.6/5 (1,200 reviews)", rating_count: 1200 });
  assert.ok(many !== null && Math.abs(many - 4.57142857) < 1e-6);
  assert.equal(many?.toFixed(2), "4.57");

  const few = weightedRating({ rating: "5.0/5 (5 reviews)", rating_count: 5 });
  assert.ok(few !== null && Math.abs(few - 3.5) < 1e-9);
  assert.equal(few?.toFixed(2), "3.50");

  // No count, zero count, negative count, missing rating, or rating out of range -> null.
  assert.equal(weightedRating({ rating: "4.8/5", rating_count: null }), null);
  assert.equal(weightedRating({ rating: "4.8/5" }), null);
  assert.equal(weightedRating({ rating: "4.8/5", rating_count: 0 }), null);
  assert.equal(weightedRating({ rating: "4.8/5", rating_count: -10 }), null);
  assert.equal(weightedRating({ rating: "", rating_count: 100 }), null);
  assert.equal(weightedRating({ rating: "0/5", rating_count: 100 }), null);
  assert.equal(weightedRating({ rating: "-1/5", rating_count: 100 }), null);
  assert.equal(weightedRating({ rating: "5.1/5", rating_count: 100 }), null);
});

test("weighted_rating sort puts higher weighted ratings first on desc, lower first on asc, and nulls last in both", () => {
  const many: GameRecord = { id: 1, title: "Many", exe_path: "", rating: "4.6/5 (1,200 reviews)", rating_count: 1200 };
  const few: GameRecord = { id: 2, title: "Few", exe_path: "", rating: "5.0/5 (5 reviews)", rating_count: 5 };
  const noCount: GameRecord = { id: 3, title: "No Count", exe_path: "", rating: "4.9/5", rating_count: null };
  const unrated: GameRecord = { id: 4, title: "Unrated", exe_path: "" };

  const desc = [unrated, few, noCount, many].sort((a, b) => compareLibraryGames(a, b, "weighted_rating", "desc"));
  assert.deepEqual(desc.map((g) => g.title), ["Many", "Few", "No Count", "Unrated"]);

  const asc = [unrated, many, noCount, few].sort((a, b) => compareLibraryGames(a, b, "weighted_rating", "asc"));
  assert.deepEqual(asc.map((g) => g.title), ["Few", "Many", "No Count", "Unrated"]);
});

test("matchesMinRatingFilter checks weighted rating threshold, exact value, missing count, and combines with tags", async () => {
  const { matchesMinRatingFilter } = await import("./libraryGames.ts");
  // Weighted: (120 * 4.6 + 25 * 3.2) / 145 = 4.3586... (above 4.0)
  const above = { rating: "4.6/5 (120 reviews)", rating_count: 120, tags: "sandbox, 3dcg" };
  // Weighted: (25 * 4.8 + 25 * 3.2) / 50 = 4.0 exactly
  const exact = { rating: "4.8/5 (25 reviews)", rating_count: 25, tags: "sandbox" };
  // Weighted: (100 * 4.1 + 25 * 3.2) / 125 = 3.92 (below 4.0, above 3.5)
  const below = { rating: "4.1/5 (100 reviews)", rating_count: 100, tags: "sandbox" };
  // No review count -> no weighted rating
  const noCount = { rating: "4.9/5", rating_count: null, tags: "sandbox" };
  // Above 4.0 but different tag
  const otherTag = { rating: "4.6/5 (120 reviews)", rating_count: 120, tags: "vn" };

  assert.equal(matchesMinRatingFilter(above, "4.0"), true);
  assert.equal(matchesMinRatingFilter(exact, "4.0"), true);
  assert.equal(matchesMinRatingFilter(below, "4.0"), false);
  assert.equal(matchesMinRatingFilter(below, "3.5"), true);
  assert.equal(matchesMinRatingFilter(noCount, "3.5"), false);
  assert.equal(matchesMinRatingFilter(noCount, ""), true);
  // Review count only in the rating text still counts.
  assert.equal(matchesMinRatingFilter({ rating: "4.6/5 (1,200 reviews)", rating_count: null }, "4.0"), true);

  const combined = [above, exact, below, noCount, otherTag].filter(
    (game) => matchesMinRatingFilter(game, "4.0") && matchesTagFilter(game, ["sandbox"]),
  );
  assert.deepEqual(combined, [above, exact]);
});

test("weightedRating matches the shared Discover test vector", async () => {
  const { readFileSync } = await import("node:fs");
  const { weightedRating } = await import("./libraryGames.ts");
  const fixture = new URL("../../../tests/fixtures/weighted_rating_cases.json", import.meta.url);
  const { cases } = JSON.parse(readFileSync(fixture, "utf8")) as {
    cases: [number | null, number | null, number | null][];
  };
  for (const [rating, count, expected] of cases) {
    const score = weightedRating({ rating: rating === null ? undefined : String(rating), rating_count: count ?? undefined });
    if (expected === null) assert.equal(score, null, `${rating} / ${count}`);
    else assert.ok(score !== null && Math.abs(score - expected) < 1e-9, `${rating} / ${count}: ${score}`);
  }
});

test("no-results state names its cause", async () => {
  const { describeLibraryNoResults } = await import("./libraryGames.ts");
  const base = { collection: "", collectionGameCount: 10, quickFilter: "All" as const, otherFilterCount: 0, search: "" };
  assert.deepEqual(describeLibraryNoResults({ ...base, collection: "RPG", collectionGameCount: 0, search: "x", otherFilterCount: 2 }), {
    kind: "collection-empty",
    title: "“RPG” has no games yet",
    detail: "Right-click a game, choose Collections…, then select this collection.",
  });
  assert.deepEqual(describeLibraryNoResults({ ...base, collection: "Binge", collectionKind: "smart", collectionGameCount: 0 }), {
    kind: "smart-collection-empty",
    title: "No games match the rules of Binge",
    detail: "Edit its rules to widen the match, or view all games.",
  });
  assert.match(describeLibraryNoResults({ ...base, quickFilter: "Update checks off" }).detail, /Stop checking for updates/);
  const favorites = describeLibraryNoResults({ ...base, quickFilter: "Favorites" });
  assert.equal(favorites.kind, "quick-filter-empty");
  assert.equal(favorites.title, "No favorites yet");
  assert.equal(describeLibraryNoResults({ ...base, quickFilter: "Favorites", collection: "RPG" }).title, "No favorites in “RPG”");
  // A quick filter with other filters or a search is an ordinary no-match.
  assert.equal(describeLibraryNoResults({ ...base, quickFilter: "Favorites", otherFilterCount: 1 }).kind, "no-match");
  assert.equal(describeLibraryNoResults({ ...base, quickFilter: "Favorites", search: "zz" }).kind, "no-match");
  const searched = describeLibraryNoResults({ ...base, search: "  zelda  " });
  assert.equal(searched.title, "No games match “zelda”");
  assert.equal(searched.detail, "Check the spelling, or search by developer or tag.");
  const both = describeLibraryNoResults({ ...base, search: "zelda", otherFilterCount: 1, quickFilter: "Favorites", collection: "RPG" });
  assert.equal(both.title, "No games match “zelda” in “RPG”");
  assert.equal(both.detail, "2 filters are on. The search only looks in games that pass them.");
  assert.equal(describeLibraryNoResults({ ...base, search: "zelda", otherFilterCount: 1 }).detail, "1 filter is on. The search only looks in games that pass it.");
  const filtered = describeLibraryNoResults({ ...base, otherFilterCount: 1 });
  assert.equal(filtered.title, "No games match your filters");
  assert.equal(filtered.detail, "1 filter is on. Remove one above, or clear them all.");
  const unrated = describeLibraryNoResults({ ...base, otherFilterCount: 2, unratedExcludedCount: 7 });
  assert.equal(unrated.detail, "2 filters are on. Remove one above, or clear them all. 7 games have no rating data and are not included.");
  const unratedSmart = describeLibraryNoResults({ ...base, collection: "Top Rated", collectionKind: "smart", collectionGameCount: 0, unratedExcludedCount: 1 });
  assert.equal(unratedSmart.detail, "Edit its rules to widen the match, or view all games. 1 game has no rating data and is not included.");
  assert.equal(describeLibraryNoResults(base).title, "No games to show");
  assert.equal(describeLibraryNoResults({ ...base, search: "a".repeat(80) }).title, `No games match “${"a".repeat(47)}…”`);
});

test("No site selects local games and excludes known provider identities", () => {
  const local = {};
  // A FANZA link is a store link, not a site.
  const fanza = { links: [{ source: "fanza", id: "d_10", url: "https://www.dmm.co.jp/dc/doujin/-/detail/=/cid=d_10/" }] };
  const steam = { links: [{ source: "steam", id: "10", url: "https://store.steampowered.com/app/10/" }] };
  const f95 = { f95_url: "https://f95zone.to/threads/10/" };
  assert.equal(matchesSourceFilter(local, ["none"]), true);
  assert.equal(matchesSourceFilter(fanza, ["none"]), true);
  assert.equal(matchesSourceFilter(steam, ["none"]), false);
  assert.equal(matchesSourceFilter(f95, ["none"]), false);
  assert.equal(matchesSourceFilter(fanza, [], ["none"]), false);
  assert.equal(matchesSourceFilter(f95, [], ["none"]), true);
});

test("matchesTagFilter supports All of (default) and Any of with excludes", () => {
  const both = { tags: "3dcg, sandbox" };
  const one = { tags: "3dcg" };
  const other = { tags: "sandbox" };
  const neither = { tags: "vn" };
  const excluded = { tags: "3dcg, netorare" };

  // Default ("all") requires every included tag.
  assert.equal(matchesTagFilter(both, ["3dcg", "sandbox"]), true);
  assert.equal(matchesTagFilter(one, ["3dcg", "sandbox"]), false);
  assert.equal(matchesTagFilter(one, ["3dcg", "sandbox"], [], "all"), false);

  // "any" matches when at least one included tag is present.
  assert.equal(matchesTagFilter(both, ["3dcg", "sandbox"], [], "any"), true);
  assert.equal(matchesTagFilter(one, ["3dcg", "sandbox"], [], "any"), true);
  assert.equal(matchesTagFilter(other, ["3dcg", "sandbox"], [], "any"), true);
  assert.equal(matchesTagFilter(neither, ["3dcg", "sandbox"], [], "any"), false);

  // Exclude logic stays "hide any excluded tag" in both modes.
  assert.equal(matchesTagFilter(excluded, ["3dcg", "sandbox"], ["netorare"], "any"), false);
  assert.equal(matchesTagFilter(one, ["3dcg", "sandbox"], ["netorare"], "any"), true);
  // Exclude-only with "any" mode still shows games without the excluded tag.
  assert.equal(matchesTagFilter(one, [], ["netorare"], "any"), true);
  assert.equal(matchesTagFilter(excluded, [], ["netorare"], "any"), false);
});

test("matchesSourceFilter supports Any of (default) and All of, including No site and excludes", () => {
  const link = (source: string) => ({ source, id: "1", url: "url" });
  const f95AndLc = { f95_url: "https://f95zone.to/threads/1/", lc_url: "https://lewdcorner.com/threads/1/" };
  const f95AndLcAndDlsite = { ...f95AndLc, links: [link("dlsite")] };
  const f95Only = { f95_url: "https://f95zone.to/threads/2/" };
  const local = {};

  // Default ("any") matches at least one source.
  assert.equal(matchesSourceFilter(f95Only, ["f95", "lc"]), true);
  assert.equal(matchesSourceFilter(f95Only, ["f95", "lc"], [], "any"), true);

  // "all" requires every included source.
  assert.equal(matchesSourceFilter(f95AndLc, ["f95", "lc"], [], "all"), true);
  assert.equal(matchesSourceFilter(f95Only, ["f95", "lc"], [], "all"), false);
  assert.equal(matchesSourceFilter(local, ["f95", "lc"], [], "all"), false);

  // Exclude logic stays "hide any excluded source" under "all".
  assert.equal(matchesSourceFilter(f95AndLcAndDlsite, ["f95", "lc"], ["dlsite"], "all"), false);
  assert.equal(matchesSourceFilter(f95AndLc, ["f95", "lc"], ["dlsite"], "all"), true);
  // Exclude-only with "all" still shows games without the excluded source.
  assert.equal(matchesSourceFilter(f95AndLc, [], ["dlsite"], "all"), true);
  assert.equal(matchesSourceFilter(f95AndLcAndDlsite, [], ["dlsite"], "all"), false);

  // "All of" with "No site" plus another source matches nothing.
  assert.equal(matchesSourceFilter(local, ["none", "f95"], [], "all"), false);
  assert.equal(matchesSourceFilter(f95Only, ["none", "f95"], [], "all"), false);
  assert.equal(matchesSourceFilter(f95AndLc, ["none", "f95"], [], "all"), false);
  // "All of" with only "No site" still matches local games.
  assert.equal(matchesSourceFilter(local, ["none"], [], "all"), true);
  assert.equal(matchesSourceFilter(f95Only, ["none"], [], "all"), false);
});

const partTargets = [
  { id: 1, game_id: 9, label: "Config", exe_path: "/g/config", sort_order: 0 },
  { id: 2, game_id: 9, label: "Season 2", exe_path: "/g/s2/a", sort_order: 1, version_kind: "part", version: "" },
  { id: 3, game_id: 9, label: "v0.18", exe_path: "/g/old/a", sort_order: 2, version_kind: "kept", version: "0.18" },
  { id: 4, game_id: 9, label: "Kollege Days", exe_path: "/g/kd/a", sort_order: 3, version_kind: "part", version: "" },
  { id: 5, game_id: 9, label: "Season 1", exe_path: "/g/s1/a", sort_order: 4, version_kind: "part", version: "0.7" },
];

test("the launch selector lists parts before versions and ordinary targets", () => {
  const targets = getEffectiveLaunchTargets({
    id: 9, exe_path: "/g/s3/a", version: "S3 v0.19", default_target_label: "Season 3", launch_targets: partTargets,
  } as never);
  assert.deepEqual(targets.map((t) => t.label), ["Season 3", "Season 1", "Season 2", "Kollege Days", "v0.18", "Config"]);
  assert.deepEqual(targets.map((t) => !!t.separatorBefore), [false, false, false, false, false, true]);
  assert.deepEqual(getUpdatableLaunchTargets(partTargets as never).map((t) => t.label), ["Season 1", "Season 2", "Kollege Days", "Config"]);
});

test("a part shows its own version, and its texts say part", () => {
  const badge = (version: string) => launchTargetVersionBadge({ label: "Season 1", version, version_kind: "part" });
  assert.equal(badge(""), "");
  assert.equal(badge("0.7"), "v0.7");
  assert.equal(badge("S1 v0.7"), "S1 v0.7");
  const text = forgetTargetText(partTargets[1] as never, { fileFound: true, canUninstall: true });
  assert.match(text.message, /forgets this part\./);
  assert.match(text.message, /Uninstall this part…/);
});

test("the default of a game with an older default part shows its own version", () => {
  assert.equal(defaultTargetLabel({ version: "S3 v0.19", default_target_version: "0.7", launch_targets: partTargets } as never), "v0.7 (default)");
});

test("No tags counts only own tags and combines with ordinary and automatic filters", () => {
  const empty = { tags: "" };
  const studio = { tags: " , ", developer: "Studio X", language: "Japanese" };
  const sandbox = { tags: "Sandbox", developer: "Studio X" };
  const literal = { tags: "No tags" };
  const games = [empty, studio, sandbox, literal];
  const matching = (include: string[], exclude: string[] = [], mode: "any" | "all" = "all") =>
    games.filter((game) => matchesTagFilter(game, include, exclude, mode));
  assert.equal(countUntaggedGames(games), 2);
  assert.deepEqual(matching([NO_TAGS_FILTER]), [empty, studio]);
  assert.deepEqual(matching(["No tags"]), [literal]);
  assert.deepEqual(matching([], [NO_TAGS_FILTER]), [sandbox, literal]);
  assert.deepEqual(matching([NO_TAGS_FILTER, "sandbox"], [], "any"), [empty, studio, sandbox]);
  assert.deepEqual(matching([NO_TAGS_FILTER, "sandbox"], [], "all"), []);
  assert.deepEqual(matching([NO_TAGS_FILTER, "Developer: Studio X"]), [studio]);
});
