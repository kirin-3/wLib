// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  DROP_MESSAGES,
  carriesFiles,
  createTokenGuard,
  planDropItems,
  readDropDetail,
  routeDrop,
  type DropSurface,
  type NativeDropDetail,
  type NativeDropItem,
} from "./nativeDrop.ts";

const detail = (...items: NativeDropItem[]): NativeDropDetail => ({
  token: "t1",
  items,
  rejected: 0,
  error_code: "",
  error: "",
});
const game: NativeDropItem = { name: "Game.exe", kind: "game" };
const folder: NativeDropItem = { name: "Games", kind: "folder" };
const archive: NativeDropItem = { name: "Game.zip", kind: "archive" };
const image: NativeDropItem = { name: "cover.png", kind: "image" };

test("the library takes game files, folders and archives", () => {
  const library: DropSurface = { kind: "library" };
  assert.deepEqual(routeDrop(detail(game), library), { use: "library" });
  assert.deepEqual(routeDrop(detail(folder), library), { use: "library" });
  assert.deepEqual(routeDrop(detail(archive), library), { use: "library" });
});

test("images without a game point to the game and its pickers", () => {
  for (const drop of [detail(image), detail(image, image)]) {
    assert.deepEqual(routeDrop(drop, { kind: "library" }), { reject: DROP_MESSAGES.imageTarget });
  }
  assert.deepEqual(routeDrop(detail(image, image), { kind: "add_game", hasFile: false }), { reject: DROP_MESSAGES.imageTarget });
  assert.match(DROP_MESSAGES.imageTarget, /Choose image file/);
  assert.match(DROP_MESSAGES.imageTarget, /Add beside Screenshots/);
});

test("a cover goes to the game in the open editor only", () => {
  assert.deepEqual(routeDrop(detail(image), { kind: "game_editor", gameId: 7 }), { use: "cover", gameId: 7 });
  assert.deepEqual(routeDrop(detail(game), { kind: "game_editor", gameId: 7 }), { reject: DROP_MESSAGES.editorWrong });
  // Several images go to the same place; the bridge adds them as screenshots.
  assert.deepEqual(routeDrop(detail(image, image, image), { kind: "game_editor", gameId: 7 }), { use: "cover", gameId: 7 });
  assert.deepEqual(routeDrop(detail(image, archive), { kind: "game_editor", gameId: 7 }), { reject: DROP_MESSAGES.mixed });
});

test("Add game keeps a file it already has", () => {
  assert.deepEqual(routeDrop(detail(game), { kind: "add_game", hasFile: false }), { use: "add_game" });
  assert.deepEqual(routeDrop(detail(game), { kind: "add_game", hasFile: true }), { reject: DROP_MESSAGES.addGameHasFile });
  assert.deepEqual(routeDrop(detail(image), { kind: "add_game", hasFile: true }), { use: "add_game" });
  assert.deepEqual(routeDrop(detail(folder), { kind: "add_game", hasFile: false }), { reject: DROP_MESSAGES.addGameWrong });
});

test("open dialogs take only their own kind while idle", () => {
  assert.deepEqual(routeDrop(detail(folder), { kind: "import_folder", idle: true }), { use: "import_folder" });
  assert.deepEqual(routeDrop(detail(folder), { kind: "import_folder", idle: false }), { reject: DROP_MESSAGES.importBusy });
  assert.deepEqual(routeDrop(detail(archive), { kind: "import_folder", idle: true }), { reject: DROP_MESSAGES.importWrong });
  assert.deepEqual(routeDrop(detail(archive), { kind: "install_archive", idle: true }), { use: "install_archive" });
  assert.deepEqual(routeDrop(detail(archive), { kind: "install_archive", idle: false }), { reject: DROP_MESSAGES.archiveBusy });
  assert.deepEqual(routeDrop(detail(folder), { kind: "install_archive", idle: true }), { reject: DROP_MESSAGES.archiveWrong });
});

test("the waiting install dialog takes a single game file", () => {
  const waiting: DropSurface = { kind: "install_archive", idle: true };
  for (const name of ["Game.exe", "GAME.SWF", "Game.jar", "Game-1.0.AppImage", "Story.html", "a.htm"]) {
    assert.deepEqual(routeDrop(detail({ name, kind: "game" }), waiting), { use: "install_archive" }, name);
  }
  for (const name of ["Game.sh", "Game.bat", "Game.x86_64", "Game", "Game.part1.exe"]) {
    assert.deepEqual(routeDrop(detail({ name, kind: "game" }), waiting), { reject: DROP_MESSAGES.archiveWrong }, name);
  }
  assert.match(DROP_MESSAGES.archiveWrong, /\.exe.*\.AppImage.*\.html/);
  assert.deepEqual(routeDrop(detail(game), { kind: "install_archive", idle: false }), { reject: DROP_MESSAGES.archiveBusy });
  assert.deepEqual(routeDrop(detail(game), { kind: "library" }), { use: "library" });
});

test("another dialog or view refuses every drop", () => {
  assert.deepEqual(routeDrop(detail(game), { kind: "busy" }), { reject: DROP_MESSAGES.busy });
  assert.deepEqual(routeDrop(detail(game), { kind: "elsewhere" }), { reject: DROP_MESSAGES.elsewhere });
});

test("mixed, multiple and bad items are refused as a whole", () => {
  assert.deepEqual(planDropItems([folder, archive]), { reject: DROP_MESSAGES.mixed });
  assert.deepEqual(planDropItems([folder, folder]), { reject: DROP_MESSAGES.multipleFolders });
  assert.deepEqual(planDropItems([game, game]), { reject: DROP_MESSAGES.multiple });
  assert.deepEqual(planDropItems([archive, archive]), { kind: "archive" });
  assert.deepEqual(planDropItems([]), { reject: DROP_MESSAGES.notLocal });
  assert.match(String((planDropItems([{ name: "x.txt", kind: "unsupported" }]) as { reject: string }).reject), /x\.txt/);
  assert.match(String((planDropItems([{ name: "gone", kind: "missing" }, game]) as { reject: string }).reject), /cannot read “gone”/);
  assert.deepEqual(planDropItems(Array.from({ length: 65 }, () => archive)), { reject: DROP_MESSAGES.multiple });
});

test("a drop without a token shows the backend's reason", () => {
  const remote = { ...detail(), token: "", error_code: "drop_not_local", error: "Only local." };
  assert.deepEqual(routeDrop(remote, { kind: "library" }), { reject: "Only local." });
  assert.deepEqual(routeDrop({ ...remote, error: "" }, { kind: "library" }), { reject: DROP_MESSAGES.notLocal });
});

test("a token is used once", () => {
  const first = createTokenGuard(2);
  assert.equal(first("a"), true);
  assert.equal(first("a"), false);
  assert.equal(first("b"), true);
  assert.equal(first("c"), true);
  assert.equal(first("a"), true); // forgotten after the limit
});

test("the event detail is read defensively", () => {
  assert.equal(readDropDetail(null), null);
  assert.equal(readDropDetail("x"), null);
  const read = readDropDetail({ token: "t", items: [{ name: "a", kind: "game" }, { kind: "bogus" }, 5], rejected: 1, path: "/etc" });
  assert.deepEqual(read, {
    token: "t",
    items: [{ name: "a", kind: "game" }, { name: "", kind: "" }],
    count: 2,
    rejected: 1,
    error_code: "",
    error: "",
  });
  assert.equal(JSON.stringify(read).includes("/etc"), false);
});

test("only file drags are stopped in the browser", () => {
  assert.equal(carriesFiles(["Files"]), true);
  assert.equal(carriesFiles(["text/plain"]), false);
  assert.equal(carriesFiles(undefined), false);
});

test("name-only native events use the active target for the whole batch", () => {
  const raw = { ...detail({ name: "a", kind: "" }, { name: "b", kind: "" }), dropped_at: 42 };
  assert.equal(readDropDetail(raw)?.dropped_at, 42);
  assert.deepEqual(routeDrop(raw, { kind: "game_editor", gameId: 8 }), { use: "cover", gameId: 8 });
  assert.deepEqual(routeDrop(raw, { kind: "install_archive", idle: true }), { use: "install_archive" });
  assert.deepEqual(routeDrop(raw, { kind: "import_folder", idle: false }), { reject: DROP_MESSAGES.importBusy });
  assert.deepEqual(routeDrop({ ...raw, rejected: 1 }, { kind: "library" }), { reject: DROP_MESSAGES.notLocal });
  assert.deepEqual(routeDrop({ ...raw, count: 65 }, { kind: "library" }), { reject: DROP_MESSAGES.multiple });
});
