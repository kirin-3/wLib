// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import type { GameOwnership, GameRecord } from "../services/api.ts";
import { moreMenuItems } from "./detailActions.ts";
import {
  hasAdditionalLaunchTargets,
  hasAvailableUpdate,
  hasUnplayedUpdate,
  isInstalled,
  isUpdateSkipped,
  isWishlisted,
  OWNERSHIP_VALUES,
} from "./libraryGames.ts";
import { focusedGameActionHint } from "./libraryLaunchGuard.ts";
import { randomPickPool } from "./randomPick.ts";

const makeGame = (id: number, ownership: GameOwnership, installed: boolean): GameRecord => ({
  id,
  title: `${ownership}-${installed ? "installed" : "pathless"}`,
  exe_path: installed ? `/games/${ownership}/game.exe` : "",
  ownership,
  version: "0.8",
  latest_version: "0.9",
  last_played_version: "0.7",
  skipped_version: "",
  play_status: "Playing",
  launch_targets: [{ id: id * 10, game_id: id, label: "Bonus", exe_path: `/games/${ownership}/bonus.exe`, sort_order: 0 }],
});

const matrixGames = (): GameRecord[] => {
  const result: GameRecord[] = [];
  let id = 1;
  for (const ownership of OWNERSHIP_VALUES) {
    for (const installed of [true, false]) {
      result.push(makeGame(id++, ownership, installed));
    }
  }
  return result;
};

test("3x2 ownership x installation matrix: Random, journal, launch guard, detail actions, and updates follow installation", () => {
  const games = matrixGames();
  const running = new Set<number>();

  // Random pool includes all 3 installed cells (incl. installed Wishlist) and excludes all 3 pathless cells (incl. pathless Owned).
  const poolIds = new Set(randomPickPool(games).map((g) => g.id));
  for (const game of games) {
    const installed = isInstalled(game);
    assert.equal(poolIds.has(game.id), installed, `Random pool for ${game.title}`);
    assert.equal(hasUnplayedUpdate(game), installed, `Unplayed update journal for ${game.title}`);
    assert.equal(focusedGameActionHint(game, running), installed ? "Play" : "Set up", `Launch guard for ${game.title}`);
    assert.equal(hasAdditionalLaunchTargets(game, false), installed, `Launch targets for ${game.title}`);
    assert.equal(hasAvailableUpdate(game), installed, `Available update for ${game.title}`);
    const skipped = { ...game, skipped_version: "0.9" };
    assert.equal(isUpdateSkipped(skipped), installed, `Skipped update for ${game.title}`);

    const overflow = moreMenuItems({
      otherPages: [],
      canCheckUpdates: false,
      checkingUpdates: false,
      hasFiles: installed,
      folder: installed ? `/games/${game.ownership}` : "",
      deleting: false,
      moving: false,
    }).map((item) => item.id);
    assert.equal(overflow.includes("move"), installed, `Move action for ${game.title}`);
    assert.equal(overflow.includes("uninstall"), installed, `Uninstall action for ${game.title}`);
    assert.equal(overflow.includes("open-folder"), installed, `Open folder action for ${game.title}`);
  }
});

test("regression: installed Wishlist game is launchable and pathless Owned game is not", () => {
  const installedWish = makeGame(10, "wishlist", true);
  const pathlessOwned = makeGame(11, "owned", false);

  assert.equal(isWishlisted(installedWish), true);
  assert.equal(isInstalled(installedWish), true);
  assert.equal(focusedGameActionHint(installedWish, new Set()), "Play");
  assert.equal(randomPickPool([installedWish, pathlessOwned]).map((g) => g.id).join(","), "10");

  assert.equal(isWishlisted(pathlessOwned), false);
  assert.equal(isInstalled(pathlessOwned), false);
  assert.equal(focusedGameActionHint(pathlessOwned, new Set()), "Set up");
  assert.equal(hasUnplayedUpdate(pathlessOwned), false);
});
