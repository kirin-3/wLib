// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import type { GameSource, SourceSummaryProvider, StoreLink } from "../services/api";
import {
  buildIgnoredSourceRows,
  buildSourceSummaryRows,
  describeSuggestion,
  sourceFallbackText,
  sourceRoleText,
  candidateBenefitText,
  migrationSkip,
  describeBenefits,
  buildSourceRows,
  formatSourcePreview,
  hasSourcesSection,
  hasCheckSource,
  sourceInUse,
  updateCheckDescription,
  PROVIDER_ORDER,
  otherStoreLinks,
  ratingScore,
  ratingSourceLabel,
  shownRating,
  resetTooltip,
  siteLabel,
  sourceChoiceMessage,
  sourcesLineText,
} from "./gameSources.ts";

const makeSource = (overrides: Partial<GameSource> = {}): GameSource => ({
  site: "f95",
  display_name: "F95Zone",
  external_id: "100",
  url: "https://f95zone.to/threads/100/",
  origin: "own",
  primary: false,
  ignored: false,
  rating: "",
  rating_count: null,
  ...overrides,
});

test("sorts active sources in default provider order and marks primary/actions", () => {
  const rows = buildSourceRows([
    makeSource({
      site: "dlsite",
      display_name: "DLsite",
      external_id: "RJ123456",
      url: "https://www.dlsite.com/maniax/work/=/product_id/RJ123456.html",
      origin: "group",
      primary: false,
    }),
    makeSource({
      site: "f95",
      display_name: "F95Zone",
      external_id: "100",
      origin: "own",
      primary: true,
      rating: "4.6/5 (300 reviews)",
      rating_count: 300,
    }),
    makeSource({
      site: "ryuugames",
      display_name: "Ryuugames",
      external_id: "55",
      url: "https://www.ryuugames.com/?p=55",
      origin: "own",
      primary: false,
    }),
  ]);

  assert.deepEqual(
    rows.map((r) => r.site),
    ["f95", "dlsite", "ryuugames"],
  );
  assert.equal(rows[0]?.displayName, "F95Zone");
  assert.equal(rows[0]?.primary, true);
  assert.equal(rows[0]?.fromCatalog, false);
  assert.equal(rows[0]?.canMakePrimary, false);
  assert.equal(rows[0]?.canIgnore, false);
  assert.equal(rows[0]?.rating, "4.6/5 (300 reviews)");

  assert.equal(rows[1]?.displayName, "DLsite");
  assert.equal(rows[1]?.primary, false);
  assert.equal(rows[1]?.fromCatalog, true);
  assert.equal(rows[1]?.canMakePrimary, true);
  assert.equal(rows[1]?.canIgnore, true);

  assert.equal(rows[2]?.displayName, "Ryuugames");
  assert.equal(rows[2]?.canMakePrimary, true);
  assert.equal(rows[2]?.canIgnore, false);
});

test("single active source does not offer Make primary", () => {
  const rows = buildSourceRows([makeSource({ primary: true })]);
  assert.equal(rows.length, 1);
  assert.equal(rows[0]?.primary, true);
  assert.equal(rows[0]?.canMakePrimary, false);
});

test("builds ignored catalog rows with Stop ignoring", () => {
  const ignored = buildIgnoredSourceRows([
    makeSource({
      site: "vndb",
      display_name: "VNDB",
      external_id: "v77",
      origin: "group",
      ignored: true,
    }),
    makeSource({
      site: "dlsite",
      display_name: "DLsite",
      external_id: "RJ123456",
      origin: "group",
      ignored: true,
    }),
  ]);

  assert.deepEqual(
    ignored.map((r) => r.site),
    ["dlsite", "vndb"],
  );
  assert.equal(ignored[0]?.ignored, true);
  assert.equal(ignored[0]?.fromCatalog, true);
  assert.equal(ignored[0]?.canMakePrimary, false);
  assert.equal(ignored[0]?.canIgnore, false);
  assert.equal(ignored[0]?.canStopIgnoring, true);
});

test("filters provider sites out of otherStoreLinks and keeps link-only stores", () => {
  const links: StoreLink[] = [
    {
      source: "dlsite",
      id: "RJ123456",
      url: "https://www.dlsite.com/maniax/work/=/product_id/RJ123456.html",
    },
    { source: "patreon", id: "creator", url: "https://www.patreon.com/creator" },
    { source: "fanza", id: "d_12345", url: "https://www.dmm.co.jp/dc/doujin/-/detail/=/cid=d_12345/" },
  ];
  const remaining = otherStoreLinks(links, [
    makeSource({ site: "dlsite", external_id: "RJ123456" }),
  ]);
  assert.deepEqual(
    remaining.map((l) => l.source),
    ["patreon", "fanza"],
  );
  assert.equal(hasSourcesSection([], [], remaining), true);
  assert.equal(hasSourcesSection([], [], []), false);
});

test("formats labels and reset tooltip cleanly", () => {
  assert.equal(siteLabel("lc"), "LewdCorner");
  assert.equal(siteLabel("custom", "Custom Site"), "Custom Site");
  assert.equal(
    resetTooltip("title", "DLsite EN Title"),
    "Reset title to source value: DLsite EN Title",
  );
  const longOverview = "word ".repeat(40);
  const preview = formatSourcePreview(longOverview, 40);
  assert.ok(preview.length <= 40);
  assert.ok(preview.endsWith("…"));
});

test("names the source of the shown rating", () => {
  const f95 = makeSource({ site: "f95", rating: "4.3/5", primary: true });
  const lc = makeSource({ site: "lc", display_name: "LewdCorner", external_id: "2", rating: "4.0/5" });
  const dlsite = makeSource({ site: "dlsite", display_name: "DLsite", external_id: "RJ1" });
  assert.equal(ratingSourceLabel([f95, lc]), "F95 rating");
  // The primary source has no rating: the first rated source in order wins.
  assert.equal(
    ratingSourceLabel([{ ...f95, primary: false }, lc, { ...dlsite, primary: true }]),
    "F95 rating",
  );
  assert.equal(ratingSourceLabel([{ ...f95, primary: false }, { ...lc, primary: true }]), "LC rating");
  assert.equal(
    ratingSourceLabel([{ ...f95, primary: false }, { ...dlsite, rating: "4.5/5", primary: true }]),
    "DLsite rating",
  );
  assert.equal(ratingSourceLabel([dlsite]), "");
  assert.equal(ratingSourceLabel([{ ...lc, ignored: true }]), "");
});

const sourceCases = JSON.parse(readFileSync(
  new URL("../../../tests/fixtures/source_in_use_cases.json", import.meta.url),
  "utf8",
));

for (const item of sourceCases) {
  test(`source rule: ${item.name}`, () => {
    const off = item.sources_off ?? [];
    assert.deepEqual(PROVIDER_ORDER.filter((site) => sourceInUse(item.game, site, off)), item.sources);
    assert.equal(hasCheckSource(item.game, off), item.has_check_source);
  });
}

test("the update description names only version providers selected for a library game", () => {
  const providers = [
    { id: "f95", display_name: "F95Zone", capabilities: ["version"] },
    { id: "lc", display_name: "LewdCorner", capabilities: ["version"] },
    { id: "ryuugames", display_name: "Ryuugames", capabilities: ["version"] },
  ];
  const link = { source: "ryuugames", id: "1", url: "https://www.ryuugames.com/?p=1" };
  const games = [
    { f95_url: "https://f95zone.to/threads/1/", links: [link] },
    { lc_url: "https://lewdcorner.com/threads/2/" },
  ];
  assert.equal(updateCheckDescription(games, providers, true), "Check F95Zone and LewdCorner for new game versions.");
  const withRyuu = [...games, { links: [link] }];
  assert.equal(updateCheckDescription(withRyuu, providers, true), "Check F95Zone, LewdCorner, and Ryuugames for new game versions.");
  // Read live: the catalog setting does not matter.
  assert.equal(updateCheckDescription(withRyuu, providers, false), "Check F95Zone, LewdCorner, and Ryuugames for new game versions.");
});

test("own F95, LC, DLsite, VNDB and Ryuugames rows can be turned off", () => {
  const rows = buildSourceRows([
    makeSource({ site: "f95", primary: true }),
    makeSource({ site: "lc", display_name: "LewdCorner", external_id: "200" }),
    makeSource({ site: "dlsite", display_name: "DLsite", external_id: "RJ01", turned_off: true }),
    makeSource({ site: "vndb", display_name: "VNDB", external_id: "v1", site_off: true, turned_off: true }),
    makeSource({ site: "ryuugames", display_name: "Ryuugames", external_id: "4", origin: "group" }),
  ]);
  assert.deepEqual(rows.map(row => [row.site, row.canTurnOff, row.siteOff]), [
    ["f95", true, false],
    ["lc", true, false],
    ["dlsite", true, false],
    ["vndb", false, true],
    ["ryuugames", false, false],
  ]);
  assert.equal(rows[2]?.turnedOff, true);
  assert.equal(sourceChoiceMessage(rows[2]!, true), "DLsite link turned off for this game.");
  assert.equal(sourceChoiceMessage(rows[1]!, false), "LewdCorner turned on for this game.");
  assert.equal(sourceChoiceMessage(rows[4]!, true), "Ignored Ryuugames from catalog.");
});

test("the VNDB row names its status and new-site rows can be turned off", () => {
  const rows = buildSourceRows([
    makeSource({ site: "vndb", display_name: "VNDB", external_id: "v17", dev_status: "abandoned" }),
    makeSource({ site: "steam", display_name: "Steam", external_id: "339800" }),
    makeSource({ site: "itch", display_name: "itch.io", external_id: "studio/game" }),
    makeSource({ site: "animesharing", display_name: "Anime-Sharing", external_id: "2144998" }),
  ]);
  assert.deepEqual(rows.map((row) => [row.site, row.statusLabel, row.canTurnOff]), [
    ["vndb", "Cancelled", true],
    ["steam", "", true],
    ["itch", "", true],
    ["animesharing", "", true],
  ]);
  assert.equal(buildSourceRows([makeSource({ site: "vndb", dev_status: "completed" })])[0]?.statusLabel, "Completed");
  assert.equal(buildSourceRows([makeSource({ site: "vndb", dev_status: "ongoing" })])[0]?.statusLabel, "In development");
});

test("the shown rating comes from the same source rows as the Sources list", () => {
  // The game record has no rating, but the F95 row has one: show the row's rating.
  const f95 = makeSource({ rating: "4.6/5 (312 reviews)", rating_count: 312, primary: true });
  const shown = shownRating([f95], { rating: "", rating_count: null, rating_site: "" });
  assert.deepEqual(shown, {
    label: "F95 rating",
    value: "4.6/5",
    rating: "4.6/5 (312 reviews)",
    ratingCount: 312,
    sourceKey: "f95:100",
  });
  // The primary source wins over the default order.
  const lc = makeSource({ site: "lc", display_name: "LewdCorner", external_id: "7", rating: "4.0/5", primary: true });
  assert.equal(shownRating([{ ...f95, primary: false }, lc], null).sourceKey, "lc:7");
  // A turned-off or ignored source never gives the rating.
  assert.equal(shownRating([{ ...f95, turned_off: true }], null).sourceKey, "");
  // Before the sources load: the game record's rating.
  assert.deepEqual(shownRating([], { rating: "4.2/5", rating_count: 80, rating_site: "f95" }), {
    label: "F95 rating",
    value: "4.2/5",
    rating: "4.2/5",
    ratingCount: 80,
    sourceKey: "",
  });
  assert.deepEqual(shownRating([], {}), { label: "Rating", value: "", rating: "", ratingCount: null, sourceKey: "" });
});

test("the rating score drops the review count", () => {
  assert.equal(ratingScore("4.6/5 (312 reviews)"), "4.6/5");
  assert.equal(ratingScore("4.5/5"), "4.5/5");
  assert.equal(ratingScore(""), "");
});

test("only an attachable catalog partner can be saved to the game", () => {
  const rows = buildSourceRows([
    makeSource({ site: "f95", external_id: "1", origin: "own", primary: true }),
    makeSource({ site: "lc", external_id: "21", origin: "group", attachable: true }),
    makeSource({ site: "dlsite", external_id: "RJ1", origin: "group", attachable: false }),
    makeSource({ site: "steam", external_id: "5", origin: "group", attachable: true, site_off: true }),
  ]);
  const can = Object.fromEntries(rows.map((row) => [row.site, row.canAttach]));
  assert.deepEqual(can, { f95: false, lc: true, dlsite: false, steam: false });
});

test("benefit descriptions list what a partner adds", () => {
  assert.equal(describeBenefits([]), "");
  assert.equal(describeBenefits(["status"]), "Adds development status");
  assert.equal(
    describeBenefits(["build", "version", "status"]),
    "Adds version checks, development status, and downloads",
  );
  assert.equal(
    candidateBenefitText({ benefits: { "f95:1": ["version"], "vndb:v2": ["status", "artwork"] }, useful: true }),
    "Adds version checks, development status, and artwork",
  );
  assert.equal(candidateBenefitText({ benefits: {}, useful: false }), "Adds nothing new");
  assert.equal(candidateBenefitText({}), "");
});

test("migration skips only a selected version checker for an installation", () => {
  const game = { exe_path: "/game", version: "build 7" };
  const candidate = {
    identities: [
      { site: "f95", key: "f95:100", id: "100", url: "https://f95zone.to/threads/100/" },
      { site: "vndb", key: "vndb:v77", id: "v77", url: "https://vndb.org/v77" },
      { site: "ryuugames", key: "ryuugames:42", id: "42", url: "https://www.ryuugames.com/?p=42" },
    ],
    source_versions: { f95: "2.0", ryuugames: "1.0" },
  };
  assert.equal(migrationSkip(game, candidate, ["f95:100"]), "2.0");
  assert.equal(migrationSkip(game, candidate, ["ryuugames:42"]), "1.0");
  assert.equal(migrationSkip(game, candidate, ["vndb:v77"]), "");
  assert.equal(migrationSkip(game, candidate, ["f95:100"], ["f95"]), "");
  assert.equal(migrationSkip({ ...game, exe_path: "" }, candidate, ["f95:100"]), "");
  const linked = { ...game, f95_url: candidate.identities[0].url };
  assert.equal(migrationSkip(linked, candidate, ["f95:100", "ryuugames:42"]), "");
});

const makeProvider = (overrides: Partial<SourceSummaryProvider> = {}): SourceSummaryProvider => ({
  site: "f95",
  display_name: "F95Zone",
  external_id: "100",
  url: "https://f95zone.to/threads/100/",
  origin: "own",
  primary: false,
  turned_off: false,
  site_off: false,
  rating: "",
  roles: [],
  fields: [],
  alternates: 0,
  attachable: false,
  ...overrides,
});

test("the summary lists F95 as primary and both ratings without field selectors", () => {
  const rows = buildSourceSummaryRows([
    makeProvider({ site: "lc", display_name: "LewdCorner", external_id: "9", rating: "4.0/5", roles: ["status"] }),
    makeProvider({ primary: true, rating: "4.3/5", roles: ["version", "primary", "details", "rating"] }),
  ]);
  assert.deepEqual(rows.map((row) => [row.site, row.primary, row.rating]), [
    ["f95", true, "4.3/5"],
    ["lc", false, "4.0/5"],
  ]);
  assert.equal(rows[0]?.roleText, "Details · Rating · Version checks");
  assert.equal(rows[1]?.roleText, "Development status");
  assert.equal(sourceRoleText([]), "Used only when others have no value");
});

test("the summary groups alternate listings and marks catalog partners", () => {
  const rows = buildSourceSummaryRows([
    makeProvider({ site: "dlsite", display_name: "DLsite", external_id: "RJ1", origin: "group", alternates: 2 }),
    makeProvider({ site: "animesharing", display_name: "Anime-Sharing", external_id: "5", origin: "group", alternates: 1 }),
  ]);
  assert.deepEqual(rows.map((row) => [row.site, row.fromCatalog, row.alternatesText]), [
    ["dlsite", true, "2 more on DLsite"],
    ["animesharing", true, "1 more on Anime-Sharing"],
  ]);
});

test("a source turned off has no role, rating or primary in the summary", () => {
  const [own, site] = buildSourceSummaryRows([
    makeProvider({ turned_off: true, primary: true, rating: "4.0/5", roles: ["primary"] }),
    makeProvider({ site: "dlsite", external_id: "RJ1", site_off: true, turned_off: true, rating: "3/5" }),
  ]);
  assert.equal(own?.primary, false);
  assert.equal(own?.rating, "");
  assert.equal(own?.roleText, "Not used now");
  assert.equal(own?.inactiveLabel, "Turned off");
  assert.equal(site?.inactiveLabel, "Turned off in Settings");
});

test("bookmarks and other store links stay links, never summary rows", () => {
  const providers = [makeProvider({ primary: true })];
  const rows = buildSourceSummaryRows([
    ...providers,
    makeProvider({ site: "patreon", display_name: "Patreon", external_id: "me" }),
  ]);
  assert.deepEqual(rows.map((row) => row.site), ["f95"]);
  const links: StoreLink[] = [
    { source: "patreon", id: "me", url: "https://www.patreon.com/me" },
    { source: "f95", id: "100", url: "https://f95zone.to/threads/100/" },
  ];
  const remaining = otherStoreLinks(links, [makeSource({ primary: true })]);
  assert.deepEqual(remaining.map((link) => link.source), ["patreon"]);
});

test("the expanded controls keep primary and ignored-source actions", () => {
  const rows = buildSourceRows([
    makeSource({ primary: true }),
    makeSource({ site: "dlsite", display_name: "DLsite", external_id: "RJ1", origin: "group", attachable: true }),
  ]);
  const dlsite = rows.find((row) => row.site === "dlsite");
  assert.equal(dlsite?.canMakePrimary, true);
  assert.equal(dlsite?.canIgnore, true);
  assert.equal(dlsite?.canAttach, true);
  const [ignored] = buildIgnoredSourceRows([
    makeSource({ site: "dlsite", external_id: "RJ1", origin: "group", ignored: true }),
  ]);
  assert.equal(ignored?.canStopIgnoring, true);
  assert.equal(sourceChoiceMessage(ignored!, false), "Restored DLsite from catalog.");
});

test("a fallback names a chosen source only when it is usable here", () => {
  assert.equal(
    sourceFallbackText({ field: "cover_image_path", reason: "no_value", choice_name: "VNDB", site: "f95", display_name: "F95Zone" }),
    "Cover image: VNDB has no value now. F95Zone is used for now.",
  );
  const policy = sourceFallbackText({ field: "cover_image_path", reason: "policy", choice_name: "", site: "f95", display_name: "F95Zone" });
  assert.equal(
    policy,
    "Cover image: your chosen source is not available on this device. F95Zone is used for now. You can change this in Settings.",
  );
  assert.equal(
    sourceFallbackText({ field: "overview", reason: "policy", choice_name: "", site: "", display_name: "" }),
    "Description: your chosen source is not available on this device. The saved value stays. You can change this in Settings.",
  );
});

test("a suggestion separates what is there now from what a site can add", () => {
  assert.equal(describeSuggestion(["version", "status", "build"], []), "Can add version checks, development status, and downloads");
  assert.equal(describeSuggestion(["version", "gallery", "artwork"], ["gallery", "artwork"]), "Adds artwork and screenshots; can add version checks");
  assert.equal(describeSuggestion(["gallery"], ["gallery"]), "Adds screenshots");
  // An older answer without `observed` keeps the old wording.
  assert.equal(describeSuggestion(["metadata"]), "Adds game details");
  assert.equal(describeSuggestion([], []), "");
});

test("the closed Sources line names the main source in use and counts the others", () => {
  const row = (displayName: string, over = {}) => ({ displayName, primary: false, turnedOff: false, siteOff: false, ...over });
  assert.equal(sourcesLineText([]), "None");
  assert.equal(sourcesLineText([row("F95Zone", { primary: true })]), "F95Zone");
  assert.equal(sourcesLineText([row("F95Zone"), row("DLsite", { primary: true }), row("VNDB")]), "DLsite + 2 more");
  assert.equal(sourcesLineText([row("F95Zone", { turnedOff: true }), row("VNDB")]), "VNDB");
  assert.equal(sourcesLineText([row("F95Zone", { siteOff: true })]), "No source in use");
});
