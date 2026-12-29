// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import {
  addTagCsv, applyBulkGameMatches, blockNetworkSnapshot, checksSnapshot, engineSnapshot, findLinksDisabledReason, findLinksNothingMessage, isAutoApplyMatch,
  launchModeApplicable, launchModeSnapshot, noInternetOnApplicable, noInternetOnDisabledReason, removeTagCsv, runBulk, runBulkSaveBackup,
  runtimeSnapshot, sandboxSnapshot, statusSnapshot, tagsSnapshot, versionSnapshot, wineApplicable,
} from "./bulkActions.ts";
import type { AppliedGameMatch, GameRecord } from "../services/api.ts";
const game = (id: number): GameRecord => ({ id, title: String(id), exe_path: "", version: "1", skipped_version: "2", play_status: "Playing", finished_version: "0" });

test("bulk actions serialize, count failures and restore only successes", async () => {
  const order: string[] = [];
  const result = await runBulk([game(1), game(2), game(3)], async (g) => {
    order.push(`apply${g.id}`);
    return g.id === 2 ? null : { success: g.id !== 3 };
  }, (g) => async () => { order.push(`undo${g.id}`); return { success: true }; });
  assert.deepEqual([result.changed, result.skipped, result.failed], [1, 1, 1]);
  await result.undo();
  assert.deepEqual(order, ["apply1", "apply2", "apply3", "undo1"]);
});

test("snapshots restore version before skipped version and status with finished version and completion date", async () => {
  const calls: Record<string, unknown>[] = [];
  const update = async (_id: number, fields: Record<string, unknown>) => { calls.push(fields); return { success: true }; };
  await versionSnapshot(game(1), update)();
  await statusSnapshot(game(1), update)();
  await statusSnapshot({ ...game(1), completed_at: "2026-05-03T12:00:00+02:00" }, update)();
  assert.deepEqual(calls, [
    { version: "1" },
    { skipped_version: "2" },
    { play_status: "Playing", finished_version: "0", completed_at: "" },
    { play_status: "Playing", finished_version: "0", completed_at: "2026-05-03T12:00:00+02:00" },
  ]);
});

test("wine and launch-mode helpers skip games they cannot affect", () => {
  const running = new Set([9]);
  const g = (over: Partial<GameRecord>): GameRecord => ({ ...game(1), ...over });
  assert.equal(wineApplicable(g({ launch_mode: "wine_proton" }), running), true);
  assert.equal(wineApplicable(g({}), running), true);
  for (const mode of ["native", "custom", "rpgmaker_linux"] as const) assert.equal(wineApplicable(g({ launch_mode: mode }), running), false);
  assert.equal(wineApplicable(g({ sandbox_enabled: true }), running), false);
  assert.equal(wineApplicable(g({ id: 9 }), running), false);
  assert.equal(launchModeApplicable(g({ launch_mode: "auto" }), "native", running), true);
  assert.equal(launchModeApplicable(g({ launch_mode: "native" }), "native", running), false);
  assert.equal(launchModeApplicable(g({ id: 9 }), "native", running), false);
});

test("tag helpers are case-insensitive and return null for no-ops", () => {
  const g = { ...game(1), tags: "Sandbox, Fantasy" };
  assert.equal(addTagCsv(g, "sandbox"), null);
  assert.equal(addTagCsv(g, " Mystery "), "Sandbox, Fantasy, Mystery");
  assert.equal(addTagCsv(g, "  "), null);
  assert.equal(removeTagCsv(g, "SANDBOX"), "Fantasy");
  assert.equal(removeTagCsv(g, "other"), null);
  assert.equal(removeTagCsv({ ...game(2), tags: "Only" }, "only"), "");
  assert.equal(addTagCsv({ ...game(3), tags: ["a", "b"] }, "c"), "a, b, c");
});

test("runtime, sandbox, tags and engine snapshots restore previous values", async () => {
  const calls: Record<string, unknown>[] = [];
  const update = async (_id: number, fields: Record<string, unknown>) => { calls.push(fields); return { success: true }; };
  const g: GameRecord = { ...game(1), custom_prefix: "/p", proton_version: "GE", launch_mode: "wine_proton", sandbox_enabled: true, tags: "a,b", tags_user_edited: false, engine: "Unity" };
  await runtimeSnapshot(g, update)();
  await launchModeSnapshot(g, update)();
  await sandboxSnapshot(g, update)();
  await tagsSnapshot(g, update)();
  await engineSnapshot(g, update)();
  assert.deepEqual(calls, [
    { custom_prefix: "/p", proton_version: "GE" }, { launch_mode: "wine_proton" }, { sandbox_enabled: true },
    { tags: "a, b", tags_user_edited: false, tag_edits: null }, { engine: "Unity" },
  ]);
  const edits = { removed: ["c"], added: ["b"], visible: ["a", "b"] };
  await tagsSnapshot({ ...g, tags_user_edited: true, tag_edits: edits }, update)();
  assert.deepEqual(calls.at(-1), { tags: "a, b", tags_user_edited: true, tag_edits: edits });
});

test("bulk save backup skips unavailable games and continues past failures", async () => {
  const outcomes: Record<number, { success: boolean; error?: string } | "throw"> = {
    1: { success: true }, 2: { success: false, error: "⟦Choose a saves folder⟧", error_code: "no_saves_folder" },
    3: { success: false, error: "⟦Already running⟧", error_code: "busy" },
    4: { success: false, error: "disk full" }, 5: "throw", 6: { success: true },
  };
  const seen: number[] = [];
  const result = await runBulkSaveBackup([1, 2, 3, 4, 5, 6].map(game), async (id) => {
    seen.push(id);
    const outcome = outcomes[id]!;
    if (outcome === "throw") throw new Error("bridge");
    return outcome;
  });
  assert.deepEqual(result, { backedUp: 2, skipped: 2, failed: 2 });
  assert.deepEqual(seen, [1, 2, 3, 4, 5, 6]);
});

test("findLinksDisabledReason allows linked games and covers the catalog states", () => {
  const unlinked = game(1);
  const f95Linked = { ...game(2), f95_url: "https://f95zone.to/threads/10/" };
  const lcLinked = { ...game(3), lc_url: "https://lewdcorner.com/threads/20/" };

  assert.equal(findLinksDisabledReason([unlinked], "off"), "Needs the game catalog");
  assert.equal(findLinksDisabledReason([unlinked], "preparing"), "The catalog is still being prepared");
  // A working thread no longer rules a game out.
  assert.equal(findLinksDisabledReason([f95Linked, lcLinked], "ready"), "");
  assert.equal(findLinksDisabledReason([f95Linked, unlinked], "ready"), "");
  assert.equal(findLinksDisabledReason([], "ready"), "Select games first");
});

test("isAutoApplyMatch links only sure additions to games without identities", () => {
  const match = { conflict: null };
  assert.equal(isAutoApplyMatch({ mode: "add", status: "sure", match }), true);
  assert.equal(isAutoApplyMatch({ mode: "add", status: "sure", match, review_required: true }), false);
  assert.equal(isAutoApplyMatch({ mode: "replace", status: "sure", match }), false);
  assert.equal(isAutoApplyMatch({ mode: "add", status: "unsure", match }), false);
  assert.equal(isAutoApplyMatch({ mode: "add", status: "sure", match: { conflict: { title: "X" } } }), false);
  assert.equal(isAutoApplyMatch({ mode: "add", status: "sure", match: null }), false);
});

test("findLinksNothingMessage names games without useful additions", () => {
  assert.equal(findLinksNothingMessage(0, 1), "No useful additions for the selected game.");
  assert.equal(findLinksNothingMessage(0, 3), "No useful additions for 3 games.");
  assert.equal(findLinksNothingMessage(2, 0), "No games linked; 2 skipped.");
  assert.equal(findLinksNothingMessage(2, 1), "No games linked; 2 skipped, 1 without useful additions.");
});

test("applyBulkGameMatches handles mixed add, replace, unlink, version skips, and one token Undo", async () => {
  const appliedCalls: Array<{ id: number; key: string; mode: string; allowLive: boolean }> = [];
  const unlinkedCalls: Array<{ id: number; site: string; allowLive: boolean }> = [];
  const undone: Array<{ id: number; added?: AppliedGameMatch | null; token?: string }> = [];
  const gAdd = { ...game(1), title: "Add Game" };
  const gReplace = { ...game(2), title: "Replace Game" };
  const gUnlink = { ...game(3), title: "Unlink Game" };
  const gFail = { ...game(4), title: "Fail Game" };

  const res = await applyBulkGameMatches(
    [
      { game: gAdd, action: "apply", key: "g:1", mode: "add" },
      { game: gReplace, action: "apply", key: "g:2", mode: "replace" },
      { game: gUnlink, action: "unlink", sites: ["f95"] },
      { game: gFail, action: "apply", key: "g:4", mode: "add" },
    ],
    async (id, key, mode, allowLive) => {
      appliedCalls.push({ id, key, mode, allowLive });
      if (id === 1) return { success: true, undo_token: "tok-add" };
      if (id === 2) return { success: true, undo_token: "tok-rep", version_skipped: "Ep.3 v0.5" };
      return { success: false, error: "conflict" };
    },
    async (id, added, token) => {
      undone.push({ id, added, token });
      return { success: true };
    },
    async (id, site, allowLive) => {
      unlinkedCalls.push({ id, site, allowLive });
      return { success: true, undo_token: "tok-unlink" };
    },
  );
  assert.deepEqual([res.changed, res.skipped, res.failed], [3, 0, 1]);
  assert.deepEqual(res.versionSkippedGames, ["Replace Game"]);
  assert.deepEqual(appliedCalls, [
    { id: 1, key: "g:1", mode: "add", allowLive: false },
    { id: 2, key: "g:2", mode: "replace", allowLive: false },
    { id: 4, key: "g:4", mode: "add", allowLive: false },
  ]);
  assert.deepEqual(unlinkedCalls, [{ id: 3, site: "f95", allowLive: false }]);

  await res.undo();
  assert.deepEqual(undone, [
    { id: 1, added: null, token: "tok-add" },
    { id: 2, added: null, token: "tok-rep" },
    { id: 3, added: null, token: "tok-unlink" },
  ]);
});

test("Undo restores the original check choice only", async () => {
  const item = { ...game(1), update_checks_off: true };
  const restore = checksSnapshot(item, async (id, fields) => {
    assert.equal(id, 1);
    assert.deepEqual(fields, { update_checks_off: true });
    return { success: true };
  });
  item.update_checks_off = false;
  await restore();
});

test("noInternetOnApplicable and disabled reason follow Linux and Windows sandbox rules", () => {
  const plain = game(1);
  const sandboxed = { ...game(2), sandbox_enabled: true };
  const blocked = { ...game(3), block_network: true };
  const both = { ...game(4), sandbox_enabled: true, block_network: true };

  assert.equal(noInternetOnApplicable(plain, "linux"), true);
  assert.equal(noInternetOnApplicable(sandboxed, "linux"), true);
  assert.equal(noInternetOnApplicable(blocked, "linux"), false);
  assert.equal(noInternetOnApplicable(both, "linux"), false);

  assert.equal(noInternetOnApplicable(plain, "windows"), false);
  assert.equal(noInternetOnApplicable(sandboxed, "windows"), true);
  assert.equal(noInternetOnApplicable(blocked, "windows"), false);
  assert.equal(noInternetOnApplicable(both, "windows"), false);

  assert.equal(noInternetOnDisabledReason([plain, blocked], "linux"), "");
  assert.match(noInternetOnDisabledReason([blocked, both], "linux"), /already/);
  assert.equal(noInternetOnDisabledReason([plain, sandboxed], "windows"), "");
  assert.match(noInternetOnDisabledReason([plain, blocked], "windows"), /sandbox/i);
  assert.match(noInternetOnDisabledReason([blocked, both], "windows"), /already/);
});

test("blockNetworkSnapshot restores only block_network", async () => {
  const calls: Record<string, unknown>[] = [];
  const update = async (_id: number, fields: Record<string, unknown>) => { calls.push(fields); return { success: true }; };
  await blockNetworkSnapshot({ ...game(1), block_network: true, sandbox_enabled: true }, update)();
  await blockNetworkSnapshot({ ...game(2), block_network: false, sandbox_enabled: true }, update)();
  assert.deepEqual(calls, [{ block_network: true }, { block_network: false }]);
});
