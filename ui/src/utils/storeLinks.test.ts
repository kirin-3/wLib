// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import { extensionAddQuery, extensionGameId, extensionOpenQuery, gamePage, libraryOpenQuery, readQueryScreenshots, readStoreLinks, storeLabel } from "./storeLinks.ts";
const link = {source:"vndb", id:"v1", url:"https://vndb.org/v1"};
test("extension link-only import and game-ID open survive query transport", () => {
  const query = extensionAddQuery({title:"Novel", links:[link], tags:["Fantasy"]});
  assert.equal(query.f95url, "");
  assert.deepEqual(readStoreLinks(query.links), [link]);
  assert.deepEqual(extensionOpenQuery({gameId:12}), {action:"open", f95url:"", gameId:"12"});
  assert.equal(extensionGameId(["12"]), 12);
  for (const invalid of ["0", "-1", "1.5", "NaN", "1e3", "9007199254740992"]) assert.equal(extensionGameId(invalid), undefined);
});
test("library open requests identify store-link-only games by id", () => {
  // A game with no F95 thread must still be openable from the Updates page.
  const storeOnly = libraryOpenQuery({ id: 30, f95_url: "" });
  assert.deepEqual(storeOnly, { action: "open", f95url: "", gameId: "30" });
  assert.equal(extensionGameId(storeOnly.gameId), 30);
  // Games with a thread keep it for older handlers, and the id wins in the library.
  assert.deepEqual(libraryOpenQuery({ id: 31, f95_url: "https://f95zone.to/threads/normal.31/" }), {
    action: "open",
    f95url: "https://f95zone.to/threads/normal.31/",
    gameId: "31",
  });
});
test("Anime-Sharing links survive extension import with their site label", () => {
  const animeSharing = { source: "animesharing", id: "500", url: "https://www.anime-sharing.com/threads/500/" };
  const fanza = { source: "fanza", id: "d_123456", url: "https://www.dmm.co.jp/dc/doujin/-/detail/=/cid=d_123456/" };
  const links = [animeSharing, fanza];
  assert.deepEqual(readStoreLinks(links), links);
  assert.deepEqual(readStoreLinks(extensionAddQuery({ title: "Game", links }).links), links);
  assert.equal(storeLabel("animesharing"), "Anime-Sharing");
});
test("links reject unsafe URLs, invalid values and duplicates", () => {
  assert.deepEqual(readStoreLinks([link, link, { ...link, url:"javascript:alert(1)"}, null]), [link]);
  assert.deepEqual(readStoreLinks("bad JSON"), []);
  assert.equal(gamePage({links:[link]})?.url, link.url);
  assert.equal(gamePage({f95_url:"https://f95zone.to/threads/1/", links:[link]})?.url, "https://f95zone.to/threads/1/");
  assert.equal(gamePage({}), undefined);
});

test("LC thread identity survives extension add and takes priority over store links", () => {
  const lc = "https://lewdcorner.com/threads/123/";
  const f95 = "https://f95zone.to/threads/456/";
  const query = extensionAddQuery({ lc_url: lc, lc_suggested: lc, title: "Game", thread_completed: false });
  assert.equal(query.lcurl, lc);
  assert.equal(query.lcSuggested, lc);
  const partners = extensionAddQuery({
    url: f95,
    title: "Game",
    f95_suggested: f95,
    suggested_links: [link],
  });
  assert.equal(partners.f95Suggested, f95);
  assert.deepEqual(JSON.parse(partners.suggestedLinks ?? "[]"), [link]);
  assert.equal(extensionAddQuery({ url: f95, title: "Game" }).suggestedLinks, undefined);
  assert.equal(query.threadCompleted, "false");
  assert.equal(gamePage({ f95_url: f95, lc_url: lc, links: [link] })?.url, f95);
  assert.equal(gamePage({ lc_url: lc, links: [link] })?.url, lc);
  assert.deepEqual(readStoreLinks([{ source: "other", id: lc, url: lc }]), []);
});

test("LC page screenshots travel through the add query", () => {
  const shots = ["https://lewdcorner.com/attachments/a-png.1/", "https://lewdcorner.com/attachments/b-png.2/"];
  const query = extensionAddQuery({ lc_url: "https://lewdcorner.com/threads/123/", screenshots: shots });
  assert.deepEqual(readQueryScreenshots(query.screenshots), shots);
  assert.equal(extensionAddQuery({ url: "https://f95zone.to/threads/1/", screenshots: shots }).screenshots, undefined);
  assert.deepEqual(readQueryScreenshots("not json"), []);
  assert.deepEqual(readQueryScreenshots(JSON.stringify(["http://x/", 3, "https://ok/"])), ["https://ok/"]);
});

test("original_title travels through extensionAddQuery when set", () => {
  const query = extensionAddQuery({
    title: "Summer Witches!",
    original_title: "なつまじょ！",
    links: [{ source: "dlsite", id: "RJ01609862", url: "https://www.dlsite.com/maniax/work/=/product_id/RJ01609862.html" }],
  });
  assert.equal(query.title, "Summer Witches!");
  assert.equal(query.originalTitle, "なつまじょ！");
  assert.equal(extensionAddQuery({ title: "JP only", original_title: "" }).originalTitle, undefined);
});

test("page labels and update-site overrides follow the game's own links", () => {
  const f95 = "https://f95zone.to/threads/123/";
  const lc = "https://lewdcorner.com/threads/456/";
  const game = { f95_url: f95, lc_url: lc, primary_source: "lc" };
  assert.deepEqual(gamePage(game), { url: lc, site: "lc", label: "LC thread" });
  assert.equal(gamePage({ ...game, lc_mode: "off" })?.url, f95);
  assert.equal(gamePage(game, "f95")?.url, f95);
  assert.equal(gamePage(game, "both")?.url, lc);
  assert.equal(gamePage({ links: [{ ...link, source: "dlsite" }] })?.label, "DLsite page");
  assert.equal(gamePage({ links: [{ ...link, source: "steam" }] })?.label, "store page");
});

test("personal bookmarks never infer a primary game page", () => {
  const bookmarkOnly = {
    f95_url: "",
    lc_url: "",
    links: [],
    personal_bookmarks: [
      { label: "Creator blog", url: "https://indie.example/blog#post" },
      { label: "Wiki", url: "https://wiki.example/game" },
    ],
  };
  assert.equal(gamePage(bookmarkOnly), undefined);
});
