// SPDX-License-Identifier: GPL-3.0-or-later
// Browser-preview mocks for the Mods tab (core/api_mixins/mods.py).
//
// localStorage switches:
// - "wlib-mock-mods" = "demo": installed games start with three mods (one on,
//   two that share files, one made for an older version).
// - "wlib-mock-mods" = "updated": as "demo", after an update turned the mods
//   off (tab badge, notes, changed files, "Turn the same mods on").
// - "wlib-mock-mods" = "added": as "updated", and the update kept the user's
//   added files as a mod. "added-only": that mod alone.
// - "wlib-mock-mod-preview" = "clear" (default), "unclear" or "patcher": what
//   the next "Add mod from file/folder" finds.
// - "wlib-mock-mod-notices" = "repaired": at start, game 1 had an unfinished
//   mod change that was undone (one toast).
// Install recipes: see ./recipes.ts.
import { readMockLaunchTargets } from "./launchTargets";
import { respondMockRecipeJob } from "./recipes";
import { isMadeForMismatch } from "../../utils/gameMods";
import type {
  ApiBasicResponse,
  GameMod,
  GameModAction,
  GameModInspectResult,
  GameModJobResult,
  GameModNotice,
  GameModPreview,
  GameModRestoreWarning,
  GameModStatus,
  GameModsResponse,
  GameRecord,
  UpdateModMismatch,
} from "../api";

// Slow enough for the 500 ms status poll to show the progress line.
const MOCK_JOB_MS = 700;
const GAME_RUNNING = "Close the game before changing its mods.";
const BUSY = "Mods are being changed for this game. Wait for it to finish.";

export interface MockMod {
  id: string;
  name: string;
  enabled: boolean;
  made_for: string;
  source: string;
  target: string;
  files: string[];
  size: number;
  added_at: string;
  note: GameMod["note"];
  /** Added from a file: wLib knows its size and SHA-256. */
  hasHash?: boolean;
  recipe?: { id: string; name: string } | null;
  addedByHand?: boolean;
}

export interface MockModGame {
  mods: MockMod[];
  badge: boolean;
  restore_set: string[];
}

interface MockStaged {
  gameId: number;
  name: string;
  madeFor: string;
  folders: string[];
  files: Record<string, string[]>;
}

const readSwitch = (key: string): string => {
  try {
    return localStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
};

const idle = (): GameModStatus => ({
  success: true,
  running: false,
  finished: false,
  action: "",
  done: 0,
  total: 0,
  result: null,
});

const demoMods = (version: string, state: string): MockModGame => {
  const updated = state !== "demo";
  // The same version with its last number one lower: 1.0.8s -> 1.0.7s.
  const older = version ? version.replace(/(\d+)(?!.*\d)/, (n) => String(Math.max(0, Number(n) - 1))) : "0.4";
  const note = (changed: string[]): GameMod["note"] =>
    updated ? { from_version: older, to_version: version || "0.5", changed } : null;
  const mods: MockMod[] = [
    {
      id: "a1b2c3d4e5f6",
      name: "Uncensor patch",
      enabled: !updated,
      made_for: updated ? older : version || "0.5",
      source: "Uncensor-patch.zip",
      target: "",
      files: ["www/img/pictures/cg01.png", "www/img/pictures/cg02.png", "www/img/pictures/cg03.png", "www/img/pictures/cg04.png", "www/js/plugins.js"],
      size: 18_400_000,
      added_at: "2026-11-02T18:20:00",
      note: note(["www/js/plugins.js"]),
      // The demo recipe in ./recipes.ts added it: "Check again" after an update.
      recipe: { id: "6f1c8d2e-1b2c-4d5e-8f90-123456789abc", name: "English translation + uncensor" },
    },
    {
      id: "0f1e2d3c4b5a",
      name: "Walkthrough mod",
      enabled: !updated,
      made_for: older,
      source: "WT_mod.7z",
      target: "",
      files: ["www/js/plugins/Walkthrough.js", "www/img/pictures/cg01.png", "www/img/pictures/cg02.png", "www/img/pictures/cg03.png", "www/img/pictures/cg04.png"],
      size: 2_100_000,
      added_at: "2026-11-05T09:12:00",
      note: note([]),
    },
    {
      id: "9a8b7c6d5e4f",
      name: "English translation",
      enabled: false,
      made_for: "",
      source: "Translation",
      target: "www",
      files: ["data/Map001.json", "data/CommonEvents.json"],
      size: 640_000,
      added_at: "2026-11-20T21:40:00",
      note: null,
    },
  ];
  const result: MockModGame = { mods, badge: updated, restore_set: updated ? ["a1b2c3d4e5f6", "0f1e2d3c4b5a"] : [] };
  if (!state.startsWith("added")) return result;
  const carried: MockMod = {
    id: "c0ffee123456",
    name: `Added files from ${older}`,
    enabled: false,
    made_for: older,
    source: "",
    target: "",
    files: ["www/data/German.json", "www/fonts/german.ttf"],
    size: 220_800,
    added_at: "2026-12-24T10:00:00",
    note: note([]),
    addedByHand: true,
  };
  if (state === "added-only") return { mods: [carried], badge: true, restore_set: [carried.id] };
  return { ...result, mods: [...mods, carried], restore_set: [...result.restore_set, carried.id] };
};

const key = (path: string): string => path.toLowerCase();

const modPaths = (mod: MockMod): string[] =>
  [...new Set(mod.files.map((file) => key(mod.target ? `${mod.target}/${file}` : file)))];

export class MockGameMods {
  games = new Map<string, MockModGame>();
  staged = new Map<string, MockStaged>();
  jobs = new Map<number, GameModStatus>();
  notices: GameModNotice[] = [];
  noticesTaken = false;

  state(game: GameRecord): MockModGame {
    const key = `${game.id}:${game.exe_path}`;
    let entry = this.games.get(key);
    if (!entry) {
      const mode = readSwitch("wlib-mock-mods");
      entry = ["demo", "updated", "added", "added-only"].includes(mode)
        ? demoMods(game.version ?? "", mode)
        : { mods: [], badge: false, restore_set: [] };
      this.games.set(key, entry);
    }
    return entry;
  }

  mismatchedEnabledMods(game: GameRecord | undefined, newVersion: string): UpdateModMismatch[] {
    if (!game || !String(game.exe_path ?? "").trim()) return [];
    const entry = this.state(game);
    return entry.mods
      .filter((mod) => mod.enabled && isMadeForMismatch(mod.made_for, newVersion))
      .map((mod) => ({ id: mod.id, name: mod.name, made_for: mod.made_for.trim() }));
  }

  payload(entry: MockModGame): GameMod[] {
    const names = new Map(entry.mods.map((mod) => [mod.id, mod.name]));
    return entry.mods.map((mod) => {
      const mine = new Set(modPaths(mod));
      const shares = entry.mods
        .filter((other) => other.id !== mod.id)
        .map((other) => {
          const paths = modPaths(other).filter((path) => mine.has(path));
          return { id: other.id, name: names.get(other.id) ?? other.id, count: paths.length, paths };
        })
        .filter((share) => share.count > 0);
      return {
        id: mod.id,
        name: mod.name,
        enabled: mod.enabled,
        made_for: mod.made_for,
        source: mod.source,
        target: mod.target,
        file_count: mine.size,
        size: mod.size,
        added_at: mod.added_at,
        note: mod.note,
        shares,
        has_source_hash: mod.hasHash ?? /\.(zip|7z|rar)$/i.test(mod.source),
        recipe: mod.recipe ?? null,
        added_by_hand: mod.addedByHand === true,
      };
    });
  }

  private restoreChanged(entry: MockModGame): string[] {
    return entry.restore_set
      .map((id) => entry.mods.find((mod) => mod.id === id))
      .filter((mod): mod is MockMod => Boolean(mod?.note?.changed.length))
      .map((mod) => mod.name);
  }

  private restoreWarnings(entry: MockModGame, folderVersion: string): GameModRestoreWarning[] {
    const wanted = new Set(entry.restore_set);
    const result: GameModRestoreWarning[] = [];
    for (const mod of entry.mods) {
      if (!wanted.has(mod.id)) continue;
      const changedFiles = Boolean(mod.note?.changed.length);
      const versionMismatch = isMadeForMismatch(mod.made_for, folderVersion);
      if (!changedFiles && !versionMismatch) continue;
      result.push({
        id: mod.id,
        name: mod.name,
        changed_files: changedFiles,
        made_for: versionMismatch ? mod.made_for.trim() : "",
      });
    }
    return result;
  }

  start(
    gameId: number,
    action: GameModAction,
    work: () => GameModJobResult,
    blocked: string | null,
  ): ApiBasicResponse {
    if (blocked) return { success: false, error_code: "game_running", error: blocked };
    if (this.jobs.get(gameId)?.running) return { success: false, error_code: "game_busy", error: BUSY };
    const status: GameModStatus = { ...idle(), running: true, action, total: 4_000_000 };
    this.jobs.set(gameId, status);
    window.setTimeout(() => {
      status.done = 2_000_000;
    }, MOCK_JOB_MS / 2);
    window.setTimeout(() => {
      status.running = false;
      status.finished = true;
      status.done = status.total;
      try {
        status.result = work();
      } catch (exc) {
        status.result = { success: false, error: exc instanceof Error ? exc.message : String(exc) };
      }
      window.dispatchEvent(new CustomEvent("wlib-mods-changed", { detail: { game_id: gameId } }));
    }, MOCK_JOB_MS);
    return { success: true, mock: true };
  }

  private inspect(game: GameRecord, kind: string, path: string): GameModInspectResult {
    const mode = readSwitch("wlib-mock-mod-preview") || "clear";
    const stagedId = Math.random().toString(16).slice(2, 14).padEnd(12, "0");
    const base = path.split(/[\\/]/).filter(Boolean).pop() ?? "Mod";
    const name = kind === "file" ? base.replace(/\.(zip|7z|rar|tar(\.\w+)?)$/i, "") : base;
    const files: Record<string, string[]> = mode === "patcher"
      ? { "": ["Patcher.exe", "readme.txt"] }
      : mode === "unclear"
        ? { "": ["Part A/data/a.json", "Part B/data/b.json"], "Part A": ["data/a.json"], "Part B": ["data/b.json"] }
        : { "": [`${name}/www/js/plugins.js`, `${name}/www/img/pictures/cg10.png`, `${name}/readme.txt`], [name]: ["www/js/plugins.js", "www/img/pictures/cg10.png", "readme.txt"] };
    const folders = Object.keys(files);
    this.staged.set(stagedId, { gameId: game.id, name, madeFor: game.version ?? "", folders, files });
    const best = mode === "clear" ? name : mode === "unclear" ? "Part A" : null;
    return {
      success: true,
      staged_id: stagedId,
      name,
      made_for: game.version ?? "",
      clear: mode === "clear",
      not_drop_in: mode === "patcher",
      candidates: mode === "unclear"
        ? [{ root: "Part A", target: "www", score: 0.5 }, { root: "Part B", target: "www", score: 0.5 }]
        : best ? [{ root: best, target: "", score: 1 }] : [],
      preview: best === null ? null : this.preview(game, stagedId, best, mode === "unclear" ? "www" : ""),
      mod_folders: folders,
      game_folders: ["", "www", "www/data", "www/img", "www/js"],
    };
  }

  private preview(game: GameRecord, stagedId: string, root: string, target: string): GameModPreview {
    const staged = this.staged.get(stagedId);
    const files = staged?.files[root] ?? [];
    const enabled = new Set(this.state(game).mods.filter((mod) => mod.enabled).flatMap(modPaths));
    const paths = files.map((file) => key(target ? `${target}/${file}` : file));
    const known = new Set(["www/js/plugins.js", "www/data/a.json", "www/img/pictures/cg01.png"]);
    const replaced = paths.filter((path) => known.has(path)).length;
    return {
      root,
      target,
      files: paths.length,
      new: paths.length - replaced,
      replaced,
      shared: paths.filter((path) => enabled.has(path)).length,
      shared_with: paths.some((path) => enabled.has(path)) ? ["Uncensor patch"] : [],
      case_duplicates: [],
      compiled_warnings: [],
      size: 1_250_000 * paths.length,
    };
  }

  respond(
    method: string,
    args: unknown[],
    ctx: { game: (id: number) => GameRecord | undefined; isRunning: (id: number) => boolean },
  ): unknown {
    if (method === "take_mod_notices") {
      if (readSwitch("wlib-mock-mod-notices") === "repaired" && !this.noticesTaken) {
        const game = ctx.game(1);
        this.notices.push({ game_id: 1, title: game?.title ?? "A game", complete: true });
      }
      this.noticesTaken = true;
      const notices = this.notices;
      this.notices = [];
      return notices;
    }
    const gameId = Number(args[0]);
    if (method === "get_game_mod_status" || method === "get_recipe_apply_status") return { ...(this.jobs.get(gameId) ?? idle()), mock: true };
    if (method === "cancel_game_mod_job") return { success: false, error: "No mod job is running for this game." };
    let game = ctx.game(gameId);
    const targetId = args.at(-1);
    if (game && typeof targetId === "number" && args.length > 1) {
      const target = readMockLaunchTargets().find(t => t.id === targetId && t.game_id === gameId && t.version_kind);
      if (!target) return { success: false, error: "Version not found." };
      game = { ...game, exe_path: target.exe_path, version: target.version || "" };
    }
    if (!game) return { success: false, error: "Game was not found" };
    if (!String(game.exe_path ?? "").trim()) return { success: false, error: "Mods are only for installed games." };
    const entry = this.state(game);
    const running = ctx.isRunning(gameId) ? GAME_RUNNING : null;
    const busy = (): ApiBasicResponse | null =>
      this.jobs.get(gameId)?.running ? { success: false, error_code: "game_busy", error: BUSY } : null;
    switch (method) {
      case "get_game_mods": {
        const folderVersion = String(game.version ?? "").trim();
        const response: GameModsResponse = {
          success: true,
          game_id: gameId,
          folder_version: folderVersion,
          mods: this.payload(entry),
          badge: entry.badge,
          restore_set: [...entry.restore_set],
          restore_changed: this.restoreChanged(entry),
          restore_warnings: this.restoreWarnings(entry, folderVersion),
          status: { ...(this.jobs.get(gameId) ?? idle()) },
        };
        return response;
      }
      case "mark_game_mods_seen":
        entry.badge = false;
        return { success: true };
      case "inspect_mod_source": {
        const options = (args[1] ?? {}) as { kind?: string; path?: string };
        if ((options.kind !== "file" && options.kind !== "folder") || !options.path) return { success: false, error: "Choose a mod file or folder." };
        return this.start(gameId, "inspect", () => this.inspect(game, options.kind ?? "file", options.path ?? ""), null);
      }
      case "get_mod_preview": {
        const stagedId = String(args[1]);
        const choice = (args[2] ?? {}) as { root?: string; target?: string };
        if (!this.staged.has(stagedId)) return { success: false, error: "This mod preview is not valid any more." };
        return { success: true, preview: this.preview(game, stagedId, choice.root ?? "", choice.target ?? "") };
      }
      case "discard_mod_source":
        this.staged.delete(String(args[1]));
        return { success: true };
      case "add_game_mod": {
        const stagedId = String(args[1]);
        const staged = this.staged.get(stagedId);
        const options = (args[2] ?? {}) as { root: string; target: string; name: string; made_for: string; enable: boolean };
        if (!staged) return { success: false, error: "This mod preview is not valid any more. Add the mod again." };
        if (!options.name?.trim()) return { success: false, error: "Enter a name for the mod." };
        return this.start(gameId, "add", () => {
          this.staged.delete(stagedId);
          const mod: MockMod = {
            id: stagedId,
            name: options.name.trim(),
            enabled: options.enable,
            made_for: options.made_for.trim(),
            source: staged.name,
            target: options.target,
            files: staged.files[options.root] ?? [],
            size: 1_250_000 * (staged.files[options.root]?.length ?? 0),
            added_at: new Date().toISOString().slice(0, 19),
            note: null,
          };
          entry.mods.push(mod);
          return { success: true, mod_id: mod.id, mods: this.payload(entry) };
        }, options.enable ? running : null);
      }
      case "set_game_mod_enabled": {
        const mod = entry.mods.find((item) => item.id === args[1]);
        if (!mod || typeof args[2] !== "boolean") return { success: false, error: "The mod change is not valid." };
        const enabled = args[2];
        return this.start(gameId, enabled ? "enable" : "disable", () => {
          mod.enabled = enabled;
          if (enabled) {
            mod.note = null;
            entry.restore_set = entry.restore_set.filter((id) => id !== mod.id);
          }
          return { success: true, mods: this.payload(entry) };
        }, running);
      }
      case "set_game_mod_order": {
        const order = args[1];
        if (!Array.isArray(order)) return { success: false, error: "The mod order is not valid." };
        return this.start(gameId, "order", () => {
          const byId = new Map(entry.mods.map((mod) => [mod.id, mod]));
          if (order.length !== byId.size || order.some((id) => !byId.has(String(id)))) {
            throw new Error("The mod list changed. Open the Mods tab again.");
          }
          entry.mods = order.map((id) => byId.get(String(id))).filter((mod): mod is MockMod => Boolean(mod));
          return { success: true, mods: this.payload(entry) };
        }, running);
      }
      case "update_game_mod": {
        const blocked = busy();
        if (blocked) return blocked;
        const mod = entry.mods.find((item) => item.id === args[1]);
        const fields = (args[2] ?? {}) as { name?: string; made_for?: string };
        if (!mod) return { success: false, error: "This mod is not in the list." };
        if (fields.name !== undefined) {
          if (!fields.name.trim()) return { success: false, error: "Enter a name." };
          mod.name = fields.name.trim();
        }
        if (fields.made_for !== undefined) mod.made_for = fields.made_for.trim();
        return { success: true, name: mod.name, made_for: mod.made_for };
      }
      case "remove_game_mod": {
        const mod = entry.mods.find((item) => item.id === args[1]);
        if (!mod) return { success: false, error: "This mod is not in the list." };
        return this.start(gameId, "remove", () => {
          entry.mods = entry.mods.filter((item) => item.id !== mod.id);
          entry.restore_set = entry.restore_set.filter((id) => id !== mod.id);
          return { success: true, mods: this.payload(entry) };
        }, running);
      }
      case "restore_mods_after_update": {
        const warnings = this.restoreWarnings(entry, String(game.version ?? "").trim());
        if (warnings.length && args[1] !== true) {
          return {
            success: false,
            error_code: "mods_changed_files",
            error: "Some mods replace changed files or were made for another version.",
            mods: warnings.map((item) => item.name),
            warnings,
          };
        }
        return this.start(gameId, "restore", () => {
          for (const mod of entry.mods) {
            if (entry.restore_set.includes(mod.id)) {
              mod.enabled = true;
              mod.note = null;
            }
          }
          entry.restore_set = [];
          return { success: true, mods: this.payload(entry) };
        }, running);
      }
      case "make_recipe_from_mods":
      case "check_recipe":
      case "apply_recipe":
        return respondMockRecipeJob(this, method, args, game, entry, running);
      default:
        return undefined;
    }
  }
}
