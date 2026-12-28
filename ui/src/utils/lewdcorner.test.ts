// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import { defaultDownloadSite, downloadSites, latestSiteLabel, lcPlusCheckedAt, lcPlusCheckReason, lcPlusDetectedText, normalizeLcThreadUrl, showLcFields } from "./lewdcorner.ts";

const url = "https://lewdcorner.com/threads/123/";

test("normalizes LC thread URL variants and rejects other pages", () => {
  for (const input of [url, "www.lewdcorner.com/threads/slug.123/post-4#post-4", "http://lewdcorner.com/threads/slug.123/page-2?b=1"]) {
    assert.equal(normalizeLcThreadUrl(input), url);
  }
  for (const input of ["https://lewdcorner.com/forums/games.6/", "https://other.com/threads/123/", "/threads/123/", "https://lewdcorner.com.evil/threads/123/"]) {
    assert.equal(normalizeLcThreadUrl(input), "");
  }
});

test("labels a sole winning site only for games with both sites active", () => {
  const game = { lc_url: url, f95_url: "https://f95zone.to/threads/456/" };
  assert.equal(latestSiteLabel({ ...game, latest_site: "lc" }), "on LewdCorner");
  assert.equal(latestSiteLabel({ ...game, latest_site: "f95", lc_mode: "on" }), "on F95Zone");
  assert.equal(latestSiteLabel({ ...game, latest_site: "both" }), "");
  assert.equal(latestSiteLabel({ ...game, latest_site: "lc", lc_mode: "off" }), "");
  assert.equal(latestSiteLabel({ lc_url: url, latest_site: "lc" }), "");
  assert.equal(latestSiteLabel({ f95_url: game.f95_url, latest_site: "f95" }), "");
});

test("download sites respect LC settings and default to the latest eligible site", () => {
  const game = {
    f95_url: "https://f95zone.to/threads/1/", lc_url: url, lc_mode: "" as const,
    f95_latest_version: "v1", lc_latest_version: "v2",
  };
  const settings = { lc_plus: false };
  for (const latest_site of ["lc", "f95", "both", ""] as const) {
    const record = { ...game, latest_site };
    const sites = downloadSites(record, settings);
    assert.equal(defaultDownloadSite(record, sites), latest_site === "lc" ? "lc" : "f95");
    assert.deepEqual(sites.map(({version, older}) => [version, older]), [
      // Older only by evidence: v2 is never older than a tracked F95 v1.
      ["v1", latest_site === "lc"], ["v2", false],
    ]);
  }
  assert.deepEqual(
    downloadSites({...game, lc_latest_version: "", latest_site: "f95"}, settings).map(item => item.older),
    [false, false],
  );
  assert.deepEqual(downloadSites(game, {}).map(item => item.site), ["f95", "lc"]);
  assert.deepEqual(downloadSites({...game, lc_mode: "off"}, settings).map(item => item.site), ["f95"]);
  assert.deepEqual(downloadSites(game, settings, "Premium").map(item => item.site), ["f95"]);
  assert.equal(downloadSites(game, {...settings, lc_plus: true}, "Premium").length, 2);
  const lcOnly = {...game, f95_url: "", latest_site: "f95" as const};
  assert.equal(defaultDownloadSite(lcOnly, downloadSites(lcOnly, {})), "lc");
  assert.equal(defaultDownloadSite(lcOnly, downloadSites(lcOnly, settings, "premium")), "");
  assert.equal(downloadSites({...lcOnly, lc_mode: "off"}, settings).length, 0);
});

test("download sites include owned DLsite works and Ryuugames links, and follow the site switches", () => {
  const f95 = "https://f95zone.to/threads/1/";
  const ryuu = { source: "ryuugames", id: "75938", url: "https://www.ryuugames.com/game/" };
  const dlsite = { source: "dlsite", id: "RJ01", url: "https://www.dlsite.com/maniax/work/=/product_id/RJ01.html" };
  const owned = { links: [dlsite], dlsite_owned: true, latest_site: "" };
  assert.deepEqual(downloadSites(owned, {}), [{ site: "dlsite", version: "", older: false }]);
  assert.equal(defaultDownloadSite(owned, downloadSites(owned, {})), "dlsite");
  assert.deepEqual(downloadSites({ ...owned, dlsite_owned: false }, {}), []);
  assert.deepEqual(downloadSites(owned, { sites_off: ["dlsite"] }), []);
  const both = { f95_url: f95, f95_latest_version: "0.9", links: [dlsite, ryuu], dlsite_owned: true, latest_site: "f95", latest_version: "0.9" };
  const sites = downloadSites(both, {});
  assert.deepEqual(sites, [
    { site: "f95", version: "0.9", older: false },
    { site: "dlsite", version: "", older: false },
    { site: "ryuugames", version: "", older: false },
  ]);
  assert.equal(defaultDownloadSite(both, sites), "f95");
  const ryuuOnly = { links: [ryuu], latest_site: "ryuugames", latest_version: "V1.2" };
  assert.deepEqual(downloadSites(ryuuOnly, {}), [{ site: "ryuugames", version: "V1.2", older: false }]);
  assert.deepEqual(downloadSites({ ...ryuuOnly, ignored_sources: ["ryuugames:75938"] }, {}), [], "turned off for the game");
  assert.deepEqual(downloadSites({ f95_url: f95 }, { sites_off: ["f95"] }), [], "F95 off in Settings");
  assert.equal(defaultDownloadSite({ latest_site: "", primary_source: "ryuugames" }, downloadSites({ ...both, latest_site: "" }, { sites_off: ["f95"] })), "ryuugames");
  // F95 turned off for this game only: its other builds stay.
  assert.deepEqual(
    downloadSites({ ...both, ignored_sources: ["f95:1"] }, {}).map(option => option.site),
    ["dlsite", "ryuugames"],
  );
  // A Premium LC thread without LC Plus offers no build.
  const premium = { lc_url: "https://lewdcorner.com/threads/7/", lc_mode: "on" as const, lc_catalog_tier: "Premium" };
  assert.deepEqual(downloadSites(premium, { lc_plus: false }), []);
  assert.deepEqual(downloadSites(premium, { lc_plus: true }).map(option => option.site), ["lc"]);
  // Providers without builds (VNDB, Steam) give no download.
  const storeOnly = { links: [
    { source: "vndb", id: "v1", url: "https://vndb.org/v1" },
    { source: "steam", id: "10", url: "https://store.steampowered.com/app/10/" },
  ] };
  assert.deepEqual(downloadSites(storeOnly, {}), []);
});

test("the edit form shows existing LC threads with discovery off", () => {
  const f95 = "https://f95zone.to/threads/1/";
  assert.equal(showLcFields({ f95_url: f95, lc_url: url, lc_mode: "" }, false), true);
  assert.equal(showLcFields({ f95_url: f95, lc_url: url, lc_mode: "" }, true), true);
  assert.equal(showLcFields({ f95_url: f95, lc_url: url, lc_mode: "off" }, false), true);
  assert.equal(showLcFields({ f95_url: f95, lc_url: url, lc_mode: "on" }, false), true);
  assert.equal(showLcFields({ lc_url: url, lc_mode: "" }, false), true);
  assert.equal(showLcFields({ f95_url: f95 }, false), false);
  assert.equal(showLcFields({}, true), true);
});

test("the LC Plus row names the detected tier and why Check now is off", () => {
  assert.equal(lcPlusDetectedText("plus"), "Detected: Plus");
  assert.equal(lcPlusDetectedText("standard"), "Detected: Standard");
  assert.equal(lcPlusDetectedText(""), "Not detected yet");
  assert.match(lcPlusDetectedText("plus", "2026-11-19T10:00:00Z"), /^Detected: Plus · checked .*2026/);
  assert.equal(lcPlusDetectedText("plus", "not a time"), "Detected: Plus");
  assert.equal(lcPlusCheckReason("ready", true), "");
  assert.match(lcPlusCheckReason("no_catalog", true), /catalog must be on/);
  assert.match(lcPlusCheckReason("no_extension", true), /wLib extension.*LewdCorner switch/);
  assert.match(lcPlusCheckReason("ready", false), /Find LewdCorner threads/);
  assert.equal(lcPlusCheckedAt(""), "");
  assert.equal(lcPlusCheckedAt("not a time"), "");
  assert.ok(lcPlusCheckedAt("2026-11-19T10:00:00Z").includes("2026"));
});
