// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { siteSwitches, sitesOffSummary, withSiteOn } from "./sourceSites.ts";
import { librarySourceOptions } from "./libraryGames.ts";

const providers = [
  { id: "ryuugames", display_name: "Ryuugames" },
  { id: "f95", display_name: "F95Zone" },
  { id: "vndb", display_name: "VNDB" },
  { id: "lc", display_name: "LewdCorner" },
  { id: "dlsite", display_name: "DLsite" },
  { id: "itch", display_name: "itch.io" },
  { id: "steam", display_name: "Steam" },
  { id: "animesharing", display_name: "Anime-Sharing" },
  { id: "fanza", display_name: "FANZA" },
];

test("one switch per known site in provider order", () => {
  assert.deepEqual(siteSwitches(providers).map((item) => item.id), [
    "f95",
    "lc",
    "dlsite",
    "vndb",
    "ryuugames",
    "steam",
    "itch",
    "animesharing",
  ]);
  assert.match(siteSwitches(providers).find((item) => item.id === "vndb")?.help ?? "", /Completed or Cancelled/);
  assert.ok(siteSwitches(providers).every((item) => item.help.length > 0));
});

test("a switch adds or removes its site and keeps provider order", () => {
  assert.deepEqual(withSiteOn([], "vndb", false), ["vndb"]);
  assert.deepEqual(withSiteOn(["vndb"], "f95", false), ["f95", "vndb"]);
  assert.deepEqual(withSiteOn(["f95", "vndb"], "f95", true), ["vndb"]);
  assert.deepEqual(withSiteOn(["vndb"], "vndb", true), []);
});

test("the summary names the sites turned off", () => {
  assert.equal(sitesOffSummary([], providers), "");
  assert.equal(sitesOffSummary(["vndb", "dlsite"], providers), "DLsite and VNDB");
});

test("the Library source filter hides sites that are off unless in use", () => {
  assert.deepEqual(librarySourceOptions(["dlsite", "itch"]).map((item) => item.key), ["f95", "lc", "vndb", "ryuugames", "steam", "animesharing", "none"]);
  assert.deepEqual(librarySourceOptions(["dlsite"], ["dlsite"]).map((item) => item.key), ["f95", "lc", "dlsite", "vndb", "ryuugames", "steam", "itch", "animesharing", "none"]);
});
