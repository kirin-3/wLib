// SPDX-License-Identifier: GPL-3.0-or-later
import { normalizeGraphicsFallback, normalizeGraphicsRendering } from "../../utils/renderingMode";
import type { CloseBehavior, GamescopeSettings, LcPlusMode, LcPlusTier, OnboardingProfile, OnboardingStatus, OnboardingStepId, RpgmakerLinuxRunnerStatus, SaveBackupKeep, SettingsResponse, UpdateOldVersionSetting } from "../api";
import { FILTER_OPTIONS, SCALER_OPTIONS, WINDOW_MODE_OPTIONS, argsError, fpsLimitError, normalizeResolution } from "../../utils/gamescope";
import type { LibraryFilterSet } from "../../utils/libraryFilters";
import type { LibraryFilterPreset } from "../../utils/libraryViewState";
import { parseOwnership } from "../../utils/ownership";
import { FILTER_MIN_RATING_VALUES, VALID_SORT_FIELDS, normalizeSourceIssueFilters, type FilterInstallState, type FilterMinRating, type FilterOwnership } from "../../utils/libraryViewState";
import { isRecord } from "./games";
import { mockSaveBackupsAvailable } from "./saveBackupsAvailable";
import { mockRemovedGames } from "./stats";
import { normalizeDisplayServer } from "../../utils/displayServer";

const MOCK_SETTINGS_STORAGE_KEY = "wlib-mock-settings";
export const DEFAULT_MOCK_SETTINGS: SettingsResponse = {
  game_display_server: "auto",
  gamemode_enabled: false,
  mangohud_enabled: false,
  gamescope_enabled: false,
  gamescope_window_mode: "fullscreen",
  gamescope_output_resolution: "",
  gamescope_game_resolution: "",
  gamescope_scaler: "auto",
  gamescope_filter: "linear",
  gamescope_fps_limit: "",
  gamescope_args: "",
  html_builtin_player: true,
  web_player_devtools: true,
  pre_launch_command: "",
  post_exit_command: "",
  launch_commands_review: false,
  easyrpg_player_path: "",
  easyrpg_rtp_2000: "",
  easyrpg_rtp_2003: "",
  rpgmaker_runner_scripts: "",
  sandbox_new_games: false,
  block_network_new_games: false,
  sandboxie_custom_path: "",
  locale_emulator_path: "",
  torrent_seed_mode: "ask",
  torrent_seed_ratio: 1,
  torrent_seed_hours: "",
  torrent_upload_limit_kib: 0,
  download_limit_kib: 0,
  download_max_active: 2,
  download_pause_while_playing: true,
  download_pause_on_battery: false,
  torrent_port_mapping: false,
  torrent_watch_folder: "",
  torrent_export_warning_accepted: false,
  tag_colors: {},
  custom_play_statuses: [],
  collections: [],
  new_game_collection: "",
  library_filter_presets: [],
  urm_rpa_path: "",
  proton_path: "",
  wine_prefix_path: "",
  enable_logging: false,
  rpgmaker_linux_runner_path: "",
  rpgmaker_linux_runner_status: {
    available: false,
    path: "",
    source: "",
    configured_path: "",
    error: "RPG Maker Linux runner is not installed or configured.",
    mkxpz: { installed: false, path: "" },
    installable: {
      supported: true,
      can_install: true,
      missing_tools: [],
      reason: "",
    },
  },
  library_folder: "",
  library_folders: [],
  library_folder_pattern: "{creator}/{title}/{version}",
  downloads_folder: "",
  downloads_folder_exists: true,
  in_app_download_folder: "",
  in_app_download_folder_exists: true,
  download_detection_enabled: true,
  storage_recount_after_changes: false,
  save_backup_keep: "all",
  auto_backup_saves: false,
  auto_save_backup_keep: 5,
  save_backup_folder: "",
  save_backup_folder_available: true,
  backup_saves_on_version_switch: true,
  previous_versions_keep: 1,
  update_old_version: "remove",
  catalog_enabled: true,
  catalog_optional_data: false,
  sources_off: [],
  sources_override_enabled: false,
  sources_off_override: [],
  effective_sources_off: [],
  local_only: false,
  providers: [
    { id: "f95", display_name: "F95Zone", capabilities: ["identify", "values", "version", "thread_states", "builds"] },
    { id: "lc", display_name: "LewdCorner", capabilities: ["identify", "values", "version", "thread_states", "builds"] },
    { id: "dlsite", display_name: "DLsite", capabilities: ["identify", "values", "builds"] },
    { id: "vndb", display_name: "VNDB", capabilities: ["identify", "values", "live_values", "dev_status"] },
    { id: "ryuugames", display_name: "Ryuugames", capabilities: ["identify", "values", "version", "builds"] },
    { id: "steam", display_name: "Steam", capabilities: ["identify", "values", "live_values"] },
    { id: "itch", display_name: "itch.io", capabilities: ["identify", "values"] },
    { id: "animesharing", display_name: "Anime-Sharing", capabilities: ["identify", "values"] },
  ],
  source_tags_enabled: true,
  stats_enabled: true,
  removed_games_count: 0,
  artwork_show_mature: true,
  artwork_show_unclassified: true,
  lc_enabled: false,
  lc_plus: false,
  lc_plus_mode: "auto",
  lc_plus_detected: "",
  lc_plus_detected_at: "",
  lc_plus_check: "ready",
  whats_new_seen_version: "",
  language_notice_seen: true,
  link_browser: "",
  link_browser_name: "",
  link_private_window: false,
  language: "",
  languages: [],
  graphics_rendering: "auto",
  graphics_fallback: null,
  close_behavior: "ask",
  tray_available: true,
  keep_awake_downloads: false,
  smooth_scrolling: true,
  download_notifications: true,
};

export const CLOSE_BEHAVIORS: readonly CloseBehavior[] = ["ask", "finish", "tray", "quit"];

const lcPlusTier = (value: unknown): LcPlusTier => value === "plus" || value === "standard" ? value : "";
// Mock rule like the backend: an old "I have LC Plus" on is Yes, anything else without a mode is Auto.
const lcPlusMode = (source: Record<string, unknown>): LcPlusMode =>
  source.lc_plus_mode === "yes" || source.lc_plus_mode === "no" || source.lc_plus_mode === "auto"
    ? source.lc_plus_mode
    : source.lc_plus === true ? "yes" : "auto";

const stringList = (value: unknown): string[] =>
  Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];

const normalizeMockFilterGroup = (source: Record<string, unknown>): LibraryFilterSet => {
  const rawInstall = typeof source.filterInstallState === "string" ? source.filterInstallState.trim().toLowerCase() : "";
  const parsedOwnership = parseOwnership(source.filterOwnership);
  const filterOwnership: FilterOwnership = rawInstall === "wishlist" ? (parsedOwnership || "wishlist") : parsedOwnership;
  const filterInstallState: FilterInstallState =
    rawInstall === "installed" || rawInstall === "not_installed" ? rawInstall : "";
  return {
    filterCollection:
      typeof source.filterCollection === "string" &&
      ["All", "Favorites", "Updates available", "Update checks off", "New since finished", "Unplayed update", "Recently played"].includes(source.filterCollection)
        ? (source.filterCollection as LibraryFilterPreset["filterCollection"])
        : "All",
    filterStatuses: Array.isArray(source.filterStatuses)
      ? source.filterStatuses.filter((status): status is string => typeof status === "string")
      : [],
    filterOwnership,
    filterInstallState,
  filterMinRating:
    typeof source.filterMinRating === "string" &&
    (FILTER_MIN_RATING_VALUES as readonly string[]).includes(source.filterMinRating)
      ? (source.filterMinRating as FilterMinRating)
      : "",
  filterSources: Array.isArray(source.filterSources)
    ? source.filterSources.filter((item): item is string => typeof item === "string")
    : [],
  filterEngines: Array.isArray(source.filterEngines)
    ? source.filterEngines.filter((engine): engine is string => typeof engine === "string")
    : [],
  filterThreadStates: [...new Set(stringList(source.filterThreadStates))].filter(
    (value): value is LibraryFilterPreset["filterThreadStates"][number] =>
      ["finished", "onhold", "abandoned", "ongoing"].includes(value),
  ),
  filterSourceIssues: normalizeSourceIssueFilters(stringList(source.filterSourceIssues)),
  filterTags: stringList(source.filterTags),
  filterExcludedSources: stringList(source.filterExcludedSources),
  filterExcludedEngines: stringList(source.filterExcludedEngines),
  filterExcludedTags: stringList(source.filterExcludedTags),
  filterSeries: stringList(source.filterSeries),
  filterExcludedSeries: stringList(source.filterExcludedSeries),
    filterTagMatch: source.filterTagMatch === "any" ? "any" : "all",
    filterSourceMatch: source.filterSourceMatch === "all" ? "all" : "any",
  };
};

export const normalizeMockFilterPresets = (value: unknown): LibraryFilterPreset[] => {
  if (!Array.isArray(value)) return [];
  const seen = new Set<string>(["all"]);
  const presets: LibraryFilterPreset[] = [];
  for (const entry of value) {
    if (typeof entry !== "object" || entry === null || Array.isArray(entry)) continue;
    const source = entry as Record<string, unknown>;
    const name = typeof source.name === "string" ? source.name.trim() : "";
    if (!name || name.length > 40 || seen.has(name.toLowerCase())) continue;
    seen.add(name.toLowerCase());
    const orGroups = Array.isArray(source.orGroups)
      ? source.orGroups
          .filter((item): item is Record<string, unknown> => typeof item === "object" && item !== null && !Array.isArray(item))
          .slice(0, 3)
          .map(normalizeMockFilterGroup)
      : [];
    presets.push({
      name,
      ...normalizeMockFilterGroup(source),
      orGroups,
      sortBy:
        typeof source.sortBy === "string" && VALID_SORT_FIELDS.has(source.sortBy as Exclude<LibraryFilterPreset["sortBy"], "">)
          ? (source.sortBy as LibraryFilterPreset["sortBy"])
          : "",
      sortDir: source.sortDir === "asc" || source.sortDir === "desc" ? source.sortDir : "",
    });
  }
  return presets;
};

export const isSaveBackupKeep = (value: unknown): value is SaveBackupKeep =>
  value === "all" || (typeof value === "number" && Number.isInteger(value) && value >= 1 && value <= 99);

// Mirrors Api._is_actionable_remote_version: empty and placeholder versions are
// extraction failures, not successful checks with no update.
export const isActionableVersion = (value: unknown): boolean => {
  const normalized = String(value ?? "").trim().toLowerCase();
  return !["", "unknown", "n/a", "na", "none", "null"].includes(normalized);
};

// As in the app. `wlib-mock-languages` can hold another list of { code, name }.
const MOCK_LANGUAGES: SettingsResponse["languages"] = [
  { code: "en", name: "English" }, { code: "de", name: "Deutsch" }, { code: "tr", name: "Türkçe" }, { code: "zh-CN", name: "简体中文" },
];
const mockLanguages = (): SettingsResponse["languages"] => JSON.parse(localStorage.getItem("wlib-mock-languages") || "null") as SettingsResponse["languages"] | null ?? MOCK_LANGUAGES;

export const normalizeMockSettings = (value: unknown): SettingsResponse => {
  const source = typeof value === "object" && value !== null ? (value as Record<string, unknown>) : {};
  const rpgmakerRunnerPath =
    typeof source.rpgmaker_linux_runner_path === "string"
      ? source.rpgmaker_linux_runner_path
      : DEFAULT_MOCK_SETTINGS.rpgmaker_linux_runner_path;
  const rpgmakerRunnerStatus = normalizeMockRpgmakerLinuxStatus(
    source.rpgmaker_linux_runner_status,
    rpgmakerRunnerPath,
  );

  return {
    custom_play_statuses: Array.isArray(source.custom_play_statuses) ? source.custom_play_statuses.filter((name): name is string => typeof name === "string") : [],
    gamemode_enabled: source.gamemode_enabled === true,
    mangohud_enabled: source.mangohud_enabled === true,
    ...normalizeMockGamescope(source),
    game_display_server: normalizeDisplayServer(source.game_display_server),
    html_builtin_player: source.html_builtin_player !== false,
    web_player_devtools: source.web_player_devtools !== false,
    pre_launch_command: typeof source.pre_launch_command === "string" ? source.pre_launch_command : "",
    post_exit_command: typeof source.post_exit_command === "string" ? source.post_exit_command : "",
    launch_commands_review: source.launch_commands_review === true,
    easyrpg_player_path: typeof source.easyrpg_player_path === "string" ? source.easyrpg_player_path : "",
    easyrpg_rtp_2000: typeof source.easyrpg_rtp_2000 === "string" ? source.easyrpg_rtp_2000 : "",
    easyrpg_rtp_2003: typeof source.easyrpg_rtp_2003 === "string" ? source.easyrpg_rtp_2003 : "",
    rpgmaker_runner_scripts: typeof source.rpgmaker_runner_scripts === "string" ? source.rpgmaker_runner_scripts : "",
    sandbox_new_games: source.sandbox_new_games === true,
    block_network_new_games: source.block_network_new_games === true,
    sandboxie_custom_path: typeof source.sandboxie_custom_path === "string" ? source.sandboxie_custom_path : "",
    locale_emulator_path: typeof source.locale_emulator_path === "string" ? source.locale_emulator_path : "",
    torrent_seed_mode: source.torrent_seed_mode === "always" || source.torrent_seed_mode === "never" ? source.torrent_seed_mode : "ask",
    torrent_seed_ratio: typeof source.torrent_seed_ratio === "number" && source.torrent_seed_ratio >= 0 ? source.torrent_seed_ratio : 1,
    torrent_seed_hours: typeof source.torrent_seed_hours === "number" && source.torrent_seed_hours > 0 ? source.torrent_seed_hours : "",
    download_limit_kib: typeof source.download_limit_kib === "number" && source.download_limit_kib > 0 ? Math.floor(source.download_limit_kib) : 0,
    download_max_active: typeof source.download_max_active === "number" && Number.isInteger(source.download_max_active) && source.download_max_active >= 1 && source.download_max_active <= 5 ? source.download_max_active : 2,
    download_pause_while_playing: source.download_pause_while_playing !== false,
    download_pause_on_battery: source.download_pause_on_battery === true,
    torrent_upload_limit_kib: typeof source.torrent_upload_limit_kib === "number" && source.torrent_upload_limit_kib > 0 ? Math.floor(source.torrent_upload_limit_kib) : 0,
    torrent_port_mapping: source.torrent_port_mapping === true,
    torrent_watch_folder: typeof source.torrent_watch_folder === "string" ? source.torrent_watch_folder : "",
    torrent_export_warning_accepted: source.torrent_export_warning_accepted === true,
    tag_colors: typeof source.tag_colors === "object" && source.tag_colors !== null
      ? Object.fromEntries(Object.entries(source.tag_colors).filter(([name, swatch]) => name.trim() && typeof swatch === "string" && ["red", "orange", "yellow", "green", "teal", "blue", "purple", "pink"].includes(swatch)).map(([name, swatch]) => [name.trim().toLowerCase(), swatch])) : {},
    collections: Array.isArray(source.collections) ? source.collections.filter((name): name is string => typeof name === "string") : [],
    new_game_collection: Array.isArray(source.collections) && typeof source.new_game_collection === "string" && source.collections.includes(source.new_game_collection)
      ? source.new_game_collection : "",
    library_filter_presets: normalizeMockFilterPresets(source.library_filter_presets),
    urm_rpa_path: typeof source.urm_rpa_path === "string" ? source.urm_rpa_path : "",
    proton_path: typeof source.proton_path === "string" ? source.proton_path : DEFAULT_MOCK_SETTINGS.proton_path,
    wine_prefix_path:
      typeof source.wine_prefix_path === "string"
        ? source.wine_prefix_path
        : DEFAULT_MOCK_SETTINGS.wine_prefix_path,
    enable_logging:
      typeof source.enable_logging === "boolean"
        ? source.enable_logging
        : DEFAULT_MOCK_SETTINGS.enable_logging,
    update_notifications: source.update_notifications !== false,
    close_behavior: CLOSE_BEHAVIORS.find((choice) => choice === source.close_behavior) ?? "ask",
    // `wlib-mock-settings` with tray_available: false stands for a desktop without a tray.
    tray_available: source.tray_available !== false,
    keep_awake_downloads: source.keep_awake_downloads === true,
    smooth_scrolling: source.smooth_scrolling !== false,
    download_notifications: source.download_notifications !== false,
    rpgmaker_linux_runner_path: rpgmakerRunnerPath,
    rpgmaker_linux_runner_status: rpgmakerRunnerStatus,
    library_folder:
      typeof source.library_folder === "string"
        ? source.library_folder
        : DEFAULT_MOCK_SETTINGS.library_folder,
    library_folders: Array.isArray(source.library_folders)
      ? source.library_folders.filter((p): p is string => typeof p === "string")
      : typeof source.library_folder === "string" && source.library_folder ? [source.library_folder] : [],
    library_folder_pattern:
      typeof source.library_folder_pattern === "string" && source.library_folder_pattern.trim()
        ? source.library_folder_pattern
        : DEFAULT_MOCK_SETTINGS.library_folder_pattern,
    downloads_folder:
      typeof source.downloads_folder === "string"
        ? source.downloads_folder
        : DEFAULT_MOCK_SETTINGS.downloads_folder,
    downloads_folder_exists:
      typeof source.downloads_folder_exists === "boolean"
        ? source.downloads_folder_exists
        : DEFAULT_MOCK_SETTINGS.downloads_folder_exists,
    in_app_download_folder:
      typeof source.in_app_download_folder === "string"
        ? source.in_app_download_folder
        : DEFAULT_MOCK_SETTINGS.in_app_download_folder,
    in_app_download_folder_exists:
      typeof source.in_app_download_folder_exists === "boolean"
        ? source.in_app_download_folder_exists
        : DEFAULT_MOCK_SETTINGS.in_app_download_folder_exists,
    download_detection_enabled:
      typeof source.download_detection_enabled === "boolean"
        ? source.download_detection_enabled
        : DEFAULT_MOCK_SETTINGS.download_detection_enabled,
    storage_recount_after_changes:
      typeof source.storage_recount_after_changes === "boolean"
        ? source.storage_recount_after_changes
        : DEFAULT_MOCK_SETTINGS.storage_recount_after_changes,
    save_backup_keep: isSaveBackupKeep(source.save_backup_keep) ? source.save_backup_keep : "all",
    auto_backup_saves: source.auto_backup_saves === true,
    auto_save_backup_keep: isSaveBackupKeep(source.auto_save_backup_keep) ? source.auto_save_backup_keep : 5,
    save_backup_folder: typeof source.save_backup_folder === "string" ? source.save_backup_folder : "",
    save_backup_folder_available: mockSaveBackupsAvailable(),
    backup_saves_on_version_switch: source.backup_saves_on_version_switch !== false,
    previous_versions_keep: isSaveBackupKeep(source.previous_versions_keep) ? source.previous_versions_keep : 1,
    update_old_version:
      source.update_old_version === "remove" ||
      source.update_old_version === "try" ||
      source.update_old_version === "keep"
        ? (source.update_old_version as UpdateOldVersionSetting)
        : "remove",
    catalog_enabled: source.catalog_enabled !== false,
    catalog_optional_data: source.catalog_optional_data === true,
    // Like the backend: known provider ids only, in provider order.
    sources_off: Array.isArray(source.sources_off)
      ? DEFAULT_MOCK_SETTINGS.providers
        .map((provider) => provider.id)
        .filter((id) => (source.sources_off as unknown[]).includes(id))
      : [],
    sources_override_enabled: source.sources_override_enabled === true,
    sources_off_override: Array.isArray(source.sources_off_override)
      ? DEFAULT_MOCK_SETTINGS.providers
        .map((provider) => provider.id)
        .filter((id) => (source.sources_off_override as unknown[]).includes(id))
      : [],
    effective_sources_off: (() => {
      const normalize = (raw: unknown): string[] => (
        Array.isArray(raw)
          ? DEFAULT_MOCK_SETTINGS.providers
            .map((provider) => provider.id)
            .filter((id) => (raw as unknown[]).includes(id))
          : []
      );
      return source.sources_override_enabled === true
        ? normalize(source.sources_off_override)
        : normalize(source.sources_off);
    })(),
    local_only: source.local_only === true,
    providers: DEFAULT_MOCK_SETTINGS.providers,
    source_tags_enabled: source.source_tags_enabled !== false,
    stats_enabled: source.stats_enabled !== false,
    removed_games_count: mockRemovedGames().length,
    artwork_show_mature: source.artwork_show_mature !== false,
    artwork_show_unclassified: source.artwork_show_unclassified !== false,
    lc_enabled: source.lc_enabled === true,
    lc_plus: lcPlusMode(source) === "yes" || (lcPlusMode(source) === "auto" && lcPlusTier(source.lc_plus_detected) === "plus"),
    lc_plus_mode: lcPlusMode(source),
    lc_plus_detected: lcPlusTier(source.lc_plus_detected),
    lc_plus_detected_at: typeof source.lc_plus_detected_at === "string" ? source.lc_plus_detected_at : "",
    lc_plus_check: source.lc_plus_check === "no_extension" || source.lc_plus_check === "no_catalog" ? source.lc_plus_check : "ready",
    whats_new_seen_version: typeof source.whats_new_seen_version === "string" ? source.whats_new_seen_version.trim() : "",
    link_browser: typeof source.link_browser === "string" ? source.link_browser.trim() : "",
    link_browser_name: typeof source.link_browser_name === "string" ? source.link_browser_name.trim() : "",
    link_private_window: source.link_private_window === true || source.link_private_window === "true",
    language: typeof source.language === "string" ? source.language : "",
    // Seen unless a check says false, or each check in another language would get the notice.
    language_notice_seen: source.language_notice_seen !== false,
    languages: mockLanguages(),
    graphics_rendering: normalizeGraphicsRendering(source.graphics_rendering),
    graphics_fallback: normalizeGraphicsFallback(source.graphics_fallback),
  };
};

const normalizeMockRpgmakerLinuxStatus = (
  value: unknown,
  configuredPath: string,
): RpgmakerLinuxRunnerStatus => {
  const source = isRecord(value) ? value : {};
  const path =
    typeof source.path === "string" ? source.path : configuredPath.trim();
  const available =
    typeof source.available === "boolean" ? source.available : !!path.trim();

  const rawMkxpz =
    typeof source.mkxpz === "object" && source.mkxpz !== null
      ? (source.mkxpz as Record<string, unknown>)
      : {};
  const rawInstallable =
    typeof source.installable === "object" && source.installable !== null
      ? (source.installable as Record<string, unknown>)
      : {};

  return {
    available,
    path: available ? path : "",
    source:
      typeof source.source === "string"
        ? source.source
        : available
          ? "configured"
          : "",
    configured_path:
      typeof source.configured_path === "string"
        ? source.configured_path
        : configuredPath,
    error:
      typeof source.error === "string"
        ? source.error
        : available
          ? ""
          : DEFAULT_MOCK_SETTINGS.rpgmaker_linux_runner_status.error,
    mkxpz: {
      installed: rawMkxpz.installed === true,
      path: typeof rawMkxpz.path === "string" ? rawMkxpz.path : "",
    },
    installable: {
      supported: typeof rawInstallable.supported === "boolean" ? rawInstallable.supported : true,
      can_install: typeof rawInstallable.can_install === "boolean" ? rawInstallable.can_install : true,
      missing_tools: Array.isArray(rawInstallable.missing_tools)
        ? rawInstallable.missing_tools.filter((v): v is string => typeof v === "string")
        : [],
      reason: typeof rawInstallable.reason === "string" ? rawInstallable.reason : "",
    },
  };
};

// Optional localStorage switch "wlib-mock-smart-collections" for UI checks:
// - "demo": one manual tab ("Backlog") and two smart tabs ("Ren'Py now" with
//   weighted rating sort, "Binge" with no stored sort).
// - "clash": a manual tab and a smart tab both named "Backlog", plus "Ren'Py now".
const smartCollectionsMockFixture = (mode: string | null): SettingsResponse | null => {
  if (mode === "demo") {
    return normalizeMockSettings({
      collections: ["Backlog"],
      library_filter_presets: [
        {
          name: "Ren'Py now",
          filterEngines: ["Ren'Py"],
          filterStatuses: ["Playing"],
          sortBy: "weighted_rating",
          sortDir: "desc",
        },
        {
          name: "Binge",
          filterThreadStates: ["finished"],
          sortBy: "",
          sortDir: "",
        },
      ],
    });
  }
  if (mode === "clash") {
    return normalizeMockSettings({
      collections: ["Backlog"],
      library_filter_presets: [
        {
          name: "Backlog",
          filterEngines: ["Ren'Py"],
          sortBy: "weighted_rating",
          sortDir: "desc",
        },
        {
          name: "Ren'Py now",
          filterStatuses: ["Playing"],
          sortBy: "title",
          sortDir: "asc",
        },
      ],
    });
  }
  return null;
};

export const readMockSettings = (): SettingsResponse => {
  try {
    const raw = localStorage.getItem(MOCK_SETTINGS_STORAGE_KEY);
    if (raw) return normalizeMockSettings(JSON.parse(raw) as unknown);
    const fixture = smartCollectionsMockFixture(localStorage.getItem("wlib-mock-smart-collections"));
    return { ...(fixture ?? DEFAULT_MOCK_SETTINGS), languages: mockLanguages() };
  } catch (_error) {
    return DEFAULT_MOCK_SETTINGS;
  }
};

export const writeMockSettings = (settings: SettingsResponse): void => {
  try {
    localStorage.setItem(MOCK_SETTINGS_STORAGE_KEY, JSON.stringify(settings));
  } catch (_error) {
    // Ignore browser mock persistence failures and fall back to defaults.
  }
};

const MOCK_ONBOARDING_STORAGE_KEY = "wlib-mock-onboarding";
// Old six-step ids map to the three steps, like the backend does.
const MOCK_LEGACY_ONBOARDING_STEPS: Record<string, OnboardingStepId> = {
  welcome: "welcome",
  catalog: "catalog",
  lc: "catalog",
  import: "import",
  extension: "import",
  done: "import",
};

export interface MockOnboardingStore {
  status: OnboardingStatus;
  step: OnboardingStepId | "";
  catalog_held: boolean;
  release_calls: number;
  profile: OnboardingProfile;
  intro: boolean;
  /** finish_onboarding calls to fail before one succeeds (save retry checks). */
  finish_failures: number;
  finish_calls: number;
}

export const isMockOnboardingStep = (value: unknown): value is OnboardingStepId =>
  typeof value === "string" && Object.hasOwn(MOCK_LEGACY_ONBOARDING_STEPS, value);

export const mockOnboardingStep = (value: unknown): OnboardingStepId | "" =>
  isMockOnboardingStep(value) ? (MOCK_LEGACY_ONBOARDING_STEPS[value] ?? "") : "";

const FINISHED_MOCK_ONBOARDING: MockOnboardingStore = {
  status: "done",
  step: "",
  catalog_held: false,
  release_calls: 0,
  profile: "finished",
  intro: false,
  finish_failures: 0,
  finish_calls: 0,
};

const isMockProfile = (value: unknown): value is OnboardingProfile =>
  value === "fresh" || value === "pending" || value === "existing" || value === "finished";

export const readMockOnboarding = (): MockOnboardingStore => {
  try {
    const raw = localStorage.getItem(MOCK_ONBOARDING_STORAGE_KEY);
    // Absent key: default to finished so existing UI checks and plain browser
    // previews stay unobstructed. Tests set "{}" or "" to run first-run onboarding.
    if (raw === null) return { ...FINISHED_MOCK_ONBOARDING };
    const trimmed = raw.trim();
    const parsed = trimmed ? (JSON.parse(trimmed) as unknown) : {};
    const source = isRecord(parsed) ? parsed : {};
    const status: OnboardingStatus =
      source.status === "done" || source.status === "skipped" ? source.status : "";
    const step = mockOnboardingStep(source.step);
    const profile: OnboardingProfile = isMockProfile(source.profile)
      ? source.profile
      : status
        ? "finished"
        : step
          ? "pending"
          : "fresh";
    const opensSetup = profile === "fresh" || profile === "pending";
    const defaultHeld = status === "" && opensSetup && step !== "import";
    const catalog_held = typeof source.catalog_held === "boolean" ? source.catalog_held : defaultHeld;
    const number = (value: unknown): number => (typeof value === "number" ? value : 0);
    return {
      status,
      step,
      catalog_held,
      release_calls: number(source.release_calls),
      profile,
      intro: source.intro === true,
      finish_failures: number(source.finish_failures),
      finish_calls: number(source.finish_calls),
    };
  } catch (_error) {
    return { ...FINISHED_MOCK_ONBOARDING };
  }
};

export const writeMockOnboarding = (state: MockOnboardingStore): void => {
  try {
    localStorage.setItem(MOCK_ONBOARDING_STORAGE_KEY, JSON.stringify(state));
  } catch (_error) {
    // Ignore browser mock persistence failures.
  }
};

const normalizeMockGamescope = (source: Record<string, unknown>): GamescopeSettings => {
  const text = (key: string): string => (typeof source[key] === "string" || typeof source[key] === "number" ? String(source[key]) : "");
  const pick = <T extends string>(key: string, options: ReadonlyArray<{ value: T }>, fallback: T): T =>
    options.find((option) => option.value === text(key))?.value ?? fallback;
  return {
    gamescope_enabled: source.gamescope_enabled === true,
    gamescope_window_mode: pick("gamescope_window_mode", WINDOW_MODE_OPTIONS, "fullscreen"),
    gamescope_output_resolution: normalizeResolution(text("gamescope_output_resolution")),
    gamescope_game_resolution: normalizeResolution(text("gamescope_game_resolution")),
    gamescope_scaler: pick("gamescope_scaler", SCALER_OPTIONS, "auto"),
    gamescope_filter: pick("gamescope_filter", FILTER_OPTIONS, "linear"),
    gamescope_fps_limit: fpsLimitError(text("gamescope_fps_limit")) ? "" : text("gamescope_fps_limit").trim(),
    gamescope_args: argsError(text("gamescope_args")) ? "" : text("gamescope_args").trim(),
  };
};
