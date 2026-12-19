// SPDX-License-Identifier: GPL-3.0-or-later
/**
 * Browser mocks for version and status tracking (same payload shapes as the
 * bridge, configure-independent-game-tracking). The global policy is kept in
 * `wlib-mock-tracking-policy`; a game's own policy in its `tracking_policy`.
 *
 * What each source reported comes from the mock game: `f95_latest_version`,
 * `lc_latest_version`, the thread flags (F95, else LC) and the mock-only
 * `mock_source_states` object (`{ ryuugames: { latest_version }, vndb: { dev_status } }`).
 */
import type {
  GameRecord,
  GameTracking,
  GameTrackingChangeResponse,
  GameTrackingPolicy,
  GameTrackingResponse,
  TrackingObservation,
  TrackingPolicyResponse,
  TrackingProvider,
  TrackingRole,
  TrackingRolePolicy,
  TrackingRoleResult,
} from "../api";
import { sourceInUse } from "../../utils/gameSources.ts";
import { compareVersions } from "../../utils/versionOrder.ts";
import { TRACKING_PROVIDERS, TRACKING_ROLES, trackingSourceName } from "../../utils/updateCheck.ts";
import { isRecord, readMockGames } from "./games";
import { readMockSettings } from "./settings";

const POLICY_KEY = "wlib-mock-tracking-policy";
const AUTOMATIC: TrackingRolePolicy = { mode: "automatic", sources: [] };

const normalizeRole = (role: TrackingRole, value: unknown): TrackingRolePolicy | null => {
  if (!isRecord(value)) return null;
  const mode = value.mode;
  if (mode === "automatic") return AUTOMATIC;
  if (mode !== "preferred" && mode !== "multiple") return null;
  const allowed = TRACKING_PROVIDERS[role];
  const sources = Array.isArray(value.sources)
    ? [...new Set(value.sources.filter((site): site is string => typeof site === "string" && allowed.includes(site)))]
    : [];
  return sources.length ? { mode, sources } : null;
};

const normalizePolicy = (value: unknown): GameTrackingPolicy => {
  const policy: GameTrackingPolicy = {};
  if (!isRecord(value)) return policy;
  for (const role of TRACKING_ROLES) {
    const item = normalizeRole(role, value[role]);
    if (item) policy[role] = item;
  }
  return policy;
};

export const readMockTrackingPolicy = (): GameTrackingPolicy => {
  try {
    return normalizePolicy(JSON.parse(localStorage.getItem(POLICY_KEY) || "{}"));
  } catch {
    return {};
  }
};

const writeMockTrackingPolicy = (policy: GameTrackingPolicy): void => {
  try {
    localStorage.setItem(POLICY_KEY, JSON.stringify(policy));
  } catch {
    // Ignore storage errors in restricted previews.
  }
};

const writeMockGames = (games: GameRecord[]): void => {
  try {
    localStorage.setItem("wlib-mock-games", JSON.stringify(games));
  } catch {
    // Ignore storage errors in restricted previews.
  }
};

const globalPayload = (policy: GameTrackingPolicy): Record<TrackingRole, TrackingRolePolicy> => ({
  version: policy.version ?? AUTOMATIC,
  status: policy.status ?? AUTOMATIC,
});

const providers = (role: TrackingRole): TrackingProvider[] => {
  const off = readMockSettings().effective_sources_off ?? [];
  return TRACKING_PROVIDERS[role].map((site) => ({
    site,
    display_name: trackingSourceName(site),
    enabled: !off.includes(site),
  }));
};

const validate = (role: unknown, policy: unknown): [TrackingRole, TrackingRolePolicy] | { error: string; code: string } => {
  if (role !== "version" && role !== "status") return { error: "Choose version or status tracking.", code: "invalid_role" };
  if (!isRecord(policy) || !["automatic", "preferred", "multiple"].includes(String(policy.mode))) {
    return { error: "The tracking mode is not valid.", code: "invalid_policy" };
  }
  if (policy.mode === "automatic") return [role, AUTOMATIC];
  const sources = Array.isArray(policy.sources) ? policy.sources : [];
  if (!sources.length) return { error: "Choose at least one source.", code: "invalid_policy" };
  if (sources.some((site) => typeof site !== "string" || !TRACKING_PROVIDERS[role].includes(site))) {
    return { error: "A chosen source cannot give this information.", code: "incapable_provider" };
  }
  if (new Set(sources).size !== sources.length) return { error: "Each source can be chosen only once.", code: "duplicate_provider" };
  return [role, { mode: policy.mode as TrackingRolePolicy["mode"], sources: sources as string[] }];
};

// --- Observations and the effective result ---------------------------------

type MockStates = Record<string, { latest_version?: string; dev_status?: string }>;

const mockStates = (game: GameRecord): MockStates => {
  const raw = (game as unknown as Record<string, unknown>).mock_source_states;
  return isRecord(raw) ? (raw as MockStates) : {};
};

const flagStatus = (game: GameRecord): string =>
  game.thread_completed ? "completed" : game.thread_abandoned ? "abandoned" : game.thread_onhold ? "onhold" : "";

const observations = (game: GameRecord, role: TrackingRole): TrackingObservation[] => {
  const off = readMockSettings().effective_sources_off ?? [];
  const states = mockStates(game);
  const found: TrackingObservation[] = [];
  const add = (site: string, value: string) =>
    found.push({ site, value, at: "", available: sourceInUse(game, site, off) });
  if (role === "version") {
    if (game.f95_url) add("f95", game.f95_latest_version ?? "");
    if (game.lc_url) add("lc", game.lc_latest_version ?? "");
    if (states.ryuugames?.latest_version !== undefined) add("ryuugames", states.ryuugames.latest_version);
  } else {
    if (game.f95_url) add("f95", flagStatus(game));
    else if (game.lc_url) add("lc", flagStatus(game));
    if (states.vndb?.dev_status !== undefined) add("vndb", states.vndb.dev_status);
  }
  return found;
};

const pick = (role: TrackingRole, policy: TrackingRolePolicy, found: TrackingObservation[]) => {
  const listed = (available: boolean) =>
    policy.sources
      .map((site) => found.find((item) => item.site === site))
      .filter((item): item is TrackingObservation =>
        !!item && item.available === available && (role === "status" || !!item.value.trim()));
  let candidates = listed(true);
  let stale = false;
  if (!candidates.length) {
    candidates = listed(false).slice(0, 1);
    stale = candidates.length > 0;
  }
  const [first] = candidates;
  if (!first) return { best: undefined, site: "", fallback: false, stale: false, conflicts: [] as TrackingObservation[] };
  let best = first;
  const order = (a: TrackingObservation, b: TrackingObservation): number | null =>
    a.site !== b.site && (a.site === "ryuugames" || b.site === "ryuugames") ? null : compareVersions(a.value, b.value);
  if (role === "version" && policy.mode === "multiple" && !stale) {
    for (const item of candidates.slice(1)) if (order(item, best) === 1) best = item;
  }
  let site = best.site;
  if (role === "version" && policy.mode === "multiple" && ["f95", "lc"].includes(best.site)
    && candidates.filter((item) => ["f95", "lc"].includes(item.site) && order(item, best) === 0).length === 2) {
    site = "both";
    best = candidates.find((item) => item.site === "f95") ?? best;
  }
  const conflicts = role === "version"
    ? candidates.filter((item) => item.site !== best.site && !(site === "both" && ["f95", "lc"].includes(item.site)) && order(item, best) === null)
    : candidates.slice(1).filter((item) => item.value !== best.value);
  return { best, site, fallback: !stale && first.site !== policy.sources[0], stale, conflicts };
};

const roleResult = (game: GameRecord, role: TrackingRole, global: GameTrackingPolicy): TrackingRoleResult => {
  const own = normalizePolicy(game.tracking_policy)[role];
  const fromGlobal = global[role] && global[role].mode !== "automatic" ? global[role] : undefined;
  const policy = own ?? fromGlobal ?? AUTOMATIC;
  const from = own ? "game" : fromGlobal ? "global" : "default";
  const automaticValue = role === "version" ? game.latest_version ?? "" : flagStatus(game);
  const automaticSite = role === "version" ? game.latest_site ?? "" : game.f95_url ? "f95" : game.lc_url ? "lc" : "";
  const base = { mode: policy.mode, sources: policy.sources, from, at: "", automatic_value: automaticValue, automatic_site: automaticSite } as const;
  if (policy.mode === "automatic") {
    return { ...base, value: automaticValue, site: automaticSite, fallback: false, stale: false, conflicts: [] };
  }
  const chosen = pick(role, policy, observations(game, role));
  return {
    ...base,
    value: chosen.best?.value ?? "",
    site: chosen.site,
    fallback: chosen.fallback,
    stale: chosen.stale,
    conflicts: chosen.conflicts,
  };
};

const mockTracking = (game: GameRecord, global = readMockTrackingPolicy()): GameTracking => ({
  version: roleResult(game, "version", global),
  status: roleResult(game, "status", global),
});

/** A game record as get_games returns it: an explicit result replaces the shown values. */
export const applyMockTracking = (game: GameRecord, global = readMockTrackingPolicy()): GameRecord => {
  const tracking = mockTracking(game, global);
  if (tracking.version.mode === "automatic" && tracking.status.mode === "automatic") return game;
  const record: GameRecord = { ...game, tracking };
  if (tracking.version.mode !== "automatic") {
    record.latest_version = tracking.version.value;
    record.latest_site = tracking.version.site as NonNullable<GameRecord["latest_site"]>;
  }
  if (tracking.status.mode !== "automatic") {
    const value = tracking.status.value;
    record.thread_completed = value === "completed" ? 1 : 0;
    record.thread_onhold = value === "onhold" ? 1 : 0;
    record.thread_abandoned = value === "abandoned" ? 1 : 0;
  }
  return record;
};

// --- Bridge methods ---------------------------------------------------------

export const mockGetTrackingPolicy = (): TrackingPolicyResponse => ({
  success: true,
  policy: globalPayload(readMockTrackingPolicy()),
  providers: { version: providers("version"), status: providers("status") },
});

export const mockSetTrackingPolicy = (role: unknown, policy: unknown): TrackingPolicyResponse => {
  const parsed = validate(role, policy);
  if (!Array.isArray(parsed)) return { success: false, error: parsed.error, error_code: parsed.code };
  const [name, wanted] = parsed;
  const current = readMockTrackingPolicy();
  const previous = current[name] ?? AUTOMATIC;
  const next: GameTrackingPolicy = { ...current };
  delete next[name];
  if (wanted.mode !== "automatic") next[name] = wanted;
  writeMockTrackingPolicy(next);
  return { ...mockGetTrackingPolicy(), previous };
};

export const mockResetTrackingPolicy = (): TrackingPolicyResponse => {
  const previous = globalPayload(readMockTrackingPolicy());
  writeMockTrackingPolicy({});
  return { ...mockGetTrackingPolicy(), previous };
};

export const mockGetGameTracking = (gameId: number): GameTrackingResponse => {
  const game = readMockGames().find((item) => item.id === gameId);
  if (!game) return { success: false, error: "Game not found", error_code: "game_not_found" };
  const global = readMockTrackingPolicy();
  const own = normalizePolicy(game.tracking_policy);
  const tracking = mockTracking(game, global);
  const role = (name: TrackingRole) => ({
    ...tracking[name],
    game_policy: own[name] ?? null,
    global_policy: global[name] ?? AUTOMATIC,
    observations: observations(game, name),
    providers: providers(name),
  });
  return { success: true, game_id: gameId, roles: { version: role("version"), status: role("status") } };
};

export const mockSetGameTrackingPolicy = (gameId: number, role: unknown, policy: unknown): GameTrackingChangeResponse => {
  const games = readMockGames();
  const game = games.find((item) => item.id === gameId);
  if (!game) return { success: false, error: "Game not found", error_code: "game_not_found" };
  let name: TrackingRole;
  let wanted: TrackingRolePolicy | null = null;
  if (policy === null || policy === "inherit") {
    if (role !== "version" && role !== "status") {
      return { success: false, error: "Choose version or status tracking.", error_code: "invalid_role" };
    }
    name = role;
  } else {
    const parsed = validate(role, policy);
    if (!Array.isArray(parsed)) return { success: false, error: parsed.error, error_code: parsed.code };
    [name, wanted] = parsed;
  }
  const stored = game.tracking_policy ?? null;
  const next: GameTrackingPolicy = { ...normalizePolicy(stored) };
  delete next[name];
  if (wanted) next[name] = wanted;
  const changed = JSON.stringify(next) !== JSON.stringify(normalizePolicy(stored));
  if (changed) {
    game.tracking_policy = next;
    writeMockGames(games);
  }
  return {
    success: true,
    changed,
    previous: { tracking_policy: stored ? normalizePolicy(stored) : null },
    changed_game_ids: [gameId],
  };
};
