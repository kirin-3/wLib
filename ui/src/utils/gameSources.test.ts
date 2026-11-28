// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import type { GameSource, StoreLink } from "../services/api";
import {
  buildIgnoredSourceRows,
  buildSourceRows,
  formatSourcePreview,
  hasSourcesSection,
  otherStoreLinks,
  ratingSourceLabel,
  resetTooltip,
  siteLabel,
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
    { source: "steam", id: "12345", url: "https://store.steampowered.com/app/12345/" },
  ];
  const remaining = otherStoreLinks(links, [
    makeSource({ site: "dlsite", external_id: "RJ123456" }),
  ]);
  assert.deepEqual(
    remaining.map((l) => l.source),
    ["patreon", "steam"],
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
