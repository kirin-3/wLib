// SPDX-License-Identifier: GPL-3.0-or-later
// Browser mock for the Unity decensor card. `localStorage["wlib-mock-decensor"]`
// picks the case: "il2cpp" (default, like the other Unity mocks), "mono" (Mono
// game with mosaic names),
// "nothing" (nothing found), "encrypted" (unreadable bundles), "installed"
// (UniversalUnityDemosaics installed, log read), "exhausted" (every option
// tried), "be6mono" (BepInEx 6 Mono installed) and "offline" (GitHub unreachable).
import type {
  DecensorInstalled,
  DecensorPack,
  DecensorPackId,
  DecensorRecommendation,
  DecensorScan,
  DecensorTarget,
  UnityDecensorState,
} from "../api";

export type MockDecensorCase = "mono" | "il2cpp" | "nothing" | "encrypted" | "installed" | "exhausted" | "be6mono" | "offline";

const CASES: readonly MockDecensorCase[] = ["mono", "il2cpp", "nothing", "encrypted", "installed", "exhausted", "be6mono", "offline"];

export const mockDecensorCase = (): MockDecensorCase => {
  try {
    const value = localStorage.getItem("wlib-mock-decensor");
    return CASES.find((item) => item === value) ?? "il2cpp";
  } catch {
    return "il2cpp";
  }
};

const UUD_OPTIONS = [
  ["DumbRenderer"],
  ["CombinedMesh", "DumbRenderer"],
  ["ShaderReplace", "DumbRenderer"],
  ["MaterialReplace"],
  ["CubismModel"],
  ["DumbType"],
];

const emptyScan = (): DecensorScan => ({
  asset_names: [],
  code_names: [],
  uud_keyword: false,
  live2d: false,
  unreadable_bundles: 0,
  files_read: 42,
  bytes_read: 180_000_000,
  cancelled: false,
});

const scanFor = (kind: MockDecensorCase): DecensorScan => {
  const scan = emptyScan();
  if (kind === "il2cpp") {
    scan.asset_names = ["CensorEffectMat_Smooth", "FX/Censor"];
    scan.code_names = ["enableMosaic"];
    scan.uud_keyword = true;
  } else if (kind === "encrypted") {
    scan.unreadable_bundles = 120;
  } else if (kind !== "nothing") {
    scan.asset_names = ["MosaicField", "Mosaic_Body_Mat"];
    scan.uud_keyword = true;
  }
  return scan;
};

const recommendationFor = (kind: MockDecensorCase, scan: DecensorScan): DecensorRecommendation => {
  const names = scan.asset_names.slice(0, 3).map((detail) => ({ code: "name" as const, detail }));
  if (kind === "il2cpp") return { pack: "sw", reasons: [{ code: "il2cpp", detail: "" }, ...names], uud_start: 0 };
  if (kind === "be6mono") return { pack: "sw", reasons: [{ code: "bepinex6_mono", detail: "" }, ...names], uud_start: 0 };
  if (!scan.asset_names.length && !scan.code_names.length) return { pack: "sw", reasons: [{ code: "wider_search", detail: "" }], uud_start: 0 };
  return { pack: "uud", reasons: [{ code: "uud_log", detail: "" }, ...names], uud_start: 0 };
};

const targetFor = (kind: MockDecensorCase): DecensorTarget => (kind === "il2cpp" ? "be6-il2cpp" : kind === "be6mono" ? "be6-mono" : "be5-mono");

interface MockDecensorGame {
  scan: DecensorScan | null;
  installed: { pack: DecensorPackId; option: number; tried: string[]; played: boolean } | null;
}

export class MockUnityDecensor {
  games = new Map<number, MockDecensorGame>();

  backend(): "mono" | "il2cpp" {
    return mockDecensorCase() === "il2cpp" ? "il2cpp" : "mono";
  }

  game(gameId: number): MockDecensorGame {
    let game = this.games.get(gameId);
    if (!game) {
      const kind = mockDecensorCase();
      game = { scan: null, installed: null };
      if (kind === "installed") {
        game.scan = scanFor(kind);
        game.installed = { pack: "uud", option: 1, tried: ["uud:0", "uud:1"], played: true };
      } else if (kind === "exhausted") {
        game.scan = scanFor(kind);
        game.installed = {
          pack: "uud",
          option: 5,
          tried: ["sw:0", ...UUD_OPTIONS.map((_, index) => `uud:${index}`)],
          played: true,
        };
      }
      this.games.set(gameId, game);
    }
    return game;
  }

  optionCount(pack: DecensorPackId): number {
    return pack === "uud" && targetFor(mockDecensorCase()) === "be5-mono" ? UUD_OPTIONS.length : 1;
  }

  packs(): DecensorPack[] {
    const kind = mockDecensorCase();
    const row = (id: DecensorPackId): DecensorPack => {
      const sw = id === "sw";
      const pack: DecensorPack = {
        id,
        name: sw ? "SW_Decensor" : "UniversalUnityDemosaics",
        author: sw ? "trimmerpop" : "ManlyMarco",
        license: sw ? "" : "GPL-3.0",
        repo_url: sw ? "https://github.com/trimmerpop/SW_Decensor" : "https://github.com/ManlyMarco/UniversalUnityDemosaics",
        version: kind === "offline" ? "" : sw ? "0.7.4.2" : "1.7",
        release_url: "",
        available: true,
        reason_code: "",
        reason: "",
        options: this.optionCount(id),
        most_likely: false,
      };
      if (kind === "offline") {
        Object.assign(pack, { available: false, options: 0, reason_code: "release_unavailable", reason: "The release could not be loaded: <urlopen error [Errno -3] Temporary failure in name resolution>" });
      } else if (kind === "be6mono" && !sw) {
        Object.assign(pack, { available: false, options: 0, reason_code: "needs_bepinex5", reason: "Needs BepInEx 5 for Mono games" });
      }
      return pack;
    };
    return [row("sw"), row("uud")];
  }

  state(gameId: number): UnityDecensorState {
    const kind = mockDecensorCase();
    const game = this.game(gameId);
    const packs = this.packs();
    const recommendation = game.scan ? recommendationFor(kind, game.scan) : null;
    if (recommendation) {
      const available = packs.filter((pack) => pack.available).map((pack) => pack.id);
      const pick = available.includes(recommendation.pack) ? recommendation.pack : available[0];
      for (const pack of packs) pack.most_likely = pack.id === pick;
    }
    let installed: DecensorInstalled | null = null;
    if (game.installed) {
      const { pack, option, tried, played } = game.installed;
      const options = this.optionCount(pack);
      const all = [...Array.from({ length: this.optionCount("sw") }, (_, i) => `sw:${i}`), ...Array.from({ length: this.optionCount("uud") }, (_, i) => `uud:${i}`)];
      const usable = all.filter((key) => packs.some((row) => row.available && key.startsWith(`${row.id}:`)) || key.startsWith(`${pack}:`));
      installed = {
        pack,
        name: pack === "sw" ? "SW_Decensor" : "UniversalUnityDemosaics",
        version: pack === "sw" ? "0.7.4.2" : "1.7",
        target: targetFor(kind),
        target_matches: true,
        option,
        options,
        option_plugins: pack === "sw" ? ["SW_Decensor"] : UUD_OPTIONS[option] ?? [],
        tried: tried.length,
        exhausted: usable.every((key) => tried.includes(key)),
        log: !played
          ? { state: "not_played", changed: null, errors: [] }
          : kind === "exhausted"
            ? { state: "not_loaded", changed: null, errors: ["Could not load [Dumb Type Demosaic 1.7] because it has missing dependencies"] }
            : { state: "loaded", changed: pack === "uud" ? 3 : null, errors: [] },
      };
    }
    return {
      success: true,
      mock: true,
      supported: true,
      backend: this.backend(),
      target: targetFor(kind),
      target_label: { "be5-mono": "BepInEx 5 Mono", "be6-mono": "BepInEx 6 Mono", "be6-il2cpp": "BepInEx 6 IL2CPP", "be6-il2cpp-pre1": "BepInEx 6 IL2CPP (pre.1)" }[targetFor(kind)],
      needs_bepinex: kind !== "be6mono" && kind !== "installed" && kind !== "exhausted" && !game.installed,
      scan: game.scan,
      low_chance: Boolean(game.scan && !game.scan.asset_names.length && !game.scan.code_names.length && !game.scan.unreadable_bundles && !game.scan.live2d),
      packs,
      recommendation,
      installed,
    };
  }

  finishScan(gameId: number, cancelled: boolean): DecensorScan {
    const game = this.game(gameId);
    const scan = { ...scanFor(mockDecensorCase()), cancelled };
    game.scan = cancelled ? null : scan;
    return scan;
  }

  install(gameId: number, pack: DecensorPackId): string {
    const packs = this.packs();
    const row = packs.find((item) => item.id === pack);
    if (!row?.available) return row?.reason || "Unknown decensor pack";
    const game = this.game(gameId);
    game.installed = { pack, option: 0, tried: [`${pack}:0`], played: false };
    return "";
  }

  next(gameId: number): { error?: string; error_code?: string; message?: string } {
    const game = this.game(gameId);
    const installed = game.installed;
    if (!installed) return { error: "No decensor pack is installed" };
    const count = this.optionCount(installed.pack);
    for (let step = 1; step <= count; step++) {
      const index = (installed.option + step) % count;
      if (!installed.tried.includes(`${installed.pack}:${index}`)) {
        installed.option = index;
        installed.tried.push(`${installed.pack}:${index}`);
        installed.played = false;
        return { message: `Option ${index + 1} of ${count} is on.` };
      }
    }
    const other: DecensorPackId = installed.pack === "sw" ? "uud" : "sw";
    const otherRow = this.packs().find((row) => row.id === other);
    if (otherRow?.available) {
      const otherCount = this.optionCount(other);
      for (let index = 0; index < otherCount; index++) {
        if (!installed.tried.includes(`${other}:${index}`)) {
          game.installed = { pack: other, option: index, tried: [...installed.tried, `${other}:${index}`], played: false };
          return { message: `Moved to ${otherRow.name}, option ${index + 1}.` };
        }
      }
    }
    return { error: "No options are left. Every option of both packs was tried.", error_code: "decensor_exhausted" };
  }

  remove(gameId: number): void {
    this.game(gameId).installed = null;
  }
}
