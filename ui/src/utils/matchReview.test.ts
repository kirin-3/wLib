// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import type { GameMatchCandidate, GameRecord, MatchReviewRow } from "../services/api.ts";
import {
  approveItems,
  formatApproveOutcome,
  formatMatchEvidence,
  formatUndoOutcome,
  reviewButtonLabel,
  reviewEntries,
  visibleRejections,
  withoutCandidate,
  withoutGame,
} from "./matchReview.ts";

const cand = (key: string, conflict = false): GameMatchCandidate => ({
  key,
  title: key,
  sites: ["f95"],
  score: 1,
  f95_url: `https://f95zone.to/threads/${key}/`,
  lc_url: "",
  links: [],
  identities: [{ key: `f95:${key}`, site: "f95", id: key, url: "" }],
  selected: `f95:${key}`,
  evidence: "name",
  conflict: conflict ? { id: 9, title: "Other" } : null,
});

const row = (gameId: number, ...candidates: GameMatchCandidate[]): MatchReviewRow => ({
  game_id: gameId,
  revision: "r",
  title: `Game ${gameId}`,
  folder: "Folder",
  result: {
    status: candidates.length === 1 ? "sure" : "unsure",
    version: "",
    match: candidates.length === 1 ? candidates[0]! : null,
    candidates,
    conflict: null,
  },
});

const game = (id: number): GameRecord => ({ id, title: `Game ${id}`, exe_path: "" });

test("reviewEntries keeps rows whose game is still in the library", () => {
  const games = new Map([[1, game(1)]]);
  const entries = reviewEntries([row(1, cand("a")), row(2, cand("b"))], games);
  assert.deepEqual(entries.map((entry) => entry.game.id), [1]);
  assert.equal(entries[0]!.folder, "Folder");
});

test("withoutCandidate drops a rejected candidate and rows with nothing left", () => {
  const games = new Map([[1, game(1)], [2, game(2)]]);
  const entries = reviewEntries([row(1, cand("a"), cand("b")), row(2, cand("c"))], games);
  const once = withoutCandidate(entries, 1, "a", "after");
  assert.equal(once[0]?.revision, "after");
  assert.equal(once[1]?.revision, "r");
  assert.deepEqual(once[0]!.result.candidates.map((c) => c.key), ["b"]);
  assert.equal(once[0]!.result.status, "unsure");
  assert.equal(once[1], entries[1]);
  const sure = withoutCandidate(reviewEntries([row(2, cand("c"), cand("d", true))], games), 2, "c");
  assert.deepEqual(sure, []);
  assert.deepEqual(withoutGame(entries, 1).map((e) => e.game.id), [2]);
});

test("approveItems keeps rows with a pick and selected links", () => {
  assert.deepEqual(
    approveItems([
      { revision: "r", game: { id: 1 }, key: "a", selected: ["f95:a"] },
      { revision: "r", game: { id: 2 }, key: "", selected: ["f95:b"] },
      { revision: "r", game: { id: 3 }, key: "c", selected: [] },
    ]),
    [{ game_id: 1, revision: "r", key: "a", selected: ["f95:a"] }],
  );
});

test("outcome texts", () => {
  assert.equal(formatApproveOutcome(2, []), "Linked 2 games.");
  assert.equal(
    formatApproveOutcome(1, [{ game_id: 3, error: "The game changed after the review", error_code: "changed" }]),
    "Linked 1 game. 1 suggestion not applied: The game changed after the review.",
  );
  assert.equal(formatApproveOutcome(0, []), "Nothing was linked.");
  assert.equal(
    formatUndoOutcome(1, [{ game_id: 2, error: "x", error_code: "thread_changed" }]),
    "Unlinked 1 game. 1 game changed since and kept the newer links.",
  );
  assert.equal(formatUndoOutcome(0, []), "Nothing to undo.");
  assert.equal(reviewButtonLabel(1), "1 suggested match");
  assert.equal(reviewButtonLabel(4), "4 suggested matches");
  assert.equal(formatMatchEvidence("id"), "Same work ID");
  assert.equal(formatMatchEvidence(undefined), "");
});

test("inspect rejections without showing disabled identities", () => {
  assert.deepEqual(visibleRejections(["f95:123", "lc:321", "dlsite:RJ100111"], ["lc"]), ["F95 123", "DLsite RJ100111"]);
});
