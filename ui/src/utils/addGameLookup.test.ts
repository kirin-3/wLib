// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import type { AddGameLookupResponse, AddGameLookupResult } from "../services/api";
import { lookupOptions, lookupStatus, moveActive, siteTaken } from "./addGameLookup.ts";

const result = (key: string, title: string, sites: string[], library: AddGameLookupResult["library"] = null): AddGameLookupResult => ({
  key,
  title,
  developer: "Dev",
  sites,
  score: 1,
  f95_url: "",
  lc_url: "",
  links: [],
  identities: sites.map((site, n) => ({ key: `${site}:${n + 1}`, site, id: String(n + 1), url: `https://x/${n}` })),
  selected: `${sites[0]}:1`,
  conflict: null,
  library,
});

test("a title search lists one option per result and site, then the title choice", () => {
  const reply: AddGameLookupResponse = {
    success: true,
    kind: "text",
    catalog: "ready",
    results: [result("g:a", "Alpha", ["f95", "steam"]), result("g:b", "Beta", ["dlsite"], { game_id: 4, state: "wishlisted" })],
  };
  const options = lookupOptions(reply, " Alp ");
  assert.deepEqual(options.map((o) => o.kind), ["result", "result", "result", "title"]);
  const steam = options[1];
  assert.equal(steam?.kind === "result" && steam.identityKey, "steam:2");
  assert.equal(options[1]?.detail, "Steam · Dev");
  assert.equal(options[2]?.detail, "DLsite · Dev · On wishlist");
  assert.equal(options[3]?.label, "Use “Alp” as the title");
  assert.equal(lookupStatus(reply, false, "Alp"), "2 catalog matches");
});

test("an exact identity is the only option and an owned or turned-off one is disabled", () => {
  const identity = { key: "dlsite:RJ01", site: "dlsite", id: "RJ01", url: "u", label: "DLsite", enabled: true };
  const found = lookupOptions({ success: true, kind: "identity", identity, existing: null, candidate: null }, "RJ01");
  assert.equal(found.length, 1);
  assert.equal(found[0]?.disabled, false);
  assert.equal(found[0]?.detail, "DLsite · not in the catalog");

  const owned = lookupOptions({ success: true, kind: "identity", identity, existing: { id: 3, title: "Owned" } }, "RJ01");
  assert.equal(owned[0]?.disabled, true);
  assert.equal(owned[0]?.detail, "Already in your library as Owned");

  const off = { success: true, kind: "identity" as const, identity: { ...identity, enabled: false }, error: "DLsite is turned off in Settings." };
  assert.equal(lookupOptions(off, "RJ01")[0]?.disabled, true);
  assert.equal(lookupStatus(off, false, "RJ01"), "DLsite is turned off in Settings.");
});

test("catalog off or loading keeps the title choice and says why", () => {
  const off: AddGameLookupResponse = { success: true, kind: "text", catalog: "off", results: [] };
  assert.deepEqual(lookupOptions(off, "My game").map((o) => o.kind), ["title"]);
  assert.equal(lookupStatus(off, false, "My game"), "The game catalog is off. Enter the details below.");
  const loading: AddGameLookupResponse = { ...off, catalog: "not_ready" };
  assert.match(lookupStatus(loading, false, "x"), /still loading/);
});

test("bookmarks, pastes and errors", () => {
  const bookmark = lookupOptions({ success: true, kind: "bookmark", bookmark: { url: "https://b.example/x", host: "b.example" } }, "b");
  assert.equal(bookmark[0]?.kind, "bookmark");
  const multi = lookupOptions({ success: true, kind: "multi", rows: [{ index: 0, text: "a", kind: "invalid" }] }, "a\nb");
  assert.equal(multi[0]?.label, "Review 1 pasted links");
  assert.deepEqual(lookupOptions({ success: true, kind: "unsupported", error: "No" }, "x"), []);
  assert.equal(lookupStatus({ success: true, kind: "unsupported", error: "Not a game page." }, false, "x"), "Not a game page.");
  assert.equal(lookupStatus(null, true, "x"), "Looking up…");
  assert.equal(lookupStatus(null, false, ""), "");
  assert.deepEqual(lookupOptions({ success: false, error: "x" }, "x"), []);
});

test("arrow keys skip disabled options and wrap", () => {
  const options = lookupOptions({
    success: true,
    kind: "text",
    catalog: "ready",
    results: [result("g:a", "A", ["f95", "lc"])],
  }, "A");
  assert.equal(moveActive(options, -1, 1), 0);
  assert.equal(moveActive(options, 2, 1), 0);
  assert.equal(moveActive(options, 0, -1), 2);
  const disabled = options.map((o, n) => ({ ...o, disabled: n === 1 }));
  assert.equal(moveActive(disabled, 0, 1), 2);
  assert.equal(moveActive([], 0, 1), -1);
});

test("a second identity of the same site is refused", () => {
  const chosen = [{ site: "f95", id: "10" }, { site: "dlsite", id: "RJ01" }];
  assert.equal(siteTaken("f95", "11", chosen), true);
  assert.equal(siteTaken("f95", "10", chosen), false);
  assert.equal(siteTaken("dlsite", "rj01", chosen), false);
  assert.equal(siteTaken("steam", "1", chosen), false);
});
