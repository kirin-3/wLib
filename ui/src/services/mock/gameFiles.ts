// SPDX-License-Identifier: GPL-3.0-or-later
// Browser-preview mocks for uninstall and move (plan_game_uninstall, uninstall_games,
// plan_game_move, start_game_move, get_move_status, cancel_game_move) and for the
// copies of a folder import (plan_import_copy, start_game_copy).
import type { GameFilePlanEntry, GameRecord, ImportCopyPlanResponse, MoveStatus, MoveSummary, UninstallOptions, UninstallResult } from "../api";
import { isRecord, readMockGames } from "./games";
import { readMockLaunchTargets, writeMockLaunchTargets } from "./launchTargets";
import { settleMockVersion } from "./gameParts";
import { readMockSettings } from "./settings";
import { queuedGameNote } from "../../utils/gameFiles";

const dirname = (path: string): string => path.replace(/[/\\][^/\\]*$/, "");
const basename = (path: string): string => path.replace(/[/\\]+$/, "").split(/[/\\]/).pop() || "";
const within = (child: string, parent: string): boolean => child === parent || child.startsWith(`${parent.replace(/\/+$/, "")}/`);

const writeMockGames = (games: GameRecord[]): void => localStorage.setItem("wlib-mock-games", JSON.stringify(games));

// Slow enough for the 500 ms status poll to show progress in the browser preview.
const MOCK_MOVE_MS_PER_GB = 2500;
const mockSize = (gameId: number): number => Math.round((1.5 + (gameId % 5) * 0.7) * 1024 ** 3);

interface MockMoveJob { gameId: number; dest: string; root: string; title: string; copy?: boolean }

const noTotals = () => ({ moved: 0, copied: 0, skipped: 0, cancelled: 0, failed: 0, first_reason: "", done: 0 });

/** `wlib-mock-import-copy`: `{ free_gb, size_gb }` of the browser preview's copies. */
const mockCopySizes = (): { free: number; size: number } => {
  let raw: unknown = null;
  try { raw = JSON.parse(localStorage.getItem("wlib-mock-import-copy") ?? "null"); } catch { /* use the defaults */ }
  const number = (key: string, fallback: number) => (isRecord(raw) && typeof raw[key] === "number" ? raw[key] : fallback) * 1024 ** 3;
  return { free: number("free_gb", 500), size: number("size_gb", 2) };
};

export class MockGameFiles {
  running = new Set<number>();
  queue: MockMoveJob[] = [];
  current: (MockMoveJob & { started: number; total: number }) | null = null;
  totals: MoveSummary & { done: number } = noTotals();
  summary: MoveSummary | null = null;
  constructor(private readonly isRunning: (id: number) => boolean) {}

  plan(ids: number[], overrides: Record<string, string>, dest: string | null, targetId?: number): GameFilePlanEntry[] {
    const games = readMockGames();
    const folderInUse = localStorage.getItem("wlib-mock-folder-in-use");
    return ids.map((id, index) => {
      const game = games.find((g) => g.id === id);
      const entry: GameFilePlanEntry = { game_id: id, title: game?.title ?? "", root: "", root_source: "", removable: false, reason: "", saves_folder: "", saves_inside_root: false, blocked_reason: "", in_use_warning: "" };
      if (!game) return { ...entry, blocked_reason: "Game was not found" };
      if (!game.exe_path.trim()) return { ...entry, blocked_reason: "This game is not installed." };
      const override = overrides[String(id)];
      const versions = readMockLaunchTargets().filter(t => t.game_id === id && t.version_kind);
      const selected = versions.find(t => t.id === targetId);
      if (targetId && !selected) return { ...entry, blocked_reason: "Version not found." };
      const root = override || selected?.install_root || dirname(selected?.exe_path || game.exe_path);
      if (selected) {
        entry.title += " · " + selected.label;
        entry.target_id = selected.id;
        if (within(game.exe_path, root)) entry.nested = "This folder holds the default version.";
        else if (within(root, dirname(game.exe_path))) entry.nested = "This folder is inside the default version's folder.";
        entry.blocked_reason = entry.nested || "";
      } else {
        entry.versions = versions.flatMap(t => this.plan([id], {}, dest, t.id).map(v => ({ ...v, label: t.label })));
      }
      entry.root = root;
      entry.root_source = override ? "override" : "exe_dir";
      const libraryFolders = readMockSettings().library_folders;
      if (libraryFolders.includes(root)) entry.reason = "Refusing to remove the library folder.";
      else if (root === "/" || root === "") entry.reason = "Refusing to remove a drive root.";
      else if (!within(selected?.exe_path || game.exe_path, root)) entry.reason = "The old folder no longer contains the game's executable.";
      else if (games.some((other) => other.id !== id && other.exe_path && within(other.exe_path, root))) entry.reason = "The folder contains another library game.";
      entry.removable = !entry.reason;
      if (/rpg/i.test(game.engine ?? "")) { entry.saves_folder = `${root}/www/save`; entry.saves_inside_root = true; }
      else if (/ren.?py/i.test(game.engine ?? "")) entry.saves_folder = `~/.renpy/${game.title.replace(/\W+/g, "")}-1234567890`;
      if (this.isRunning(id)) entry.blocked_reason = dest === null ? "Close the game before uninstalling it." : "Close the game before moving it.";
      else if (this.state(id)) entry.blocked_reason = queuedGameNote(this.copies().includes(id));
      else if (index === 0) {
        if (folderInUse === "game") entry.blocked_reason = "Game.exe still runs from this folder. Close it first.";
        if (folderInUse === "other") entry.in_use_warning = `Open in dolphin. wLib can still ${dest === null ? "delete" : "move"} it.`;
      }
      if (dest !== null) {
        const target = `${dest.replace(/\/+$/, "")}/${basename(root)}`;
        entry.target = target;
        entry.same_device = dest.split("/")[1] === root.split("/")[1];
        entry.size_bytes = mockSize(id);
        if (!dest) entry.move_reason = "The destination folder does not exist.";
        else if (dest === root) entry.move_reason = "The destination is the game's own folder.";
        else if (within(dest, root)) entry.move_reason = "The destination is inside the game's folder.";
        else if (dirname(root) === dest.replace(/\/+$/, "")) entry.move_reason = "The game is already in this folder.";
        else if (games.some((other) => other.exe_path && within(other.exe_path, target))) entry.move_reason = "The target folder already exists.";
        else entry.move_reason = "";
      }
      for (const version of entry.versions ?? []) {
        entry.blocked_reason ||= version.blocked_reason || version.reason || version.move_reason || "";
        if (dest && version.target === entry.target) entry.move_reason = "The target folder already exists.";
        if (entry.size_bytes) entry.size_bytes += version.size_bytes ?? 0;
      }
      return entry;
    });
  }

  uninstall(ids: number[], options: Partial<UninstallOptions>): { success: boolean; mock: true; results: UninstallResult[]; uninstalled: number; failed: number; error?: string } {
    const plan = this.plan(ids, options.root_overrides ?? {}, null, options.target_id);
    const results: UninstallResult[] = plan.map((entry) => {
      const error = entry.blocked_reason || (entry.removable ? "" : entry.reason);
      return { game_id: entry.game_id, success: !error, error };
    });
    const done = new Set(results.filter((r) => r.success).map((r) => r.game_id));
    const games = readMockGames();
    if (!options.target_id) writeMockGames(options.remove_from_library
      ? games.filter((g) => !done.has(g.id))
      : games.map((g) => (done.has(g.id) ? { ...g, exe_path: "", default_launch_mode: "" as const, ownership: "owned" as const } : g)));
    const gone = readMockLaunchTargets().find((t) => t.id === options.target_id && done.has(t.game_id));
    writeMockLaunchTargets(readMockLaunchTargets().filter((t) => !done.has(t.game_id) || (!!options.target_id && t.id !== options.target_id)));
    if (gone) settleMockVersion(gone.game_id, gone.version ?? "");
    const failed = results.filter((r) => !r.success);
    return { success: !failed.length, mock: true, results, uninstalled: done.size, failed: failed.length, ...(failed.length ? { error: failed[0]!.error } : {}) };
  }

  state(id: number): "moving" | "waiting" | "" {
    if (this.current?.gameId === id) return "moving";
    return this.queue.some((job) => job.gameId === id) ? "waiting" : "";
  }

  start(ids: number[], dest: string, overrides: Record<string, string>): { success: boolean; mock: true; queued?: number[]; error?: string } {
    if (!dest) return { success: false, mock: true, error: "The destination folder does not exist." };
    if (!this.current && !this.queue.length) { this.totals = noTotals(); this.summary = null; }
    const queued = ids.filter((id) => !this.state(id));
    const games = readMockGames();
    for (const id of queued) {
      const game = games.find((g) => g.id === id);
      this.queue.push({ gameId: id, dest, root: overrides[String(id)] || dirname(game?.exe_path ?? ""), title: game?.title ?? "" });
    }
    this.advance();
    return { success: true, mock: true, queued };
  }

  /** Games that are copied now or wait for it. */
  copies(): number[] {
    return [...(this.current ? [this.current] : []), ...this.queue].filter((job) => job.copy).map((job) => job.gameId);
  }

  /** The folder that a copy goes into: the game keeps its folders below the scanned one. "" when it is not below it. */
  private copyParent(folder: string, dest: string, root: string): string {
    const top = root.replace(/\/+$/, "") || dirname(folder);
    return folder !== top && within(folder, top) ? dest.replace(/\/+$/, "") + dirname(folder).slice(top.length) : "";
  }

  private copyProblem(folder: string, parent: string): string {
    if (!parent) return "The game's files were not found in this folder.";
    const libraries = readMockSettings().library_folders;
    if (libraries.some((library) => within(folder, library))) return "The game is already in a library folder.";
    const target = `${parent}/${basename(folder)}`;
    const installed = readMockGames().filter((game) => game.exe_path).map((game) => dirname(game.exe_path));
    if (installed.some((path) => within(path, target))) return "The target folder already exists.";
    return installed.some((path) => within(parent, path) && !libraries.some((library) => within(library, path)))
      ? "The copy would go inside another game's folder." : "";
  }

  planCopy(folders: string[], dest: string, root: string): ImportCopyPlanResponse {
    if (!readMockSettings().library_folders.includes(dest)) return { success: false, mock: true, error: "Choose one of your library folders." };
    const { free, size } = mockCopySizes();
    return {
      success: true, mock: true, free_bytes: free,
      folders: folders.map((folder) => {
        const problem = this.copyProblem(folder, this.copyParent(folder, dest, root));
        return { folder, problem, size_bytes: problem ? null : size };
      }),
    };
  }

  startCopy(items: unknown[], dest: string, scanned: string): { success: boolean; mock: true; queued?: number[]; error?: string } {
    if (!readMockSettings().library_folders.includes(dest)) return { success: false, mock: true, error: "Choose one of your library folders." };
    const games = readMockGames();
    const queued: number[] = [];
    for (const item of items) {
      if (!isRecord(item)) continue;
      const game = games.find((entry) => entry.id === item.game_id);
      const root = String(item.folder ?? "");
      if (!game || game.exe_path !== item.exe_path || !within(game.exe_path, root) || this.state(game.id)) continue;
      const parent = this.copyParent(root, dest, scanned);
      if (!parent) return { success: false, mock: true, error: "Choose the games to copy." };
      this.queue.push({ gameId: game.id, dest: parent, root, title: game.title, copy: true });
      queued.push(game.id);
    }
    this.advance();
    return { success: true, mock: true, queued };
  }

  private finish(status: keyof MoveSummary, reason = ""): void {
    if (status === "first_reason") return;
    this.totals[status] += 1;
    this.totals.done += 1;
    if (reason && !this.totals.first_reason) this.totals.first_reason = reason;
  }

  private advance(): void {
    const now = Date.now();
    for (;;) {
      if (this.current) {
        const elapsed = now - this.current.started;
        if (elapsed < (this.current.total / 1024 ** 3) * MOCK_MOVE_MS_PER_GB) return;
        const job = this.current;
        const target = `${job.dest.replace(/\/+$/, "")}/${basename(job.root)}`;
        writeMockGames(readMockGames().map((g) => (g.id === job.gameId && within(g.exe_path, job.root) ? { ...g, exe_path: target + g.exe_path.slice(job.root.length) } : g)));
        const targets = readMockLaunchTargets();
        const roots = [job.root, ...targets.filter(t => t.game_id === job.gameId && t.version_kind).map(t => t.install_root || dirname(t.exe_path))];
        writeMockLaunchTargets(targets.map(t => {
          const root = roots.find(folder => within(t.exe_path, folder));
          if (t.game_id !== job.gameId || !root) return t;
          const nextRoot = `${job.dest.replace(/\/+$/, "")}/${basename(root)}`;
          return { ...t, exe_path: nextRoot + t.exe_path.slice(root.length), install_root: t.version_kind ? nextRoot : "" };
        }));
        this.finish(job.copy ? "copied" : "moved");
        this.current = null;
        if (typeof window !== "undefined") window.dispatchEvent(new Event("wlib-refresh-library"));
      }
      const next = this.queue.shift();
      if (!next) {
        if (this.totals.done) {
          const { done: _done, ...summary } = this.totals;
          this.summary = summary;
          this.totals = noTotals();
        }
        return;
      }
      if (next.copy) {
        const problem = this.copyProblem(next.root, next.dest);
        if (problem) { this.finish("skipped", problem); continue; }
        this.current = { ...next, started: now, total: mockCopySizes().size };
        continue;
      }
      const entry = this.plan([next.gameId], { [String(next.gameId)]: next.root }, next.dest)[0]!;
      const problem = entry.blocked_reason || (entry.removable ? "" : entry.reason) || entry.move_reason || "";
      if (problem) { this.finish("skipped", problem); continue; }
      this.current = { ...next, started: now, total: entry.same_device ? 0 : mockSize(next.gameId) };
    }
  }

  status(): MoveStatus & { mock: true } {
    this.advance();
    const current = this.current;
    const running = !!current || this.queue.length > 0;
    const elapsed = current ? Date.now() - current.started : 0;
    const speed = current && current.total ? 1024 ** 3 / (MOCK_MOVE_MS_PER_GB / 1000) : 0;
    const result: MoveStatus & { mock: true } = {
      success: true,
      mock: true,
      running,
      current: current ? { game_id: current.gameId, title: current.title, bytes_done: Math.min(current.total, Math.round((elapsed / 1000) * speed)), bytes_total: current.total, speed_bps: Math.round(speed) } : null,
      waiting: this.queue.map((job) => job.gameId),
      copies: this.copies(),
      position: this.totals.done + (current ? 1 : 0),
      total: this.totals.done + (current ? 1 : 0) + this.queue.length,
    };
    if (!running && this.summary) { result.summary = this.summary; this.summary = null; }
    return result;
  }

  cancel(all: boolean): { success: true; mock: true } {
    if (all) { for (const _job of this.queue) this.finish("cancelled"); this.queue = []; }
    if (this.current) { this.finish("cancelled"); this.current = null; }
    this.advance();
    return { success: true, mock: true };
  }

  respond(method: string, args: unknown[]): unknown {
    const ids = Array.isArray(args[0]) ? args[0].map(Number).filter(Number.isInteger) : [];
    switch (method) {
      case "plan_game_uninstall":
        return { success: true, mock: true, games: this.plan(ids, isRecord(args[1]) ? (args[1] as Record<string, string>) : {}, null, Number(args[2]) || undefined) };
      case "uninstall_games":
        return this.uninstall(ids, isRecord(args[1]) ? (args[1] as Partial<UninstallOptions>) : {});
      case "plan_game_move":
        return { success: true, mock: true, games: this.plan(ids, isRecord(args[2]) ? (args[2] as Record<string, string>) : {}, String(args[1] ?? "")) };
      case "start_game_move":
        return this.start(ids, String(args[1] ?? ""), isRecord(args[2]) ? (args[2] as Record<string, string>) : {});
      case "plan_import_copy":
        return this.planCopy(Array.isArray(args[0]) ? args[0].map(String) : [], String(args[1] ?? ""), String(args[2] ?? ""));
      case "start_game_copy":
        return this.startCopy(Array.isArray(args[0]) ? args[0] : [], String(args[1] ?? ""), String(args[2] ?? ""));
      case "get_move_status":
        return this.status();
      default:
        return this.cancel(args[0] === true);
    }
  }
}
