// SPDX-License-Identifier: GPL-3.0-or-later
import type {
  RpgmPluginAddAgainItem,
  RpgmPluginAddAgainResultItem,
  RpgmPluginBackupState,
  RpgmPluginBlocker,
  RpgmPluginEngine,
  RpgmPluginEntry,
  RpgmPluginInspectResponse,
  RpgmPluginIssue,
  RpgmPluginPreviewWarning,
  RpgmPluginsAddAgainResponse,
  RpgmPluginShelfDeleteResponse,
  RpgmPluginsShelf,
  RpgmPluginsState,
  RpgmShelfPlugin,
} from "../api";

// Stateful browser mock of the RPG Maker plugin list & shelf. Pick a scenario
// per game with localStorage `wlib-mock-rpgm-plugins` ({"<game id>": "<name>"})
// or for every game with `?mock_rpgm_plugins=<name>`. Names: default, long, mv,
// empty, unreadable, changed, invalid_backup, load_error, stale, add_again,
// add_again_conflict, shelf_damaged.
// `?mock_rpgm_plugins_delay=<ms>` (or localStorage
// `wlib-mock-rpgm-plugins-delay`) slows each load.

type FileState = "ok" | "case" | "missing" | "unsafe";

interface MockPlugin {
  name: string;
  description: string;
  enabled: boolean;
  file: FileState;
  base: string[];
  orderAfter: string[];
  added: boolean;
  sha256: string;
}

interface MockShelfItem extends RpgmShelfPlugin {
  paramCount: number;
  fixedNames: string[];
  bases: string[];
  hasHeader: boolean;
  utf8Valid: boolean;
}

interface MockGameRecord {
  name: string;
  sha256: string;
  description: string;
  enabled: boolean;
  targets: string[];
  conflictFile?: boolean;
}

interface MockPluginGame {
  scenario: string;
  engine: RpgmPluginEngine;
  plugins: MockPlugin[];
  backup: MockPlugin[] | null;
  backupInvalid: string;
  readable: boolean;
  reason: string;
  revision: number;
  staleOnce: boolean;
  records: MockGameRecord[];
}

const RESERVED_WIN = new Set([
  "CON",
  "PRN",
  "AUX",
  "NUL",
  ...Array.from({ length: 9 }, (_, i) => `COM${i + 1}`),
  ...Array.from({ length: 9 }, (_, i) => `LPT${i + 1}`),
]);

const validateMockName = (name: string): string | null => {
  if (!name) return "Enter a plugin name";
  if (name.length > 100) return "Plugin name is longer than 100 characters";
  if (name.startsWith(" ") || name.startsWith(".") || name.endsWith(" ") || name.endsWith(".")) {
    return "Plugin name cannot start or end with a space or dot";
  }
  if (/[\x00-\x1f\x7f-\x9f]/.test(name)) return "Plugin name cannot contain control characters";
  const bad = name.match(/[/\\:*?"<>|#%]/);
  if (bad) return `Plugin name cannot contain '${bad[0]}'`;
  const base = (name.split(".")[0] ?? "").trimEnd().toUpperCase();
  if (RESERVED_WIN.has(base)) return `'${name}' is a reserved Windows name`;
  return null;
};

const plugin = (name: string, extra: Partial<MockPlugin> = {}): MockPlugin => ({
  name,
  description: "",
  enabled: true,
  file: "ok",
  base: [],
  orderAfter: [],
  added: false,
  sha256: "",
  ...extra,
});

const defaultPlugins = (): MockPlugin[] => [
  plugin("CoreEngine", { description: "Shared functions that other plugins need" }),
  plugin("MessagePlus", { description: "Adds message window options", base: ["CoreEngine"], file: "case" }),
  plugin("BattleHud", { description: "Shows a battle HUD", base: ["CoreEngine"] }),
  plugin("-----", { description: "Divider" }),
  plugin("Addon", { description: "Extends LateCore", orderAfter: ["LateCore"] }),
  plugin("LateCore", { description: "Loaded late" }),
  plugin("-----", { description: "Divider" }),
  plugin("GoneOn", { description: "Its file was deleted", file: "missing" }),
  plugin("GoneOff", { description: "Off and without a file", enabled: false, file: "missing" }),
  plugin("TextLog", { description: "メッセージログを表示します", enabled: false }),
  plugin("Author/Minimap", { description: "Map overlay in a subfolder" }),
  plugin("../../outside", { description: "Unsafe name", enabled: false, file: "unsafe" }),
];

const longPlugins = (): MockPlugin[] =>
  Array.from({ length: 150 }, (_, i) =>
    plugin(`Plugin${String(i + 1).padStart(3, "0")}`, {
      description: `Mock plugin number ${i + 1}`,
      enabled: i % 7 !== 3,
    }),
  );

const clone = (plugins: MockPlugin[]): MockPlugin[] =>
  plugins.map((item) => ({ ...item, base: [...item.base], orderAfter: [...item.orderAfter] }));

const readSetting = (urlKey: string, storageKey: string, gameId: number): string => {
  try {
    const raw = localStorage.getItem(storageKey) || "";
    if (raw && !raw.startsWith("{")) return raw;
    const map: unknown = JSON.parse(raw || "{}");
    if (typeof map === "object" && map !== null) {
      const value = (map as Record<string, unknown>)[String(gameId)];
      if (typeof value === "string") return value;
    }
  } catch {
    // ignore a broken mock setting
  }
  try {
    if (typeof window !== "undefined" && window.location?.search) {
      return new URLSearchParams(window.location.search).get(urlKey) ?? "";
    }
  } catch {
    // no URL in node tests
  }
  return "";
};

const readDelay = (): number => {
  let raw = "";
  try {
    raw = localStorage.getItem("wlib-mock-rpgm-plugins-delay") ?? "";
  } catch {
    raw = "";
  }
  try {
    if (!raw && typeof window !== "undefined" && window.location?.search) {
      raw = new URLSearchParams(window.location.search).get("mock_rpgm_plugins_delay") ?? "";
    }
  } catch {
    raw = "";
  }
  const value = Number(raw);
  return Number.isFinite(value) && value > 0 ? Math.min(value, 10000) : 0;
};

const sameList = (a: MockPlugin[], b: MockPlugin[], statuses: boolean): boolean =>
  a.length === b.length &&
  a.every((item, i) => {
    const other = b[i];
    return (
      other !== undefined &&
      item.name === other.name &&
      item.description === other.description &&
      (!statuses || item.enabled === other.enabled)
    );
  });

const defaultShelf = (): MockShelfItem[] => [
  {
    name: "ScaleFix",
    sha256: "b".repeat(64),
    size: 4096,
    description: "Fixes window scaling on high-DPI screens",
    targets: ["MV", "MZ"],
    added_at: "2026-12-01T10:00:00+00:00",
    paramCount: 2,
    fixedNames: ["ScaleFix"],
    bases: [],
    hasHeader: true,
    utf8Valid: true,
  },
  {
    name: "SkipTitle",
    sha256: "c".repeat(64),
    size: 1820,
    description: "Skips the title screen straight into a new game",
    targets: ["MZ"],
    added_at: "2026-12-02T11:00:00+00:00",
    paramCount: 1,
    fixedNames: ["SkipTitle"],
    bases: [],
    hasHeader: true,
    utf8Valid: true,
  },
];

interface MockFileSpec {
  stem: string;
  sha256: string;
  size: number;
  description: string;
  targets: string[];
  paramCount: number;
  fixedNames: string[];
  bases: string[];
  hasHeader: boolean;
  utf8Valid: boolean;
}

const mockFileForPath = (path: string): MockFileSpec => {
  const base = path.split(/[/\\]/).pop() ?? path;
  const stem = base.toLowerCase().endsWith(".js") ? base.slice(0, -3) : base;
  if (stem.startsWith("FpsLimit")) {
    return {
      stem,
      sha256: stem.includes("v2") ? "d".repeat(64) : "a".repeat(64),
      size: 5120,
      description: "Caps the frame rate to keep animation speed steady",
      targets: ["MZ"],
      paramCount: 4,
      fixedNames: ["FpsLimit"],
      bases: [],
      hasHeader: true,
      utf8Valid: true,
    };
  }
  if (stem === "ScaleFix") {
    return {
      stem,
      sha256: "e".repeat(64),
      size: 4512,
      description: "Newer scaling fix with aspect ratio lock",
      targets: ["MV", "MZ"],
      paramCount: 3,
      fixedNames: ["ScaleFix"],
      bases: [],
      hasHeader: true,
      utf8Valid: true,
    };
  }
  if (stem === "CoreEngine") {
    return {
      stem,
      sha256: "f".repeat(64),
      size: 2048,
      description: "Conflicting core plugin",
      targets: ["MZ"],
      paramCount: 1,
      fixedNames: ["CoreEngine"],
      bases: [],
      hasHeader: true,
      utf8Valid: true,
    };
  }
  return {
    stem,
    sha256: "9".repeat(64),
    size: 2400,
    description: "Custom RPG Maker plugin",
    targets: ["MZ"],
    paramCount: 2,
    fixedNames: [stem],
    bases: [],
    hasHeader: true,
    utf8Valid: true,
  };
};

export class MockRpgmPlugins {
  games = new Map<number, MockPluginGame>();
  shelf: MockShelfItem[] = defaultShelf();
  shelfDamaged = false;

  _game(gameId: number): MockPluginGame {
    let game = this.games.get(gameId);
    if (game) return game;
    const scenario = readSetting("mock_rpgm_plugins", "wlib-mock-rpgm-plugins", gameId) || "default";
    if (scenario === "shelf_damaged") this.shelfDamaged = true;
    const plugins =
      scenario === "long" ? longPlugins()
      : scenario === "empty" ? []
      : scenario === "mv" ? defaultPlugins().map((item) => (item.name === "CoreEngine" ? { ...item, enabled: false } : item))
      : defaultPlugins();
    game = {
      scenario,
      engine: scenario === "mv" || scenario === "long" ? "mv" : "mz",
      plugins,
      backup: null,
      backupInvalid: "",
      readable: true,
      reason: "",
      revision: 1,
      staleOnce: scenario === "stale",
      records: [],
    };
    if (scenario === "changed") {
      game.backup = clone(plugins);
      game.plugins = [...clone(plugins), plugin("UpdateAddon", { description: "Added by a game update" })];
    } else if (scenario === "invalid_backup") {
      game.backupInvalid = "The backup is not a readable plugin list: The plugin list has code after the $plugins array";
    } else if (scenario === "unreadable") {
      game.backup = clone(plugins);
      game.readable = false;
      game.reason = "The plugin list has code after the $plugins array";
    } else if (scenario === "add_again" || scenario === "add_again_conflict") {
      game.records = [
        {
          name: "ScaleFix",
          sha256: "b".repeat(64),
          description: "Fixes window scaling on high-DPI screens",
          enabled: true,
          targets: ["MV", "MZ"],
        },
        {
          name: "SkipTitle",
          sha256: "c".repeat(64),
          description: "Skips the title screen straight into a new game",
          enabled: false,
          targets: ["MZ"],
          conflictFile: scenario === "add_again_conflict",
        },
      ];
    }
    this.games.set(gameId, game);
    return game;
  }

  _shelfState(): RpgmPluginsShelf {
    if (this.shelfDamaged) {
      return {
        available: false,
        reason: "The plugin shelf file is damaged and cannot be read",
        plugins: [],
      };
    }
    return {
      available: true,
      reason: "",
      plugins: this.shelf.map(({ name, sha256, size, description, targets, added_at }) => ({
        name,
        sha256,
        size,
        description,
        targets: [...targets],
        added_at,
      })),
    };
  }

  _backupState(game: MockPluginGame): RpgmPluginBackupState {
    if (game.backupInvalid) return "invalid";
    if (!game.backup) return "none";
    if (!game.readable) return "changed";
    if (sameList(game.plugins, game.backup, true)) return "same";
    return sameList(game.plugins, game.backup, false) ? "toggles" : "changed";
  }

  _entries(game: MockPluginGame): RpgmPluginEntry[] {
    const loadedIndex = new Map<string, number>();
    const duplicate = new Set<number>();
    game.plugins.forEach((item, i) => {
      if (!item.enabled) return;
      if (loadedIndex.has(item.name)) duplicate.add(i);
      else loadedIndex.set(item.name, i);
    });
    const takenOver = new Set([...duplicate].map((i) => game.plugins[i]?.name ?? ""));
    const mz = game.engine === "mz";
    const neededBy: string[][] = game.plugins.map(() => []);
    if (mz) {
      game.plugins.forEach((item, i) => {
        if (loadedIndex.get(item.name) !== i) return;
        for (const base of item.base) {
          const target = loadedIndex.get(base);
          if (target !== undefined && !takenOver.has(base)) neededBy[target]?.push(item.name);
        }
      });
    }
    return game.plugins.map((item, index) => {
      const loaded = loadedIndex.get(item.name) === index;
      const issues: RpgmPluginIssue[] = [];
      if (duplicate.has(index)) {
        issues.push({ code: "duplicate", level: "note", names: [] });
      } else {
        if (item.file === "unsafe") issues.push({ code: "unsafe_name", level: "warning", names: [] });
        if (item.file === "missing") {
          issues.push({ code: "missing_file", level: loaded ? "warning" : "note", names: [] });
        }
        if (item.file === "case") issues.push({ code: "case_mismatch", level: "note", names: [] });
        if (mz && loaded) {
          const missing = item.base.filter((name) => !loadedIndex.has(name));
          if (missing.length) issues.push({ code: "missing_dependency", level: "warning", names: missing });
          const after = item.orderAfter.filter((name) => (loadedIndex.get(name) ?? -1) > index);
          if (after.length) issues.push({ code: "wrong_order", level: "warning", direction: "after", names: after });
        }
      }
      return {
        index,
        name: item.name,
        description: item.description,
        enabled: item.enabled,
        loaded,
        can_enable: item.file !== "missing" && item.file !== "unsafe",
        added: !this.shelfDamaged && item.added,
        needed_by: neededBy[index] ?? [],
        issues,
      };
    });
  }

  _addAgain(game: MockPluginGame): RpgmPluginAddAgainItem[] {
    if (this.shelfDamaged || !game.readable) return [];
    const present = new Set(game.plugins.map((p) => p.name.toLowerCase()));
    const onShelf = new Set(this.shelf.map((p) => p.name.toLowerCase()));
    return game.records
      .filter((r) => !present.has(r.name.toLowerCase()) && onShelf.has(r.name.toLowerCase()))
      .map((r) => ({
        name: r.name,
        description: r.description,
        enabled: r.enabled,
        targets: [...r.targets],
      }));
  }

  _restoreRemoves(game: MockPluginGame, backupState: RpgmPluginBackupState): string[] {
    if (this.shelfDamaged || backupState !== "changed" || !game.backup || !game.readable) return [];
    const backupNames = new Set(game.backup.map((p) => p.name.toLowerCase()));
    return game.plugins
      .filter((p) => p.added && !backupNames.has(p.name.toLowerCase()))
      .map((p) => p.name);
  }

  _state(game: MockPluginGame): RpgmPluginsState {
    const backup = this._backupState(game);
    return {
      success: true,
      mock: true,
      engine: game.engine,
      readable: game.readable,
      reason: game.reason,
      revision: `r${game.revision}`,
      entries: game.readable ? this._entries(game) : [],
      backup: { state: backup, reason: backup === "invalid" ? game.backupInvalid : "" },
      restore_removes: this._restoreRemoves(game, backup),
      add_again: this._addAgain(game),
      shelf: this._shelfState(),
    };
  }

  async get(gameId: number): Promise<RpgmPluginsState> {
    const delay = readDelay();
    if (delay) await new Promise((resolve) => setTimeout(resolve, delay));
    const game = this._game(gameId);
    if (game.scenario === "load_error") {
      return { success: false, mock: true, error: "Could not read the js folder: permission denied" };
    }
    return this._state(game);
  }

  _stale(game: MockPluginGame, revision: unknown): RpgmPluginsState | null {
    if (game.staleOnce) {
      game.staleOnce = false;
      game.revision += 1;
    }
    if (revision !== `r${game.revision}`) {
      return {
        success: false,
        mock: true,
        code: "stale",
        error: "The plugin list changed after it was loaded. Showing the current list.",
      };
    }
    return null;
  }

  setEnabled(gameId: number, index: unknown, enabled: unknown, revision: unknown): RpgmPluginsState {
    const fail = (error: string): RpgmPluginsState => ({ success: false, mock: true, error });
    if (typeof index !== "number" || !Number.isInteger(index)) return fail("Index must be an integer");
    if (typeof enabled !== "boolean") return fail("Enabled must be a boolean");
    if (typeof revision !== "string") return fail("Revision must be a string");
    const game = this._game(gameId);
    const stale = this._stale(game, revision);
    if (stale) return stale;
    if (!game.readable) return fail(game.reason);
    const item = game.plugins[index];
    if (!item) return fail("The plugin entry does not exist");
    if (item.enabled === enabled) return this._state(game);
    if (enabled && (item.file === "missing" || item.file === "unsafe")) {
      return fail("This plugin cannot be switched on: its file is missing or its name is unsafe");
    }
    if (game.backupInvalid && game.backupInvalid.includes("symbolic link")) {
      return fail("plugins.js.wlib-backup is not a regular file, so no backup can be made");
    }
    if (!game.backup && !game.backupInvalid) game.backup = clone(game.plugins);
    item.enabled = enabled;
    game.revision += 1;
    return this._state(game);
  }

  restore(gameId: number, revision: unknown, replaceChanged: unknown): RpgmPluginsState {
    const fail = (error: string): RpgmPluginsState => ({ success: false, mock: true, error });
    if (typeof revision !== "string") return fail("Revision must be a string");
    if (typeof replaceChanged !== "boolean") return fail("Replace changed must be a boolean");
    const game = this._game(gameId);
    const stale = this._stale(game, revision);
    if (stale) return stale;
    const state = this._backupState(game);
    if (state === "none" || !game.backup) return fail("There is no plugin list backup");
    if (state === "invalid") return fail(game.backupInvalid);
    if (state === "same") return fail("The plugin list already equals its backup");
    if (state === "changed" && !replaceChanged) {
      return fail("The plugin list has other changes than on/off values. Confirm that they will be lost.");
    }
    game.plugins = clone(game.backup);
    game.readable = true;
    game.reason = "";
    game.revision += 1;
    return this._state(game);
  }

  browse(): string {
    return "/downloads/FpsLimit (1).js";
  }

  inspect(gameId: number, source: unknown, name: unknown): RpgmPluginInspectResponse {
    const game = this._game(gameId);
    if (!game.readable) return { success: false, mock: true, error: game.reason };
    if (typeof source !== "object" || source === null) {
      return { success: false, mock: true, error: "Source must be an object" };
    }
    const src = source as { path?: unknown; shelf?: unknown };
    let spec: MockFileSpec;
    let fromShelf = false;
    if (typeof src.shelf === "string" && src.shelf) {
      if (this.shelfDamaged) {
        return {
          success: false,
          mock: true,
          code: "shelf_unavailable",
          error: "The plugin shelf file is damaged and cannot be read",
        };
      }
      const item = this.shelf.find((p) => p.name.toLowerCase() === (src.shelf as string).toLowerCase());
      if (!item) return { success: false, mock: true, error: `"${src.shelf}" is not on the plugin shelf` };
      spec = {
        stem: item.name,
        sha256: item.sha256,
        size: item.size,
        description: item.description,
        targets: [...item.targets],
        paramCount: item.paramCount,
        fixedNames: [...item.fixedNames],
        bases: [...item.bases],
        hasHeader: item.hasHeader,
        utf8Valid: item.utf8Valid,
      };
      fromShelf = true;
    } else if (typeof src.path === "string" && src.path) {
      spec = mockFileForPath(src.path);
    } else {
      return { success: false, mock: true, error: "Choose either a plugin file or a shelf plugin" };
    }

    const fromFixed =
      !fromShelf &&
      spec.fixedNames.length === 1 &&
      spec.fixedNames[0] !== spec.stem &&
      validateMockName(spec.fixedNames[0] ?? "") === null;
    const suggested = fromFixed ? (spec.fixedNames[0] ?? spec.stem) : spec.stem;
    const chosenName = typeof name === "string" ? name : suggested;

    const blockers: RpgmPluginBlocker[] = [];
    const warnings: RpgmPluginPreviewWarning[] = [];
    const nameErr = validateMockName(chosenName);
    if (nameErr) {
      blockers.push({ code: "invalid_name", message: nameErr });
    } else {
      const existing = game.plugins.find((p) => p.name.toLowerCase() === chosenName.toLowerCase());
      if (existing) {
        blockers.push({ code: "already_in_list", message: `The plugin list already has "${existing.name}"` });
      }
    }
    let shelfConflict: RpgmPluginInspectResponse["shelf_conflict"] = null;
    if (this.shelfDamaged) {
      blockers.push({
        code: "shelf_unavailable",
        message: "The plugin shelf file is damaged and cannot be read",
      });
    } else if (!nameErr) {
      const shelfMatch = this.shelf.find((p) => p.name.toLowerCase() === chosenName.toLowerCase());
      if (shelfMatch && shelfMatch.sha256 !== spec.sha256) {
        shelfConflict = { name: shelfMatch.name, sha256: shelfMatch.sha256, size: shelfMatch.size };
      }
    }

    if (spec.targets.length) {
      if (game.engine === "mv" && !spec.targets.includes("MV")) {
        warnings.push({ code: "wrong_engine", target: spec.targets[0] ?? "MZ" });
      } else if (game.engine === "mz" && !spec.targets.includes("MZ")) {
        warnings.push({ code: "wrong_engine", target: spec.targets[0] ?? "MV" });
      }
    } else if (game.engine === "mz" && spec.hasHeader) {
      warnings.push({ code: "no_target_mz" });
    }
    if (!spec.hasHeader) warnings.push({ code: "no_header" });
    if (!spec.utf8Valid) warnings.push({ code: "not_utf8" });
    if (spec.fixedNames.length && !spec.fixedNames.includes(chosenName)) {
      warnings.push({ code: "fixed_name_mismatch", names: [...spec.fixedNames] });
    }

    return {
      success: true,
      mock: true,
      name: chosenName,
      suggested_name: suggested,
      suggested_from_fixed: fromFixed,
      file_stem: spec.stem,
      sha256: spec.sha256,
      size: spec.size,
      description: spec.description,
      targets: spec.targets,
      param_count: spec.paramCount,
      fixed_names: spec.fixedNames,
      engine: game.engine,
      revision: `r${game.revision}`,
      has_backup: this._backupState(game) !== "none",
      existing_identical: false,
      shelf_conflict: shelfConflict,
      warnings,
      blockers,
      can_add: blockers.length === 0,
    };
  }

  add(gameId: number, source: unknown, options: unknown): RpgmPluginsState {
    const fail = (error: string, code?: string): RpgmPluginsState =>
      code ? { success: false, mock: true, code, error } : { success: false, mock: true, error };
    if (typeof options !== "object" || options === null) return fail("Options must be an object");
    const opts = options as { name?: unknown; sha256?: unknown; revision?: unknown; replace_shelf?: unknown };
    if (typeof opts.name !== "string" || typeof opts.sha256 !== "string" || typeof opts.revision !== "string") {
      return fail("Invalid options");
    }
    const game = this._game(gameId);
    const stale = this._stale(game, opts.revision);
    if (stale) return stale;
    const preview = this.inspect(gameId, source, opts.name);
    if (preview.success === false) return fail(preview.error || "Could not inspect plugin");
    if (preview.sha256 !== opts.sha256) {
      return fail("The plugin file changed after the preview. Check the preview again.", "file_changed");
    }
    if (!preview.can_add) {
      return fail(preview.blockers?.[0]?.message || "This plugin cannot be added");
    }
    if (preview.shelf_conflict && opts.replace_shelf !== true) {
      return fail(`The plugin shelf already has a different copy of "${preview.shelf_conflict.name}".`, "shelf_conflict");
    }

    const name = opts.name;
    const sha256 = opts.sha256;
    const description = preview.description ?? "";
    const targets = preview.targets ?? [];
    const existingIdx = this.shelf.findIndex((p) => p.name.toLowerCase() === name.toLowerCase());
    const shelfItem: MockShelfItem = {
      name,
      sha256,
      size: preview.size ?? 1024,
      description,
      targets: [...targets],
      added_at: new Date().toISOString(),
      paramCount: preview.param_count ?? 0,
      fixedNames: preview.fixed_names ?? [name],
      bases: [],
      hasHeader: true,
      utf8Valid: true,
    };
    if (existingIdx >= 0) this.shelf[existingIdx] = shelfItem;
    else this.shelf.push(shelfItem);

    if (!game.backup && !game.backupInvalid) game.backup = clone(game.plugins);
    game.plugins.push(plugin(name, { description, enabled: true, added: true, sha256 }));
    game.records = game.records.filter((r) => r.name.toLowerCase() !== name.toLowerCase());
    game.records.push({ name, sha256, description, enabled: true, targets: [...targets] });
    game.revision += 1;
    return this._state(game);
  }

  addAgain(gameId: number, revision: unknown): RpgmPluginsAddAgainResponse {
    const game = this._game(gameId);
    const stale = this._stale(game, revision);
    if (stale) return stale;
    if (this.shelfDamaged) {
      return {
        success: false,
        mock: true,
        code: "shelf_unavailable",
        error: "The plugin shelf file is damaged and cannot be read",
      };
    }
    const candidates = this._addAgain(game);
    const results: RpgmPluginAddAgainResultItem[] = [];
    for (const item of candidates) {
      const rec = game.records.find((r) => r.name.toLowerCase() === item.name.toLowerCase());
      if (rec?.conflictFile) {
        results.push({
          name: item.name,
          added: false,
          error: `js/plugins/${item.name}.js already exists with different content`,
        });
        continue;
      }
      if (!game.backup && !game.backupInvalid) game.backup = clone(game.plugins);
      game.plugins.push(
        plugin(item.name, {
          description: item.description,
          enabled: item.enabled,
          added: true,
          sha256: rec?.sha256 ?? "a".repeat(64),
        }),
      );
      game.revision += 1;
      results.push({ name: item.name, added: true, error: "" });
    }
    return { ...this._state(game), results };
  }

  remove(gameId: number, index: unknown, revision: unknown): RpgmPluginsState {
    const fail = (error: string): RpgmPluginsState => ({ success: false, mock: true, error });
    if (typeof index !== "number" || !Number.isInteger(index)) return fail("Index must be an integer");
    if (typeof revision !== "string") return fail("Revision must be a string");
    const game = this._game(gameId);
    const stale = this._stale(game, revision);
    if (stale) return stale;
    const item = game.plugins[index];
    if (!item) return fail("The plugin entry does not exist");
    if (!item.added) return fail("This plugin was not added by wLib");
    game.plugins.splice(index, 1);
    game.records = game.records.filter((r) => r.name.toLowerCase() !== item.name.toLowerCase());
    game.revision += 1;
    return this._state(game);
  }

  dismiss(gameId: number): RpgmPluginsState {
    const game = this._game(gameId);
    const present = new Set(game.plugins.map((p) => p.name.toLowerCase()));
    game.records = game.records.filter((r) => present.has(r.name.toLowerCase()));
    return this._state(game);
  }

  deleteShelf(name: unknown): RpgmPluginShelfDeleteResponse {
    if (typeof name !== "string" || !name.trim()) {
      return { success: false, mock: true, error: "Name must be a non-empty string" };
    }
    if (this.shelfDamaged) {
      return {
        success: false,
        mock: true,
        code: "shelf_unavailable",
        error: "The plugin shelf file is damaged and cannot be read",
      };
    }
    const before = this.shelf.length;
    this.shelf = this.shelf.filter((p) => p.name.toLowerCase() !== name.toLowerCase());
    return { success: true, mock: true, deleted: this.shelf.length < before, shelf: this._shelfState() };
  }

  // Simulates an edit by another program, for stale checks in tests.
  touch(gameId: number): void {
    this._game(gameId).revision += 1;
  }
}
