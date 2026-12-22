// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import { gameCheckLine, updateKeepsText, updateModsNote, type GameCheckInput } from "./gameUpdateStatus.ts";

const NOW = Date.parse("2026-12-22T12:00:00Z");
const TWO_HOURS_AGO = "2026-12-22T10:00:00Z";
const YESTERDAY = "2026-12-21T12:00:00Z";
const base: GameCheckInput = {
  installed: true, canCheck: true, checksOff: false, archived: false,
  version: "0.9.1", latestVersion: "0.9.1", skippedVersion: "", checkedAt: TWO_HOURS_AGO, failedAt: "",
};
const line = (change: Partial<GameCheckInput> = {}) => gameCheckLine({ ...base, ...change }, NOW);

test("a checked game with the latest version is up to date", () => {
  assert.equal(line()?.text, "Up to date · checked 2 hours ago");
  assert.equal(line()?.state, "current");
  assert.match(line()?.title ?? "", /The latest version is 0\.9\.1\./);
  // Another spelling of the same version is no update.
  assert.equal(line({ version: "v0.9.1" })?.state, "current");
});

test("up to date is never claimed without a good check", () => {
  assert.equal(line({ checkedAt: "" })?.text, "No update check yet");
  assert.equal(line({ checkedAt: null, failedAt: undefined })?.state, "never");
  assert.equal(line({ checkedAt: "not a time" })?.state, "never");
  assert.equal(line({ checkedAt: YESTERDAY, failedAt: TWO_HOURS_AGO })?.text, "Last check failed 2 hours ago");
  assert.match(line({ checkedAt: YESTERDAY, failedAt: TWO_HOURS_AGO })?.title ?? "", /The last good check was on /);
  assert.match(line({ checkedAt: "", failedAt: TWO_HOURS_AGO })?.title ?? "", /No earlier check worked\./);
  assert.equal(line({ failedAt: TWO_HOURS_AGO })?.text, "Partly checked 2 hours ago");
  assert.equal(line({ latestVersion: "" })?.text, "Checked 2 hours ago · no version to compare");
  // A check after a failed one counts again.
  assert.equal(line({ failedAt: YESTERDAY })?.state, "current");
});

test("no line where another part of the dialog speaks or nothing is known", () => {
  assert.equal(line({ installed: false }), null);
  assert.equal(line({ canCheck: false }), null);
  assert.equal(line({ checksOff: true }), null);
  assert.equal(line({ latestVersion: "1.0" }), null);
  assert.equal(line({ latestVersion: "1.0", skippedVersion: "1.0" }), null);
  // An update for a game with no installed version is still an update.
  assert.equal(line({ version: "", latestVersion: "1.0" }), null);
});

test("an archived game does not hide a newer version behind a check time", () => {
  assert.equal(line({ archived: true })?.state, "current");
  const hidden = line({ archived: true, latestVersion: "1.0" });
  assert.equal(hidden?.text, "Updates hidden while archived");
  assert.match(hidden?.title ?? "", /latest known version is 1\.0/);
});

test("the footer says what the update keeps and which mods it turns off", () => {
  assert.equal(updateKeepsText(0), "Saves are kept");
  assert.equal(updateKeepsText(1), "Saves are kept. 1 mod will be turned off.");
  assert.equal(updateKeepsText(2), "Saves are kept. 2 mods will be turned off.");
  assert.equal(updateModsNote(0), "");
  assert.equal(updateModsNote(1), "Saves are kept. The update turns off 1 mod. You can turn it on again in the Mods tab.");
  assert.equal(updateModsNote(3), "Saves are kept. The update turns off 3 mods. You can turn them on again in the Mods tab.");
});
