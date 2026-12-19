// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";

import { loadListingPreview, observationLabels, observationPreview, observationSource } from "./listingObservations.ts";
import { buildListingGroups } from "./sourceListings.ts";
import { buildIgnoredSourceRows, buildSourceRows } from "./gameSources.ts";
import type { GameSource, SourceListing, VndbRelease } from "../services/api";

test("forum evidence gives short labels that keep the date meanings apart", () => {
  assert.deepEqual(
    observationLabels({
      platforms: ["windows", "linux", "mac", "unknown"],
      platform_text: "Windows, Linux, Mac",
      release_date: "2025-08-07",
      thread_updated: "2026-11-17",
      version_date: "2026-10-13",
      edited_at: "2026-12-01T12:15:00Z",
      censored: "yes",
      translation: "machine",
      translator: "someone",
    }),
    [
      "Windows, Linux, Mac",
      "Released 2025-08-07",
      "Latest update 2026-10-13",
      "Thread updated 2026-11-17",
      "Censored",
      "Machine translation (as stated)",
      "Translator: someone",
    ],
  );
});

test("missing evidence gives no label, never a negative one", () => {
  assert.deepEqual(observationLabels(undefined), []);
  assert.deepEqual(observationLabels({}), []);
  assert.deepEqual(observationLabels({ censored: "no" }), ["Uncensored"]);
  // An unknown platform name falls back to the text as written.
  assert.deepEqual(observationLabels({ platforms: [], platform_text: "PS Vita" }), ["PS Vita"]);
  assert.equal(observationSource({}), "");
  assert.equal(observationSource({ observed_at: "2026-12-02T00:00:00Z" }), "From the wLib catalog, read 2026-12-02");
});

test("Ryuugames and Anime-Sharing evidence", () => {
  assert.deepEqual(
    observationLabels({
      original_language: "Japanese",
      official_languages: ["Japanese", "English"],
      aliases: ["A", "B", "C"],
    }),
    ["Original language: Japanese", "Official languages: Japanese, English", "Also known as: A; B +1"],
  );
  assert.deepEqual(
    observationLabels({ upload_language: "English", title_languages: ["English"], version: "1.4" }),
    ["Ver. 1.4", "Uploader label: English", "Title languages: English"],
  );
});

test("a preview must be plain https", () => {
  assert.equal(observationPreview({ preview_url: "https://imgs.example/a.jpg" }), "https://imgs.example/a.jpg");
  assert.equal(observationPreview({ preview_url: "http://imgs.example/a.jpg" }), "");
  assert.equal(observationPreview({ preview_url: "https://u:p@imgs.example/a.jpg" }), "");
  assert.equal(observationPreview({ preview_url: "not a url" }), "");
  assert.equal(observationPreview({}), "");
});

const source = (extra: Partial<GameSource>): GameSource => ({
  site: "f95",
  display_name: "F95Zone",
  external_id: "1",
  url: "https://f95zone.to/threads/1/",
  origin: "own",
  primary: true,
  ignored: false,
  rating: "",
  rating_count: null,
  ...extra,
});

test("source rows show evidence only for listings in use", () => {
  const evidence = { platforms: ["windows"], observed_at: "2026-12-02T00:00:00Z" };
  const [shown] = buildSourceRows([source({ observations: evidence })]);
  assert.deepEqual(shown?.observations, ["Windows"]);
  assert.equal(shown?.observedFrom, "From the wLib catalog, read 2026-12-02");
  const [off] = buildSourceRows([source({ turned_off: true, observations: evidence })]);
  assert.deepEqual(off?.observations, []);
  const [ignored] = buildIgnoredSourceRows([source({ ignored: true, origin: "group", observations: evidence })]);
  assert.deepEqual(ignored?.observations, []);
  // An older backend without the key: a placeholder, no labels.
  const [older] = buildSourceRows([source({})]);
  assert.deepEqual(older?.observations, []);
});

const listing = (extra: Partial<SourceListing>): SourceListing => ({
  site: "animesharing",
  external_id: "2100000",
  key: "animesharing:2100000",
  url: "https://www.anime-sharing.com/threads/2100000/",
  relation: "alternative",
  evidence: "work_code",
  language: "English",
  own: false,
  ignored: false,
  selectable: true,
  default: false,
  chosen: false,
  replace_key: "",
  ...extra,
});

test("listing rows compare evidence and drop it for ignored listings", () => {
  const observations = { version: "1.4", preview_url: "https://imgs.example/p.jpg" };
  const groups = buildListingGroups([
    {
      site: "animesharing",
      display_name: "Anime-Sharing",
      chosen_id: "",
      dormant: false,
      listings: [
        listing({ external_id: "2144998", key: "animesharing:2144998", default: true, language: "Japanese" }),
        listing({ observations }),
        listing({ external_id: "1900000", key: "animesharing:1900000", ignored: true, observations }),
      ],
    },
  ]);
  const rows = Object.fromEntries((groups[0]?.rows ?? []).map((row) => [row.externalId, row]));
  assert.deepEqual(rows["2100000"]?.observations, ["Ver. 1.4"]);
  assert.equal(rows["2100000"]?.previewUrl, "https://imgs.example/p.jpg");
  assert.deepEqual(rows["1900000"]?.observations, []);
  assert.equal(rows["1900000"]?.previewUrl, "");
  assert.deepEqual(rows["2144998"]?.observations, []);
});

test("a preview never follows redirects or sends credentials", async (t) => {
  const url = "https://imgs.example/p.jpg";
  const signal = new AbortController().signal;
  const request = t.mock.method(globalThis, "fetch", async () => {
    throw new TypeError("Redirect blocked");
  });
  assert.equal(await loadListingPreview(url, signal), null);
  assert.deepEqual(request.mock.calls[0]?.arguments, [url, {
    credentials: "omit", referrerPolicy: "no-referrer", redirect: "error", signal,
  }]);
  request.mock.mockImplementation(async () => new Response("<html>error</html>"));
  assert.equal(await loadListingPreview(url, signal), null);
  request.mock.mockImplementation(async () => new Response(new Blob(["image"], { type: "image/png" })));
  assert.equal((await loadListingPreview(url, signal))?.type, "image/png");
});

test("Steam store facts keep language roles, publisher and the review scale", () => {
  assert.deepEqual(
    observationLabels({
      language_support: [
        { language: "English", interface: true, audio: true, subtitles: true },
        { language: "French", interface: true, audio: false, subtitles: true },
        { language: "Japanese", interface: false, audio: false, subtitles: true },
      ],
      platforms: ["windows", "mac"],
      publishers: ["Big Publisher"],
      series: ["Hades"],
      review_label: "Overwhelmingly Positive",
      review_percent: 96,
      review_count: 23975,
      release_date: "2020-09-17",
      original_release_date: "2019-12-10",
      artwork: { header: "https://shared.fastly.steamstatic.com/x/header.jpg" },
    }),
    [
      "Windows, Mac",
      "Released 2020-09-17",
      // Subtitles alone are never shown as full audio.
      "Languages: English (full audio), French, Japanese (subtitles only)",
      "First released 2019-12-10",
      "Publisher: Big Publisher",
      "Store series: Hades",
      "Overwhelmingly Positive (96% of 23,975 reviews)",
    ],
  );
});

test("an upcoming Steam app shows its planned period or message, never a day", () => {
  assert.deepEqual(
    observationLabels({ coming_soon: true, release_precision: "month", release_planned: "2032-10", early_access: true }),
    ["Planned 2032-10", "Early access"],
  );
  assert.deepEqual(observationLabels({ coming_soon: true, coming_soon_text: "When it's done" }), ["When it's done"]);
  assert.deepEqual(observationLabels({ coming_soon: true }), ["Coming soon"]);
});

test("DLsite edition evidence keeps listing edits and file dates apart", () => {
  assert.deepEqual(
    observationLabels({
      languages: ["Japanese", "English"],
      platforms: ["windows"],
      series: ["Series"],
      creators: { scenario: ["Writer A"], voice: ["Voice B", "Voice C"], unknown_role: [] },
      editions: [
        { product_id: "RJ01795246", label: "PC edition" },
        { product_id: "RJ01795284" },
      ],
      translations: ["RJ01900001"],
      listing_updated: "2026-12-18",
      file_date: "2026-12-16",
      file_type: "EXE",
      file_size: 297419373,
    }),
    [
      "Windows",
      "Languages: Japanese, English",
      "Store series: Series",
      "Scenario: Writer A; Voice: Voice B, Voice C",
      "Editions: PC edition, RJ01795284",
      "Translations: RJ01900001",
      "Listing edited 2026-12-18",
      "File date 2026-12-16",
      "File: EXE, 283.6 MB",
    ],
  );
  assert.deepEqual(
    observationLabels({ translation_role: "translation", translation_of: "RJ01795246", translation_language: "English" }),
    ["Translation of RJ01795246 (English)"],
  );
  // A single edition is no edition list; a review without a count is no label.
  assert.deepEqual(observationLabels({ editions: [{ product_id: "RJ1" }], review_percent: 90 }), []);
});

test("an announced Steam release day is still a plan", () => {
  assert.deepEqual(observationLabels({
    coming_soon: true, release_precision: "day", release_date: "2030-05-18",
  }), ["Planned 2030-05-18"]);
});

// --- VNDB work and release evidence (enrich-vndb-metadata) -------------------

const vndbRelease = (release: Partial<VndbRelease> & { release_id: string }): VndbRelease => ({
  title: release.release_id,
  compatible: false,
  ...release,
});

const VNDB_RELEASES: VndbRelease[] = [
  vndbRelease({
    release_id: "r201",
    rtype: "trial",
    minage: 0,
    engine: "Unity",
    official: true,
    languages: [{ lang: "ja", main: true, mtl: false }],
  }),
  vndbRelease({
    release_id: "r200",
    rtype: "complete",
    engine: "KiriKiri",
    official: true,
    publishers: ["Cyberfront"],
    languages: [{ lang: "ja", main: true, mtl: false }],
  }),
  vndbRelease({
    release_id: "r202",
    rtype: "partial",
    patch: true,
    official: false,
    languages: [{ lang: "en", main: true, mtl: true }],
  }),
];

test("VNDB work evidence keeps its units, roles and attribution in view", () => {
  const labels = observationLabels({
    titles: [
      { lang: "ja", title: "エバー17", main: true, official: true },
      { lang: "en", title: "Ever17", main: false, official: true },
      { lang: "zh-Hans", title: "时空轮回", main: false, official: false },
    ],
    aliases: ["E17"],
    platforms: ["windows"],
    platform_codes: ["win", "ps2", "psp"],
    length: { category: 4, minutes: 2190, votes: 312 },
    relations: [
      { vn_id: "v18", relation: "seq", official: true },
      { vn_id: "v19", relation: "fan", official: false },
    ],
    cover: { content: "safe", width: 256, height: 363 },
    attribution: "VNDB (vndb.org), Open Database License",
    observed_at: "2026-12-19T05:00:00Z",
  });
  assert.deepEqual(labels, [
    "Windows",
    "Also known as: E17",
    "Titles: ja (original), en, zh-Hans (unofficial)",
    "Also on: ps2, psp",
    "Length: about 36.5 h (312 votes)",
    "Related: 2 (sequel, fandisc)",
    "Cover: safe",
    "Data: VNDB (vndb.org), Open Database License",
  ]);
  assert.equal(
    observationSource({ observed_at: "2026-12-19T05:00:00Z", attribution: "VNDB (vndb.org), Open Database License" }),
    "From VNDB (vndb.org), Open Database License, via the wLib catalog, read 2026-12-19",
  );
});

test("absent and unclassified image scores stay apart", () => {
  const unclassified = observationLabels({
    cover: { content: "unclassified" },
    screenshot_content: { safe: 1, explicit: 1, unclassified: 2 },
  });
  assert.deepEqual(unclassified, ["Cover: not classified", "Screenshots: 1 safe, 1 explicit, 2 not classified"]);
  // No cover facts and no screenshots: nothing is said, not "safe".
  assert.deepEqual(observationLabels({ aliases: ["E17"] }), ["Also known as: E17"]);
  // A category without play-time votes uses VNDB's words.
  assert.deepEqual(observationLabels({ length: { category: 2 } }), ["Length: short"]);
});

test("different engines are alternatives without a linked release", () => {
  const labels = observationLabels({
    releases: VNDB_RELEASES,
    release_conflicts: {
      engine: [
        { value: "KiriKiri", release_ids: ["r200"] },
        { value: "Unity", release_ids: ["r201"] },
      ],
    },
    releases_observed_at: "2026-12-19T05:00:00Z",
  });
  assert.deepEqual(labels, [
    "Releases: 3 (1 complete, 1 partial, 1 trial, 1 patch)",
    "Engines differ: KiriKiri (r200), Unity (r201)",
    "Release publishers: Cyberfront (r200)",
    "Release languages: ja [r200], ja (trial) [r201], en (machine, unofficial, patch, partial) [r202]",
  ]);
  assert.ok(!labels.some((label) => label.startsWith("Engine:")));
});

test("a linked release gives the edition value and keeps the comparison", () => {
  const labels = observationLabels({
    releases: VNDB_RELEASES.map((release) => ({ ...release, compatible: release.release_id === "r200" })),
    edition: { release_ids: ["r200"], engine: "KiriKiri" },
    release_conflicts: {
      engine: [
        { value: "KiriKiri", release_ids: ["r200"] },
        { value: "Unity", release_ids: ["r201"] },
      ],
    },
  });
  assert.ok(labels.includes("Linked release r200: KiriKiri"));
  assert.ok(labels.includes("Engines differ: KiriKiri (r200), Unity (r201)"));
});

test("one known engine names its releases instead of the game", () => {
  const labels = observationLabels({
    releases: [VNDB_RELEASES[1]!, VNDB_RELEASES[2]!],
  });
  assert.ok(labels.includes("Engine: KiriKiri (r200)"));
});

test("missing optional VNDB data gives no release label", () => {
  const labels = observationLabels({
    aliases: ["E17"],
    attribution: "VNDB (vndb.org), Open Database License",
    observed_at: "2026-12-19T05:00:00Z",
  });
  assert.deepEqual(labels, ["Also known as: E17", "Data: VNDB (vndb.org), Open Database License"]);
  // Attribution alone is not evidence.
  assert.deepEqual(observationLabels({ attribution: "VNDB (vndb.org), Open Database License" }), []);
});
