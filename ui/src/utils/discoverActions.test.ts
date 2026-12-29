// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import {
  discardAfterPickerClose,
  discoverActions,
  discoverDate,
  discoverEntryTitle,
  discoverFocusAfterWishlist,
  discoverLoadError,
  discoverRatingNote,
  discoverUpdate,
  pickerRecord,
  type DiscoverLibraryRecord,
} from "./discoverActions.ts";

const installedRow = (fields: Partial<DiscoverLibraryRecord> = {}): DiscoverLibraryRecord => ({
  exe_path: "/games/echo/game.exe",
  version: "0.4",
  latest_version: "",
  skipped_version: "",
  play_status: "Playing",
  ...fields,
});

test("the rating note names F95, the review count and the thread's own rating, in short words", () => {
  assert.equal(discoverRatingNote({ wrating: 4.1, rating: 4.3, rating_count: 1234 }), "F95, adjusted for 1,234 reviews (thread: 4.3)");
  assert.equal(discoverRatingNote({ wrating: 3.4, rating: 4, rating_count: 1 }), "F95, adjusted for 1 review (thread: 4.0)");
  assert.equal(discoverRatingNote({ wrating: null, rating: 4.3, rating_count: null }), "F95, review count not known yet");
});

test("a Found on row shows the site's title only when it is not the dialog's title", () => {
  assert.equal(discoverEntryTitle("Summer Night 3", "Summer Night 3"), "");
  assert.equal(discoverEntryTitle("  summer  night 3 ", "Summer Night 3"), "");
  assert.equal(discoverEntryTitle("", "Summer Night 3"), "");
  assert.equal(discoverEntryTitle("プレビューのゲーム", "Summer Night 3"), "プレビューのゲーム");
  assert.equal(discoverEntryTitle("Summer Night 3: Remastered", "Summer Night 3"), "Summer Night 3: Remastered");
});

test("a game not in the library offers Add to wishlist and Download game, and says Download adds it", () => {
  const actions = discoverActions({ library: null, download: { available: true, reason: "" } });
  assert.equal(actions.wishlist, true);
  assert.deepEqual(actions.download, {
    shown: true,
    enabled: true,
    kind: "first",
    label: "Download game",
    note: "Adds the game to your library once the download starts.",
    reason: "",
  });
  assert.equal(actions.openInLibrary, false);
  assert.equal(actions.libraryLabel, "");
});

test("an owned DLsite work offers Download game like a forum thread", () => {
  const actions = discoverActions({
    library: null,
    download: { available: true, reason: "", site: "dlsite", identities: ["dlsite:RJ01"] },
  });
  assert.equal(actions.download.shown, true);
  assert.equal(actions.download.enabled, true);
  assert.equal(actions.download.label, "Download game");
});

test("a DLsite or VNDB game without a purchase offers Add to wishlist and no Download", () => {
  const actions = discoverActions({ library: null, download: { available: false, reason: "" } });
  assert.equal(actions.wishlist, true);
  assert.equal(actions.download.shown, false);
  assert.equal(actions.download.note, "");
});

test("an LC Plus thread without LC Plus shows a disabled Download that explains LC Plus", () => {
  const actions = discoverActions({ library: null, download: { available: false, reason: "Needs LC Plus", download_code: "lc_plus" } });
  assert.equal(actions.download.shown, true);
  assert.equal(actions.download.enabled, false);
  assert.equal(actions.download.note, "");
  assert.match(actions.download.reason, /^Needs LC Plus, LewdCorner's paid membership/);
  assert.match(actions.download.reason, /set LC Plus to Yes in Settings\.$/);
  // A reason the frontend does not know shows as the backend wrote it.
  assert.equal(discoverActions({ library: null, download: { available: false, reason: "Other" } }).download.reason, "Other");
});

test("a library game uses Wishlisted for wishlist and In library otherwise", () => {
  const wishlisted = discoverActions({ library: { game_id: 4, state: "wishlisted" }, download: { available: true, reason: "" } });
  assert.equal(wishlisted.wishlist, false);
  assert.equal(wishlisted.openInLibrary, true);
  assert.equal(wishlisted.libraryLabel, "Wishlisted");
  assert.equal(wishlisted.download.label, "Download game");
  assert.equal(wishlisted.download.kind, "first");
  assert.equal(wishlisted.download.note, "");
  assert.equal(wishlisted.update, null);
  const ownedPathless = discoverActions(
    { library: { game_id: 5, state: "in_library" }, download: { available: true, reason: "" } },
    { exe_path: "", version: "0.4", latest_version: "0.5", skipped_version: "", play_status: "Completed" },
  );
  assert.equal(ownedPathless.libraryLabel, "In library");
  assert.equal(ownedPathless.openInLibrary, true);
  assert.equal(ownedPathless.wishlist, false);
  assert.equal(ownedPathless.download.label, "Download game");
  assert.equal(ownedPathless.download.kind, "first");
  assert.equal(ownedPathless.update, null);
  const installed = discoverActions({ library: { game_id: 4, state: "installed" }, download: { available: true, reason: "" } });
  assert.equal(installed.libraryLabel, "In library");
  assert.equal(installed.download.note, "");
});

test("an installed game offers Download update only when a newer version is known", () => {
  const library = { game_id: 4, state: "installed" } as const;
  const download = { available: true, reason: "" };

  const newerInCatalog = discoverActions({ library, download, version: "v0.5" }, installedRow());
  assert.equal(newerInCatalog.download.label, "Download update");
  assert.equal(newerInCatalog.download.kind, "update");
  assert.deepEqual(newerInCatalog.update, { state: "update", installed: "0.4", latest: "v0.5" });

  const same = discoverActions({ library, download, version: "v0.4" }, installedRow());
  assert.equal(same.download.label, "Download again");
  assert.equal(same.download.kind, "again");
  assert.deepEqual(same.update, { state: "current", installed: "0.4", latest: "" });

  // Without the library row wLib cannot compare: no update is claimed.
  const noRow = discoverActions({ library, download, version: "v0.5" });
  assert.equal(noRow.download.label, "Download again");
  assert.equal(noRow.update?.state, "unknown");
});

test("the Library's own update state wins over the catalog version", () => {
  // The Library's update check found 0.6 while the catalog still lists 0.4.
  assert.deepEqual(discoverUpdate(installedRow({ latest_version: "0.6" }), "0.4"), { state: "update", installed: "0.4", latest: "0.6" });
  // The Library knows 0.4 is the newest; an older catalog version is no update.
  assert.deepEqual(discoverUpdate(installedRow({ latest_version: "0.4" }), "0.3"), { state: "current", installed: "0.4", latest: "" });
  // A spelling of the same version is not an update.
  assert.equal(discoverUpdate(installedRow({ version: "v0.4 Final" }), "0.4").state, "current");
});

test("skipped versions, archived games and versions wLib cannot order show no update", () => {
  assert.equal(discoverUpdate(installedRow({ latest_version: "0.5", skipped_version: "0.5" }), "0.5").state, "unknown");
  assert.equal(discoverUpdate(installedRow({ update_checks_off: true }), "0.5").state, "unknown");
  assert.equal(discoverUpdate(installedRow({ play_status: "Archived" }), "0.5").state, "unknown");
  assert.equal(discoverUpdate(installedRow({ play_status: "Archived", latest_version: "0.5" }), "").state, "unknown");
  assert.equal(discoverUpdate(installedRow(), "Season 2").state, "unknown");
  // No installed version and no newer one known.
  assert.deepEqual(discoverUpdate(installedRow({ version: "" }), "0.5"), { state: "unknown", installed: "", latest: "" });
  // No newest version known at all.
  assert.equal(discoverUpdate(installedRow(), "").state, "unknown");
  // A wishlist row has nothing installed.
  assert.equal(discoverUpdate(installedRow({ exe_path: "" }), "0.5").state, "unknown");
});

test("a load error says what failed and why", () => {
  assert.deepEqual(discoverLoadError({ error: "This game is no longer in the catalog", error_code: "unknown_game" }), {
    title: "This game is no longer in the catalog.",
    detail: "The catalog was updated. Close this window and search again.",
  });
  assert.equal(discoverLoadError({ error: "The game catalog is still loading", error_code: "not_ready" }).title, "The game catalog is still loading.");
  assert.equal(discoverLoadError({ error: "The game catalog is turned off", error_code: "catalog_off" }).title, "The game catalog is turned off.");
  assert.deepEqual(discoverLoadError({ error: "database is locked" }), {
    title: "Could not load this game.",
    detail: "wLib could not read the game catalog: database is locked.",
  });
  assert.equal(discoverLoadError({ error: "Could not read the catalog", error_code: "catalog_unreadable" }).detail, "wLib could not read the game catalog.");
  assert.equal(discoverLoadError({}).detail, "wLib could not read the game catalog.");
});

test("only the game this Download added is discarded, after its picker closes", () => {
  assert.equal(discardAfterPickerClose(7, { id: 7 }, null), 7);
  // Still open, or another game's picker.
  assert.equal(discardAfterPickerClose(7, null, { id: 7 }), null);
  assert.equal(discardAfterPickerClose(7, { id: 3 }, null), null);
  // Download used for a game that was already in the library.
  assert.equal(discardAfterPickerClose(null, { id: 7 }, null), null);
  // The picker moved on to another game.
  assert.equal(discardAfterPickerClose(7, { id: 7 }, { id: 9 }), 7);
});

test("dates from Unix seconds", () => {
  assert.equal(discoverDate(1710000000), "2024-03-09");
  assert.equal(discoverDate(0), "");
});

test("after Add to wishlist, focus goes to Download, else Open in library, else the dialog", () => {
  const withDownload = discoverActions({ library: { game_id: 4, state: "wishlisted" }, download: { available: true, reason: "" } });
  assert.equal(discoverFocusAfterWishlist(withDownload), "download");
  // An unavailable Download is still a stop: it explains why it is off.
  const plusOnly = discoverActions({ library: { game_id: 4, state: "wishlisted" }, download: { available: false, reason: "Needs LC Plus", download_code: "lc_plus" } });
  assert.equal(discoverFocusAfterWishlist(plusOnly), "download");
  const noThread = discoverActions({ library: { game_id: 4, state: "wishlisted" }, download: { available: false, reason: "" } });
  assert.equal(discoverFocusAfterWishlist(noThread), "openInLibrary");
  assert.equal(discoverFocusAfterWishlist(null), "dialog");
});

test("the build picker gets the newer catalog version as its target only for an update", () => {
  const row = { id: 1, latest_version: "" };
  assert.deepEqual(pickerRecord(row, { state: "update", installed: "v0.2.1", latest: "v0.2.2" }), { id: 1, latest_version: "v0.2.2" });
  assert.equal(pickerRecord(row, { state: "current", installed: "v0.2.2", latest: "" }), row);
  assert.equal(pickerRecord(row, null), row);
  const known = { id: 2, latest_version: "v0.7.0" };
  assert.equal(pickerRecord(known, { state: "update", installed: "v0.6.0", latest: "v0.7.0" }), known);
});
