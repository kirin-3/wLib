// SPDX-License-Identifier: GPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import { cardsNeedOriginals, gameCoverSrc, gameCoverError, coverCardSources, coverAnimError, coverVisibleShare, detailCoverFit } from "./gameCover.ts";

const fakeEvent = (src: string) => ({ currentTarget: { getAttribute: () => src } }) as unknown as Event;

test("local cover wins, errors fall back once, replacement is tried afresh", () => {
  const game = { cover_local_url: "http://127.0.0.1:8183/covers/test.png", cover_image_path: "https://example.com/test.jpg" };
  assert.equal(gameCoverSrc(game), game.cover_local_url);
  assert.equal(gameCoverError({} as Event, game), true);
  assert.equal(gameCoverSrc(game), game.cover_image_path);
  assert.equal(gameCoverError({} as Event, game), false);
  assert.equal(gameCoverSrc(game), "");
  assert.equal(gameCoverSrc({ ...game, cover_local_url: "new.png" }), "new.png");
});

test("missing local cover uses remote; empty game uses placeholder", () => {
  assert.equal(gameCoverSrc({ cover_image_path: "remote.png" }), "remote.png");
  assert.equal(gameCoverSrc(null), "");
  assert.equal(gameCoverSrc({}), "");
});


test("cache precedes remote and follows local, with error fallback", () => {
  const game = { cover_local_url: "local-cache-priority.png", cover_cache_url: "cached-priority.png", cover_image_path: "remote-priority.png" };
  assert.equal(gameCoverSrc(game), game.cover_local_url);
  assert.equal(gameCoverError({} as Event, game), true);
  assert.equal(gameCoverSrc(game), game.cover_cache_url);
  assert.equal(gameCoverError({} as Event, game), true);
  assert.equal(gameCoverSrc(game), game.cover_image_path);
});

test("card sources use copies when present and fall back to the original", () => {
  const base = { cover_local_url: "cs-local.gif", cover_image_path: "cs-remote.gif", cover_animated: true };
  assert.deepEqual(coverCardSources({ ...base, cover_animated: false }), { still: "", anim: "", original: "cs-local.gif", frame: false });
  assert.deepEqual(coverCardSources(null), { still: "", anim: "", original: "", frame: false });
  const both = { ...base, cover_card_still_url: "cs-a.still.webp", cover_card_anim_url: "cs-a.anim.webp" };
  assert.deepEqual(coverCardSources(both), { still: "cs-a.still.webp", anim: "cs-a.anim.webp", original: "cs-local.gif", frame: false });
  // Too long for an animated copy: the original plays in the animated layer.
  const stillOnly = { ...base, cover_card_still_url: "cs-b.still.webp" };
  assert.equal(coverCardSources(stillOnly).anim, "cs-local.gif");
  // An animated copy without its still copy is never used.
  assert.deepEqual(coverCardSources({ ...base, cover_animated: false, cover_card_anim_url: "cs-c.anim.webp" }).anim, "");
});

test("failed animated copy falls back to the original; failed still falls back to the original", () => {
  const game = { cover_local_url: "cf-local.gif", cover_card_still_url: "cf.still.webp", cover_card_anim_url: "cf.anim.webp", cover_animated: true };
  coverAnimError(fakeEvent("cf.anim.webp"));
  assert.deepEqual(coverCardSources(game), { still: "cf.still.webp", anim: "cf-local.gif", original: "cf-local.gif", frame: false });
  assert.equal(gameCoverError(fakeEvent("cf.still.webp"), game), true);
  // An animated cover whose still copy failed draws its own still frame.
  assert.deepEqual(coverCardSources(game), { still: "", anim: "cf-local.gif", original: "cf-local.gif", frame: true });
});

test("animated cover without card copies draws a still frame and keeps the animated layer", () => {
  const game = { cover_local_url: "ca-local.webp", cover_animated: true };
  assert.deepEqual(coverCardSources(game), { still: "", anim: "ca-local.webp", original: "ca-local.webp", frame: true });
  assert.equal(coverCardSources({ cover_animated: true }).frame, false);
  assert.equal(coverCardSources({ ...game, cover_card_still_url: "ca.still.webp" }).frame, false);
});

test("a static cover shows its copy and never an animated layer", () => {
  const game = { cover_local_url: "st-local.png", cover_card_still_url: "st.still.webp" };
  const copy = { still: "st.still.webp", anim: "", original: "st-local.png", frame: false };
  assert.deepEqual(coverCardSources(game), copy);
  // Wide cards ask for the original.
  assert.deepEqual(coverCardSources(game, true), { still: "", anim: "", original: "st-local.png", frame: false });
  // A broken copy shows the original.
  const broken = { cover_local_url: "sb-local.png", cover_card_still_url: "sb.still.webp" };
  assert.equal(gameCoverError(fakeEvent("sb.still.webp"), broken), true);
  assert.deepEqual(coverCardSources(broken), { still: "", anim: "", original: "sb-local.png", frame: false });
  // A wide card whose original is broken still has the copy.
  assert.equal(gameCoverError(fakeEvent("st-local.png"), game), false);
  assert.deepEqual(coverCardSources(game, true), { ...copy, original: "" });
});

test("an animated cover keeps its copies on a wide card", () => {
  const game = { cover_local_url: "aw-local.gif", cover_card_still_url: "aw.still.webp", cover_card_anim_url: "aw.anim.webp", cover_animated: true };
  assert.deepEqual(coverCardSources(game, true), coverCardSources(game));
  assert.equal(coverCardSources(game, true).still, "aw.still.webp");
});

test("cards show originals when they are clearly wider than the copy", () => {
  assert.equal(cardsNeedOriginals(250, false), false);
  assert.equal(cardsNeedOriginals(704, false), false);
  assert.equal(cardsNeedOriginals(705, false), true);
  assert.equal(cardsNeedOriginals(500 * 2, false), true);
  // A width near the limit does not switch back and forth.
  assert.equal(cardsNeedOriginals(690, true), true);
  assert.equal(cardsNeedOriginals(690, false), false);
  assert.equal(cardsNeedOriginals(672, true), false);
});

test("LC-hosted cover URLs stay in metadata without being loaded", () => {
  const cover_image_path = "https://attachments.lewdcorner.com/cover.webp";
  assert.equal(gameCoverSrc({ cover_image_path }), "");
  assert.equal(gameCoverSrc({ cover_image_path, cover_local_url: "local-cover.png" }), "local-cover.png");
  const attachment = "https://lewdcorner.com/attachments/cover-webp.891912/";
  assert.equal(gameCoverSrc({ cover_image_path: attachment }), "");
  assert.equal(gameCoverSrc({ cover_image_path: attachment, cover_cache_url: "http://127.0.0.1:8183/covers/cache/a.webp" }), "http://127.0.0.1:8183/covers/cache/a.webp");
});

test("the 16:9 details frame fills with wide covers and shows box art whole", () => {
  const share = (width: number, height: number) => Math.round(coverVisibleShare(width, height) * 100);
  assert.deepEqual([share(1600, 900), share(800, 600), share(500, 500), share(600, 800)], [100, 75, 56, 42]);
  assert.deepEqual(
    [[1600, 900], [800, 600], [1280, 640], [500, 500], [600, 800], [1500, 400]].map(([w, h]) => detailCoverFit(w!, h!)),
    ["cover", "cover", "cover", "contain", "contain", "contain"],
  );
  // The size is not known yet.
  assert.equal(detailCoverFit(0, 0), "cover");
});
