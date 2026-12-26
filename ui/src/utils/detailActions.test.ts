// SPDX-License-Identifier: GPL-3.0-or-later
import { test } from "node:test";
import assert from "node:assert/strict";
import { footerAction, initialMoreMenuItem, isUpdateShortcut, moreMenuItems, updateKind, type FooterActionInput, type MoreMenuInput } from "./detailActions.ts";
import { integrationsSummary } from "./launchIntegrations.ts";

const f95 = { url: "https://f95zone.to/threads/1/", site: "f95", label: "F95 thread" };
const lc = { url: "https://lewdcorner.com/threads/2/", site: "lc", label: "LC thread" };
const base: MoreMenuInput = {
  primaryPage: f95,
  otherPages: [lc],
  canCheckUpdates: true,
  checkingUpdates: false,
  hasFiles: true,
  folder: "/games/demo/",
  deleting: false,
  moving: false,
};

test("safe actions come first, then a separator and the file actions", () => {
  const items = moreMenuItems(base);
  assert.deepEqual(items.map((item) => item.label), [
    "Check for updates",
    "Stop checking for updates",
    "Copy F95 thread link",
    "Open LC thread",
    "Copy LC thread link",
    "Open folder",
    "Move…",
    "Uninstall…",
    "Remove from library",
  ]);
  assert.deepEqual(items.filter((item) => item.separatorBefore).map((item) => item.id), ["move"]);
  assert.deepEqual(items.filter((item) => item.danger).map((item) => item.id), ["uninstall", "remove"]);
  assert.equal(initialMoreMenuItem(items)?.id, "check-updates");
});

test("an update that can start comes first and takes the first focus", () => {
  const items = moreMenuItems({ ...base, update: { kind: "download", version: "0.9.1" } });
  assert.deepEqual(items.slice(0, 2).map((item) => item.label), ["Download update 0.9.1", "Check for updates"]);
  assert.deepEqual(initialMoreMenuItem(items)?.action, { kind: "update" });
  assert.equal(moreMenuItems({ ...base, update: { kind: "install", version: "2.0" } })[0]?.label, "Install update 2.0 from archive…");
  assert.equal(moreMenuItems({ ...base, update: { kind: "install-ready", version: "2.0" } })[0]?.label, "Install update 2.0");
  // Nothing else in the menu changes.
  assert.deepEqual(items.slice(1), moreMenuItems(base));
});

test("a finished download of the update is installed, not downloaded again", () => {
  assert.equal(updateKind({ canDownload: true, downloadReady: true }), "install-ready");
  assert.equal(updateKind({ canDownload: false, downloadReady: true }), "install-ready");
  assert.equal(updateKind({ canDownload: true, downloadReady: false }), "download");
  assert.equal(updateKind({ canDownload: false, downloadReady: false }), "install");
});

test("Alt+U is the update shortcut; AltGr and Ctrl+Alt type letters", () => {
  const key = (extra: Partial<KeyboardEvent> = {}, altGraph = false) => isUpdateShortcut({
    key: "u", altKey: true, ctrlKey: false, metaKey: false, shiftKey: false, getModifierState: (name: string) => altGraph && name === "AltGraph", ...extra,
  });
  assert.equal(key(), true);
  assert.equal(key({ key: "U" }), true);
  assert.equal(key({ altKey: false }), false);
  assert.equal(key({ ctrlKey: true }), false);
  assert.equal(key({ metaKey: true }), false);
  assert.equal(key({ shiftKey: true }), false);
  assert.equal(key({ key: "i" }), false);
  assert.equal(key({}, true), false);
});

test("the footer has one main action for each state, and a reason when it is off", () => {
  const state = { backingUpSaves: false, installed: true, running: false };
  const of = (extra: Partial<FooterActionInput>) => footerAction({ ...state, ...extra });
  const menu = (extra: Partial<FooterActionInput>) => of(extra).menu.map((item) => item.label);
  assert.equal(of({}).label, "Play");
  assert.equal(of({}).blockedReason, undefined);
  assert.equal(of({ running: true }).label, "Stop");
  assert.match(of({ backingUpSaves: true }).blockedReason ?? "", /backing up the saves/);

  // Not installed, with a site to download from.
  const download = { installed: false, canDownload: true };
  assert.equal(of(download).label, "Download game");
  assert.deepEqual(menu(download), ["Install from archive…", "Choose executable…"]);
  // The button stays while its download runs, and says why it is off.
  assert.equal(of({ ...download, downloadBlockedReason: "Downloading 12%" }).blockedReason, "Downloading 12%");
  assert.equal(of({ ...download, downloadReady: true }).label, "Install game");

  // Not installed and nothing to download: a title-only game, a store game.
  assert.equal(of({ installed: false }).label, "Install from archive…");
  assert.deepEqual(menu({ installed: false }), ["Choose executable…"]);

  // The file of the executable is gone.
  const missing = { exeMissing: true };
  assert.equal(of(missing).label, "Choose executable…");
  assert.equal(of(missing).hint, "The game file was not found");
  assert.deepEqual(menu(missing), ["Install from archive…"]);
  assert.deepEqual(menu({ ...missing, canDownload: true }), ["Download again", "Install from archive…"]);
  assert.equal(of({ ...missing, canDownload: true, downloadBlockedReason: "Queued" }).menu[0]?.disabledReason, "Queued");
  // The update button beside it already gets the game.
  assert.deepEqual(menu({ ...missing, canDownload: true, hasUpdate: true }), []);
  // A game that runs or backs up its saves is there.
  assert.equal(of({ ...missing, running: true }).label, "Stop");
  assert.equal(of({ ...missing, backingUpSaves: true }).id, "backup");
});

test("a running check shows progress and is not the first focus", () => {
  const items = moreMenuItems({ ...base, checkingUpdates: true });
  assert.equal(items[0]?.label, "Checking for updates…");
  assert.equal(items[0]?.disabled, true);
  assert.equal(initialMoreMenuItem(items)?.id, "toggle-checks");
});

test("Open folder opens the game folder and needs a folder", () => {
  const item = moreMenuItems(base).find((entry) => entry.id === "open-folder");
  assert.deepEqual(item?.action, { kind: "open-folder", path: "/games/demo/" });
  assert.equal(item?.danger, undefined);
  assert.equal(moreMenuItems({ ...base, folder: "" }).some((entry) => entry.id === "open-folder"), false);
  assert.equal(moreMenuItems({ ...base, hasFiles: false }).some((entry) => entry.id === "open-folder"), false);
});

test("a wishlisted game has no Open folder, Move or Uninstall", () => {
  const items = moreMenuItems({ ...base, hasFiles: false, otherPages: [] });
  assert.deepEqual(items.map((item) => item.id), ["check-updates", "toggle-checks", "copy-f95", "remove"]);
  assert.equal(items[3]?.separatorBefore, true);
});

test("Uninstall never takes the first focus", () => {
  const items = moreMenuItems({ ...base, primaryPage: undefined, otherPages: [], canCheckUpdates: false, folder: "" });
  assert.equal(items[0]?.id, "move");
  assert.equal(items[0]?.separatorBefore, false);
  assert.equal(initialMoreMenuItem(items)?.id, "move");
  const moving = moreMenuItems({ ...base, primaryPage: undefined, otherPages: [], canCheckUpdates: false, folder: "", moving: true });
  assert.equal(initialMoreMenuItem(moving), undefined);
  assert.equal(moving[0]?.title, "This game is being moved. Wait for the move to finish.");
  const copying = moreMenuItems({ ...base, primaryPage: undefined, otherPages: [], canCheckUpdates: false, folder: "", moving: true, copying: true });
  assert.equal(copying[0]?.title, "This game is being copied. Wait for the copy to finish, or cancel it.");
  const removeOnly = moreMenuItems({ ...base, primaryPage: undefined, otherPages: [], canCheckUpdates: false, hasFiles: false });
  assert.equal(initialMoreMenuItem(removeOnly), undefined);
});

test("the Integrations summary names what is set", () => {
  const none = { steamShown: null, toolsShown: null, beforeLaunch: "", afterExit: "", commandsUnderReview: false };
  assert.equal(integrationsSummary(none), "Nothing set");
  assert.equal(integrationsSummary({ ...none, steamShown: false, toolsShown: 0 }), "Nothing set");
  assert.equal(integrationsSummary({ ...none, steamShown: true, toolsShown: 1 }), "Shown in Steam · 1 custom tool");
  assert.equal(integrationsSummary({ ...none, toolsShown: 3, beforeLaunch: "mount" }), "3 custom tools · Before launch command");
  assert.equal(integrationsSummary({ ...none, afterExit: "sync" }), "After exit command");
  assert.equal(integrationsSummary({ ...none, beforeLaunch: "a", afterExit: "b" }), "Before launch and after exit commands");
  assert.equal(integrationsSummary({ ...none, beforeLaunch: "a", commandsUnderReview: true }), "Commands wait for review");
  assert.equal(integrationsSummary({ ...none, beforeLaunch: "  ", commandsUnderReview: true }), "Nothing set");
});

test("without a source only resuming is available", () => {
  const input = { ...base, canCheckUpdates: false };
  assert.equal(moreMenuItems(input).some(item => item.id === "toggle-checks"), false);
  assert.equal(moreMenuItems({ ...input, checksOff: true })[0]?.label, "Resume update checks");
});
