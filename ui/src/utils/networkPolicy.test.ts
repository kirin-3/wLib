// SPDX-License-Identifier: GPL-3.0-or-later
import { describe, it } from "node:test";
import assert from "node:assert/strict";

import {
  declinedNetworkResult,
  effectiveSourcesOff,
  isLocalMediaUrl,
  isLocalOnly,
  isRemoteMediaAllowed,
  localOnlyConfirmPrompt,
  needsNetworkConfirm,
  networkConfirmAction,
  providerForMediaUrl,
  setNetworkPolicyState,
} from "./networkPolicy.ts";
import { coverCardSources, gameCoverSrc } from "./gameCover.ts";
import { displayScreenshots, screenshotUrls } from "./screenshots.ts";
import { discoverCoverUrl } from "./discoverView.ts";

describe("networkPolicy", () => {
  it("computes effective sources off with inheritance and empty override", () => {
    assert.deepEqual(effectiveSourcesOff(["f95", "lc"], false, []), ["f95", "lc"]);
    assert.deepEqual(effectiveSourcesOff(["f95", "lc"], true, []), []);
    assert.deepEqual(effectiveSourcesOff(["f95"], true, ["steam", "vndb"]), ["steam", "vndb"]);
  });

  it("classifies local vs remote URLs and provider hosts", () => {
    assert.equal(isLocalMediaUrl("http://127.0.0.1:8183/covers/a.jpg"), true);
    assert.equal(isLocalMediaUrl("http://localhost:5173/icon.png"), true);
    assert.equal(isLocalMediaUrl("data:image/png;base64,AAA"), true);
    assert.equal(isLocalMediaUrl("https://preview.f95zone.to/a.jpg"), false);

    assert.equal(providerForMediaUrl("https://preview.f95zone.to/a.jpg"), "f95");
    assert.equal(providerForMediaUrl("https://img.dlsite.jp/work.jpg"), "dlsite");
    assert.equal(providerForMediaUrl("https://shared.fastly.steamstatic.com/a.jpg"), "steam");
    assert.equal(providerForMediaUrl("https://t.vndb.org/cv/1.jpg"), "vndb");
    assert.equal(providerForMediaUrl("https://example.com/pic.png"), "");
    assert.equal(providerForMediaUrl("HTTPS://preview.f95zone.to./a"), "f95");
    for (const url of ["//example.org/a", "\\\\example.org\\a", "HTTPS://example.org/a", "file://example.org/share/a"]) {
      assert.equal(isLocalMediaUrl(url), false, url);
    }
    for (const url of ["//localhost/a", "file:///tmp/a", "icons/a", "blob:http://localhost/a"]) {
      assert.equal(isLocalMediaUrl(url), true, url);
    }
  });

  it("blocks remote media under Local only or disabled providers while keeping local URLs", () => {
    setNetworkPolicyState({ localOnly: false, sitesOff: [] });
    assert.equal(isLocalOnly(), false);
    assert.equal(isRemoteMediaAllowed("https://preview.f95zone.to/a.jpg"), true);

    setNetworkPolicyState({ localOnly: false, sitesOff: ["f95"] });
    assert.equal(isRemoteMediaAllowed("https://preview.f95zone.to/a.jpg"), false);
    assert.equal(isRemoteMediaAllowed("https://t.vndb.org/cv/1.jpg"), true);
    assert.equal(isRemoteMediaAllowed("http://127.0.0.1:8183/covers/cache/a.jpg"), true);

    setNetworkPolicyState({ localOnly: true, sitesOff: [] });
    assert.equal(isLocalOnly(), true);
    assert.equal(isRemoteMediaAllowed("https://t.vndb.org/cv/1.jpg"), false);
    assert.equal(isRemoteMediaAllowed("https://example.com/pic.png"), false);
    assert.equal(isRemoteMediaAllowed("http://127.0.0.1:8183/covers/cache/a.jpg"), true);

    setNetworkPolicyState({ localOnly: false, sitesOff: [] });
  });

  it("builds a clear one-time confirmation prompt", () => {
    const prompt = localOnlyConfirmPrompt("catalog check");
    assert.match(prompt.title, /Allow network access once/i);
    assert.match(prompt.message, /catalog check/);
    assert.match(prompt.message, /Local only stays on/);
  });

  it("recognises a held explicit action and the cancelled result", () => {
    const held = { success: false, error: "Local only is enabled.", error_code: "local_only_confirm", network_action: "download retry" };
    assert.equal(needsNetworkConfirm(held), true);
    assert.equal(needsNetworkConfirm({ success: false, error_code: "provider_disabled" }), false);
    assert.equal(needsNetworkConfirm({ success: true, error_code: "local_only_confirm" }), false);
    assert.equal(needsNetworkConfirm(null), false);
    assert.equal(networkConfirmAction(held, "download"), "download retry");
    assert.equal(networkConfirmAction({ success: false }, "download"), "download");

    const declined = declinedNetworkResult({ ...held, sites: ["f95"] });
    assert.equal(declined.success, false);
    assert.equal(declined.error_code, "local_only_declined");
    assert.match(declined.error, /Local only stays on/);
    assert.deepEqual(declined.sites, ["f95"]);
    assert.equal(needsNetworkConfirm(declined), false);
  });

  it("covers, screenshots and Discover covers have no live fallback under Local only", () => {
    const game = {
      cover_local_url: "",
      cover_cache_url: "",
      cover_image_path: "https://attachments.f95zone.to/2023/01/a.jpg",
    };
    const cached = { ...game, cover_cache_url: "http://127.0.0.1:8183/covers/cache/a.jpg" };
    const shots = [screenshotUrls("https://attachments.f95zone.to/2023/01/s.jpg"), screenshotUrls("http://127.0.0.1:8183/lc-images/k")];

    setNetworkPolicyState({ localOnly: false, sitesOff: [] });
    assert.equal(gameCoverSrc(game), game.cover_image_path);
    assert.equal(displayScreenshots(shots).length, 2);
    assert.equal(discoverCoverUrl("https://attachments.f95zone.to/2023/01/a.jpg"), "https://preview.f95zone.to/2023/01/a.jpg");

    // Cold: an uncached remote cover gives the placeholder; warm: the local copy still shows.
    setNetworkPolicyState({ localOnly: true, sitesOff: [] });
    assert.equal(gameCoverSrc(game), "");
    assert.equal(gameCoverSrc(cached), cached.cover_cache_url);
    assert.equal(coverCardSources(game).original, "");
    assert.deepEqual(displayScreenshots(shots).map((shot) => shot.full), ["http://127.0.0.1:8183/lc-images/k"]);
    assert.equal(discoverCoverUrl("https://t.vndb.org/cv/1.jpg"), "");

    // A turned-off site gives no images even with automatic requests allowed.
    setNetworkPolicyState({ localOnly: false, sitesOff: ["vndb"] });
    assert.equal(discoverCoverUrl("https://t.vndb.org/cv/1.jpg"), "");
    assert.equal(gameCoverSrc(game), game.cover_image_path);

    setNetworkPolicyState({ localOnly: false, sitesOff: [] });
  });
});

it("blocks remote media during setup without changing the stored Local only choice", () => {
  setNetworkPolicyState({ setupHold: true, localOnly: false, sitesOff: [] });
  assert.equal(isLocalOnly(), false);
  assert.equal(isRemoteMediaAllowed("https://example.org/cover.jpg"), false);
  assert.equal(isRemoteMediaAllowed("data:image/png;base64,AA=="), true);
  setNetworkPolicyState({ setupHold: false });
  assert.equal(isRemoteMediaAllowed("https://example.org/cover.jpg"), true);
});
