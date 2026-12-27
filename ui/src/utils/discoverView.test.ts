// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import {
  DISCOVER_LANGUAGES,
  DISCOVER_VIEW_STORAGE_KEY,
  activeDiscoverFilterCount,
  clearDiscoverFilters,
  defaultDiscoverView,
  describeDiscoverNoResults,
  discoverCountLabel,
  discoverCoverUrl,
  discoverFilterChips,
  discoverHiddenLabel,
  discoverLanguageList,
  discoverQuery,
  discoverQueryKey,
  discoverResultsView,
  discoverSectionCounts,
  discoverSession,
  discoverShowGamesLabel,
  DISCOVER_SITES,
  discoverSiteNames,
  discoverSourceSummary,
  discoverStatusLabel,
  discoverTagList,
  excludeSite,
  excludeTag,
  includeSite,
  includeTag,
  normalizeDiscoverView,
  readDiscoverView,
  removeDiscoverFilter,
  siteState,
  tagPillState,
  tagState,
  toggleDiscoverSection,
  toggleEngine,
  toggleLanguage,
  toggleStatus,
  writeDiscoverView,
} from "./discoverView.ts";

const memoryStorage = (): Storage => {
  const items = new Map<string, string>();
  return {
    get length() { return items.size; },
    clear: () => items.clear(),
    getItem: (key) => items.get(key) ?? null,
    key: (index) => [...items.keys()][index] ?? null,
    removeItem: (key) => void items.delete(key),
    setItem: (key, value) => void items.set(key, String(value)),
  };
};

test("the default view sorts by last update with no filters", () => {
  const state = defaultDiscoverView();
  assert.equal(state.sort, "updated");
  assert.equal(activeDiscoverFilterCount(state), 0);
  assert.deepEqual(discoverQuery(state, "  echo  "), {
    search: "echo",
    include_sites: [],
    exclude_sites: [],
    include_tags: [],
    exclude_tags: [],
    tag_match: "all",
    statuses: [],
    engines: [],
    languages: [],
    unknown_language: false,
    developers: [],
    min_rating: null,
    new_only: false,
    hide_library: false,
    show_hidden: false,
    sort: "updated",
    offset: 0,
    limit: 120,
  });
});

test("a site pill click toggles include; exclude is a separate action", () => {
  let state = includeSite(defaultDiscoverView(), "f95");
  assert.equal(siteState(state, "f95"), "include");
  state = includeSite(state, "f95");
  assert.equal(siteState(state, "f95"), "neutral");
  assert.equal(activeDiscoverFilterCount(state), 0);
  state = excludeSite(includeSite(state, "f95"), "f95");
  assert.equal(siteState(state, "f95"), "exclude");
  assert.deepEqual(discoverQuery(state, "").include_sites, []);
  assert.deepEqual(discoverQuery(state, "").exclude_sites, ["f95"]);
  // A click on an excluded pill includes it; exclude again clears it.
  assert.equal(siteState(includeSite(state, "f95"), "f95"), "include");
  state = excludeSite(state, "f95");
  assert.equal(siteState(state, "f95"), "neutral");
  assert.equal(activeDiscoverFilterCount(state), 0);
});

test("tag pills compare without case and punctuation", () => {
  let state = includeTag(defaultDiscoverView(), "big tits");
  assert.equal(tagState(state, "Big-Tits"), "include");
  state = excludeTag(state, "BIG TITS");
  assert.deepEqual(state.includeTags, []);
  assert.deepEqual(state.excludeTags, ["BIG TITS"]);
  state = includeTag(state, "Big Tits");
  assert.deepEqual(state.includeTags, ["Big Tits"]);
  assert.deepEqual(state.excludeTags, []);
  assert.deepEqual(includeTag(state, "big-tits").includeTags, []);
});

test("status and engine toggles, rating and filter count", () => {
  let state = toggleStatus(defaultDiscoverView(), "completed");
  state = toggleEngine(state, "Ren'Py");
  state = { ...state, minRating: "4.0", hideLibrary: true };
  assert.equal(activeDiscoverFilterCount(state), 4);
  const query = discoverQuery(state, "", 240);
  assert.deepEqual(query.statuses, ["completed"]);
  assert.deepEqual(query.engines, ["Ren'Py"]);
  assert.equal(query.min_rating, 4);
  assert.equal(query.offset, 240);
  assert.equal(toggleStatus(state, "completed").statuses.length, 0);
});

test("clearing filters keeps the sort and the pane", () => {
  const state = { ...includeSite(defaultDiscoverView(), "lc"), sort: "title" as const, filtersOpen: false, hideLibrary: true };
  const cleared = clearDiscoverFilters(state);
  assert.equal(activeDiscoverFilterCount(cleared), 0);
  assert.equal(cleared.sort, "title");
  assert.equal(cleared.filtersOpen, false);
});

test("view choices round-trip through storage", () => {
  const storage = memoryStorage();
  const state = { ...toggleStatus(excludeTag(includeSite(defaultDiscoverView(), "dlsite"), "sandbox"), "onhold"), sort: "rating" as const, hideLibrary: true };
  writeDiscoverView(state, storage);
  assert.deepEqual(readDiscoverView(storage), state);
  assert.match(storage.getItem(DISCOVER_VIEW_STORAGE_KEY) ?? "", /"version":1/);
});

test("stored values that are unknown or broken fall back to defaults", () => {
  const storage = memoryStorage();
  storage.setItem(DISCOVER_VIEW_STORAGE_KEY, "{not json");
  assert.deepEqual(readDiscoverView(storage), defaultDiscoverView());
  const state = normalizeDiscoverView({
    version: 1,
    includeSites: ["f95", "nope", 3, "f95"],
    excludeSites: ["f95", "vndb"],
    statuses: ["completed", "done"],
    minRating: "1.0",
    sort: "random",
    hideLibrary: "yes",
  });
  assert.deepEqual(state.includeSites, ["f95"]);
  assert.deepEqual(state.excludeSites, ["vndb"]);
  assert.deepEqual(state.statuses, ["completed"]);
  assert.equal(state.minRating, "");
  assert.equal(state.sort, "updated");
  assert.equal(state.hideLibrary, false);
  assert.deepEqual(normalizeDiscoverView({ version: 99, sort: "title" }), defaultDiscoverView());
});

test("stored include and exclude lists from the old click cycle still load", () => {
  const state = normalizeDiscoverView({ version: 1, includeSites: ["lc"], excludeSites: ["f95"], includeTags: ["Sandbox"], excludeTags: ["NTR"] });
  assert.equal(siteState(state, "lc"), "include");
  assert.equal(siteState(state, "f95"), "exclude");
  assert.equal(tagState(state, "sandbox"), "include");
  assert.equal(tagState(state, "ntr"), "exclude");
});

test("one chip per active filter; removing a chip clears only that filter", () => {
  let state = excludeSite(includeSite(defaultDiscoverView(), "f95"), "lc");
  state = excludeTag(includeTag(toggleEngine(toggleStatus(state, "completed"), "Ren'Py"), "Sandbox"), "NTR");
  state = { ...state, minRating: "4.0", hideLibrary: true };
  const chips = discoverFilterChips(state);
  assert.equal(chips.length, activeDiscoverFilterCount(state));
  assert.deepEqual(chips.map((chip) => chip.label), ["F95Zone", "−LewdCorner", "Completed", "F95 rating 4.0+", "Ren'Py", "Sandbox", "−NTR", "Hide library games"]);
  assert.equal(new Set(chips.map((chip) => chip.key)).size, chips.length);
  const lc = chips.find((chip) => chip.label === "−LewdCorner");
  assert.ok(lc);
  assert.equal(lc.removeLabel, "Remove filter: excluded source LewdCorner");
  assert.equal(chips.at(-1)?.removeLabel, "Remove filter: Hide library games");
  assert.equal(chips.find((chip) => chip.kind === "rating")?.removeLabel, "Remove filter: F95 rating 4.0+");
  for (const chip of chips) {
    const next = removeDiscoverFilter(state, chip);
    assert.equal(activeDiscoverFilterCount(next), chips.length - 1, chip.key);
    assert.ok(!discoverFilterChips(next).some((other) => other.key === chip.key), chip.key);
  }
  const ntr = chips.find((chip) => chip.key === "tag:not:NTR");
  assert.ok(ntr);
  assert.deepEqual(removeDiscoverFilter({ ...state, excludeTags: ["ntr"] }, ntr).excludeTags, []);
});

test("the developer filter: stored, sent, counted, a chip, and cleared", () => {
  // A view that an older version stored has no such key.
  assert.deepEqual(normalizeDiscoverView({ version: 1, includeEngines: ["Unity"] }).includeDevelopers, []);
  const storage = memoryStorage();
  writeDiscoverView({ ...defaultDiscoverView(), includeDevelopers: ["Studio X"] }, storage);
  const state = readDiscoverView(storage);
  assert.deepEqual(state.includeDevelopers, ["Studio X"]);
  assert.deepEqual(discoverQuery(state, "").developers, ["Studio X"]);
  assert.notEqual(discoverQueryKey(discoverQuery(state, "")), discoverQueryKey(discoverQuery(defaultDiscoverView(), "")));
  assert.equal(activeDiscoverFilterCount(state), 1);
  const [chip, ...rest] = discoverFilterChips(state);
  assert.ok(chip);
  assert.equal(rest.length, 0);
  assert.deepEqual([chip.kind, chip.label, chip.removeLabel], ["developer", "Studio X", "Remove filter: developer Studio X"]);
  assert.deepEqual(removeDiscoverFilter(state, chip).includeDevelopers, []);
  assert.deepEqual(removeDiscoverFilter({ ...state, includeDevelopers: ["STUDIO-X", "Other"] }, chip).includeDevelopers, ["Other"]);
  assert.deepEqual(clearDiscoverFilters(state).includeDevelopers, []);
  assert.equal(describeDiscoverNoResults("echo", [chip]).detail, "Filter on: Studio X.");
});

test("the language filter: stored, sent, counted, a chip, and cleared", () => {
  // A view that an older version stored has neither key, and the section is open.
  const older = normalizeDiscoverView({ version: 1, includeEngines: ["Unity"], sections: { tags: false } });
  assert.deepEqual([older.includeLanguages, older.unknownLanguage, older.sections.languages], [[], false, true]);
  // A name of a newer version is dropped, and so are wrong types.
  const odd = normalizeDiscoverView({ version: 1, includeLanguages: ["Klingon", "Korean", 3, "english", "Korean"], unknownLanguage: "yes" });
  assert.deepEqual([odd.includeLanguages, odd.unknownLanguage], [["Korean"], false]);

  const storage = memoryStorage();
  writeDiscoverView({ ...toggleLanguage(toggleLanguage(defaultDiscoverView(), "English"), "Korean"), unknownLanguage: true }, storage);
  const state = readDiscoverView(storage);
  assert.deepEqual(state.includeLanguages, ["English", "Korean"]);
  const query = discoverQuery(state, "");
  assert.deepEqual([query.languages, query.unknown_language], [["English", "Korean"], true]);
  // The choice for unknown languages is no filter of its own.
  assert.equal(activeDiscoverFilterCount(state), 2);
  assert.equal(discoverSectionCounts(state).languages, 2);
  const chips = discoverFilterChips(state);
  assert.deepEqual(chips.map((chip) => [chip.kind, chip.label, chip.removeLabel]), [
    ["language", "English", "Remove filter: language English"],
    ["language", "Korean", "Remove filter: language Korean"],
  ]);
  // Without the last language the choice stays for the next one, and is not sent.
  const none = chips.reduce(removeDiscoverFilter, state);
  assert.deepEqual([none.includeLanguages, none.unknownLanguage], [[], true]);
  assert.equal(activeDiscoverFilterCount(none), 0);
  assert.equal(discoverQueryKey(discoverQuery(none, "")), discoverQueryKey(discoverQuery(defaultDiscoverView(), "")));
  assert.equal(discoverQuery(toggleLanguage(none, "German"), "").unknown_language, true);
  const cleared = clearDiscoverFilters(state);
  assert.deepEqual([cleared.includeLanguages, cleared.unknownLanguage], [[], false]);
  assert.equal(describeDiscoverNoResults("", chips).detail, "Filters on: English, Korean.");
});

test("the language list shows the most common, keeps picked ones first, and folds", () => {
  const names = (list: { name: string }[]) => list.map((language) => language.name);
  // The list of the catalog in another order.
  const languages = DISCOVER_LANGUAGES.slice(0, 12).map((name, index) => ({ name, count: 100 + index }));
  const top = names(languages).reverse().slice(0, 8);
  const base = defaultDiscoverView();
  const preview = discoverLanguageList(languages, base, false);
  assert.deepEqual([names(preview.shown), preview.total, preview.foldable], [top, 12, true]);

  // A picked rare language stays after "Show fewer", and comes first.
  const rare = languages[0]!.name;
  const picked = toggleLanguage(toggleLanguage(base, rare), top[2]!);
  const others = top.filter((name) => name !== top[2]);
  assert.deepEqual(names(discoverLanguageList(languages, picked, false).shown), [top[2], rare, ...others]);
  const all = discoverLanguageList(languages, picked, true);
  assert.equal(all.shown.length, 12);
  assert.deepEqual(names(all.shown).slice(0, 2), [top[2], rare]);

  assert.equal(discoverLanguageList(languages.slice(0, 8), base, false).foldable, false);
  assert.deepEqual(discoverLanguageList([], picked, false), { shown: [], total: 0, foldable: false });
  // Equal counts: by name.
  assert.deepEqual(names(discoverLanguageList([{ name: "Thai", count: 1 }, { name: "Czech", count: 1 }], base, false).shown), ["Czech", "Thai"]);
});

test("the no-results text names the search and the active filters", () => {
  const chips = discoverFilterChips(excludeTag(includeSite(defaultDiscoverView(), "vndb"), "NTR"));
  assert.deepEqual(describeDiscoverNoResults("  echo ", chips), { title: "No games match “echo”", detail: "Filters on: VNDB, −NTR." });
  assert.deepEqual(describeDiscoverNoResults("", chips.slice(0, 1)), { title: "No games match your filters", detail: "Filter on: VNDB." });
  assert.equal(describeDiscoverNoResults("echo", []).detail, "Check the spelling, or search by original title or developer.");
  assert.deepEqual(describeDiscoverNoResults("", []), { title: "No games to show", detail: "" });
  const owned = "The sort “For you” leaves out games from your library.";
  assert.equal(describeDiscoverNoResults("echo", [], 6, 0, true).detail, `Check the spelling, or search by original title or developer. ${owned}`);
  assert.equal(describeDiscoverNoResults("", chips.slice(0, 1), 6, 0, true).detail, `Filter on: VNDB. ${owned}`);
  assert.equal(describeDiscoverNoResults("", chips, 1).detail, "Filters on: VNDB and 1 more.");
  assert.match(describeDiscoverNoResults("x".repeat(80), []).title, /^No games match “x{47}…”$/);
});

test("the query key ignores the page", () => {
  const state = defaultDiscoverView();
  assert.equal(discoverQueryKey(discoverQuery(state, "a", 0)), discoverQueryKey(discoverQuery(state, "a", 360)));
  assert.notEqual(discoverQueryKey(discoverQuery(state, "a")), discoverQueryKey(discoverQuery(state, "b")));
});

test("cover URLs use the F95 preview host and never LewdCorner", () => {
  assert.equal(discoverCoverUrl("https://attachments.f95zone.to/2023/01/a.jpg"), "https://preview.f95zone.to/2023/01/a.jpg");
  assert.equal(discoverCoverUrl("https://lewdcorner.com/attachments/a.1/"), "");
  assert.equal(discoverCoverUrl("https://cdn.lewdcorner.com/a.jpg"), "");
  assert.equal(discoverCoverUrl("javascript:alert(1)"), "");
  assert.equal(discoverCoverUrl("https://t.vndb.org/cv/1.jpg"), "https://t.vndb.org/cv/1.jpg");
});

test("count labels", () => {
  assert.equal(discoverCountLabel(1), "1 game");
  assert.equal(discoverCountLabel(12345), "12,345 games");
});

test("the filter drawer's show button", () => {
  assert.equal(discoverShowGamesLabel(1, true), "Show 1 game");
  assert.equal(discoverShowGamesLabel(0, true), "Show 0 games");
  assert.equal(discoverShowGamesLabel(12345, true), "Show 12,345 games");
  assert.equal(discoverShowGamesLabel(12345, false), "Show games");
});

test("the results area: cards, refresh, empty and error states", () => {
  const base = { loading: false, firstPage: false, error: "", errorOffset: 0, total: 240, shown: 120 };
  assert.deepEqual(discoverResultsView(base), { body: "cards", moreError: false, refreshing: false, searching: false });
  // A new query while cards show: they stay, dimmed.
  assert.equal(discoverResultsView({ ...base, loading: true, firstPage: true }).refreshing, true);
  // Loading the next page while scrolling is not a refresh.
  assert.equal(discoverResultsView({ ...base, loading: true, firstPage: false }).refreshing, false);
  // Nothing loaded yet: "Searching…", not the empty state.
  const first = discoverResultsView({ ...base, loading: true, firstPage: true, total: 0, shown: 0 });
  assert.equal(first.body, "cards");
  assert.equal(first.searching, true);
  assert.equal(first.refreshing, false);
  assert.equal(discoverResultsView({ ...base, total: 0, shown: 0 }).body, "empty");
  // A first-page error replaces the cards, also the old ones.
  assert.equal(discoverResultsView({ ...base, error: "Could not search the catalog" }).body, "error");
  assert.equal(discoverResultsView({ ...base, error: "x", total: 0, shown: 0 }).body, "error");
  // A next-page error keeps the loaded cards and goes under them.
  const more = discoverResultsView({ ...base, error: "x", errorOffset: 120 });
  assert.equal(more.body, "cards");
  assert.equal(more.moreError, true);
  assert.equal(discoverResultsView({ ...base, error: "x", errorOffset: 120, shown: 0 }).body, "error");
});

test("the card shows one source cluster and a status label", () => {
  assert.deepEqual(discoverSourceSummary(["f95", "lc", "vndb"]), { lead: "F95Zone", more: 2 });
  assert.deepEqual(discoverSourceSummary(["dlsite"]), { lead: "DLsite", more: 0 });
  assert.deepEqual(discoverSourceSummary([]), { lead: "", more: 0 });
  assert.deepEqual(discoverSiteNames(["lc", "ryuugames"]), ["LewdCorner", "Ryuugames"]);
  assert.equal(discoverStatusLabel("onhold"), "On hold");
  assert.equal(discoverStatusLabel(""), "");
});

test("pane sections fold, are saved, and survive Clear all", () => {
  const storage = memoryStorage();
  const folded = toggleDiscoverSection(toggleDiscoverSection(defaultDiscoverView(), "tags"), "status");
  assert.equal(folded.sections.tags, false);
  assert.equal(folded.sections.status, false);
  assert.equal(folded.sections.sources, true);
  writeDiscoverView(folded, storage);
  assert.deepEqual(readDiscoverView(storage).sections, folded.sections);
  assert.deepEqual(clearDiscoverFilters(includeTag(folded, "sandbox")).sections, folded.sections);
  // Old saved views without sections, and broken values, open every section.
  assert.deepEqual(normalizeDiscoverView({ version: 1 }).sections, defaultDiscoverView().sections);
  assert.deepEqual(
    normalizeDiscoverView({ version: 1, sections: { tags: false, rating: "no", nope: false } }).sections,
    { ...defaultDiscoverView().sections, tags: false },
  );
});

test("each section counts its own filters", () => {
  let state = excludeSite(includeSite(defaultDiscoverView(), "f95"), "lc");
  state = excludeTag(includeTag(state, "sandbox"), "ntr");
  state = { ...toggleEngine(toggleStatus(state, "completed"), "Unity"), minRating: "4.0", hideLibrary: true };
  assert.deepEqual(discoverSectionCounts(state), { sources: 2, status: 1, rating: 1, engines: 1, languages: 0, tags: 2 });
  assert.deepEqual(discoverSectionCounts(defaultDiscoverView()), { sources: 0, status: 0, rating: 0, engines: 0, languages: 0, tags: 0 });
});

test("the tag list shows the top tags, keeps chosen tags, and searches every tag", () => {
  const tags = Array.from({ length: 20 }, (_, index) => ({ key: `t${index}`, name: `Tag ${index}`, count: 100 - index }));
  const names = (list: { name: string }[]) => list.map((tag) => tag.name);
  const base = defaultDiscoverView();

  const preview = discoverTagList(tags, base, "", false);
  assert.deepEqual(names(preview.shown), names(tags.slice(0, 12)));
  assert.equal(preview.total, 20);
  assert.equal(preview.foldable, true);

  // A chosen tag past the top 12 stays visible, first in the list.
  const chosen = excludeTag(includeTag(base, "Tag 15"), "tag 18");
  const kept = discoverTagList(tags, chosen, "", false);
  assert.deepEqual(names(kept.shown), ["Tag 15", "Tag 18", ...names(tags.slice(0, 12))]);

  const all = discoverTagList(tags, base, "", true);
  assert.equal(all.shown.length, 20);
  assert.equal(all.foldable, true);

  // Search looks at every tag and shows every match; "Show all" does not apply.
  const found = discoverTagList(tags, base, " tag 1", false);
  assert.deepEqual(names(found.shown), ["Tag 1", ...Array.from({ length: 10 }, (_, index) => `Tag ${10 + index}`)]);
  assert.equal(found.foldable, false);

  // A short list has no "Show all".
  assert.equal(discoverTagList(tags.slice(0, 12), base, "", false).foldable, false);
});

test("Steam, itch.io and Anime-Sharing have pills and badge names", () => {
  assert.deepEqual(
    DISCOVER_SITES.map((site) => site.key).slice(-3),
    ["steam", "itch", "animesharing"],
  );
  assert.deepEqual(discoverSiteNames(["steam", "itch", "animesharing"]), ["Steam", "itch.io", "Anime-Sharing"]);
});

test("tagMatch persists in view state, sends tag_match in query, and resets on Clear all", () => {
  const storage = memoryStorage();
  const base = defaultDiscoverView();
  assert.equal(base.tagMatch, "all");

  // Stored state without tagMatch defaults to "all"; bad values fall back to "all".
  assert.equal(normalizeDiscoverView({ version: 1 }).tagMatch, "all");
  assert.equal(normalizeDiscoverView({ version: 1, tagMatch: "bogus" }).tagMatch, "all");
  assert.equal(normalizeDiscoverView({ version: 1, tagMatch: "any" }).tagMatch, "any");

  // Round-trip through storage and query payload.
  const anyState = { ...includeTag(includeTag(base, "3dcg"), "sandbox"), tagMatch: "any" as const };
  writeDiscoverView(anyState, storage);
  const restored = readDiscoverView(storage);
  assert.equal(restored.tagMatch, "any");
  assert.equal(discoverQuery(restored, "").tag_match, "any");
  assert.notEqual(
    discoverQueryKey(discoverQuery(anyState, "")),
    discoverQueryKey(discoverQuery({ ...anyState, tagMatch: "all" }, "")),
  );

  // Clear all resets tagMatch back to "all".
  assert.equal(clearDiscoverFilters(anyState).tagMatch, "all");
});

test("the count and the no-results text name the hidden games", () => {
  assert.equal(`${discoverCountLabel(88)} · ${discoverHiddenLabel(12)}`, "88 games · 12 hidden");
  assert.equal(discoverHiddenLabel(1234), "1,234 hidden");
  assert.equal(discoverHiddenLabel(0), "");
  assert.deepEqual(describeDiscoverNoResults("echo", [], 6, 1), { title: "No games match “echo”", detail: "1 hidden game matches." });
  const chips = discoverFilterChips(includeSite(defaultDiscoverView(), "vndb"));
  assert.deepEqual(describeDiscoverNoResults("", chips, 6, 1234), {
    title: "No games match your filters",
    detail: "1,234 hidden games match. Filter on: VNDB.",
  });
});

test("Show hidden is in the query, not in the stored view, and Clear filters leaves it", () => {
  const storage = memoryStorage();
  const view = excludeTag(defaultDiscoverView(), "ntr");
  const off = discoverQuery(view, "echo");
  const on = discoverQuery(view, "echo", 0, true);
  assert.deepEqual([off.show_hidden, on.show_hidden], [false, true]);
  assert.notEqual(discoverQueryKey(off), discoverQueryKey(on));
  assert.equal(discoverSession.showHidden, false);
  // The session holds it, so neither the stored view nor its reset can.
  discoverSession.showHidden = true;
  writeDiscoverView(view, storage);
  assert.doesNotMatch(storage.getItem(DISCOVER_VIEW_STORAGE_KEY) ?? "", /hidden/i);
  const cleared = clearDiscoverFilters(view);
  assert.equal(activeDiscoverFilterCount(cleared), 0);
  assert.ok(!("showHidden" in cleared));
  assert.equal(discoverSession.showHidden, true);
  discoverSession.showHidden = false;
  assert.equal(discoverFilterChips(view).length, 1);
});

test("a hidden tag shows only for a search or Show all, and is no filter choice", () => {
  const tags = Array.from({ length: 20 }, (_, index) => ({ key: `t${index}`, name: `Tag ${index}`, count: 100 - index }));
  const hidden = new Set(["tag3"]);
  const base = defaultDiscoverView();
  const names = (search: string, all: boolean, list = tags) => discoverTagList(list, base, search, all, hidden).shown.map((tag) => tag.name);
  assert.equal(names("", false).length, 12);
  assert.ok(!names("", false).includes("Tag 3"));
  assert.ok(names("", true).includes("Tag 3"));
  assert.deepEqual(names("tag 3", false), ["Tag 3"]);
  // A short list folds only because of its hidden tag.
  const short = discoverTagList(tags.slice(0, 5), base, "", false, hidden);
  assert.deepEqual([short.shown.length, short.total, short.foldable], [4, 5, true]);

  assert.equal(tagPillState(base, "TAG 3", hidden), "hidden");
  assert.equal(tagPillState(includeTag(base, "Tag 4"), "Tag 4", hidden), "include");
  assert.equal(includeTag(base, "Tag 3", hidden), base);
  assert.equal(excludeTag(base, "tag-3", hidden), base);
});
