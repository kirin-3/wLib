import test from "node:test";
import assert from "node:assert/strict";
import { compareBySeries, compareSeriesOrder, gamesInSeries, seriesNameError, seriesOrderError } from "./series.ts";

const game = (id: number, title: string, series = "", order = "", added = "2026-01-01") => ({
  id, title, series, series_order: order, date_added: added,
});

test("positions sort by number, then text, then empty", () => {
  const labels = ["2", "10", "", "Side story", "1.5"];
  assert.deepEqual([...labels].sort(compareSeriesOrder), ["1.5", "2", "10", "Side story", ""]);
  assert.deepEqual(["2b", "2a", "2"].sort(compareSeriesOrder), ["2", "2a", "2b"]);
  assert.deepEqual(["beta", "Alpha", "0"].sort(compareSeriesOrder), ["0", "Alpha", "beta"]);
});

test("equal positions sort by date added, then title", () => {
  const games = [
    game(1, "Zeta", "Saga", "1", "2026-02-01"),
    game(2, "Beta", "saga", "1", "2026-01-01"),
    game(3, "Alpha", "SAGA", "1", "2026-01-01"),
    game(4, "Other", "Different", "1"),
  ];
  assert.deepEqual(gamesInSeries(games, "Saga").map((g) => g.id), [3, 2, 1]);
  assert.deepEqual(gamesInSeries(games, ""), []);
});

test("series sort keeps games without a series last in both directions", () => {
  const games = [
    game(1, "No series A"),
    game(2, "B2", "Beta", "2"),
    game(3, "A1", "alpha", "1"),
    game(4, "B1", "Beta", "1"),
    game(5, "A10", "Alpha", "10"),
  ];
  const asc = [...games].sort((a, b) => compareBySeries(a, b, "asc")).map((g) => g.id);
  const desc = [...games].sort((a, b) => compareBySeries(a, b, "desc")).map((g) => g.id);
  assert.deepEqual(asc, [3, 5, 4, 2, 1]);
  assert.deepEqual(desc, [2, 4, 5, 3, 1]);
});

test("limits match the backend", () => {
  assert.equal(seriesNameError("x".repeat(80)), "");
  assert.match(seriesNameError("x".repeat(81)), /too long/);
  assert.equal(seriesOrderError("y".repeat(20)), "");
  assert.match(seriesOrderError("y".repeat(21)), /too long/);
});

test("series filter: include, exclude and No series", async () => {
  const { NO_SERIES_FILTER, matchesSeriesFilter, normalizeSeriesFilter, seriesFilterOptions, renameSeriesFilterValue, seriesJoinTarget } = await import("./series.ts");
  const inSaga = { series: "Summer Days" };
  const none = { series: "" };
  assert.equal(matchesSeriesFilter(inSaga, ["summer days"]), true);
  assert.equal(matchesSeriesFilter(none, ["Summer Days"]), false);
  assert.equal(matchesSeriesFilter(none, [NO_SERIES_FILTER]), true);
  assert.equal(matchesSeriesFilter(inSaga, [NO_SERIES_FILTER]), false);
  assert.equal(matchesSeriesFilter(inSaga, [], ["SUMMER DAYS"]), false);
  assert.equal(matchesSeriesFilter(none, [], [NO_SERIES_FILTER]), false);
  assert.equal(matchesSeriesFilter(none, [], ["Summer Days"]), true);
  assert.deepEqual(normalizeSeriesFilter(["summer days", "Gone", NO_SERIES_FILTER, "SUMMER DAYS"], ["Summer Days"]), ["Summer Days", NO_SERIES_FILTER]);
  assert.deepEqual(normalizeSeriesFilter(["Gone"]), ["Gone"]);
  assert.deepEqual(seriesFilterOptions([inSaga, none, { series: "summer days" }, { series: "Alpha" }]), [
    { value: "Alpha", label: "Alpha", count: 1 },
    { value: "Summer Days", label: "Summer Days", count: 2 },
    { value: NO_SERIES_FILTER, label: "No series", count: 1 },
  ]);
  assert.deepEqual(seriesFilterOptions([none]), []);
  assert.deepEqual(renameSeriesFilterValue(["Old", "Keep"], "old", "New"), ["New", "Keep"]);
  assert.equal(seriesJoinTarget(["Alpha", "Beta"], "Alpha", "beta"), "Beta");
  assert.equal(seriesJoinTarget(["Alpha", "Beta"], "Alpha", "ALPHA"), "");
  assert.equal(seriesJoinTarget(["Alpha"], "Alpha", "Gamma"), "");
});

test("library filter set and sort use the series", async () => {
  const { emptyFilterSet, filterSetHasRules, gameMatchesFilterSet, activeFilterChips } = await import("./libraryFilters.ts");
  const { compareLibraryGames } = await import("./libraryGames.ts");
  const { NO_SERIES_FILTER } = await import("./series.ts");
  const base = { id: 1, title: "A", exe_path: "/a", series: "Saga" };
  const set = { ...emptyFilterSet(), filterSeries: ["saga"] };
  assert.equal(filterSetHasRules(emptyFilterSet()), false);
  assert.equal(filterSetHasRules(set), true);
  assert.equal(gameMatchesFilterSet(base, set), true);
  assert.equal(gameMatchesFilterSet({ ...base, series: "" }, set), false);
  assert.equal(gameMatchesFilterSet({ ...base, series: "" }, { ...emptyFilterSet(), filterExcludedSeries: [NO_SERIES_FILTER] }), false);
  const chips = activeFilterChips({ statuses: [], install: "", sources: [], engines: [], tags: [], collection: "All", series: ["Saga"], excludedSeries: [NO_SERIES_FILTER], statusLabels: {}, sourceLabels: {} });
  assert.deepEqual(chips.map((chip) => chip.label), ["Series: Saga", "Excluded series: No series"]);
  const games = [
    { id: 1, title: "Loose", exe_path: "" },
    { id: 2, title: "Part 2", exe_path: "", series: "Saga", series_order: "2" },
    { id: 3, title: "Part 1", exe_path: "", series: "saga", series_order: "1" },
  ];
  assert.deepEqual([...games].sort((a, b) => compareLibraryGames(a, b, "series", "asc")).map((g) => g.id), [3, 2, 1]);
  assert.deepEqual([...games].sort((a, b) => compareLibraryGames(a, b, "series", "desc")).map((g) => g.id), [2, 3, 1]);
});

test("presets keep the series filter and old presets still load", async () => {
  const { normalizeFilterPreset, loadSmartCollections, normalizeLibraryViewState } = await import("./libraryViewState.ts");
  const { NO_SERIES_FILTER } = await import("./series.ts");
  const preset = normalizeFilterPreset({ name: "Saga", filterSeries: ["Saga", "saga"], filterExcludedSeries: ["Saga", NO_SERIES_FILTER], sortBy: "series", sortDir: "desc" });
  assert.deepEqual(preset?.filterSeries, ["Saga"]);
  assert.deepEqual(preset?.filterExcludedSeries, [NO_SERIES_FILTER]);
  assert.equal(preset?.sortBy, "series");
  const old = normalizeFilterPreset({ name: "Old", filterEngines: ["RPGM"] });
  assert.deepEqual(old?.filterSeries, []);
  assert.deepEqual(old?.filterExcludedSeries, []);
  const [smart] = loadSmartCollections([{ name: "Saga", filterSeries: ["Saga"], sortBy: "series", sortDir: "asc" }]);
  assert.deepEqual(smart?.rules.filterSeries, ["Saga"]);
  assert.deepEqual(smart?.sort, { sortBy: "series", sortDir: "asc" });
  const state = normalizeLibraryViewState({ filterSeries: ["Gone", "Saga"] }, { validSeries: ["saga"] });
  assert.deepEqual(state.filterSeries, ["saga"]);
  assert.equal(state.filterSections.series, true);
});
