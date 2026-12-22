// SPDX-License-Identifier: GPL-3.0-or-later
import { test } from "node:test";
import assert from "node:assert/strict";
import type { DownloadAccounts } from "../services/api";
import { accountsSummary, catalogGroupSummary, loadingSummary, sitesSummary, torrentsSummary, type AccountsState, type SitesState } from "./settingsSummary.ts";

const accounts = (connected: string[] = [], expired = false): DownloadAccounts => ({
  success: true,
  pixeldrain: { connected: connected.includes("pixeldrain"), username: "" },
  mega: { connected: connected.includes("mega"), email: "" },
  rpdl: { connected: connected.includes("rpdl"), username: "" },
  dlsite: { connected: connected.includes("dlsite"), expired, purchases: 0, read_at: "" },
});
const state = (patch: Partial<AccountsState> = {}): AccountsState =>
  ({ accounts: accounts(), failedToLoad: false, unfinished: [], failed: [], megaNeedsCode: false, dlsiteOff: false, ...patch });

test("a group names no value before it is read", () => {
  assert.equal(loadingSummary(true, false), null);
  // A later failure of a group that loaded keeps its last value.
  assert.equal(loadingSummary(true, true), null);
  assert.deepEqual(loadingSummary(false, false), { text: "Checking…", attention: false });
  assert.deepEqual(loadingSummary(false, true), { text: "Could not load", attention: true });
});

test("accounts: count, loading and a load failure", () => {
  assert.deepEqual(accountsSummary(state({ accounts: null })), { text: "Checking…", attention: false });
  assert.deepEqual(accountsSummary(state({ accounts: null, failedToLoad: true })), { text: "Could not load", attention: true });
  assert.equal(accountsSummary(state()).text, "No accounts connected");
  assert.equal(accountsSummary(state({ accounts: accounts(["mega"]) })).text, "1 account connected");
  assert.equal(accountsSummary(state({ accounts: accounts(["mega", "dlsite"]) })).text, "2 accounts connected");
  // DLsite off: its row does not show, so it does not count.
  assert.equal(accountsSummary(state({ accounts: accounts(["mega", "dlsite"]), dlsiteOff: true })).text, "1 account connected");
});

test("accounts: a closed group never hides an open or failed sign-in", () => {
  assert.deepEqual(accountsSummary(state({ accounts: accounts([], true) })), { text: "DLsite sign-in expired", attention: true });
  assert.equal(accountsSummary(state({ accounts: accounts([], true), dlsiteOff: true })).attention, false);
  assert.equal(accountsSummary(state({ unfinished: ["rpdl"], accounts: accounts(["mega"]) })).text, "RPDL is not connected yet · 1 account connected");
  assert.equal(accountsSummary(state({ unfinished: ["pixeldrain", "rpdl"], failed: ["rpdl"] })).text, "RPDL did not connect");
  assert.equal(accountsSummary(state({ megaNeedsCode: true })).text, "MEGA needs your code");
  // The user emptied the form after a failure: nothing is open any more.
  assert.equal(accountsSummary(state({ failed: ["rpdl"] })).attention, false);
});

test("torrents: the seeding choice, or the client that gets them", () => {
  assert.equal(torrentsSummary(false, false, "ask", "").text, "Checking…");
  assert.deepEqual(torrentsSummary(false, true, "ask", ""), { text: "Could not load", attention: true });
  assert.equal(torrentsSummary(true, false, "ask", "").text, "Ask each time");
  assert.equal(torrentsSummary(true, false, "never", " ").text, "Never seed");
  assert.equal(torrentsSummary(true, false, "never", "/watch").text, "Sent to your torrent client");
});

test("sites: how many are on, and what needs attention", () => {
  const sites = (patch: Partial<SitesState> = {}): SitesState =>
    ({ loaded: true, failed: false, sites: ["f95", "lc", "vndb"], off: [], problems: [], overridden: false, ...patch });
  assert.equal(sitesSummary(sites({ loaded: false })).text, "Checking…");
  assert.equal(sitesSummary(sites({ loaded: false, failed: true })).text, "Could not load");
  assert.equal(sitesSummary(sites()).text, "3 of 3 on");
  assert.equal(sitesSummary(sites({ off: ["vndb"] })).text, "2 of 3 on");
  assert.equal(sitesSummary(sites({ overridden: true })).text, "3 of 3 on · not used on this device");
  assert.deepEqual(sitesSummary(sites({ problems: ["lc"] })), { text: "LewdCorner needs attention · 3 of 3 on", attention: true });
  assert.equal(sitesSummary(sites({ problems: ["f95", "lc"] })).text, "2 sites need attention · 3 of 3 on");
});

test("catalog: on, off, waiting or failed", () => {
  assert.equal(catalogGroupSummary(null).text, "Checking…");
  assert.equal(catalogGroupSummary({ success: false, error: "x" }).text, "Could not load");
  assert.equal(catalogGroupSummary({ success: true, enabled: false }).text, "Off");
  assert.equal(catalogGroupSummary({ success: true, enabled: true, installed: false, checking: true }).text, "Downloading…");
  assert.equal(catalogGroupSummary({ success: true, enabled: true, installed: false }).text, "Not downloaded yet");
  assert.equal(catalogGroupSummary({ success: true, enabled: true, installed: true }).text, "On");
  assert.deepEqual(catalogGroupSummary({ success: true, enabled: true, installed: true, last_error: "timeout" }), { text: "Last check failed", attention: true });
});
