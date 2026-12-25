// SPDX-License-Identifier: GPL-3.0-or-later
// Browser-preview mock of the parts of one game: what the install dialog
// preselects (core/game_parts.py) and the changes to the default and the parts.
import type { GameRecord, LaunchTarget, PartInstallPlan } from "../api";
import { isInstalled } from "../../utils/libraryGames";
import { partRef, samePart } from "../../utils/gameParts";
import { sameVersion } from "../../utils/versionOrder";
import { readMockGames } from "./games";
import { mockDefaultTargetVersion, nextMockLaunchTargetId, readMockLaunchTargets, withMockDefaultPart, writeMockLaunchTargets } from "./launchTargets";

const parent = (path: string): string => path.split(/[/\\]/).slice(0, -1).join("/");
const REF = /(?:^|[^a-z0-9])(season|episode|chapter|part|ep|ch|pt|[sep])[\s._-]*(\d{1,2})(?=$|[^0-9a-z.]|\.(?!\d))/i;

/** "S3 v0.18" and "ProjektPassion-S3-pc" name "Season 3". */
const partInText = (text: string): string => {
  const match = REF.exec(text);
  const ref = match ? partRef(`${match[1]} ${match[2]}`) : null;
  return ref ? `${ref.word.charAt(0).toUpperCase()}${ref.word.slice(1)} ${ref.number}` : "";
};

export const mockInstalledPartName = (game: GameRecord): string =>
  game.default_target_label?.trim() || partInText(mockDefaultTargetVersion(game));

const partsOf = (targets: LaunchTarget[]): LaunchTarget[] => targets.filter((target) => target.version_kind === "part");

export const mockPartPlan = (
  game: GameRecord | undefined, targets: LaunchTarget[], fileStem: string, part: unknown, partCurrent: unknown,
): { part: string; current: boolean; plan: PartInstallPlan } => {
  const squash = (text: string) => text.toLowerCase().replace(/[^a-z0-9]/g, "");
  let name = typeof part === "string" ? part.trim() : "";
  let current = partCurrent === true;
  if (!name && game) {
    const inTitle = partInText(game.title);
    const found = partInText(fileStem);
    name = found && !samePart(found, inTitle)
      ? found
      : partsOf(targets).find((target) => !partRef(target.label) && squash(fileStem).includes(squash(target.label)))?.label ?? "";
    current = !!name && samePart(name, partInText(game.latest_version ?? ""));
  }
  const installedName = game ? mockInstalledPartName(game) : "";
  const plan: PartInstallPlan = {
    mode: "update", reason: "", target_id: null, name, installed_name: installedName,
    installed_name_required: !game?.default_target_label?.trim(), make_default: current,
  };
  if (!game || !isInstalled(game)) return { part: name, current, plan: { ...plan, mode: "new" } };
  if (!name) {
    const asks = partsOf(targets).length > 0 || !!partInText(game.default_target_label ?? "");
    return { part: name, current, plan: asks ? { ...plan, mode: "ask", reason: "file_unnamed" } : plan };
  }
  if (samePart(installedName, name)) return { part: name, current, plan };
  const held = [...partsOf(targets), ...targets.filter((target) => !target.version_kind)].find((target) => samePart(target.label, name));
  if (held) return { part: name, current, plan: { ...plan, target_id: held.id } };
  return { part: name, current, plan: installedName ? { ...plan, mode: "part" } : { ...plan, mode: "ask", reason: "installed_unknown" } };
};

export const mockPartNameProblem = (game: GameRecord, targets: LaunchTarget[], rawName: unknown, rawInstalled: unknown): string => {
  const name = String(rawName ?? "").trim();
  if (!name) return "Enter a name for the new part.";
  const defaultName = game.default_target_label?.trim() || String(rawInstalled ?? "").trim();
  if (!defaultName) return "Enter the name of the installed part.";
  const parts = partsOf(targets).map((target) => target.label);
  if ([defaultName, ...parts].some((other) => samePart(name, other))) return `The game already has the part ${name}.`;
  return parts.some((other) => samePart(defaultName, other)) ? `The game already has the part ${defaultName}.` : "";
};

const saveGame = (game: GameRecord): void =>
  localStorage.setItem("wlib-mock-games", JSON.stringify(readMockGames().map((entry) => (entry.id === game.id ? game : entry))));

const holdsLatest = (game: GameRecord, version: string): boolean => !!version && sameVersion(version, game.latest_version ?? "");

export interface MockNewPart {
  name: string;
  installedName: string;
  exePath: string;
  version: string;
  installRoot: string;
  current: boolean;
  makeDefault: boolean;
}

/** Adds a part; null when it became the default. */
export const addMockPart = (game: GameRecord, part: MockNewPart): LaunchTarget | null => {
  const release = part.current || holdsLatest(game, part.version);
  const defaultName = game.default_target_label?.trim() || part.installedName.trim();
  const oldVersion = mockDefaultTargetVersion(game);
  const targets = readMockLaunchTargets();
  const now = new Date().toISOString();
  const target: LaunchTarget = {
    id: nextMockLaunchTargetId(targets), game_id: game.id, version_kind: "part",
    sort_order: targets.filter((item) => item.game_id === game.id).length, created_at: now, updated_at: now,
    ...(part.makeDefault
      ? { label: defaultName, exe_path: game.exe_path, version: oldVersion, install_root: parent(game.exe_path), launch_mode: game.default_launch_mode ?? "" }
      : { label: part.name, exe_path: part.exePath, version: part.version, install_root: part.installRoot }),
  };
  writeMockLaunchTargets([...targets, target]);
  const version = release ? part.version : (game.version ?? "").trim();
  if (part.makeDefault) {
    const next = { ...game, exe_path: part.exePath, default_target_label: part.name, default_launch_mode: "" as const, version };
    saveGame(withMockDefaultPart(next, release ? null : part.version));
    return null;
  }
  const next = { ...game, default_target_label: defaultName, version };
  saveGame(withMockDefaultPart(next, sameVersion(oldVersion, version) || oldVersion === version ? null : oldVersion));
  return target;
};

/** The name and version of the target that an update with a part replaced. */
export const nameMockUpdatedTarget = (gameId: number, targetId: number | null, exePath: string, part: string, version: string, current: boolean): void => {
  const game = readMockGames().find((entry) => entry.id === gameId);
  if (!game) return;
  const rename = (label: string): string => (part && (!label.trim() || partInText(label)) ? part : label);
  const release = current || holdsLatest(game, version);
  if (targetId === null) {
    const next = { ...game, default_target_label: rename(game.default_target_label ?? "") };
    saveGame(withMockDefaultPart(next, null));
    return;
  }
  writeMockLaunchTargets(readMockLaunchTargets().map((target) => (target.id === targetId
    ? { ...target, label: rename(target.label), exe_path: exePath, install_root: parent(exePath), launch_mode: "" as const, version, version_kind: part ? "part" as const : target.version_kind ?? "" }
    : target)));
  if (release) {
    const own = mockDefaultTargetVersion(game);
    saveGame(withMockDefaultPart({ ...game, version }, own === version ? null : own));
  }
};

/** `_settle_installed_version()`: the installed version after the target that held it is gone. */
export const settleMockVersion = (gameId: number, gone: string): void => {
  const game = readMockGames().find((entry) => entry.id === gameId);
  if (!game || !gone.trim() || !sameVersion(game.version ?? "", gone)) return;
  const own = mockDefaultTargetVersion(game);
  if (sameVersion(own, gone)) return;
  if (readMockLaunchTargets().some((target) => target.game_id === gameId && target.version_kind && sameVersion(target.version ?? "", gone))) return;
  saveGame(withMockDefaultPart({ ...game, version: own }, null));
};

/** `add_game_part()`: an executable on disk becomes a part; no file changes. */
export const addMockGamePart = (rawId: unknown, rawFields: unknown): Record<string, unknown> => {
  const fields = (rawFields ?? {}) as Record<string, unknown>;
  const text = (key: string): string => (typeof fields[key] === "string" ? (fields[key] as string).trim() : "");
  const refuse = (error: string, code: string, extra: Record<string, unknown> = {}) => ({ success: false, mock: true, error, error_code: code, ...extra });
  const game = readMockGames().find((entry) => entry.id === Number(rawId));
  if (!game) return refuse("Game was not found", "game_not_found");
  const exePath = text("exe_path");
  const name = text("name");
  if (!exePath || exePath.includes("missing")) return refuse("The file was not found.", "missing_file");
  if (!name) return refuse("Enter a name for the new part.", "invalid_part_name");
  const targets = readMockLaunchTargets().filter((target) => target.game_id === game.id);
  if ([game.exe_path, ...targets.map((target) => target.exe_path)].includes(exePath)) return refuse("The game already has this executable.", "duplicate_executable");
  const version = text("version");
  if (!game.exe_path.trim()) {
    const release = holdsLatest(game, version);
    const next = { ...game, exe_path: exePath, default_target_label: name, default_launch_mode: "" as const, ...(release ? { version } : {}) };
    saveGame(withMockDefaultPart(next, release ? null : version));
    return { success: true, mock: true, changed_game_ids: [game.id] };
  }
  if (!game.default_target_label?.trim() && !text("installed_name")) {
    return refuse("Enter the name of the installed part.", "installed_name_required", { installed_name: mockInstalledPartName(game) });
  }
  const problem = mockPartNameProblem(game, targets, name, text("installed_name"));
  if (problem) return refuse(problem, "invalid_part_name");
  addMockPart(game, { name, installedName: text("installed_name"), exePath, version, installRoot: parent(exePath), current: false, makeDefault: false });
  return { success: true, mock: true, changed_game_ids: [game.id] };
};
