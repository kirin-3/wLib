// SPDX-License-Identifier: GPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import type { GameGuess, GameMatchCandidate, GameMatchResult } from "../services/api.ts";
import {
  buildImportRowMatchState,
  chunkArray,
  computeAddGameFieldFill,
  folderNameFromExePath,
  formatCandidateLabel,
  formatCandidateSites,
  defaultSelection,
  formatMatchReasons,
  removeImportRowMatch,
  selectImportRowCandidate,
  toggleImportRowIdentity,
  sharedMatchRows,
  toImportGameInput,
  toImportGameInputs,
} from "./gameMatch.ts";

const candidate = (overrides: Partial<GameMatchCandidate> = {}): GameMatchCandidate => ({
  key: "g:celsector",
  title: "CelSector",
  sites: ["f95", "lc", "steam"],
  score: 1,
  f95_url: "https://f95zone.to/threads/1001/",
  lc_url: "https://lewdcorner.com/threads/2001/",
  links: [
    { source: "steam", id: "555001", url: "https://store.steampowered.com/app/555001/" },
  ],
  conflict: null,
  ...overrides,
});

test("formats candidate sites and labels with optional percentage score", () => {
  assert.equal(formatCandidateSites(["f95", "lc", "dlsite", "steam"]), "F95 · LC · DLsite · Steam");
  assert.equal(
    formatCandidateLabel(candidate({ score: 0.856 })),
    "CelSector · F95 · LC · Steam",
  );
  assert.equal(
    formatCandidateLabel(candidate({ score: 0.856 }), { includeScore: true }),
    "CelSector · F95 · LC · Steam (86%)",
  );
});

test("folderNameFromExePath skips generic subfolders", () => {
  assert.equal(folderNameFromExePath("/games/CelSector-0.9.1-pc/Game.exe"), "CelSector-0.9.1-pc");
  assert.equal(folderNameFromExePath("/games/CelSector-0.9.1-pc/x64/Game.exe"), "CelSector-0.9.1-pc");
  assert.equal(folderNameFromExePath("C:\\Games\\Eternum\\bin\\Windows\\Game.exe"), "Eternum");
  assert.equal(folderNameFromExePath(""), "");
});

test("import row state handles sure, removed, unsure selection, and conflict", () => {
  const guess: GameGuess = {
    title: "CelSector",
    version: "0.9.1",
    engine: "Ren'Py",
    exe_path: "/games/CelSector-0.9.1-pc/CelSector.exe",
  };
  const cel = candidate();
  const sureResult: GameMatchResult = {
    status: "sure",
    version: "0.9.1",
    match: cel,
    candidates: [cel],
    conflict: null,
  };

  const linked = buildImportRowMatchState(sureResult);
  assert.equal(linked.kind, "linked");
  assert.equal(linked.chosen?.key, "g:celsector");
  // Only the default identity is selected; partners stay suggestions.
  assert.deepEqual(linked.selected, ["f95:1001"]);
  const withLinks = toImportGameInput(guess, linked);
  assert.equal(withLinks.f95_url, cel.f95_url);
  assert.equal(withLinks.lc_url, "");
  assert.equal(withLinks.version, "0.9.1");
  assert.deepEqual(withLinks.links, []);

  // Change the selection: Steam instead of F95.
  const steamOnly = toggleImportRowIdentity(
    toggleImportRowIdentity(linked, "steam:555001"),
    "f95:1001",
  );
  assert.deepEqual(steamOnly.selected, ["steam:555001"]);
  const steamInput = toImportGameInput(guess, steamOnly);
  assert.deepEqual(steamInput.catalog_match, { key: cel.key, selected: ["steam:555001"] });
  assert.equal(steamInput.f95_url, "");
  assert.deepEqual(steamInput.links?.map((link) => link.id), ["555001"]);
  // A key outside the match is ignored.
  assert.deepEqual(toggleImportRowIdentity(steamOnly, "f95:4").selected, ["steam:555001"]);

  // Clearing every identity imports the game without links.
  const cleared = toggleImportRowIdentity(steamOnly, "steam:555001");
  assert.deepEqual(cleared.selected, []);
  assert.equal(toImportGameInput(guess, cleared).catalog_match, undefined);
  assert.equal(toImportGameInput(guess, cleared).f95_url, undefined);

  const removed = removeImportRowMatch(linked);
  assert.equal(removed.kind, "none");
  assert.equal(removed.chosen, null);
  assert.equal(removed.removed, true);
  const withoutLinks = toImportGameInput(guess, removed);
  assert.equal(withoutLinks.f95_url, undefined);
  assert.equal(withoutLinks.links, undefined);

  const conflictCand = candidate({ conflict: { id: 9, title: "CelSector" } });
  const conflictState = buildImportRowMatchState({
    status: "sure",
    version: "0.9.1",
    match: conflictCand,
    candidates: [conflictCand],
    conflict: { id: 9, title: "CelSector" },
  });
  assert.equal(conflictState.kind, "conflict");
  assert.equal(conflictState.chosen, null);
  assert.equal(toImportGameInput(guess, conflictState).f95_url, undefined);

  const opt1 = candidate({ key: "g:q1", title: "Quest 1", score: 0.85 });
  const opt2 = candidate({ key: "g:q2", title: "Quest 2", score: 0.8, conflict: { id: 2, title: "Quest 2" } });
  const unsure = buildImportRowMatchState({
    status: "unsure",
    version: "",
    match: null,
    candidates: [opt1, opt2],
    conflict: null,
  });
  assert.equal(unsure.kind, "unsure");
  assert.equal(unsure.chosen, null);
  assert.equal(selectImportRowCandidate(unsure, "g:q2").chosen, null);
  assert.equal(selectImportRowCandidate(unsure, "g:q1").chosen?.key, "g:q1");
  assert.equal(selectImportRowCandidate(selectImportRowCandidate(unsure, "g:q1"), "").chosen, null);
});

test("computeAddGameFieldFill fills only empty link fields", () => {
  const cel = candidate();
  const emptyFill = computeAddGameFieldFill(
    { f95Url: "", lcUrl: "", otherSitePages: "", links: [] },
    cel,
  );
  // One selected identity by default.
  assert.equal(emptyFill.f95Url, cel.f95_url);
  assert.equal(emptyFill.lcUrl, "");
  assert.equal(emptyFill.otherSitePages, "");
  assert.equal(emptyFill.filledF95, true);
  assert.equal(emptyFill.filledLc, false);
  assert.equal(emptyFill.addedPages.length, 0);

  const chosenFill = computeAddGameFieldFill(
    { f95Url: "", lcUrl: "", otherSitePages: "", links: [] },
    cel,
    ["lc:2001", "steam:555001"],
  );
  assert.equal(chosenFill.f95Url, "");
  assert.equal(chosenFill.lcUrl, cel.lc_url);
  assert.equal(chosenFill.otherSitePages, "https://store.steampowered.com/app/555001/");

  const typedFill = computeAddGameFieldFill(
    {
      f95Url: "https://f95zone.to/threads/999/",
      lcUrl: "",
      otherSitePages: "https://www.dlsite.com/maniax/work/=/product_id/RJ01111111.html",
      links: [],
    },
    cel,
    ["f95:1001", "lc:2001"],
  );
  // The typed F95 URL stays.
  assert.equal(typedFill.f95Url, "https://f95zone.to/threads/999/");
  assert.equal(typedFill.filledF95, false);
  assert.equal(typedFill.lcUrl, cel.lc_url);
  assert.equal(typedFill.filledLc, true);
  assert.equal(
    typedFill.otherSitePages,
    "https://www.dlsite.com/maniax/work/=/product_id/RJ01111111.html",
  );
  assert.equal(typedFill.addedPages.length, 0);
});

test("chunkArray splits selections into 500-item chunks", () => {
  assert.deepEqual(chunkArray([1, 2, 3, 4, 5], 2), [[1, 2], [3, 4], [5]]);
  assert.deepEqual(chunkArray([], 500), []);
});

test("two folders that match the same game: only the first keeps the links", () => {
  const guess = (exe: string): GameGuess => ({ title: "Eternum", version: "", engine: "", exe_path: exe });
  const games = [guess("/g/Eternum-0.7/Eternum.exe"), guess("/g/Eternum-0.8/Eternum.exe"), guess("/g/Other/Other.exe")];
  const sure = (c: GameMatchCandidate) =>
    buildImportRowMatchState({ status: "sure", version: "", match: c, candidates: [c], conflict: null });
  const states = {
    [games[0]!.exe_path]: sure(candidate({ key: "g:eternum", f95_url: "https://f95zone.to/threads/9/" })),
    [games[1]!.exe_path]: sure(candidate({ key: "g:eternum", f95_url: "https://f95zone.to/threads/9/" })),
    [games[2]!.exe_path]: sure(candidate({
      key: "g:other",
      f95_url: "https://f95zone.to/threads/10/",
      lc_url: "",
      links: [],
    })),
  };
  assert.deepEqual([...sharedMatchRows(games, states)], [games[1]!.exe_path]);
  const inputs = toImportGameInputs(games, states);
  assert.equal(inputs[0]!.f95_url, "https://f95zone.to/threads/9/");
  assert.equal(inputs[1]!.f95_url, undefined);
  assert.equal(inputs[1]!.links, undefined);
  assert.equal(inputs[2]!.f95_url, "https://f95zone.to/threads/10/");
  // A shared store link alone also counts.
  const linkOnly = {
    [games[0]!.exe_path]: sure(candidate({ key: "a", f95_url: "", lc_url: "" })),
    [games[1]!.exe_path]: sure(candidate({ key: "b", f95_url: "", lc_url: "" })),
  };
  assert.deepEqual([...sharedMatchRows(games.slice(0, 2), linkOnly)], [games[1]!.exe_path]);
});

test("default selection prefers the payload's choice and reasons read as words", () => {
  assert.deepEqual(defaultSelection(candidate({ selected: "steam:555001" })), ["steam:555001"]);
  assert.deepEqual(defaultSelection(candidate({ selected: "" })), []);
  // Older payloads without `identities` derive them from the links.
  assert.deepEqual(defaultSelection(candidate()), ["f95:1001"]);
  assert.deepEqual(defaultSelection(null), []);
  assert.equal(
    formatMatchReasons(["tie", "more_candidates"]),
    "Several games have this name · More games match than shown",
  );
  assert.equal(formatMatchReasons(["edition"]), "Several editions of this game match");
  assert.equal(formatMatchReasons(undefined), "");
});
