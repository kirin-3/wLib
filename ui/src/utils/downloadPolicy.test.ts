// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import type { DownloadSiteOption } from "../services/api.ts";
import {
  editableOrder,
  effectivePolicy,
  gameOrderChoice,
  gamePolicySummary,
  gamePurchaseChoice,
  inheritOrderLabel,
  moveSite,
  normalizeOrder,
  orderSummary,
  rankDownloadSites,
  reviewOf,
} from "./downloadPolicy.ts";

const option = (site: DownloadSiteOption["site"], version = ""): DownloadSiteOption => ({ site, version, older: false });

test("order helpers keep known sites and move one step", () => {
  assert.deepEqual(normalizeOrder(["itch", "lc", "lc", "f95"]), ["lc", "f95"]);
  assert.deepEqual(editableOrder(["ryuugames"]), ["ryuugames", "f95", "lc", "dlsite"]);
  assert.deepEqual(moveSite(["f95", "lc", "dlsite"], "lc", -1), ["lc", "f95", "dlsite"]);
  assert.deepEqual(moveSite(["f95", "lc"], "f95", -1), ["f95", "lc"]);
  assert.equal(orderSummary([]), "Automatic: the site with the tracked version comes first");
  assert.equal(orderSummary(["lc", "f95"]), "LewdCorner, then F95Zone");
  assert.equal(inheritOrderLabel(["lc"]), "Use the library order (LewdCorner)");
});

test("game choices inherit, keep automatic or set their own", () => {
  assert.equal(gameOrderChoice(null), "inherit");
  assert.equal(gameOrderChoice({ order: [] }), "automatic");
  assert.equal(gameOrderChoice({ order: ["lc"] }), "custom");
  assert.equal(gamePurchaseChoice({}), "inherit");
  assert.equal(gamePurchaseChoice({ prefer_purchases: false }), "off");
  assert.equal(gamePolicySummary({ order: ["lc"], prefer_purchases: true }), "Order: LewdCorner · Prefer purchases");
  assert.equal(gamePolicySummary(null), "");
  assert.deepEqual(effectivePolicy({ order: [] }, { order: ["f95"], prefer_purchases: true }), {
    order: [],
    order_from: "game",
    prefer_purchases: true,
    purchases_from: "global",
  });
});

test("equal forum builds follow the game order over the global order, with the same reason each time", () => {
  const game = { latest_site: "both", latest_version: "1.2" };
  const forums = [option("f95", "1.2"), option("lc", "1.2")];
  const policy = effectivePolicy({ order: ["lc"] }, { order: ["f95"] });
  const picker = rankDownloadSites(game, forums, policy);
  const bulk = rankDownloadSites(game, forums, policy);
  assert.equal(picker.ranking.recommended, "lc");
  assert.equal(picker.ranking.reason_code, "game_order");
  assert.deepEqual(picker, bulk);
  const global = rankDownloadSites(game, forums, effectivePolicy(null, { order: ["lc"] }));
  assert.equal(global.ranking.reason, "LewdCorner is the first available site in your download order.");
});

test("a verified unversioned purchase is used for a first download but never replaces an update", () => {
  const prefer = effectivePolicy(null, { prefer_purchases: true });
  const first = rankDownloadSites({ latest_site: "" }, [option("f95"), option("dlsite")], prefer, { purchase: "exact" });
  assert.equal(first.ranking.recommended, "dlsite");
  assert.equal(first.ranking.reason, "Your verified DLsite purchase comes first.");
  const update = rankDownloadSites(
    { latest_site: "f95", latest_version: "1.2" },
    [option("f95", "1.2"), option("dlsite")],
    prefer,
    { purchase: "exact" },
  );
  assert.equal(update.ranking.recommended, "f95");
  assert.match(update.ranking.fallback, /^Your DLsite purchase is not chosen/);
  const related = rankDownloadSites({ latest_site: "" }, [option("f95"), option("dlsite")], prefer, { purchase: "related" });
  assert.equal(related.ranking.recommended, "f95");
  assert.equal(related.sites[1]?.review, "edition_uncertain");
});

test("a lost session or a turned-off preferred site is explained and nothing is turned on", () => {
  const lost = rankDownloadSites({ latest_site: "" }, [option("f95")], effectivePolicy({ prefer_purchases: true }, null), {
    unavailable: { dlsite: "you are not signed in to DLsite" },
  });
  assert.equal(lost.ranking.recommended, "f95");
  assert.equal(lost.ranking.fallback, "No verified DLsite purchase can be used: you are not signed in to DLsite.");
  const off = rankDownloadSites({ latest_site: "both", latest_version: "1" }, [option("f95", "1")], effectivePolicy({ order: ["lc"] }, null), {
    unavailable: { lc: "it is turned off in Settings" },
  });
  assert.deepEqual(off.sites.map((site) => site.site), ["f95"]);
  assert.equal(off.ranking.fallback, "LewdCorner is first in your download order, but it is turned off in Settings.");
});

test("site identity alone cannot verify a build against the target", () => {
  assert.equal(reviewOf("lc", "", "1.1", "both").review, "unknown_version");
  assert.equal(reviewOf("f95", "1.2", "1.1", "f95").review, "different_version");
  assert.equal(reviewOf("ryuugames", "1.1", "1.1", "ryuugames").review, "");
});
