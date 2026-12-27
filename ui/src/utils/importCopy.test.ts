// SPDX-License-Identifier: GPL-3.0-or-later
import { test } from "node:test";
import assert from "node:assert/strict";
import type { ImportCopyFolder, LibraryFolder, ScannedGame } from "../services/api.ts";
import {
  copyItems, copyRowNote, copySpaceProblem, copySpaceText, copySummary, importedText, preselectCopyFolder, selectedAfterScan,
} from "./importCopy.ts";

const GB = 1024 ** 3;
const game = (name: string, over: Partial<ScannedGame> = {}): ScannedGame => ({
  title: name, version: "", engine: "", exe_path: `/old/${name}/Game.exe`, folder: `/old/${name}`, in_library: false, copy_in_library: false, ...over,
});
const plan = (name: string, size: number | null, problem = ""): Record<string, ImportCopyFolder> => ({
  [`/old/${name}`]: { folder: `/old/${name}`, problem, size_bytes: size },
});
const folder = (path: string, over: Partial<LibraryFolder> = {}): LibraryFolder => ({ path, is_default: false, available: true, free_bytes: GB, ...over });

test("library games and games with a copy in the library start unselected", () => {
  assert.deepEqual(selectedAfterScan([game("A"), game("B", { in_library: true }), game("C", { copy_in_library: true })]), ["/old/A/Game.exe"]);
});

test("older versions of a game in the same scan start unselected", () => {
  const rows = [game("A"), game("A-old", { older_version: true }), game("B", { older_version: false })];
  assert.deepEqual(selectedAfterScan(rows), ["/old/A/Game.exe", "/old/B/Game.exe"]);
});

test("the default library folder is preselected when it is available", () => {
  assert.equal(preselectCopyFolder([folder("/a"), folder("/b", { is_default: true })]), "/b");
  assert.equal(preselectCopyFolder([folder("/a"), folder("/b", { is_default: true, available: false })]), "/a");
  assert.equal(preselectCopyFolder([folder("/b", { is_default: true, available: false })]), "");
  assert.equal(preselectCopyFolder([]), "");
});

test("the summary counts copies, blocked games and open answers", () => {
  const plans = { ...plan("A", 2 * GB), ...plan("B", null, "The target folder already exists.") };
  assert.deepEqual(copySummary([game("A"), game("B")], plans), { count: 1, blocked: 1, needed: 2 * GB, counting: false });
  assert.deepEqual(copySummary([game("A"), game("C")], plans), { count: 2, blocked: 0, needed: 2 * GB, counting: true });
  assert.deepEqual(copySummary([game("A")], {}), { count: 1, blocked: 0, needed: 0, counting: true });
});

test("only known sizes above a known free space stop the import", () => {
  const summary = copySummary([game("A"), game("C")], plan("A", 80 * GB));
  assert.match(copySpaceProblem(summary, 50 * GB), /need 80\.0 GB, and 50\.0 GB is free/);
  assert.equal(copySpaceProblem(summary, 80 * GB), "");
  assert.equal(copySpaceProblem(summary, null), "");
});

test("the space line", () => {
  const one = copySummary([game("A")], plan("A", 2 * GB));
  assert.equal(copySpaceText(one, 50 * GB), "1 game to copy, 2.0 GB. 50.0 GB free.");
  assert.equal(copySpaceText(copySummary([game("A"), game("C")], plan("A", 2 * GB)), null), "2 games to copy, counting the size… Free space unknown.");
  assert.equal(copySpaceText(copySummary([game("B")], plan("B", null, "Taken.")), GB), "No selected game can be copied. The games stay in place.");
  assert.equal(copySpaceText(copySummary([], {}), GB), "");
});

test("a row says why its game stays in place", () => {
  assert.equal(copyRowNote(plan("B", null, "The target folder already exists.")["/old/B"]), "The target folder already exists. This game stays in place.");
  assert.equal(copyRowNote(plan("A", 1)["/old/A"]), "");
  assert.equal(copyRowNote(undefined), "");
});

test("copies start for added games whose folder can be copied", () => {
  const games = [game("A"), game("B"), game("C")];
  const added = [{ id: 1, exe_path: "/old/A/Game.exe" }, { id: 2, exe_path: "/old/B/Game.exe" }];
  assert.deepEqual(copyItems(added, games, plan("B", null, "Taken.")), [{ game_id: 1, folder: "/old/A", exe_path: "/old/A/Game.exe" }]);
});

test("the toast names the copies", () => {
  assert.equal(importedText(1, 0), "Added 1 game to your library.");
  assert.match(importedText(3, 2), /^Added 3 games to your library\. 2 games are copied in the background\./);
  assert.match(importedText(1, 1), /1 game is copied/);
});
