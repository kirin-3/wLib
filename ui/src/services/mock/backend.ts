// SPDX-License-Identifier: GPL-3.0-or-later
import { classifyMockManualLink, parseMockSiteLinks } from "./siteLinks";
import { validateBookmarkUrl, validatePersonalBookmarksList } from "../../utils/personalBookmarks";
import { f95ThreadId } from "../../utils/addGameForm.ts";
import { readCoverText } from "../../utils/coverLink.ts";
import { downloadSites, normalizeLcThreadUrl } from "../../utils/lewdcorner.ts";
import { hasCheckSource, sourceInUse } from "../../utils/gameSources.ts";
import type { ApiErrorResult, ArchiveInstallStatus, BepInExInstalled, DownloadSite, BulkUpdateResultItem, CompanionTool, CompanionToolInput, GameRecord, GameScreenshotsResponse, GameToolEngine, GameToolsResponse, LaunchMode, LaunchTarget, LibraryBackupSection, LocaleEmulatorStatus, LibrarySyncStatus, LoginEntryState, PageLanguage, PlaySession, RenpyConsoleState, RenpyExtractOptions, RgssExtractOptions, StoreLink, TranslationFile, UpdateBuild, UpdateStatusResponse, VersionEvent } from "../api";
import { LAUNCH_MODE_OPTIONS, effectiveLaunchMode, normalizeTargetLaunchMode } from "../../utils/launchMode";
import { hasAvailableUpdate, updatesMuted, isArchived, isInstalled, isInstalledPath, isUpdateSkipped, isWishlisted, normalizeVersion, parseOwnership, resolveOwnership } from "../../utils/libraryGames";
import { CONSERVATIVE_PLATFORM_CAPABILITIES } from "../../utils/platformPolicy";
import { normalizePlayStatus, validateCustomPlayStatuses } from "../../utils/playStatus";
import { HTML_PLAYER_FIRST_USE_NOTICE, resolveWebPlayer } from "../../utils/webPlayer";
import { argsError, fpsLimitError, resolutionError } from "../../utils/gamescope";
import {
  publisherError,
  userScreenshotLinesError,
  parseDevelopmentStatus,
  parseTranslationStatus,
  parseUserScreenshotLines,
  releaseDateError,
} from "../../utils/manualDetails";
import {
  isFieldLocked,
  isLockableField,
  validateLockedFieldsInput,
} from "../../utils/metadataLocks";
import { mockAddedGameFiles, mockKeptFiles } from "./addedFiles";
import { mockAttachmentList, readMockAttachments, writeMockAttachments } from "./attachments";
import { checkMockNewGameCollections, rewriteMockGameCollections, validateMockCollectionList, writeMockCollections } from "./collections";
import { readMockCompanions, writeMockCompanions } from "./companions";
import { MOCK_CATALOG_SOURCES, MOCK_DIAGNOSTICS, MOCK_DIAGNOSTICS_REPORT, MOCK_DIAGNOSTICS_TOOLS, MOCK_SCREENSHOT_SET_B } from "./fixtures";
import { withMockChangedGameIds } from "./changedGames";
import { MockGameFiles } from "./gameFiles";
import { mockScanGamesFolder } from "./importScan";
import { MockDiscover, validateMockAddMatch } from "./discover";
import { mockDiscoverSearches } from "./discoverSearches";
import { mockPlayStats } from "./stats";
import { MockDownloads } from "./downloads";
import { mockGameSaves } from "./gameSaves";
import { mockSaveBackupFolder } from "./saveBackupFolder";
import { mockDataFolder } from "./dataFolder";
import { mockDiagnosticsSourceStatus, mockMarkSourceHealthSeen, mockSourceHealthResponse, mockUpdateStatusForSourceHealth } from "./sourceHealth";
import { isRecord, readMockGames } from "./games";
import { recordMockUpdateChecks } from "./updateCheckTimes";
import {
  buildMockUpdateTrial,
  detectMockLaunchTargetRoot,
  findOpenMockUpdateTrialTarget,
  mockDefaultTargetVersion,
  normalizeMockLaunchTargetVersionKind,
  withMockDefaultPart,
  formatMockVersionTargetLabel,
  mockTargetLaunchModeRefusal,
  nextMockLaunchTargetId,
  readMockLaunchTargets,
  sortMockLaunchTargets,
  writeMockLaunchTargets,
} from "./launchTargets";
import { addMockGamePart, addMockPart, mockInstalledPartName, mockPartNameProblem, mockPartPlan, nameMockUpdatedTarget, settleMockVersion } from "./gameParts";
import { mockRpgmSaves } from "./rpgm";
import { MockRpgmPlugins } from "./rpgmPlugins";
import { MockWebMedia } from "./webMedia";
import { MockGameMods } from "./gameMods";
import { respondMockRecipes } from "./recipes";
import { applyMockSeriesFields, respondMockSeries } from "./series";
import { MockF95Account } from "./f95Account";
import { MockDlsiteAccount, mockDlsiteAccount } from "./dlsiteAccount";
import {
  mockDlsiteAccessError,
  mockGetDownloadPolicy,
  mockGetGameDownloadPolicy,
  mockRankSites,
  mockResetDownloadPolicy,
  mockSetDownloadPolicy,
  mockSetGameDownloadPolicy,
} from "./downloadPolicy";
import {
  mockGetGameFieldExplanations,
  mockGetGameSourceSummary,
  mockGetGameSources,
  mockResetGameFields,
  mockSetGamePrimarySource,
  mockAttachGameSource,
  mockGetGameSourceListings,
  mockSetGameSourceIgnored,
  mockSetGameSourceListing,
} from "./sources";
import {
  mockCopyGameFieldValue,
  mockGetMetadataFieldOrders,
  mockPreviewMetadataFieldOrder,
  mockResetMetadataFieldOrders,
  mockSetGameFieldChoice,
  mockSetMetadataFieldOrder,
  mockSetMetadataFieldOrders,
  mockUndoMetadataFieldOrder,
  undoMockFields,
} from "./fieldPreferences";
import {
  applyMockTracking,
  mockGetGameTracking,
  mockGetTrackingPolicy,
  mockResetTrackingPolicy,
  mockSetGameTrackingPolicy,
  mockSetTrackingPolicy,
  readMockTrackingPolicy,
} from "./tracking";
import {
  mockGetGameTagSources,
  mockResetGameTagPolicy,
  mockRestoreGameTag,
  mockSetGameTagPolicy,
  mockUndoGameTagChange,
  recordMockTagEdit,
} from "./tagPolicy";
import { mockGameGallery, mockGetGameCoverCandidates, mockSetGameGalleryChoice, mockUndoGameGalleryChoice } from "./artwork";
import { MockStorage } from "./storage";
import { mockOwnEntries, respondMockOwnScreenshots } from "./ownScreenshots";
import { MOCK_COVER, installMockNativeDrop, mockCoverFileProblem, respondMockNativeDrop, saveMockDraftCover } from "./nativeDrop";
import { MockUnityDecensor } from "./unityDecensor";
import { mockAppVersion, mockCheckAppUpdates } from "./appRelease";
import {
  mockCancelAppUpdate,
  mockGetAppUpdateStatus,
  mockOpenAppUpdateInstaller,
  mockRecheckAppUpdateInstall,
  mockRestartAppForUpdate,
  mockRevealAppUpdateFile,
  mockStartAppUpdate,
} from "./appUpdate";
import { mockEasyrpgStatus, respondMockEasyrpg } from "./easyrpg";
import { respondMockRunnerOptions } from "./runnerOptions";
import { mockInstallsRun, respondMockRuntimeInstall } from "./runtimeInstalls";
import { looksLikeRm2kTarget, normalizeEasyrpgMode } from "../../utils/easyrpg.ts";
import { colorKey } from "../../utils/colorKey.ts";
import { applyMockLaunchCommandFields, applyMockLaunchCommandSettings, mockAfterCommandFails, mockLaunchCommandRefusal, respondMockLaunchCommands } from "./launchCommands";
import { CLOSE_BEHAVIORS, DEFAULT_MOCK_SETTINGS, isActionableVersion, isMockOnboardingStep, isSaveBackupKeep, mockOnboardingStep, normalizeMockFilterPresets, normalizeMockSettings, readMockOnboarding, readMockSettings, writeMockOnboarding, writeMockSettings } from "./settings";

// Add game checks: "wlib-mock-add-game" = "no-store-links": the catalog entry of an
// F95 thread has no store links (an F95-only add); "not-in-catalog": the lookup finds no
// catalog entry; "slow-lookup": the lookup answers after 3 s; "throw": add_game,
// lookup_lc_partner, browse_file and inspect_game_path fail with an exception, as a
// broken bridge call does.
const mockAddGameCase = (): string => {
  try {
    return localStorage.getItem("wlib-mock-add-game") || "";
  } catch {
    return "";
  }
};
const ADD_GAME_THROWING = new Set(["add_game", "lookup_lc_partner", "browse_file", "inspect_game_path"]);

// The catalog answer for an Add game thread lookup.
const mockLcPartnerLookup = (url: string): Record<string, unknown> => {
  if (/^https?:\/\/(?:www\.)?f95zone\.to\/threads\/(?:[^/]+\.)?\d+(?:\/|$)/i.test(url)) {
    return {
      catalog_entry: {
        title: "Ambrosia",
        developer: "Shimobashira Workshop / Kagura Games",
        version: "v1.07",
        coverImage: "https://attachments.f95zone.to/2023/01/ambrosia-cover.jpg",
        tags: "2d game, adventure, fantasy, rpg",
        rating: 4.5,
        engine: "RPGM",
        thread_completed: true,
        thread_onhold: false,
        thread_abandoned: false,
        thread_states_seen_at: "2026-11-01T12:00:00Z",
        links: mockAddGameCase() === "no-store-links" ? [] : [
          {
            source: "dlsite",
            id: "RJ256962",
            url: "https://www.dlsite.com/maniax/work/=/product_id/RJ256962.html",
          },
        ],
      },
    };
  }
  return {};
};

// Browser preview: gamescope reads as missing unless this key is "installed".
// "wlib-mock-umu" = "ready": umu-launcher is installed and the Steam Linux Runtime is prepared.
/** `wlib-mock-login-entry` holds the fields of a LoginEntryState that differ from "off". */
const mockLoginEntry = (): LoginEntryState => {
  const tray = readMockSettings().tray_available !== false;
  return {
    enabled: false,
    reason: tray ? "" : "tray",
    other_copy: false,
    ...JSON.parse(localStorage.getItem("wlib-mock-login-entry") || "{}") as Partial<LoginEntryState>,
    tray_available: tray,
  };
};

/** `wlib-mock-translation-file` holds the tried file and the `code` of its language; without it wLib uses its own texts. */
const mockTranslationFile = (): (TranslationFile & { code?: string }) | null => JSON.parse(localStorage.getItem("wlib-mock-translation-file") || "null") as (TranslationFile & { code?: string }) | null;
const mockPageLanguage = (): PageLanguage => {
  const file = mockTranslationFile();
  if (file?.in_use) return { language: file.code ?? "en", from_file: true };
  return { language: readMockSettings().language || "en", from_file: false };
};

const mockUmuReady = (): boolean => {
  try {
    return localStorage.getItem("wlib-mock-umu") === "ready";
  } catch {
    return false;
  }
};
// "wlib-mock-wine" = "missing": no system Wine, so the default runner is UMU-Proton.
const mockSystemWine = (): boolean => {
  try {
    return localStorage.getItem("wlib-mock-wine") !== "missing";
  } catch {
    return true;
  }
};

/** UI checks set "wlib-mock-performance-tools" to the installed tools, such as "gamemode mangohud". */
const mockPerformanceTool = (tool: "gamemode" | "mangohud"): boolean => {
  try {
    return (localStorage.getItem("wlib-mock-performance-tools") || "").split(" ").includes(tool);
  } catch {
    return false;
  }
};

const mockGamescopeInstalled = (): boolean => {
  try {
    return localStorage.getItem("wlib-mock-gamescope") === "installed";
  } catch {
    return false;
  }
};

interface MockToolRun {
  action: string;
  done: number;
  total: number;
  current: string;
  cancel: boolean;
}


function mockInstallDestination(options: Record<string, unknown>) {
  const settings = readMockSettings();
  const pattern = settings.library_folder_pattern || DEFAULT_MOCK_SETTINGS.library_folder_pattern;
  const segments = pattern.split(/[/\\]+/).map((part) => {
    for (const key of ["creator", "title", "version", "engine"]) {
      const value = String(options[key] || "").trim() || (key === "version" ? String(options.part_name || "").trim() : "");
      part = part.split(`{${key}}`).join(value);
    }
    return part.replace(/\{[^{}]*\}/g, "").replace(/[<>:"|?*\x00-\x1f]/g, "_").trim();
  }).filter(Boolean);
  const folder = String(options.library_folder || settings.library_folder);
  let destination = folder && String(options.title || "").trim()
    ? `${folder.replace(/[/\\]+$/, "")}/${(segments.length ? segments : [String(options.title || "game")]).join("/")}` : "";
  if ((options.mode === "version" || options.mode === "part") && destination) {
    const game = readMockGames().find(item => item.id === options.game_id);
    const parent = (path: string) => path.split(/[/\\]/).slice(0, -1).join("/");
    const roots = new Set([parent(game?.exe_path || ""), ...readMockLaunchTargets()
      .filter(item => item.game_id === options.game_id && item.version_kind)
      .map(item => item.install_root || parent(item.exe_path))]);
    if (roots.has(destination)) {
      const name = String((options.mode === "part" ? options.part_name : options.version_name) || "").replace(/[<>:"/\\|?*]/g, "_").replace(/_+/g, "_").trim();
      const base = destination + " (" + (name || "version") + ")";
      destination = base;
      for (let n = 2; roots.has(destination); n++) destination = base + " " + n;
    }
  }
  return { destination, pattern };
}

// The backend hands out local addresses for LC screenshots (the wLib window
// never loads lewdcorner.com); the mock uses the same form with a fake key.
const mockBasename = (path: string): string => path.split(/[\\/]/).pop() ?? "";

/** Mock rule: a saved path is found unless it names "missing"; with no path,
 * auto-detection finds Locale Emulator only when `wlib-mock-locale-emulator`
 * is "installed". */
const mockLocaleEmulatorStatus = (saved: string): LocaleEmulatorStatus => {
  const path = saved.trim();
  if (path) {
    return path.toLowerCase().includes("missing")
      ? { status: "missing", path, reason: `Locale Emulator was not found at ${path}.` }
      : { status: "ready", path, reason: "" };
  }
  if (localStorage.getItem("wlib-mock-locale-emulator") === "installed") {
    return { status: "ready", path: "C:\\Program Files\\Locale Emulator\\LEProc.exe", reason: "" };
  }
  return { status: "missing", path: "", reason: "Locale Emulator is not installed, or LEProc.exe could not be found." };
};

// The "wlib-mock-thread-sections" thread: full, compressed, two episodes, a 4K
// edition, an "Old versions" line with two builds and three extras.
const MOCK_EXTRA_LABELS: Array<[string, string]> = [["walkthrough", "Walkthrough mod"], ["save", "Save file"], ["ost", "OST"]];
// With "wlib-mock-thread-sections" = "parts" the thread has three seasons, each
// with a full and a compressed build; Season 3 is the current part.
function mockPartBuilds(prefix: string): UpdateBuild[] {
  return [3, 2, 1].flatMap(number => {
    const part = `Season ${number}`;
    const current = number === 3;
    const mirrors = (id: string): UpdateBuild["mirrors"] =>
      [{link_id:`${prefix}-s${number}-${id}`, host:"pixeldrain", label:"Pixeldrain", part:"", split:false, in_app:true}];
    return [
      {label:"Win/Linux", section:part, platform:"windows/linux", kind:current ? "full" : "episode", part, part_current:current, mirrors:mirrors("full")},
      {label:"Compressed", section:"Compressed", platform:"windows/linux", kind:"compressed", part, part_current:current, mirrors:mirrors("small")},
    ];
  });
}
function mockSectionBuilds(prefix: string): UpdateBuild[] {
  const mirror = (id: string, host: string, label: string, inApp: boolean) =>
    ({link_id:`${prefix}-${id}-${host}`, host, label, part:"", split:false, in_app:inApp});
  const build = (label: string, section: string, platform: string, kind: string, mirrors: UpdateBuild["mirrors"], part = ""): UpdateBuild =>
    ({label, section, platform, kind, part, part_current:false, mirrors});
  return [
    build("Win/Linux", "", "windows/linux", "full", [mirror("full", "pixeldrain", "Pixeldrain", true), mirror("full", "gofile", "Gofile", false)]),
    build("Compressed", "Compressed", "unknown", "compressed", [mirror("compressed", "pixeldrain", "Pixeldrain", true)]),
    build("Win", "Episode 1", "windows", "episode", [mirror("ep1", "mega", "MEGA", true)], "Episode 1"),
    build("Win", "Episode 2", "windows", "episode", [mirror("ep2", "mega", "MEGA", true)], "Episode 2"),
    build("4K Edition", "4K Edition", "unknown", "edition", [mirror("4k", "pixeldrain", "Pixeldrain", true)]),
    build("v0.5", "Old versions", "unknown", "old", [mirror("old05", "mega", "MEGA", true)]),
    build("v0.4", "Old versions", "unknown", "old", [mirror("old04", "mega", "MEGA", true)]),
    build("Walkthrough mod", "", "unknown", "extra", [mirror("extra-walkthrough", "pixeldrain", "Pixeldrain", true)]),
    build("Save file", "", "unknown", "extra", [mirror("extra-save", "mega", "MEGA", true)]),
    build("OST", "", "unknown", "extra", [mirror("extra-ost", "gofile", "Gofile", false)]),
  ];
}

function mockScreenshotUrls(url: string): { thumb: string; full: string } {
  if (/^https:\/\/(?:[^/]+\.)?lewdcorner\.com\//.test(url)) {
    let hash = 0;
    for (const char of url) hash = (Math.imul(hash, 31) + char.charCodeAt(0)) >>> 0;
    const local = `http://127.0.0.1:8183/lc-images/${hash.toString(16).padStart(8, "0").repeat(4)}`;
    return { thumb: local, full: local };
  }
  return { thumb: url.replace("attachments.f95zone.to", "preview.f95zone.to"), full: url.replace("preview.f95zone.to", "attachments.f95zone.to") };
}

/**
 * Optional catalog data as the backend reports it. `wlib-mock-catalog-optional`
 * = "missing" keeps the switch on with no package, "stale" binds it to another
 * catalog build, "error" adds a failed check.
 */
function mockCatalogOptional(installed: boolean) {
  const enabled = readMockSettings().catalog_optional_data;
  const mode = localStorage.getItem("wlib-mock-catalog-optional") ?? "";
  const packages: Record<string, { size: number; rows: number; active: boolean; installed_at: string }> =
    enabled && installed && mode !== "missing"
      ? {
        gallery: {
          size: 3_407_872,
          rows: 4120,
          active: mode !== "stale",
          installed_at: "2026-10-27T08:13:00Z",
        },
      }
      : {};
  return {
    enabled,
    packages,
    last_check: enabled && installed ? "2026-10-27T08:13:00Z" : null,
    last_error: enabled && mode === "error" ? "The optional catalog data failed its checksum" : null,
  };
}

const MOCK_EXPLICIT_NETWORK_METHODS = new Set([
  "check_all_updates",
  "check_catalog_now",
  "check_game_for_updates",
  "check_lc_plus",
  "find_rpdl_torrents",
  "get_game_changelog",
  "get_rpdl_magnet",
  "get_update_download_links",
  "lookup_thread_details",
  "resume_all_downloads",
  "resume_download",
  "retry_download",
  "save_rpdl_torrent",
  "send_rpdl_torrent_to_watch_folder",
  "start_dlsite_purchase_read",
  "start_download_now",
  "start_f95_account_read",
  "start_mod_download",
  "start_rpdl_download",
  "start_update_download",
]);

// UI checks start mock desktop drops with window.__wlibMockNativeDrop().
installMockNativeDrop();

/** A new game keeps only a web link, as add_game() does. */
const mockNewCoverLink = (value: unknown): string => {
  const cover = readCoverText(String(value || ""), false);
  return cover.kind === "link" ? cover.link : "";
};

export class MockBackend {
  // Successful adds by request ID, as `add_game` keeps them (a repeated submit adds nothing).
  _mockAddRequests = new Map<string, Record<string, unknown>>();
  _mockRunningGames = new Set<number>();
  _mockCompanionRuns = new Set<string>();
  _mockCompanionWine = new Set<number>();
  _mockPendingMetadata = new Set<number>();
  _mockChangelogFailures = new Set<string>();
  _mockUpdateStatus: UpdateStatusResponse | null = null;
  _mockUrmInstalled = new Set<number>();
  _mockToolRuns = new Map<number, MockToolRun>();
  // Slow enough for the 500 ms status poll to see progress in the browser preview.
  _mockToolStepMs = 350;
  _mockRenpyConsole = new Map<number, RenpyConsoleState>();
  _mockRpgmDecrypted = new Set<number>();
  _mockRpgmPlugins = new MockRpgmPlugins();
  _mockRpgmUseDecrypted = new Set<number>();
  _mockRgssExtracted = new Set<number>();
  _mockRgssUseExtracted = new Set<number>();
  _mockBepinex = new Map<number, BepInExInstalled>();
  _mockBepinexBackup = new Map<number, BepInExInstalled | null>();
  _mockDecensor = new MockUnityDecensor();
  _mockArchiveStatus: ArchiveInstallStatus = { running: false, stage: "", done: 0, total: 0 };
  _mockGameFiles = new MockGameFiles((id) => this._mockRunningGames.has(id));
  _mockWebMedia = new MockWebMedia();
  _mockGameMods = new MockGameMods();
  _mockDiscover = new MockDiscover();
  _mockF95Account = new MockF95Account();
  _mockDlsiteAccount = new MockDlsiteAccount();
  _mockStorage = new MockStorage(() => this._mockRunningGames.size > 0, {
    on: () => readMockSettings().catalog_optional_data,
    turnOff: () => writeMockSettings({ ...readMockSettings(), catalog_optional_data: false }),
  }, readMockLaunchTargets);
  _mockWebPlayerExports = new Map<number, number>();
  _mockDownloads = new MockDownloads(() => this._mockRunningGames.size > 0, () => {
    const settings = readMockSettings();
    return {
      download_limit_kib: settings.download_limit_kib,
      download_max_active: settings.download_max_active,
      download_pause_while_playing: settings.download_pause_while_playing,
      download_pause_on_battery: settings.download_pause_on_battery,
    };
  });

  _mockToolEngine(gameId: number): GameToolEngine {
    const game = readMockGames().find((item) => item.id === gameId);
    const engine = game?.engine ?? "";
    if (/ren.?py/i.test(engine)) return "renpy";
    if (/rgss|xp|vx/i.test(engine) || /rgss|vx.?ace/i.test(game?.exe_path ?? "")) return "rgss";
    if (/rpg/i.test(engine)) return "rpgm";
    if (/unity/i.test(engine)) return "unity";
    return "";
  }

  // Mirrors the desktop rules: a known game of the right engine, not running, one run at a time.
  _mockToolGuard(gameId: number, engine: GameToolEngine): string {
    if (!readMockGames().some((game) => game.id === gameId)) return "Game not found";
    if (this._mockToolEngine(gameId) !== engine) {
      const label = { renpy: "Ren'Py", rpgm: "RPG Maker MV/MZ", rgss: "RPG Maker XP/VX/VX Ace", unity: "Unity" }[engine as "renpy" | "rpgm" | "rgss" | "unity"] ?? engine;
      return `This game is not a ${label} game`;
    }
    if (this._mockRunningGames.has(gameId)) return "Close the game before using its tools";
    if (this._mockToolRuns.has(gameId)) return "A tool is already running for this game";
    return "";
  }

  // Advances one file per tick so polling sees `done` grow, like the desktop run.
  async _runMockTool(gameId: number, action: string, total: number): Promise<{ done: number; cancelled: boolean }> {
    const run: MockToolRun = { action, done: 0, total, current: "", cancel: false };
    this._mockToolRuns.set(gameId, run);
    try {
      while (run.done < run.total && !run.cancel) {
        run.current = `file_${run.done + 1}.png`;
        await new Promise((resolve) => setTimeout(resolve, this._mockToolStepMs));
        if (run.cancel) break;
        run.done += 1;
      }
      return { done: run.done, cancelled: run.cancel };
    } finally {
      this._mockToolRuns.delete(gameId);
    }
  }

  _mockGameTools(gameId: number): GameToolsResponse {
    const engine = this._mockToolEngine(gameId);
    if (engine === "renpy") {
      return {
        success: true,
        mock: true,
        engine,
        renpy: {
          console: this._mockRenpyConsole.get(gameId) ?? "off",
          archives: [
            { name: "images.rpa", size: 52428800, format: "RPA-3.0" },
            { name: "scripts.rpa", size: 1048576, format: "RPA-3.0" },
          ],
          urm: {
            success: true,
            renpy: true,
            installed: this._mockUrmInstalled.has(gameId),
            source_configured: /\.rpa$/i.test(readMockSettings().urm_rpa_path),
          },
        },
      };
    }
    if (engine === "rpgm") {
      const decrypted = this._mockRpgmDecrypted.has(gameId);
      return {
        success: true,
        mock: true,
        engine,
        rpgm: {
          encrypted: 12,
          images: 8,
          audio: 4,
          missing: decrypted ? 0 : 12,
          key_source: "system",
          use_decrypted: this._mockRpgmUseDecrypted.has(gameId),
          backup: this._mockRpgmUseDecrypted.has(gameId),
        },
      };
    }
    if (engine === "rgss") {
      const extracted = this._mockRgssExtracted.has(gameId);
      const useExtracted = this._mockRgssUseExtracted.has(gameId);
      return {
        success: true,
        mock: true,
        engine,
        rgss: {
          archives: [
            { name: "Game.rgss3a", size: 84934656, format: "RGSSAD v3", supported: true, entries: 120 },
          ],
          missing: extracted ? 0 : 120,
          differs: extracted ? 2 : 0,
          use_extracted: useExtracted,
          backup: useExtracted,
        },
      };
    }
    if (engine === "unity") return { success: true, mock: true, engine, unity: {
      platform: "windows", build: { platform: "windows", data_folder: "Game_Data", backend: this._mockDecensor.backend(), arch: "x64", version: "2022.3.21" },
      installed: this._mockBepinex.get(gameId) ?? null, unity_libs: this._mockBepinex.has(gameId), has_backup: this._mockBepinexBackup.has(gameId),
    }};
    return { success: true, mock: true, engine: "" };
  }

  async _mockGameToolAction(method: string, args: unknown[]): Promise<unknown> {
    const gameId = Number(args[0]);
    const fail = (error: string) => ({ success: false, mock: true, error });
    switch (method) {
      case "set_renpy_console": {
        const error = this._mockToolGuard(gameId, "renpy");
        if (error) return fail(error);
        const state: RenpyConsoleState = args[1] ? (args[2] ? "developer" : "on") : "off";
        this._mockRenpyConsole.set(gameId, state);
        return { success: true, mock: true, state };
      }
      case "extract_renpy_archives": {
        const error = this._mockToolGuard(gameId, "renpy");
        if (error) return fail(error);
        const options = (args[1] ?? {}) as Partial<RenpyExtractOptions>;
        if (options.mode !== "in_place" && !(options.output && options.output.startsWith("/"))) {
          return fail("Choose an output folder");
        }
        const run = await this._runMockTool(gameId, "extract", 8);
        return {
          success: true,
          mock: true,
          files: run.done,
          bytes: run.done * 1048576,
          skipped: 0,
          skipped_scripts: 0,
          skipped_existing: 0,
          unsupported: [],
          cancelled: run.cancelled,
          message: `Extracted ${run.done} files${run.cancelled ? "; cancelled" : ""}`,
        };
      }
      case "decrypt_rpgm_assets": {
        const error = this._mockToolGuard(gameId, "rpgm");
        if (error) return fail(error);
        const run = await this._runMockTool(gameId, "decrypt", 12);
        if (run.done === 12) this._mockRpgmDecrypted.add(gameId);
        return {
          success: true,
          mock: true,
          decrypted: run.done,
          already: 0,
          skipped: 0,
          key_source: "system",
          cancelled: run.cancelled,
          message: `Decrypted ${run.done} files${run.cancelled ? "; cancelled" : ""}`,
        };
      }
      case "set_rpgm_use_decrypted": {
        const error = this._mockToolGuard(gameId, "rpgm");
        if (error) return fail(error);
        const enabled = args[1] === true;
        if (enabled && !this._mockRpgmDecrypted.has(gameId)) {
          return fail("12 encrypted assets still need decrypting first");
        }
        if (enabled) this._mockRpgmUseDecrypted.add(gameId);
        else this._mockRpgmUseDecrypted.delete(gameId);
        return { success: true, mock: true, use_decrypted: enabled };
      }
      case "extract_rgss_archives": {
        const error = this._mockToolGuard(gameId, "rgss");
        if (error) return fail(error);
        const options = (args[1] ?? {}) as Partial<RgssExtractOptions>;
        if (options.mode !== "in_place" && !(options.output && options.output.startsWith("/"))) {
          return fail("Choose an output folder");
        }
        const run = await this._runMockTool(gameId, "extract", 8);
        if (options.mode === "in_place" && run.done === 8) {
          this._mockRgssExtracted.add(gameId);
        }
        return {
          success: true,
          mock: true,
          files: run.done,
          bytes: run.done * 1048576,
          skipped: 0,
          skipped_existing: 0,
          skipped_unsafe: 0,
          skipped_invalid: 0,
          failed: 0,
          unsupported: [],
          cancelled: run.cancelled,
          message: `Extracted ${run.done} files${run.cancelled ? "; cancelled" : ""}`,
        };
      }
      case "set_rgss_use_extracted": {
        const error = this._mockToolGuard(gameId, "rgss");
        if (error) return fail(error);
        if (typeof args[1] !== "boolean") return fail("Enabled must be a boolean");
        const enabled = args[1];
        if (enabled && !this._mockRgssExtracted.has(gameId)) {
          return fail("120 files still need extracting first");
        }
        if (enabled) this._mockRgssUseExtracted.add(gameId);
        else this._mockRgssUseExtracted.delete(gameId);
        return { success: true, mock: true, use_extracted: enabled };
      }
      default:
        return fail(`Unknown tool action '${method}'`);
    }
  }

  /** Adds `changed_game_ids` to library-change answers, as the backend does. */
  withChangedGameIds(method: string, args: unknown[], result: unknown): unknown {
    return withMockChangedGameIds(method, args, result);
  }

  // Fallback mocks
  respond(method: string, args: unknown[]): unknown {
    if (method === "add_game") return this._mockAddGameOnce(args);
    if (method === "check_game_for_updates") {
      const result = this._respond(method, args);
      if (isRecord(result)) recordMockUpdateChecks([{ ...result, id: Number(args[0]) }]);
      return result;
    }
    return this._respond(method, args);
  }

  // The request ID and chosen-identity checks of `add_game` (docs/backend.md "Add game submit").
  _mockAddGameOnce(args: unknown[]): unknown {
    const requestId = typeof args[30] === "string" ? args[30] : "";
    const done = requestId ? this._mockAddRequests.get(requestId) : undefined;
    if (done && readMockGames().some((game) => game.id === done.id)) return { ...done, repeated: true };
    const entered = Array.isArray(args[31]) ? args[31].filter((key): key is string => typeof key === "string") : [];
    const off = readMockSettings().effective_sources_off;
    const site = entered.map((key) => key.split(":")[0] ?? "").find((item) => off.includes(item));
    if (site) {
      return { success: false, error_code: "site_off", site, error: `${site} is turned off in Settings. Remove its link to add the game.` };
    }
    const result = this._respond("add_game", args) as Record<string, unknown>;
    if (result?.success && typeof result.id === "number" && args[32]) {
      const warning = saveMockDraftCover(args[32], result.id, !!result.attached);
      if (warning) result.cover_error = warning;
    }
    if (requestId && result?.success === true && typeof result.id === "number") this._mockAddRequests.set(requestId, result);
    return result;
  }

  _respond(method: string, args: unknown[]): unknown {
    const unavailable: ApiErrorResult = {
      success: false,
      mock: true,
      error: `Backend method '${method}' is unavailable outside PyWebView`,
    };

    if (ADD_GAME_THROWING.has(method) && mockAddGameCase() === "throw") {
      throw new Error(`Mock failure: ${method}`);
    }

    // Explicit network actions under Local only wait for one-time approval,
    // which `api.ts` sends as the last argument (as the backend does).
    if (MOCK_EXPLICIT_NETWORK_METHODS.has(method) && readMockSettings().local_only && args[args.length - 1] !== true) {
      return {
        success: false,
        mock: true,
        error: "Local only is enabled. Confirm this one-time action to use the network without turning off Local only.",
        error_code: "local_only_confirm",
      };
    }

    const ownAnswer = respondMockOwnScreenshots(method, args, (id) => this._respond("get_game_screenshots", [id]) as GameScreenshotsResponse);
    if (ownAnswer !== undefined) return ownAnswer;
    const dropAnswer = respondMockNativeDrop(method, args, (id) => this._respond("get_game_screenshots", [id]) as GameScreenshotsResponse);
    if (dropAnswer !== undefined) return dropAnswer;

    switch (method) {
      case "plan_game_uninstall":
      case "uninstall_games":
      case "plan_game_move":
      case "start_game_move":
      case "plan_import_copy":
      case "start_game_copy":
      case "get_move_status":
      case "cancel_game_move":
        return this._mockGameFiles.respond(method, args);
      case "get_discover_searches":
      case "save_discover_search":
      case "rename_discover_search":
      case "delete_discover_search":
      case "restore_discover_search":
      case "set_default_discover_search":
        return mockDiscoverSearches(method, args);
      case "get_play_stats":
      case "forget_removed_game":
      case "forget_removed_games":
        return mockPlayStats(method, args);
      case "get_discover_status":
      case "get_discover_filters":
      case "search_discover":
      case "get_discover_game":
      case "get_discover_screenshots":
      case "get_discover_hidden":
      case "hide_in_discover":
      case "unhide_in_discover":
      case "restore_discover_hidden":
      case "search_discover_developers":
      case "get_discover_taste":
      case "set_discover_taste":
      case "reset_discover_taste":
      case "restore_discover_taste":
      case "mark_discover_seen":
      case "restore_discover_seen":
      case "add_discover_game":
      case "discard_discover_game":
      case "match_game_names":
      case "get_add_game_values":
      case "lookup_add_game_input":
      case "match_library_games":
      case "apply_game_match":
      case "unlink_game_thread":
      case "undo_game_match":
      case "get_match_review":
      case "reject_match_suggestion":
      case "approve_match_review":
      case "undo_match_review":
      case "set_game_match_excluded":
      case "clear_game_match_rejections":
        return this._mockDiscover.respond(method, args, {
          addGame: (title, f95Url, lcUrl, version, links) => {
            const added = new Array<unknown>(26).fill("");
            added[0] = title;
            added[2] = f95Url;
            added[3] = version;
            added[14] = "auto";
            added[16] = links;
            added[17] = lcUrl;
            added[20] = null;
            added[22] = null;
            added[23] = null;
            return this.respond("add_game", added) as { success?: boolean; id?: number; attached?: boolean; error?: string };
          },
          deleteGame: (id) => {
            void this.respond("delete_game", [id]);
          },
          catalogEnabled: readMockSettings().catalog_enabled,
        });
      case "get_easyrpg_status":
      case "install_easyrpg":
      case "get_easyrpg_install_status":
        return respondMockEasyrpg(method);
      case "get_rpgmaker_runner_options":
      case "get_nwjs_versions":
      case "get_nwjs_downloads":
      case "download_nwjs_version":
      case "get_nwjs_download_status":
      case "cancel_nwjs_download":
      case "remove_nwjs_version":
        return respondMockRunnerOptions(method, args);
      case "allow_launch_commands":
      case "clear_launch_commands":
        return respondMockLaunchCommands(method, args);
      case "get_series_names":
      case "rename_series":
      case "set_games_series":
        return respondMockSeries(method, args);
      case "list_recipes":
      case "browse_recipe_file":
      case "import_recipe_file":
      case "export_recipe_file":
      case "delete_recipe":
        return respondMockRecipes(method, args);
      case "get_game_mods":
      case "mark_game_mods_seen":
      case "get_game_mod_status":
      case "cancel_game_mod_job":
      case "inspect_mod_source":
      case "get_mod_preview":
      case "discard_mod_source":
      case "add_game_mod":
      case "set_game_mod_enabled":
      case "set_game_mod_order":
      case "update_game_mod":
      case "remove_game_mod":
      case "restore_mods_after_update":
      case "take_mod_notices":
      case "make_recipe_from_mods":
      case "check_recipe":
      case "apply_recipe":
      case "get_recipe_apply_status":
        return this._mockGameMods.respond(method, args, {
          game: (id) => readMockGames().find((game) => game.id === id),
          isRunning: (id) => this._mockRunningGames.has(id),
        });
      case "start_web_media_conversion":
      case "cancel_web_media_conversion":
      case "get_web_media_conversion_status":
      case "set_web_media_play_anyway":
        return this._mockWebMedia.respond(method, args, (id) => this._mockRunningGames.has(id));
      case "start_f95_account_read":
      case "get_f95_account_read_status":
      case "cancel_f95_account_read":
      case "import_f95_account_lists":
        return this._mockF95Account.respond(method, args);
      case "connect_dlsite_account":
      case "disconnect_dlsite_account":
      case "start_dlsite_purchase_read":
      case "get_dlsite_purchase_read_status":
      case "cancel_dlsite_purchase_read":
      case "import_dlsite_purchases":
        return this._mockDlsiteAccount.respond(method, args);
      case "list_companion_tools":
        return { success: true, tools: readMockCompanions().tools };
      case "save_companion_tool": {
        const store = readMockCompanions();
        const input = args[0] as CompanionToolInput;
        const name = input.name.trim();
        if (!name) return { success: false, error: "Name must not be empty" };
        if (store.tools.some(tool => tool.id !== input.id && tool.name.toLowerCase() === name.toLowerCase())) return { success: false, error: "Name is already used by another tool" };
        if (!["wine", "native", "command"].includes(input.kind)) return { success: false, error: "Kind must be Wine, Native or Command" };
        if (input.kind === "command" && !input.arguments.trim()) return { success: false, error: "Command line must not be empty" };
        if (input.kind !== "command" && !input.path.trim()) return { success: false, error: "Path must point to an existing file" };
        if (input.kind === "wine" && !/\.(exe|bat)$/i.test(input.path)) return { success: false, error: "Path: Wine tools need a .exe or .bat file" };
        const tool: CompanionTool = { ...input, id: input.id ?? Math.max(0, ...store.tools.map(tool => tool.id)) + 1, name, path: input.kind === "command" ? "" : input.path };
        if (input.id && !store.tools.some(tool => tool.id === input.id)) return { success: false, error: "Tool was not found" };
        store.tools = [...store.tools.filter(entry => entry.id !== tool.id), tool].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id);
        writeMockCompanions(store);
        return { success: true, tool };
      }
      case "delete_companion_tool": {
        const store = readMockCompanions();
        const toolId = Number(args[0]);
        if (!store.tools.some(tool => tool.id === toolId)) return { success: false, error: "Tool was not found" };
        store.tools = store.tools.filter(tool => tool.id !== toolId);
        Object.values(store.overrides).forEach(overrides => { delete overrides[String(toolId)]; });
        writeMockCompanions(store);
        return { success: true };
      }
      case "get_game_companion_tools":
      case "set_game_companion_tool_override":
      case "list_launchable_companion_tools":
      case "launch_companion_tool": {
        const gameId = Number(args[0]);
        const store = readMockCompanions();
        const game = readMockGames().find(game => game.id === gameId);
        if (!game) return { success: false, error: "Game not found" };
        const overrides = store.overrides[String(gameId)] || {};
        const toolId = Number(args[1]);
        const tool = store.tools.find(tool => tool.id === toolId);
        if (method === "set_game_companion_tool_override") {
          if (!tool) return { success: false, error: "Tool was not found" };
          if (args[2] === null) delete overrides[String(toolId)];
          else overrides[String(toolId)] = !!args[2];
          store.overrides[String(gameId)] = overrides;
          writeMockCompanions(store);
          return { success: true };
        }
        const tools = store.tools.map(tool => ({ ...tool, visible: overrides[String(tool.id)] ?? tool.show_on_all_games, overridden: Object.prototype.hasOwnProperty.call(overrides, String(tool.id)) }));
        if (method === "get_game_companion_tools") return { success: true, tools };
        if (localStorage.getItem("wlib-mock-platform") !== "linux") return { success: false, error: "Custom tools are only available on Linux" };
        const supported = tools.filter(tool => tool.visible && this._mockRunningGames.has(gameId) && (tool.kind !== "wine" || this._mockCompanionWine.has(gameId)));
        if (method === "list_launchable_companion_tools") return { success: true, tools: supported };
        const name = tool?.name || `Tool ${toolId}`;
        if (!supported.some(tool => tool.id === toolId)) return { success: false, error: `${name}: tool is unavailable for this game run` };
        const key = `${gameId}:${toolId}`;
        if (this._mockCompanionRuns.has(key)) return { success: false, code: "tool_running", error: `${name} is already open for this game` };
        this._mockCompanionRuns.add(key);
        return { success: true };
      }

      case "choose_game_cover":
      case "set_game_cover_file":
      case "clear_game_cover": {
        const games = readMockGames();
        const game = games.find((entry) => entry.id === Number(args[0]));
        if (!game) return { success: false, error: "Game not found", error_code: "game_not_found" };
        if (method === "choose_game_cover") {
          const mockChosen = localStorage.getItem("wlib-mock-choose-cover") || "";
          if (!mockChosen) return { success: true, mock: true, cancelled: true };
          game.cover_local = "mock-local-cover.png";
          game.cover_local_url = mockChosen;
          delete game.cover_card_still_url;
          delete game.cover_card_anim_url;
          delete game.cover_animated;
          localStorage.setItem("wlib-mock-games", JSON.stringify(games));
          return { success: true, mock: true, game };
        }
        if (method === "set_game_cover_file") {
          const source = String(args[1] || "").trim();
          if (!source) return { success: false, error: "Choose an image file." };
          // UI checks pass a data: or web address to see the picture itself.
          const shown = /^(?:data|https?):/.test(source);
          const problem = shown ? "" : mockCoverFileProblem(source);
          if (problem) return { success: false, error: problem, error_code: "invalid_cover_file" };
          game.cover_local = "mock-local-cover.png";
          game.cover_local_url = shown ? source : MOCK_COVER;
          delete game.cover_card_still_url;
          delete game.cover_card_anim_url;
          delete game.cover_animated;
        } else {
          game.cover_local = null;
          delete game.cover_local_url;
          delete game.cover_card_still_url;
          delete game.cover_card_anim_url;
          delete game.cover_animated;
        }
        localStorage.setItem("wlib-mock-games", JSON.stringify(games));
        return { success: true, mock: true, game };
      }
      case "get_cover_cache_status":
        return { success: true, count: Number(sessionStorage.getItem("wlib-mock-cover-count") ?? 25), bytes: Number(sessionStorage.getItem("wlib-mock-cover-bytes") ?? 12582912), running: false };
      case "purge_cover_cache":
        sessionStorage.setItem("wlib-mock-cover-count", "0");
        sessionStorage.setItem("wlib-mock-cover-bytes", "0");
        return { success: true, count: 0, bytes: 0, running: false };
      case "get_game_screenshots": {
        const game = readMockGames().find(item => item.id === args[0]);
        if (!game) return { success: false, error: "Game not found" };
        const off = new Set(readMockSettings().effective_sources_off ?? []);
        const screenshotProviders: Record<string, string> = {
          "f95zone.to": "f95", "lewdcorner.com": "lc", "dlsite.com": "dlsite", "dlsite.jp": "dlsite",
          "vndb.org": "vndb", "ryuugames.com": "ryuugames", "steamstatic.com": "steam",
          "steampowered.com": "steam", "itch.io": "itch", "itch.zone": "itch", "anime-sharing.com": "animesharing",
        };
        const allowed = (url: string) => {
          try {
            const host = new URL(url).hostname.toLowerCase();
            const domain = host.replace(/\.$/, "").split(".").slice(-2).join(".");
            const provider = screenshotProviders[domain];
            if (provider && off.has(provider)) return false;
          } catch {
            return false;
          }
          return true;
        };
        const personalUrls = [...new Set(game.user_screenshots ?? [])].filter(allowed);
        const coreUrls = [...new Set(game.screenshots ?? [])].filter((url) => allowed(url) && !personalUrls.includes(url));
        const screensLocked = isFieldLocked(game.metadata_locked, game.locked_fields, "screenshots");
        // itch.io, Steam and DLsite galleries come from optional catalog data.
        const hasStoreGallery = !screensLocked
          && ["itch", "steam", "dlsite"].some((site) => sourceInUse(game, site, [...off]));
        const optional = mockCatalogOptional(readMockSettings().catalog_enabled);
        return mockGameGallery(
          game,
          mockOwnEntries(game, allowed, mockScreenshotUrls),
          coreUrls.map(mockScreenshotUrls),
          {
            source: "library",
            in_catalog: !!(game.f95_url || game.lc_url),
            optional_gallery: !hasStoreGallery
              ? "none"
              : Object.values(optional.packages).some((item) => item.active) ? "available" : "unavailable",
          },
        );
      }
      case "set_game_gallery_choice":
        return mockSetGameGalleryChoice(Number(args[0]), args[1], (id) => this._respond("get_game_screenshots", [id]) as GameScreenshotsResponse);
      case "undo_game_gallery_choice":
        return mockUndoGameGalleryChoice(args[0], (id) => this._respond("get_game_screenshots", [id]) as GameScreenshotsResponse);
      case "get_game_cover_candidates":
        return mockGetGameCoverCandidates(Number(args[0]));
      case "get_games": {
        // get_all_games() embeds every game's additional targets in the same
        // order as get_launch_targets(); the library launch menu reads them there.
        const targets = readMockLaunchTargets();
        const trackingPolicy = readMockTrackingPolicy();
        return readMockGames().map((game) => {
          const gameTargets = sortMockLaunchTargets(targets.filter((target) => target.game_id === game.id));
          return {
            ...applyMockTracking(game, trackingPolicy),
            launch_targets: gameTargets,
            default_target_version: mockDefaultTargetVersion(game),
            update_trial: buildMockUpdateTrial(mockDefaultTargetVersion(game), game.exe_path || "", gameTargets),
            ...(this._mockPendingMetadata.has(game.id) ? { metadata_pending: true } : {}),
          };
        });
      }
      case "get_games_by_ids": {
        // Same records as get_games, for the asked ids only (design D8).
        const ids = args[0];
        if (!Array.isArray(ids) || !ids.every((id) => Number.isInteger(id) && (id as number) >= 0)) {
          return { success: false, error: "Game ids must be numbers" };
        }
        const unique = [...new Set(ids as number[])];
        if (unique.length > 500) return { success: false, error: "At most 500 games at once" };
        const all = this.respond("get_games", []) as GameRecord[];
        const games = all.filter((game) => unique.includes(game.id));
        return { success: true, games, missing: unique.filter((id) => !games.some((game) => game.id === id)) };
      }
      case "report_first_library_load": {
        return { success: true };
      }
      case "classify_manual_link": {
        return classifyMockManualLink(
          args[0],
          typeof args[1] === "string" ? args[1] : "",
          typeof args[2] === "string" ? args[2] : "",
        );
      }
      case "add_game": {
        const games = readMockGames();
        if (args[28] != null) {
          const problem = validateMockAddMatch(args[28], games);
          if (problem) return problem;
        }
        const chosen = checkMockNewGameCollections(args[33]);
        if (chosen.problem) return chosen.problem;
        const lcInput = normalizeLcThreadUrl(args[17]);
        if (args[17] && !lcInput) {
          return { success: false, error_code: "invalid_lc_url", error: "The URL is not a LewdCorner thread" };
        }
        if (String(args[2] || "").trim() && !f95ThreadId(args[2])) {
          return { success: false, error_code: "invalid_f95_url", error: "The URL is not an F95Zone thread" };
        }
        const pages = parseMockSiteLinks(args[16], String(args[2] || ""), lcInput);
        if (!pages.success) return pages;
        const { links, f95Url, lcUrl } = pages;
        let personalBookmarks: { label: string; url: string }[] = [];
        if (args[27] !== undefined && args[27] !== null) {
          const checkedBookmarks = validatePersonalBookmarksList(args[27]);
          if (!checkedBookmarks.ok) {
            return { success: false, error: checkedBookmarks.error, error_code: "invalid_personal_bookmarks" };
          }
          personalBookmarks = checkedBookmarks.bookmarks;
        }
        if (typeof args[0] !== "string" || !args[0].trim()) {
          return { success: false, error_code: "invalid_title", error: "Game title is required" };
        }
        if (typeof args[1] !== "string") {
          return { success: false, error_code: "invalid_exe_path", error: "Game executable path must be a string" };
        }
        const existingLc = lcUrl ? games.find(game => normalizeLcThreadUrl(game.lc_url) === lcUrl) : undefined;
        if (existingLc) {
          return {
            success: false,
            error_code: "duplicate_url",
            error: "LewdCorner thread is already in your library",
            existing_game_id: existingLc.id,
            existing_title: existingLc.title,
            same_thread: true,
          };
        }
        const matches = games.filter((game) => (game.f95_url && f95ThreadId(game.f95_url) === f95ThreadId(f95Url)) ||
          (game.links || []).some((stored) => !["other", "patreon", "subscribestar", "gumroad"].includes(stored.source) &&
            links.some((link) => link.source === stored.source && link.id === stored.id)));
        if (matches.length) {
          const game = matches[0]!;
          if (matches.length === 1 && f95Url && !game.f95_url) {
            if (personalBookmarks.length) {
              const mergedBookmarks = validatePersonalBookmarksList([
                ...(game.personal_bookmarks || []),
                ...personalBookmarks,
              ]);
              if (!mergedBookmarks.ok) {
                return { success: false, error: mergedBookmarks.error, error_code: "invalid_personal_bookmarks" };
              }
              game.personal_bookmarks = mergedBookmarks.bookmarks;
            }
            game.f95_url = f95Url;
            if (chosen.sent) {
              // Only the collections ticked by hand, as the backend does.
              const newGames = readMockSettings().new_game_collection;
              const own = game.collections ?? [];
              game.collections = [...own, ...chosen.names.filter((name) => name !== newGames && !own.includes(name))];
            }
            if (lcUrl && !game.lc_url) game.lc_url = lcUrl;
            game.links = [...(game.links || []), ...links.filter((link) => !(game.links || []).some((stored) => stored.source === link.source && stored.id === link.id))];
            localStorage.setItem("wlib-mock-games", JSON.stringify(games));
            return { success: true, id: game.id, attached: true };
          }
          return {
            success: false,
            error_code: "duplicate_url",
            error: "A game with this URL is already in your library",
            existing_game_id: game.id,
            existing_title: game.title,
            same_thread: !!f95Url && f95ThreadId(game.f95_url) === f95ThreadId(f95Url),
          };
        }
        const id = games.reduce((max, game) => Math.max(max, game.id), 0) + 1;
        const originalTitle = String(args[25] || "").trim();
        const rawOwnership = args[26];
        let parsedOwnership: "" | "owned" | "wishlist" | "unknown" = "";
        if (rawOwnership !== undefined && rawOwnership !== null && String(rawOwnership).trim() !== "") {
          parsedOwnership = parseOwnership(rawOwnership);
          if (!parsedOwnership) {
            return { success: false, error: "Ownership must be owned, wishlist, or unknown", error_code: "invalid_ownership" };
          }
        }
        const exePath = String(args[1]);
        const game: GameRecord = { id, title: String(args[0]), exe_path: exePath,
          ownership: resolveOwnership(parsedOwnership, exePath),
          publisher: "", release_date: "", translation_status: "", development_status: "", user_screenshots: [],
          personal_bookmarks: personalBookmarks, collections: chosen.names,
          update_checks_off: false, match_excluded: false, match_rejections: [],
          f95_url: f95Url, lc_url: lcUrl,
          lc_mode: lcUrl ? args[18] === "off" ? "off" : "on" : "",
          version: String(args[3] || ""), links,
          cover_image_path: mockNewCoverLink(args[4]), tags: String(args[5] || ""),
          rating: String(args[6] || ""), rating_count: null, developer: String(args[7] || ""),
          engine: String(args[8] || ""),
          run_japanese_locale: !!args[9], run_wayland: !!args[10], auto_inject_ce: !!args[11],
          display_server: "default",
          custom_prefix: String(args[12] || ""), proton_version: String(args[13] || ""),
          launch_mode: args[14] as LaunchMode,
          command_line_args: String(args[15] || ""), date_added: new Date().toISOString(),
          gamemode: "default", mangohud: "default", gamescope: "default", gamescope_resolution: "", gamescope_scaler: "", gamescope_filter: "", gamescope_args: "", html_player: "", sandbox_enabled: readMockSettings().sandbox_new_games, block_network: readMockSettings().block_network_new_games && (readMockSettings().sandbox_new_games || localStorage.getItem("wlib-mock-platform") !== "windows"), play_status: "Not Started", thread_completed: args[20] === true,
          thread_onhold: typeof args[22] === "boolean" ? Number(args[22]) : null,
          thread_abandoned: typeof args[23] === "boolean" ? Number(args[23]) : null,
          // Simulates the catalog's F95 thread details for a thread URL.
          ...(args[2] ? {
            overview: "A preview overview from the thread's first post.\nIt can span lines.",
            original_title: originalTitle || "プレビューのゲーム", aliases: ["Preview Game"],
            language: "English (MTL), Japanese",
            external_links: ["https://www.patreon.com/preview", "https://preview.itch.io/game", "https://discord.gg/preview"],
          } : { overview: "", original_title: originalTitle, aliases: [], language: "", external_links: [] }) };
        localStorage.setItem("wlib-mock-games", JSON.stringify([...games, game]));
        const metadataPending = !!game.f95_url;
        if (metadataPending) {
          // Simulates the backend's background F95 metadata fetch.
          this._mockPendingMetadata.add(id);
          setTimeout(() => {
            this._mockPendingMetadata.delete(id);
            window.dispatchEvent(new Event("wlib-refresh-library"));
          }, 3000);
        }
        // Mirrors the backend: success, id, title and metadata_pending.
        return { success: true, mock: true, id, title: game.title, metadata_pending: metadataPending };
      }
      case "update_game": {
        if (isRecord(args[1]) && "field_undo_token" in args[1]) {
          return undoMockFields(Number(args[0]), args[1].field_undo_token);
        }
        const games = readMockGames();
        const fields = isRecord(args[1]) ? { ...args[1] } : {};
        const current = games.find(game => game.id === Number(args[0]));
        if (current && Array.isArray(fields.links)) {
          const pages = parseMockSiteLinks(fields.links,
            String(fields.f95_url ?? current.f95_url ?? ""),
            String(fields.lc_url ?? current.lc_url ?? ""));
          if (!pages.success) return pages;
          fields.links = pages.links;
          if (pages.f95Url !== (current.f95_url || "")) fields.f95_url = pages.f95Url;
          if (pages.lcUrl !== (current.lc_url || "")) fields.lc_url = pages.lcUrl;
        }
        if (current && "tag_policy" in fields) {
          return { success: false, error_code: "invalid_fields", error: "Use Follow, Copy or Reset to change field preferences." };
        }
        if (current && "tags" in fields && fields.tags_user_edited === true) {
          recordMockTagEdit(current.id, String(current.tags ?? ""), String(fields.tags ?? ""));
        }
        if (current && typeof fields.cover_image_path === "string" && !("thread_details_baseline" in fields)) {
          const cover = readCoverText(fields.cover_image_path, false);
          if (cover.kind === "link") fields.cover_image_path = cover.link;
          else if (cover.kind === "empty") fields.cover_image_path = "";
          else if (fields.cover_image_path !== current.cover_image_path) {
            return { success: false, error_code: "invalid_cover_link", error: "Enter a web link that starts with https:// or http://, or the full path of an image on this computer." };
          }
          // The real list of keys is in core/artwork.py; the mock knows one.
          fields.cover_link_temporary = /[?&]token=/i.test(String(fields.cover_image_path));
        }
        if ("default_launch_mode" in fields) {
          const refusal = mockTargetLaunchModeRefusal(fields.default_launch_mode);
          if (refusal) return refusal;
        }
        if (typeof fields.exe_path === "string" && !fields.exe_path.trim()) fields.default_launch_mode = "";
        const commandError = applyMockLaunchCommandFields(fields);
        if (commandError) return commandError;
        const seriesError = applyMockSeriesFields(games, Number(args[0]), fields);
        if (seriesError) return { success: false, error: seriesError, error_code: "invalid_series" };
        if ("lc_url" in fields) {
          const url = normalizeLcThreadUrl(fields.lc_url);
          if (fields.lc_url && !url) return { success: false, error: "The URL is not a LewdCorner thread" };
          const owner = url ? games.find(game => game.id !== Number(args[0]) && normalizeLcThreadUrl(game.lc_url) === url) : undefined;
          if (owner) {
            return { success: false, error_code: "duplicate_url", error: "LewdCorner thread is already in your library", existing_game_id: owner.id, existing_title: owner.title, same_thread: true };
          }
          fields.lc_url = url;
        }
        if (fields.f95_url) {
          const id = f95ThreadId(String(fields.f95_url));
          const owner = id ? games.find(game => game.id !== Number(args[0]) && f95ThreadId(game.f95_url) === id) : undefined;
          if (owner) {
            return { success: false, error_code: "duplicate_url", error: "A game with this URL is already in your library", existing_game_id: owner.id, existing_title: owner.title, same_thread: true };
          }
        }
        if ("ownership" in fields) {
          if (fields.ownership === null || fields.ownership === undefined) {
            delete fields.ownership;
          } else {
            const parsed = parseOwnership(fields.ownership);
            if (!parsed) {
              return { success: false, error: "Ownership must be owned, wishlist, or unknown", error_code: "invalid_ownership" };
            }
            fields.ownership = parsed;
          }
        }
        if ("publisher" in fields) {
          if (typeof fields.publisher !== "string") {
            return { success: false, error: "Publisher must be text.", error_code: "invalid_publisher" };
          }
          const error = publisherError(fields.publisher);
          if (error) return { success: false, error, error_code: "invalid_publisher" };
          fields.publisher = fields.publisher.trim();
        }
        if ("release_date" in fields) {
          if (typeof fields.release_date !== "string") {
            return { success: false, error: "Enter a valid date as YYYY-MM-DD.", error_code: "invalid_release_date" };
          }
          const dateErr = releaseDateError(fields.release_date);
          if (dateErr) return { success: false, error: dateErr, error_code: "invalid_release_date" };
          fields.release_date = fields.release_date.trim();
        }
        if ("translation_status" in fields) {
          if (typeof fields.translation_status !== "string") {
            return { success: false, error: "Choose a supported translation status.", error_code: "invalid_translation_status" };
          }
          const rawStatus = fields.translation_status.trim();
          const parsedStatus = parseTranslationStatus(rawStatus);
          if (rawStatus && !parsedStatus) {
            return { success: false, error: "Translation status must be original, official, fan, machine, partial, or untranslated.", error_code: "invalid_translation_status" };
          }
          fields.translation_status = parsedStatus;
        }
        if ("development_status" in fields) {
          if (typeof fields.development_status !== "string") {
            return { success: false, error: "Choose a supported development status.", error_code: "invalid_development_status" };
          }
          const rawDev = fields.development_status.trim();
          const parsedDev = parseDevelopmentStatus(rawDev);
          if (rawDev && !parsedDev) {
            return { success: false, error: "Development status must be ongoing, completed, on_hold, or abandoned.", error_code: "invalid_development_status" };
          }
          fields.development_status = parsedDev;
        }
        if ("user_screenshots" in fields) {
          let items: string[];
          if (typeof fields.user_screenshots === "string") {
            items = parseUserScreenshotLines(fields.user_screenshots);
          } else if (Array.isArray(fields.user_screenshots) && fields.user_screenshots.every((v) => typeof v === "string")) {
            items = parseUserScreenshotLines(fields.user_screenshots.join("\n"));
          } else {
            return { success: false, error: "Screenshot links must be a list of http:// or https:// web URLs.", error_code: "invalid_user_screenshots" };
          }
          const error = userScreenshotLinesError(items.join("\n"));
          if (error) return { success: false, error, error_code: "invalid_user_screenshots" };
          fields.user_screenshots = items;
        }
        if ("personal_bookmarks" in fields) {
          const checkedBookmarks = validatePersonalBookmarksList(fields.personal_bookmarks);
          if (!checkedBookmarks.ok) {
            return { success: false, error: checkedBookmarks.error, error_code: "invalid_personal_bookmarks" };
          }
          fields.personal_bookmarks = checkedBookmarks.bookmarks;
        }
        if ("metadata_locked" in fields || "locked_fields" in fields) {
          const failHook = localStorage.getItem("wlib-mock-lock-save-fail") || "";
          if (
            failHook === "1" ||
            (failHook === "metadata_locked" && "metadata_locked" in fields) ||
            (failHook === "locked_fields" && "locked_fields" in fields)
          ) {
            return {
              success: false,
              error: "Could not save metadata lock.",
              error_code: "lock_save_failed",
            };
          }
        }
        if ("metadata_locked" in fields) {
          const rawLocked = fields.metadata_locked;
          if (typeof rawLocked !== "boolean" && rawLocked !== 0 && rawLocked !== 1) {
            return {
              success: false,
              error: "Metadata lock must be true or false.",
              error_code: "invalid_metadata_locked",
            };
          }
          fields.metadata_locked = Boolean(rawLocked);
        }
        if ("locked_fields" in fields) {
          const checkedLocks = validateLockedFieldsInput(fields.locked_fields);
          if (!checkedLocks.ok) {
            return {
              success: false,
              error: checkedLocks.error,
              error_code: "invalid_locked_fields",
            };
          }
          fields.locked_fields = checkedLocks.fields;
        }
        let filledFinishedVersion: string | undefined;
        const nextGames = games.map((game) => {
          if (game.id !== Number(args[0])) return game;
          if ("thread_details_baseline" in fields) {
            // Source Undo restores only fields that are still unlocked.
            delete fields.thread_details_baseline;
            for (const key of Object.keys(fields)) {
              if (isLockableField(key) && isFieldLocked(game.metadata_locked, game.locked_fields, key)) {
                delete fields[key];
              }
            }
          }
          const merged: Record<string, unknown> = { ...game, ...fields };
          if ("exe_path" in fields && !("ownership" in fields)) {
            const installed = isInstalledPath(fields.exe_path);
            if ((!parseOwnership(game.ownership) && installed !== isInstalled(game)) ||
                (!isInstalled(game) && installed && isWishlisted(game))) {
              merged.ownership = "owned";
            }
          }
          if ("rating" in fields && !("rating_count" in fields)) {
            merged.rating_count = null;
            merged.rating_site = "";
          }
          if (typeof fields.aliases === "string") {
            // Mirrors the backend: plain alias text holds one title per line.
            merged.aliases = [...new Set(fields.aliases.split(/\r?\n/).map((alias) => alias.trim()).filter(Boolean))];
          }
          if (fields.version != null && normalizeVersion(String(fields.version)) !== normalizeVersion(game.version)) {
            merged.skipped_version = "";
          }
          if (typeof merged.finished_version === "string") {
            merged.finished_version = merged.finished_version.trim();
          }
          const finishedSupplied =
            fields.finished_version !== undefined && fields.finished_version !== null;
          if (
            !finishedSupplied &&
            merged.play_status === "Completed" &&
            game.play_status !== "Completed"
          ) {
            // Mirrors the backend: reaching Completed records the installed version.
            filledFinishedVersion =
              String(fields.version ?? "").trim() || String(game.version ?? "").trim();
            merged.finished_version = filledFinishedVersion;
          }
          if (fields.completed_at === undefined || fields.completed_at === null) {
            // Mirrors the backend: reaching Completed records the date, and
            // emptying a finished version clears it.
            merged.completed_at = game.completed_at ?? "";
            if (merged.play_status === "Completed" && game.play_status !== "Completed") {
              merged.completed_at = new Date().toISOString();
            } else if (finishedSupplied && !merged.finished_version && game.finished_version) {
              merged.completed_at = "";
            }
          }
          return merged;
        });
        localStorage.setItem("wlib-mock-games", JSON.stringify(nextGames));
        return filledFinishedVersion !== undefined
          ? { success: true, mock: true, finished_version: filledFinishedVersion }
          : { success: true, mock: true, ...("cover_link_temporary" in fields ? { cover_link_temporary: fields.cover_link_temporary } : {}) };
      }
      case "delete_game": {
        const gameId = Number(args[0]);
        localStorage.setItem("wlib-mock-games", JSON.stringify(readMockGames().filter((game) => game.id !== gameId)));
        writeMockLaunchTargets(readMockLaunchTargets().filter((target) => target.game_id !== gameId));
        const companions = readMockCompanions();
        delete companions.overrides[String(gameId)];
        writeMockCompanions(companions);
        const attachments = readMockAttachments();
        delete attachments[String(gameId)];
        writeMockAttachments(attachments);
        return { success: true, mock: true };
      }
      case "launch_game": {
        const gameId = Number(args[0]);
        if (this._mockRunningGames.has(gameId)) return { success: false, code: "already_running", error: "Game is already running" };
        const game = readMockGames().find(game => game.id === gameId);
        const commandRefusal = mockLaunchCommandRefusal(game);
        if (commandRefusal) return commandRefusal;
        const skipSwitchBackup = args[10] === true;
        const mockSwitchFail = !skipSwitchBackup && readMockSettings().backup_saves_on_version_switch !== false
          ? (localStorage.getItem("wlib-mock-switch-backup-fail") || "").trim()
          : "";
        const mockSwitchDelay = !skipSwitchBackup && readMockSettings().backup_saves_on_version_switch !== false
          ? Math.max(0, Number(localStorage.getItem("wlib-mock-switch-backup-delay") || 0) || 0)
          : 0;
        const finishLaunch = (): unknown => {
          const ownMode = args[1] === game?.exe_path
            ? game?.default_launch_mode
            : readMockLaunchTargets().find((target) => target.game_id === gameId && target.exe_path === args[1])?.launch_mode;
          const mode = effectiveLaunchMode(args[8], ownMode, localStorage.getItem("wlib-mock-platform") === "windows" ? "windows" : "linux");
          // Windows mock: an .exe with the Japanese locale option needs Locale Emulator.
          if (localStorage.getItem("wlib-mock-platform") === "windows" && args[3] && /\.exe$/i.test(String(args[1]))) {
            const locale = mockLocaleEmulatorStatus(readMockSettings().locale_emulator_path);
            if (locale.status !== "ready") {
              return { success: false, code: "locale_emulator_missing", error: `Locale Emulator is not set up: ${locale.reason} Set it up in Settings > Running games > Japanese locale, or turn off Run with Locale Emulator for this game.` };
            }
          }
          if (!game?.sandbox_enabled && (mode === "wine_proton" || (mode === "auto" && /\.(exe|bat)$/i.test(String(args[1]))))) this._mockCompanionWine.add(gameId);
          else this._mockCompanionWine.delete(gameId);
          // Only system-browser launches have no process to track.
          const player = resolveWebPlayer(String(args[1]), mode, game?.html_player, readMockSettings().html_builtin_player, "linux");
          if (player === "builtin" && /\.html?$/i.test(String(args[1]))) {
            const blocked = this._mockWebMedia.launchCheck(game, String(args[1]));
            if (blocked) return blocked;
          }
          if (player !== "browser") this._mockRunningGames.add(gameId);
          if (player === "builtin" && /\.html?$/i.test(String(args[1])) && !game?.html_player && localStorage.getItem("wlib-mock-html-player-note") !== "shown") {
            localStorage.setItem("wlib-mock-html-player-note", "shown");
            return { success: true, mock: true, notice: HTML_PLAYER_FIRST_USE_NOTICE };
          }
          return { success: true, mock: true };
        };
        if (mockSwitchFail || mockSwitchDelay > 0) {
          return (async () => {
            window.dispatchEvent(new CustomEvent("wlib-launch-stage", { detail: { gameId, stage: "backing_up_saves" } }));
            if (mockSwitchDelay > 0) {
              await new Promise((resolve) => window.setTimeout(resolve, mockSwitchDelay));
            }
            window.dispatchEvent(new CustomEvent("wlib-launch-stage", { detail: { gameId, stage: "" } }));
            if (mockSwitchFail) {
              const reason = mockSwitchFail === "1" ? "Backup failed: No space left on device" : mockSwitchFail;
              return {
                success: false,
                mock: true,
                code: "save_backup_failed",
                error_code: "save_backup_failed",
                error: reason,
              };
            }
            return finishLaunch();
          })();
        }
        return finishLaunch();
      }
      case "get_running_games":
        return [...this._mockRunningGames];
      case "stop_game": {
        const gameId = Number(args[0]);
        if (!this._mockRunningGames.delete(gameId)) return { success: false, code: "not_running", error: "Game is not running" };
        this._mockCompanionWine.delete(gameId);
        for (const key of this._mockCompanionRuns) if (key.startsWith(`${gameId}:`)) this._mockCompanionRuns.delete(key);
        window.dispatchEvent(new CustomEvent("wlib-playtime-tick", { detail: { gameId, delta: 0, isFinal: true } }));
        if (readMockSettings().auto_backup_saves) {
          // The automatic backup, or its failure (`wlib-mock-auto-backup-fail`).
          const failure = localStorage.getItem("wlib-mock-auto-backup-fail") || "";
          const made = failure ? null : mockGameSaves("backup_game_saves", [gameId, "session"]);
          const error = failure || (isRecord(made) && made.success === false ? String(made.error) : "");
          window.setTimeout(() => window.dispatchEvent(new CustomEvent("wlib-save-backup", {
            detail: { gameId, success: !error, error },
          })), 50);
        }
        if (mockAfterCommandFails(readMockGames().find((game) => game.id === gameId))) {
          window.setTimeout(() => window.dispatchEvent(new CustomEvent("wlib-launch-command-warning", {
            detail: { gameId, error: "After exit command failed (exit code 1)" },
          })), 50);
        }
        return { success: true, mock: true };
      }
      case "get_urm_status":
      case "set_urm_installed": {
        const gameId = Number(args[0]);
        const game = readMockGames().find((game) => game.id === gameId);
        if (!game) return { success: false, error: "Game not found" };
        // Same engine detection as get_game_tools/get_game_tool_support: the
        // browser mock reads the engine label instead of the game folder.
        const renpy = this._mockToolEngine(gameId) === "renpy";
        const sourceConfigured = /\.rpa$/i.test(readMockSettings().urm_rpa_path);
        if (method === "set_urm_installed") {
          if (!renpy) return { success: false, error: "This game is not made with Ren'Py" };
          if (args[1] && !sourceConfigured) return { success: false, error: "Configure a URM source in Settings" };
          if (args[1]) this._mockUrmInstalled.add(gameId);
          else this._mockUrmInstalled.delete(gameId);
        }
        return { success: true, renpy, installed: this._mockUrmInstalled.has(gameId), source_configured: sourceConfigured };
      }
      case "get_game_tool_support": {
        const gameId = Number(args[0]);
        if (!readMockGames().some((game) => game.id === gameId)) {
          return { success: false, mock: true, error: "Game not found", engine: "" };
        }
        return { success: true, mock: true, engine: this._mockToolEngine(gameId) };
      }
      case "get_game_tools": {
        const gameId = Number(args[0]);
        if (!readMockGames().some((game) => game.id === gameId)) {
          return { success: false, mock: true, error: "Game not found" };
        }
        return this._mockGameTools(gameId);
      }
      case "list_bepinex_versions": {
        const error = this._mockToolGuard(Number(args[0]), "unity");
        if (error) return { success: false, error };
        const build = { id: "6.0.0-be.791", major: 6, backend: "il2cpp", channel: "be", date: "" };
        return { success: true, builds: [build], recommended: build, warnings: [] };
      }
      case "install_bepinex":
      case "uninstall_bepinex":
      case "restore_bepinex": return (async () => {
        const id = Number(args[0]);
        const error = this._mockToolGuard(id, "unity");
        if (error) return { success: false, error };
        if (method === "restore_bepinex") {
          const old = this._mockBepinexBackup.get(id);
          if (old) this._mockBepinex.set(id, old); else this._mockBepinex.delete(id);
          this._mockBepinexBackup.delete(id);
        } else {
          const old = this._mockBepinex.get(id);
          if (old) this._mockBepinexBackup.set(id, old);
          if (method === "install_bepinex") {
            const run = await this._runMockTool(id, "bepinex_install", 5);
            if (run.cancelled) return { success: false, error: "Installation cancelled" };
            this._mockBepinex.set(id, { version: "6.0.0-be.791", major: 6, backend: "il2cpp", complete: true, managed_by_wlib: true });
          } else this._mockBepinex.delete(id);
        }
        return { success: true };
      })();
      case "get_unity_decensor_state": {
        const id = Number(args[0]);
        if (!readMockGames().some((game) => game.id === id)) return { success: false, mock: true, error: "Game not found" };
        if (this._mockToolEngine(id) !== "unity") return { success: false, mock: true, error: "This game is not made with Unity" };
        return this._mockDecensor.state(id);
      }
      case "scan_unity_decensor":
      case "install_unity_decensor":
      case "next_unity_decensor_option":
      case "remove_unity_decensor": return (async () => {
        const id = Number(args[0]);
        const error = this._mockToolGuard(id, "unity");
        if (error) return { success: false, mock: true, error };
        if (method === "scan_unity_decensor") {
          const run = await this._runMockTool(id, "decensor_scan", 6);
          const scan = this._mockDecensor.finishScan(id, run.cancelled);
          return { success: true, mock: true, scan, cancelled: run.cancelled };
        }
        if (method === "install_unity_decensor") {
          const options = (args[1] ?? {}) as { pack?: unknown };
          if (options.pack !== "sw" && options.pack !== "uud") return { success: false, mock: true, error: "Unknown decensor pack" };
          const run = await this._runMockTool(id, "decensor_install", 3);
          if (run.cancelled) return { success: false, mock: true, error: "Download cancelled" };
          const failed = this._mockDecensor.install(id, options.pack);
          if (failed) return { success: false, mock: true, error: failed };
          return { success: true, mock: true, message: `${options.pack === "sw" ? "SW_Decensor" : "UniversalUnityDemosaics"} is installed. Start the game to try it.` };
        }
        if (method === "next_unity_decensor_option") {
          const result = this._mockDecensor.next(id);
          return result.error ? { success: false, mock: true, ...result } : { success: true, mock: true, ...result };
        }
        this._mockDecensor.remove(id);
        return { success: true, mock: true, message: "The decensor pack is removed." };
      })();
      case "set_renpy_console":
      case "extract_renpy_archives":
      case "decrypt_rpgm_assets":
      case "set_rpgm_use_decrypted":
      case "extract_rgss_archives":
      case "set_rgss_use_extracted":
        return this._mockGameToolAction(method, args);
      case "get_rpgm_plugins": {
        const id = Number(args[0]);
        if (!readMockGames().some((game) => game.id === id)) return { success: false, mock: true, error: "Game not found" };
        if (this._mockToolEngine(id) !== "rpgm") {
          return { success: false, mock: true, error: "This game is not an RPG Maker MV/MZ game" };
        }
        return this._mockRpgmPlugins.get(id);
      }
      case "browse_rpgm_plugin_file":
        return this._mockRpgmPlugins.browse();
      case "inspect_rpgm_plugin": {
        const id = Number(args[0]);
        if (!readMockGames().some((game) => game.id === id)) return { success: false, mock: true, error: "Game not found" };
        if (this._mockToolEngine(id) !== "rpgm") {
          return { success: false, mock: true, error: "This game is not an RPG Maker MV/MZ game" };
        }
        return this._mockRpgmPlugins.inspect(id, args[1], args[2]);
      }
      case "delete_shelf_rpgm_plugin":
        return this._mockRpgmPlugins.deleteShelf(args[0]);
      case "set_rpgm_plugin_enabled":
      case "restore_rpgm_plugins":
      case "add_rpgm_plugin":
      case "add_rpgm_plugins_again":
      case "remove_rpgm_plugin":
      case "dismiss_rpgm_plugins": return (async () => {
        const id = Number(args[0]);
        const error = this._mockToolGuard(id, "rpgm");
        if (error) return { success: false, mock: true, error };
        // Hold the tool lock briefly, like the desktop write, so busy states show.
        const run: MockToolRun = { action: "plugins", done: 0, total: 0, current: "", cancel: false };
        this._mockToolRuns.set(id, run);
        try {
          await new Promise((resolve) => setTimeout(resolve, Math.min(this._mockToolStepMs, 150)));
          if (method === "restore_rpgm_plugins") {
            return this._mockRpgmPlugins.restore(id, args[1], args[2]);
          }
          if (method === "add_rpgm_plugin") {
            return this._mockRpgmPlugins.add(id, args[1], args[2]);
          }
          if (method === "add_rpgm_plugins_again") {
            return this._mockRpgmPlugins.addAgain(id, args[1]);
          }
          if (method === "remove_rpgm_plugin") {
            return this._mockRpgmPlugins.remove(id, args[1], args[2]);
          }
          if (method === "dismiss_rpgm_plugins") {
            return this._mockRpgmPlugins.dismiss(id);
          }
          return this._mockRpgmPlugins.setEnabled(id, args[1], args[2], args[3]);
        } finally {
          this._mockToolRuns.delete(id);
        }
      })();
      case "get_game_tool_status": {
        const run = this._mockToolRuns.get(Number(args[0]));
        return {
          success: true,
          mock: true,
          running: !!run,
          action: run?.action ?? "",
          done: run?.done ?? 0,
          total: run?.total ?? 0,
          current: run?.current ?? "",
          downloading: false,
          cancel: run?.cancel ?? false,
        };
      }
      case "cancel_game_tool": {
        const run = this._mockToolRuns.get(Number(args[0]));
        if (!run) return { success: false, mock: true, error: "No tool is running for this game" };
        run.cancel = true;
        return { success: true, mock: true };
      }
      case "get_settings": {
        const settings = readMockSettings();
        const mockBrowsersMode = localStorage.getItem("wlib-mock-browsers") || "";
        if (mockBrowsersMode === "missing" && !settings.link_browser) {
          settings.link_browser = "zen.desktop";
          settings.link_browser_name = "Zen Browser";
        }
        const mockState =
          typeof window !== "undefined" && window.location?.search
            ? new URLSearchParams(window.location.search).get("mock_rpgm_runner")
            : null;
        if (mockState === "installed" || mockState === "installed_with_mkxpz") {
          return {
            ...settings,
            rpgmaker_linux_runner_status: {
              ...settings.rpgmaker_linux_runner_status,
              available: true,
              path: "/home/user/.local/bin/rpgmaker-linux",
              source: "local-bin",
              configured_path: "",
              error: "",
              mkxpz:
                mockState === "installed_with_mkxpz"
                  ? { installed: true, path: "/home/user/desktopapps/mkxp-z/mkxp-z.x86_64" }
                  : { installed: false, path: "" },
              installable: { supported: true, can_install: true, missing_tools: [], reason: "" },
            },
          };
        }
        if (mockState === "not_installed" || mockState === "running" || mockState === "failed") {
          return {
            ...settings,
            rpgmaker_linux_runner_status: {
              ...settings.rpgmaker_linux_runner_status,
              available: false,
              path: "",
              source: "",
              configured_path: "",
              error: "RPG Maker Linux runner is not installed or configured.",
              mkxpz: { installed: false, path: "" },
              installable: { supported: true, can_install: true, missing_tools: [], reason: "" },
            },
          };
        }
        return settings;
      }
      case "check_lc_plus": {
        // Mock rule: the result comes from localStorage "wlib-mock-lc-plus-result" ("plus", "standard" or unset for unknown).
        const settings = readMockSettings();
        const status = () => {
          const current = readMockSettings();
          return {
            lc_plus: current.lc_plus, lc_plus_mode: current.lc_plus_mode, lc_plus_detected: current.lc_plus_detected,
            lc_plus_detected_at: current.lc_plus_detected_at, lc_plus_check: current.lc_plus_check,
          };
        };
        if (!settings.lc_enabled) return { success: false, code: "lc_off", error: "Turn on Find LewdCorner threads first", ...status() };
        if (settings.lc_plus_mode !== "auto") return { success: false, code: "mode", error: "LC Plus is not set to Auto", ...status() };
        if (settings.lc_plus_check === "no_catalog") return { success: false, code: "no_catalog", error: "The game catalog must be on to check LC Plus", ...status() };
        if (settings.lc_plus_check === "no_extension") return { success: false, code: "no_extension", error: "Open a browser with the wLib extension and its LewdCorner switch on", ...status() };
        const result = localStorage.getItem("wlib-mock-lc-plus-result");
        const tier = result === "plus" || result === "standard" ? result : "";
        writeMockSettings({ ...settings, lc_plus_detected: tier || settings.lc_plus_detected, lc_plus_detected_at: new Date().toISOString().replace(/\.\d{3}Z$/, "Z") });
        return { success: true, running: false, checked_without_result: !tier, ...status() };
      }
      case "set_tag_color": {
        const tag = String(args[0] || "").trim().toLowerCase();
        const swatch = args[1];
        if (!tag || (swatch != null && swatch !== "" && !["red", "orange", "yellow", "green", "teal", "blue", "purple", "pink"].includes(String(swatch)))) {
          return { success: false, error: "Invalid tag color" };
        }
        const settings = readMockSettings();
        for (const name of Object.keys(settings.tag_colors)) if (name !== tag && colorKey(name) === colorKey(tag)) delete settings.tag_colors[name];
        if (swatch == null || swatch === "") delete settings.tag_colors[tag];
        else settings.tag_colors[tag] = String(swatch);
        writeMockSettings(settings);
        return { success: true, tag_colors: settings.tag_colors };
      }
      case "get_catalog_status":
      case "check_catalog_now": {
        const enabled = readMockSettings().catalog_enabled;
        if (method === "check_catalog_now" && !enabled) {
          return { success: false, error: "The game catalog is turned off" };
        }
        if (method === "check_catalog_now") {
          localStorage.setItem("wlib-mock-catalog-checked", new Date().toISOString().replace(/\.\d+Z$/, "Z"));
        }
        const installedOverride = localStorage.getItem("wlib-mock-catalog-installed");
        const installed = installedOverride === "0" ? false : enabled;
        return {
          success: true,
          mock: true,
          enabled,
          installed,
          built_at: installed ? "2026-10-27T05:58:40Z" : null,
          sources: installed ? MOCK_CATALOG_SOURCES : {},
          last_check: installed ? localStorage.getItem("wlib-mock-catalog-checked") || "2026-10-27T08:12:00Z" : null,
          last_error: null,
          checking: false,
          optional: mockCatalogOptional(installed),
          ...(method === "check_catalog_now" ? { started: true } : {}),
        };
      }
      case "remove_catalog_optional_data": {
        const settings = readMockSettings();
        writeMockSettings({ ...settings, catalog_optional_data: false });
        const enabled = settings.catalog_enabled;
        const installed = localStorage.getItem("wlib-mock-catalog-installed") === "0" ? false : enabled;
        return {
          success: true,
          mock: true,
          enabled,
          installed,
          built_at: installed ? "2026-10-27T05:58:40Z" : null,
          sources: installed ? MOCK_CATALOG_SOURCES : {},
          last_check: installed ? "2026-10-27T08:12:00Z" : null,
          last_error: null,
          checking: false,
          optional: mockCatalogOptional(installed),
        };
      }
      case "get_onboarding_state": {
        const state = readMockOnboarding();
        return {
          success: true,
          mock: true,
          status: state.status,
          step: state.step,
          catalog_held: state.catalog_held,
          profile: state.profile,
          intro: state.intro && (state.profile === "existing" || state.profile === "finished"),
        };
      }
      case "set_onboarding_step": {
        const step = args[0];
        if (!isMockOnboardingStep(step)) {
          return { success: false, error: "Invalid onboarding step" };
        }
        const state = readMockOnboarding();
        const mapped = mockOnboardingStep(step) || "welcome";
        writeMockOnboarding({ ...state, step: mapped });
        return { success: true, mock: true, step: mapped };
      }
      case "finish_onboarding": {
        const status = args[0];
        if (status !== "done" && status !== "skipped") {
          return { success: false, error: "Invalid onboarding status" };
        }
        const state = readMockOnboarding();
        if (state.finish_failures > 0) {
          // The hold stays and nothing starts, like a failed database write.
          writeMockOnboarding({
            ...state,
            finish_failures: state.finish_failures - 1,
            finish_calls: state.finish_calls + 1,
          });
          return { success: false, error: "database is locked" };
        }
        const settings = readMockSettings();
        const catalogStarted = state.catalog_held && settings.catalog_enabled && settings.local_only !== true;
        writeMockOnboarding({
          ...state,
          status,
          step: "",
          catalog_held: false,
          intro: false,
          finish_calls: state.finish_calls + 1,
        });
        return { success: true, mock: true, status, catalog_started: catalogStarted };
      }
      case "dismiss_onboarding_intro": {
        writeMockOnboarding({ ...readMockOnboarding(), intro: false });
        return { success: true, mock: true };
      }
      case "release_catalog_hold": {
        const state = readMockOnboarding();
        const released = state.catalog_held;
        const settings = readMockSettings();
        const started = released && settings.catalog_enabled && settings.local_only !== true;
        writeMockOnboarding({
          ...state,
          catalog_held: false,
          release_calls: state.release_calls + 1,
        });
        return { success: true, mock: true, released, started };
      }
      case "get_diagnostics": {
        // The rendering decision follows the mock Graphics rendering setting.
        const mockSettings = readMockSettings();
        const fallback = mockSettings.graphics_fallback;
        const rendering = mockSettings.graphics_rendering === "software"
          ? { mode: "software", reason: fallback ? "fallback" : "setting", detail: fallback?.message ?? "", fallback_at: fallback?.at ?? "" }
          : { mode: "gpu", reason: "automatic", detail: "", fallback_at: "" };
        const effectiveOff = mockSettings.sources_override_enabled
          ? (mockSettings.sources_off_override ?? [])
          : (mockSettings.sources_off ?? []);
        const source_status = mockDiagnosticsSourceStatus(
          readMockGames(),
          effectiveOff,
          mockSettings.local_only === true,
        );
        return { success: true, basic: { ...MOCK_DIAGNOSTICS, rendering, source_status }, report_basic: MOCK_DIAGNOSTICS_REPORT };
      }
      case "get_diagnostics_tools":
        return { success: true, tools: MOCK_DIAGNOSTICS_TOOLS };
      case "get_diagnostics_report":
        return { success: true, report: MOCK_DIAGNOSTICS_REPORT };
      case "open_log_folder":
        return { success: false, error: "The log folder is available in the desktop app." };
      case "log_ui_error":
        return { success: true };
      case "close_request_shown":
        return { success: true };
      case "answer_close_request": {
        const [answer, remember] = args as [unknown, unknown];
        const remembered = answer === "keep" ? "finish" : answer === "quit" ? "quit" : null;
        if (remember === true && remembered) writeMockSettings(normalizeMockSettings({ ...readMockSettings(), close_behavior: remembered }));
        return { success: true };
      }
      case "load_page_again": {
        const { language, from_file } = mockPageLanguage();
        // Only for the next page, which take_page_resume gives it to.
        sessionStorage.setItem("wlib-mock-page-again", JSON.stringify(args[0] ?? null));
        const address = new URL(location.href);
        address.search = "";
        if (language !== "en") address.searchParams.set("lang", language);
        if (from_file) address.searchParams.set("langFile", "1");
        // The answer reaches the old page first, as in the app.
        setTimeout(() => { if (address.href === location.href) location.reload(); else location.replace(address); }, 0);
        return { success: true };
      }
      case "get_translation_file":
        return { success: true, file: mockTranslationFile() };
      case "get_translation_texts":
        return { success: true, texts: JSON.parse(localStorage.getItem("wlib-mock-language-texts") || "{}") as unknown };
      case "choose_translation_file":
      case "load_translation_file_again": {
        // `wlib-mock-translation-choice` is the answer of the next call: { error } or { file }.
        const answer = JSON.parse(localStorage.getItem("wlib-mock-translation-choice") || "null") as { error?: string; file?: TranslationFile } | null;
        if (!answer) return { success: false, cancelled: true };
        if (answer.error || !answer.file) return { success: false, error: answer.error, file: mockTranslationFile() };
        localStorage.setItem("wlib-mock-translation-file", JSON.stringify(answer.file));
        return { success: true, file: answer.file, page_language: mockPageLanguage() };
      }
      case "stop_translation_file":
        localStorage.removeItem("wlib-mock-translation-file");
        return { success: true, file: null, page_language: mockPageLanguage() };
      case "report_page_state":
        // For tests/page_resume_ui_check.js.
        localStorage.setItem("wlib-mock-page-report", JSON.stringify({ allowed: args[0], reason: args[1], state: args[2] }));
        return { success: true };
      case "take_page_resume": {
        const again = sessionStorage.getItem("wlib-mock-page-again");
        sessionStorage.removeItem("wlib-mock-page-again");
        if (again) return { success: true, resumed: true, state: JSON.parse(again) as unknown };
        // `wlib-mock-page-resume` holds the state of an unloaded page.
        return { success: true, resumed: localStorage.getItem("wlib-mock-page-resume") !== null, state: JSON.parse(localStorage.getItem("wlib-mock-page-resume") || "null") as unknown };
      }
      case "get_login_entry":
        return { success: true, ...mockLoginEntry() };
      case "set_login_entry": {
        if (typeof args[0] !== "boolean") return { success: false, error: "Choose on or off" };
        if (args[0] && mockLoginEntry().reason) return { success: false, error: "This wLib cannot start at login" };
        localStorage.setItem("wlib-mock-login-entry", JSON.stringify({ ...mockLoginEntry(), enabled: args[0], other_copy: args[0] ? false : mockLoginEntry().other_copy }));
        return { success: true, ...mockLoginEntry() };
      }
      case "set_window_focused":
        return { success: true, mock: true };
      case "get_controller_presence":
        return { success: true, present: null, mock: true };
      case "get_game_play_sessions": {
        const gameId = Number(args[0]);
        const sessions: PlaySession[] = JSON.parse(localStorage.getItem("wlib-mock-play-sessions") || "[]");
        const events: VersionEvent[] = JSON.parse(localStorage.getItem("wlib-mock-version-events") || "[]");
        return {
          success: true,
          mock: true,
          sessions: sessions
            .filter((session) => session.game_id === gameId)
            .sort((a, b) => b.started_at.localeCompare(a.started_at) || b.id - a.id),
          events: events
            .filter((event) => event.game_id === gameId)
            .sort((a, b) => b.at.localeCompare(a.at) || b.id - a.id),
        };
      }
      case "get_collections":
        return readMockSettings().collections;
      case "create_collection": {
        const name = String(args[0] || "");
        const rawGameId = args[1];
        const gameId = rawGameId == null ? null : Number(rawGameId);
        const settings = readMockSettings();
        const collections = [...settings.collections];
        const presetNames = settings.library_filter_presets.map((preset) => preset.name);
        const error = validateMockCollectionList([...collections, ...presetNames, name]);
        if (error) return { success: false, mock: true, error };
        // The backend rejects ids that are not usable row ids before it touches
        // the collection, and refuses ids that match no game.
        if (gameId !== null) {
          if (!Number.isInteger(gameId) || gameId < 1) {
            return { success: false, mock: true, error: "Game not found", error_code: "game_not_found" };
          }
          if (!readMockGames().some((game) => game.id === gameId)) {
            return { success: false, mock: true, error: "Game not found" };
          }
        }
        const trimmed = name.trim();
        collections.push(trimmed);
        writeMockCollections(collections);
        if (gameId !== null && Number.isFinite(gameId)) {
          rewriteMockGameCollections((names, game) =>
            game.id === gameId ? [...names, trimmed] : names,
          );
        }
        return { success: true, mock: true, collections };
      }
      case "rename_collection": {
        const oldName = String(args[0] || "");
        const newName = String(args[1] || "");
        const settings = readMockSettings();
        const collections = [...settings.collections];
        const presetNames = settings.library_filter_presets.map((preset) => preset.name);
        const oldKey = oldName.trim().toLowerCase();
        const index = collections.findIndex((name) => name.toLowerCase() === oldKey);
        if (index === -1) return { success: false, mock: true, error: `Collection '${oldName}' does not exist` };
        const trimmed = newName.trim();
        if (!trimmed || trimmed.length > 40) {
          return { success: false, mock: true, error: "Collection names must contain 1–40 characters" };
        }
        if (trimmed.toLowerCase() === "all") {
          return { success: false, mock: true, error: "'All' is reserved for the library-wide tab" };
        }
        const newKey = trimmed.toLowerCase();
        if (
          collections.some((name, i) => i !== index && name.toLowerCase() === newKey) ||
          presetNames.some((name) => name.toLowerCase() === newKey)
        ) {
          return { success: false, mock: true, error: `A collection named '${trimmed}' already exists` };
        }
        collections[index] = trimmed;
        writeMockCollections(collections, { from: oldName.trim(), to: trimmed });
        rewriteMockGameCollections((names) =>
          names.map((name) => (name.toLowerCase() === oldKey ? trimmed : name)),
        );
        return { success: true, mock: true, collections };
      }
      case "delete_collection": {
        const key = String(args[0] || "").trim().toLowerCase();
        const collections = readMockSettings().collections;
        if (!collections.some((name) => name.toLowerCase() === key)) {
          return { success: false, mock: true, error: `Collection '${args[0]}' does not exist` };
        }
        const remaining = collections.filter((name) => name.toLowerCase() !== key);
        writeMockCollections(remaining, { from: key, to: "" });
        rewriteMockGameCollections((names) => names.filter((name) => name.toLowerCase() !== key));
        return { success: true, mock: true, collections: remaining };
      }
      case "reorder_collections": {
        const requested = Array.isArray(args[0]) ? (args[0] as unknown[]).map(String) : [];
        const collections = readMockSettings().collections;
        const byKey = new Map(collections.map((name) => [name.toLowerCase(), name]));
        const reordered: string[] = [];
        for (const name of requested) {
          const canonical = byKey.get(name.trim().toLowerCase());
          if (!canonical || reordered.includes(canonical)) {
            return { success: false, mock: true, error: "Collection order must list every collection once" };
          }
          reordered.push(canonical);
        }
        if (reordered.length !== collections.length) {
          return { success: false, mock: true, error: "Collection order must list every collection once" };
        }
        writeMockCollections(reordered);
        return { success: true, mock: true, collections: reordered };
      }
      case "set_game_collections": {
        const gameId = Number(args[0]);
        const requested = Array.isArray(args[1]) ? (args[1] as unknown[]).map(String) : [];
        const games = readMockGames();
        if (!games.some((game) => game.id === gameId)) {
          return { success: false, mock: true, error: "Game not found" };
        }
        const collections = readMockSettings().collections;
        const byKey = new Map(collections.map((name) => [name.toLowerCase(), name]));
        const members: string[] = [];
        for (const name of requested) {
          const canonical = byKey.get(name.trim().toLowerCase());
          if (!canonical) return { success: false, mock: true, error: `Collection '${name}' does not exist` };
          if (members.includes(canonical)) {
            return { success: false, mock: true, error: `Collection '${canonical}' is listed twice` };
          }
          members.push(canonical);
        }
        rewriteMockGameCollections((_names, game) => (game.id === gameId ? [...members] : _names));
        return { success: true, mock: true, collections: members };
      }
      case "save_library_filter_presets": {
        const presets = Array.isArray(args[0]) ? args[0] : null;
        if (!presets) return { success: false, mock: true, error: "Filter presets must be a list" };
        const current = readMockSettings();
        const collectionKeys = new Set(current.collections.map((name) => name.toLowerCase()));
        const storedPresetKeys = new Set(current.library_filter_presets.map((preset) => preset.name.toLowerCase()));
        const seen = new Set<string>();
        for (const entry of presets) {
          const rawName =
            typeof entry === "object" && entry !== null ? (entry as Record<string, unknown>).name : "";
          const trimmed = typeof rawName === "string" ? rawName.trim() : "";
          if (!trimmed || trimmed.length > 40) {
            return { success: false, mock: true, error: "Each filter preset needs a name of 1–40 characters" };
          }
          const key = trimmed.toLowerCase();
          if (key === "all") {
            return { success: false, mock: true, error: "'All' is reserved for the library-wide tab" };
          }
          if (seen.has(key)) {
            return { success: false, mock: true, error: `A collection named '${trimmed}' already exists` };
          }
          if (collectionKeys.has(key) && !storedPresetKeys.has(key)) {
            return { success: false, mock: true, error: `A collection named '${trimmed}' already exists` };
          }
          seen.add(key);
        }
        current.library_filter_presets = normalizeMockFilterPresets(presets);
        writeMockSettings(current);
        return { success: true, mock: true };
      }
      case "check_path": {
        const path = String(args[0] || "").trim();
        const kind = String(args[1] || "");
        if (!["file", "dir", "parent", "runner"].includes(kind)) {
          return { success: false, mock: true, error: `Unknown path kind '${kind}'` };
        }
        if (!path) return { ok: false, reason: "Enter a path" };
        // The mock has no filesystem: paths naming "missing" report missing.
        if (!path.toLowerCase().includes("missing")) return { ok: true, reason: "" };
        const reason =
          kind === "file"
            ? "File not found"
            : kind === "runner"
              ? "Command not found on PATH"
              : "Folder not found";
        return { ok: false, reason };
      }
      case "list_browsers": {
        const mockMode = localStorage.getItem("wlib-mock-browsers") || "";
        const baseBrowsers = [
          { id: "librewolf.desktop", name: "LibreWolf", supports_private: true },
          { id: "vivaldi-stable.desktop", name: "Vivaldi", supports_private: true },
          { id: "epiphany.desktop", name: "GNOME Web", supports_private: false },
        ];
        if (mockMode === "no-default") {
          return { success: true, browsers: baseBrowsers, default_id: "", default_name: "" };
        }
        if (mockMode === "default-no-private") {
          return {
            success: true,
            browsers: baseBrowsers,
            default_id: "epiphany.desktop",
            default_name: "GNOME Web",
          };
        }
        return {
          success: true,
          browsers: baseBrowsers,
          default_id: "librewolf.desktop",
          default_name: "LibreWolf",
        };
      }
      case "save_settings": {
        const payload = isRecord(args[0]) ? args[0] : {};
        // UI checks: a setting key named here fails to save (a locked database).
        const failKey = localStorage.getItem("wlib-mock-save-settings-fail") || "";
        if (failKey && failKey in payload) return { success: false, error: "database is locked" };
        if (Object.prototype.hasOwnProperty.call(payload, "new_game_collection")) {
          const raw = payload.new_game_collection;
          if (typeof raw !== "string") {
            return { success: false, field: "new_game_collection", error: "The collection for new games must be a name" };
          }
          const known = readMockSettings().collections.find((name) => name.toLowerCase() === raw.trim().toLowerCase());
          if (raw.trim() && !known) {
            return { success: false, field: "new_game_collection", error: `Collection '${raw.trim()}' does not exist` };
          }
          payload.new_game_collection = known ?? "";
        }
        const commandSettingsError = applyMockLaunchCommandSettings(payload);
        if (commandSettingsError) return commandSettingsError;
        if (Array.isArray(payload.custom_play_statuses)) {
          if (!payload.custom_play_statuses.every((name) => typeof name === "string")) return { success: false, error: "Play statuses must be names" };
          // Like the backend: a status that the page did not know (a sync brought it) stays.
          const known = payload.custom_play_statuses_known;
          delete payload.custom_play_statuses_known;
          if (Array.isArray(known)) {
            const stored = readMockSettings().custom_play_statuses;
            const wanted = (payload.custom_play_statuses as string[]).filter((name) => stored.includes(name) || !known.includes(name));
            payload.custom_play_statuses = [...wanted, ...stored.filter((name) => !known.includes(name) && !wanted.includes(name))];
          }
          const error = validateCustomPlayStatuses(payload.custom_play_statuses as string[], readMockSettings().custom_play_statuses);
          if (error) return { success: false, error };
          const removed = readMockSettings().custom_play_statuses.filter((name) => !(payload.custom_play_statuses as string[]).includes(name));
          localStorage.setItem("wlib-mock-games", JSON.stringify(readMockGames().map((game) => removed.some((name) => name.toLowerCase() === game.play_status?.toLowerCase()) ? { ...game, play_status: "Not Started" } : game)));
        }
        if (Object.prototype.hasOwnProperty.call(payload, "sources_off")) {
          const off = payload.sources_off;
          if (!Array.isArray(off) || !off.every((site) => typeof site === "string")) {
            return { success: false, field: "sources_off", error: "Sources must be a list of sites" };
          }
        }
        if (Object.prototype.hasOwnProperty.call(payload, "sources_override_enabled")) {
          if (typeof payload.sources_override_enabled !== "boolean") {
            return { success: false, field: "sources_override_enabled", error: "Device override must be true or false" };
          }
        }
        if (Object.prototype.hasOwnProperty.call(payload, "sources_off_override")) {
          const off = payload.sources_off_override;
          if (!Array.isArray(off) || !off.every((site) => typeof site === "string")) {
            return { success: false, field: "sources_off_override", error: "Device override sources must be a list of sites" };
          }
        }
        if (Object.prototype.hasOwnProperty.call(payload, "local_only")) {
          if (typeof payload.local_only !== "boolean") {
            return { success: false, field: "local_only", error: "Local only must be true or false" };
          }
        }
        if (Object.prototype.hasOwnProperty.call(payload, "locale_emulator_path")) {
          const path = typeof payload.locale_emulator_path === "string" ? payload.locale_emulator_path.trim() : null;
          if (path === null) return { success: false, error: "Setting 'locale_emulator_path' must be a string" };
          if (path && mockBasename(path).toLowerCase() !== "leproc.exe") {
            return { success: false, error: "Choose the Locale Emulator LEProc.exe executable." };
          }
          payload.locale_emulator_path = path;
        }
        if (Object.prototype.hasOwnProperty.call(payload, "torrent_watch_folder")) {
          const watch = typeof payload.torrent_watch_folder === "string" ? payload.torrent_watch_folder.trim() : null;
          // Mock rule: blank, or an absolute path that does not name a missing folder.
          if (watch === null || (watch && (!watch.startsWith("/") || watch.includes("missing")))) {
            return { success: false, error: "Watch folder must be an existing folder" };
          }
          payload.torrent_watch_folder = watch;
        }
        if (Object.prototype.hasOwnProperty.call(payload, "in_app_download_folder")) {
          const raw = payload.in_app_download_folder;
          if (raw !== null && typeof raw !== "string") {
            return { success: false, field: "in_app_download_folder", error: "In-app download folder must be a string" };
          }
          const folder = typeof raw === "string" ? raw.trim() : "";
          if (folder) {
            const isAbs = folder.startsWith("/") || /^[A-Za-z]:[/\\]/.test(folder);
            if (!isAbs) {
              return { success: false, field: "in_app_download_folder", error: "In-app download folder must be an absolute path" };
            }
            if (folder.toLowerCase().includes("missing")) {
              return { success: false, field: "in_app_download_folder", error: "In-app download folder must be an existing folder" };
            }
            if (folder.toLowerCase().includes("readonly")) {
              return { success: false, field: "in_app_download_folder", error: "Cannot write to download folder: Permission denied" };
            }
            const libs = Array.isArray(payload.library_folders)
              ? (payload.library_folders as unknown[]).filter((p): p is string => typeof p === "string")
              : readMockSettings().library_folders;
            const norm = folder.replace(/[/\\]+$/, "");
            for (const lib of libs) {
              const libNorm = lib.replace(/[/\\]+$/, "");
              if (libNorm && (norm === libNorm || norm.startsWith(`${libNorm}/`) || norm.startsWith(`${libNorm}\\`))) {
                return {
                  success: false,
                  field: "in_app_download_folder",
                  error: `In-app download folder cannot be inside your library folder (${lib})`,
                };
              }
            }
          }
          payload.in_app_download_folder = folder;
          payload.in_app_download_folder_exists = true;
        }
        for (const [field, check] of [
          ["gamescope_output_resolution", resolutionError],
          ["gamescope_game_resolution", resolutionError],
          ["gamescope_fps_limit", fpsLimitError],
          ["gamescope_args", argsError],
        ] as const) {
          if (!Object.prototype.hasOwnProperty.call(payload, field)) continue;
          const error = check(String(payload[field] ?? ""));
          if (error) return { success: false, field, error };
        }
        for (const key of ["download_limit_kib", "download_max_active"] as const) {
          if (!Object.prototype.hasOwnProperty.call(payload, key)) continue;
          const value = Number(payload[key]);
          const valid = Number.isInteger(value) && (key === "download_limit_kib" ? value >= 0 : value >= 1 && value <= 5);
          if (!valid) return { success: false, field: key, error: "Enter a valid download setting" };
          payload[key] = value;
        }
        if (Object.prototype.hasOwnProperty.call(payload, "save_backup_keep") && !isSaveBackupKeep(payload.save_backup_keep)) {
          return { success: false, error: "Save backups to keep must be 'all' or 1–99" };
        }
        if (Object.prototype.hasOwnProperty.call(payload, "auto_save_backup_keep") && !isSaveBackupKeep(payload.auto_save_backup_keep)) {
          return { success: false, error: "Automatic backups to keep must be 'all' or 1–99" };
        }
        if (Object.prototype.hasOwnProperty.call(payload, "previous_versions_keep") && !isSaveBackupKeep(payload.previous_versions_keep)) {
          return { success: false, error: "Previous versions to keep must be 'all' or 1–99" };
        }
        if (Object.prototype.hasOwnProperty.call(payload, "close_behavior") && !CLOSE_BEHAVIORS.some((choice) => choice === payload.close_behavior)) {
          return { success: false, field: "close_behavior", error: "Choose what closing the window does" };
        }
        // tray_available is read-only for the UI.
        delete payload.tray_available;
        // graphics_fallback is read-only for the UI; choosing Automatic clears it.
        delete payload.graphics_fallback;
        if (Object.prototype.hasOwnProperty.call(payload, "graphics_rendering")) {
          if (payload.graphics_rendering !== "auto" && payload.graphics_rendering !== "software") {
            return { success: false, field: "graphics_rendering", error: "Graphics rendering must be Automatic or Software" };
          }
          if (payload.graphics_rendering === "auto") payload.graphics_fallback = null;
        }
        for (const linkKey of ["link_browser", "link_browser_name"] as const) {
          if (!Object.prototype.hasOwnProperty.call(payload, linkKey)) continue;
          const raw = payload[linkKey];
          if (typeof raw !== "string") {
            return { success: false, field: linkKey, error: `Setting '${linkKey}' must be a string` };
          }
          const trimmed = raw.trim();
          if (trimmed.length > 256 || /[\x00-\x1f\x7f]/.test(trimmed)) {
            return { success: false, field: linkKey, error: `Setting '${linkKey}' is invalid` };
          }
          payload[linkKey] = trimmed;
        }
        if (Object.prototype.hasOwnProperty.call(payload, "link_private_window")) {
          const rawPrivate = payload.link_private_window;
          if (typeof rawPrivate === "boolean") {
            payload.link_private_window = rawPrivate;
          } else if (typeof rawPrivate === "string" && (rawPrivate.trim().toLowerCase() === "true" || rawPrivate.trim().toLowerCase() === "false")) {
            payload.link_private_window = rawPrivate.trim().toLowerCase() === "true";
          } else {
            return { success: false, field: "link_private_window", error: "Open in a private window must be true or false" };
          }
        }
        const mergedSettings: Record<string, unknown> = {
          ...readMockSettings(),
          ...payload,
          ...("language" in payload ? { language_notice_seen: true } : {}),
        };
        if (
          Object.prototype.hasOwnProperty.call(payload, "rpgmaker_linux_runner_path") &&
          !Object.prototype.hasOwnProperty.call(payload, "rpgmaker_linux_runner_status")
        ) {
          delete mergedSettings.rpgmaker_linux_runner_status;
        }
        const nextSettings = normalizeMockSettings(mergedSettings);
        writeMockSettings(nextSettings);
        return { success: true, mock: true, ...("language" in payload ? { page_language: mockPageLanguage() } : {}) };
      }
      case "export_library_backup": {
        const options = isRecord(args[0]) ? args[0] : {};
        const sections = Array.isArray(options.sections)
          ? (options.sections as LibraryBackupSection[])
          : [];
        const path = typeof args[1] === "string" && args[1].trim()
          ? args[1].trim().endsWith(".json")
            ? args[1].trim()
            : `${args[1].trim()}.json`
          : "~/wlib-library-export.json";
        return {
          success: true,
          mock: true,
          path,
          // write_library_backup reports the sorted written sections and the
          // number of games it serialised.
          selected_sections: [...sections].sort(),
          game_count: readMockGames().length,
          encrypted: typeof args[2] === "string" && args[2].length > 0,
        };
      }
      case "inspect_library_backup":
        if (String(args[0]).includes("encrypted") && !args[1]) return { success: false, mock: true, error: "Enter the passphrase for this file.", error_code: "passphrase_required" };
        if (String(args[0]).includes("encrypted") && args[1] !== "mock-passphrase") return { success: false, mock: true, error: "The file could not be decrypted.", error_code: "decrypt_failed" };
        return {
          success: true,
          mock: true,
          manifest: {
            format: "wlib.library_migration",
            format_version: 1,
            exported_at: new Date().toISOString(),
            app: { name: "wLib", version: "mock" },
            selected_sections: ["user_state", "launch_config", "launch_targets"],
          },
          available_sections: [
            "metadata",
            "user_state",
            "launch_config",
            "launch_targets",
          ],
          counts: {
            total_games: 0,
            matched_games: 0,
            new_games: 0,
            ambiguous_games: 0,
            removed_games: 2,
            warnings: 1,
          },
          warnings: [
            {
              type: "cover_references",
              scope: "library",
              message:
                "Browser mock preview only. Desktop imports validate real paths and cover references.",
            },
          ],
          ambiguous_games: [],
        };
      case "import_library_backup": {
        const options = isRecord(args[1]) ? args[1] : {};
        const sections = Array.isArray(options.sections)
          ? (options.sections as LibraryBackupSection[])
          : [];
        if (sections.length === 0) {
          return {
            success: false,
            mock: true,
            error: "Select at least one section to import.",
            error_code: "empty_selection",
          };
        }
        return {
          success: true,
          mock: true,
          created: 0,
          deleted: 0,
          updated: 0,
          skipped: 0,
          ambiguous: 0,
          warnings: 0,
          warning_records: [],
          settings_updated: 0,
          selected_sections: sections,
          created_ids: [],
          updated_ids: [],
        };
      }
      case "list_sync_snapshots":
        return {
          success: true,
          mock: true,
          snapshots: [
            { name: "2026-11-06T18-20-00-000000Z.json", created_at: "2026-11-06T18:20:00Z", games: 42, bytes: 81234 },
            { name: "2026-11-02T09-05-00-000000Z.json", created_at: "2026-11-02T09:05:00Z", games: 40, bytes: 79001 },
          ],
        };
      case "restore_sync_snapshot":
        return { success: true, mock: true, created: 0, updated: 2, deleted: 0 };
      case "get_own_covers_amount":
        // Preview helper: set localStorage "wlib-mock-own-covers" to other numbers.
        return { success: true, mock: true, count: 312, bytes: 188743680, paths: 2, ...JSON.parse(localStorage.getItem("wlib-mock-own-covers") || "{}") as object };
      case "get_sync_status":
      case "set_sync_folder":
      case "connect_dropbox":
      case "connect_gdrive":
      case "disconnect_sync":
      case "sync_now":
      case "pause_sync":
      case "resume_sync":
      case "resolve_sync_choice":
      case "set_sync_passphrase":
      case "set_sync_own_covers":
      case "unlock_sync": {
        let stored: LibrarySyncStatus = {};
        try { stored = JSON.parse(localStorage.getItem("wlib-mock-sync") || "{}"); } catch { /* Start with sync off when mock data is invalid. */ }
        const status: LibrarySyncStatus = { success: true, mock: true, state: "off", location: "", folder_path: "", account: "", encrypted: false, last_synced_at: "", last_device: "", last_error: "", signin_error: "", dropbox_available: true, dropbox_unavailable_reason: "", gdrive_available: true, gdrive_unavailable_reason: "", connecting: false, ...stored };
        // Every successful action goes through SyncManager.start_run(), which
        // puts the syncer in "syncing" before it answers; the poll then reads
        // the finished state. connect_* only starts the OAuth round-trip and
        // answers with the sign-in URL instead of a status payload.
        // The pause stays when the same folder is picked again and goes with a
        // new location or a disconnect, like SyncManager._reset_connection.
        if (method === "set_sync_folder" && status.folder_path !== String(args[0])) status.paused = false;
        if (method === "set_sync_folder") Object.assign(status, { state: status.paused ? "paused" : "idle", location: "folder", folder_path: String(args[0]), last_error: "" });
        if (method === "pause_sync" && status.location) Object.assign(status, { paused: true, state: status.state === "syncing" ? "syncing" : "paused" });
        if (method === "resume_sync") Object.assign(status, { paused: false, state: status.location ? "idle" : "off" });
        if (method === "connect_dropbox") Object.assign(status, { state: "idle", paused: false, location: "dropbox", account: "Browser mock account", last_error: "" });
        if (method === "connect_gdrive") Object.assign(status, { state: "idle", paused: false, location: "gdrive", account: "mock@example.com", last_error: "" });
        if (method === "disconnect_sync") Object.assign(status, { state: "off", paused: false, location: "", encrypted: false, account: "", folder_path: "", last_synced_at: "", last_device: "", last_error: "" });
        if (method === "resolve_sync_choice") Object.assign(status, { state: "idle", last_error: "" });
        if (method === "set_sync_passphrase") status.encrypted = args[0] !== null;
        if (method === "set_sync_own_covers") status.covers = args[0] === true
          ? { available: true, on: true, total: 312, waiting: false, checked: true, to_upload: 312, to_download: 0, not_there: 0, problem: "", problem_code: "", paths: [] }
          : { available: true, on: false };
        // A new location starts with the switch off.
        if (["set_sync_folder", "connect_dropbox", "connect_gdrive", "disconnect_sync"].includes(method)) delete status.covers;
        status.covers ??= { available: Boolean(status.location), on: false };
        if (method === "unlock_sync") {
          if (args[0] !== "mock-passphrase") return { ...status, success: false, error: "The file could not be decrypted.", error_code: "decrypt_failed" };
          Object.assign(status, { state: "idle", encrypted: true, last_error: "" });
        }
        localStorage.setItem("wlib-mock-sync", JSON.stringify(status));
        // SyncManager.start_run() only reports a run when a location is set;
        // otherwise status() keeps answering "off".
        // A paused device starts no run (SyncManager.start_run returns status()).
        if (status.location && !status.paused && (["set_sync_folder", "sync_now", "resume_sync", "resolve_sync_choice", "set_sync_passphrase", "unlock_sync"].includes(method) || (method === "set_sync_own_covers" && args[0] === true))) {
          // The run is asynchronous: report "syncing" now and let the stored
          // status settle once the simulated run finishes.
          const running: LibrarySyncStatus = { ...status, state: "syncing", last_error: "" };
          localStorage.setItem("wlib-mock-sync", JSON.stringify(running));
          setTimeout(() => {
            try {
              let finished: LibrarySyncStatus = { ...running };
              const stored = JSON.parse(localStorage.getItem("wlib-mock-sync") || "{}") as LibrarySyncStatus;
              if (stored.state === "syncing") finished = { ...stored, state: stored.paused ? "paused" : "idle", last_synced_at: new Date().toISOString(), last_device: "Browser mock device" };
              localStorage.setItem("wlib-mock-sync", JSON.stringify(finished));
            } catch { /* Ignore storage that vanished with the preview page. */ }
          }, 900);
          return running;
        }
        if (method === "connect_dropbox" || method === "connect_gdrive") {
          // The desktop bridge answers with the sign-in URL it opened; the
          // status the panel renders comes from the next get_sync_status poll.
          return { success: true, mock: true, url: "" };
        }
        return status;
      }
      case "browse_file":
      case "browse_urm_file":
      case "browse_runner_file":
      case "browse_backup_file":
        return "";
      case "browse_archive_file":
        // Preview helper: set localStorage "wlib-mock-browse-archive" to pick a file.
        return localStorage.getItem("wlib-mock-browse-archive") || "";
      case "browse_external_library_file":
        if (args[0] === "gamelist") return "/mock/game-list/tid/Games.fic";
        if (args[0] === "f95zone_library") return "/home/user/Downloads/f95zone-library.json";
        if (args[0] === "lewdcorner_launcher")
          return "/home/user/.local/share/com.lewdcorner.checker/library.json";
        return "";
      case "browse_directory":
        // Preview helper: set localStorage "wlib-mock-browse-directory" to pick a folder.
        return localStorage.getItem("wlib-mock-browse-directory") || "";
      case "browse_attachment_file":
        return "/mock/guide.md";
      // Bridges with no browser-side equivalent. Actions that need no host
      // still answer with the real payload shape so the view flow works;
      // download/install actions explain that they need the desktop app.
      case "open_in_browser":
      case "open_folder":
      case "open_extension_folder":
      case "open_dev_tools":
      case "check_all_updates":
      case "cancel_update_check":
      case "set_auto_check_setting":
      case "download_proton_ge":
      case "install_rpgmaker_dependencies":
      case "install_rpgmaker_rtp":
      case "download_cheat_engine": {
        if (method !== "download_cheat_engine" && mockInstallsRun()) return respondMockRuntimeInstall(method, args);
        // Mocks mirror the real payloads: the actions that need no backend
        // report success, and the ones that download or install runtime
        // software report why they cannot run in a browser.
        if (method === "open_in_browser") {
          const url = String(args[0] || "");
          const kind = args[1] === "download" || args[1] === "account" ? args[1] : "page";
          const checked = validateBookmarkUrl(url);
          if (!checked.ok) return { success: false, mock: true, error: checked.error };
          if (localStorage.getItem("wlib-mock-open-browser-fail") === "1") {
            return {
              success: false,
              mock: true,
              error: "Zen Browser is not installed. Choose another browser in Settings.",
              error_code: "browser_not_installed",
            };
          }
          const globalTarget = globalThis as { __wlibMockOpenInBrowser?: Array<{ url: string; kind: string }> };
          if (!Array.isArray(globalTarget.__wlibMockOpenInBrowser)) {
            globalTarget.__wlibMockOpenInBrowser = [];
          }
          globalTarget.__wlibMockOpenInBrowser.push({ url: checked.url, kind });
          window.open(checked.url, "_blank", "noopener");
          return { success: true, mock: true };
        }
        if (method === "open_folder") return { success: true, mock: true };
        if (method === "open_extension_folder") {
          return {
            success: true,
            mock: true,
            updated: false,
            path: "",
            bundled_version: "",
            installed_version: "",
            reason: "mock",
          };
        }
        if (method === "open_dev_tools") return undefined;
        if (method === "check_all_updates") {
          const refreshInfo = args[1] === true;
          const checkedGames = readMockGames().filter((game) =>
            (refreshInfo ? game.f95_url : hasCheckSource(game)) &&
            (Array.isArray(args[0]) ? args[0].includes(game.id) : !updatesMuted(game)),
          );
          const total = checkedGames.length;
          // A full check (no id list) runs too, so the Updates page can show
          // its checked states; only a completed full check records its time.
          if (total) {
            this._mockUpdateStatus = { running: true, cancelling: false, outcome: "running", error: "", total, checked: 0, current: "", results: [], delay_seconds: 2, refresh_info: refreshInfo };
            setTimeout(() => {
              if (!this._mockUpdateStatus?.running) return;
              let results: BulkUpdateResultItem[] = [];
              if (refreshInfo) {
                // Mirrors the backend: every other F95 game gets a new cover,
                // rating and tag, and reports the old values it replaced.
                const stored = readMockGames();
                const updates = new Map<number, Partial<GameRecord>>();
                results = stored
                  .filter((game) => (game.f95_url || "").trim() && (args[0] as number[]).includes(game.id))
                  .map((game, index) => {
                    const changed = index % 2 === 0;
                    const tags = Array.isArray(game.tags) ? game.tags.join(", ") : game.tags || "";
                    if (changed) {
                      // The thread adds "sandbox". Like core/f95_tags.py: F95 tags
                      // first (minus user removals), then the user-added tags. A
                      // user-added tag is not in the baseline, or is a kept user tag.
                      const split = (value: string) => value.split(",").map((tag) => tag.trim()).filter(Boolean);
                      const key = (tag: string) => tag.toLowerCase();
                      const current = split(tags);
                      const baseline = split(game.f95_tags ?? tags);
                      const kept = game.f95_tags == null ? [] : split(game.user_f95_tags || "");
                      const f95 = [...baseline.filter((tag) => key(tag) !== "sandbox"), "sandbox"];
                      const has = (list: string[], tag: string) => list.some((item) => key(item) === key(tag));
                      const added = current.filter((tag) => !has(baseline, tag) || has(kept, tag));
                      const merged = [
                        ...f95.filter((tag) => !has(baseline, tag) || has(current, tag)),
                        ...added.filter((tag) => !has(f95, tag)),
                      ];
                      const newKept = added.filter((tag) => has(f95, tag));
                      updates.set(game.id, {
                        cover_image_path: `https://example.com/refreshed-${game.id}.jpg`,
                        rating: "4.6/5 (120 reviews)",
                        rating_count: 120,
                        rating_updated_at: new Date().toISOString(),
                        tags: merged.join(", "),
                        f95_tags: f95.join(", "),
                        user_f95_tags: newKept.join(", "),
                      });
                    }
                    return {
                      id: game.id, title: game.title, current_version: game.version || "", latest_version: game.version || "",
                      has_update: false, error: "", error_code: "",
                      info_changed: changed,
                      previous: changed
                        ? { cover_image_path: game.cover_image_path || "", rating: game.rating || "", rating_count: game.rating_count ?? null, rating_updated_at: game.rating_updated_at || "", tags, f95_tags: game.f95_tags ?? null, user_f95_tags: game.user_f95_tags || "" }
                        : {},
                    };
                  });
                localStorage.setItem("wlib-mock-games", JSON.stringify(stored.map((game) => ({ ...game, ...updates.get(game.id) }))));
              }
              // Preview of failed checks: with "wlib-mock-update-errors" = "1",
              // the first games fail with the backend's real error texts and
              // the rest are read. A re-check of chosen games (an id list) works.
              let outcome: "completed" | "failed" = "completed";
              let error = "";
              let showErrors = false;
              try { showErrors = localStorage.getItem("wlib-mock-update-errors") === "1"; } catch { /* No storage: no preview errors. */ }
              if (!refreshInfo) {
                const failures: Pick<BulkUpdateResultItem, "error" | "error_code" | "browser_fallback">[] = [
                  { error: "Rate limited by F95Zone; try again later.", error_code: "rate_limited" },
                  { error: "Thread not found; it may have been deleted or moved", error_code: "not_found" },
                  { error: "Login is required to access this thread. The wLib browser extension is not connected; keep the browser where it is installed open and try again.", error_code: "login_required", browser_fallback: "unavailable" },
                  { error: "[Errno -3] Temporary failure in name resolution", error_code: "network_error" },
                ];
                if (Array.isArray(args[0]) || !showErrors) failures.length = 0;
                results = checkedGames.map((game, index) => ({
                  id: game.id, title: game.title, current_version: game.version || "", latest_version: index < failures.length ? "" : game.latest_version || game.version || "",
                  archived: isArchived(game), checks_off: !!game.update_checks_off, newly_finished: false, newly_abandoned: false,
                  has_update: index >= failures.length && hasAvailableUpdate(game), error: "", error_code: "",
                  ...(failures[index] ?? {}),
                }));
                recordMockUpdateChecks(results);
                if (results.some((result) => result.error)) {
                  outcome = "failed";
                  error = "Some games could not be checked; see results for details";
                }
              }
              this._mockUpdateStatus = { ...this._mockUpdateStatus, running: false, outcome, error, checked: total, results };
              if (!refreshInfo && !Array.isArray(args[0])) {
                try { localStorage.setItem("wlib-mock-last-update-check", new Date().toISOString()); } catch { /* Preview just forgets it. */ }
              }
            }, refreshInfo ? 7000 : 3000);
          }
          return { success: true, mock: true, total, delay_seconds: 2 };
        }
        if (method === "set_auto_check_setting") {
          try { localStorage.setItem("wlib-mock-auto-check", String(args[0])); } catch { /* Preview just forgets the choice. */ }
        }
        if (method === "cancel_update_check" || method === "set_auto_check_setting") {
          if (method === "cancel_update_check" && this._mockUpdateStatus) this._mockUpdateStatus = { ...this._mockUpdateStatus, running: false, outcome: "cancelled" };
          return { success: true, mock: true };
        }
        const reason =
          method === "download_proton_ge"
            ? "GE-Proton downloads require the desktop app runtime."
            : method === "install_rpgmaker_dependencies"
              ? "Runtime dependency installs require the desktop app runtime."
              : method === "install_rpgmaker_rtp"
                ? "RPG Maker RTP installs require the desktop app runtime."
                : "Cheat Engine downloads require the desktop app runtime.";
        return { success: false, mock: true, error: reason };
      }
      case "detect_external_library": {
        const source = typeof args[0] === "string" ? args[0] : "";
        if (source === "f95zone_library") {
          const checked = [
            "/home/user/Downloads/f95zone-library.json",
            "/home/user/Documents/f95zone-library.json",
          ];
          const notFound = localStorage.getItem("wlib-mock-f95zone-library") === "not-found";
          return {
            success: true,
            mock: true,
            source,
            path: notFound ? "" : checked[0],
            checked,
          };
        }
        if (source === "lewdcorner_launcher") {
          const checked = [
            "/home/user/.local/share/com.lewdcorner.checker/library.json",
          ];
          const notFound =
            localStorage.getItem("wlib-mock-lewdcorner-launcher") === "not-found";
          return {
            success: true,
            mock: true,
            source,
            path: notFound ? "" : checked[0],
            checked,
          };
        }
        return { success: true, mock: true, source, path: "", checked: [] };
      }
      case "inspect_external_library": {
        const source = typeof args[0] === "string" ? args[0] : "";
        const gameList = source === "gamelist";
        if (source === "f95zone_library") {
          const unusable =
            localStorage.getItem("wlib-mock-f95zone-library") === "unusable-folder" ? 1 : 0;
          return {
            success: true,
            mock: true,
            source,
            schema_version: "1.9.17",
            available_sections: ["metadata", "user_state", "executable_paths"],
            counts: {
              total_games: 26,
              matched_games: 0,
              new_games: 26,
              wishlist_games: 25,
              ambiguous_games: 0,
              skipped_no_identity: 0,
              skipped_unreadable: 0,
              unusable_folders: unusable,
              dropped_paths: 0,
              warnings: 0,
            },
            warnings: [],
            ambiguous_games: [],
          };
        }
        if (source === "lewdcorner_launcher") {
          return {
            success: true,
            mock: true,
            source,
            schema_version: "1",
            available_sections: ["metadata", "user_state", "executable_paths"],
            counts: {
              total_games: 6,
              matched_games: 1,
              new_games: 5,
              wishlist_games: 3,
              ambiguous_games: 0,
              covers_to_copy: 0,
              covers_to_fill: 0,
              skipped_no_identity: 0,
              skipped_unreadable: 0,
              unusable_folders: 1,
              dropped_paths: 0,
              warnings: 0,
            },
            warnings: [],
            ambiguous_games: [],
          };
        }
        return {
          success: true,
          mock: true,
          source,
          schema_version: gameList ? "hyperfile-7/2456" : "",
          available_sections: ["metadata", "user_state", "executable_paths", "launch_targets", ...(source === "playnite" ? ["covers"] : [])],
          counts: {
            ...(source === "playnite" ? { covers_to_copy: 2, covers_to_fill: 2 } : {}),
            total_games: gameList ? 49 : source === "playnite" ? 147 : 0,
            matched_games: 0,
            new_games: gameList ? 49 : source === "playnite" ? 146 : 0,
            ambiguous_games: 0,
            skipped_no_identity: source === "playnite" ? 1 : 0,
            skipped_unreadable: gameList ? 1 : 0,
            dropped_paths: source === "playnite" ? 1 : 0,
            warnings: gameList ? 0 : 1,
          },
          warnings: gameList ? [] : [
            {
              type: "cover_references",
              scope: "library",
              message:
                "Browser mock preview only. Desktop imports validate real paths and cover references.",
            },
          ],
          ambiguous_games: [],
        };
      }
      case "import_external_library": {
        const source = typeof args[0] === "string" ? args[0] : "";
        const options = isRecord(args[2]) ? args[2] : {};
        const sections = Array.isArray(options.sections)
          ? (options.sections as LibraryBackupSection[])
          : [];
        if (source === "f95zone_library") {
          const includeNotInstalled = options.include_not_installed !== false;
          const created = includeNotInstalled ? 26 : 1;
          const wishlistGames = includeNotInstalled ? 25 : 0;
          const skippedNotInstalled = includeNotInstalled ? 0 : 25;
          const unusable =
            localStorage.getItem("wlib-mock-f95zone-library") === "unusable-folder" ? 1 : 0;
          return {
            success: true,
            mock: true,
            created,
            deleted: 0,
            updated: 0,
            skipped: skippedNotInstalled,
            ambiguous: 0,
            warnings: 0,
            warning_records: [],
            settings_updated: 0,
            selected_sections: sections,
            created_ids: Array.from({ length: created }, (_, index) => 9000 + index),
            updated_ids: [],
            skipped_no_identity: 0,
            skipped_unreadable: 0,
            skipped_not_installed: skippedNotInstalled,
            wishlist_games: wishlistGames,
            unusable_folders: unusable,
            dropped_paths: 0,
            metadata_check: "started" as const,
            source,
            schema_version: "1.9.17",
          };
        }
        if (source === "lewdcorner_launcher") {
          const includeNotInstalled = options.include_not_installed !== false;
          const created = includeNotInstalled ? 5 : 2;
          const wishlistGames = includeNotInstalled ? 3 : 0;
          const skippedNotInstalled = includeNotInstalled ? 0 : 3;
          return {
            success: true,
            mock: true,
            created,
            deleted: 0,
            updated: 1,
            skipped: skippedNotInstalled,
            ambiguous: 0,
            warnings: 0,
            warning_records: [],
            settings_updated: 0,
            selected_sections: sections,
            created_ids: Array.from({ length: created }, (_, index) => 9500 + index),
            updated_ids: [1],
            skipped_no_identity: 0,
            skipped_unreadable: 0,
            skipped_not_installed: skippedNotInstalled,
            wishlist_games: wishlistGames,
            unusable_folders: 1,
            dropped_paths: 0,
            metadata_check: "started" as const,
            source,
            schema_version: "1",
          };
        }
        if (sections.length === 0) {
          return {
            success: false,
            mock: true,
            error: "Select at least one section to import.",
            error_code: "empty_selection",
          };
        }
        return {
          success: true,
          mock: true,
          created: 0,
          deleted: 0,
          updated: 0,
          skipped: 0,
          ambiguous: 0,
          warnings: 0,
          warning_records: [],
          settings_updated: 0,
          selected_sections: sections,
          created_ids: [],
          updated_ids: [],
          skipped_no_identity: 0,
          skipped_unreadable: source === "gamelist" ? 1 : 0,
          skipped_not_installed: 0,
          wishlist_games: 0,
          unusable_folders: 0,
          dropped_paths: 0,
          metadata_check: "none" as const,
          source,
          schema_version: source === "gamelist" ? "hyperfile-7/2456" : "",
        };
      }
      case "lookup_lc_partner": {
        const rawUrl = String(args[0] || "").trim();
        if (mockAddGameCase() === "not-in-catalog") return {};
        const answer = mockLcPartnerLookup(rawUrl);
        return mockAddGameCase() === "slow-lookup"
          ? new Promise((resolve) => setTimeout(() => resolve(answer), 3000))
          : answer;
      }
      case "lookup_thread_details": {
        if (!/^https?:\/\/(?:www\.)?f95zone\.to\/threads\/(?:[^/]+\.)?\d+(?:\/|$)/i.test(String(args[0] || ""))) {
          return { success: false, error: "A valid F95Zone thread URL is required." };
        }
        return { success: true, mock: true, title: "Eternum", version: "0.8", creator: "Caribdis", engine: "Ren'Py", cover_image: "", tags: ["3d"] };
      }
      case "list_library_folders": {
        const settings = readMockSettings();
        return settings.library_folders.map((path) => ({ path, is_default: path === settings.library_folder, available: true, free_bytes: 500 * 1024 ** 3 }));
      }
      case "preview_install_destination": {
        const options = isRecord(args[0]) ? args[0] : {};
        const { destination, pattern } = mockInstallDestination(options);
        const oldFolder = String(options.old_folder || "").replace(/[/\\]+$/, "");
        const targetId = typeof options.target_id === "number" ? options.target_id : null;
        const adding = options.mode === "version" || options.mode === "part";
        const canKeep = !adding && targetId === null && !!oldFolder && !!destination && destination.replace(/[/\\]+$/, "") !== oldFolder;
        const gameId = typeof options.game_id === "number" ? options.game_id : null;
        const game = gameId !== null ? readMockGames().find((entry) => entry.id === gameId) : undefined;
        let replacesModFolder = !adding && !!game;
        if (replacesModFolder && targetId !== null && game) {
          const chosen = readMockLaunchTargets().find((t) => t.game_id === gameId && t.id === targetId && !t.version_kind);
          const gameDir = String(game.exe_path || "").split(/[/\\]/).slice(0, -1).join("/");
          const chosenDir = String(chosen?.exe_path || "").split(/[/\\]/).slice(0, -1).join("/");
          replacesModFolder = Boolean(chosen && gameDir && chosenDir === gameDir);
        }
        return {
          destination,
          engine_pending: !adding && pattern.includes("{engine}") && !String(options.engine || "").trim(),
          can_keep_old_version: canKeep,
          mismatched_mods: replacesModFolder
            ? this._mockGameMods.mismatchedEnabledMods(game, String(options.version || ""))
            : [],
          part_name_problem: options.mode === "part" && game
            ? mockPartNameProblem(game, readMockLaunchTargets().filter((t) => t.game_id === game.id), options.part_name, options.installed_part_name)
            : "",
        };
      }
      case "get_update_download_links": {
        const game = readMockGames().find(item => item.id === args[0]);
        if (!game) return {success:false, error:"Game not found"};
        const mockSettings = readMockSettings();
        const offered = downloadSites(game, { lc_plus: mockSettings.lc_plus, sites_off: mockSettings.effective_sources_off });
        // One ranking for the picker and Download selected (configure-game-download-sources).
        const {sites, ranking} = mockRankSites(game, offered);
        const site = args[1] || ranking.recommended || "";
        const option = sites.find(item => item.site === site);
        const shown = option?.review ? {code: option.review, message: option.review_message || ""} : null;
        if (!option) return {success:false, sites, ranking, review:null, error:"This game has no available thread for downloads"};
        const decision = {sites, ranking, review:shown};
        if (site === "dlsite" || site === "ryuugames") {
          return {success:true, site, ...decision, version:"", archive_password:"", changelog:null, builds:[{
            label:site === "dlsite" ? "Your DLsite purchase" : "Ryuugames post", section:"", platform:"windows", kind:"full",
            mirrors:[{link_id:`mock-${site}-purchase`,host:site === "dlsite" ? "dlsite" : "pixeldrain",label:site === "dlsite" ? "DLsite (2 files)" : "Pixeldrain",part:"",split:false,in_app:true}],
          }]};
        }
        const prefix = site === "lc" ? "mock-lc" : "mock";
        const pickerChangelog = this._mockChangelogView(game, site === "lc" ? "lc" : "f95");
        // "wlib-mock-thread-sections" = "on": a thread with every picker group.
        // Use it with a wishlisted game in "wlib-mock-games" (no exe_path) to see
        // the "Install the game first" line instead of Additional files.
        if (localStorage.getItem("wlib-mock-thread-sections") === "parts") {
          return {success:true, site, ...decision, version:option.version || "S3 v0.19", archive_password:"", changelog:pickerChangelog, builds:mockPartBuilds(prefix)};
        }
        if (localStorage.getItem("wlib-mock-thread-sections") === "on") {
          return {success:true, site, ...decision, version:option.version || "v1.2", archive_password:"", changelog:pickerChangelog, builds:mockSectionBuilds(prefix)};
        }
        return {success:true, site, ...decision, version:option.version || "v1.2", archive_password:"f95zone", changelog:pickerChangelog, builds:[{
          // Listed first, as a post with an "Old Versions" spoiler above the current links would be.
          label:"Win", section:"Old Versions", platform:"windows", kind:"old",
          mirrors:[{link_id:`${prefix}-old-mega`,host:"mega",label:"MEGA",part:"",split:false,in_app:true}],
        }, {
          label:"Windows/Linux", section:"", platform:"windows/linux", kind:"full",
          mirrors:[
            {link_id:`${prefix}-pixeldrain`,host:"pixeldrain",label:"Pixeldrain",part:"",split:false,in_app:true},
            {link_id:`${prefix}-${site === "lc" ? "buzzheavier" : "gofile"}`,
             host:site === "lc" ? "buzzheavier" : "gofile",label:site === "lc" ? "Buzzheavier" : "Gofile",part:"",split:false,in_app:site === "lc"},
          ],
        },
        // "wlib-mock-thread-mods" = "extras": an "Uncensor Patch" in the download
        // area and a "Walkthrough Mod" under a Mods heading, for "Get mod from thread".
        ...(localStorage.getItem("wlib-mock-thread-mods") === "extras" ? [{
          label:"Uncensor Patch", section:"", platform:"unknown", kind:"patch",
          mirrors:[{link_id:`${prefix}-mod-uncensor-pixeldrain`,host:"pixeldrain",label:"Pixeldrain",part:"",split:false,in_app:true}],
        }, {
          label:"Walkthrough Mod", section:"Mods", platform:"unknown", kind:"extra",
          mirrors:[{link_id:`${prefix}-mod-walkthrough-attachment`,host:"f95",label:"F95 attachment",part:"",split:false,in_app:false}],
        }] : [])]};
      }
      case "get_game_changelog": {
        const game = readMockGames().find(item => item.id === args[0]);
        if (!game) return {success:false, code:"not_found", error:"Game not found"};
        const site = args[1] === "lc" ? "lc" : args[1] === "f95" ? "f95" : "";
        if (!site) return {success:false, code:"invalid_site", error:"Changelog is only available for F95Zone and LewdCorner threads"};
        const mode = localStorage.getItem("wlib-mock-changelog") || "";
        const installed = game.exe_path ? (game.version || "") : "";
        const latest = game.latest_version || "";
        const respond = () => {
          if (mode === "fail_once") {
            const key = `${game.id}:${site}`;
            if (!this._mockChangelogFailures.has(key)) {
              this._mockChangelogFailures.add(key);
              return {success:false, site, installed, latest, code:"scraper_error", error:"Temporary network failure"};
            }
          }
          if (mode === "signed_out") {
            return {
              success:false, site, installed, latest,
              code: site === "lc" ? "lc_login_required" : "login_required",
              error: site === "lc" ? "Sign in to LewdCorner in your browser" : "Sign in to F95Zone in your browser",
            };
          }
          if (mode === "no_extension") {
            return {
              success:false, site, installed, latest,
              code: site === "lc" ? "lc_extension_unavailable" : "extension_unavailable",
              error: site === "lc"
                ? "Open a browser with the wLib extension and turn on its LewdCorner switch"
                : "Open a browser with the wLib extension",
            };
          }
          if (mode === "rate_limited") {
            return {success:false, site, installed, latest, code:"rate_limited", error:"Rate limited by F95Zone; try again in 45 seconds"};
          }
          if (mode === "error") {
            return {success:false, site, installed, latest, code:"scraper_error", error:"Could not read the changelog"};
          }
          const view = this._mockChangelogView(game, site);
          return {success:true, site, installed, latest, changelog:view};
        };
        const delayMatch = /^delay(?::(\d+))?$/.exec(mode);
        if (delayMatch) {
          const ms = Number(delayMatch[1] || "250");
          return new Promise(resolve => setTimeout(() => resolve(respond()), ms));
        }
        return respond();
      }
      case "close_update_download_links":
        return {success:true};
      case "start_update_download": {
        const gameId = Number(args[0]);
        if (this._mockRunningGames.has(gameId)) return {success:false,error:"Close the game before downloading an update"};
        const link = String(args[1]);
        if (link === "mock-dlsite-purchase") {
          // `check_dlsite_access()`: the sign-in is checked again before queueing.
          const lost = mockDlsiteAccessError();
          if (lost) return {success:false, error:lost};
          return this._mockDownloads.add("host", gameId, "", {site:"dlsite",label:"Your DLsite purchase",section:"",platform:"windows",host:"dlsite",part:""}, typeof args[2] === "string" ? args[2] : null);
        }
        const site: DownloadSite = link.startsWith("mock-lc-") ? "lc" : "f95";
        const host = link.endsWith("-buzzheavier") ? "buzzheavier" : link.endsWith("-mega") ? "mega" : "pixeldrain";
        return this._mockDownloads.add("host", gameId, "v1.2", {site,label:"Windows/Linux",section:"",platform:"windows/linux",host,part:"",archive_password:"f95zone"}, typeof args[2] === "string" ? args[2] : null);
      }
      case "start_mod_download":
      case "open_mod_download_in_browser": {
        const gameId = Number(args[0]);
        const link = String(args[1]);
        const site: DownloadSite = link.startsWith("mock-lc-") ? "lc" : "f95";
        const label = MOCK_EXTRA_LABELS.find(([key]) => link.includes(`-extra-${key}-`))?.[1]
          ?? (link.includes("-mod-walkthrough-") ? "Walkthrough Mod" : "Uncensor Patch");
        const host = link.split("-").at(-1) || "pixeldrain";
        const game = readMockGames().find((entry) => entry.id === gameId);
        return this._mockDownloads.add(method === "start_mod_download" ? "host" : "browser", gameId, game?.latest_version || game?.version || "v1.2",
          {site,label,section:label === "Walkthrough Mod" ? "Mods" : "",platform:"unknown",host,part:"",purpose:"mod"}, typeof args[2] === "string" && args[2] ? args[2] : null);
      }
      case "get_download_queue":
        return this._mockDownloads.status(args[0] === true);
      case "get_download_roots_status":
        return this._mockDownloads.rootsStatus();
      case "forget_download_root":
        return this._mockDownloads.forgetRoot(args[0]);
      case "reorder_downloads":
      case "start_download_now":
      case "pause_download":
      case "resume_download":
      case "pause_all_downloads":
      case "resume_all_downloads":
      case "retry_download":
      case "remove_download":
      case "resume_downloads_now":
        return this._mockDownloads.command(method, args);
      case "open_update_download_in_browser": {
        const game = readMockGames().find((entry) => entry.id === Number(args[0]));
        if (!game || isInstalled(game)) return {success:true,mock:true};
        const link = String(args[1]);
        const site: DownloadSite = link.startsWith("mock-lc-") ? "lc" : "f95";
        const host = link.split("-").at(-1) || "gofile";
        const replaces = typeof args[2] === "string" && args[2] ? args[2] : null;
        return this._mockDownloads.add("browser", game.id, game.latest_version || "v1.2", {site,host,archive_password:"f95zone"}, replaces);
      }
      case "answer_browser_download":
      case "choose_browser_download_file":
      case "reopen_browser_download":
        return this._mockDownloads.browserCommand(method, args[0], args[1]);
      case "inspect_archive": {
        const fileName = String(args[0]).split(/[/\\]/).pop() || "";
        if (/\.(apk|sh|txt)$/i.test(fileName)) {
          return { success: false, error: "wLib cannot install this file type. Choose an archive (.zip, .7z, .rar or tar) or a single game file (.exe, .swf, .jar, .AppImage, .html or .htm).", error_code: "file_type" };
        }
        const singleFile = /\.(exe|swf|jar|appimage|html?)$/i.test(fileName) && !/\.part\d+\.exe$/i.test(fileName);
        const stem = fileName.replace(/\.(exe|swf|jar|appimage|html?|zip|7z|rar|tar|tar\.gz|tgz|tar\.bz2|tbz2?|tar\.xz|txz)$/i, "");
        const versionMatch = stem.match(/[-_ ]v?(\d[\d._]*[a-z]?)$/i);
        const guessedVersion = versionMatch?.[1] ? versionMatch[1].replace(/_/g, ".") : "";
        const guessedTitle = (versionMatch ? stem.slice(0, versionMatch.index) : stem).replace(/[_-]+/g, " ").trim() || stem;
        const settings = readMockSettings();
        const gameId = typeof args[1] === "number" ? args[1] : null;
        const game = gameId !== null ? readMockGames().find((entry) => entry.id === gameId) : undefined;
        const targetId = typeof args[2] === "number" ? args[2] : null;
        const gameTargets = readMockLaunchTargets().filter((t) => t.game_id === gameId);
        const chosen = gameTargets.find((t) => t.id === targetId);
        if (targetId !== null && !chosen) return { success: false, error: "The launch target does not belong to this game." };
        if (targetId !== null && chosen?.version_kind && chosen.version_kind !== "part") return { success: false, error: "Version targets cannot be replaced by an update." };
        const oldFolder = (chosen?.exe_path || game?.exe_path || "").split(/[/\\]/).slice(0, -1).join("/");
        const matches = settings.library_folders.filter((p) => oldFolder === p || oldFolder.startsWith(`${p.replace(/[/\\]+$/, "")}/`)).sort((a, b) => b.length - a.length);
        const folder = typeof args[3] === "string" && args[3] ? args[3] : matches[0] || settings.library_folder;
        const ownTargets = [...gameTargets.filter((t) => t.id !== targetId), ...(targetId !== null && game ? [{ label: game.default_target_label?.trim() || "Default", exe_path: game.exe_path }] : [])];
        // Mirrors inspect_archive: the archive name is the primary guess, the
        // stored game only fills blanks (and overwrites the version when it has
        // a known latest_version).
        const title = guessedTitle || (game?.title ?? "");
        const { part, current: partCurrent, plan: partPlan } = mockPartPlan(game, gameTargets, stem, args[4], args[5]);
        const version = game?.latest_version?.trim() && (!part || partCurrent) ? game.latest_version : guessedVersion;
        const creator = game?.developer ?? "";
        const engine = game?.engine ?? "";
        // build_destination substitutes the pattern tokens and drops segments
        // that end up empty, falling back to the title.
        const pattern = settings.library_folder_pattern || DEFAULT_MOCK_SETTINGS.library_folder_pattern;
        const segments = pattern
          .split(/[/\\]+/)
          .map((part) => part
            .replace("{creator}", creator)
            .replace("{title}", title)
            .replace("{version}", version)
            .replace("{engine}", engine)
            .replace(/\{[^{}]*\}/g, "")
            .trim())
          .filter(Boolean);
        const destination = folder
          ? `${folder.replace(/[/\\]+$/, "")}/${(segments.length ? segments : [title || "game"]).join("/")}`
          : "";
        const archiveFormat = /\.7z$/i.test(fileName) ? "7z" : /\.rar$/i.test(fileName) ? "rar" : "zip";
        const toolError = archiveFormat === "7z"
          ? "Install 7-Zip (7z) or bsdtar to extract .7z archives."
          : archiveFormat === "rar"
            ? "Install unrar, 7-Zip with RAR support, or bsdtar to extract .rar archives."
            : "";
        const canKeepOldVersion =
          targetId === null &&
          !!oldFolder &&
          !!destination &&
          destination.replace(/[/\\]+$/, "") !== oldFolder.replace(/[/\\]+$/, "");
        const prevKeepLimit = settings.previous_versions_keep;
        const keptTargetsSorted = gameTargets
          .filter((t) => t.version_kind === "kept")
          .sort((a, b) => (a.created_at || "").localeCompare(b.created_at || "") || a.id - b.id);
        const pruneCount =
          gameId !== null && targetId === null && typeof prevKeepLimit === "number"
            ? Math.max(0, keptTargetsSorted.length + 1 - prevKeepLimit)
            : 0;
        const openTrialTarget =
          gameId !== null && targetId === null && game
            ? findOpenMockUpdateTrialTarget(game.exe_path || "", gameTargets)
            : null;
        const pruneVersions = keptTargetsSorted.slice(0, pruneCount).map((t) => ({
          id: t.id,
          label: t.label,
          version: t.version || "",
          exe_path: t.exe_path,
          install_root: t.install_root || t.exe_path.split(/[/\\]/).slice(0, -1).join("/"),
          is_update_trial: Boolean(openTrialTarget && t.id === openTrialTarget.id),
        }));
        const gameDir = String(game?.exe_path || "").split(/[/\\]/).slice(0, -1).join("/");
        const replacesModFolder = Boolean(game && gameDir && (targetId === null || oldFolder === gameDir));
        return {
          success: true,
          mock: true,
          title,
          version,
          creator,
          engine,
          // Preview helper: "wlib-mock-source-kind" = "folder" for a finished torrent.
          source_kind: singleFile ? "file" : localStorage.getItem("wlib-mock-source-kind") === "folder" ? "folder" : "archive",
          // Preview helper: "wlib-mock-source-hints" lists hint codes (installer, self_extractor, needs_files).
          source_hints: singleFile ? (localStorage.getItem("wlib-mock-source-hints") || "").split(" ").filter(Boolean) : [],
          downloaded_by_wlib: false,
          browser_file: this._mockDownloads.jobs.some(job => job.kind === "browser" && job.details.archive_path === args[0]),
          engine_pending: pattern.includes("{engine}") && !engine.trim(),
          destination,
          tool_error: toolError,
          old_folder: oldFolder,
          library_folder: folder,
          own_targets_inside: ownTargets.filter((t) => oldFolder && t.exe_path.startsWith(`${oldFolder}/`)).map((t) => t.label),
          outside_library_folders: !!oldFolder && matches.length === 0,
          suggested_library_folder: oldFolder && matches.length === 0 ? oldFolder.split("/").slice(0, -1).join("/") : "",
          removable: !!game,
          remove_reason: game ? "" : "No previous install.",
          can_keep_old_version: canKeepOldVersion,
          old_version_default: settings.update_old_version,
          prune_versions: pruneVersions,
          mismatched_mods: replacesModFolder ? this._mockGameMods.mismatchedEnabledMods(game, version) : [],
          file_version: guessedVersion,
          latest_version: game?.latest_version ?? "",
          part_name: part,
          part_current: partCurrent,
          part_plan: partPlan,
        };
      }
      case "get_added_game_files":
        return mockAddedGameFiles(args[1]);
      case "cancel_archive_install":
        if (!this._mockArchiveStatus.running) return { success: false, mock: true, error: "No install is running.", error_code: "not_running" };
        this._mockArchiveStatus = { ...this._mockArchiveStatus, stage: "cancelling", measured: false, cancellable: false };
        return { success: true, mock: true };
      case "install_archive": {
        // Like the backend, answer only when the install ends; the dialog
        // polls get_archive_install_status meanwhile.
        const options = isRecord(args[0]) ? args[0] : {};
        if (options.game_id == null && options.ownership != null && !parseOwnership(options.ownership)) {
          return { success: false, error: "Ownership must be owned, wishlist, or unknown", error_code: "invalid_ownership" };
        }
        const chosen = checkMockNewGameCollections(options.game_id == null ? options.collections : null);
        if (chosen.problem) return chosen.problem;
        const total = 300 * 1024 ** 2;
        if (/ambiguous/i.test(String(options.archive_path || "")) && !options.exe_relpath) {
          // Mimics an update whose archive holds launch files but no clear pick.
          return {
            success: false,
            mock: true,
            error: "No launchable file could be picked automatically. Choose the file to launch.",
            error_code: "no_launcher_chosen",
            launch_candidates: ["PC/Game/Game.exe", "Mac/Game/Game.sh"],
          };
        }
        this._mockArchiveStatus = { running: true, stage: options.source_kind === "file" || options.source_kind === "folder" ? "copying" : "extracting", done: 0, total, measured: true, cancellable: true };
        const installMods = localStorage.getItem("wlib-mock-install-mods") ?? "";
        return new Promise((resolve) => {
          let step = 0;
          const tick = () => {
            if (this._mockArchiveStatus.stage === "cancelling") {
              this._mockArchiveStatus = { running: false, stage: "cancelled", done: 0, total: 0, cancellable: false };
              resolve({ success: false, mock: true, error: "The install was cancelled. Nothing was changed.", error_code: "install_cancelled" });
              return;
            }
            step += 1;
            if (step < 5) {
              this._mockArchiveStatus = { ...this._mockArchiveStatus, done: Math.round((total * step) / 5) };
              setTimeout(tick, 600);
              return;
            }
            this._mockArchiveStatus = { running: false, stage: "done", done: total, total, cancellable: false };
            let gameId = typeof options.game_id === "number" ? options.game_id : 9001;
            let coverError = "";
            if (options.game_id == null && options.dropped_cover_stage) {
              const games = readMockGames();
              gameId = Math.max(9000, ...games.map(game => game.id)) + 1;
              localStorage.setItem("wlib-mock-games", JSON.stringify([...games, {
                id: gameId, title: options.title, exe_path: options.archive_path, version: options.version,
                developer: options.creator, engine: options.engine, ownership: options.ownership ?? "owned",
                collections: chosen.names,
              }]));
              coverError = saveMockDraftCover(options.dropped_cover_stage, gameId, false);
            }
            if (options.mode === "version") {
              const label = String(options.version_name || "").trim();
              if (!label || !readMockGames().some(game => game.id === gameId && game.exe_path)) {
                resolve({ success: false, error: "Choose an installed game and enter a version name." });
                return;
              }
              const { destination } = mockInstallDestination(options);
              if (options.expected_destination && options.expected_destination !== destination) {
                resolve({ success: false, error: "The destination changed. Review the new folder and install again." });
                return;
              }
              const targets = readMockLaunchTargets();
              const now = new Date().toISOString();
              const target: LaunchTarget = {
                id: Math.max(100, ...targets.map(item => item.id)) + 1,
                game_id: gameId, label, version: String(options.version || ""),
                version_kind: "installed", install_root: destination,
                exe_path: `${destination}/${options.exe_relpath || "Game.exe"}`,
                sort_order: targets.filter(item => item.game_id === gameId).length,
                created_at: now, updated_at: now,
              };
              writeMockLaunchTargets([...targets, target]);
              window.dispatchEvent(new Event("wlib-refresh-library"));
              resolve({ success: true, game_id: gameId, destination, exe_path: target.exe_path,
                installed_target: target, removed_old: false, unmoved_targets: [] });
              return;
            }
            if (options.mode === "part") {
              const game = readMockGames().find((entry) => entry.id === gameId);
              const gameTargets = readMockLaunchTargets().filter((entry) => entry.game_id === gameId);
              const problem = game ? mockPartNameProblem(game, gameTargets, options.part_name, options.installed_part_name) : "Choose an installed game.";
              const { destination } = mockInstallDestination(options);
              if (!game || problem || (options.expected_destination && options.expected_destination !== destination)) {
                resolve({ success: false, error: problem || "The destination changed. Review the new folder and install again." });
                return;
              }
              const exePath = `${destination}/${options.exe_relpath || "Game.exe"}`;
              const added = addMockPart(game, {
                name: String(options.part_name).trim(), installedName: String(options.installed_part_name || ""), exePath,
                version: String(options.version || ""), installRoot: destination,
                current: options.part_current === true, makeDefault: options.make_default === true,
              });
              window.dispatchEvent(new Event("wlib-refresh-library"));
              resolve({ success: true, game_id: gameId, destination, exe_path: exePath, installed_target: added, removed_old: false, unmoved_targets: [] });
              return;
            }
            const oldVersionChoice =
              typeof options.old_version === "string" && options.old_version
                ? options.old_version
                : options.remove_old === true
                  ? "remove"
                  : "leave";
            const keepingOld = oldVersionChoice === "keep" || oldVersionChoice === "try";
            let keptVersionTarget: LaunchTarget | null = null;
            let prunedVersions: Array<{ id: number; label: string; version: string; exe_path: string; install_root: string }> = [];
            let installedDestination = "";
            let installedExe = String(options.archive_path || "");
            const replacedVersion = readMockGames().find((entry) => entry.id === options.game_id)?.version ?? "";
            const keptFiles = typeof options.game_id === "number"
              ? mockKeptFiles(options.target_id, options.keep_added_files, replacedVersion)
              : {};
            if (typeof options.game_id === "number" && options.target_id == null) {
              const games = readMockGames();
              const existingGame = games.find((entry) => entry.id === options.game_id);
              if (existingGame && existingGame.exe_path) {
                const { destination } = mockInstallDestination(options);
                installedDestination = destination;
                installedExe = `${destination}/${options.exe_relpath || "Game.exe"}`;
                const allTargets = readMockLaunchTargets();
                const gameTargets = allTargets.filter((item) => item.game_id === existingGame.id);
                const openTrial = findOpenMockUpdateTrialTarget(existingGame.exe_path, gameTargets);
                const newVer = String(options.version || existingGame.version || "").trim();
                const nextGames = games.map((entry) =>
                  entry.id === existingGame.id
                    ? { ...entry, exe_path: installedExe, version: newVer, default_launch_mode: "" as const }
                    : entry,
                );
                localStorage.setItem("wlib-mock-games", JSON.stringify(nextGames));
                if (keepingOld) {
                  const nextId = Math.max(100, ...allTargets.map((item) => item.id)) + 1;
                  const oldVer = (existingGame.version || "").trim();
                  const oldDir = existingGame.exe_path.split(/[/\\]/).slice(0, -1).join("/");
                  const nowIso = new Date().toISOString();
                  keptVersionTarget = {
                    id: nextId,
                    game_id: existingGame.id,
                    label: oldVer ? (oldVer.startsWith("v") || oldVer.startsWith("V") ? `v${oldVer.slice(1)}` : `v${oldVer}`) : "Previous version",
                    exe_path: existingGame.exe_path,
                    sort_order: gameTargets.length,
                    version: oldVer,
                    install_root: oldDir,
                    version_kind: "kept",
                    trial_root: oldVersionChoice === "try" ? destination : "",
                    trial_seconds: 0,
                    launch_mode: existingGame.default_launch_mode ?? "",
                    created_at: nowIso,
                    updated_at: nowIso,
                  };
                  const clearedAll = allTargets.map((item) =>
                    item.game_id === existingGame.id ? { ...item, trial_root: "", trial_seconds: 0 } : item,
                  );
                  const updatedAll = [...clearedAll, keptVersionTarget];
                  const keepLimit = readMockSettings().previous_versions_keep;
                  if (typeof keepLimit === "number") {
                    const keptForGame = updatedAll
                      .filter((t) => t.game_id === existingGame.id && t.version_kind === "kept")
                      .sort((a, b) => (a.created_at || "").localeCompare(b.created_at || "") || a.id - b.id);
                    const overflow = Math.max(0, keptForGame.length - keepLimit);
                    const toPrune = keptForGame.slice(0, overflow).filter((t) => t.id !== keptVersionTarget?.id);
                    const pruneIds = new Set(toPrune.map((t) => t.id));
                    prunedVersions = toPrune.map((t) => ({
                      id: t.id,
                      label: t.label,
                      version: t.version || "",
                      exe_path: t.exe_path,
                      install_root: t.install_root || t.exe_path.split(/[/\\]/).slice(0, -1).join("/"),
                    }));
                    writeMockLaunchTargets(updatedAll.filter((t) => !pruneIds.has(t.id)));
                  } else {
                    writeMockLaunchTargets(updatedAll);
                  }
                } else {
                  const nextTargets = allTargets.map((item) => {
                    if (item.game_id !== existingGame.id) return item;
                    if (openTrial && item.id === openTrial.id) {
                      return { ...item, trial_root: destination, trial_seconds: 0 };
                    }
                    return { ...item, trial_root: "", trial_seconds: 0 };
                  });
                  writeMockLaunchTargets(nextTargets);
                }
              }
            }
            if (typeof options.game_id === "number") {
              const part = String(options.part_name || "").trim();
              const replaced = typeof options.target_id === "number" ? options.target_id : null;
              if (replaced !== null) {
                installedDestination = mockInstallDestination(options).destination;
                installedExe = `${installedDestination}/${options.exe_relpath || "Game.exe"}`;
              }
              if (part || replaced !== null) {
                nameMockUpdatedTarget(options.game_id, replaced, installedExe, part, String(options.version || ""), options.part_current === true);
              }
            }
            window.dispatchEvent(new Event("wlib-refresh-library"));
            resolve({
              success: true,
              mock: true,
              ...(coverError ? { cover_error: coverError } : {}),
              game_id: gameId,
              exe_path: installedExe,
              destination: installedDestination,
              unmoved_targets: [],
              kept_old_folder_reason: "",
              kept_version_target: keptVersionTarget,
              kept_mods_restore_error: "",
              pruned_versions: prunedVersions,
              prune_notes: [],
              removed_old: typeof options.game_id === "number" && oldVersionChoice === "remove",
              old_folder: "",
              // "wlib-mock-install-mods" = "N": the update moved 3 mods and turned N off.
              ...(typeof options.game_id === "number" && installMods
                ? { mods_moved: 3, mods_turned_off: Number(installMods) || 0 }
                : {}),
              ...keptFiles,
            });
          };
          setTimeout(tick, 600);
        });
      }
      case "release_download_archive":
        return {success:true};
      case "get_archive_install_status":
        return { ...this._mockArchiveStatus };
      case "find_download_offers":
        return { success: true, mock: true, offers: [] };
      case "dismiss_download_offer":
        return { success: true, mock: true };
      case "inspect_game_path": {
        // The backend rejects a missing file; the mock has no filesystem, so it
        // keeps the same error for the one case it can detect.
        if (!String(args[0] || "").trim()) {
          return { success: false, mock: true, error: "File not found" };
        }
        const folder = String(args[0]).split(/[\/]/).slice(-2, -1)[0] || "";
        // A folder named like "Game-1.2-renpy" reads as a Ren'Py game, version 1.2.
        const engine = /renpy/i.test(folder) ? "Ren'Py" : "";
        const version = /-([0-9][0-9.]*)(?:-|$)/.exec(folder)?.[1] ?? "";
        return { success: true, mock: true, title: folder, version, engine, exe_path: String(args[0]) };
      }
      case "scan_games_folder":
        return mockScanGamesFolder(args[0], args[1]);
      case "get_available_runners":
        return { success: true, mock: true, runners: (localStorage.getItem("wlib-mock-platform") ||
          new URLSearchParams(window.location.search).get("mock_platform")) === "linux" ? [
          ...(mockSystemWine() ? [{ name: "System Wine", path: "wine" }] : []),
          { name: "GE-Proton (latest)", path: "GE-Proton" },
          { name: "UMU-Proton", path: "UMU-Proton" },
          { name: "GE-Proton (Steam)", path: "/home/user/.local/share/Steam/compatibilitytools.d/GE-Proton/proton" },
          { name: "wine-ge (Lutris)", path: "/home/user/.local/share/lutris/runners/wine/wine-ge/bin/wine" },
        ] : [] };
      case "check_game_for_updates": {
        const games = readMockGames();
        const game = games.find((entry) => entry.id === Number(args[0]));
        if (!game) return { success: false, mock: true, error: "Game not found", error_code: "game_not_found" };
        if (!hasCheckSource(game)) {
          return { success: false, mock: true, error: "This game has no update source", error_code: "no_version_source" };
        }
        if (!hasCheckSource({ ...game, links: (game.links ?? []).filter(link => link.source !== "vndb") })) {
          // Only VNDB: values and a status, no version (check_game_for_updates).
          return { success: true, mock: true, version: "", has_update: false, checks_off: !!game.update_checks_off, archived: isArchived(game), no_version: true, note: "Checked VNDB; no version to compare." };
        }
        const url = game.f95_url || "";
        // Mock scraper fallback failures (mirrors _build_scraper_error_payload).
        if (url.includes("mock-blocked-unavailable")) {
          return {
            success: false,
            mock: true,
            error: "Blocked by anti-bot challenge. Keep a browser with the wLib extension open and try again.",
            error_code: "blocked",
            browser_fallback: "unavailable" as const,
          };
        }
        if (url.includes("mock-blocked-failed")) {
          return {
            success: false,
            mock: true,
            error: "Blocked by anti-bot challenge. Open F95Zone in that browser, complete any check it shows, and try again.",
            error_code: "blocked",
            browser_fallback: "failed" as const,
          };
        }
        if (url.includes("mock-login")) {
          return {
            success: false,
            mock: true,
            error: "Login is required to access this thread. The wLib extension loaded it without an F95Zone login. Log in to F95Zone in that browser and keep an F95Zone tab open.",
            error_code: "login_required",
            browser_fallback: "logged_out" as const,
          };
        }
        const completedIds = JSON.parse(localStorage.getItem("wlib-mock-completed-threads") || "[]") as unknown;
        const completed = Array.isArray(completedIds) && completedIds.includes(game.id);
        const newlyFinished = !game.update_checks_off && completed && !game.thread_completed && isWishlisted(game);
        // Games listed in "wlib-mock-abandoned-threads" read as Abandoned, like the backend
        // rule: only a known not Abandoned (0) state on a game that is not muted reports.
        const abandonedIds = JSON.parse(localStorage.getItem("wlib-mock-abandoned-threads") || "[]") as unknown;
        const abandoned = Array.isArray(abandonedIds) && abandonedIds.includes(game.id);
        const newlyAbandoned = abandoned && game.thread_abandoned === 0 && !updatesMuted(game);
        const abandonedState = abandoned ? 1 : game.thread_abandoned ?? null;
        const needsScreenshots = !(game.screenshots && game.screenshots.length);
        if (completed !== Boolean(game.thread_completed) || needsScreenshots || abandonedState !== (game.thread_abandoned ?? null)) {
          localStorage.setItem("wlib-mock-games", JSON.stringify(games.map((entry) =>
            entry.id === game.id ? { ...entry, thread_completed: completed, thread_abandoned: abandonedState, screenshots: needsScreenshots ? [...MOCK_SCREENSHOT_SET_B] : entry.screenshots } : entry,
          )));
        }
        const activeLc = sourceInUse(game, "lc");
        const version = String(
          game.latest_version || (activeLc ? game.lc_latest_version : game.f95_latest_version) || game.version || "",
        ).trim();
        if (!isActionableVersion(version)) {
          // The version checker treats an empty or placeholder scraped version as
          // an extraction failure; the mock has nothing better to report.
          return {
            success: false,
            mock: true,
            error: "Could not extract a version from thread",
            error_code: "extract_failed",
          };
        }
        return {
          success: true,
          mock: true,
          version,
          latest_site: activeLc ? game.latest_site || (game.f95_url ? "f95" : "lc") : game.f95_url ? "f95" : "ryuugames",
          has_update: hasAvailableUpdate({ ...game, latest_version: version }),
          skipped: isUpdateSkipped({ ...game, latest_version: version }),
          archived: isArchived(game),
          checks_off: !!game.update_checks_off,
          newly_finished: newlyFinished,
          newly_abandoned: newlyAbandoned,
          metadata_updated: 0,
        };
      }
      case "take_abandoned_notices":
        return [];
      case "get_update_status":
        return this._mockUpdateStatus || mockUpdateStatusForSourceHealth(readMockGames()) || {
          running: false,
          cancelling: false,
          outcome: "idle",
          error: "",
          total: 0,
          checked: 0,
          current: "",
          results: [],
          source_failures: [],
          delay_seconds: 2,
        };
      case "get_source_health":
        return mockSourceHealthResponse(readMockGames());
      case "mark_source_health_seen":
        return mockMarkSourceHealthSeen();
      case "get_auto_check_setting":
        try {
          return {
            frequency: localStorage.getItem("wlib-mock-auto-check") || "weekly",
            last_check: localStorage.getItem("wlib-mock-last-update-check") || "",
            catalog_enabled: readMockSettings().catalog_enabled,
          };
        } catch { return { frequency: "weekly", last_check: "", catalog_enabled: true }; }
      case "cancel_runtime_install":
      case "cancel_proton_download":
      case "get_proton_download_status":
      case "get_install_status":
        return respondMockRuntimeInstall(method, args);
      case "get_umu_status":
        return mockUmuReady()
          ? { success: true, source: "wlib", path: "/home/user/.local/share/wLib/umu/umu-run", version: "1.2.6", python3: true }
          : { success: true, source: "", path: "", version: "", python3: true };
      case "get_umu_download_status":
        return { success: true, running: false, stage: "", done: 0, total: 0, error: "" };
      case "get_umu_runtime_status":
        return { success: true, runtime: "steamrt4", path: "", ready: mockUmuReady(), running: false, stage: "", done: 0, error: "", error_class: "", cancelled: false };
      case "download_umu":
      case "prepare_umu_runtime":
      case "cancel_umu_runtime_prepare":
        return { success: true, mock: true };
      case "get_rpgmaker_runner_install_status": {
        const mockPlatform =
          localStorage.getItem("wlib-mock-platform") ||
          (typeof window !== "undefined" && window.location?.search
            ? new URLSearchParams(window.location.search).get("mock_platform")
            : null);
        if (mockPlatform === "windows") {
          return {
            success: false,
            code: "unsupported_platform",
            error: "RPG Maker Linux runner installation is only available on Linux.",
            running: false,
            target: "",
            stage: "",
            done: 0,
            total: 0,
          };
        }
        try {
          const saved = localStorage.getItem("wlib-mock-rpgm-runner-install");
          if (saved) {
            const parsed = JSON.parse(saved) as {
              running?: boolean;
              target?: string;
              started_at?: number;
            };
            // A mock install finishes after a few seconds and marks its
            // target installed, so the page can leave the running state.
            if (
              parsed.running &&
              typeof parsed.started_at === "number" &&
              Date.now() - parsed.started_at > 3000
            ) {
              const settings = readMockSettings();
              const current = settings.rpgmaker_linux_runner_status;
              const next =
                parsed.target === "runner"
                  ? {
                      ...current,
                      available: true,
                      path: "/home/user/.local/bin/rpgmaker-linux",
                      source: "local-bin",
                      error: "",
                    }
                  : {
                      ...current,
                      mkxpz: {
                        installed: true,
                        path: "/home/user/desktopapps/mkxp-z/mkxp-z.x86_64",
                      },
                    };
              writeMockSettings({ ...settings, rpgmaker_linux_runner_status: next });
              localStorage.removeItem("wlib-mock-rpgm-runner-install");
              return {
                success: true,
                running: false,
                target: parsed.target || "",
                stage: "",
                done: 0,
                total: 0,
                error: "",
              };
            }
            return { success: true, ...parsed };
          }
        } catch (_err) {
          // ignore malformed override
        }
        const mockState =
          typeof window !== "undefined" && window.location?.search
            ? new URLSearchParams(window.location.search).get("mock_rpgm_runner")
            : null;
        if (mockState === "running") {
          return {
            success: true,
            running: true,
            target: "runner",
            stage: "Downloading RPG Maker Linux runner v1.1.9",
            done: 85 * 1024 * 1024,
            total: 220 * 1024 * 1024,
            error: "",
          };
        }
        if (mockState === "failed") {
          return {
            success: true,
            running: false,
            target: "runner",
            stage: "",
            done: 0,
            total: 0,
            error:
              "Downloaded archive failed SHA-256 hash mismatch check (expected d926a07e0c0f70be…, got 0000000000000000…). Install manually from https://github.com/bakustarver/rpgmakermlinux-cicpoffs.",
          };
        }
        return { success: true, running: false, target: "", stage: "", done: 0, total: 0, error: "" };
      }
      case "install_rpgmaker_linux_runner":
      case "install_rpgmaker_mkxpz": {
        const mockPlatform =
          localStorage.getItem("wlib-mock-platform") ||
          (typeof window !== "undefined" && window.location?.search
            ? new URLSearchParams(window.location.search).get("mock_platform")
            : null);
        if (mockPlatform === "windows") {
          return {
            success: false,
            code: "unsupported_platform",
            error: "RPG Maker Linux runner installation is only available on Linux.",
          };
        }
        const target = method === "install_rpgmaker_linux_runner" ? "runner" : "mkxpz";
        const currentRaw = localStorage.getItem("wlib-mock-rpgm-runner-install");
        if (currentRaw) {
          try {
            const parsed = JSON.parse(currentRaw) as { running?: boolean };
            if (parsed.running) {
              return { success: false, error: "Another RPG Maker Linux runner install is already running. Wait for it to finish." };
            }
          } catch (_err) {
            // ignore
          }
        }
        const stage = target === "runner" ? "Downloading RPG Maker Linux runner v1.1.9" : "Downloading mkxp-z";
        localStorage.setItem(
          "wlib-mock-rpgm-runner-install",
          JSON.stringify({
            running: true,
            target,
            stage,
            done: 0,
            total: 0,
            error: "",
            started_at: Date.now(),
          }),
        );
        return { success: true };
      }
      case "get_performance_tools":
        return { gamemode: mockPerformanceTool("gamemode"), mangohud: mockPerformanceTool("mangohud"), gamescope: mockGamescopeInstalled() };
      case "get_performance_tool_hints":
        return Object.fromEntries((["gamemode", "mangohud"] as const).filter((tool) => !mockPerformanceTool(tool)).map((tool) =>
          [tool, { command: `sudo pacman -S ${tool}`, package_manager: "pacman", nixos: false }]));
      case "get_gamescope_status":
        return mockGamescopeInstalled()
          ? { installed: true, command: "", package_manager: "", nixos: false }
          : { installed: false, command: "sudo pacman -S gamescope", package_manager: "pacman", nixos: false };
      case "open_wine_prefix_tool":
        return { success: false, error: "Wine prefix tools require the desktop app." };
      case "get_sandbox_status":
      case "recheck_sandbox_status":
        return { status: "missing", tool: "bwrap", path: "", version: "", reason: "Sandbox tools require the desktop app." };
      case "get_locale_emulator_status":
      case "recheck_locale_emulator_status":
        return mockLocaleEmulatorStatus(readMockSettings().locale_emulator_path);
      case "get_sandbox_install_info":
        return { platform: "linux", tool: "bwrap", command: "sudo pacman -S bubblewrap", can_install: false, pkexec_available: false, download_url: "https://github.com/containers/bubblewrap", package_manager: "pacman" };
      case "get_sandbox_install_status":
        return { running: false, done: 0, total: 1, current: "", error: "" };
      case "get_auto_launch_runtime": {
        const mockPlatform =
          localStorage.getItem("wlib-mock-platform") ||
          (typeof window !== "undefined" && window.location?.search
            ? new URLSearchParams(window.location.search).get("mock_platform")
            : null);
        // RPG Maker 2000/2003 (the mock reads the target name, not the folder).
        if (looksLikeRm2kTarget(String(args[0] || ""))) {
          if (mockPlatform !== "linux") return { runtime: "default", engine: "rm2k", reason: "non_linux" };
          if (args[1] || String(args[2] || "").trim() || String(args[3] || "").trim()) {
            return { runtime: "default", engine: "rm2k", reason: "wine_settings" };
          }
          if (normalizeEasyrpgMode(args[5]) === "off") return { runtime: "default", engine: "rm2k", reason: "easyrpg_off" };
          if (String(args[0]).toLowerCase().includes("dynrpg")) return { runtime: "default", engine: "rm2k", reason: "dynrpg" };
          if (!mockEasyrpgStatus().available) return { runtime: "default", engine: "rm2k", reason: "easyrpg_missing" };
          return { runtime: "easyrpg", engine: "rm2k", reason: "" };
        }
        if (mockPlatform !== "linux") {
          return { runtime: "default", engine: "", reason: "non_linux" };
        }
        const exePath = String(args[0] || "").trim();
        const autoInjectCe = Boolean(args[1]);
        const customPrefix = String(args[2] || "").trim();
        const protonVersion = String(args[3] || "").trim();
        if (!exePath.toLowerCase().endsWith(".exe")) {
          return { runtime: "default", engine: "", reason: "not_exe" };
        }
        if (autoInjectCe || customPrefix || protonVersion) {
          return { runtime: "default", engine: "", reason: "wine_settings" };
        }
        const mockState =
          typeof window !== "undefined" && window.location?.search
            ? new URLSearchParams(window.location.search).get("mock_rpgm_runner")
            : null;
        const runnerAvailable =
          mockState === "installed" ||
          mockState === "installed_with_mkxpz" ||
          readMockSettings().rpgmaker_linux_runner_status.available;
        const lowerExe = exePath.toLowerCase();
        const matchingGame = readMockGames().find((g) => g.exe_path === exePath);
        const looksRpgm =
          matchingGame?.engine === "RPGM" ||
          /(^|[\\/])(mv|mz|rpgm|rpgmaker)([\\/._-]|$)/.test(lowerExe);
        if (!looksRpgm) {
          return { runtime: "default", engine: "", reason: "not_rpgmaker" };
        }
        if (!runnerAvailable) {
          return { runtime: "default", engine: "mv", reason: "runner_missing" };
        }
        return { runtime: "rpgmaker_linux", engine: "mv", reason: "" };
      }
      case "install_sandbox_tool":
        return { success: false, error: "Sandbox installation requires the desktop app." };
      case "open_game_sandbox_folder":
        return { success: false, error: "Opening sandbox folders requires the desktop app." };
      case "get_web_player_exports": {
        const game = readMockGames().find((entry) => entry.id === args[0]);
        if (!game) return { success: false, error: "Game not found", error_code: "game_not_found" };
        return { success: true, count: this._mockWebPlayerExports.get(game.id) ?? 0 };
      }
      case "open_web_player_exports_folder":
        return { success: false, error: "Opening exports folders requires the desktop app." };
      case "set_sandbox_for_all_games": {
        const undoIds: number[] = [];
        const games = readMockGames().map((game) => {
          if (!!game.sandbox_enabled !== !!args[0]) undoIds.push(game.id);
          return { ...game, sandbox_enabled: !!args[0] };
        });
        localStorage.setItem("wlib-mock-games", JSON.stringify(games));
        return { success: true, changed: undoIds.length, undo_ids: undoIds };
      }
      case "set_sandbox_for_games": {
        const ids = new Set(args[0] as number[]);
        let changed = 0;
        const games = readMockGames().map((game) => {
          if (!ids.has(game.id) || !!game.sandbox_enabled === !!args[1]) return game;
          changed++;
          return { ...game, sandbox_enabled: !!args[1] };
        });
        localStorage.setItem("wlib-mock-games", JSON.stringify(games));
        return { success: true, changed };
      }
      case "open_steam_keyboard":
        return { success: false, code: "unsupported" };
      case "get_platform_capabilities": {
        const mockPlatform =
          localStorage.getItem("wlib-mock-platform") ||
          (typeof window !== "undefined" && window.location?.search
            ? new URLSearchParams(window.location.search).get("mock_platform")
            : null);
        if (mockPlatform === "linux") return {
          ...CONSERVATIVE_PLATFORM_CAPABILITIES, platform: "linux", sandbox: "bwrap", wine_proton: true,
          japanese_locale: true,
          runtime_installers: true, wayland: true, rpgmaker_linux: true, cheat_engine_injection: true, companion_tools: true,
          gaming_mode: localStorage.getItem("wlib-mock-gaming-mode") === "true",
          launch_modes: LAUNCH_MODE_OPTIONS.map((option) => option.value),
        };
        if (mockPlatform === "windows") return {
          ...CONSERVATIVE_PLATFORM_CAPABILITIES, platform: "windows", sandbox: "sandboxie",
          native_windows_launch: true, japanese_locale: true,
        };
        return { ...CONSERVATIVE_PLATFORM_CAPABILITIES };
      }
      case "get_extension_service_status":
        // get_extension_service_status only reports reachability; the read itself
        // succeeds even when the extension server is down.
        return {
          success: true,
          mock: true,
          reachable: false,
          error: "Extension service status requires the desktop app runtime.",
        };
      case "get_download_accounts":
        return {
          success: true,
          pixeldrain: { connected: !!localStorage.getItem("wlib-mock-pixeldrain"), username: localStorage.getItem("wlib-mock-pixeldrain") || "" },
          mega: { connected: !!localStorage.getItem("wlib-mock-mega"), email: localStorage.getItem("wlib-mock-mega") || "" },
          rpdl: { connected: !!localStorage.getItem("wlib-mock-rpdl"), username: localStorage.getItem("wlib-mock-rpdl") || "" },
          dlsite: mockDlsiteAccount(),
        };
      case "connect_pixeldrain_account":
        if (!String(args[0] || "").trim()) return { success: false, error: "Enter a valid Pixeldrain API key" };
        localStorage.setItem("wlib-mock-pixeldrain", "mock-user");
        return { success: true, username: "mock-user" };
      case "disconnect_pixeldrain_account":
        localStorage.removeItem("wlib-mock-pixeldrain");
        return { success: true };
      case "connect_mega_account": {
        const email = String(args[0] || "").trim().toLowerCase();
        if (!email || !args[1]) return { success: false, error: "Enter your MEGA email and password", needs_code: false };
        localStorage.setItem("wlib-mock-mega", email);
        return { success: true, email };
      }
      case "disconnect_mega_account":
        localStorage.removeItem("wlib-mock-mega");
        return { success: true };
      case "connect_rpdl_account": {
        const name = String(args[0] || "").trim();
        if (!name || !args[1]) return { success: false, error: "Enter your RPDL username and password" };
        localStorage.setItem("wlib-mock-rpdl", name);
        return { success: true, username: name };
      }
      case "disconnect_rpdl_account":
        localStorage.removeItem("wlib-mock-rpdl");
        return { success: true };
      case "find_rpdl_torrents": {
        const wanted = String(args[1] || "");
        const results = [
          { id: 1, title: `MockGame-${wanted || "1.0"}-pc`, size: 3_221_225_472, seeders: 12, leechers: 1, date: 1_767_225_600, score: 96, version_match: wanted ? true : null, no_seeders: false },
          { id: 2, title: "MockGame-0.9-pc", size: 3_000_000_000, seeders: 0, leechers: 0, date: 1_760_000_000, score: 88, version_match: wanted ? false : null, no_seeders: true },
        ];
        return { success: true, results, preselected_id: 1, needs_choice: false, signed_in: !!localStorage.getItem("wlib-mock-rpdl"), query: "MockGame" };
      }
      case "start_rpdl_download": {
        if (!localStorage.getItem("wlib-mock-rpdl")) return { success: false, error: "Sign in to RPDL in Settings", error_code: "sign_in" };
        const gameId = Number(args[0]);
        if (this._mockRunningGames.has(gameId)) return { success: false, error: "Close the game before downloading an update" };
        return this._mockDownloads.add("torrent", gameId, String(args[2] ?? ""), { rpdl_id: Number(args[1]) }, typeof args[3] === "string" ? args[3] : null);
      }
      case "save_rpdl_torrent": {
        if (!localStorage.getItem("wlib-mock-rpdl")) return { success: false, error: "Sign in to RPDL in Settings", error_code: "sign_in" };
        const folder = String(args[1] || "");
        if (!folder.startsWith("/")) return { success: false, error: "Choose an existing folder" };
        return { success: true, path: `${folder.replace(/\/+$/, "")}/MockGame-1.0-pc.torrent` };
      }
      case "get_rpdl_magnet":
        if (!localStorage.getItem("wlib-mock-rpdl")) return { success: false, error: "Sign in to RPDL in Settings", error_code: "sign_in" };
        return { success: true, magnet: `magnet:?xt=urn:btih:${"0".repeat(40)}&dn=MockGame-1.0-pc&tr=http%3A%2F%2Ftracker.example%2Fannounce%2FMOCKPASSKEY` };
      case "send_rpdl_torrent_to_watch_folder": {
        if (!localStorage.getItem("wlib-mock-rpdl")) return { success: false, error: "Sign in to RPDL in Settings", error_code: "sign_in" };
        const folder = readMockSettings().torrent_watch_folder;
        if (!folder) return { success: false, error: "Set a watch folder in Settings first" };
        return { success: true, folder, path: `${folder.replace(/\/+$/, "")}/MockGame-1.0-pc.torrent` };
      }
      case "answer_seed_prompt":
      case "stop_seeding":
        return this._mockDownloads.command(method, args);
      case "get_steam_status":
        return { success: true, found: true, flatpak_steam: false, accounts: ["123456", "7891011"], account_names: { "123456": "Mock Player" }, account_id: "123456", running: false, deck: false, gaming_mode: false, mode: localStorage.getItem("wlib-mock-steam-mode") || "off", shortcuts: Number(localStorage.getItem("wlib-mock-steam-shortcuts") || 0), shortcuts_unmarked: Number(localStorage.getItem("wlib-mock-steam-unmarked") || 0), sync: { running: false } };
      case "get_game_steam_state":
        return { success: true, state: "not_in_steam", marked: localStorage.getItem(`wlib-mock-steam-${args[0]}`) === "true", mode: localStorage.getItem("wlib-mock-steam-mode") || "off", eligible: true, reason: "" };
      case "set_steam_games_mode":
        localStorage.setItem("wlib-mock-steam-mode", String(args[0]));
        return { success: true };
      case "set_game_steam_shortcut":
        localStorage.setItem(`wlib-mock-steam-${args[0]}`, String(args[1]));
        return { success: true };
      case "add_wlib_to_steam":
      case "set_steam_account":
      case "sync_steam_shortcuts":
        return { success: true };
      case "get_steam_cover_conversions":
        return { success: true, covers: [] };
      case "save_steam_cover_png":
        return { success: true };
      case "get_cover_copy_job":
        return { success: true, job: null };
      case "save_cover_copy":
        return { success: true };
      case "get_startup_launch_error":
        return { error: "" };
      case "get_extension_pairing":
        return { success: true, pending: [], paired: [] };
      case "resolve_extension_pairing":
      case "revoke_extension_pairing":
        return { success: true, mock: true };
      case "get_startup_extension_sync_status":
        return {
          success: true,
          mock: true,
          updated: false,
          path: "",
          bundled_version: "",
          installed_version: "",
          reason: "mock",
        };
      case "get_app_version":
        return mockAppVersion();
      case "check_app_updates":
      case "get_known_app_release":
        return mockCheckAppUpdates();
      case "start_app_update":
        return mockStartAppUpdate();
      case "get_app_update_status":
        return mockGetAppUpdateStatus();
      case "cancel_app_update":
        return mockCancelAppUpdate();
      case "restart_app_for_update":
        return mockRestartAppForUpdate(args[0]);
      case "open_app_update_installer":
        return mockOpenAppUpdateInstaller();
      case "reveal_app_update_file":
        return mockRevealAppUpdateFile();
      case "recheck_app_update_install":
        return mockRecheckAppUpdateInstall();
      case "is_cheat_engine_installed":
        return { installed: false, path: "" };
      case "get_executable_modified_time":
        return { success: false, modified_at: null, mock: true, error: "Executable timestamps require the desktop app runtime." };
      case "get_launch_targets": {
        const gameId = Number(args[0]);
        return sortMockLaunchTargets(readMockLaunchTargets().filter((target) => target.game_id === gameId));
      }
      case "detect_launch_target_root": {
        const gameId = Number(args[0]);
        if (!Number.isInteger(gameId) || gameId < 1 || !readMockGames().some((game) => game.id === gameId)) {
          return {
            success: false,
            mock: true,
            error: "Parent game was not found",
            error_code: "game_not_found",
          };
        }
        const exePath = typeof args[1] === "string" ? args[1].trim() : "";
        const detected = detectMockLaunchTargetRoot(exePath);
        return { success: true, mock: true, ...detected };
      }
      case "create_launch_target": {
        const gameId = Number(args[0]);
        let label = typeof args[1] === "string" ? args[1].trim() : "";
        const exePath = typeof args[2] === "string" ? args[2].trim() : "";
        const rawVersion = args[4];
        const rawKind = args[5];
        const rawRoot = args[6];
        // game_launch_targets has a FOREIGN KEY on games(id), so the backend
        // reports a missing parent game instead of creating an orphan target.
        if (!Number.isInteger(gameId) || gameId < 1 || !readMockGames().some((game) => game.id === gameId)) {
          return {
            success: false,
            mock: true,
            error: "Parent game was not found",
            error_code: "game_not_found",
          };
        }
        let version = typeof rawVersion === "string" ? rawVersion.trim() : "";
        const kindText = typeof rawKind === "string" ? rawKind.trim() : "";
        if (kindText !== "" && kindText !== "kept" && kindText !== "installed" && kindText !== "part") {
          return {
            success: false,
            mock: true,
            error: "Launch target version kind must be empty, 'kept', 'installed' or 'part'",
            error_code: "invalid_target",
          };
        }
        let versionKind: "" | "kept" | "installed" | "part" = kindText;
        let installRoot = typeof rawRoot === "string" ? rawRoot.trim() : "";
        if (version && !versionKind) {
          versionKind = "installed";
        }
        if (!versionKind) {
          version = "";
          installRoot = "";
        } else {
          if (!label && versionKind !== "part") {
            label = formatMockVersionTargetLabel(version);
          }
          if (versionKind !== "kept" && !installRoot && exePath) {
            installRoot = detectMockLaunchTargetRoot(exePath).install_root;
          }
        }
        if (!label || !exePath) {
          return {
            success: false,
            mock: true,
            error: "Launch target label and executable path are required.",
            error_code: "invalid_target",
          };
        }
        const targets = readMockLaunchTargets();
        const requestedOrder = Number(args[3]);
        const fallbackOrder = targets
          .filter((target) => target.game_id === gameId)
          .reduce((max, target) => Math.max(max, target.sort_order + 1), 0);
        const now = new Date().toISOString();
        const target: LaunchTarget = {
          id: nextMockLaunchTargetId(targets),
          game_id: gameId,
          label,
          exe_path: exePath,
          sort_order: Number.isFinite(requestedOrder) ? Math.max(0, Math.trunc(requestedOrder)) : fallbackOrder,
          version,
          install_root: installRoot,
          version_kind: versionKind,
          created_at: now,
          updated_at: now,
        };
        writeMockLaunchTargets([...targets, target]);
        return { success: true, mock: true, target };
      }
      case "update_launch_target": {
        const targetId = Number(args[0]);
        const fields = isRecord(args[1]) ? args[1] : {};
        const targets = readMockLaunchTargets();
        const index = targets.findIndex((target) => target.id === targetId);
        if (index === -1) {
          return {
            success: false,
            mock: true,
            error: "Launch target was not found.",
            error_code: "target_not_found",
          };
        }

        const existingTarget = targets[index];
        if (!existingTarget) {
          return {
            success: false,
            mock: true,
            error: "Launch target was not found.",
            error_code: "target_not_found",
          };
        }

        const nextTarget: LaunchTarget = { ...existingTarget };
        if (Object.prototype.hasOwnProperty.call(fields, "label")) {
          const label = typeof fields.label === "string" ? fields.label.trim() : "";
          if (!label) {
            return { success: false, mock: true, error: "Launch target label is required.", error_code: "invalid_target" };
          }
          nextTarget.label = label;
        }
        if (Object.prototype.hasOwnProperty.call(fields, "exe_path")) {
          const exePath = typeof fields.exe_path === "string" ? fields.exe_path.trim() : "";
          if (!exePath) {
            return { success: false, mock: true, error: "Launch target executable path is required.", error_code: "invalid_target" };
          }
          nextTarget.exe_path = exePath;
        }
        if (Object.prototype.hasOwnProperty.call(fields, "launch_mode")) {
          const refusal = mockTargetLaunchModeRefusal(fields.launch_mode);
          if (refusal) return refusal;
          nextTarget.launch_mode = normalizeTargetLaunchMode(fields.launch_mode);
        }
        if (Object.prototype.hasOwnProperty.call(fields, "sort_order")) {
          const sortOrder = Number(fields.sort_order);
          nextTarget.sort_order = Number.isFinite(sortOrder) ? Math.max(0, Math.trunc(sortOrder)) : nextTarget.sort_order;
        }
        const hasVersion = Object.prototype.hasOwnProperty.call(fields, "version");
        const hasKind = Object.prototype.hasOwnProperty.call(fields, "version_kind");
        const hasRoot = Object.prototype.hasOwnProperty.call(fields, "install_root");
        const notAVersion = fields.not_a_version === true;
        const cleanVersion = hasVersion
          ? (typeof fields.version === "string" ? fields.version.trim() : "")
          : (existingTarget.version ?? "");
        const cleanRoot = hasRoot
          ? (typeof fields.install_root === "string" ? fields.install_root.trim() : "")
          : (existingTarget.install_root ?? "");
        const curKind = existingTarget.version_kind ?? "";
        if (notAVersion) {
          nextTarget.version = "";
          nextTarget.version_kind = "";
          nextTarget.install_root = "";
        } else if (hasKind) {
          const rawKind = typeof fields.version_kind === "string" ? fields.version_kind.trim() : "";
          if (rawKind !== "" && rawKind !== "kept" && rawKind !== "installed" && rawKind !== "part") {
            return { success: false, mock: true, error: "Launch target version kind must be empty, 'kept', 'installed' or 'part'", error_code: "invalid_target" };
          }
          if (!rawKind) {
            nextTarget.version = "";
            nextTarget.version_kind = "";
            nextTarget.install_root = "";
          } else {
            nextTarget.version_kind = rawKind;
            nextTarget.version = cleanVersion;
            nextTarget.install_root = hasRoot
              ? cleanRoot
              : rawKind === "installed" || rawKind === "part"
                ? detectMockLaunchTargetRoot(nextTarget.exe_path).install_root
                : (existingTarget.install_root ?? "");
          }
        } else if (hasVersion) {
          if (!curKind) {
            if (cleanVersion) {
              nextTarget.version = cleanVersion;
              nextTarget.version_kind = "installed";
              nextTarget.install_root = hasRoot
                ? cleanRoot
                : detectMockLaunchTargetRoot(nextTarget.exe_path).install_root;
            } else {
              nextTarget.version = "";
              nextTarget.version_kind = "";
              nextTarget.install_root = "";
            }
          } else {
            nextTarget.version = cleanVersion;
            nextTarget.install_root = hasRoot
              ? cleanRoot
              : curKind === "installed" || !existingTarget.install_root || nextTarget.exe_path !== existingTarget.exe_path
                ? detectMockLaunchTargetRoot(nextTarget.exe_path).install_root
                : (existingTarget.install_root ?? "");
          }
        } else if (hasRoot) {
          nextTarget.install_root = curKind ? cleanRoot : "";
        } else if (nextTarget.exe_path !== existingTarget.exe_path && curKind === "installed") {
          nextTarget.install_root = detectMockLaunchTargetRoot(nextTarget.exe_path).install_root;
        }
        nextTarget.updated_at = new Date().toISOString();
        targets[index] = nextTarget;
        writeMockLaunchTargets(targets);
        if (curKind === "part" && nextTarget.version_kind !== "part") settleMockVersion(nextTarget.game_id, existingTarget.version ?? "");
        return { success: true, mock: true, target: nextTarget };
      }
      case "delete_launch_target": {
        const targetId = Number(args[0]);
        const targets = readMockLaunchTargets();
        const nextTargets = targets.filter((target) => target.id !== targetId);
        if (nextTargets.length === targets.length) {
          return {
            success: false,
            mock: true,
            error: "Launch target was not found.",
            error_code: "target_not_found",
          };
        }
        writeMockLaunchTargets(nextTargets);
        const gone = targets.find((target) => target.id === targetId);
        if (gone?.version_kind) settleMockVersion(gone.game_id, gone.version ?? "");
        return { success: true, mock: true };
      }
      case "make_version_default": {
        const gameId = Number(args[0]);
        const targetId = Number(args[1]);
        if (this._mockRunningGames.has(gameId)) {
          return {
            success: false,
            mock: true,
            error: "Close the game before changing its default version.",
            error_code: "game_running",
          };
        }
        const games = readMockGames();
        const gameIndex = games.findIndex((item) => item.id === gameId);
        if (gameIndex === -1) {
          return { success: false, mock: true, error: "Parent game was not found", error_code: "game_not_found" };
        }
        const game = games[gameIndex]!;
        const targets = readMockLaunchTargets();
        const targetIndex = targets.findIndex((item) => item.id === targetId && item.game_id === gameId);
        if (targetIndex === -1) {
          return { success: false, mock: true, error: "Launch target was not found", error_code: "target_not_found" };
        }
        const target = targets[targetIndex]!;
        if (!target.version_kind) {
          return { success: false, mock: true, error: "Only version targets can be made the default.", error_code: "not_a_version_target" };
        }
        const oldExe = (game.exe_path || "").trim();
        if (!oldExe) {
          return { success: false, mock: true, error: "This game has no default executable to swap with.", error_code: "not_installed" };
        }
        const withParts = targets.some((item) => item.game_id === gameId && item.version_kind === "part");
        const oldVer = mockDefaultTargetVersion(game);
        const oldDefaultLabel = (game.default_target_label || "").trim();
        const targetExe = (target.exe_path || "").trim();
        const targetVer = (target.version || "").trim();
        const targetLabel = (target.label || "").trim();
        const formatAuto = (ver: string): string => {
          const clean = ver.trim();
          if (!clean) return "Previous version";
          return /^v\d/i.test(clean) ? `v${clean.slice(1)}` : `v${clean}`;
        };
        const isAuto = targetLabel === formatAuto(targetVer) || targetLabel === "Previous version";
        const undoLabel = typeof args[3] === "string" ? args[3].trim() : null;
        const newDefaultLabel = undoLabel ?? (isAuto && !withParts ? "" : targetLabel);
        const newTargetLabel = oldDefaultLabel || (withParts ? mockInstalledPartName(game) : "") || formatAuto(oldVer);
        const undoKind = normalizeMockLaunchTargetVersionKind(args[2]);
        const oldDir = oldExe.split(/[/\\]/).slice(0, -1).join("/");
        const newDir = targetExe.split(/[/\\]/).slice(0, -1).join("/");
        const nowIso = new Date().toISOString();

        // In a game with parts the installed version stays.
        const swapped: GameRecord = { ...game, exe_path: targetExe, version: withParts ? game.version ?? "" : targetVer, default_target_label: newDefaultLabel, default_launch_mode: target.launch_mode ?? "" };
        const updatedGame = withMockDefaultPart(swapped, withParts && (game.version || "").trim() !== targetVer ? targetVer : null);
        const updatedTarget: LaunchTarget = {
          ...target,
          label: newTargetLabel,
          exe_path: oldExe,
          version: oldVer,
          install_root: oldDir,
          version_kind: undoKind || (withParts ? "part" : target.version_kind),
          launch_mode: game.default_launch_mode ?? "",
          updated_at: nowIso,
        };
        let relocated = 0;
        const nextTargets = targets.map((item) => {
          if (item.id === targetId) return updatedTarget;
          if (item.game_id === gameId && !item.version_kind && oldDir && newDir && item.exe_path.startsWith(`${oldDir}/`)) {
            relocated += 1;
            return { ...item, exe_path: `${newDir}${item.exe_path.slice(oldDir.length)}`, updated_at: nowIso };
          }
          return item;
        });
        const nextGames = games.map((item, idx) => (idx === gameIndex ? updatedGame : item));
        localStorage.setItem("wlib-mock-games", JSON.stringify(nextGames));
        writeMockLaunchTargets(nextTargets);
        const existingEvents: VersionEvent[] = JSON.parse(localStorage.getItem("wlib-mock-version-events") || "[]");
        const nextEventId = existingEvents.reduce((max, ev) => Math.max(max, ev.id), 0) + 1;
        existingEvents.push({
          id: nextEventId,
          game_id: gameId,
          version: targetVer,
          kind: "made_default",
          at: nowIso,
        });
        localStorage.setItem("wlib-mock-version-events", JSON.stringify(existingEvents));
        const gameTargets = nextTargets.filter((item) => item.game_id === gameId);
        const gameWithTrial: GameRecord = {
          ...updatedGame,
          default_target_version: targetVer,
          update_trial: buildMockUpdateTrial(targetVer, updatedGame.exe_path || "", gameTargets),
        };
        return {
          success: true,
          mock: true,
          game: gameWithTrial,
          target: updatedTarget,
          targets: gameTargets,
          relocated_targets: relocated,
          previous_kind: target.version_kind,
          previous_default_label: oldDefaultLabel,
        };
      }
      case "add_game_part":
        return addMockGamePart(args[0], args[1]);
      case "close_update_trial": {
        const gameId = Number(args[0]);
        const targetId = Number(args[1]);
        const games = readMockGames();
        if (!games.some((item) => item.id === gameId)) {
          return { success: false, mock: true, error: "Game not found", error_code: "game_not_found" };
        }
        const targets = readMockLaunchTargets();
        const idx = targets.findIndex((item) => item.id === targetId && item.game_id === gameId);
        if (idx === -1) {
          return { success: false, mock: true, error: "Launch target was not found", error_code: "target_not_found" };
        }
        const updated: LaunchTarget = {
          ...targets[idx]!,
          trial_root: "",
          trial_seconds: 0,
        };
        const nextTargets = targets.map((item, i) => (i === idx ? updated : item));
        writeMockLaunchTargets(nextTargets);
        return { success: true, mock: true, target: updated };
      }
      case "reorder_launch_targets": {
        const gameId = Number(args[0]);
        const targetIds = Array.isArray(args[1]) ? args[1].map((id) => Number(id)) : [];
        const targets = readMockLaunchTargets();
        const gameTargets = targets.filter((target) => target.game_id === gameId);
        const existingIds = new Set(gameTargets.map((target) => target.id));
        const requestedIds = new Set(targetIds);
        const validOrder =
          targetIds.length === gameTargets.length &&
          requestedIds.size === targetIds.length &&
          targetIds.every((targetId) => existingIds.has(targetId));
        if (!validOrder) {
          return {
            success: false,
            mock: true,
            error: "Launch target order must include all targets for the game.",
            error_code: "invalid_target_order",
          };
        }
        const orderById = new Map(targetIds.map((targetId, index) => [targetId, index]));
        const now = new Date().toISOString();
        const nextTargets = targets.map((target) =>
          target.game_id === gameId
            ? { ...target, sort_order: orderById.get(target.id) ?? target.sort_order, updated_at: now }
            : target,
        );
        writeMockLaunchTargets(nextTargets);
        return {
          success: true,
          mock: true,
          targets: nextTargets
            .filter((target) => target.game_id === gameId)
            .sort((a, b) => a.sort_order - b.sort_order || a.id - b.id),
        };
      }
      case "find_save_files":
        return [];
      case "list_rpgm_saves":
      case "load_rpgm_save":
      case "write_rpgm_save":
        return mockRpgmSaves(method, args);
      case "get_game_saves":
      case "set_game_save_folder":
      case "backup_game_saves":
      case "import_game_saves":
      case "restore_game_saves_backup":
      case "open_game_save_backup":
        return mockGameSaves(method, args);
      case "plan_save_backup_move":
      case "start_save_backup_move":
      case "get_save_backup_move_status":
      case "cancel_save_backup_move":
        return mockSaveBackupFolder(method, args);
      case "get_data_folder":
      case "plan_data_folder_change":
      case "start_data_folder_change":
      case "acknowledge_data_folder_result":
        return mockDataFolder(method, args);
      case "list_game_attachments": {
        const gameId = Number(args[0]);
        if (!Number.isInteger(gameId) || gameId < 1 || !readMockGames().some((game) => game.id === gameId)) {
          return { success: false, mock: true, error: "Game not found", error_code: "game_not_found" };
        }
        return { success: true, mock: true, attachments: mockAttachmentList(gameId) };
      }
      case "add_game_attachment": {
        const gameId = Number(args[0]);
        const sourcePath = typeof args[1] === "string" ? args[1] : "";
        if (!Number.isInteger(gameId) || gameId < 1 || !readMockGames().some((game) => game.id === gameId)) {
          return { success: false, mock: true, error: "Game not found", error_code: "game_not_found" };
        }
        if (!/\.(pdf|txt|md)$/i.test(sourcePath.trim())) {
          return { success: false, mock: true, error: "Only PDF, TXT and MD files can be attached", error_code: "unsupported_attachment" };
        }
        const baseName = sourcePath.split(/[/\\]/).pop() || "guide.pdf";
        const store = readMockAttachments();
        const existing = store[String(gameId)] || [];
        const extension = baseName.match(/\.[^.]+$/)?.[0] || "";
        const stem = baseName.slice(0, -extension.length);
        let candidate = baseName;
        let counter = 2;
        const names = new Set(existing.map((item) => item.name.toLowerCase()));
        while (names.has(candidate.toLowerCase())) {
          candidate = `${stem} (${counter})${extension}`;
          counter += 1;
        }
        const attachment = { name: candidate, size: 1024 };
        const next = [...existing, attachment].sort((a, b) =>
          a.name.toLowerCase().localeCompare(b.name.toLowerCase()),
        );
        store[String(gameId)] = next;
        writeMockAttachments(store);
        return { success: true, mock: true, attachment, attachments: next };
      }
      case "open_game_attachment": {
        const gameId = Number(args[0]);
        const name = typeof args[1] === "string" ? args[1] : "";
        if (!Number.isInteger(gameId) || gameId < 1 || !readMockGames().some((game) => game.id === gameId)) {
          return { success: false, mock: true, error: "Game not found", error_code: "game_not_found" };
        }
        const found = mockAttachmentList(gameId).some((item) => item.name === name);
        if (!found) {
          return { success: false, mock: true, error: "Attachment file is missing", error_code: "attachment_missing" };
        }
        return { success: true, mock: true };
      }
      case "remove_game_attachment": {
        const gameId = Number(args[0]);
        const name = typeof args[1] === "string" ? args[1] : "";
        if (!Number.isInteger(gameId) || gameId < 1 || !readMockGames().some((game) => game.id === gameId)) {
          return { success: false, mock: true, error: "Game not found", error_code: "game_not_found" };
        }
        const existing = mockAttachmentList(gameId);
        if (!existing.some((item) => item.name === name)) {
          return { success: false, mock: true, error: "Attachment file is missing", error_code: "attachment_missing" };
        }
        const store = readMockAttachments();
        store[String(gameId)] = existing.filter((item) => item.name !== name);
        writeMockAttachments(store);
        return { success: true, mock: true, attachments: store[String(gameId)] || [] };
      }
      case "get_storage_state":
        return this._mockStorage.getState();
      case "start_storage_scan":
        return this._mockStorage.startScan();
      case "stop_storage_scan":
        return this._mockStorage.stopScan("user");
      case "preview_storage_cleanup":
        return this._mockStorage.previewCleanup(args[0] as never);
      case "run_storage_cleanup":
        return this._mockStorage.runCleanup(String(args[0] ?? ""));
      case "set_storage_game_folder":
        return this._mockStorage.setGameFolder(Number(args[0]), String(args[1] ?? ""));
      case "clear_storage_game_folder":
        return this._mockStorage.clearGameFolder(Number(args[0]));
      case "open_storage_location":
        return { success: true, mock: true };
      case "get_game_sources":
        return mockGetGameSources(Number(args[0]));
      case "get_game_field_explanations":
        return mockGetGameFieldExplanations(Number(args[0]));
      case "get_game_source_summary":
        return mockGetGameSourceSummary(Number(args[0]));
      case "get_game_tag_sources":
        return mockGetGameTagSources(Number(args[0]));
      case "set_game_tag_policy":
        return mockSetGameTagPolicy(Number(args[0]), args[1]);
      case "reset_game_tag_policy":
        return mockResetGameTagPolicy(Number(args[0]));
      case "restore_game_tag":
        return mockRestoreGameTag(Number(args[0]), args[1]);
      case "undo_game_tag_change":
        return mockUndoGameTagChange(args[0]);
      case "get_download_policy":
        return mockGetDownloadPolicy();
      case "set_download_policy":
        return mockSetDownloadPolicy(args[0]);
      case "reset_download_policy":
        return mockResetDownloadPolicy();
      case "get_game_download_policy":
        return mockGetGameDownloadPolicy(Number(args[0]));
      case "set_game_download_policy":
        return mockSetGameDownloadPolicy(Number(args[0]), args[1], args[2]);
      case "get_tracking_policy":
        return mockGetTrackingPolicy();
      case "set_tracking_policy":
        return mockSetTrackingPolicy(args[0], args[1]);
      case "reset_tracking_policy":
        return mockResetTrackingPolicy();
      case "get_game_tracking":
        return mockGetGameTracking(Number(args[0]));
      case "set_game_tracking_policy":
        return mockSetGameTrackingPolicy(Number(args[0]), args[1], args[2]);
      case "get_metadata_field_orders":
        return mockGetMetadataFieldOrders();
      case "preview_metadata_field_order":
        return mockPreviewMetadataFieldOrder(args[0], args[1]);
      case "set_metadata_field_order":
        return mockSetMetadataFieldOrder(args[0], args[1]);
      case "set_metadata_field_orders":
        return mockSetMetadataFieldOrders(args[0]);
      case "reset_metadata_field_orders":
        return mockResetMetadataFieldOrders();
      case "undo_metadata_field_order":
        return mockUndoMetadataFieldOrder(args[0]);
      case "set_game_field_choice": {
        // Follow shows the followed listing's value at once, like the resolver.
        const explained = mockGetGameFieldExplanations(Number(args[0]));
        const row = explained.fields?.find((item) => item.field === args[1]);
        const match = row?.candidates?.find((item) => item.choice === args[2]);
        return mockSetGameFieldChoice(Number(args[0]), args[1], args[2], match?.value);
      }
      case "copy_game_field_value": {
        const explained = mockGetGameFieldExplanations(Number(args[0]));
        const row = explained.fields?.find((item) => item.field === args[1]);
        const wantedId = String(args[3] ?? "");
        const match = row?.candidates?.find(
          (item) => item.site === args[2] && (!wantedId || item.external_id === wantedId),
        );
        return mockCopyGameFieldValue(Number(args[0]), args[1], args[2], match?.value ?? "");
      }
      case "set_game_primary_source":
        return mockSetGamePrimarySource(Number(args[0]), String(args[1] ?? ""));
      case "get_game_source_listings":
        return mockGetGameSourceListings(Number(args[0]));
      case "set_game_source_listing":
        return mockSetGameSourceListing(Number(args[0]), String(args[1] ?? ""), String(args[2] ?? ""));
      case "attach_game_source":
        return mockAttachGameSource(Number(args[0]), String(args[1] ?? ""), String(args[2] ?? ""), String(args[3] ?? ""));
      case "set_game_source_ignored":
        return mockSetGameSourceIgnored(
          Number(args[0]),
          String(args[1] ?? ""),
          String(args[2] ?? ""),
          Boolean(args[3]),
        );
      case "reset_game_fields":
        return mockResetGameFields(
          Number(args[0]),
          Array.isArray(args[1]) ? args[1].map((item) => String(item)) : [],
        );
      case "get_ownership_review": {
        if (localStorage.getItem("wlib-mock-ownership-review-dismissed") === "1") {
          return { success: true, mock: true, dismissed: true, candidates: [] };
        }
        let candidateIds: number[] = [];
        try {
          const parsed: unknown = JSON.parse(localStorage.getItem("wlib-mock-ownership-review") || "[]");
          if (Array.isArray(parsed)) {
            candidateIds = parsed.filter((id): id is number => typeof id === "number" && Number.isInteger(id) && id > 0);
          }
        } catch {
          candidateIds = [];
        }
        if (candidateIds.length === 0) {
          return { success: true, mock: true, dismissed: true, candidates: [] };
        }
        const cohort = new Set(candidateIds);
        let rawGames: Record<string, unknown>[] = [];
        try {
          const parsed: unknown = JSON.parse(localStorage.getItem("wlib-mock-games") || "[]");
          if (Array.isArray(parsed)) rawGames = parsed.filter(isRecord);
        } catch {
          rawGames = [];
        }
        const candidates = rawGames
          .filter((game) => {
            const id = typeof game.id === "number" ? game.id : 0;
            const exePath = typeof game.exe_path === "string" ? game.exe_path : "";
            const rawOwnership = typeof game.ownership === "string" ? game.ownership : "";
            return cohort.has(id) && !isInstalledPath(exePath) && rawOwnership === "";
          })
          .map((game) => ({
            id: Number(game.id),
            title: typeof game.title === "string" ? game.title : "",
            developer: typeof game.developer === "string" ? game.developer : "",
            play_status: normalizePlayStatus(typeof game.play_status === "string" ? game.play_status : ""),
            version: typeof game.version === "string" ? game.version : "",
            playtime_seconds: typeof game.playtime_seconds === "number" ? game.playtime_seconds : 0,
            session_count: typeof game.session_count === "number" ? game.session_count : 0,
            last_installed_at: typeof game.last_installed_at === "string" ? game.last_installed_at : "",
          }))
          .sort((a, b) => a.title.localeCompare(b.title, undefined, { sensitivity: "base" }) || a.id - b.id);
        if (candidates.length === 0) {
          localStorage.setItem("wlib-mock-ownership-review-dismissed", "1");
          return { success: true, mock: true, dismissed: true, candidates: [] };
        }
        return { success: true, mock: true, dismissed: false, candidates };
      }
      case "apply_ownership_review": {
        if (localStorage.getItem("wlib-mock-ownership-review-dismissed") === "1") {
          return { success: true, mock: true, updated: 0, changed_game_ids: [] };
        }
        const rawIds = args[0];
        if (!Array.isArray(rawIds)) {
          return { success: false, mock: true, error: "Game IDs must be a list of numbers.", error_code: "invalid_game_ids" };
        }
        const wanted = new Set(
          rawIds.filter((id): id is number => typeof id === "number" && Number.isInteger(id) && id > 0),
        );
        let candidateIds: number[] = [];
        try {
          const parsed: unknown = JSON.parse(localStorage.getItem("wlib-mock-ownership-review") || "[]");
          if (Array.isArray(parsed)) {
            candidateIds = parsed.filter((id): id is number => typeof id === "number" && Number.isInteger(id) && id > 0);
          }
        } catch {
          candidateIds = [];
        }
        const cohort = new Set(candidateIds);
        const updatedIds: number[] = [];
        try {
          const parsed: unknown = JSON.parse(localStorage.getItem("wlib-mock-games") || "[]");
          if (Array.isArray(parsed)) {
            const nextGames = parsed.map((entry) => {
              if (!isRecord(entry)) return entry;
              const id = typeof entry.id === "number" ? entry.id : 0;
              const exePath = typeof entry.exe_path === "string" ? entry.exe_path : "";
              const rawOwnership = typeof entry.ownership === "string" ? entry.ownership : "";
              if (wanted.has(id) && cohort.has(id) && !isInstalledPath(exePath) && rawOwnership === "") {
                updatedIds.push(id);
                return { ...entry, ownership: "owned" };
              }
              return entry;
            });
            localStorage.setItem("wlib-mock-games", JSON.stringify(nextGames));
          }
        } catch {
          // ignore mock storage errors
        }
        localStorage.setItem("wlib-mock-ownership-review-dismissed", "1");
        return { success: true, mock: true, updated: updatedIds.length, changed_game_ids: updatedIds };
      }
      case "dismiss_ownership_review": {
        localStorage.setItem("wlib-mock-ownership-review-dismissed", "1");
        return { success: true, mock: true };
      }
      default:
        return unavailable;
    }
  }

  _mockChangelogView(
    game: { title?: string; version?: string; latest_version?: string },
    site: "f95" | "lc",
  ): {
    shown: { version: string; text: string }[];
    older: { version: string; text: string }[];
    notes: string[];
    truncated: boolean;
  } | null {
    const mode = localStorage.getItem("wlib-mock-changelog") || "";
    if (mode === "none") return null;
    if (mode === "f95_only" && site === "lc") return null;
    if (mode === "lc_only" && site === "f95") return null;
    const latest = game.latest_version || "v0.10";
    const installed = game.version || "v0.8";
    const siteTag = site === "lc" ? "LewdCorner" : "F95Zone";
    const title = game.title || "Game";
    if (mode === "latest_missing") {
      return {
        shown: [],
        older: [
          { version: installed, text: `• Earlier ${siteTag} release for ${title}\n• Minor fixes` },
          { version: "v0.7", text: "• Initial chapter" },
        ],
        notes: ["latest_missing"],
        truncated: false,
      };
    }
    if (mode === "installed_missing") {
      return {
        shown: [{ version: latest, text: `• New ${siteTag} chapter for ${title}\n• Added gallery replay` }],
        older: [{ version: "v0.7", text: "• Earlier scene adjustments" }],
        notes: ["installed_missing"],
        truncated: false,
      };
    }
    if (mode === "nothing_newer") {
      return { shown: [], older: [{ version: installed, text: "• Current release" }], notes: [], truncated: false };
    }
    if (mode === "both_missing") {
      return {
        shown: [{ version: "v0.9", text: `• Previous ${siteTag} build notes for ${title}` }],
        older: [{ version: "v0.8", text: "• Earlier build notes" }],
        notes: ["latest_missing", "installed_missing"],
        truncated: false,
      };
    }
    if (mode === "unsplit") {
      return {
        shown: [{ version: "", text: `FIXES (${siteTag}):\n• Fixed crash on save load\n• Adjusted dialogue pacing` }],
        older: [],
        notes: ["unsplit"],
        truncated: false,
      };
    }
    return {
      shown: [
        { version: latest, text: `• New ${siteTag} story scenes for ${title}\n• Fixed save migration\n• Updated UI text` },
        { version: "v0.9", text: "• Added two side events\n• Fixed audio loop" },
      ],
      older: [
        { version: installed, text: "• Previous release notes" },
        { version: "v0.7", text: "• First public release" },
      ],
      notes: [],
      truncated: mode === "truncated",
    };
  }
}

export const mockBackend = new MockBackend();
