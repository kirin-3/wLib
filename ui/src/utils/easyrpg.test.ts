import test from "node:test";
import assert from "node:assert/strict";
import { easyrpgReasonText, looksLikeRm2kTarget, normalizeEasyrpgMode } from "./easyrpg.ts";

test("EasyRPG mode normalizes to '', on or off", () => {
  assert.equal(normalizeEasyrpgMode(" ON "), "on");
  assert.equal(normalizeEasyrpgMode("off"), "off");
  assert.equal(normalizeEasyrpgMode("maybe"), "");
  assert.equal(normalizeEasyrpgMode(null), "");
});

test("reasons are shown only for RPG Maker 2000/2003 games", () => {
  assert.equal(easyrpgReasonText("rm2k", "easyrpg_missing"), "EasyRPG Player is not installed.");
  assert.match(easyrpgReasonText("rm2k", "dynrpg"), /DynRPG/);
  assert.equal(easyrpgReasonText("rm2k", "easyrpg_off"), "EasyRPG is off for this game.");
  assert.equal(easyrpgReasonText("rm2k", "wine_settings"), "");
  assert.equal(easyrpgReasonText("mv", "easyrpg_missing"), "");
});

test("RPG_RT.exe targets", () => {
  assert.ok(looksLikeRm2kTarget("/games/x/RPG_RT.exe"));
  assert.ok(looksLikeRm2kTarget("C:\\Games\\x\\rpg_rt.EXE"));
  assert.ok(!looksLikeRm2kTarget("/games/x/Game.exe"));
});
