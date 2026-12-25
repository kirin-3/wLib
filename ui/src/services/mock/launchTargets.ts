// SPDX-License-Identifier: GPL-3.0-or-later
import { normalizeTargetLaunchMode } from "../../utils/launchMode";
import type { GameRecord, LaunchTarget, LaunchTargetVersionKind, UpdateTrial } from "../api";
import { isRecord } from "./games";

const MOCK_LAUNCH_TARGETS_STORAGE_KEY = "wlib-mock-launch-targets";

export const normalizeMockLaunchTargetVersionKind = (
  value: unknown,
): LaunchTargetVersionKind => {
  const text = typeof value === "string" ? value.trim() : "";
  if (!text) return "";
  if (text === "kept" || text === "installed" || text === "part") return text;
  return "installed";
};

export const formatMockVersionTargetLabel = (version: string): string => {
  const text = version.trim();
  if (!text) return "Previous version";
  if (/^v(?=\d)/i.test(text)) return `v${text.slice(1)}`;
  return `v${text}`;
};

export const detectMockLaunchTargetRoot = (exePath: string): { install_root: string; root_source: string } => {
  const trimmed = exePath.trim().replace(/[\\/]+$/, "");
  if (!trimmed) return { install_root: "", root_source: "" };
  const sep = Math.max(trimmed.lastIndexOf("/"), trimmed.lastIndexOf("\\"));
  if (sep < 0) return { install_root: "", root_source: "" };
  const dir = sep === 0 ? trimmed.slice(0, 1) : trimmed.slice(0, sep);
  return { install_root: dir, root_source: "exe_dir" };
};

const normalizeMockLaunchTarget = (value: unknown): LaunchTarget | null => {
  if (!isRecord(value)) return null;
  const id = Number(value.id);
  const gameId = Number(value.game_id);
  const label = typeof value.label === "string" ? value.label.trim() : "";
  const exePath = typeof value.exe_path === "string" ? value.exe_path.trim() : "";
  const sortOrder = Number(value.sort_order);
  if (!Number.isFinite(id) || !Number.isFinite(gameId) || !label || !exePath) {
    return null;
  }
  return {
    id,
    game_id: gameId,
    label,
    exe_path: exePath,
    sort_order: Number.isFinite(sortOrder) ? Math.max(0, Math.trunc(sortOrder)) : 0,
    version: typeof value.version === "string" ? value.version.trim() : "",
    install_root: typeof value.install_root === "string" ? value.install_root.trim() : "",
    version_kind: normalizeMockLaunchTargetVersionKind(value.version_kind),
    trial_root: typeof value.trial_root === "string" ? value.trial_root.trim() : "",
    trial_seconds:
      typeof value.trial_seconds === "number" && Number.isFinite(value.trial_seconds)
        ? Math.max(0, Math.trunc(value.trial_seconds))
        : 0,
    launch_mode: normalizeTargetLaunchMode(value.launch_mode),
    created_at: typeof value.created_at === "string" ? value.created_at : "",
    updated_at: typeof value.updated_at === "string" ? value.updated_at : "",
  };
};

// Seeded mock games (tests/library_ui_check.js) may embed launch targets
// directly. Move them into the CRUD store once so listings and target
// mutations work on the same records.
const migrateEmbeddedMockLaunchTargets = (targets: LaunchTarget[]): LaunchTarget[] => {
  try {
    const games: unknown = JSON.parse(localStorage.getItem("wlib-mock-games") || "[]");
    if (!Array.isArray(games) || !games.some((game) => isRecord(game) && "launch_targets" in game)) {
      return targets;
    }
    const migrated = [...targets];
    const nextGames = games.map((game: unknown) => {
      if (!isRecord(game) || !("launch_targets" in game)) return game;
      const { launch_targets: embedded, ...rest } = game;
      for (const value of Array.isArray(embedded) ? embedded : []) {
        const target = normalizeMockLaunchTarget(isRecord(value) ? { ...value, game_id: game.id } : value);
        if (!target) continue;
        const existing = migrated.find((entry) => entry.id === target.id);
        if (existing?.game_id === target.game_id) continue;
        if (existing) target.id = nextMockLaunchTargetId(migrated);
        migrated.push(target);
      }
      return rest;
    });
    writeMockLaunchTargets(migrated);
    localStorage.setItem("wlib-mock-games", JSON.stringify(nextGames));
    return migrated;
  } catch (_error) {
    return targets;
  }
};

export const readMockLaunchTargets = (): LaunchTarget[] => {
  let targets: LaunchTarget[] = [];
  try {
    const raw = localStorage.getItem(MOCK_LAUNCH_TARGETS_STORAGE_KEY);
    const parsed = raw ? (JSON.parse(raw) as unknown) : [];
    targets = Array.isArray(parsed)
      ? parsed.map(normalizeMockLaunchTarget).filter((target): target is LaunchTarget => target !== null)
      : [];
  } catch (_error) {
    // Fall through with an empty store.
  }
  return migrateEmbeddedMockLaunchTargets(targets);
};

export const writeMockLaunchTargets = (targets: LaunchTarget[]): void => {
  try {
    localStorage.setItem(MOCK_LAUNCH_TARGETS_STORAGE_KEY, JSON.stringify(targets));
  } catch (_error) {
    // Ignore browser mock persistence failures and keep the desktop contract unchanged.
  }
};

export const nextMockLaunchTargetId = (targets: LaunchTarget[]): number => {
  return targets.reduce((max, target) => Math.max(max, target.id), 0) + 1;
};

export const sortMockLaunchTargets = (targets: LaunchTarget[]): LaunchTarget[] => {
  return [...targets].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id);
};

/** `validate_target_launch_mode()`: why a target cannot get this own launch mode, or null. */
export const mockTargetLaunchModeRefusal = (value: unknown) =>
  typeof value === "string" && normalizeTargetLaunchMode(value) === value
    ? null
    : {
        success: false,
        mock: true,
        error: value === "custom"
          ? "Custom command is for the whole game. A launch target cannot have its own."
          : "Unknown launch mode for a launch target",
        error_code: "invalid_launch_mode",
      };

/** The mock's `games.default_part` column: the version of a default part that does not hold the installed release. */
type MockGameWithPart = GameRecord & { default_part?: { exe_path: string; version: string } | undefined };

export const mockDefaultTargetVersion = (game: GameRecord): string => {
  const own = (game as MockGameWithPart).default_part;
  return own && own.exe_path === game.exe_path ? own.version : (game.version || "").trim();
};

/** The game with (or, for null, without) its own default version. */
export const withMockDefaultPart = (game: GameRecord, version: string | null): GameRecord => {
  const next: MockGameWithPart = { ...game };
  if (version === null) delete next.default_part;
  else next.default_part = { exe_path: game.exe_path, version };
  return next;
};

const normMockPath = (value: string): string => value.trim().replace(/\\/g, "/").replace(/\/+$/, "");

export const mockPathInsideRoot = (pathValue: string, rootValue: string): boolean => {
  const path = normMockPath(pathValue);
  const root = normMockPath(rootValue);
  if (!path || !root || path.includes("://") || root.includes("://")) return false;
  return path === root || path.startsWith(`${root}/`);
};

export const findOpenMockUpdateTrialTarget = (
  exePath: string,
  targets: LaunchTarget[],
): LaunchTarget | null => {
  const rawExe = (exePath || "").trim();
  if (!rawExe || rawExe.includes("://")) return null;
  for (const target of targets) {
    if (target.version_kind !== "kept") continue;
    const trialRoot = (target.trial_root || "").trim();
    if (!trialRoot) continue;
    if (mockPathInsideRoot(rawExe, trialRoot)) return target;
  }
  return null;
};

export const buildMockUpdateTrial = (
  version: string,
  exePath: string,
  targets: LaunchTarget[],
): UpdateTrial | null => {
  const target = findOpenMockUpdateTrialTarget(exePath, targets);
  if (!target) return null;
  return {
    target_id: target.id,
    version: (version || "").trim(),
    old_version: (target.version || "").trim(),
    old_label: (target.label || "").trim(),
  };
};
