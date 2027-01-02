// SPDX-License-Identifier: GPL-3.0-or-later
/**
 * A wrapper service to communicate with the Python backend via PyWebView.
 * It gracefully falls back to mock data if the webview object isn't injected
 * (e.g., when running in normal browser).
 */

import { t } from "../i18n/index.ts";
import type { DiagnosticsRendering, GraphicsFallback, GraphicsRendering } from "../utils/renderingMode";
import type { LaunchMode, TargetLaunchMode } from "../utils/launchMode";
import type { GallerySourceId } from "../utils/galleryChoice";
import { LibraryChangeCollector, changedGameIds, libraryRefreshEvent } from "../utils/libraryRefresh";
import type { GamesListAnswer } from "../utils/gamesStore";
import { createSharedRequest, shouldInvalidateSharedSettings } from "../utils/sharedRequest";
import { trackUiWork } from "../utils/uiBusy";
import type { PageState } from "../utils/pageResume";
import { confirmAction } from "../utils/confirm";
import {
  declinedNetworkResult,
  localOnlyConfirmPrompt,
  needsNetworkConfirm,
  networkConfirmAction,
} from "../utils/networkPolicy";
import type { LibraryFilterPreset } from "../utils/libraryViewState";
import { hasAvailableUpdate } from "../utils/libraryGames";
import type { MockBackend } from "./mock/backend";
import { onWebviewReady } from "./webviewReady";
import type { GameOwnership } from "../utils/ownership";
import type { NativeDropKind, NativeDropTarget } from "../utils/nativeDrop";
export type { GameOwnership } from "../utils/ownership";
import type { DevelopmentStatus, TranslationStatus } from "../utils/manualDetails";
export type { DevelopmentStatus, TranslationStatus } from "../utils/manualDetails";
import type { LockableField } from "../utils/metadataLocks";
export type { LockableField } from "../utils/metadataLocks";
export type { LaunchMode, TargetLaunchMode } from "../utils/launchMode";
export { CONSERVATIVE_PLATFORM_CAPABILITIES } from "../utils/platformPolicy";

/** A gallery source: forum threads, the saved list, or a store gallery. */
export type { GallerySourceId };
/** Store artwork class; "" for forum, saved and personal images. */
export type ArtworkContent = "all_ages" | "mature" | "unclassified" | "";
export type GalleryMode = "auto" | "provider" | "combine";

export interface GameGalleryChoice {
  mode: GalleryMode;
  sources: GallerySourceId[];
}

export interface GameScreenshot {
  thumb: string;
  full: string;
  /** The first source credited for the image; "personal" for your links. */
  source?: GallerySourceId | "personal" | undefined;
  /** Every source that gives the same image. */
  credits?: GallerySourceId[] | undefined;
  content?: ArtworkContent | undefined;
  personal?: boolean | undefined;
  /** Only your own images: the id that moving and removing take. */
  item?: string | undefined;
  width?: number | undefined;
  height?: number | undefined;
}

export interface GameGallerySource {
  id: GallerySourceId;
  display_name: string;
  /** Images this source has (before content switches). */
  count: number;
  /** Whether the shown gallery has an image from this source. */
  shown: boolean;
  /**
   * The first few images of this source that this device may show, for its
   * row in "Where screenshots come from". Empty for LewdCorner.
   */
  preview?: GameGalleryPreview[] | undefined;
}

export interface GameGalleryPreview {
  thumb: string;
  full: string;
  content: ArtworkContent;
}

export interface GameScreenshotsResponse extends ApiBasicResponse {
  screenshots: GameScreenshot[];
  source: "catalog" | "library";
  in_catalog: boolean;
  /**
   * `unavailable`: a store listing is in use and no optional gallery
   * package matches the installed catalog. `none`: no listing it covers.
   */
  optional_gallery?: "available" | "unavailable" | "none";
  /** The saved gallery shows; a new choice applies after unlock. */
  locked?: boolean;
  gallery_choice?: GameGalleryChoice;
  gallery_choice_default?: boolean;
  gallery_sources?: GameGallerySource[];
  /** Store images this device's content switches keep out. */
  hidden_count?: number;
  /** Only hidden images: show a placeholder, request nothing. */
  restricted?: boolean;
}

/** The new gallery after adding, moving or removing your own screenshots. */
export interface OwnScreenshotsResponse extends GameScreenshotsResponse {
  /** The picker was closed without a choice; no gallery comes with it. */
  cancelled?: boolean;
  /** The `item` ids of the new images. */
  added?: string[];
  /** Images that were not added; the code `limit` marks those that did not fit. */
  refused?: { name: string; reason: string; code?: string }[];
  /** The place a removed image had, for `restoreGameScreenshot`. */
  position?: number;
}

export interface GameGalleryChoiceResponse extends GameScreenshotsResponse {
  changed?: boolean;
  undo_token?: string;
  changed_game_ids?: number[];
  error_code?: string;
}

export interface GameCoverCandidate {
  /** The value for setGameFieldChoice("cover_image_path", ...). */
  choice: string;
  site: string;
  external_id: string;
  display_name: string;
  /** "cover", or a store artwork role such as "library_capsule". */
  role: string;
  role_label: string;
  content: ArtworkContent;
  /** A loadable address (store art goes through 127.0.0.1:8183/artwork/). */
  url: string;
  /** The cover the game shows now. */
  current: boolean;
  /** The game's saved choice. */
  chosen: boolean;
  width?: number;
  height?: number;
}

export interface GameCoverCandidatesResponse extends ApiBasicResponse {
  candidates?: GameCoverCandidate[];
  /** Candidates this device's content switches keep out. */
  hidden_count?: number;
  choice?: string;
  current?: string;
  locked?: boolean;
  /** Device-local: a local cover file shows in front of any remote choice. */
  local_cover?: boolean;
  local_cover_url?: string;
  /** The game names a local file that is gone; the remote cover shows. */
  local_cover_missing?: boolean;
  error_code?: string;
}

/** Settings → Advanced, "When I close the window" (core/app_close.py). */
/** Why wLib cannot start at login; "" when it can. */
export type LoginEntryReason = "" | "tray" | "source" | "environment" | "path" | "unsupported";

export interface LoginEntryState {
  enabled: boolean;
  reason: LoginEntryReason;
  /** Another copy of wLib starts at login. */
  other_copy: boolean;
  tray_available: boolean;
}

export type CloseBehavior = "ask" | "finish" | "tray" | "quit";
export type CloseRequestAnswer = "keep" | "quit" | "cancel";

/** Work that quitting would stop (core/running_work.py). */
export interface CloseWorkItem {
  kind: "download" | "files" | "import" | "game" | "ui";
  /** For `files`: "install", "move", "uninstall", "tool" or "saves". */
  job: string;
  count: number;
  /** The names of the games, as far as known. */
  titles: string[];
  /** For `download`: how many start over when wLib quits. */
  restarts: number;
}

export interface ApiErrorResult {
  success: false;
  error: string;
  error_code?: string;
  mock?: boolean;
}

/** What the error of a download is about (`hint()` in core/downloads/failures.py). */
export type DownloadErrorHint =
  | "" | "lc_check" | "lc_sign_in" | "lc_downloads_off" | "lc_plus" | "lc_switch" | "complete" | "disk_space"
  | "not_saved" | "quota" | "buzzheavier_off" | "rpdl_sign_in" | "f95_sign_in" | "sign_in" | "timed_out"
  | "challenge" | "open_in_browser" | "old_extension" | "extension";

/** What core/check_errors.py read in the error of an update check. */
export interface UpdateCheckErrorFields {
  /** The HTTP status that the error names. */
  http_status?: number;
  /** The seconds that F95Zone asked wLib to wait. */
  retry_after?: number;
  /** `error_code` is `run_failed`: why, without "Update check failed". */
  error_reason?: string;
}

export interface ApiBasicResponse {
  success?: boolean;
  error?: string;
  error_code?: string;
  /** For the download calls. */
  error_hint?: DownloadErrorHint;
  mock?: boolean;
  code?: string;
}

export type { NativeDropKind, NativeDropTarget } from "../utils/nativeDrop";

/** `use_native_drop`: the path a target may open, or a staged image. Several
 * images on an open game answer `screenshots`, with the new gallery. */
export interface NativeDropUseResponse extends ApiBasicResponse, Partial<Omit<OwnScreenshotsResponse, keyof ApiBasicResponse>> {
  cancelled?: boolean;
  kind?: NativeDropKind | "screenshots";
  path?: string;
  name?: string;
  stage_id?: string;
  preview_url?: string;
  game_id?: number | null;
}

/** The language that the backend uses now. With `from_file` the page must ask for its texts. */
export interface PageLanguage {
  language: string;
  from_file: boolean;
}

/** The file of "Try a translation file" (core/i18n.py). */
export interface TranslationFile {
  path: string;
  /** False when wLib could not read it at the start: then wLib uses its own texts. */
  in_use: boolean;
  /** Why the last reading failed, with its line (0: none). */
  error: string;
  error_line: number;
  /** Its own name for itself. */
  language: string;
  translated: number;
  total: number;
  problem_count: number;
  /** The first ones. */
  problems: { line: number; name: string; message: string }[];
}
export interface TranslationFileResponse extends ApiBasicResponse {
  cancelled?: boolean;
  file?: TranslationFile | null;
  /** Only when the texts changed. */
  page_language?: PageLanguage;
}

export interface UiErrorReport {
  source: "vue" | "window" | "promise";
  message: string;
  stack: string;
  where: string;
  route: string;
  count: number;
  dropped: number;
}

export interface DownloadAccounts extends ApiBasicResponse {
  pixeldrain: { connected: boolean; username: string };
  mega: { connected: boolean; email: string };
  rpdl: { connected: boolean; username: string };
  /** The DLsite session on this device: never a cookie, only its state. */
  dlsite: { connected: boolean; expired: boolean; purchases: number; read_at: string };
}
export interface DlsitePurchaseItem {
  workno: string;
  title: string;
  original_title: string;
  developer: string;
  image_url: string;
  /** The matched library game (link and linked groups). */
  game_id?: number;
  game_title?: string;
}
export interface DlsitePurchasePreview {
  groups: { new: DlsitePurchaseItem[]; link: DlsitePurchaseItem[]; linked: DlsitePurchaseItem[]; ambiguous: DlsitePurchaseItem[] };
  /** Purchased works that are not games (voice, manga, ...). */
  other_works: number;
  total: number;
}
export type DlsitePurchaseReadState = "idle" | "running" | "done" | "error" | "cancelled" | "expired";
export interface DlsitePurchaseReadStatus extends ApiBasicResponse {
  read_id: string;
  state: DlsitePurchaseReadState;
  progress: { step?: "count" | "sales" | "works"; done?: number; total?: number };
  preview?: DlsitePurchasePreview;
  error_code?: string;
}
export interface DlsitePurchaseReadStart extends ApiBasicResponse { read_id?: string; error_code?: string }
export interface DlsitePurchaseImportResult extends ApiBasicResponse {
  added?: number;
  linked?: number;
  added_ids?: number[];
  linked_ids?: number[];
  error_code?: string;
}
export interface RpdlConnectResponse extends ApiBasicResponse { username?: string }
/** One RPDL search result, scored against the game. */
export interface RpdlTorrent {
  id: number;
  title: string;
  size: number;
  seeders: number;
  leechers: number;
  /** Unix time of the upload. */
  date: number;
  /** 0-100 match against the game's title. */
  score: number;
  /** Whether the title carries the requested version; null when none was requested. */
  version_match: boolean | null;
  no_seeders: boolean;
}
export interface RpdlSearchResponse extends ApiBasicResponse {
  results?: RpdlTorrent[];
  /** The one torrent that clearly wins, or null when the user must choose. */
  preselected_id?: number | null;
  needs_choice?: boolean;
  signed_in?: boolean;
  query?: string;
  error_code?: string;
}
/** Result of Save .torrent or Send to client. `path` is the written `.torrent` file. */
export interface RpdlTorrentExportResponse extends ApiBasicResponse {
  path?: string;
  /** The watch folder, only for Send to client. */
  folder?: string;
  error_code?: string;
}
/** The magnet holds the user's RPDL passkey: use it only for the clipboard write, never store or log it. */
export interface RpdlMagnetResponse extends ApiBasicResponse {
  magnet?: string;
  error_code?: string;
}
export interface PixeldrainConnectResponse extends ApiBasicResponse { username?: string }
export interface MegaConnectResponse extends ApiBasicResponse { email?: string; needs_code?: boolean }

export type SteamMode = "off" | "all-installed" | "marked";
export interface SteamStatus extends ApiBasicResponse {
  found: boolean;
  flatpak_steam: boolean;
  accounts: string[];
  /** Account ID to the name that Steam shows. An account without a known name is left out. */
  account_names: Record<string, string>;
  account_id: string;
  running: boolean;
  deck: boolean;
  gaming_mode: boolean;
  mode: SteamMode;
  /** Games with a wLib shortcut in Steam now (this account). */
  shortcuts: number;
  /** The ones of them that are not marked: "Only marked games" removes their shortcuts. */
  shortcuts_unmarked: number;
  sync: ApiBasicResponse & { running: boolean; added?: number; updated?: number; removed?: number; pending?: number };
}
/** A cover that Qt cannot read, for the page to make its small copy. */
export interface CoverCopyJob {
  token: string;
  type: string;
  data: string;
}
export interface SteamCoverConversion {
  token: string;
  type: string;
  data: string;
}
export interface SteamGameState extends ApiBasicResponse {
  eligible?: boolean;
  reason?: "" | "wishlisted" | "missing_file" | "browser_game";
  state?: string;
  marked?: boolean;
  mode?: SteamMode;
}

export interface EasyRpgStatus {
  success?: boolean;
  error?: string;
  available: boolean;
  path: string;
  source: "settings" | "host" | "own" | "";
  version: string;
  can_install: boolean;
  installed: boolean;
  reason: string;
  pinned_version: string;
  flatpak: boolean;
  /** The 2003 RTP in the default Wine prefix, used when the 2003 setting is empty. */
  rtp_2003_default: string;
}

export interface EasyRpgInstallStatus {
  success?: boolean;
  error: string;
  state: "idle" | "running" | "done" | "error";
  stage: string;
  done: number;
  total: number;
  path: string;
}

/** A script of the RPG Maker Linux runner that can load at the start (core/runner_scripts.py). */
export type RunnerScriptId = "cheat_menu" | "cheat_buttons" | "message_skip" | "text_hooker" | "save_slots";

/** What the runner options of a game can do. Without targets: about the runner alone. */
export interface RunnerOptionsRequest {
  /** The default target first, each with the launch mode in effect. */
  targets?: { exe_path: string; launch_mode: string }[];
  auto_inject_ce?: boolean;
  custom_prefix?: string;
  proton_version?: string;
  sandboxed?: boolean;
}

export interface RunnerOptions {
  success: boolean;
  error?: string;
  engine: "mv" | "mz" | "";
  runner_available: boolean;
  /** At least one MV or MZ target starts with the runner. */
  uses_runner: boolean;
  scripts: { id: RunnerScriptId; available: boolean }[];
  default_scripts: RunnerScriptId[];
  /** Installed NW.js versions, newest first. The first one is the default. */
  versions: string[];
  /** Why this computer cannot download versions, or "". */
  download_error: string;
}

export interface InstalledNwjsVersion {
  version: string;
  sdk: boolean;
  size: number;
  /** How many games chose it. */
  games: number;
}

export interface AvailableNwjsVersion {
  version: string;
  date: string;
  chromium: string;
}

export interface NwjsDownloadStatus {
  success?: boolean;
  state: "idle" | "running" | "done" | "cancelled" | "error";
  version: string;
  stage: string;
  done: number;
  total: number;
  cancelling: boolean;
  error: string;
}

export interface ApiSuccessResponse {
  success: true;
}

export interface BookmarkCandidate {
  url: string;
  host: string;
}

export interface AddGameResponse extends ApiBasicResponse {
  cover_error?: string;
  id?: number | null;
  title?: string;
  metadata_pending?: boolean;
  /** The add joined a game already in the library (for example a wishlisted store match). */
  attached?: boolean;
  /** The existing game when `error_code` is `duplicate_url`. */
  existing_game_id?: number | undefined;
  existing_title?: string | undefined;
  /** The existing game has the same F95 or LC thread, not only a store link. */
  same_thread?: boolean | undefined;
  /** Candidate bookmark returned when `error_code` is `unknown_site`. */
  bookmark_candidate?: BookmarkCandidate | undefined;
  /** The missing collection when `error_code` is `unknown_collection`. */
  collection?: string | undefined;
}

// finished_version is present only when the backend auto-filled it by
// moving the game to Completed.
export interface UpdateGameResponse extends ApiBasicResponse {
  finished_version?: string;
  skipped_version?: string;
  update_checks_off?: boolean;
  /** Sent when the cover link was saved: it has a temporary key. */
  cover_link_temporary?: boolean;
  bookmark_candidate?: BookmarkCandidate | undefined;
  /** The other library game that has the thread (`duplicate_url`). */
  existing_game_id?: number | undefined;
  existing_title?: string | undefined;
  same_thread?: boolean | undefined;
}

export type ManualLinkKind =
  | "thread"
  | "store_link"
  | "unknown_host"
  | "malformed_known_site"
  | "thread_conflict"
  | "invalid";

export interface ManualLinkClassificationResponse extends ApiBasicResponse {
  kind: ManualLinkKind;
  site?: string | undefined;
  id?: string | undefined;
  url?: string | undefined;
  host?: string | undefined;
  link?: StoreLink | undefined;
}

// Title, version and engine guessed from a game's install folder.
export interface GameGuess {
  title: string;
  version: string;
  engine: string;
  exe_path: string;
}

export interface CatalogMatchSelection {
  key: string;
  selected: string[];
}

export interface ImportGameInput extends GameGuess {
  developer?: string;
  catalog_match?: CatalogMatchSelection;

  f95_url?: string | undefined;
  lc_url?: string | undefined;
  links?: StoreLink[] | undefined;
}

export interface InspectGamePathResponse extends ApiBasicResponse, Partial<GameGuess> {}

export interface ScannedGame extends GameGuess {
  in_library: boolean;
  /** The folder below the scanned folder that holds the game. */
  folder: string;
  /** A library game is a copy of this folder in a library folder. */
  copy_in_library?: boolean;
  // The fields below come only with a folder pattern.
  developer?: string;
  /** False when the values are guessed as without a pattern. */
  fits_pattern?: boolean;
  /** The folder name that names the game, or "" for the folder of the launch file. */
  match_folder?: string;
  /** Another row of the scan is a newer version of the same game. */
  older_version?: boolean;
}

/** A game that Import folder added, with the path it was found at. */
export interface AddedImportGame {
  id: number;
  exe_path: string;
}

export interface ImportGamesResult {
  added: number;
  errors: string[];
  games: AddedImportGame[];
}

export interface ImportCopyItem {
  game_id: number;
  folder: string;
  /** The launch file of the scan. A game that starts another file is not copied. */
  exe_path: string;
}

export interface ImportCopyFolder {
  folder: string;
  /** Why the folder cannot be copied, or "". */
  problem: string;
  size_bytes: number | null;
}

/** `folders` has the order of the request. */
export interface ImportCopyPlanResponse extends ApiBasicResponse {
  folders?: ImportCopyFolder[];
  free_bytes?: number | null;
}

export interface ScanGamesFolderResponse extends ApiBasicResponse {
  games?: ScannedGame[];
  /** The scanned folder as an absolute path, for planImportCopy and startGameCopy. */
  root?: string;
  /** The scan with a pattern stopped, because the folder holds too many folders. */
  limit_reached?: boolean;
}

export interface ExtensionSyncStatus extends ApiBasicResponse {
  success: boolean;
  updated?: boolean;
  installed_version?: string;
  bundled_version?: string;
  path?: string;
  reason?: string;
}

export interface ExtensionBridgeStatus {
  connected: boolean;
  connections: number;
  eligible: boolean;
  extension_version: string;
  can_fetch: boolean | null;
  connected_seconds: number | null;
  disconnects: number;
  last_connection_seconds: number | null;
  last_disconnect_seconds_ago: number | null;
  last_fetch: {
    seconds_ago: number;
    status: number | null;
    signed_in: boolean | null;
    error: string;
  } | null;
}

export interface ExtensionPairingEntry {
  /** Short code, also shown on the extension's options page. */
  id: string;
  browser: string;
  origin: string;
  at: string;
}

export interface ExtensionPairingResponse extends ApiBasicResponse {
  pending: ExtensionPairingEntry[];
  paired: ExtensionPairingEntry[];
}

export interface ExtensionServiceStatus extends ApiBasicResponse {
  success: boolean;
  reachable: boolean;
  bridge?: ExtensionBridgeStatus;
}

export interface RunnerInfo {
  name: string;
  path: string;
}

export interface UmuStatus extends ApiBasicResponse {
  source?: string;
  path?: string;
  version?: string;
  python3?: boolean;
}

export interface UmuJobStatus extends ApiBasicResponse {
  running?: boolean;
  stage?: string;
  done?: number;
  total?: number;
  error_class?: string;
  cancelled?: boolean;
  runtime?: string;
  path?: string;
  ready?: boolean;
}

export interface GetAvailableRunnersResponse extends ApiBasicResponse {
  success: boolean;
  runners: RunnerInfo[];
}

export interface LaunchGameResponse extends ApiBasicResponse {
  success: boolean;
  notice?: string;
  /** Set with code "web_media_unsupported". */
  media?: WebMediaInfo;
  /** Where refused launch commands can be reviewed. */
  open?: "settings" | "game";
}

export interface FfmpegInstallHint {
  command: string;
  package_manager: string;
  platform: "linux" | "windows";
  /** True in the Flatpak: install ffmpeg on the host system. */
  host: boolean;
}

export interface FfmpegInfo {
  available: boolean;
  ffmpeg: string;
  ffprobe: string;
  video_encoder: string;
  audio_encoder: string;
  /** "", "missing", "no_video_encoder" or "no_audio_encoder". */
  reason: string;
  install: FfmpegInstallHint;
}

/** Videos the built-in player cannot decode (H.264, H.265, AAC). */
export interface WebMediaInfo {
  count: number;
  ffmpeg: FfmpegInfo;
}

export interface WebMediaStatus extends ApiBasicResponse {
  running: boolean;
  finished: boolean;
  done: number;
  total: number;
  current: string;
  converted: number;
  failed: number;
  failed_files: string[];
  cancelled: boolean;
  error: string;
}

/** Another mod that gives some of the same game files. */
export interface GameModShare {
  id: string;
  name: string;
  count: number;
  /** The shared game paths, at most 100. */
  paths: string[];
}

/** What the last game update did to a mod that was on before it. */
export interface GameModNote {
  from_version: string;
  to_version: string;
  /** Game files the mod replaces that the update changed. */
  changed: string[];
}

export interface GameMod {
  id: string;
  name: string;
  enabled: boolean;
  made_for: string;
  source: string;
  /** Game folder the files go to ("" is the game folder). */
  target: string;
  file_count: number;
  size: number;
  added_at: string;
  note: GameModNote | null;
  shares: GameModShare[];
  /** A game update made the mod from files the user had put into the game. */
  added_by_hand?: boolean;
  /** The mod was added from a file whose size and SHA-256 wLib recorded. */
  has_source_hash?: boolean;
  /** The install recipe that added the mod. */
  recipe?: { id: string; name: string } | null;
}

export type GameModAction =
  | ""
  | "check"
  | "inspect"
  | "add"
  | "enable"
  | "disable"
  | "order"
  | "remove"
  | "restore"
  | "recipe_check"
  | "recipe_stage"
  | "recipe_apply";

/** An install recipe as list_recipes returns it (passwords are not sent). */
export interface InstallRecipe {
  kind: "wlib-recipe";
  format: number;
  id: string;
  name: string;
  notes: string;
  game: { title: string; sources: string[]; versions: string[] };
  requires: { path: string; sha256?: string }[];
  pieces: {
    name: string;
    file: { name: string; size?: number; sha256?: string };
    page: string;
    has_password: boolean;
    root: string;
    target: string;
  }[];
  launch: { run_japanese_locale?: boolean; launch_target?: string };
}

export type RecipeRequirementStatus = "ok" | "missing" | "different";

export interface RecipeRequirementResult {
  path: string;
  status: RecipeRequirementStatus;
}

export interface RecipeCheckPiece {
  index: number;
  name: string;
  file_name: string;
  size: number | null;
  sha256: string;
  page: string;
  target: string;
  /** A matching file in the downloads folders, or "". */
  path: string;
  status: "found" | "missing";
}

export interface RecipePreviewPiece extends GameModPreview {
  name: string;
  file_name: string;
}

export type RecipeLaunchOption =
  | { key: "run_japanese_locale"; value: boolean }
  | { key: "launch_target"; value: string; exists: boolean };

/** Fields a recipe check, preview or apply job adds to its result. */
export interface RecipeJobFields {
  recipe_id?: string;
  source_match?: boolean;
  version_match?: boolean;
  warnings?: string[];
  requires?: RecipeRequirementResult[];
  blocked?: boolean;
  /** Check: one row per piece. Preview: one preview per piece. */
  pieces?: (RecipeCheckPiece | RecipePreviewPiece)[];
  launch?: RecipeLaunchOption[];
  mod_ids?: string[];
  launch_saved?: string[];
}

export interface RecipeImportResponse extends ApiBasicResponse {
  recipe?: InstallRecipe;
  /** With error_code "recipe_exists": the stored and the new recipe's names. */
  existing_name?: string;
  name?: string;
}

export interface GameModPreview {
  root: string;
  target: string;
  files: number;
  new: number;
  replaced: number;
  /** Files that enabled mods also give. */
  shared: number;
  shared_with: string[];
  /** Files that differ from another file of the mod only in letter case. */
  case_duplicates: string[];
  /** Compiled Ren'Py files whose source file the game has. */
  compiled_warnings: string[];
  size: number;
}

export interface GameModInspectResult extends ApiBasicResponse {
  staged_id?: string;
  name?: string;
  made_for?: string;
  clear?: boolean;
  not_drop_in?: boolean;
  candidates?: { root: string; target: string; score: number }[];
  preview?: GameModPreview | null;
  mod_folders?: string[];
  game_folders?: string[];
}

export interface GameModJobResult extends GameModInspectResult, RecipeJobFields {
  mod_id?: string;
  /** The mod was added but could not be turned on. */
  added?: boolean;
  path?: string;
  mods?: GameMod[];
}

export interface GameModStatus extends ApiBasicResponse {
  running: boolean;
  finished: boolean;
  action: GameModAction;
  done: number;
  total: number;
  result: GameModJobResult | null;
}

export interface GameModRestoreWarning {
  id: string;
  name: string;
  changed_files: boolean;
  made_for: string;
}

export interface GameModsResponse extends ApiBasicResponse {
  game_id?: number;
  /** Version of the shown folder (chosen version target, or the game's default version). */
  folder_version?: string;
  mods?: GameMod[];
  badge?: boolean;
  /** Mods that were on before the last update, in their order. */
  restore_set?: string[];
  /** Names of those mods that replace files the update changed. */
  restore_changed?: string[];
  /** Mods of the restore set that replace changed files or were made for another version. */
  restore_warnings?: GameModRestoreWarning[];
  status?: GameModStatus;
  path?: string;
}

export interface GameModRestoreResponse extends ApiBasicResponse {
  /** With error_code "mods_changed_files": the mods to name in the question. */
  mods?: string[];
  /** With error_code "mods_changed_files": each mod with its reasons. */
  warnings?: GameModRestoreWarning[];
}

export interface GameModNotice {
  game_id: number;
  title: string;
  /** False when the change could not be fully undone. */
  complete: boolean;
}

export interface UpdateCheckResponse extends ApiBasicResponse, UpdateCheckErrorFields {
  latest_site?: GameRecord["latest_site"];
  note?: string;
  skipped?: boolean;
  // The game has the Archived play status, so its update is not offered.
  archived?: boolean;
  checks_off?: boolean;
  success: boolean;
  version?: string;
  has_update?: boolean;
  newly_finished?: boolean;
  // The thread went from not Abandoned to Abandoned during this check.
  newly_abandoned?: boolean;
  metadata_updated?: number;
  browser_fallback?: "unavailable" | "failed" | "logged_out";
  // A VNDB-only game: VNDB was read, and it has no version to compare.
  no_version?: boolean;
  site?: string;
  source_state?: SourceHealthState;
}

export type SourceHealthState =
  | "cooldown"
  | "sign_in_required"
  | "extension_required"
  | "browser_check"
  | "unreachable"
  | "server_error";

export interface SourceHealthRow {
  site: string;
  operation: string;
  state: SourceHealthState | "";
  code: string;
  first_failed_at: string;
  last_failed_at: string;
  last_success_at: string;
  retry_at: string;
  game_ids: number[];
  pending: boolean;
}

export interface CheckSourceFailure {
  site: string;
  operation: string;
  state: SourceHealthState;
  code: string;
  game_ids: number[];
  retry_at: string;
  ended_failed: boolean;
}

export interface SourceHealthResponse extends ApiBasicResponse {
  rows: SourceHealthRow[];
  pending: boolean;
}

export interface MarkSourceHealthSeenResponse extends ApiBasicResponse {
  updated?: number;
  pending?: boolean;
}

export interface BulkUpdateStartResponse extends ApiBasicResponse {
  success: boolean;
  total?: number;
  delay_seconds?: number;
}

export interface BulkUpdateResultItem extends UpdateCheckErrorFields {
  latest_site?: GameRecord["latest_site"];
  note?: string;
  id: number;
  title: string;
  current_version: string;
  latest_version: string;
  has_update: boolean;
  skipped?: boolean;
  // The game has the Archived play status, so its update is not offered.
  archived?: boolean;
  checks_off?: boolean;
  newly_finished?: boolean;
  newly_abandoned?: boolean;
  error: string;
  error_code: string;
  site?: string;
  source_state?: SourceHealthState;
  browser_fallback?: "unavailable" | "failed" | "logged_out";
  // Present on "Refresh F95 info" runs only.
  info_changed?: boolean;
  previous?: RefreshInfoPrevious;
  /** The effective result of a game with an explicit tracking policy. */
  tracking?: GameTracking;
}

// Old values of only the fields that a "Refresh F95 info" run changed.
export interface RefreshInfoPrevious {
  cover_image_path?: string;
  rating?: string;
  rating_count?: number | null;
  rating_updated_at?: string;
  tags?: string;
  f95_tags?: string | null;
  user_f95_tags?: string;
}

export interface UpdateStatusResponse extends ApiBasicResponse, UpdateCheckErrorFields {
  running: boolean;
  outcome?: "idle" | "running" | "completed" | "cancelled" | "failed";
  cancelling?: boolean;
  total: number;
  checked: number;
  current: string;
  results: BulkUpdateResultItem[];
  source_failures?: CheckSourceFailure[];
  delay_seconds: number;
  refresh_info?: boolean;
  /** Whether takeAbandonedNotices() has something to give. */
  abandoned_notices?: boolean;
}

/** "catalog" sends no check to the sites: updates come from the game catalog. */
export type AutoCheckFrequency = "start" | "daily" | "weekly" | "monthly" | "catalog" | "off";

export interface AutoCheckSettingResponse extends ApiBasicResponse {
  frequency: AutoCheckFrequency;
  last_check: string;
  /** Whether the game catalog is on here; "catalog" finds nothing without it. */
  catalog_enabled: boolean;
}

// done/total are bytes while downloading; total is 0 when the size is unknown.
export interface ProtonDownloadStatus {
  running: boolean;
  stage: string;
  done: number;
  total: number;
  /** False once the new build moves into place. */
  cancellable?: boolean;
  /** The user asked to stop; the download is still ending. */
  cancelling?: boolean;
  /** The last download was cancelled. Stays until the next one starts. */
  cancelled?: boolean;
}

export interface InstallProgressStatus {
  running: boolean;
  done: number;
  total: number;
  current: string;
  error: string;
}

/** A Winetricks ("deps") or RTP ("rtps") install in a Wine prefix. */
export interface RuntimeInstallStatus extends InstallProgressStatus {
  /** The user asked to stop; the installer processes are still ending. */
  cancelling?: boolean;
  /** The last run was cancelled. Stays until the next run starts. */
  cancelled?: boolean;
  /** An installer ran, so a cancelled run can leave the prefix partly changed. */
  prefix_changed?: boolean;
  /** The Wine prefix of this run: a game can have its own. */
  prefix?: string;
}

export type RuntimeInstallJob = "deps" | "rtps";

export interface InstallStatusResponse extends ApiBasicResponse {
  deps: RuntimeInstallStatus;
  rtps: RuntimeInstallStatus;
  dlls_installed: boolean;
  rtps_installed: boolean;
  /** The Wine prefix that the installers write to. */
  prefix?: string;
}

export interface DownloadProtonResponse extends ApiBasicResponse {
  success: boolean;
  cancelled?: boolean;
  path?: string;
}

export interface AppReleaseAsset {
  name: string;
  url: string;
  /** Bytes; 0 when GitHub did not say. */
  size?: number;
}

/** How this wLib was installed (core/app_update.py detect_install_kind). */
export type AppInstallKind = "appimage" | "windows-portable" | "windows-msi" | "deb" | "rpm" | "other";

/** How the newest release can be installed: in the app, or from the release page. */
export type AppUpdateMethod = Exclude<AppInstallKind, "other"> | "release-page";

export type AppUpdateState =
  | "idle"
  | "downloading"
  | "verifying"
  | "staging"
  | "waiting_installer"
  | "manual_install"
  | "ready"
  | "waiting_idle"
  | "restarting"
  | "failed";

/** A failed update found at start (portable swap or MSI install after exit). */
export interface AppUpdateFailure {
  error: string;
  /** The msiexec log; "" for other kinds. */
  log_path: string;
  version: string;
}

export interface AppUpdateStatus {
  success: boolean;
  state: AppUpdateState;
  kind: AppInstallKind | "";
  method: AppUpdateMethod | "";
  version: string;
  bytes_done: number;
  bytes_total: number;
  error: string;
  error_code: string;
  /** The downloaded deb/rpm (waiting_installer, manual_install). */
  manual_path: string;
  /** The package manager command for manual_install; "" for an unknown system. */
  manual_command: string;
  /** The installer app's desktop file id, for waiting_installer. */
  installer_app: string;
  /** Why the restart waits (waiting_idle). */
  busy_reason: string;
  /** What the restart waits for; only "game" can be overridden with Restart now. */
  busy_kind: "game" | "import" | "files" | "";
  failure: AppUpdateFailure | null;
}

export interface AppUpdateStartResponse extends ApiBasicResponse {
  success: boolean;
}

export interface AppUpdateRecheckResponse extends ApiBasicResponse {
  success: boolean;
  installed?: boolean;
}

/** A stable release newer than the running app, with its hand-written notes. */
export interface AppReleaseNotes {
  version: string;
  /** Publish day, YYYY-MM-DD. */
  date: string;
  url: string;
  /** Markdown between the release notes markers; never the commit list. */
  notes: string;
}

export interface AppUpdateResponse extends ApiBasicResponse {
  success: boolean;
  version?: string;
  current_version?: string;
  /** Notes part of the newest release, "" when it has none. */
  notes?: string;
  /** Newer stable releases that have notes, newest first. */
  newer_releases?: AppReleaseNotes[];
  url?: string;
  /** The raw tag name of the newest release. */
  tag?: string;
  assets?: AppReleaseAsset[];
  install_kind?: AppInstallKind;
  /** "release-page" means the card opens the release page instead of updating. */
  update_method?: AppUpdateMethod;
  update_asset?: AppReleaseAsset | null;
  /** Why an updatable install still uses the release page (no asset, not writable). */
  update_blocked_reason?: string;
}

export interface AppVersionResponse {
  version: string;
}

// `supported` is false on hosts that cannot inject into a Wine prefix.
export interface CheatEngineStatusResponse {
  installed: boolean;
  path: string;
  supported?: boolean;
}

export interface DownloadCheatEngineResponse extends ApiBasicResponse {
  success: boolean;
  path?: string;
}

export interface ExecutableModifiedTimeResponse extends ApiBasicResponse {
  success: boolean;
  modified_at: string | null;
}

export interface ThreadDetailsResponse extends ApiBasicResponse {
  success: boolean;
  title?: string;
  version?: string;
  creator?: string;
  engine?: string;
  cover_image?: string;
  tags?: string[] | string;
}

export interface LibraryFolder {
  path: string;
  is_default: boolean;
  available: boolean;
  free_bytes: number | null;
}

/** One game in an uninstall or move plan (`plan_game_uninstall`, `plan_game_move`). */
export interface GameFilePlanEntry {
  game_id: number;
  title: string;
  /** The folder that is deleted or moved. */
  root: string;
  versions?: GameFilePlanEntry[];
  target_id?: number | null;
  nested?: string;
  label?: string;
  root_source: "stored" | "pattern" | "exe_dir" | "override" | "";
  /** The unsafe-folder guard result for `root`. */
  removable: boolean;
  reason: string;
  /** The saves folder when it exists, or "". */
  saves_folder: string;
  saves_inside_root: boolean;
  /** Running, busy, not installed, not found, or a game process using the folder. */
  blocked_reason: string;
  /** Other programs using the folder. The operation can still go ahead. */
  in_use_warning: string;
  /** Move only: the final folder. */
  target?: string;
  same_device?: boolean;
  /** Move only: target exists, destination inside the root, not enough space and so on. */
  move_reason?: string;
  size_bytes?: number | null;
}
export interface GameFilePlanResponse extends ApiBasicResponse {
  games?: GameFilePlanEntry[];
}
export interface UninstallOptions {
  target_id?: number;
  backup_saves: boolean;
  remove_from_library: boolean;
  /** Folder chosen by the user for a game, keyed by game id. The backend checks it again. */
  root_overrides?: Record<string, string>;
}
export interface UninstallResult {
  game_id: number;
  success: boolean;
  error: string;
  /** "kept": the library change is saved, but the files could not be deleted. */
  trash?: "library" | "recorded" | "in_place" | "kept";
  /** Set on a successful uninstall whose cleanup failed; names the kept folder. */
  warning?: string;
}
export interface UninstallGamesResponse extends ApiBasicResponse {
  results?: UninstallResult[];
  uninstalled?: number;
  failed?: number;
}
export interface MoveSummary {
  moved: number;
  copied: number;
  skipped: number;
  cancelled: number;
  failed: number;
  first_reason: string;
}
export interface MoveCurrent {
  game_id: number;
  title: string;
  bytes_done: number;
  /** 0 for a rename on the same drive. */
  bytes_total: number;
  speed_bps: number;
}
export interface MoveStatus extends ApiBasicResponse {
  running: boolean;
  current: MoveCurrent | null;
  waiting: number[];
  /** Of the current and waiting games, those that a folder import copies. */
  copies: number[];
  /** "Moving position of total". */
  position: number;
  total: number;
  /** Shows once, after the queue ends. */
  summary?: MoveSummary;
}
export interface StartMoveResponse extends ApiBasicResponse {
  queued?: number[];
}

export type UpdateOldVersionSetting = "remove" | "try" | "keep";
export type OldVersionChoice = UpdateOldVersionSetting | "leave";

export interface PruneVersionPreview {
  id: number;
  label: string;
  version: string;
  exe_path: string;
  install_root: string;
  is_update_trial?: boolean;
}

interface InstallModeOptions {
  mode?: "new" | "update" | "version" | "part";
  version_name?: string;
  /** The part (season, episode) of the new files: the name of a new part, or the part that an update brings. */
  part_name?: string;
  /** The name of the installed part, when the default target has none yet. */
  installed_part_name?: string;
}

export interface InstallDestinationOptions extends InstallModeOptions {
  library_folder?: string | undefined;
  title: string;
  version: string;
  creator: string;
  engine: string;
  game_id?: number | undefined;
  target_id?: number | null | undefined;
  old_folder?: string | undefined;
}

export interface UpdateModMismatch {
  id: string;
  name: string;
  made_for: string;
}

export interface InstallDestinationResponse {
  error?: string;
  destination: string;
  engine_pending: boolean;
  can_keep_old_version?: boolean;
  mismatched_mods?: UpdateModMismatch[];
  /** Why the names of a new part cannot be used, or "". */
  part_name_problem?: string;
}

/** What the install dialog preselects for a file (`plan_part_install()`). */
export interface PartInstallPlan {
  mode: "new" | "update" | "part" | "ask";
  /** Why nothing is preselected. */
  reason: "" | "installed_unknown" | "file_unnamed";
  /** The additional target to update; null is the default target. */
  target_id: number | null;
  name: string;
  installed_name: string;
  installed_name_required: boolean;
  make_default: boolean;
}

/** What the install dialog installs from. */
export type InstallSourceKind = "archive" | "folder" | "file";
/** Hint codes from `core/single_file.py`. */
export type SourceHint = "installer" | "self_extractor" | "needs_files";
export interface ArchiveInspectResponse extends ApiBasicResponse {
  success: boolean;
  title?: string;
  version?: string;
  creator?: string;
  destination?: string;
  engine?: string;
  engine_pending?: boolean;
  tool_error?: string;
  old_folder?: string;
  removable?: boolean;
  remove_reason?: string;
  can_keep_old_version?: boolean;
  old_version_default?: UpdateOldVersionSetting;
  prune_versions?: PruneVersionPreview[];
  mismatched_mods?: UpdateModMismatch[];
  library_folder?: string;
  own_targets_inside?: string[];
  /** The game being updated lies outside every listed library folder. */
  outside_library_folders?: boolean;
  /** Folder to offer as a new library folder ("" when none is safe to suggest). */
  suggested_library_folder?: string;
  downloaded_by_wlib?: boolean;
  browser_file?: boolean;
  /** "folder" is a game folder downloaded by a torrent, "file" one launch file. */
  source_kind?: InstallSourceKind;
  /** Why a single file may not be the whole game (`utils/installArchive.ts` has the sentences). */
  source_hints?: SourceHint[];
  /** The source lies in wLib's torrent staging area. */
  torrent_source?: boolean;
  /** Its torrent is still sharing the files, so install copies them and keeps them. */
  torrent_seeding?: boolean;
  /** The version in the name of a file the user chose; "" for a wLib download. */
  file_version?: string;
  latest_version?: string;
  /** The part that the download or the file name names, or "". */
  part_name?: string;
  part_current?: boolean;
  part_plan?: PartInstallPlan;
}

export interface UpdateMirror { link_id: string; host: string; label: string; part: string; split: boolean; /** True when wLib can download it itself (the backend decides: host, link form, split parts). */ in_app: boolean }
export interface UpdateBuild {
  label: string;
  section: string;
  platform: string;
  kind: string;
  /** The game part this build is ("Season 2"); empty when the thread has one part only. */
  part?: string | undefined;
  /** The part has the thread's current release. */
  part_current?: boolean | undefined;
  mirrors: UpdateMirror[];
}
/** A provider with builds, in provider order (design D5). */
export type DownloadSite = "f95" | "lc" | "dlsite" | "ryuugames";
/**
 * Why a site's build is not a verified match of the tracked version
 * (configure-game-download-sources); "" when it is, or no version is tracked.
 */
export type DownloadReviewCode = "" | "older_version" | "different_version" | "unknown_version" | "incomparable" | "edition_uncertain";
export interface DownloadSiteOption {
  site: DownloadSite;
  version: string;
  /** Only a forum version that compares lower than the tracked version. */
  older: boolean;
  review?: DownloadReviewCode | undefined;
  review_message?: string | undefined;
  /** DLsite only: the game's own listing ("exact") or a related one. */
  purchase?: "" | "exact" | "related" | undefined;
}
export type DownloadRankingReason = "" | "purchase" | "game_order" | "global_order" | "tracked" | "automatic";
/** The one ranking the picker and Download selected share. */
export interface DownloadRanking {
  recommended: DownloadSite | null;
  reason_code: DownloadRankingReason;
  reason: string;
  /** Why the preferred (or tracked) site is not the chosen one; "" when it is. */
  fallback: string;
  target_version: string;
  target_site: string;
  order: DownloadSite[];
  order_from: "game" | "global" | "default";
  prefer_purchases: boolean;
  purchases_from: "game" | "global" | "default";
}
export interface DownloadReview { code: Exclude<DownloadReviewCode, "">; message: string }
export type ChangelogSite = "f95" | "lc";
export interface GameChangelogEntry {
  version: string;
  text: string;
}
export interface GameChangelogView {
  shown: GameChangelogEntry[];
  older: GameChangelogEntry[];
  notes: string[];
  truncated: boolean;
}
export interface GameChangelogResponse extends ApiBasicResponse {
  site?: ChangelogSite;
  installed?: string;
  latest?: string;
  changelog?: GameChangelogView | null;
}
export interface UpdateDownloadLinks extends ApiBasicResponse {
  site?: DownloadSite;
  sites?: DownloadSiteOption[];
  ranking?: DownloadRanking;
  /** The shown site needs review before a download; null when it matches. */
  review?: DownloadReview | null;
  version?: string;
  archive_password?: string;
  builds?: UpdateBuild[];
  changelog?: GameChangelogView | null;
}
export interface UpdateDownloadJob {
  job_id: string;
  game_id: number;
  stage: string;
  bytes: number;
  total: number | null;
  speed: number;
  error: string;
  archive_path: string;
  /** Present on torrent jobs. */
  kind?: "torrent";
  title?: string;
  version?: string;
  /** Torrent folder to install from when the torrent holds no single archive. */
  folder_path?: string;
  payload_kind?: "archive" | "folder" | "";
  /** An install from this torrent already finished. */
  installed?: boolean;
  peers?: number;
  upload_speed?: number;
  ratio?: number;
  ratio_target?: number;
  /** "", "awaiting_answer", "seeding" or "ended". */
  seed_state?: string;
  /** Local only: sharing is stopped; the saved ratio is kept. */
  seed_suspended?: boolean;
  /** Local only: the seeding question waits; installation does not. */
  seed_prompt_suppressed?: boolean;
  paused?: boolean;
  /** What a running torrent is waiting for, such as "Looking for peers". */
  hint?: string;
  /** Seconds left, when known. */
  eta?: number | null;
}

/** Queue states (design D3). Only "running" uses a slot. */
export type DownloadQueueState = "preparing" | "queued" | "retry_wait" | "held" | "running" | "paused" | "attention" | "ready";
/** Failure codes from core/downloads/failures.py; the UI owns the words. */
export type DownloadFailureCode =
  | "network" | "removed" | "quota" | "challenge" | "invalid" | "file_type" | "disk" | "write" | "download_root_missing" | "sign_in"
  | "extension" | "needs_browser" | "check_timeout" | "permission" | "mirror_gone" | "no_file" | "engine" | "unknown";
export interface DownloadJobDetails {
  /** Worker step: resolving, needs_user, downloading, verifying, fetching, paused, done, ... */
  stage?: string;
  host?: string;
  hint?: string;
  peers?: number;
  upload_speed?: number;
  ratio?: number;
  ratio_target?: number;
  /** "", "awaiting_answer", "seeding" or "ended". */
  seed_state?: string;
  /** Local only: sharing is stopped; the saved ratio is kept. */
  seed_suspended?: boolean;
  /** Local only: the seeding question waits; installation does not. */
  seed_prompt_suppressed?: boolean;
  archive_path?: string;
  folder_path?: string;
  payload_kind?: "archive" | "folder" | "";
  installed?: boolean;
  restarting?: boolean;
  browser_file?: boolean;
  candidate?: string;
  detection_disabled?: boolean;
}
export interface DownloadJobSource { site?: DownloadSite; label?: string; section?: string; platform?: string; host?: string; part?: string; rpdl_id?: number; archive_password?: string; /** "mod": a mod download (Mods tab), added as a mod when it is ready. */ purpose?: "mod"; /** The part of the game (season, episode); `part` is the piece of a split archive. */ game_part?: string; /** The part has the thread's current release. */ game_part_current?: boolean }
export interface DownloadQueueJob {
  job_id: string;
  kind: "host" | "torrent" | "browser";
  game_id: number;
  game_wishlisted?: boolean;
  /** The download is a part that the installed game does not have. */
  installs_part?: boolean;
  title: string;
  version: string;
  state: DownloadQueueState;
  /** "game" or "battery" for held; "browser_check" for a host check; "browser_download" for pickup; "preparing" for a pause while preparing. */
  reason: string;
  position: number;
  error_code: DownloadFailureCode | "";
  error_text: string;
  error_hint?: DownloadErrorHint;
  /** `file_type`: why wLib cannot install this type of file, as a sentence. */
  error_detail?: string;
  bytes_done: number;
  bytes_total: number | null;
  /** Bytes per second while running. */
  speed: number;
  eta: number | null;
  retries: number;
  /** Unix time of the next automatic retry. */
  retry_at: number | null;
  retry_in: number | null;
  created_at: number;
  finished_at: number | null;
  /** False when a pause or hold would start the download over (MEGA). */
  can_continue: boolean;
  source: DownloadJobSource;
  details: DownloadJobDetails;
}
export interface DownloadQueueSettings {
  /** KiB/s for file hosts and torrents together; 0 means unlimited. */
  download_limit_kib: number;
  /** 1 to 5. */
  download_max_active: number;
  download_pause_while_playing: boolean;
  download_pause_on_battery: boolean;
}
export interface DownloadForecast { needed: number; free: number | null; unknown: number; fits: boolean; missing: number }
export interface DownloadQueueSummary {
  max_active: number;
  active: number;
  /** The hold in force: "game", "battery", "local_only", or "" (none, or overridden with Resume now). */
  hold: "" | "game" | "battery" | "local_only";
  /** "local_only" cannot be overridden with Resume now. */
  hold_reason: "" | "game" | "battery" | "local_only";
  hold_override: boolean;
  /** Running downloads that cannot continue later, so a hold leaves them running. */
  hold_keeps_running: string[];
  speed: number;
  peak: number;
  /** One combined-speed sample per second, the last 5 minutes; only when asked for. */
  history?: number[];
  forecast: DownloadForecast;
  settings: DownloadQueueSettings;
}
/** "started": it runs now; "yielded": a running download gave up its slot; "first": it waits at the top. */
export interface StartDownloadNowResponse extends ApiBasicResponse { outcome?: "started" | "yielded" | "first" }
export interface DownloadRootStatus {
  path: string;
  available: boolean;
  current: boolean;
  queued_jobs: number;
  forgettable: boolean;
}
export interface DownloadRootsStatusResponse extends ApiBasicResponse {
  roots?: DownloadRootStatus[];
}
export interface ForgetDownloadRootResponse extends ApiBasicResponse {
  removed_jobs?: number;
}
export interface DownloadQueueStatus extends ApiBasicResponse {
  jobs?: DownloadQueueJob[];
  queue?: DownloadQueueSummary;
  /** Torrent snapshots of finished torrents that still seed. */
  seeding?: UpdateDownloadJob[];
}

export interface ArchiveInstallOptions extends InstallModeOptions {
  site_tags?: string[] | undefined;
  cleared_fields?: AddGameExtra["cleared_fields"];
  /** `part_name` has the thread's current release. */
  part_current?: boolean | undefined;
  /** Start the new part with Play. */
  make_default?: boolean | undefined;
  expected_destination?: string | undefined;
  dropped_cover_stage?: string | undefined;
  ownership?: GameOwnership | undefined;
  /** Collections of a new game; without it the game joins the collection for new games. */
  collections?: string[] | undefined;
  target_id?: number | null | undefined;
  links?: (StoreLink | string)[] | undefined;
  personal_bookmarks?: PersonalBookmark[] | undefined;
  archive_path: string;
  game_id?: number | null | undefined;
  title?: string | undefined;
  version?: string | undefined;
  creator?: string | undefined;
  engine?: string | undefined;
  f95_url?: string | undefined;
  lc_url?: string | undefined;
  lc_dismissed?: string | undefined;
  screenshots?: string[] | undefined;
  thread_completed?: boolean | undefined;
  thread_onhold?: boolean | undefined;
  thread_abandoned?: boolean | undefined;
  thread_states_seen_at?: string | undefined;
  cover_image?: string | undefined;
  tags?: string | string[] | undefined;
  rating?: string | undefined;
  library_folder?: string | undefined;
  pattern?: string | undefined;
  remove_old?: boolean | undefined;
  old_version?: OldVersionChoice | undefined;
  delete_archive?: boolean | undefined;
  /** "folder" installs a game folder from a finished torrent; archive_path then names that folder. */
  source_kind?: InstallSourceKind | undefined;
  /** Launch file inside the archive, chosen by the user when an update found none. */
  exe_relpath?: string | undefined;
  /** Optional archive password for encrypted archives; never stored. */
  archive_password?: string | undefined;
  /** `false` does not keep the files the user added to the replaced version. */
  keep_added_files?: boolean | undefined;
}

/** Files the user added to or changed in the folder that an update replaces. */
export interface AddedGameFilesResponse extends ApiBasicResponse {
  success: boolean;
  /** `no_list`: added files cannot be detected; `unavailable`: the folder could not be checked. */
  status: "ok" | "no_list" | "unavailable";
  timed_out: boolean;
  /** The replaced target has a Mods tab, which can hold the files. */
  can_keep: boolean;
  /** Added files that can be kept, and their size. Each list holds at most 200 paths. */
  count: number;
  size: number;
  files: string[];
  changed_count: number;
  changed: string[];
  not_kept_count: number;
  not_kept: string[];
}

export interface ArchiveInstallResponse extends ApiBasicResponse {
  cover_error?: string;
  success: boolean;
  /** Launch files in the archive (paths inside it) when an update could not pick one. */
  launch_candidates?: string[];
  game_id?: number;
  exe_path?: string;
  destination?: string;
  unmoved_targets?: Array<Record<string, unknown>>;
  kept_old_folder_reason?: string;
  installed_target?: LaunchTarget | null;
  kept_version_target?: LaunchTarget | null;
  kept_mods_restore_error?: string;
  pruned_versions?: PruneVersionPreview[];
  prune_notes?: string[];
  removed_old?: boolean;
  old_folder?: string;
  needs_executable?: boolean;
  /** Mods that moved into the new version (all off), and how many of them were on. */
  mods_moved?: number;
  mods_turned_off?: number;
  /** Added files that are now a mod (off), its name, and why they could not be kept. */
  added_files_kept?: number;
  added_files_mod?: string;
  added_files_error?: string;
}

export interface ArchiveInstallStatus {
  running: boolean;
  stage: string;
  /** Extracted bytes so far and the archive's unpacked size (0 when unknown). */
  done: number;
  total: number;
  /** True while `done` counts toward `total` (extracting or copying). */
  measured?: boolean;
  /** True until the new version starts moving into place. */
  cancellable?: boolean;
}

export interface DownloadOffer {
  game_id: number;
  game_title: string;
  installed_version: string;
  latest_version: string;
  archive_path: string;
  archive_version: string;
  guessed_title: string;
  key: string;
}

export interface DownloadOffersResponse extends ApiBasicResponse {
  success: boolean;
  offers?: DownloadOffer[];
}

/** `part` is a part of the game (season, episode); `label` is its name. */
export type LaunchTargetVersionKind = "" | "kept" | "installed" | "part";

export interface LaunchTarget {
  id: number;
  game_id: number;
  label: string;
  exe_path: string;
  sort_order: number;
  version?: string;
  install_root?: string;
  version_kind?: LaunchTargetVersionKind;
  trial_root?: string;
  trial_seconds?: number;
  /** The target's own launch mode (Linux); empty follows the game's. */
  launch_mode?: TargetLaunchMode;
  created_at?: string;
  updated_at?: string;
}

export interface UpdateTrial {
  target_id: number;
  version: string;
  old_version: string;
  old_label: string;
}

export interface LaunchTargetRootResponse extends ApiBasicResponse {
  success: boolean;
  install_root?: string;
  root_source?: string;
}

export interface LaunchTargetResponse extends ApiBasicResponse {
  success: boolean;
  target?: LaunchTarget;
}

export interface LaunchTargetsResponse extends ApiBasicResponse {
  success: boolean;
  targets: LaunchTarget[];
}

export interface MakeVersionDefaultResponse extends ApiBasicResponse {
  success: boolean;
  game?: GameRecord;
  target?: LaunchTarget;
  targets?: LaunchTarget[];
  relocated_targets?: number;
  /** The kind that the new default had, and the name of the old default. */
  previous_kind?: LaunchTargetVersionKind;
  previous_default_label?: string;
}

/** An executable on disk that becomes a part of a library game. */
export interface GamePartFields {
  name: string;
  exe_path: string;
  version?: string;
  /** For a default target without a name. */
  installed_name?: string;
}

export interface AddGamePartResponse extends ApiBasicResponse {
  success: boolean;
  /** With `installed_name_required`: the suggested name of the installed part. */
  installed_name?: string;
}

export interface GameAttachment {
  name: string;
  size: number;
}

export interface GameAttachmentsResponse extends ApiBasicResponse {
  success: boolean;
  attachments: GameAttachment[];
}

export interface AddGameAttachmentResponse extends ApiBasicResponse {
  success: boolean;
  attachment?: GameAttachment;
  attachments?: GameAttachment[];
}

export interface RemoveGameAttachmentResponse extends ApiBasicResponse {
  success: boolean;
  attachments?: GameAttachment[];
}

export type LibraryBackupSection =
  | "metadata"
  | "covers"
  | "user_state"
  | "launch_config"
  | "executable_paths"
  | "launch_targets"
  | "settings_general"
  | "settings_paths";

export interface LibraryBackupOptions {
  sections: LibraryBackupSection[];
}

export interface LibraryBackupWarning {
  type: string;
  scope: string;
  message: string;
  field?: string;
  title?: string;
  path?: string;
}

export interface LibraryBackupCounts {
  companion_tools?: number;
  total_games: number;
  matched_games: number;
  new_games: number;
  ambiguous_games: number;
  /** Removed games whose play history the file holds. */
  removed_games?: number;
  warnings: number;
}

export interface LibraryBackupManifest {
  format?: string;
  format_version?: number;
  exported_at?: string;
  app?: Record<string, unknown>;
  selected_sections?: LibraryBackupSection[];
}

export interface LibraryBackupAmbiguousGame {
  title: string;
  reason: string;
  candidate_count: number;
}

export interface LibraryBackupExportResponse extends ApiBasicResponse {
  success: boolean;
  path?: string;
  selected_sections?: LibraryBackupSection[];
  game_count?: number;
  encrypted?: boolean;
}

export type LibrarySyncState = "off" | "idle" | "syncing" | "needs_choice" | "needs_passphrase" | "error" | "offline" | "paused";
export type LibrarySyncChoice = "use-remote" | "use-local" | "merge-once";
export interface SyncSnapshot {
  name: string;
  created_at: string;
  games: number;
  bytes: number;
}

export interface SyncSnapshotList extends ApiBasicResponse {
  snapshots?: SyncSnapshot[];
}

export interface SyncSnapshotRestore extends ApiBasicResponse {
  created?: number;
  updated?: number;
  deleted?: number;
}

export interface LibrarySyncStatus extends ApiBasicResponse {
  state?: LibrarySyncState;
  /** True while this device is paused, also while a run started before the pause finishes. */
  paused?: boolean;
  location?: "" | "folder" | "dropbox" | "gdrive";
  folder_path?: string;
  account?: string;
  encrypted?: boolean;
  last_synced_at?: string;
  last_device?: string;
  last_error?: string;
  signin_error?: string;
  dropbox_available?: boolean;
  dropbox_unavailable_reason?: string;
  gdrive_available?: boolean;
  gdrive_unavailable_reason?: string;
  connecting?: boolean;
  /** Why a library choice is needed; set while state is "needs_choice". */
  choice_reason?: "" | "first" | "conflict" | "removal";
  covers?: OwnCoversStatus;
}

/** A game whose cover link is a path that wLib cannot use. */
export interface CoverPathLeft {
  game_id: number;
  title: string;
  path: string;
  /** "" before the first try. */
  reason: string;
}

/** "Sync your own covers" on this computer. The counts are there only while it is on. */
export interface OwnCoversStatus {
  /** False for a location that cannot hold covers, and without one. */
  available: boolean;
  on: boolean;
  total?: number;
  /** No cover moves now: sync is paused, or the library is not in sync yet. */
  waiting?: boolean;
  /** False until wLib has looked at the location once. */
  checked?: boolean;
  to_upload?: number;
  to_download?: number;
  /** Covers of other computers whose picture has not arrived. */
  not_there?: number;
  /** Why covers wait, in words. */
  problem?: string;
  problem_code?: string;
  paths?: CoverPathLeft[];
}

export interface OwnCoversAmount extends ApiBasicResponse {
  count?: number;
  bytes?: number;
  /** How many of the covers are still a path in the cover link. */
  paths?: number;
}

export interface LibraryBackupInspectResponse extends ApiBasicResponse {
  success: boolean;
  manifest?: LibraryBackupManifest;
  available_sections?: LibraryBackupSection[];
  counts?: LibraryBackupCounts;
  warnings?: LibraryBackupWarning[];
  ambiguous_games?: LibraryBackupAmbiguousGame[];
}

export interface LibraryBackupImportResponse extends ApiBasicResponse {
  success: boolean;
  created?: number;
  updated?: number;
  deleted?: number;
  skipped?: number;
  ambiguous?: number;
  warnings?: number;
  warning_records?: LibraryBackupWarning[];
  settings_updated?: number;
  companion_tools_updated?: number;
  companion_tools_skipped?: number;
  selected_sections?: LibraryBackupSection[];
  created_ids?: number[];
  updated_ids?: number[];
}

export type ExternalLibrarySource =
  | "f95checker"
  | "atlas"
  | "xlibrary"
  | "f69"
  | "playnite"
  | "gamelist"
  | "f95zone_library"
  | "lewdcorner_launcher";
export type ExternalLibraryMergeMode = "overwrite" | "fill_missing";

export interface ExternalLibraryDetectResponse extends ApiBasicResponse {
  success: boolean;
  source?: string;
  path?: string;
  checked?: string[];
}

export interface ExternalLibraryCounts {
  covers_to_copy?: number;
  covers_to_fill?: number;
  total_games: number;
  matched_games: number;
  new_games: number;
  wishlist_games?: number | undefined;
  ambiguous_games: number;
  skipped_no_identity: number;
  skipped_unreadable?: number;
  skipped_not_installed?: number | undefined;
  unusable_folders?: number | undefined;
  dropped_paths: number;
  warnings: number;
}

export interface ExternalLibraryInspectResponse extends ApiBasicResponse {
  success: boolean;
  source?: string;
  schema_version?: string | number;
  available_sections?: LibraryBackupSection[];
  counts?: ExternalLibraryCounts;
  warnings?: LibraryBackupWarning[];
  ambiguous_games?: LibraryBackupAmbiguousGame[];
}

export interface ExternalLibraryImportOptions {
  sections?: LibraryBackupSection[];
  merge_mode?: ExternalLibraryMergeMode;
  include_not_installed?: boolean | undefined;
}

// The external reader always applies metadata to matches and reports the
// follow-up metadata check the backend started for the imported games.
export interface ExternalLibraryImportResponse extends LibraryBackupImportResponse {
  source?: string;
  schema_version?: string | number;
  skipped_no_identity?: number;
  skipped_unreadable?: number;
  skipped_not_installed?: number | undefined;
  wishlist_games?: number | undefined;
  unusable_folders?: number | undefined;
  dropped_paths?: number;
  metadata_check?: "started" | "busy" | "none";
}

export type F95AccountList = "watched" | "bookmarks";

export type F95AccountErrorCode =
  | "no_extension"
  | "extension_outdated"
  | "login_required"
  | "blocked"
  | "not_a_list"
  | "rate_limited"
  | "timeout"
  | "fetch_failed"
  | "cancelled"
  | "busy"
  | "not_running"
  | "not_found"
  | "expired"
  | "empty"
  | "import_failed";

export interface F95AccountReadProgress {
  list?: F95AccountList;
  list_label?: string;
  page?: number;
  found?: number;
  total?: number | null;
}

export interface F95AccountListCounts {
  found: number;
  new: number;
  existing: number;
}

export interface F95AccountPreviewEntry {
  thread_id: string;
  title: string;
  version: string;
  developer: string;
  engine: string;
  prefixes: string[];
  lists: F95AccountList[];
  in_library: boolean;
}

export interface F95AccountPreview {
  lists: Record<F95AccountList, F95AccountListCounts>;
  total: number;
  new: number;
  existing: number;
  without_tags?: number;
  catalog_off?: boolean;
  entries: F95AccountPreviewEntry[];
}

export interface F95AccountResponse extends ApiBasicResponse {
  error_code?: F95AccountErrorCode | string;
}

export interface F95AccountReadStartResponse extends F95AccountResponse {
  read_id?: string;
}

export interface F95AccountReadStatus extends F95AccountResponse {
  read_id?: string;
  state?: "idle" | "running" | "done" | "error" | "cancelled" | "expired" | "imported";
  progress?: F95AccountReadProgress;
  preview?: F95AccountPreview;
}

export interface F95AccountImportResponse extends F95AccountResponse {
  added?: number;
  tagged?: number;
  without_tags?: number;
  added_ids?: number[];
  metadata_check?: "started" | "busy" | "none";
}

export interface SaveLocation {
  path: string;
  type: string;
  description: string;
  // false for the game's own folder: a lead only, never an automatic target
  eligible: boolean;
}

export type SaveBackupKeep = number | "all";

export interface GameSaveBackup {
  name: string;
  /** Why wLib made it ("manual", "restore", …); absent on backups from before wLib recorded it. */
  kind?: string;
  /** The game version at that time. For a version switch: the one played before. */
  version?: string;
  /** Only for a version switch: the version that was started. */
  next_version?: string;
}

export interface GameSavesResponse extends ApiBasicResponse {
  override: string;
  override_exists: boolean;
  detected: SaveLocation[];
  effective: string;
  effective_exists: boolean;
  backups: GameSaveBackup[];
  /** False when the chosen save backup folder is missing: `backups` is empty then. */
  backups_available: boolean;
  keep: SaveBackupKeep;
  /** The limit for automatic backups (kind "session"). */
  auto_keep: SaveBackupKeep;
  /** "Back up saves after playing" is on. */
  auto_backup: boolean;
}

/** What a change of the save backup folder means; `count` backups move. */
export interface SaveBackupMovePlan extends ApiBasicResponse {
  /** The checked folder; empty means the data folder. */
  folder: string;
  /** The folder is already in use. */
  same: boolean;
  /** False: the folder in use is missing, so its backups cannot be moved. */
  available: boolean;
  count: number;
  bytes: number;
}

export interface SaveBackupMoveStatus extends ApiBasicResponse {
  running: boolean;
  /** "checking", "copying", "cleaning", "undoing" or "recovering"; "" when idle. */
  phase: string;
  /** Bytes. */
  done: number;
  total: number;
  can_cancel: boolean;
  /** How the last move of this session ended; "" when none ran. */
  result: "" | "done" | "cancelled" | "failed";
  error: string;
  /** Some old copies are still there; the next start deletes them. */
  pending: boolean;
  /** Counts the moves of this session; 0 when none ran. */
  number: number;
  /** The folder that the last move was asked to use. */
  wanted: string;
  /** The folder in use now; empty means the data folder. */
  folder: string;
  available: boolean;
}

/** Where wLib keeps its data, and how the last change of it ended. */
export interface DataFolderInfo extends ApiBasicResponse {
  path: string;
  default_path: string;
  is_default: boolean;
  /** WLIB_DATA_DIR sets the folder, so it cannot be changed. */
  override: boolean;
  /** "" when there is nothing (more) to tell. */
  result: "" | "done" | "used" | "failed" | "cancelled";
  error: string;
  /** The folder that the last change asked for. */
  wanted: string;
  /** The other folder, and files in it that wLib could not delete. */
  left_in: string;
  left: string[];
  left_count: number;
  /** Another wLib used the library in `left_in`, so wLib leaves all of it there. */
  left_kept: boolean;
}

/** What a change of the data folder does. */
export interface DataFolderPlan extends ApiBasicResponse {
  /** "same": in use already. "use": a library is there. "move": the data moves. */
  action: "same" | "use" | "move";
  /** The final path; it can be a new `wLib` folder in the chosen one. */
  target: string;
  bytes: number;
  free: number;
  /** Other users of the computer may be able to read the files there. */
  exposed: boolean;
}

export interface GameSaveFolderResponse extends ApiBasicResponse {
  override?: string;
  override_exists?: boolean;
}

export interface GameSaveActionResponse extends ApiBasicResponse {
  message?: string;
  backup?: string;
  backups?: GameSaveBackup[];
}

export type RpgmSaveFormat = "mv" | "mz" | "xp" | "vx" | "vxace";

export interface RpgmSaveSlot {
  file: string;
  slot: number;
  format?: RpgmSaveFormat;
  modified: string;
  size: number;
  playtime: string;
  title: string;
}

export interface RpgmSavesListResponse extends ApiBasicResponse {
  slots: RpgmSaveSlot[];
}

export type RpgmInventoryKind = "item" | "weapon" | "armor";

export interface RpgmDatabaseEntry {
  id: number;
  name: string;
  kind: "item" | "key" | "hidden";
  description: string;
}

export interface RpgmNames {
  items: RpgmDatabaseEntry[];
  weapons: RpgmDatabaseEntry[];
  armors: RpgmDatabaseEntry[];
  actors: Record<string, string>;
  classes: Record<string, { name: string; expParams: number[] | null }>;
  switches: string[];
  variables: string[];
  currency: string;
  params: string[];
  mp_label?: string;
}

export interface RpgmInventoryRow {
  id: number;
  count: number;
  name: string;
  known: boolean;
  ref?: number | null;
}

export interface RpgmActorView {
  id: number;
  name: string;
  database_name: string;
  level: number | null;
  exp: number | null;
  class_id: number | null;
  class_name: string;
  has_curve: boolean;
  hp: number | null;
  mp: number | null;
  param_plus: number[];
  name_ref?: number | null;
  level_ref?: number | null;
  exp_ref?: number | null;
  hp_ref?: number | null;
  mp_ref?: number | null;
  param_plus_refs?: (number | null)[];
}

export interface RpgmValueRow {
  id: number;
  name: string;
  value: boolean | number | string | null;
  type: "bool" | "number" | "string" | "other";
  ref?: number | null;
}

export interface RpgmSaveView {
  gold: number | null;
  gold_ref?: number | null;
  inventory: Record<RpgmInventoryKind, RpgmInventoryRow[]>;
  actors: RpgmActorView[];
  switches: RpgmValueRow[];
  variables: RpgmValueRow[];
  missing: string[];
}

export type RgssRawNodeData =
  | { id: number; t: "nil" }
  | { id: number; t: "bool"; v: boolean; editable?: boolean }
  | { id: number; t: "int"; v: number | string; editable?: boolean }
  | { id: number; t: "float"; v: number | string; editable?: boolean }
  | { id: number; t: "str"; v: string; editable?: boolean }
  | { id: number; t: "sym"; v: string }
  | { id: number; t: "array"; items: RgssRawNodeData[] }
  | { id: number; t: "hash"; pairs: [RgssRawNodeData, RgssRawNodeData][]; default?: RgssRawNodeData }
  | { id: number; t: "object" | "struct"; class: string; ivars: [string, RgssRawNodeData][] }
  | { id: number; t: "userdef"; class: string; size: number }
  | { id: number; t: "usermarshal"; class: string; value: RgssRawNodeData }
  | { id: number; t: "extended"; module: string; inner: RgssRawNodeData }
  | { id: number; t: "userclass"; class: string; inner: RgssRawNodeData }
  | { id: number; t: "regexp"; v: string; options: number }
  | { id: number; t: "classref"; kind: string; v: string }
  | { id: number; t: "link"; to: number }
  | { id: number; t: "unknown" };

export type RpgmActorField = "name" | "level" | "exp" | "hp" | "mp" | "paramPlus";

export type RpgmPatch =
  | { op: "set"; path: (string | number)[]; value: boolean | number | string }
  | { op: "set_node"; node: number; value: boolean | number | string }
  | { op: "set_count"; kind: RpgmInventoryKind; id: number; count: number }
  | { op: "set_switch"; id: number; value: boolean }
  | { op: "set_variable"; id: number; value: number | string }
  | { op: "set_actor"; id: number; field: RpgmActorField; value: number | string; index?: number };

export interface RpgmSaveLoadResponse extends ApiBasicResponse {
  format: RpgmSaveFormat;
  size: number;
  // a string: nanosecond timestamps exceed JS's safe integer range
  mtime_ns: string;
  // SHA-256 of the loaded bytes; writeRpgmSave must send it back
  revision: string;
  view: RpgmSaveView;
  names: RpgmNames;
  raw: Record<string, unknown> | RgssRawNodeData[];
}

export interface RpgmSaveWriteResponse extends ApiBasicResponse {
  backup?: string;
  message?: string;
  backups?: GameSaveBackup[];
}

export interface StoreLink {
  source: string;
  id: string;
  url: string;
}

export interface NoteLink {
  url: string;
  label: string;
}

export interface PersonalBookmark {
  label: string;
  url: string;
}

export interface CatalogThreadEntry {
  title?: string;
  developer?: string;
  version?: string;
  coverImage?: string;
  tags?: string;
  rating?: number | string;
  engine?: string;
  thread_completed?: boolean | null;
  thread_onhold?: boolean | null;
  thread_abandoned?: boolean | null;
  thread_states_seen_at?: string | null;
  links?: StoreLink[];
}

export interface LewdCornerPartner {
  lc_url?: string;
  f95_url?: string;
  // Returned for both F95 and LewdCorner thread URLs when the catalog lists them.
  catalog_entry?: CatalogThreadEntry;
}

// `better_source` is the stored token of "Additional source available".
export type SourceIssue = "better_source" | "source_gone" | "source_off";

// What attaching a catalog partner would add (`core/sources/issues.py`).
export type SourceBenefit = "version" | "status" | "build" | "artwork" | "gallery" | "metadata";

export interface SourceSuggestion {
  site: string;
  external_id: string;
  benefits: SourceBenefit[];
  /** The benefits local catalog values back now; the others are potential. */
  observed?: SourceBenefit[] | undefined;
}

export interface GameRecord {
  note_links?: NoteLink[];
  links?: StoreLink[];
  gamemode?: "default" | "on" | "off";
  mangohud?: "default" | "on" | "off";
  gamescope?: "default" | "on" | "off";
  // Per-game gamescope overrides; "" uses the global value.
  gamescope_resolution?: string;
  gamescope_scaler?: "" | GamescopeScaler;
  gamescope_filter?: "" | GamescopeFilter;
  gamescope_args?: string;
  // Where an .html target opens: "" follows the Settings default.
  html_player?: "" | "builtin" | "browser";
  sandbox_enabled?: boolean;
  block_network?: boolean;
  // Set once the user edits the tags; F95 backfill then never refills them.
  tags_user_edited?: boolean;
  // The last F95 tag list wLib saw; null means no baseline yet.
  f95_tags?: string | null;
  // User-added tags that the last F95 tag list also has (core/f95_tags.py).
  user_f95_tags?: string;
  /** Tag contributor policy; null when never written. */
  tag_policy?: GameTagPolicy | null;
  /** Explicit personal tag edits; null when never written. */
  tag_edits?: GameTagEdits | null;
  /** Gallery sources and order; null when never written. In backups and sync. */
  gallery_choice?: GameGalleryChoice | null;
  /** Version and status tracking of this game; null when never written. In backups and sync. */
  tracking_policy?: GameTrackingPolicy | null;
  /** Download source order and purchase preference of this game; null when never written. In backups and sync. */
  download_policy?: DownloadPolicy | null;
  /**
   * Present when an explicit tracking policy applies. `latest_version`,
   * `latest_site` and the thread flags then show the tracked result; the
   * automatic (legacy) values are in `tracking.<role>.automatic_value`.
   */
  tracking?: GameTracking;
  /** The cover has a class this device hides; no remote or cached copy shows. */
  cover_restricted?: boolean;
  id: number;
  title: string;
  exe_path: string;
  /** Independent ownership classification ("owned", "wishlist", "unknown"). */
  ownership?: GameOwnership | "" | undefined;
  f95_url?: string;
  lc_url?: string;
  lc_catalog_tier?: string;
  /** The stored DLsite account bought this game's DLsite work: the build picker offers DLsite. */
  dlsite_owned?: boolean;
  /** Computed device-local source issues; omitted when empty. */
  source_issues?: SourceIssue[] | undefined;
  source_suggestions?: SourceSuggestion[] | undefined;
  lc_mode?: "" | "on" | "off";
  version?: string;
  latest_version?: string;
  f95_latest_version?: string;
  f95_latest_at?: string;
  lc_latest_version?: string;
  lc_latest_at?: string;
  latest_site?: string;
  primary_source?: string;
  ignored_sources?: string[];
  /**
   * The listing chosen as each non-forum provider's default (`{provider: id}`).
   * `null` when never chosen; `{}` after an explicit clear.
   */
  source_listings?: Record<string, string> | null;
  /** The source each field follows (`{field: "site" | "site:id"}`); null when never chosen. */
  metadata_field_choices?: Record<string, string> | null;
  /** Fields copied as personal values; null when never written. */
  metadata_personal_fields?: string[] | null;
  /** Local only: no unsolicited catalog suggestions. Explicit search still works. */
  match_excluded?: boolean;
  /** Rejected catalog identities (`kind:id`); groups sharing one are never suggested. */
  match_rejections?: string[];
  // One series per game ("" none) and its free position label.
  series?: string;
  series_order?: string;
  /** Host commands run before the launch and after the exit (core/launch_commands.py). */
  pre_launch_command?: string;
  post_exit_command?: string;
  /** 1 when an import set the commands and they wait for Allow. Device-local. */
  launch_commands_review?: number | boolean;
  /** EasyRPG Player for RPG Maker 2000/2003: "" host default, "on", "off". */
  easyrpg_mode?: string;
  /** Scripts of the RPG Maker Linux runner: "" default, "none", or ids with commas. */
  runner_scripts?: string;
  /** NW.js version for the RPG Maker Linux runner; "" is the newest installed one. */
  nwjs_version?: string;
  cover_image_path?: string;
  /** The cover link has a temporary key, so it does not sync. */
  cover_link_temporary?: boolean;
  cover_local?: string | null;
  cover_local_url?: string;
  cover_cache_url?: string;
  cover_card_still_url?: string;
  cover_card_anim_url?: string;
  cover_animated?: boolean;
  cover_image?: string;
  tags?: string | string[];
  rating_site?: string;
  rating?: string;
  // Positive F95 review count, or null when unknown.
  rating_count?: number | null;
  // When the F95 rating was read (UTC ISO); "" when unknown.
  rating_updated_at?: string;
  developer?: string;
  // Portable user-authored game details (core/manual_details.py).
  publisher?: string;
  release_date?: string;
  translation_status?: TranslationStatus | "";
  development_status?: DevelopmentStatus | "";
  user_screenshots?: string[];
  // Portable user-managed web bookmarks (core/personal_bookmarks.py).
  personal_bookmarks?: PersonalBookmark[];
  // Portable per-game and per-field metadata locks (core/metadata_locks.py).
  metadata_locked?: boolean | number;
  locked_fields?: LockableField[];
  // F95 first-post details, filled from the catalog and editable in the Info tab.
  overview?: string;
  original_title?: string;
  aliases?: string[];
  // The Language text as written, e.g. "English (MTL), Japanese".
  language?: string;
  external_links?: string[];
  engine?: string;
  status?: string;
  play_status?: string;
  finished_version?: string;
  /** When the game was set to Completed; "" when it is not known. */
  completed_at?: string;
  last_played_version?: string;
  /** Device-local: the installed version that synced computers share while the files here are of `version`; else null. */
  synced_version?: string | null;
  skipped_version?: string;
  update_checks_off?: boolean;
  /** When a check of this device last read the version, and when one last failed (UTC, "" never). */
  update_checked_at?: string;
  update_check_failed_at?: string;
  playtime_seconds?: number;
  // Timestamps are nullable columns: a game that was never played reports
  // null for last_played, and older rows carry no date_added.
  last_played?: string | null;
  last_installed_at?: string | null;
  date_added?: string | null;
  command_line_args?: string;
  run_japanese_locale?: boolean;
  run_wayland?: boolean;
  display_server?: GameDisplayServer;
  auto_inject_ce?: boolean;
  custom_prefix?: string;
  proton_version?: string;
  save_path_override?: string;
  /** Name of the default launch target; empty shows "Default". */
  default_target_label?: string;
  /** Version of the default target. It differs from `version` when the default is a part that does not hold the installed release. */
  default_target_version?: string;
  launch_mode?: LaunchMode;
  /** The default target's own launch mode (Linux); empty follows `launch_mode`. */
  default_launch_mode?: TargetLaunchMode;
  is_favorite?: boolean;
  rating_graphics?: number;
  rating_story?: number;
  rating_fappability?: number;
  rating_gameplay?: number;
  thread_main_post_last_edit_at?: string | null;
  thread_main_post_checked_at?: string | null;
  thread_completed?: boolean | number;
  // The thread's On Hold and Abandoned prefixes: null is unknown, 0 not set, 1 set.
  thread_onhold?: number | null;
  thread_abandoned?: number | null;
  launch_targets?: LaunchTarget[];
  update_trial?: UpdateTrial | null;
  // Decoded collection membership; names always match the collection list.
  collections?: string[];
  // Remote screenshot URLs collected from the thread starter post.
  screenshots?: string[];
  // Notes markdown stored in games.progress.
  progress?: string;
  // F95 metadata is still being fetched in the background after adding.
  metadata_pending?: boolean;
}

export type StatsPeriodKind = "month" | "year" | "all";
/** `game_id` is null for a removed game. */
export interface StatsGameRef {
  game_id: number | null;
  title: string;
  removed: boolean;
}
export interface StatsRankedGame extends StatsGameRef {
  seconds: number;
}
export interface StatsTag {
  name: string;
  seconds: number;
  /** Shares go from 0 to 1. */
  share: number;
  library_share: number;
  played_games: number;
  in_library: boolean;
}
/** Days are "2027-03-04" on the clock where the game was played. */
export interface StatsDay {
  date: string;
  seconds: number;
}
export interface StatsStreak {
  days: number;
  start: string;
  end: string;
}
/** `month` is "2027-03". */
export interface StatsMonth {
  month: string;
  seconds: number;
}
export type StatsBadgeId =
  | "time_well_spent" | "around_the_block" | "going_steady" | "regular" | "one_more_scene"
  | "night_owl" | "happy_ending" | "patch_notes_fan" | "old_flame" | "backlog_buster";
/** Time values are in seconds. `level` 0 is not earned. */
export interface StatsBadge {
  id: StatsBadgeId;
  levels: number[];
  value: number;
  level: number;
}
export interface StatsRemovedGame {
  uid: string;
  title: string;
  seconds: number;
  removed_at: string;
}
export interface StatsRecap {
  finished: boolean;
  seconds: number;
  seconds_before: number | null;
  top_games: StatsRankedGame[];
  tags: StatsTag[];
  first_played: StatsGameRef[];
  completed: StatsGameRef[];
  longest_streak: StatsStreak | null;
  busiest_month: StatsMonth | null;
}
/** The numbers of a period (core/play_stats.py). Library, badges and removed games are the same for every period. */
export interface PlayStats {
  success: true;
  period: { kind: StatsPeriodKind; year: number; month: number };
  today: string;
  first_month: string;
  played_ever: boolean;
  totals: { seconds: number; sessions: number; games: number; completed: number; undated_seconds: number };
  calendar: { start: string; end: string; days: StatsDay[] };
  games: StatsRankedGame[];
  tags: { top: StatsTag[]; standout: StatsTag[]; games_missing: number };
  records: {
    longest_session: (StatsRankedGame & { date: string }) | null;
    longest_streak: StatsStreak | null;
    best_day: StatsDay | null;
    busiest_month: StatsMonth | null;
    /** Only for All time. */
    current_streak: number | null;
  };
  recap: StatsRecap | null;
  library: {
    games: number;
    installed: number;
    wishlisted: number;
    never_played: number;
    statuses: { status: string; games: number }[];
  };
  badges: StatsBadge[];
  removed: StatsRemovedGame[];
}

export interface PlaySession {
  id: number;
  game_id: number;
  version: string;
  started_at: string;
  ended_at: string | null;
  duration_seconds: number;
}

export interface VersionEvent {
  id: number;
  game_id: number;
  version: string;
  kind: string;
  at: string;
}

export interface PlaytimeTickDetail {
  gameId: number;
  delta: number;
  isFinal: boolean;
  lastPlayedVersion: string;
  sessionId: number;
}

export interface MkxpzStatus {
  installed: boolean;
  path: string;
}

export interface RunnerInstallability {
  supported: boolean;
  can_install: boolean;
  missing_tools: string[];
  reason: string;
}

export interface RpgmakerLinuxRunnerStatus {
  available: boolean;
  path: string;
  source: string;
  configured_path: string;
  error: string;
  mkxpz?: MkxpzStatus;
  installable?: RunnerInstallability;
}

export interface RpgmakerRunnerInstallStatus extends ApiBasicResponse {
  running: boolean;
  target: "runner" | "mkxpz" | "";
  stage: string;
  done: number;
  total: number;
  error: string;
}

export interface AutoLaunchRuntime {
  runtime: "rpgmaker_linux" | "easyrpg" | "default";
  /** "rm2k": an RPG Maker 2000/2003 game (EasyRPG Player can run it). */
  engine: "mv" | "mz" | "mkxpz" | "rm2k" | "";
  reason: string;
}

export type HostPlatform = "linux" | "windows" | "unsupported";

export interface SandboxStatus {
  status: "ready" | "missing" | "unusable";
  tool: string;
  path: string;
  version: string;
  reason: string;
}

/** Where wLib found Locale Emulator's LEProc.exe on this Windows PC. */
export interface LocaleEmulatorStatus {
  status: "ready" | "missing" | "unusable";
  path: string;
  reason: string;
}

export interface SandboxInstallInfo {
  platform: HostPlatform;
  tool: string;
  command: string;
  can_install: boolean;
  pkexec_available: boolean;
  download_url: string;
  package_manager: string;
}

export interface CompanionTool {
  id: number;
  name: string;
  kind: "wine" | "native" | "command";
  path: string;
  arguments: string;
  show_on_all_games: boolean;
  sort_order: number;
}

export type CompanionToolInput = Omit<CompanionTool, "id"> & { id?: number };
export interface GameCompanionTool extends CompanionTool { visible: boolean; overridden: boolean }
export interface CompanionToolsResponse<T = CompanionTool> extends ApiBasicResponse { tools?: T[] }
export interface CompanionToolResponse extends ApiBasicResponse { tool?: CompanionTool }

export interface PlatformCapabilities {
  platform: HostPlatform;
  sandbox: "bwrap" | "sandboxie" | null;
  native_windows_launch: boolean;
  wine_proton: boolean;
  /** The per-game Japanese locale option works here: Wine/Proton locale on Linux, Locale Emulator on Windows. */
  japanese_locale: boolean;
  runtime_installers: boolean;
  wayland: boolean;
  gaming_mode: boolean;
  rpgmaker_linux: boolean;
  companion_tools: boolean;
  cheat_engine_injection: boolean;
  launch_modes: LaunchMode[];
  data_dir: string;
  cache_dir: string;
  extension_dir: string;
}

export type TorrentSeedMode = "ask" | "always" | "never";
export type DisplayServer = "auto" | "x11" | "wayland";
export type GameDisplayServer = "default" | DisplayServer;

export type GamescopeWindowMode = "fullscreen" | "borderless" | "windowed";
export type GamescopeScaler = "auto" | "integer" | "fit" | "fill" | "stretch";
export type GamescopeFilter = "linear" | "nearest" | "fsr" | "nis" | "pixel";

/** How to install a missing host tool. */
export interface ToolInstallHint {
  /** Empty when no known package manager was found. */
  command: string;
  package_manager: string;
  /** The command is a line for the NixOS configuration. */
  nixos: boolean;
}

/** The missing tools only. */
export type PerformanceToolHints = Partial<Record<"gamemode" | "mangohud", ToolInstallHint>>;

/** Gamescope on the host, and the install command when it is missing (empty when installed). */
export interface GamescopeStatus extends ToolInstallHint {
  installed: boolean;
}

/** Global gamescope settings. Resolutions are `WxH` or "" (Auto); FPS limit "" is Off. */
export interface GamescopeSettings {
  gamescope_enabled: boolean;
  gamescope_window_mode: GamescopeWindowMode;
  gamescope_output_resolution: string;
  gamescope_game_resolution: string;
  gamescope_scaler: GamescopeScaler;
  gamescope_filter: GamescopeFilter;
  gamescope_fps_limit: string;
  gamescope_args: string;
}

export interface SettingsPayload extends Partial<GamescopeSettings> {
  easyrpg_player_path?: string;
  easyrpg_rtp_2000?: string;
  easyrpg_rtp_2003?: string;
  rpgmaker_runner_scripts?: string;
  pre_launch_command?: string;
  post_exit_command?: string;
  game_display_server?: DisplayServer;
  gamemode_enabled?: boolean;
  mangohud_enabled?: boolean;
  html_builtin_player?: boolean;
  web_player_devtools?: boolean;
  sandbox_new_games?: boolean;
  block_network_new_games?: boolean;
  sandboxie_custom_path?: string;
  locale_emulator_path?: string;
  update_notifications?: boolean;
  /** Device-local: what closing the window does. */
  close_behavior?: CloseBehavior;
  /** Device-local: no sleep while a download runs. */
  keep_awake_downloads?: boolean;
  /** Device-local: scrolling glides from the next start on (utils/smoothScrolling.ts). */
  smooth_scrolling?: boolean;
  /** Desktop notifications about downloads. In backups and sync. */
  download_notifications?: boolean;
  torrent_seed_mode?: TorrentSeedMode;
  torrent_seed_ratio?: number | string;
  torrent_seed_hours?: number | string;
  torrent_upload_limit_kib?: number | string;
  download_limit_kib?: number | string;
  download_max_active?: number | string;
  download_pause_while_playing?: boolean;
  download_pause_on_battery?: boolean;
  torrent_port_mapping?: boolean;
  torrent_watch_folder?: string;
  torrent_export_warning_accepted?: boolean;
  custom_play_statuses?: string[];
  /** The list `custom_play_statuses` was made from: what a sync changed since then stays. */
  custom_play_statuses_known?: string[];
  collections?: string[];
  new_game_collection?: string;
  library_filter_presets?: LibraryFilterPreset[];
  urm_rpa_path?: string;
  proton_path?: string;
  wine_prefix_path?: string;
  enable_logging?: boolean;
  rpgmaker_linux_runner_path?: string;
  library_folder?: string;
  library_folders?: string[];
  library_folder_pattern?: string;
  downloads_folder?: string;
  /** Device-local: parent folder whose `wLib downloads` subfolder holds new in-app downloads; empty means the data folder. */
  in_app_download_folder?: string;
  download_detection_enabled?: boolean;
  storage_recount_after_changes?: boolean;
  save_backup_keep?: SaveBackupKeep;
  /** Back up saves when a game closes (off by default). In backups and sync. */
  auto_backup_saves?: boolean;
  /** How many automatic save backups to keep per game ("all" or 1-99, default 5). In backups and sync. */
  auto_save_backup_keep?: SaveBackupKeep;
  /** Back up saves before launching a different version of a game. In backups and sync. */
  backup_saves_on_version_switch?: boolean;
  /** Device-local: how many kept previous versions to retain per game ("all" or 1-99). */
  previous_versions_keep?: SaveBackupKeep;
  /** Device-local: preselected old-version choice in Install Update ("remove", "try", or "keep"). */
  update_old_version?: UpdateOldVersionSetting;
  catalog_enabled?: boolean;
  /** Device-local: download optional catalog packages (gallery references). */
  catalog_optional_data?: boolean;
  /** Provider ids turned off in Settings. In backups and sync. */
  sources_off?: string[];
  /** Device-local: override shared sources_off on this device alone. */
  sources_override_enabled?: boolean;
  /** Device-local: provider ids turned off when sources_override_enabled is true. */
  sources_off_override?: string[];
  /** Device-local: suppress automatic game network activity on this device. */
  local_only?: boolean;
  /** "Add tags from LC, DLsite, VNDB, Steam and itch.io". In backups and sync. */
  source_tags_enabled?: boolean;
  /** The Stats page, and keeping the play history of removed games (on by default). In backups and sync. */
  stats_enabled?: boolean;
  /** Device-local store artwork content switches. */
  artwork_show_mature?: boolean;
  artwork_show_unclassified?: boolean;
  lc_enabled?: boolean;
  lc_plus_mode?: LcPlusMode;
  /** Device-local: last version whose "wLib updated" notice showed. */
  whats_new_seen_version?: string;
  /** Device-local: chosen browser id for links ("" for system default). */
  link_browser?: string;
  /** Device-local: display name of the chosen browser. */
  link_browser_name?: string;
  /** Device-local: open page links in a private window. */
  link_private_window?: boolean;
  /** Device-local: the code of a language of wLib, "" for "Same as computer". */
  language?: string;
  /** Device-local: the notice that wLib took the language of the computer has shown. A saved `language` sets it too. */
  language_notice_seen?: true;
  /** Device-local. Applies at the next start; Automatic clears graphics_fallback. */
  graphics_rendering?: GraphicsRendering;
}

export type LinkKind = "page" | "download" | "account";

export interface BrowserChoice {
  id: string;
  name: string;
  supports_private: boolean;
}

export interface ListBrowsersResponse extends ApiBasicResponse {
  browsers: BrowserChoice[];
  default_id: string;
  default_name: string;
}

export interface UrmStatusResponse extends ApiBasicResponse {
  renpy?: boolean;
  installed?: boolean;
  source_configured?: boolean;
}

export type GameToolEngine = "renpy" | "rpgm" | "rgss" | "unity" | "";
export type RenpyConsoleState = "off" | "on" | "developer";
export type RenpyExtractMode = "folder" | "in_place";
export type RpgmKeySource = "system" | "recovered" | "";

export interface GameToolSupportResponse extends ApiBasicResponse {
  engine?: GameToolEngine;
}

export interface RenpyArchive {
  name: string;
  size: number;
  // "RPA-3.0" etc., or "" when the header is not one wLib can read
  format: string;
}

export interface RenpyToolsState {
  console: RenpyConsoleState;
  archives: RenpyArchive[];
  urm: UrmStatusResponse;
}

export interface RpgmToolsState {
  encrypted: number;
  images: number;
  audio: number;
  // encrypted assets without a decrypted copy yet
  missing: number;
  key_source: RpgmKeySource;
  use_decrypted: boolean;
  backup: boolean;
}

export interface RgssArchive {
  name: string;
  size: number;
  // "RGSSAD v1", "RGSSAD v3", or "" when unsupported
  format: string;
  supported: boolean;
  entries: number;
}

export interface RgssToolsState {
  archives: RgssArchive[];
  missing: number;
  differs: number;
  use_extracted: boolean;
  backup: boolean;
}

export interface UnityBuild { platform: "windows" | "linux"; data_folder: string; backend: "mono" | "il2cpp" | ""; arch: "x86" | "x64" | ""; version: string }
export interface BepInExInstalled { version: string; major: number; backend: "mono" | "il2cpp"; complete: boolean; managed_by_wlib: boolean }
export interface UnityToolsState { build: UnityBuild; platform: "windows" | "linux"; installed: BepInExInstalled | null; has_backup: boolean; unity_libs: boolean }
export interface BepInExBuild { id: string; major: number; backend: "mono" | "il2cpp"; channel: "stable" | "pre" | "be"; date: string }
export interface BepInExVersions extends ApiBasicResponse { builds?: BepInExBuild[]; recommended?: BepInExBuild | null; warnings?: string[] }

export type DecensorPackId = "sw" | "uud";
export type DecensorTarget = "be5-mono" | "be6-mono" | "be6-il2cpp" | "be6-il2cpp-pre1";
export interface DecensorScan {
  asset_names: string[];
  code_names: string[];
  uud_keyword: boolean;
  live2d: boolean;
  unreadable_bundles: number;
  files_read: number;
  bytes_read: number;
  cancelled: boolean;
}
export type DecensorReasonCode =
  | "il2cpp"
  | "bepinex6_mono"
  | "live2d"
  | "romaji"
  | "uud_log"
  | "wider_search"
  | "name"
  | "code_name";
export interface DecensorReason { code: DecensorReasonCode; detail: string }
export interface DecensorRecommendation { pack: DecensorPackId; reasons: DecensorReason[]; uud_start: number }
export type DecensorPackReasonCode = "" | "unknown_build" | "needs_bepinex5" | "release_unavailable" | "asset_missing";
export interface DecensorPack {
  id: DecensorPackId;
  name: string;
  author: string;
  license: string;
  repo_url: string;
  version: string;
  release_url: string;
  available: boolean;
  reason_code: DecensorPackReasonCode;
  reason: string;
  options: number;
  most_likely: boolean;
}
export interface DecensorLogSummary { state: "not_played" | "loaded" | "not_loaded"; changed: number | null; errors: string[] }
export interface DecensorInstalled {
  pack: DecensorPackId;
  name: string;
  version: string;
  target: DecensorTarget;
  target_matches: boolean;
  option: number;
  options: number;
  option_plugins: string[];
  tried: number;
  exhausted: boolean;
  log: DecensorLogSummary;
}
export interface UnityDecensorState extends ApiBasicResponse {
  supported?: boolean;
  backend?: "mono" | "il2cpp";
  target?: DecensorTarget | "";
  target_label?: string;
  needs_bepinex?: boolean;
  scan?: DecensorScan | null;
  low_chance?: boolean;
  packs?: DecensorPack[];
  recommendation?: DecensorRecommendation | null;
  installed?: DecensorInstalled | null;
}
export interface DecensorScanResult extends ApiBasicResponse { scan?: DecensorScan; cancelled?: boolean }

export type RpgmPluginEngine = "mv" | "mz" | "unknown";
export type RpgmPluginIssueCode =
  | "missing_file"
  | "unsafe_name"
  | "missing_dependency"
  | "wrong_order"
  | "case_mismatch"
  | "duplicate";

export interface RpgmPluginIssue {
  code: RpgmPluginIssueCode;
  level: "warning" | "note";
  // plugins that a dependency or order issue names
  names: string[];
  // only for wrong_order
  direction?: "after" | "before";
}

export interface RpgmPluginEntry {
  // position in js/plugins.js; a switch acts on this entry
  index: number;
  name: string;
  description: string;
  enabled: boolean;
  // true when the engine loads this entry (on, and not a duplicate)
  loaded: boolean;
  can_enable: boolean;
  // true when wLib added this plugin to this game and its file still matches
  added?: boolean;
  // loaded MZ plugins that declare this one with @base
  needed_by: string[];
  issues: RpgmPluginIssue[];
}

export type RpgmPluginBackupState = "none" | "invalid" | "same" | "toggles" | "changed";

export interface RpgmPluginsBackup {
  state: RpgmPluginBackupState;
  reason: string;
}

export interface RpgmShelfPlugin {
  name: string;
  sha256: string;
  size: number;
  description: string;
  targets: string[];
  added_at: string;
}

export interface RpgmPluginsShelf {
  available: boolean;
  reason: string;
  plugins: RpgmShelfPlugin[];
}

export interface RpgmPluginAddAgainItem {
  name: string;
  description: string;
  enabled: boolean;
  targets: string[];
}

export type RpgmPluginSource = { path: string } | { shelf: string };

export type RpgmPluginPreviewWarningCode =
  | "wrong_engine"
  | "no_target_mz"
  | "missing_dependency"
  | "no_header"
  | "not_utf8"
  | "fixed_name_mismatch";

export interface RpgmPluginPreviewWarning {
  code: RpgmPluginPreviewWarningCode;
  target?: string;
  names?: string[];
}

export type RpgmPluginBlockerCode =
  | "invalid_name"
  | "already_in_list"
  | "file_conflict"
  | "shelf_unavailable";

export interface RpgmPluginBlocker {
  code: RpgmPluginBlockerCode;
  message: string;
}

export interface RpgmPluginShelfConflict {
  name: string;
  sha256: string;
  size: number;
}

export interface RpgmPluginInspectResponse extends ApiBasicResponse {
  name?: string;
  suggested_name?: string;
  suggested_from_fixed?: boolean;
  file_stem?: string;
  sha256?: string;
  size?: number;
  description?: string;
  targets?: string[];
  param_count?: number;
  fixed_names?: string[];
  engine?: RpgmPluginEngine;
  revision?: string;
  has_backup?: boolean;
  existing_identical?: boolean;
  shelf_conflict?: RpgmPluginShelfConflict | null;
  warnings?: RpgmPluginPreviewWarning[];
  blockers?: RpgmPluginBlocker[];
  can_add?: boolean;
}

export interface RpgmPluginAddOptions {
  name: string;
  sha256: string;
  revision: string;
  replace_shelf?: boolean;
}

export interface RpgmPluginAddAgainResultItem {
  name: string;
  added: boolean;
  error: string;
}

export interface RpgmPluginsState extends ApiBasicResponse {
  engine?: RpgmPluginEngine;
  readable?: boolean;
  reason?: string;
  // SHA-256 of js/plugins.js; empty when the file is missing
  revision?: string;
  entries?: RpgmPluginEntry[];
  backup?: RpgmPluginsBackup;
  restore_removes?: string[];
  add_again?: RpgmPluginAddAgainItem[];
  shelf?: RpgmPluginsShelf;
}

export interface RpgmPluginsAddAgainResponse extends RpgmPluginsState {
  results?: RpgmPluginAddAgainResultItem[];
}

export interface RpgmPluginShelfDeleteResponse extends ApiBasicResponse {
  deleted?: boolean;
  shelf?: RpgmPluginsShelf;
}

export interface GameToolsResponse extends ApiBasicResponse {
  engine?: GameToolEngine;
  renpy?: RenpyToolsState;
  rpgm?: RpgmToolsState;
  rgss?: RgssToolsState;
  unity?: UnityToolsState;
}

export interface GameToolStatus extends ApiBasicResponse {
  running: boolean;
  action: string;
  done: number;
  total: number;
  current: string;
  /** Then `done` and `total` are bytes. Every other step counts files. */
  downloading: boolean;
  cancel: boolean;
}

export interface RenpyExtractOptions {
  mode: RenpyExtractMode;
  output?: string;
}

export interface RgssExtractOptions {
  mode: "folder" | "in_place";
  output?: string;
}

export interface GameToolResult extends ApiBasicResponse {
  message?: string;
  warning?: string;
  cancelled?: boolean;
  // console switch
  state?: RenpyConsoleState;
  // extraction
  files?: number;
  bytes?: number;
  skipped?: number;
  skipped_scripts?: number;
  skipped_existing?: number;
  skipped_unsafe?: number;
  skipped_invalid?: number;
  failed?: number;
  unsupported?: string[];
  // decryption
  decrypted?: number;
  already?: number;
  key_source?: RpgmKeySource;
  use_decrypted?: boolean;
  // rgss switch
  use_extracted?: boolean;
}

export interface SourceProvider {
  id: string;
  display_name: string;
  capabilities: string[];
}

export interface SettingsResponse extends GamescopeSettings {
  /** EasyRPG Player program; empty finds it (host command, then wLib's copy). Path setting. */
  easyrpg_player_path: string;
  /** RTP folders for EasyRPG; empty 2003 uses the default Wine prefix's RTP. Path settings. */
  easyrpg_rtp_2000: string;
  easyrpg_rtp_2003: string;
  /** Runner scripts for games without their own choice: "" never set, "none", or ids with commas. */
  rpgmaker_runner_scripts: string;
  /** Host commands for every game: Before runs first, After runs last. In backups, not sync. */
  pre_launch_command: string;
  post_exit_command: string;
  /** An import set these commands; they wait for Allow. Device-local. */
  launch_commands_review: boolean;
  game_display_server: DisplayServer;
  gamemode_enabled: boolean;
  mangohud_enabled: boolean;
  html_builtin_player: boolean;
  /** F12 DevTools in the built-in player; applies to the next launch. In backups and sync. */
  web_player_devtools: boolean;
  sandbox_new_games: boolean;
  /** New games start with No internet on (on Windows, only when sandboxed). In backups and sync. */
  block_network_new_games: boolean;
  sandboxie_custom_path: string;
  /** Saved LEProc.exe path; empty uses auto-detection. Device-local path setting. */
  locale_emulator_path: string;
  /** After a torrent finishes. In backups and sync. */
  torrent_seed_mode: TorrentSeedMode;
  /** Stop seeding at this upload ratio; 0 means no ratio limit. */
  torrent_seed_ratio: number;
  /** Optional seeding time limit in hours; empty means none. */
  torrent_seed_hours: number | "";
  /** Device-local: KiB/s, 0 means unlimited. */
  torrent_upload_limit_kib: number;
  /** Device-local: the shared download speed limit for file hosts and torrents, KiB/s; 0 means unlimited. */
  download_limit_kib: number;
  /** Device-local: downloads at once, 1 to 5. */
  download_max_active: number;
  /** Device-local: downloads wait while a game started from wLib runs. */
  download_pause_while_playing: boolean;
  /** Device-local: downloads wait while the computer runs on battery. */
  download_pause_on_battery: boolean;
  torrent_port_mapping: boolean;
  /** Device-local: an external client's watch folder; empty means none. */
  torrent_watch_folder: string;
  /** Device-local: the user accepted the one-time passkey warning. */
  torrent_export_warning_accepted: boolean;
  tag_colors: Record<string, string>;
  update_notifications?: boolean;
  /** Device-local: what closing the window does. */
  close_behavior: CloseBehavior;
  /** Read-only: this desktop has a tray for "Always keep in the tray". */
  tray_available: boolean;
  /** Device-local: no sleep while a download runs. */
  keep_awake_downloads: boolean;
  /** Device-local: whether scrolling glides from the next start on. */
  smooth_scrolling: boolean;
  /** Desktop notifications about downloads. In backups and sync. */
  download_notifications: boolean;
  custom_play_statuses: string[];
  collections: string[];
  /** The manual collection that new games join; "" for none. In backups and sync. */
  new_game_collection: string;
  library_filter_presets: LibraryFilterPreset[];
  urm_rpa_path: string;
  proton_path: string;
  wine_prefix_path: string;
  enable_logging: boolean;
  rpgmaker_linux_runner_path: string;
  rpgmaker_linux_runner_status: RpgmakerLinuxRunnerStatus;
  library_folder: string;
  library_folders: string[];
  library_folder_pattern: string;
  downloads_folder: string;
  downloads_folder_exists: boolean;
  /** Device-local: parent folder for new in-app downloads; empty means `<data dir>/downloads`. */
  in_app_download_folder: string;
  in_app_download_folder_exists: boolean;
  download_detection_enabled: boolean;
  storage_recount_after_changes: boolean;
  save_backup_keep: SaveBackupKeep;
  /** Back up saves when a game closes (off by default). In backups and sync. */
  auto_backup_saves: boolean;
  /** How many automatic save backups to keep per game ("all" or 1-99, default 5). In backups and sync. */
  auto_save_backup_keep: SaveBackupKeep;
  /** Device-local, read-only here: startSaveBackupMove() changes it. Empty means the data folder. */
  save_backup_folder: string;
  save_backup_folder_available: boolean;
  /** Back up saves before launching a different version of a game (on by default). In backups and sync. */
  backup_saves_on_version_switch: boolean;
  /** Device-local: how many kept previous versions to retain per game ("all" or 1-99, default 1). */
  previous_versions_keep: SaveBackupKeep;
  /** Device-local: preselected old-version choice in Install Update ("remove", "try", or "keep", default "remove"). */
  update_old_version: UpdateOldVersionSetting;
  providers: SourceProvider[];
  catalog_enabled: boolean;
  catalog_optional_data: boolean;
  /** Shared provider ids the user turned off in Settings, in provider order. */
  sources_off: string[];
  /** Device-local: true when this device overrides shared sources_off. */
  sources_override_enabled: boolean;
  /** Device-local: provider ids turned off when sources_override_enabled is true. */
  sources_off_override: string[];
  /** Read-only effective provider ids turned off on this device. */
  effective_sources_off: string[];
  /** Device-local: true when automatic game network traffic is blocked on this device. */
  local_only: boolean;
  /** "Add tags from LC, DLsite, VNDB, Steam and itch.io" (on by default). In backups and sync. */
  source_tags_enabled: boolean;
  /** The Stats page, and keeping the play history of removed games (on by default). In backups and sync. */
  stats_enabled: boolean;
  /** Removed games with a kept play history, for the question that turns Stats off. */
  removed_games_count: number;
  /** Device-local: show store artwork classed as mature (on by default). */
  artwork_show_mature: boolean;
  /** Device-local: show store artwork with no class (on by default). */
  artwork_show_unclassified: boolean;
  lc_enabled: boolean;
  /** The effective LC Plus state: Yes, or Auto with Plus detected on this device. */
  lc_plus: boolean;
  lc_plus_mode: LcPlusMode;
  lc_plus_detected: LcPlusTier;
  lc_plus_detected_at: string;
  lc_plus_check: LcPlusCheck;
  /** Device-local: last version whose "wLib updated" notice showed; never exported or synced. */
  whats_new_seen_version: string;
  /** Device-local: chosen browser id for links ("" for system default). */
  link_browser: string;
  /** Device-local: display name of the chosen browser. */
  link_browser_name: string;
  /** Device-local: open page links in a private window. */
  link_private_window: boolean;
  /** Device-local: the code of a language of wLib, "" for "Same as computer". */
  language: string;
  /** Device-local: the notice about the language (utils/languageNotice.ts) has shown, or the user chose one. */
  language_notice_seen: boolean;
  /** Read-only: every language of wLib, each with its own name for itself. */
  languages: { code: string; name: string }[];
  /** Device-local: Automatic (GPU) or Software. Applies at the next start. */
  graphics_rendering: GraphicsRendering;
  /** Device-local, read-only: set after a GPU failure switched to Software; null otherwise. */
  graphics_fallback: GraphicsFallback | null;
}

export type StorageCleanupActionId =
  | "download_archives"
  | "unpack_leftovers"
  | "removed_game_data"
  | "save_backups"
  | "proton_builds"
  | "cover_cache"
  | "bepinex_cache"
  | "catalog_optional";

/**
 * How much a cleanup action can lose: `safe` caches and leftovers come back by
 * themselves, `review` files come back only with a new download, and `risky`
 * files can hold game saves.
 */
export type StorageCleanupTier = "safe" | "review" | "risky";

export interface StorageCategoryReport {
  id: string;
  label: string;
  bytes: number;
  files: number;
  percent: number;
  /** The folder was not available during the scan: the size is unknown, not 0. */
  unavailable?: boolean;
}

export interface StorageGameParts {
  game: number;
  saves: number;
  player: number;
  sandbox: number;
  prefix: number;
}

export interface StorageGameRow {
  versions?: { target_id: number; label: string; root: string; nested: string; bytes: number; /** A season or episode of the game, not another version. */ part?: boolean }[];
  game_id: number;
  title: string;
  root: string;
  root_source: "picked" | "pattern" | "climb" | "marker" | "exe_dir" | "";
  exe_path: string;
  picked: boolean;
  uncertain: boolean;
  unsafe: boolean;
  unsafe_reason: string;
  unavailable: boolean;
  changed: boolean;
  shared_with: string[];
  shared_with_ids: number[];
  parts: StorageGameParts;
  torrent_bytes: number;
  total_bytes: number;
}

export interface StorageActionSummary {
  bytes: number;
  count: number;
}

export interface StorageReport {
  version: number;
  scanned_at: string;
  scanned_at_epoch: number;
  total_bytes: number;
  total_files: number;
  skipped_entries: number;
  categories: StorageCategoryReport[];
  games: Record<string, StorageGameRow>;
  actions: Record<string, StorageActionSummary>;
}

export interface StorageCleanupAction {
  id: StorageCleanupActionId;
  label: string;
  tier: StorageCleanupTier;
  bytes: number;
  count: number;
  blocked_reason: string;
  what_stays: string;
  warning: string;
}

export interface StorageStateResponse extends ApiBasicResponse {
  task: "idle" | "scan" | "recount" | "cleanup";
  scanning: boolean;
  cleanup_running: boolean;
  game_running: boolean;
  completed_units: number;
  total_units: number;
  files_counted: number;
  bytes_counted: number;
  current_label: string;
  stopped_reason: "" | "user" | "game";
  last_error: string;
  report: StorageReport | null;
  actions: StorageCleanupAction[];
}

export interface StorageCleanupPreviewResponse extends ApiBasicResponse {
  preview_id?: string;
  action?: StorageCleanupActionId;
  label?: string;
  tier?: StorageCleanupTier;
  count?: number;
  bytes?: number;
  what_stays?: string;
  warning?: string;
  /** The largest targets by name, for the confirmation (none for the cover cache). */
  items?: StorageCleanupPreviewItem[];
  /** How many targets the `items` list leaves out. */
  more_items?: number;
  code?: string;
}

export interface StorageCleanupPreviewItem {
  label: string;
  bytes: number;
}

export interface StorageCleanupRunResponse extends ApiBasicResponse {
  action?: StorageCleanupActionId;
  freed_bytes?: number;
  removed?: number;
  failed?: number;
  skipped?: number;
  code?: string;
}

export interface StorageGameFolderResponse extends ApiBasicResponse {
  root?: string;
  cleared?: boolean;
}

export type LcPlusMode = "auto" | "yes" | "no";
/** The detected LC tier; "" when not detected yet. */
export type LcPlusTier = "plus" | "standard" | "";
/** Whether "Check now" can run. */
export type LcPlusCheck = "ready" | "no_extension" | "no_catalog";
export interface LcPlusStatus {
  lc_plus: boolean;
  lc_plus_mode: LcPlusMode;
  lc_plus_detected: LcPlusTier;
  lc_plus_detected_at: string;
  lc_plus_check: LcPlusCheck;
}
export interface CheckLcPlusResponse extends ApiBasicResponse, Partial<LcPlusStatus> {
  code?: string;
  running?: boolean;
  /** Every page tried said nothing about the tier. */
  checked_without_result?: boolean;
}

export interface CatalogSourceStatus {
  count: number | null;
  updated_at: string | null;
}

export interface CatalogOptionalPackage {
  /** Bytes on disk. */
  size: number;
  /** Listings the package covers. */
  rows: number;
  /** False when it was verified for another catalog build; then it is not read. */
  active: boolean;
  installed_at?: string | null;
}

/** Optional catalog data: device-local, off by default. */
export interface CatalogOptionalStatus {
  enabled: boolean;
  packages: Record<string, CatalogOptionalPackage>;
  last_check?: string | null;
  last_error?: string | null;
}

export interface CatalogStatusResponse extends ApiBasicResponse {
  enabled?: boolean;
  installed?: boolean;
  built_at?: string | null;
  sources?: Record<string, CatalogSourceStatus>;
  last_check?: string | null;
  last_error?: string | null;
  checking?: boolean;
  started?: boolean;
  optional?: CatalogOptionalStatus;
}

export type OnboardingStatus = "" | "done" | "skipped";
export type OnboardingFinishStatus = "done" | "skipped";
/** Welcome, Information sources ("catalog") and Build your library ("import"). */
export type OnboardingStepId = "welcome" | "catalog" | "import";
/** fresh and pending open setup; existing and finished get the introduction. */
export type OnboardingProfile = "fresh" | "pending" | "existing" | "finished";

export interface OnboardingStateResponse extends ApiBasicResponse {
  status?: OnboardingStatus;
  step?: OnboardingStepId | "";
  catalog_held?: boolean;
  profile?: OnboardingProfile;
  /** Show the one-time feature introduction on this device. */
  intro?: boolean;
}

export interface OnboardingStepResponse extends ApiBasicResponse {
  step?: OnboardingStepId;
}

export interface OnboardingFinishResponse extends ApiBasicResponse {
  status?: OnboardingFinishStatus;
  catalog_started?: boolean;
}

export interface OnboardingReleaseHoldResponse extends ApiBasicResponse {
  released?: boolean;
  started?: boolean;
}

export type DiscoverSite = "f95" | "lc" | "dlsite" | "vndb" | "ryuugames" | "steam" | "itch" | "animesharing";
export type DiscoverSort = "updated" | "rating" | "released" | "added" | "title" | "for_you";
export type DiscoverStatus = "ongoing" | "completed" | "onhold" | "abandoned";

export interface DiscoverLibraryMark {
  game_id: number;
  state: "installed" | "in_library" | "wishlisted";
}

export interface OwnershipReviewCandidate {
  id: number;
  title: string;
  developer: string;
  play_status: string;
  version: string;
  playtime_seconds: number;
  session_count: number;
  last_installed_at: string;
}

export interface OwnershipReviewResponse extends ApiBasicResponse {
  dismissed: boolean;
  candidates: OwnershipReviewCandidate[];
}

export interface ApplyOwnershipReviewResponse extends ApiBasicResponse {
  updated?: number;
  changed_game_ids?: number[];
}

/**
 * Optional community evidence of one listing, from the local catalog only
 * (`catalog_listing_observations`). Absent keys are unknown, never "no".
 */
export interface ListingObservations {
  /** Known platform names: windows, linux, mac, android, ios, web. */
  platforms?: string[];
  /** The OS line as the listing writes it. */
  platform_text?: string;
  /** The release date the listing states (ISO date). */
  release_date?: string;
  /** F95's "Thread Updated" label (ISO date). */
  thread_updated?: string;
  /** When the F95 first post was last edited (UTC). */
  edited_at?: string;
  /** LC's "Latest Update" field (ISO date). */
  version_date?: string;
  censored?: "yes" | "no";
  translator?: string;
  /** A hint from the listing's own text, not a verified status. */
  translation?: "machine" | "fan" | "official";
  aliases?: string[];
  original_language?: string;
  official_languages?: string[];
  /** Anime-Sharing: the uploader's prefix label. */
  upload_language?: string;
  /** Anime-Sharing: language words in the thread title. */
  title_languages?: string[];
  /** Anime-Sharing: the number of an explicit version marker. */
  version?: string;
  /** A qualified list preview; only given while remote images may load. */
  preview_url?: string;
  // Store facts (enrich-store-provider-metadata). None of them means a
  // purchase, a build version or a managed installation.
  /** DLsite: languages its verified option codes name. */
  languages?: string[];
  /** Steam: each language with the roles Steam lists. */
  language_support?: SteamLanguageSupport[];
  /** Steam publishers; never the developer. */
  publishers?: string[];
  /** A store series (DLsite series, Steam franchise); never the user's series. */
  series?: string[];
  /** DLsite credited roles, such as { scenario: [...], voice: [...] }. */
  creators?: Record<string, string[]>;
  /** DLsite: the product numbers of one edition group. Each is its own work. */
  editions?: StoreEdition[];
  /** DLsite product links: evidence only, never a group or a purchase. */
  translation_role?: "original" | "translation";
  translation_of?: string;
  translations?: string[];
  translation_language?: string;
  /** Steam's own review label and its original scale. */
  review_label?: string;
  review_score?: number;
  review_percent?: number;
  review_count?: number;
  /** Steam: how much of the release date is known. */
  release_precision?: "day" | "month" | "quarter" | "year";
  /** An upcoming Steam app's planned period ("2032-10", "2032-Q4", "2032"). */
  release_planned?: string;
  coming_soon?: boolean;
  coming_soon_text?: string;
  original_release_date?: string;
  early_access?: boolean;
  /** DLsite: the listing's last edit. Not a file change. */
  listing_updated?: string;
  /** DLsite: the content file's own date. */
  file_date?: string;
  file_type?: string;
  /** Bytes. */
  file_size?: number;
  /** Steam artwork by role, from optional catalog data. */
  artwork?: Record<string, string>;
  // VNDB work and release evidence (enrich-vndb-metadata).
  /** Each title with its language; `main` is the original language's title. */
  titles?: VndbTitle[];
  /** VNDB's platform codes, also those without a wLib name (ps2, psp, ...). */
  platform_codes?: string[];
  /** VNDB's units: category 1 (very short) to 5 (very long), average minutes and votes. */
  length?: { category?: number; minutes?: number; votes?: number };
  relations?: VndbRelation[];
  /** The cover's size and content class; "unclassified" means no votes. */
  cover?: { width?: number; height?: number; content: VndbContent };
  /** Screenshots per content class, from optional catalog data. */
  screenshot_content?: Partial<Record<VndbContent, number>>;
  /** Every release of the work, from optional catalog data. */
  releases?: VndbRelease[];
  /** Facts of the releases a linked DLsite or Steam listing names; each only when they agree. */
  edition?: { release_ids: string[]; engine?: string };
  /** Known values that differ between releases, with the releases stating each. */
  release_conflicts?: Partial<Record<"engine", { value: string; release_ids: string[] }[]>>;
  /** When the release evidence was read. */
  releases_observed_at?: string;
  /** The data's source and license. Shown with the values. */
  attribution?: string;
  /** When the catalog builder read these values. */
  observed_at?: string;
}

export type VndbContent = "safe" | "suggestive" | "explicit" | "violent" | "unclassified";

export interface VndbTitle {
  lang: string;
  title: string;
  latin?: string;
  official?: boolean;
  main: boolean;
}

export interface VndbRelation {
  vn_id: string;
  /** VNDB's relation code: seq, preq, fan, side, alt, ... */
  relation: string;
  official?: boolean;
}

/** One VNDB release. Every value belongs to this release, not to the work. */
export interface VndbRelease {
  release_id: string;
  title: string;
  released?: string;
  rtype?: "complete" | "partial" | "trial";
  minage?: number;
  patch?: boolean;
  official?: boolean;
  freeware?: boolean;
  uncensored?: boolean;
  has_ero?: boolean;
  engine?: string;
  voiced?: 1 | 2 | 3 | 4;
  platforms?: string[];
  languages?: { lang: string; main: boolean; mtl?: boolean }[];
  developers?: string[];
  publishers?: string[];
  image_types?: string[];
  /** A linked DLsite or Steam listing of the same game names this release. */
  compatible: boolean;
}

export interface SteamLanguageSupport {
  language: string;
  interface: boolean;
  audio: boolean;
  subtitles: boolean;
}

export interface StoreEdition {
  product_id: string;
  label?: string;
  languages?: string[];
}

/** One Discover card: a catalog game group from the device-local index. */
export interface GameSource {
  site: string;
  display_name: string;
  external_id: string;
  url: string;
  origin: "own" | "group";
  primary: boolean;
  ignored: boolean;
  turned_off?: boolean;
  /** The site is turned off in Settings (not only for this game). */
  site_off?: boolean;
  rating: string;
  rating_count: number | null;
  /** A status source's last status (VNDB): "" when never read. */
  dev_status?: "" | "completed" | "abandoned" | "ongoing";
  /** A catalog partner (`origin` "group") the user can save to the game. */
  attachable?: boolean;
  /** Community evidence of this listing; {} when none or turned off. */
  observations?: ListingObservations;
}

export interface GameSourcesResponse extends ApiBasicResponse {
  game_id?: number;
  primary_source?: string;
  effective_primary?: string;
  /** True only for a primary the user saved; a shown default is never saved. */
  primary_explicit?: boolean;
  sources?: GameSource[];
  ignored_sources?: GameSource[];
  user_set?: Record<string, string>;
}

/** Why a shared field shows its value (metadata-resolution foundations). */
export type FieldDecisionReason = "protected" | "selected" | "inherited" | "ordered" | "automatic" | "retained";

/** How wLib obtained an observation; "unknown" for values stored before field evidence. */
export type FieldEvidencePath = "" | "catalog" | "page" | "live" | "purchase" | "extension" | "unknown";

export interface FieldOriginInfo {
  site: string;
  external_id: string;
  path: FieldEvidencePath;
  /** ISO time the value was observed at its source; "" when unknown. */
  observed_at: string;
  reason: FieldDecisionReason;
  /** True while the game's stored value is still the value applied from this origin. */
  current: boolean;
}

export interface FieldExplanation {
  field: string;
  reason: FieldDecisionReason;
  /** The value the field shows (the library value when protected or retained). */
  value: string;
  rating_count: number | null;
  /** The winning candidate's value, also when the field is protected. */
  candidate: string;
  /** "" when no eligible candidate exists (`retained`). */
  site: string;
  display_name: string;
  external_id: string;
  path: FieldEvidencePath;
  observed_at: string;
  /** Where the stored value was last applied from; null when unknown. */
  origin: FieldOriginInfo | null;
  /** The game's choice for this field: a provider id or `site:id`; "" inherits. */
  choice?: string;
  /** The same choice when it gives no value now (the fallback is shown). */
  dormant?: string;
  /** A saved choice of a site off on this device: kept, but not named. */
  dormant_policy?: boolean;
  /** True when the field holds a value copied as personal (Copy). */
  personal?: boolean;
  /** True when the value is the user's (edited, cleared or copied). */
  user_set?: boolean;
  locked?: boolean;
  /** The full effective global order of this field. */
  order?: string[];
  /** Every listing with a value for this field now. */
  candidates?: FieldCandidate[];
}

/** One listing's current value of a field, for the comparison in game details. */
export interface FieldCandidate {
  site: string;
  external_id: string;
  display_name: string;
  value: string;
  rating_count: number | null;
  path: FieldEvidencePath;
  observed_at: string;
  /** The choice that following this listing saves (`f95`, `lc` or `site:id`). */
  choice: string;
}

/** A field the global order applies to (`metadata_preferences.ORDERABLE_FIELDS`). */
export type OrderableField =
  | "title"
  | "developer"
  | "cover_image_path"
  | "rating"
  | "engine"
  | "overview"
  | "original_title"
  | "language";

export interface FieldOrderProvider {
  site: string;
  display_name: string;
  /** False when the site is turned off on this device: kept in the order, skipped. */
  enabled: boolean;
}

export interface FieldOrderRow {
  field: OrderableField;
  /** The stored order (sparse); [] when automatic. */
  order: string[];
  automatic: boolean;
  /** Every provider that can give the field, in effective order. */
  providers: FieldOrderProvider[];
}

/** Version and development-status tracking (configure-independent-game-tracking). */
export type TrackingRole = "version" | "status";
export type TrackingMode = "automatic" | "preferred" | "multiple";

export interface TrackingRolePolicy {
  mode: TrackingMode;
  /** Provider ids in order; empty for automatic. */
  sources: string[];
}

export type GameTrackingPolicy = Partial<Record<TrackingRole, TrackingRolePolicy>>;

export interface TrackingObservation {
  site: string;
  /** A version, or a status ("" is in development, "completed", "onhold", "abandoned"). */
  value: string;
  at: string;
  /** The source is in use on this device now. */
  available: boolean;
}

export interface TrackingRoleResult {
  mode: TrackingMode;
  sources: string[];
  /** Where the policy comes from: this game, the global policy or the default. */
  from: "game" | "global" | "default";
  value: string;
  site: string;
  at: string;
  /** A later listed source supplies the value. */
  fallback: boolean;
  /** No listed source is in use now; the last value one reported. */
  stale: boolean;
  /** Listed sources that disagree and cannot be ordered against the value. */
  conflicts: TrackingObservation[];
  automatic_value: string;
  automatic_site: string;
}

export interface GameTracking {
  version: TrackingRoleResult;
  status: TrackingRoleResult;
}

export interface TrackingProvider {
  site: string;
  display_name: string;
  /** Off on this device: kept in a policy, skipped here. */
  enabled: boolean;
}

export interface TrackingPolicyResponse extends ApiBasicResponse {
  policy?: Record<TrackingRole, TrackingRolePolicy>;
  providers?: Record<TrackingRole, TrackingProvider[]>;
  /** The changed role's earlier policy (set it again to undo); both roles after a reset. */
  previous?: TrackingRolePolicy | Record<TrackingRole, TrackingRolePolicy>;
}

export interface GameTrackingRole extends TrackingRoleResult {
  game_policy: TrackingRolePolicy | null;
  global_policy: TrackingRolePolicy;
  observations: TrackingObservation[];
  providers: TrackingProvider[];
}

export interface GameTrackingResponse extends ApiBasicResponse {
  game_id?: number;
  roles?: Record<TrackingRole, GameTrackingRole>;
}

export interface GameTrackingChangeResponse extends ApiBasicResponse {
  changed?: boolean;
  /** Restores the earlier policy with `updateGame` (Undo). */
  previous?: { tracking_policy: GameTrackingPolicy | null };
  changed_game_ids?: number[];
}

/** A download source preference: a key that is left out inherits (configure-game-download-sources). */
export interface DownloadPolicy {
  /** Sites first in this order; empty is automatic (the newest version's site). */
  order?: DownloadSite[];
  prefer_purchases?: boolean;
}
export interface DownloadPolicySite { site: DownloadSite; display_name: string; /** Off on this device: kept in an order, skipped here. */ enabled: boolean }
export interface DownloadPolicyResponse extends ApiBasicResponse {
  policy?: Required<DownloadPolicy>;
  sites?: DownloadPolicySite[];
  /** The earlier policy: set it again to undo. */
  previous?: Required<DownloadPolicy>;
}
export interface GameDownloadPolicyResponse extends ApiBasicResponse {
  game_id?: number;
  game_policy?: DownloadPolicy;
  global_policy?: Required<DownloadPolicy>;
  effective?: { order: DownloadSite[]; order_from: "game" | "global" | "default"; prefer_purchases: boolean; purchases_from: "game" | "global" | "default" };
  sites?: DownloadPolicySite[];
}
export interface GameDownloadPolicyChangeResponse extends ApiBasicResponse {
  changed?: boolean;
  /** The earlier game policy (null: never written); pass it back with `replace` to undo. */
  previous?: DownloadPolicy | null;
  game_policy?: DownloadPolicy;
  changed_game_ids?: number[];
}

export interface FieldOrdersResponse extends ApiBasicResponse {
  fields?: FieldOrderRow[];
  field?: string;
}

export interface FieldOrderChangeResponse extends FieldOrdersResponse {
  changed?: boolean;
  /** Pass to `undoMetadataFieldOrder`; "" when nothing changed. */
  undo_token?: string;
}

export interface FieldOrderPreviewSample {
  game_id: number;
  title: string;
  before: string;
  after: string;
  site: string;
}

export interface FieldOrderPreviewResponse extends ApiBasicResponse {
  field?: string;
  /** Games whose field would change. */
  changed?: number;
  /** Games whose field differs but stays (lock, edit, copy, blank). */
  kept?: number;
  checked?: number;
  samples?: FieldOrderPreviewSample[];
}

export interface CopyFieldResponse extends SourceActionResponse {
  value?: string;
}

/** A game's tag contributor policy (`core/source_tags.py`). */
export interface GameTagPolicy {
  mode: "all" | "preferred" | "selected";
  sources: string[];
  exclude: string[];
}

/** The user's explicit tag changes of a game, apart from the source lists. */
export interface GameTagEdits {
  removed: string[];
  added: string[];
  visible?: string[];
}

export interface GameTagSource {
  site: string;
  display_name: string;
  /** False when the source never gave a list. */
  has_list: boolean;
  tags: string[];
  contributing: boolean;
  /** Off by the setting "Add tags from other sources". */
  gated: boolean;
}

export interface GameTagOrigin {
  tag: string;
  /** The contributing sources that list the tag. */
  sources: string[];
  /** Added by the user; stays whatever the sources do. */
  personal: boolean;
  excluded: boolean;
}

/** `get_game_tag_sources` and the tag policy actions. Local data only. */
export interface GameTagSourcesResponse extends ApiBasicResponse {
  policy?: GameTagPolicy;
  is_default?: boolean;
  policy_written?: boolean;
  others_enabled?: boolean;
  locked?: boolean;
  sources?: GameTagSource[];
  tags?: GameTagOrigin[];
  /** Tags the user removed that a source still lists. */
  removed?: string[];
  changed?: boolean;
  /** Pass to `undoGameTagChange`; "" when nothing changed. */
  undo_token?: string;
  /** The game's tags after the change, as stored. */
  tags_text?: string;
  changed_game_ids?: number[];
}

/** A role a provider has for one game now (`get_game_source_summary`). */
export type SourceRole = "primary" | "details" | "cover" | "rating" | "version" | "status";

/** One provider in the compact Sources summary. */
export interface SourceSummaryProvider {
  site: string;
  display_name: string;
  external_id: string;
  url: string;
  origin: "own" | "group";
  primary: boolean;
  turned_off: boolean;
  site_off: boolean;
  rating: string;
  roles: SourceRole[];
  /** Resolved fields this provider supplies now. */
  fields: string[];
  /** Other usable listings of this provider, grouped under it. */
  alternates: number;
  attachable: boolean;
}

/** A field whose saved choice gives no value now. */
export interface SourceSummaryFallback {
  field: string;
  /** "policy": the chosen site is off on this device and is not named. */
  reason: "no_value" | "policy";
  /** The chosen provider's name; "" for "policy". */
  choice_name: string;
  /** The source shown instead ("" when none). */
  site: string;
  display_name: string;
}

/** `get_game_source_summary`: local data only, no request. */
export interface GameSourceSummaryResponse extends ApiBasicResponse {
  game_id?: number;
  catalog?: "ready" | "missing";
  effective_primary?: string;
  primary_explicit?: boolean;
  providers?: SourceSummaryProvider[];
  ignored_count?: number;
  fallbacks?: SourceSummaryFallback[];
  /** Suggestions computed again for this review; approve with `revision`. */
  suggestions?: ReviewedSourceSuggestion[];
}

export interface ReviewedSourceSuggestion extends SourceSuggestion {
  /** Pass to `attachGameSource`; a change since the review makes it stale. */
  revision: string;
}

export interface GameFieldExplanationsResponse extends ApiBasicResponse {
  game_id?: number;
  primary_source?: string;
  effective_primary?: string;
  primary_explicit?: boolean;
  fields?: FieldExplanation[];
}

export interface SourceActionResponse extends ApiBasicResponse {
  changed_game_ids?: number[];
  changed?: boolean;
  previous?: Record<string, unknown>;
}

/** How a listing relates to the game (`get_game_source_listings`). */
export type SourceListingRelation = "own" | "partner" | "alternative" | "canonical" | "ambiguous";

/** One listing a game can show for a provider. */
export interface SourceListing {
  site: string;
  external_id: string;
  key: string;
  url: string;
  relation: SourceListingRelation;
  /** "work_code" (code in a thread title), "stated_link" (link in a first post) or "". */
  evidence: string;
  /** The listing's language when the catalog knows it, else "". */
  language: string;
  own: boolean;
  ignored: boolean;
  /** It can be chosen as the provider's default now. */
  selectable: boolean;
  /** It is the provider's default now. */
  default: boolean;
  /** It is the listing the user chose. */
  chosen: boolean;
  /** A forum thread that only Migrate can make the game's thread: its catalog match key. */
  replace_key: string;
  /** Community evidence of this listing; {} when none or ignored. */
  observations?: ListingObservations;
}

export interface SourceListingProvider {
  site: string;
  display_name: string;
  /** The saved choice, "" when none. */
  chosen_id: string;
  /** The saved choice is not available now; another listing is used. */
  dormant: boolean;
  listings: SourceListing[];
}

export interface GameSourceListingsResponse extends ApiBasicResponse {
  game_id?: number;
  providers?: SourceListingProvider[];
}

export type DiscoverHiddenKind = "game" | "developer" | "tag";

export interface DiscoverHiddenGame {
  title: string;
  /** `site:id` of each listing the card showed when it was hidden. */
  ids: string[];
}

/** The Hidden list of Discover; the newest entries are last. */
export interface DiscoverHiddenList {
  games: DiscoverHiddenGame[];
  developers: string[];
  tags: string[];
}

export type DiscoverHiddenEntry = DiscoverHiddenGame | string;

/** One entry that hides a game; `kind` and `value` are what `unhideInDiscover` takes. */
export interface DiscoverHiddenReason {
  kind: DiscoverHiddenKind;
  value: string;
  label: string;
}

export interface DiscoverHiddenResponse extends ApiBasicResponse {
  hidden?: DiscoverHiddenList;
}

export interface DiscoverHideResponse extends DiscoverHiddenResponse {
  /** The stored entry; the one already on the list when `added` is false. */
  entry?: DiscoverHiddenEntry;
  added?: boolean;
  /** How many catalog games the entry matches. */
  matched?: number;
}

export interface DiscoverUnhideResponse extends DiscoverHiddenResponse {
  /** null when the entry was not on the list. */
  removed?: DiscoverHiddenEntry | null;
}

export type DiscoverSavedFilterValue = string | number | boolean | string[];

export interface DiscoverSavedSearch {
  name: string;
  search: string;
  /** Fields of `DiscoverViewState`; can hold values that only a newer wLib knows. */
  filters: Record<string, DiscoverSavedFilterValue>;
}

/** The saved searches of Discover, in the order they were saved. */
export interface DiscoverSavedSearches {
  searches: DiscoverSavedSearch[];
  /** The name of one of them, or "". */
  default: string;
}

export interface DiscoverSearchesResponse extends ApiBasicResponse {
  /** What is stored now, also after a refused change. */
  saved?: DiscoverSavedSearches;
}

export interface DiscoverSearchDeleteResponse extends DiscoverSearchesResponse {
  removed?: DiscoverSavedSearch;
  index?: number;
  was_default?: boolean;
}

export interface DiscoverDeveloperOption {
  name: string;
  count: number;
}

export interface DiscoverDevelopersResponse extends ApiBasicResponse {
  developers?: DiscoverDeveloperOption[];
}

/** Tags that the user boosted or ignored for "For you"; the newest are last. */
export interface DiscoverTasteChoices {
  boost: string[];
  ignore: string[];
}

export type DiscoverTasteChoice = "boost" | "ignore" | "normal";

export interface DiscoverTasteTag {
  key: string;
  name: string;
  /** 0 to 1; the strongest tag has 1. */
  strength: number;
}

export interface DiscoverTasteResponse extends ApiBasicResponse {
  /** What is stored now, also after a refused change. */
  taste?: DiscoverTasteChoices;
}

export interface DiscoverTasteOverview extends DiscoverTasteResponse {
  /** The strongest first, then every other changed tag. No hidden tag. */
  tags?: DiscoverTasteTag[];
  /** Games of the user that have tags. */
  games?: number;
  /** False with too few games and no boosted tag: nothing is ranked. */
  enough?: boolean;
}

export interface DiscoverTasteResetResponse extends DiscoverTasteResponse {
  /** What `restoreDiscoverTaste` takes for the Undo. */
  removed?: DiscoverTasteChoices;
}

/**
 * The dates of the new games (UTC times): games added after `since` are new,
 * and `until` is the newest date of the catalog. Both "" without dates.
 */
export interface DiscoverAdded {
  since: string;
  until: string;
  /** Whether the whole catalog has a new game, also a hidden one. */
  any: boolean;
}

export interface DiscoverSeenResponse extends ApiBasicResponse {
  /** The seen date now. */
  since?: string;
  /** After a mark: the date before, for the Undo; "" for none. */
  previous?: string;
  /** After a mark: how many games, without those of the Hidden list. */
  count?: number;
}

/** Why "For you" shows a game. */
export interface DiscoverReason {
  kind: "liked" | "played" | "developer" | "tags";
  /** The user's game; "" for `tags`. */
  title: string;
  /** Tag names, the one that counts most first; only for `tags`. */
  tags: string[];
}

export interface DiscoverCard {
  key: string;
  title: string;
  developer: string;
  version: string;
  version_site: "" | DiscoverSite;
  /** Already safe for the window to load; "" shows the cover placeholder. */
  cover_url: string;
  sites: DiscoverSite[];
  f95_id: number | null;
  lc_id: number | null;
  lc_tier: string;
  dlsite_id: string;
  vndb_id: string;
  ryuu_id: number | null;
  steam_id: number | null;
  /** `creator/game`, or "". */
  itch_id: string;
  animesharing_id: number | null;
  status: "" | DiscoverStatus;
  engine: string;
  rating: number | null;
  rating_count: number | null;
  wrating: number | null;
  /** The weighted rating, else the plain F95 rating while the review count is unknown. */
  score: number | null;
  /** `YYYY-MM-DD` or "". */
  released_at: string;
  /** Unix seconds; 0 when unknown. */
  updated_ts: number;
  /** When the catalog first saw the game (UTC time), or "". */
  added_at: string;
  library: DiscoverLibraryMark | null;
  /** Why the Hidden list leaves this game out; only on a game it matches. */
  hidden?: DiscoverHiddenReason[];
  /** Only under "For you", on a game that fits the user's taste. */
  reason?: DiscoverReason;
}

export interface DiscoverQuery {
  search?: string;
  include_sites?: DiscoverSite[];
  exclude_sites?: DiscoverSite[];
  include_tags?: string[];
  exclude_tags?: string[];
  tag_match?: "all" | "any";
  statuses?: DiscoverStatus[];
  engines?: string[];
  /** Names of DISCOVER_LANGUAGES: games available in any of them. */
  languages?: string[];
  /** With a language: also the games without a known language. */
  unknown_language?: boolean;
  /** Whole developer names of any enabled listing; case, accents and punctuation do not count. */
  developers?: string[];
  /** One of the rating steps 3.5, 4.0 or 4.5. */
  min_rating?: number | null;
  hide_library?: boolean;
  /** Only games added since the user last marked all as seen. */
  new_only?: boolean;
  /** Include the games of the Hidden list, with their reasons. */
  show_hidden?: boolean;
  sort?: DiscoverSort;
  /** "For you" only: the `ranking` of an earlier answer keeps its order. */
  ranking?: string;
  offset?: number;
  limit?: number;
}

export interface DiscoverStatusResponse extends ApiBasicResponse {
  enabled?: boolean;
  installed?: boolean;
  ready?: boolean;
  building?: boolean;
  /** Whether the catalog says when it added its games. */
  dates?: boolean;
  built_at?: string | null;
}

export interface DiscoverTagOption {
  key: string;
  name: string;
  count: number;
}

export interface DiscoverLanguageOption {
  name: string;
  count: number;
}

export interface DiscoverFiltersResponse extends ApiBasicResponse {
  tags?: DiscoverTagOption[];
  engines?: { name: string; count: number }[];
  statuses?: { key: DiscoverStatus; count: number }[];
  /** The most common first. */
  languages?: DiscoverLanguageOption[];
  unknown_language_count?: number;
}

export interface DiscoverSearchResponse extends ApiBasicResponse {
  games?: DiscoverCard[];
  /** The games to show: without the hidden ones unless `show_hidden` is on. */
  total?: number;
  /** How many matching games are on the Hidden list. */
  hidden_total?: number;
  next_offset?: number | null;
  added?: DiscoverAdded;
  /** "For you" only: the token of the order. */
  ranking?: string;
  /** "For you" only: false while wLib does not know the user's taste. */
  enough?: boolean;
}

export interface DiscoverEntry {
  site: DiscoverSite;
  name: string;
  id: string;
  title: string;
  url: string;
  tier?: string;
}

export interface DiscoverGameDetails extends Omit<DiscoverCard, "sites"> {
  sites: DiscoverSite[];
  /** Tag names (F95 names; LC slugs with spaces). */
  tags: string[];
  entry_ids: { kind: string; value: string }[];
  entries: DiscoverEntry[];
  overview?: string;
  original_title?: string;
  aliases?: string[];
  languages?: string[];
  dlsite_genres?: string[];
  /** Download is offered when available; `reason` explains a disabled one. */
  /**
   * Offered when a provider offers a build (`_download_state()`): `site` is
   * that provider and `identities` what Download saves for a new game (both
   * forum threads, or one other identity).
   */
  download: { available: boolean; reason: string; download_code?: "lc_plus"; site?: string; identities?: string[] };
  /** Identities Wishlist can save (`key` is `site:id`), in site order. */
  identities?: GameMatchIdentity[];
  /** The identity Wishlist saves by default ("" for none). */
  selected?: string;
}

export interface DiscoverGameResponse extends ApiBasicResponse {
  game?: DiscoverGameDetails;
}

export interface DiscoverScreenshotsResponse extends ApiBasicResponse {
  screenshots?: { thumb: string; full: string }[];
}

export interface DiscoverAddResponse extends ApiBasicResponse {
  game_id?: number;
  /** True when Discover added a new library game (not an existing match). */
  created?: boolean;
}

export interface DiscoverDiscardResponse extends ApiBasicResponse {
  removed?: boolean;
}

export interface GameMatchConflict {
  id: number;
  title: string;
}

/** One identity a match can store: `key` is `site:id`. */
export interface GameMatchIdentity {
  key: string;
  site: string;
  id: string;
  url: string;
}

/** What found a candidate: a work ID, a catalog partner, an exact or a similar name. */
export type GameMatchEvidence = "id" | "group" | "name" | "similar_name";

export interface GameMatchCandidate {
  /** Active version checkers in catalog priority order, by site. */
  source_versions?: Record<string, string>;
  key: string;
  title: string;
  version?: string;
  developer?: string;
  engine?: string;
  sites: string[];
  score: number;
  f95_url: string;
  lc_url: string;
  links: StoreLink[];
  /** Eligible identities in site order. Only selected ones are stored. */
  identities?: GameMatchIdentity[];
  /** The default selected identity key, "" when none can be added. */
  selected?: string;
  evidence?: GameMatchEvidence;
  conflict: GameMatchConflict | null;
  /** Library migrate only: what each identity on an empty site would add. */
  benefits?: Record<string, SourceBenefit[]>;
  /** Library migrate only: not owned elsewhere and adds at least one benefit. */
  useful?: boolean;
}

/** Why an unsure match needs review. */
export type GameMatchReason =
  | "tie"
  | "close_score"
  | "low_score"
  | "short_name"
  | "conflict"
  | "several_ids"
  | "truncated"
  | "more_candidates"
  | "edition";

export type GameMatchStatus = "sure" | "unsure" | "none";
export type GameMatchMode = "add" | "replace";

export interface GameMatchResult {
  status: GameMatchStatus;
  version: string;
  match: GameMatchCandidate | null;
  candidates: GameMatchCandidate[];
  conflict: GameMatchConflict | null;
  reasons?: GameMatchReason[];
  folder?: string;
  mode?: GameMatchMode;
  removed_sites?: string[];
  /** A linked game: never linked at once, only after review. */
  review_required?: boolean;
}

export interface GameMatchNameInput {
  name?: string | undefined;
  folder?: string | undefined;
}

/** Optional `add_game` data from the Add game dialog (see docs/backend.md "Add game lookup"). */
export interface AddGameExtra {
  dropped_cover_stage?: string | undefined;
  /** Fields the user emptied on purpose, with the value they hid: never filled at add. */
  cleared_fields?: Partial<Record<"title" | "developer" | "engine" | "tags" | "coverImage" | "rating" | "version", string>> | undefined;
  /** The same ID for a repeated submit of one draft or row: a second success adds nothing. */
  request_id?: string | undefined;
  /** `site:id` keys the user chose in the shared input; each must still be allowed. */
  entered_identities?: string[] | undefined;
  site_tags?: string[] | undefined;
  /** The ticked collections, only when they differ from the collection for new games. */
  collections?: string[] | undefined;
}

export interface AddGameValuesResponse {
  success: boolean;
  values?: Partial<Record<"title" | "developer" | "engine" | "coverImage" | "tags" | "rating", string>>;
  error?: string;
  error_code?: string;
}

/** How the shared Add game input was read (`lookup_add_game_input`). */
export type AddGameLookupKind =
  | "empty"
  | "text"
  | "identity"
  | "bookmark"
  | "invalid"
  | "unsupported"
  | "multi";
/** Discover search state for the lookup: results need "ready". */
export type AddGameLookupCatalog = "ready" | "off" | "not_ready";

/** One exact site identity read from a URL or a work code. */
export interface AddGameLookupIdentity {
  /** `site:id`, as match candidates and `catalog_match` use it. */
  key: string;
  site: string;
  id: string;
  url: string;
  /** Site name for display, such as "DLsite". */
  label: string;
  /** False when the site is turned off on this device. */
  enabled: boolean;
}

/** The library game that already has an identity. */
export interface AddGameLookupOwner {
  id: number;
  title: string;
}

/** A Discover title result: a match candidate plus its library state. */
export interface AddGameLookupResult extends GameMatchCandidate {
  library: DiscoverLibraryMark | null;
}

/** One line of a paste of several links. */
export interface AddGameLookupRow {
  index: number;
  text: string;
  kind: "identity" | "bookmark" | "invalid" | "unsupported" | "repeat";
  identity?: AddGameLookupIdentity;
  existing?: AddGameLookupOwner | null;
  candidate?: GameMatchCandidate | null;
  bookmark?: BookmarkCandidate;
  /** The earlier row with the same link (`kind` "repeat"). */
  repeat_of?: number;
  error?: string;
  error_code?: string;
}

export interface AddGameLookupResponse extends ApiBasicResponse {
  kind?: AddGameLookupKind;
  catalog?: AddGameLookupCatalog;
  identity?: AddGameLookupIdentity;
  existing?: AddGameLookupOwner | null;
  /** The catalog group of an identity, when the index has it. */
  candidate?: GameMatchCandidate | null;
  results?: AddGameLookupResult[];
  total?: number;
  bookmark?: BookmarkCandidate;
  rows?: AddGameLookupRow[];
  /** More than 50 lines: the rest were left out. */
  truncated?: boolean;
}

export interface MatchGameNamesResponse extends ApiBasicResponse {
  results?: GameMatchResult[];
}

export interface MatchLibraryGamesResponse extends ApiBasicResponse {
  results?: Record<string, GameMatchResult>;
  skipped?: number[];
  /** Linked games that would gain no useful source. */
  no_additions?: number[];
}

export interface AppliedGameMatch {
  f95_url: string;
  lc_url: string;
  links: StoreLink[];
}

export interface ApplyGameMatchResponse extends ApiBasicResponse {
  added?: AppliedGameMatch;
  conflict?: GameMatchConflict;
  undo_token?: string;
  version_skipped?: string;
}

export interface UnlinkGameThreadResponse extends ApiBasicResponse {
  undo_token?: string;
  site?: "f95" | "lc";
}

export interface UndoGameMatchResponse extends ApiBasicResponse {
  restored?: boolean;
  removed?: {
    f95_url: boolean;
    lc_url: boolean;
    links: number;
  };
}

/** `unavailable`: catalog off or its index not ready; `running`: a pass is checking games. */
export type MatchReviewState = "unavailable" | "running" | "ready";

/** One background suggestion for an unlinked game. Nothing is saved until approval. */
export interface MatchReviewRow {
  game_id: number;
  /** The game values the suggestion was made from; approval checks them again. */
  revision: string;
  title: string;
  folder: string;
  result: GameMatchResult;
}

export interface MatchReviewResponse extends ApiBasicResponse {
  state?: MatchReviewState;
  count?: number;
  rows?: MatchReviewRow[];
}

export interface MatchReviewApproveItem {
  revision: string;
  game_id: number;
  key: string;
  /** Identity keys to store. */
  selected: string[];
}

export type MatchReviewErrorCode =
  | "not_found"
  | "stale"
  | "changed"
  | "excluded"
  | "linked"
  | "conflict"
  | "nothing_selected"
  | "not_eligible"
  | "site_off"
  | "game_busy"
  | "unchanged"
  | "failed";

export interface MatchReviewFailure {
  game_id: number | null;
  error: string;
  error_code: MatchReviewErrorCode | string;
  conflict?: GameMatchConflict;
}

export interface ApproveMatchReviewResponse extends ApiBasicResponse {
  applied?: number[];
  failed?: MatchReviewFailure[];
  undo_token?: string;
}

export interface UndoMatchReviewResponse extends ApiBasicResponse {
  restored?: number[];
  /** Games edited since the approval keep their newer links. */
  kept?: MatchReviewFailure[];
}

export interface RejectMatchSuggestionResponse extends ApiBasicResponse {
  revision?: string;
  rejected?: string[];
}

export interface SetGameMatchExcludedResponse extends ApiBasicResponse {
  excluded?: boolean;
}

export interface ClearGameMatchRejectionsResponse extends ApiBasicResponse {
  cleared?: number;
}

export interface CollectionsResponse extends ApiBasicResponse {
  collections?: string[];
}

export interface SeriesName {
  name: string;
  count: number;
}

export interface SeriesMember {
  id: number;
  series: string;
  series_order: string;
}

export interface SeriesNamesResponse extends ApiBasicResponse {
  series?: SeriesName[];
}

export interface SeriesChangeResponse extends ApiBasicResponse {
  /** The stored name (an existing spelling when the name joined a series). */
  name?: string;
  /** Rename only: the new name was another series, so both are one now. */
  joined?: boolean;
  /** Each game's values before the change, for Undo. */
  before?: SeriesMember[];
  updated?: number;
}

export interface GamesByIdsResponse extends ApiBasicResponse {
  games?: GameRecord[];
  missing?: number[];
}

export interface DiagnosticsSourceStatus {
  site: string;
  display_name: string;
  access: "on" | "off" | "local_only";
  catalog_only: boolean;
  /** False for a provider that update checks never read (DLsite). */
  update_checked: boolean;
  checked: boolean;
  last_success_at: string;
  state: SourceHealthState | "";
  failed_at: string;
  retry_at: string;
  affected_games: number;
}

export interface DiagnosticsBasic {
  app_version: string;
  extension_version: string;
  packaging: string;
  os: string;
  platform: string;
  python: string;
  qt: string | null;
  webengine: string | null;
  /** The rendering decision of this start; empty when none was recorded. */
  rendering?: Partial<DiagnosticsRendering>;
  renderer_stages: Record<string, Record<string, unknown>>;
  data_path: string;
  database_path: string;
  log_path: string;
  database_bytes: number;
  game_count: number;
  source_status?: DiagnosticsSourceStatus[];
}

export interface DiagnosticsTools {
  "7zz": string | null;
  "7z": string | null;
  "7za": string | null;
  bsdtar: string | null;
  unrar: string | null;
  wine?: string | null;
  runners?: RunnerInfo[];
  extension: { success: boolean; reachable: boolean; error?: string; bridge?: ExtensionBridgeStatus };
}

export type PathCheckKind = "file" | "dir" | "parent" | "runner";

export interface PathCheckResponse extends ApiBasicResponse {
  ok?: boolean;
  reason?: string;
}

// The browser mock backend loads on the first call that has no bridge method.
let mockBackendPromise: Promise<MockBackend> | null = null;
const loadMockBackend = () =>
  (mockBackendPromise ??= import("./mock/backend").then((m) => m.mockBackend));

class ApiService {
  private gameSaves = new Map<number, Promise<void>>();
  private downloadOfferScan: { desktop: boolean; expires: number; result: Promise<DownloadOffersResponse> } | null = null;
  private settingsRead = createSharedRequest<SettingsResponse>();
  constructor() {
    this.isWebview = window.pywebview !== undefined;
    this._mockWarnings = new Set();
  }

  isWebview: boolean;
  _mockWarnings: Set<string>;
  /** Calls that have no answer yet. */
  pendingCalls = 0;
  async invoke<T = unknown>(method: string, ...args: unknown[]): Promise<T> {
    // These two tell the backend about the page itself.
    if (method === "report_page_state" || method === "set_window_focused") return this.send<T>(method, args);
    this.pendingCalls++;
    try {
      return await this.send<T>(method, args);
    } finally {
      this.pendingCalls--;
    }
  }

  private async send<T>(method: string, args: unknown[]): Promise<T> {
    if (shouldInvalidateSharedSettings(method)) {
      this.settingsRead.invalidate();
    }
    const invoker = window.pywebview?.api?.[method];

    if (invoker) {
      return (await invoker(...args)) as T;
    }

    // The browser already shows the original error in its console.
    if (method !== "log_ui_error" && !this._mockWarnings.has(method)) {
      // Calls can include credentials or private bookmark query strings.
      console.warn(`[ApiService] Mocking call to ${method}`);
      this._mockWarnings.add(method);
    }

    const mock = await loadMockBackend();
    return mock.withChangedGameIds(method, args, await mock.respond(method, args)) as T;
  }

  async getCoverCacheStatus(): Promise<ApiBasicResponse & { count?: number; bytes?: number; running?: boolean }> {
    return this.invoke("get_cover_cache_status");
  }

  async purgeCoverCache(): Promise<ApiBasicResponse & { count?: number; bytes?: number; running?: boolean }> {
    return this.invokeLibraryChange("purge_cover_cache");
  }

  async getGameScreenshots(gameId: number): Promise<GameScreenshotsResponse> {
    return this.invoke<GameScreenshotsResponse>("get_game_screenshots", gameId);
  }

  /** Pick image files and copy them to the game's own screenshots. */
  async chooseGameScreenshots(gameId: number): Promise<OwnScreenshotsResponse> {
    return this.invokeLibraryChange("choose_game_screenshots", gameId);
  }

  /** Add one pasted image, as base64 without a `data:` prefix. */
  async addGameScreenshot(gameId: number, data: string): Promise<OwnScreenshotsResponse> {
    return this.invokeLibraryChange("add_game_screenshot", gameId, data);
  }

  /** Save the order of your own images; `items` names every one the last answer had. */
  async arrangeGameScreenshots(gameId: number, items: string[]): Promise<OwnScreenshotsResponse> {
    return this.invokeLibraryChange("arrange_game_screenshots", gameId, items);
  }

  async removeGameScreenshot(gameId: number, item: string): Promise<OwnScreenshotsResponse> {
    return this.invokeLibraryChange("remove_game_screenshot", gameId, item);
  }

  /** Undo of a removed link: put this one link back at its place. */
  async restoreGameScreenshot(gameId: number, url: string, position: number): Promise<OwnScreenshotsResponse> {
    return this.invokeLibraryChange("restore_game_screenshot", gameId, url, position);
  }

  /** The library list; `known` is the revision of the list the page has ("" for none). */
  async getGames(known: string): Promise<GameRecord[] | GamesListAnswer<GameRecord>> {
    return this.invoke<GameRecord[] | GamesListAnswer<GameRecord>>("get_games", known);
  }

  /** Records of some games for a partial refresh; `missing` lists ids that no longer exist. At most 500 ids. */
  async getGamesByIds(gameIds: number[]): Promise<GamesByIdsResponse> {
    return this.invoke<GamesByIdsResponse>("get_games_by_ids", gameIds);
  }

  /** Tells the backend that the first game list load and render have ended. */
  async reportFirstLibraryLoad(): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("report_first_library_load");
  }

  async chooseGameCover(gameId: number): Promise<ApiBasicResponse & { cancelled?: boolean; game?: GameRecord }> {
    return this.invokeLibraryChange("choose_game_cover", gameId);
  }

  async setGameCoverFile(gameId: number, path: string): Promise<ApiBasicResponse & { game?: GameRecord }> {
    return this.invokeLibraryChange("set_game_cover_file", gameId, path);
  }

  async clearGameCover(gameId: number): Promise<ApiBasicResponse & { game?: GameRecord }> {
    return this.invokeLibraryChange("clear_game_cover", gameId);
  }

  /** Pick and stage an image without exposing its path. */
  async chooseDraftCover(): Promise<NativeDropUseResponse> {
    return this.invoke<NativeDropUseResponse>("choose_draft_cover");
  }

  /** Stage the image whose path the user typed for a new game. */
  async stageDraftCover(path: string): Promise<NativeDropUseResponse> {
    return this.invoke<NativeDropUseResponse>("stage_draft_cover", path);
  }

  async useNativeDrop(token: string, target: NativeDropTarget, gameId: number | null = null): Promise<NativeDropUseResponse> {
    const result = await this.invoke<NativeDropUseResponse>("use_native_drop", token, target, gameId);
    // Several images on an open game are added at once.
    if (result?.success && result.kind === "screenshots") this.notifyLibraryChange(changedGameIds(result));
    return result;
  }

  async discardNativeDrop(token: string): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("discard_native_drop", token);
  }

  /** Write a dropped cover that `useNativeDrop` staged. */
  async applyDroppedCover(stageId: string, gameId: number): Promise<ApiBasicResponse & { game?: GameRecord }> {
    return this.invokeLibraryChange("apply_dropped_cover", stageId, gameId);
  }

  /** Add an image that `useNativeDrop` staged to the game's own screenshots. */
  async addDroppedScreenshot(stageId: string, gameId: number): Promise<OwnScreenshotsResponse> {
    return this.invokeLibraryChange("add_dropped_screenshot", stageId, gameId);
  }

  async discardDroppedCover(stageId: string): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("discard_dropped_cover", stageId);
  }

  async getSeriesNames(): Promise<SeriesNamesResponse> {
    return this.invoke<SeriesNamesResponse>("get_series_names");
  }

  /** Renames a series; an empty `newName` removes it (positions too). */
  async renameSeries(oldName: string, newName: string): Promise<SeriesChangeResponse> {
    return this.invokeLibraryChange<SeriesChangeResponse>("rename_series", oldName, newName);
  }

  /** Puts the games in one series ("" none); `positions` (Undo) sets labels too. */
  async setGamesSeries(
    gameIds: number[],
    name: string,
    positions: Record<number, string> | null = null,
  ): Promise<SeriesChangeResponse> {
    return this.invokeLibraryChange<SeriesChangeResponse>("set_games_series", gameIds, name, positions);
  }

  /** Ends the review of imported launch commands: a game's, or (null) the global ones. */
  async allowLaunchCommands(gameId: number | null): Promise<ApiBasicResponse> {
    return this.invokeLibraryChange<ApiBasicResponse>("allow_launch_commands", gameId);
  }

  /** Removes imported launch commands that wait for review: a game's, or (null) the global ones. */
  async clearLaunchCommands(gameId: number | null): Promise<ApiBasicResponse> {
    return this.invokeLibraryChange<ApiBasicResponse>("clear_launch_commands", gameId);
  }

  async getCollections(): Promise<string[]> {
    return this.invoke<string[]>("get_collections");
  }

  async createCollection(name: string, gameId?: number): Promise<CollectionsResponse> {
    return this.invokeLibraryChange<CollectionsResponse>(
      "create_collection",
      name,
      gameId ?? null,
    );
  }

  async renameCollection(oldName: string, newName: string): Promise<CollectionsResponse> {
    return this.invokeLibraryChange<CollectionsResponse>(
      "rename_collection",
      oldName,
      newName,
    );
  }

  async deleteCollection(name: string): Promise<CollectionsResponse> {
    return this.invokeLibraryChange<CollectionsResponse>("delete_collection", name);
  }

  async reorderCollections(names: string[]): Promise<CollectionsResponse> {
    return this.invokeLibraryChange<CollectionsResponse>("reorder_collections", names);
  }

  async setGameCollections(gameId: number, names: string[]): Promise<CollectionsResponse> {
    return this.invokeLibraryChange<CollectionsResponse>(
      "set_game_collections",
      gameId,
      names,
    );
  }

  async saveLibraryFilterPresets(presets: LibraryFilterPreset[]): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("save_library_filter_presets", presets);
  }

  async checkPath(path: string, kind: PathCheckKind): Promise<PathCheckResponse> {
    return this.invoke<PathCheckResponse>("check_path", path, kind);
  }

  private libraryBatchDepth = 0;
  private readonly libraryBatch = new LibraryChangeCollector();

  /**
   * Run several library changes with one library refresh at the end: partial
   * when every change named its games (at most 200), full otherwise.
   */
  async withLibraryBatch<T>(run: () => Promise<T>): Promise<T> {
    this.libraryBatchDepth++;
    try {
      // User work: the backend does not freeze the hidden page meanwhile.
      return await trackUiWork(run);
    } finally {
      this.libraryBatchDepth--;
      if (!this.libraryBatchDepth) {
        const ids = this.libraryBatch.take();
        if (ids !== undefined) this.dispatchLibraryRefresh(ids);
      }
    }
  }

  private dispatchLibraryRefresh(ids: readonly number[] | null): void {
    const event = libraryRefreshEvent(ids);
    if (event) window.dispatchEvent(event);
  }

  /** `ids`: the games the change named (`changed_game_ids`), or null for a full refresh. */
  private notifyLibraryChange(ids: readonly number[] | null): void {
    if (this.libraryBatchDepth) this.libraryBatch.add(ids);
    else this.dispatchLibraryRefresh(ids);
  }

  private async invokeLibraryChange<T extends ApiBasicResponse>(method: string, ...args: unknown[]): Promise<T> {
    const result = await this.invoke<T>(method, ...args);
    if (result?.success) this.notifyLibraryChange(changedGameIds(result));
    return result;
  }

  /**
   * An explicit game network action. Under Local only the backend answers
   * `local_only_confirm`; ask once, then repeat the call with
   * `allow_network_once` (always the last argument). Cancel starts nothing.
   */
  private async invokeNetwork<T>(
    method: string,
    action: string,
    args: unknown[],
    libraryChange = false,
  ): Promise<T> {
    const call = (allow: boolean): Promise<T> =>
      libraryChange
        ? (this.invokeLibraryChange(method, ...args, allow) as Promise<T>)
        : this.invoke<T>(method, ...args, allow);
    const first = await call(false);
    if (!needsNetworkConfirm(first)) return first;
    const allowed = await confirmAction(localOnlyConfirmPrompt(networkConfirmAction(first, action)));
    if (!allowed) return declinedNetworkResult(first);
    return call(true);
  }

  async addGame(
    title: string,
    exe_path: string,
    f95_url = "",
    version = "",
    cover_image = "",
    tags = "",
    rating = "",
    developer = "",
    engine = "",
    run_japanese_locale = false,
    run_wayland = false,
    auto_inject_ce = false,
    custom_prefix = "",
    proton_version = "",
    launch_mode: LaunchMode = "auto",
    command_line_args = "",
    links: (StoreLink | string)[] = [],
    lc_url = "",
    lc_mode: GameRecord["lc_mode"] = "",
    lc_dismissed = "",
    thread_completed?: boolean,
    screenshots: string[] = [],
    thread_onhold?: boolean,
    thread_abandoned?: boolean,
    thread_states_seen_at = "",
    original_title = "",
    ownership: GameOwnership | "" = "",
    personal_bookmarks?: PersonalBookmark[],
    catalog_match?: CatalogMatchSelection,
    extra?: AddGameExtra,
  ): Promise<AddGameResponse> {
    return this.invokeLibraryChange(
      "add_game",
      title,
      exe_path,
      f95_url,
      version,
      cover_image,
      tags,
      rating,
      developer,
      engine,
      run_japanese_locale,
      run_wayland,
      auto_inject_ce,
      custom_prefix,
      proton_version,
      launch_mode,
      command_line_args,
      links,
      lc_url,
      lc_mode,
      lc_dismissed,
      thread_completed ?? null,
      screenshots,
      thread_onhold ?? null,
      thread_abandoned ?? null,
      thread_states_seen_at,
      original_title,
      ownership,
      ...(extra
        ? [
          personal_bookmarks ?? null,
          catalog_match ?? null,
          extra.cleared_fields ?? null,
          extra.request_id ?? null,
          extra.entered_identities ?? null,
          ...(extra.site_tags ? [extra.dropped_cover_stage || null, extra.collections ?? null, extra.site_tags]
            : extra.collections ? [extra.dropped_cover_stage || null, extra.collections]
            : extra.dropped_cover_stage ? [extra.dropped_cover_stage] : []),
        ]
        : catalog_match ? [personal_bookmarks ?? null, catalog_match] :
          personal_bookmarks !== undefined ? [personal_bookmarks] : []),
    );
  }

  async classifyManualLink(
    url: string,
    f95Url = "",
    lcUrl = "",
  ): Promise<ManualLinkClassificationResponse> {
    return this.invoke<ManualLinkClassificationResponse>(
      "classify_manual_link",
      url,
      f95Url,
      lcUrl,
    );
  }

  async deleteGame(id: number): Promise<ApiBasicResponse> {
    return this.invokeLibraryChange("delete_game", id);
  }

  async updateGame(
    id: number,
    fields: Partial<Pick<GameRecord, "ownership">> & Record<string, unknown>,
  ): Promise<UpdateGameResponse> {
    const previous = this.gameSaves.get(id) ?? Promise.resolve();
    const snapshot = { ...fields };
    const request = previous.then(() => this.invokeLibraryChange("update_game", id, snapshot));
    const settled = request.then(() => {}, () => {});
    this.gameSaves.set(id, settled);
    void settled.then(() => {
      if (this.gameSaves.get(id) === settled) this.gameSaves.delete(id);
    });
    return request;
  }

  async inspectGamePath(exePath: string): Promise<InspectGamePathResponse> {
    return this.invoke<InspectGamePathResponse>("inspect_game_path", exePath);
  }

  /** `pattern`: a folder pattern such as `{creator}/{title}`, or "" to guess from the folder names. */
  async scanGamesFolder(folder: string, pattern = ""): Promise<ScanGamesFolderResponse> {
    return this.invoke<ScanGamesFolderResponse>("scan_games_folder", folder, pattern);
  }

  // Adds each game without a library refresh per game, then refreshes once.
  importGames(games: ImportGameInput[]): Promise<ImportGamesResult> {
    return trackUiWork(() => this.importGamesNow(games));
  }

  private async importGamesNow(games: ImportGameInput[]): Promise<ImportGamesResult> {
    let added = 0;
    const addedGames: AddedImportGame[] = [];
    const errors: string[] = [];
    for (const game of games) {
      try {
        const result = await this.invoke<AddGameResponse>(
          "add_game",
          game.title,
          game.exe_path,
          game.f95_url || "",
          game.version,
          "",
          "",
          "",
          game.developer || "",
          game.engine,
          false,
          false,
          false,
          "",
          "",
          "auto",
          "",
          game.links || [],
          game.lc_url || "",
          // Keep the optional match after the existing add_game arguments.
          ...(game.catalog_match ? ["", "", null, [], null, null, "", "", "", null, game.catalog_match] : []),
        );
        if (result?.success) {
          added++;
          if (result.id) addedGames.push({ id: result.id, exe_path: game.exe_path });
        } else errors.push(`${game.title}: ${result?.error || t("frame.unknown_error")}`);
      } catch (error) {
        errors.push(`${game.title}: ${String(error)}`);
      }
    }
    if (added) window.dispatchEvent(new Event("wlib-refresh-library"));
    return { added, errors, games: addedGames };
  }

  /** `root` is the scanned folder: a copy keeps the folders that the game has below it. */
  async planImportCopy(folders: string[], dest: string, root: string): Promise<ImportCopyPlanResponse> {
    return this.invoke<ImportCopyPlanResponse>("plan_import_copy", folders, dest, root);
  }

  /** Copies games that Import folder added into a library folder, in the move queue. */
  async startGameCopy(items: ImportCopyItem[], dest: string, root: string): Promise<StartMoveResponse> {
    return this.invoke<StartMoveResponse>("start_game_copy", items, dest, root);
  }

  async markGameUpdated(game: GameRecord): Promise<ApiBasicResponse> {
    if (!hasAvailableUpdate(game)) return { success: false, error: t("game.update.no_newer") };
    return this.updateGame(game.id, { version: String(game.latest_version).trim() });
  }

  async openExtensionFolder(): Promise<ExtensionSyncStatus> {
    return this.invoke<ExtensionSyncStatus>("open_extension_folder");
  }

  async getExtensionServiceStatus(): Promise<ExtensionServiceStatus> {
    return this.invoke<ExtensionServiceStatus>("get_extension_service_status");
  }

  async getDownloadAccounts(): Promise<DownloadAccounts> { return this.invoke<DownloadAccounts>("get_download_accounts"); }
  async connectPixeldrainAccount(apiKey: string): Promise<PixeldrainConnectResponse> { return this.invoke("connect_pixeldrain_account", apiKey); }
  async disconnectPixeldrainAccount(): Promise<ApiBasicResponse> { return this.invoke("disconnect_pixeldrain_account"); }
  async connectMegaAccount(email: string, password: string, code = ""): Promise<MegaConnectResponse> { return this.invoke("connect_mega_account", email, password, code); }
  async disconnectMegaAccount(): Promise<ApiBasicResponse> { return this.invoke("disconnect_mega_account"); }
  async connectRpdlAccount(username: string, password: string): Promise<RpdlConnectResponse> { return this.invoke("connect_rpdl_account", username, password); }
  async disconnectRpdlAccount(): Promise<ApiBasicResponse> { return this.invoke("disconnect_rpdl_account"); }
  /** Opens the DLsite sign-in window and resolves when it closes. */
  async connectDlsiteAccount(): Promise<ApiBasicResponse> { return this.invoke("connect_dlsite_account"); }
  async disconnectDlsiteAccount(): Promise<ApiBasicResponse> { return this.invoke("disconnect_dlsite_account"); }
  async startDlsitePurchaseRead(): Promise<DlsitePurchaseReadStart> { return this.invokeNetwork<DlsitePurchaseReadStart>("start_dlsite_purchase_read", t("frame.network.action.dlsite_purchase_read"), []); }
  async getDlsitePurchaseReadStatus(): Promise<DlsitePurchaseReadStatus> { return this.invoke("get_dlsite_purchase_read_status"); }
  async cancelDlsitePurchaseRead(): Promise<ApiBasicResponse> { return this.invoke("cancel_dlsite_purchase_read"); }
  async importDlsitePurchases(readId: string, worknos: string[]): Promise<DlsitePurchaseImportResult> {
    return this.invokeLibraryChange<DlsitePurchaseImportResult>("import_dlsite_purchases", readId, worknos);
  }

  async getSteamStatus(): Promise<SteamStatus> { return this.invoke<SteamStatus>("get_steam_status"); }
  async addWlibToSteam(): Promise<ApiBasicResponse & {pending?: boolean; already_exists?: boolean; queued?: boolean}> { return this.invoke("add_wlib_to_steam"); }
  async setSteamGamesMode(mode: SteamMode): Promise<ApiBasicResponse> { return this.invoke("set_steam_games_mode", mode); }
  async setSteamAccount(account: string): Promise<ApiBasicResponse> { return this.invoke("set_steam_account", account); }
  async syncSteamShortcuts(): Promise<ApiBasicResponse> { return this.invoke("sync_steam_shortcuts"); }
  async setGameSteamShortcut(id: number, marked: boolean): Promise<ApiBasicResponse> { return this.invoke("set_game_steam_shortcut", id, marked); }
  async getGameSteamState(id: number): Promise<SteamGameState> { return this.invoke("get_game_steam_state", id); }

  async getSteamCoverConversions(): Promise<ApiBasicResponse & { covers?: SteamCoverConversion[] }> {
    return this.invoke("get_steam_cover_conversions");
  }
  async saveSteamCoverPng(token: string, data: string): Promise<ApiBasicResponse> {
    return this.invoke("save_steam_cover_png", token, data);
  }
  async getCoverCopyJob(visibleGameIds: number[]): Promise<ApiBasicResponse & { job?: CoverCopyJob | null }> {
    return this.invoke("get_cover_copy_job", visibleGameIds);
  }
  // No library change: the backend reloads the list itself when copies are ready.
  async saveCoverCopy(token: string, data: string): Promise<ApiBasicResponse> {
    return this.invoke("save_cover_copy", token, data);
  }

  async getExtensionPairing(): Promise<ExtensionPairingResponse> {
    return this.invoke<ExtensionPairingResponse>("get_extension_pairing");
  }

  async resolveExtensionPairing(requestId: string, allow: boolean): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("resolve_extension_pairing", requestId, allow);
  }

  async revokeExtensionPairing(pairingId: string): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("revoke_extension_pairing", pairingId);
  }

  async getStartupLaunchError(): Promise<{ error: string }> {
    return this.invoke<{ error: string }>("get_startup_launch_error");
  }

  async getStartupExtensionSyncStatus(): Promise<ExtensionSyncStatus> {
    return this.invoke<ExtensionSyncStatus>("get_startup_extension_sync_status");
  }

  async openInBrowser(url: string, kind?: LinkKind): Promise<ApiBasicResponse> {
    if (kind !== undefined) {
      return this.invoke<ApiBasicResponse>("open_in_browser", url, kind);
    }
    return this.invoke<ApiBasicResponse>("open_in_browser", url);
  }

  async listBrowsers(): Promise<ListBrowsersResponse> {
    return this.invoke<ListBrowsersResponse>("list_browsers");
  }

  async checkGameForUpdates(id: number): Promise<UpdateCheckResponse> {
    return this.invokeNetwork<UpdateCheckResponse>("check_game_for_updates", t("frame.network.action.update_check"), [id], true);
  }

  async checkAllUpdates(gameIds?: number[], options?: { refreshInfo?: boolean }): Promise<BulkUpdateStartResponse> {
    const refreshInfo = options?.refreshInfo === true;
    return this.invokeNetwork<BulkUpdateStartResponse>(
      "check_all_updates",
      refreshInfo ? t("frame.network.action.f95_info_refresh") : t("frame.network.action.update_check"),
      [gameIds ?? null, refreshInfo],
    );
  }

  async getUpdateStatus(): Promise<UpdateStatusResponse> {
    return this.invoke<UpdateStatusResponse>("get_update_status");
  }

  async getSourceHealth(): Promise<SourceHealthResponse> {
    return this.invoke<SourceHealthResponse>("get_source_health");
  }

  async markSourceHealthSeen(): Promise<MarkSourceHealthSeenResponse> {
    return this.invoke<MarkSourceHealthSeenResponse>("mark_source_health_seen");
  }

  /** Games a catalog update found newly abandoned since the last call, once each. */
  async takeAbandonedNotices(): Promise<{ id: number; title: string }[]> {
    const notices = await this.invoke<unknown>("take_abandoned_notices");
    return Array.isArray(notices)
      ? notices.filter((notice): notice is { id: number; title: string } =>
        !!notice && typeof notice === "object" && typeof (notice as { id?: unknown }).id === "number"
        && typeof (notice as { title?: unknown }).title === "string")
      : [];
  }

  async cancelUpdateCheck(): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("cancel_update_check");
  }

  async getAutoCheckSetting(): Promise<AutoCheckSettingResponse> {
    return this.invoke<AutoCheckSettingResponse>("get_auto_check_setting");
  }

  async getGamePlaySessions(
    gameId: number
  ): Promise<ApiBasicResponse & { sessions?: PlaySession[]; events?: VersionEvent[] }> {
    return this.invoke("get_game_play_sessions", gameId);
  }

  /** `uiBusy`: user work runs in the page, so the backend does not freeze it (design D6). */
  async setWindowFocused(focused: boolean, uiBusy: boolean): Promise<ApiBasicResponse> {
    return this.invoke("set_window_focused", focused, uiBusy);
  }

  /** The question "Keep wLib running?" is on screen; without this wLib quits. */
  async closeRequestShown(): Promise<ApiBasicResponse> {
    return this.invoke("close_request_shown");
  }

  async answerCloseRequest(answer: CloseRequestAnswer, remember: boolean): Promise<ApiBasicResponse> {
    return this.invoke("answer_close_request", answer, remember);
  }

  /** Whether the hidden page may be unloaded, and what it needs to come back (utils/pageResume.ts). */
  async reportPageState(mayUnload: boolean, reason: string, state: PageState): Promise<ApiBasicResponse> {
    return this.invoke("report_page_state", mayUnload, reason, state);
  }

  /** `resumed` when this page continues one that was unloaded. */
  /** Load the page again in the language that the backend uses now. `state` is what the next page continues with. */
  async loadPageAgain(state: PageState): Promise<ApiBasicResponse> {
    return this.invoke("load_page_again", state);
  }

  /** The file of "Try a translation file", or null. */
  async getTranslationFile(): Promise<TranslationFileResponse> {
    return this.invoke("get_translation_file");
  }

  /** The texts of the tried file. The page asks for them in main.ts, before this module loads. */
  async getTranslationTexts(): Promise<ApiBasicResponse & { texts?: Record<string, string> }> {
    return this.invoke("get_translation_texts");
  }

  async chooseTranslationFile(): Promise<TranslationFileResponse> {
    return this.invoke("choose_translation_file");
  }

  async loadTranslationFileAgain(): Promise<TranslationFileResponse> {
    return this.invoke("load_translation_file_again");
  }

  async stopTranslationFile(): Promise<TranslationFileResponse> {
    return this.invoke("stop_translation_file");
  }

  async takePageResume(): Promise<ApiBasicResponse & { resumed: boolean; state: unknown }> {
    return this.invoke("take_page_resume");
  }

  /** Whether the system starts this wLib at login. */
  async getLoginEntry(): Promise<ApiBasicResponse & LoginEntryState> {
    return this.invoke("get_login_entry");
  }

  async setLoginEntry(enabled: boolean): Promise<ApiBasicResponse & Partial<LoginEntryState>> {
    return this.invoke("set_login_entry", enabled);
  }

  async getControllerPresence(): Promise<ApiBasicResponse & { present: boolean | null }> {
    return this.invoke("get_controller_presence");
  }

  async setAutoCheckSetting(frequency: AutoCheckFrequency): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("set_auto_check_setting", frequency);
  }

  async launchGame(
    game_id: number,
    exe_path: string,
    command_line_args = "",
    run_japanese_locale = false,
    run_wayland = false,
    auto_inject_ce = false,
    custom_prefix = "",
    proton_version = "",
    launch_mode: LaunchMode = "auto",
    display_server?: GameDisplayServer,
    skip_switch_backup = false,
  ): Promise<LaunchGameResponse> {
    const extraArgs: unknown[] = skip_switch_backup
      ? [display_server ?? null, true]
      : display_server === undefined
        ? []
        : [display_server];
    return this.invoke(
      "launch_game",
      game_id,
      exe_path,
      command_line_args,
      run_japanese_locale,
      run_wayland,
      auto_inject_ce,
      custom_prefix,
      proton_version,
      launch_mode,
      ...extraArgs,
    );
  }

  async getAvailableRunners(): Promise<GetAvailableRunnersResponse> {
    return this.invoke<GetAvailableRunnersResponse>("get_available_runners");
  }

  async stopGame(gameId: number): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("stop_game", gameId);
  }

  async getRunningGames(): Promise<number[]> {
    return this.invoke<number[]>("get_running_games");
  }

  async getUrmStatus(gameId: number, targetId?: number): Promise<UrmStatusResponse> {
    return this.invoke<UrmStatusResponse>("get_urm_status", gameId, targetId ?? null);
  }

  async setUrmInstalled(gameId: number, installed: boolean, targetId?: number): Promise<UrmStatusResponse> {
    return this.invoke<UrmStatusResponse>("set_urm_installed", gameId, installed, targetId ?? null);
  }

  async browseUrmFile(startPath = ""): Promise<string> {
    return this.invoke<string>("browse_urm_file", startPath);
  }

  async getGameToolSupport(gameId: number, targetId?: number): Promise<GameToolSupportResponse> {
    return this.invoke<GameToolSupportResponse>("get_game_tool_support", gameId, targetId ?? null);
  }

  async getGameTools(gameId: number, targetId?: number): Promise<GameToolsResponse> {
    return this.invoke<GameToolsResponse>("get_game_tools", gameId, targetId ?? null);
  }

  async listBepinexVersions(gameId: number, targetId?: number): Promise<BepInExVersions> {
    return this.invoke<BepInExVersions>("list_bepinex_versions", gameId, targetId ?? null);
  }
  async installBepinex(gameId: number, buildId: string, targetId?: number): Promise<GameToolResult> {
    return this.invoke<GameToolResult>("install_bepinex", gameId, { build_id: buildId }, targetId ?? null);
  }
  async uninstallBepinex(gameId: number, removeUserData: boolean, targetId?: number): Promise<GameToolResult> {
    return this.invoke<GameToolResult>("uninstall_bepinex", gameId, { remove_user_data: removeUserData }, targetId ?? null);
  }
  async restoreBepinex(gameId: number, targetId?: number): Promise<GameToolResult> {
    return this.invoke<GameToolResult>("restore_bepinex", gameId, targetId ?? null);
  }
  async getUnityDecensorState(gameId: number, targetId?: number): Promise<UnityDecensorState> {
    return this.invoke<UnityDecensorState>("get_unity_decensor_state", gameId, targetId ?? null);
  }
  async scanUnityDecensor(gameId: number, targetId?: number): Promise<DecensorScanResult> {
    return this.invoke<DecensorScanResult>("scan_unity_decensor", gameId, targetId ?? null);
  }
  async installUnityDecensor(gameId: number, pack: DecensorPackId, targetId?: number): Promise<GameToolResult> {
    return this.invoke<GameToolResult>("install_unity_decensor", gameId, { pack }, targetId ?? null);
  }
  async nextUnityDecensorOption(gameId: number, targetId?: number): Promise<GameToolResult> {
    return this.invoke<GameToolResult>("next_unity_decensor_option", gameId, targetId ?? null);
  }
  async removeUnityDecensor(gameId: number, targetId?: number): Promise<GameToolResult> {
    return this.invoke<GameToolResult>("remove_unity_decensor", gameId, targetId ?? null);
  }

  async setRenpyConsole(gameId: number, enabled: boolean, developer: boolean, targetId?: number): Promise<GameToolResult> {
    return this.invoke<GameToolResult>("set_renpy_console", gameId, enabled, developer, targetId ?? null);
  }

  async extractRenpyArchives(gameId: number, options: RenpyExtractOptions, targetId?: number): Promise<GameToolResult> {
    return this.invoke<GameToolResult>("extract_renpy_archives", gameId, options, targetId ?? null);
  }

  async decryptRpgmAssets(gameId: number, targetId?: number): Promise<GameToolResult> {
    return this.invoke<GameToolResult>("decrypt_rpgm_assets", gameId, targetId ?? null);
  }

  async setRpgmUseDecrypted(gameId: number, enabled: boolean, targetId?: number): Promise<GameToolResult> {
    return this.invoke<GameToolResult>("set_rpgm_use_decrypted", gameId, enabled, targetId ?? null);
  }

  async extractRgssArchives(gameId: number, options: RgssExtractOptions, targetId?: number): Promise<GameToolResult> {
    return this.invoke<GameToolResult>("extract_rgss_archives", gameId, options, targetId ?? null);
  }

  async setRgssUseExtracted(gameId: number, enabled: boolean, targetId?: number): Promise<GameToolResult> {
    return this.invoke<GameToolResult>("set_rgss_use_extracted", gameId, enabled, targetId ?? null);
  }

  async getRpgmPlugins(gameId: number, targetId?: number): Promise<RpgmPluginsState> {
    return this.invoke<RpgmPluginsState>("get_rpgm_plugins", gameId, targetId ?? null);
  }

  // `code: "stale"` means the file changed after `revision` was loaded.
  async setRpgmPluginEnabled(
    gameId: number,
    index: number,
    enabled: boolean,
    revision: string,
    targetId?: number,
  ): Promise<RpgmPluginsState> {
    return this.invoke<RpgmPluginsState>("set_rpgm_plugin_enabled", gameId, index, enabled, revision, targetId ?? null);
  }

  async restoreRpgmPlugins(gameId: number, revision: string, replaceChanged: boolean, targetId?: number): Promise<RpgmPluginsState> {
    return this.invoke<RpgmPluginsState>("restore_rpgm_plugins", gameId, revision, replaceChanged, targetId ?? null);
  }

  async browseRpgmPluginFile(startPath?: string): Promise<string> {
    return this.invoke<string>("browse_rpgm_plugin_file", startPath ?? "");
  }

  async inspectRpgmPlugin(
    gameId: number,
    source: RpgmPluginSource,
    name?: string | null,
    targetId?: number,
  ): Promise<RpgmPluginInspectResponse> {
    return this.invoke<RpgmPluginInspectResponse>("inspect_rpgm_plugin", gameId, source, name ?? null, targetId ?? null);
  }

  async addRpgmPlugin(
    gameId: number,
    source: RpgmPluginSource,
    options: RpgmPluginAddOptions,
    targetId?: number,
  ): Promise<RpgmPluginsState> {
    return this.invoke<RpgmPluginsState>("add_rpgm_plugin", gameId, source, options, targetId ?? null);
  }

  async addRpgmPluginsAgain(gameId: number, revision: string, targetId?: number): Promise<RpgmPluginsAddAgainResponse> {
    return this.invoke<RpgmPluginsAddAgainResponse>("add_rpgm_plugins_again", gameId, revision, targetId ?? null);
  }

  async removeRpgmPlugin(
    gameId: number,
    index: number,
    revision: string,
    targetId?: number,
  ): Promise<RpgmPluginsState> {
    return this.invoke<RpgmPluginsState>("remove_rpgm_plugin", gameId, index, revision, targetId ?? null);
  }

  async dismissRpgmPlugins(gameId: number, targetId?: number): Promise<RpgmPluginsState> {
    return this.invoke<RpgmPluginsState>("dismiss_rpgm_plugins", gameId, targetId ?? null);
  }

  async deleteShelfRpgmPlugin(name: string): Promise<RpgmPluginShelfDeleteResponse> {
    return this.invoke<RpgmPluginShelfDeleteResponse>("delete_shelf_rpgm_plugin", name);
  }

  async getGameToolStatus(gameId: number, targetId?: number): Promise<GameToolStatus> {
    return this.invoke<GameToolStatus>("get_game_tool_status", gameId, targetId ?? null);
  }

  async cancelGameTool(gameId: number, targetId?: number): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("cancel_game_tool", gameId, targetId ?? null);
  }

  /** The game's mods; repairs an unfinished mod change first. */
  async getGameMods(gameId: number, targetId?: number): Promise<GameModsResponse> {
    return this.invoke<GameModsResponse>("get_game_mods", gameId, targetId ?? null);
  }

  async markGameModsSeen(gameId: number, targetId?: number): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("mark_game_mods_seen", gameId, targetId ?? null);
  }

  async getGameModStatus(gameId: number, targetId?: number): Promise<GameModStatus> {
    return this.invoke<GameModStatus>("get_game_mod_status", gameId, targetId ?? null);
  }

  async cancelGameModJob(gameId: number, targetId?: number): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("cancel_game_mod_job", gameId, targetId ?? null);
  }

  /** Extracts or copies a mod in the background; the preview comes in the job result. */
  async inspectModSource(
    gameId: number,
    /** job_id: the download queue job the archive came from ("Add as mod"). */
    options: { kind: "file" | "folder"; path: string; password?: string; job_id?: string },
    targetId?: number,
  ): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("inspect_mod_source", gameId, options, targetId ?? null);
  }

  async getModPreview(
    gameId: number,
    stagedId: string,
    choice: { root: string; target: string },
    targetId?: number,
  ): Promise<ApiBasicResponse & { preview?: GameModPreview }> {
    return this.invoke<ApiBasicResponse & { preview?: GameModPreview }>("get_mod_preview", gameId, stagedId, choice, targetId ?? null);
  }

  async discardModSource(gameId: number, stagedId: string, targetId?: number): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("discard_mod_source", gameId, stagedId, targetId ?? null);
  }

  async addGameMod(
    gameId: number,
    stagedId: string,
    options: { root: string; target: string; name: string; made_for: string; enable: boolean },
    targetId?: number,
  ): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("add_game_mod", gameId, stagedId, options, targetId ?? null);
  }

  async setGameModEnabled(gameId: number, modId: string, enabled: boolean, targetId?: number): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("set_game_mod_enabled", gameId, modId, enabled, targetId ?? null);
  }

  async setGameModOrder(gameId: number, order: string[], targetId?: number): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("set_game_mod_order", gameId, order, targetId ?? null);
  }

  async updateGameMod(
    gameId: number,
    modId: string,
    fields: { name?: string; made_for?: string },
    targetId?: number,
  ): Promise<ApiBasicResponse & { name?: string; made_for?: string }> {
    return this.invoke<ApiBasicResponse & { name?: string; made_for?: string }>("update_game_mod", gameId, modId, fields, targetId ?? null);
  }

  async removeGameMod(gameId: number, modId: string, targetId?: number): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("remove_game_mod", gameId, modId, targetId ?? null);
  }

  async restoreModsAfterUpdate(gameId: number, confirmed = false, targetId?: number): Promise<GameModRestoreResponse> {
    return this.invoke<GameModRestoreResponse>("restore_mods_after_update", gameId, confirmed, targetId ?? null);
  }

  async listRecipes(): Promise<ApiBasicResponse & { recipes?: InstallRecipe[] }> {
    return this.invoke<ApiBasicResponse & { recipes?: InstallRecipe[] }>("list_recipes");
  }

  /** Checks a .wlib-recipe.json file and stores a copy; error_code "recipe_exists" asks to replace. */
  async importRecipeFile(path: string, replace = false): Promise<RecipeImportResponse> {
    return this.invoke<RecipeImportResponse>("import_recipe_file", path, replace);
  }

  async exportRecipeFile(recipeId: string, folder: string): Promise<ApiBasicResponse & { path?: string }> {
    return this.invoke<ApiBasicResponse & { path?: string }>("export_recipe_file", recipeId, folder);
  }

  /** Deletes the recipe file; the mods it added stay. */
  async deleteRecipe(recipeId: string): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("delete_recipe", recipeId);
  }

  async makeRecipeFromMods(
    gameId: number,
    options: { mod_ids: string[]; name: string; notes: string; require_replaced: boolean },
    targetId?: number,
  ): Promise<ApiBasicResponse & { recipe?: InstallRecipe; unhashed?: string[] }> {
    return this.invoke<ApiBasicResponse & { recipe?: InstallRecipe; unhashed?: string[] }>("make_recipe_from_mods", gameId, options, targetId ?? null);
  }

  /** Starts the recipe check on the game's mod job; the result comes with getRecipeApplyStatus. */
  async checkRecipe(gameId: number, recipeId: string, targetId?: number): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("check_recipe", gameId, recipeId, targetId ?? null);
  }

  /** "preview" stages the pieces, "apply" adds them as mods, "cancel" drops the staged pieces. */
  async applyRecipe(
    gameId: number,
    recipeId: string,
    choices:
      | { step: "preview"; files: string[]; accept_warnings: boolean }
      | { step: "apply"; launch: { run_japanese_locale?: boolean; launch_target?: boolean } }
      | { step: "cancel" },
    targetId?: number,
  ): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("apply_recipe", gameId, recipeId, choices, targetId ?? null);
  }

  async getRecipeApplyStatus(gameId: number, targetId?: number): Promise<GameModStatus> {
    return this.invoke<GameModStatus>("get_recipe_apply_status", gameId, targetId ?? null);
  }

  async browseRecipeFile(startPath = ""): Promise<string> {
    return this.invoke<string>("browse_recipe_file", startPath);
  }

  /** Games whose unfinished mod change was undone at start; each is returned once. */
  async takeModNotices(): Promise<GameModNotice[]> {
    return this.invoke<GameModNotice[]>("take_mod_notices");
  }

  /** Converts the game's videos in place in the background; poll getWebMediaConversionStatus. */
  async startWebMediaConversion(gameId: number): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("start_web_media_conversion", gameId);
  }

  async cancelWebMediaConversion(gameId: number): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("cancel_web_media_conversion", gameId);
  }

  async getWebMediaConversionStatus(gameId: number): Promise<WebMediaStatus> {
    return this.invoke<WebMediaStatus>("get_web_media_conversion_status", gameId);
  }

  /** Starts the built-in player without the video dialog until the game's videos change. */
  async setWebMediaPlayAnyway(gameId: number): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("set_web_media_play_anyway", gameId);
  }

  async getExecutableModifiedTime(exe_path: string): Promise<ExecutableModifiedTimeResponse> {
    return this.invoke<ExecutableModifiedTimeResponse>("get_executable_modified_time", exe_path);
  }

  async listCompanionTools(): Promise<CompanionToolsResponse> {
    return this.invoke("list_companion_tools");
  }
  async saveCompanionTool(tool: CompanionToolInput): Promise<CompanionToolResponse> {
    return this.invoke("save_companion_tool", tool);
  }
  async deleteCompanionTool(toolId: number): Promise<ApiBasicResponse> {
    return this.invoke("delete_companion_tool", toolId);
  }
  async getGameCompanionTools(gameId: number): Promise<CompanionToolsResponse<GameCompanionTool>> {
    return this.invoke("get_game_companion_tools", gameId);
  }
  async setGameCompanionToolOverride(gameId: number, toolId: number, visible: boolean | null): Promise<ApiBasicResponse> {
    return this.invoke("set_game_companion_tool_override", gameId, toolId, visible);
  }
  async listLaunchableCompanionTools(gameId: number): Promise<CompanionToolsResponse> {
    return this.invoke("list_launchable_companion_tools", gameId);
  }
  async launchCompanionTool(gameId: number, toolId: number): Promise<ApiBasicResponse> {
    return this.invoke("launch_companion_tool", gameId, toolId);
  }

  async getLaunchTargets(game_id: number): Promise<LaunchTarget[]> {
    return this.invoke<LaunchTarget[]>("get_launch_targets", game_id);
  }

  async detectLaunchTargetRoot(
    game_id: number,
    exe_path: string,
    version = "",
  ): Promise<LaunchTargetRootResponse> {
    return this.invoke<LaunchTargetRootResponse>(
      "detect_launch_target_root",
      game_id,
      exe_path,
      version,
    );
  }

  async createLaunchTarget(
    game_id: number,
    label: string,
    exe_path: string,
    sort_order: number | null = null,
    version = "",
    version_kind: LaunchTargetVersionKind = "",
    install_root = "",
  ): Promise<LaunchTargetResponse> {
    return this.invoke<LaunchTargetResponse>(
      "create_launch_target",
      game_id,
      label,
      exe_path,
      sort_order,
      version,
      version_kind,
      install_root,
    );
  }

  async updateLaunchTarget(
    target_id: number,
    fields: Partial<
      Pick<
        LaunchTarget,
        "label" | "exe_path" | "sort_order" | "version" | "version_kind" | "install_root" | "launch_mode"
      >
    > & { not_a_version?: boolean },
  ): Promise<LaunchTargetResponse> {
    return this.invoke<LaunchTargetResponse>("update_launch_target", target_id, fields);
  }

  async deleteLaunchTarget(target_id: number): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("delete_launch_target", target_id);
  }

  async reorderLaunchTargets(
    game_id: number,
    target_ids: number[]
  ): Promise<LaunchTargetsResponse> {
    return this.invoke<LaunchTargetsResponse>(
      "reorder_launch_targets",
      game_id,
      target_ids,
    );
  }

  async makeVersionDefault(
    game_id: number,
    target_id: number,
    /** Undo sends back what the first reply said, so both targets are as before. */
    previous: { kind: LaunchTargetVersionKind; defaultLabel: string } | null = null,
  ): Promise<MakeVersionDefaultResponse> {
    return this.invokeLibraryChange<MakeVersionDefaultResponse>(
      "make_version_default",
      game_id,
      target_id,
      ...(previous ? [previous.kind, previous.defaultLabel] : []),
    );
  }

  /** Adds an executable on disk to a library game as a part. Changes no files. */
  async addGamePart(game_id: number, fields: GamePartFields): Promise<AddGamePartResponse> {
    return this.invokeLibraryChange<AddGamePartResponse>("add_game_part", game_id, fields);
  }

  async closeUpdateTrial(
    game_id: number,
    target_id: number,
  ): Promise<LaunchTargetResponse> {
    return this.invokeLibraryChange<LaunchTargetResponse>(
      "close_update_trial",
      game_id,
      target_id,
    );
  }

  async getSettings(): Promise<SettingsResponse> {
    return this.settingsRead.run(() => this.invoke<SettingsResponse>("get_settings"));
  }

  async setTagColor(tag: string, swatch: string | null): Promise<ApiBasicResponse & { tag_colors?: Record<string, string> }> {
    return this.invoke("set_tag_color", tag, swatch);
  }

  async getDiagnostics(): Promise<ApiBasicResponse & { basic?: DiagnosticsBasic; report_basic?: string }> {
    return this.invoke("get_diagnostics");
  }

  async getDiagnosticsTools(): Promise<ApiBasicResponse & { tools?: DiagnosticsTools }> {
    return this.invoke("get_diagnostics_tools");
  }

  async getDiagnosticsReport(): Promise<ApiBasicResponse & { report?: string }> {
    return this.invoke("get_diagnostics_report");
  }

  async openLogFolder(): Promise<ApiBasicResponse> {
    return this.invoke("open_log_folder");
  }

  async logUiError(report: UiErrorReport): Promise<ApiBasicResponse> {
    return this.invoke("log_ui_error", report);
  }

  async getPerformanceTools(refresh = false): Promise<{ gamemode: boolean; mangohud: boolean; gamescope: boolean }> {
    return this.invoke("get_performance_tools", refresh);
  }

  async getPerformanceToolHints(): Promise<PerformanceToolHints> {
    return this.invoke<PerformanceToolHints>("get_performance_tool_hints");
  }

  async getGamescopeStatus(refresh = false): Promise<GamescopeStatus> {
    return this.invoke<GamescopeStatus>("get_gamescope_status", refresh);
  }

  /** `gameId` targets that game's prefix (its own one when sandboxed) when `prefix` is empty. */
  async openWinePrefixTool(tool: "winecfg" | "winetricks", prefix: string, runner: string, gameId: number | null = null): Promise<ApiBasicResponse> {
    return this.invoke("open_wine_prefix_tool", tool, prefix, runner, gameId);
  }

  async getSandboxStatus(): Promise<SandboxStatus> {
    return this.invoke<SandboxStatus>("get_sandbox_status");
  }

  async recheckSandboxStatus(): Promise<SandboxStatus> {
    return this.invoke<SandboxStatus>("recheck_sandbox_status");
  }

  async getLocaleEmulatorStatus(): Promise<LocaleEmulatorStatus> {
    return this.invoke<LocaleEmulatorStatus>("get_locale_emulator_status");
  }

  async recheckLocaleEmulatorStatus(): Promise<LocaleEmulatorStatus> {
    return this.invoke<LocaleEmulatorStatus>("recheck_locale_emulator_status");
  }

  async getSandboxInstallInfo(): Promise<SandboxInstallInfo> {
    return this.invoke<SandboxInstallInfo>("get_sandbox_install_info");
  }

  async installSandboxTool(tool: string): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("install_sandbox_tool", tool);
  }

  async getSandboxInstallStatus(): Promise<InstallProgressStatus> {
    return this.invoke<InstallProgressStatus>("get_sandbox_install_status");
  }

  /** `undo_ids`: the changed games. They had the opposite value, so setSandboxForGames(undo_ids, !enabled) is the exact Undo. */
  async setSandboxForAllGames(enabled: boolean): Promise<ApiBasicResponse & {changed?: number; undo_ids?: number[]}> {
    return this.invokeLibraryChange("set_sandbox_for_all_games", enabled);
  }

  async setSandboxForGames(gameIds: number[], enabled: boolean): Promise<ApiBasicResponse & {changed?: number}> {
    return this.invokeLibraryChange("set_sandbox_for_games", gameIds, enabled);
  }

  async openGameSandboxFolder(gameId: number): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("open_game_sandbox_folder", gameId);
  }

  async getWebPlayerExports(gameId: number): Promise<ApiBasicResponse & { count?: number }> {
    return this.invoke("get_web_player_exports", gameId);
  }

  async openWebPlayerExportsFolder(gameId: number): Promise<ApiBasicResponse> {
    return this.invoke("open_web_player_exports_folder", gameId);
  }

  async openSteamKeyboard(): Promise<{ success: boolean; code?: string; error?: string }> {
    return this.invoke("open_steam_keyboard");
  }

  async getPlatformCapabilities(): Promise<PlatformCapabilities> {
    return this.invoke<PlatformCapabilities>("get_platform_capabilities");
  }

  /** "Check now": detect the LC Plus tier through the browser extension. */
  async checkLcPlus(): Promise<CheckLcPlusResponse> {
    return this.invokeNetwork<CheckLcPlusResponse>("check_lc_plus", t("frame.network.action.lc_plus_check"), []);
  }

  /** On a failure, `field` names the setting that was refused (gamescope fields). */
  /** `page_language` is there when the language was saved. */
  async saveSettings(settings: SettingsPayload): Promise<ApiBasicResponse & { field?: string; page_language?: PageLanguage }> {
    return this.invoke<ApiBasicResponse & { field?: string; page_language?: PageLanguage }>("save_settings", settings);
  }

  async getCatalogStatus(): Promise<CatalogStatusResponse> {
    return this.invoke<CatalogStatusResponse>("get_catalog_status");
  }

  /** Turns optional catalog data off and deletes it; the core catalog stays. */
  async removeCatalogOptionalData(): Promise<CatalogStatusResponse> {
    return this.invoke<CatalogStatusResponse>("remove_catalog_optional_data");
  }

  async checkCatalogNow(): Promise<CatalogStatusResponse> {
    return this.invokeNetwork<CatalogStatusResponse>("check_catalog_now", t("frame.network.action.catalog_check"), []);
  }

  async getOnboardingState(): Promise<OnboardingStateResponse> {
    return this.invoke<OnboardingStateResponse>("get_onboarding_state");
  }

  async setOnboardingStep(step: OnboardingStepId): Promise<OnboardingStepResponse> {
    return this.invoke<OnboardingStepResponse>("set_onboarding_step", step);
  }

  async finishOnboarding(status: OnboardingFinishStatus): Promise<OnboardingFinishResponse> {
    return this.invoke<OnboardingFinishResponse>("finish_onboarding", status);
  }

  async releaseCatalogHold(): Promise<OnboardingReleaseHoldResponse> {
    return this.invoke<OnboardingReleaseHoldResponse>("release_catalog_hold");
  }

  async dismissOnboardingIntro(): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("dismiss_onboarding_intro");
  }

  async getDiscoverStatus(): Promise<DiscoverStatusResponse> {
    return this.invoke<DiscoverStatusResponse>("get_discover_status");
  }

  async getDiscoverFilters(): Promise<DiscoverFiltersResponse> {
    return this.invoke<DiscoverFiltersResponse>("get_discover_filters");
  }

  async searchDiscover(query: DiscoverQuery): Promise<DiscoverSearchResponse> {
    return this.invoke<DiscoverSearchResponse>("search_discover", query);
  }

  async getDiscoverHidden(): Promise<DiscoverHiddenResponse> {
    return this.invoke<DiscoverHiddenResponse>("get_discover_hidden");
  }

  /** `value` is a card key, a developer name or a tag name. */
  async hideInDiscover(kind: DiscoverHiddenKind, value: string): Promise<DiscoverHideResponse> {
    return this.invoke<DiscoverHideResponse>("hide_in_discover", kind, value);
  }

  /** `value` is one of a game's listing IDs, a developer name or a tag name. */
  async unhideInDiscover(kind: DiscoverHiddenKind, value: string): Promise<DiscoverUnhideResponse> {
    return this.invoke<DiscoverUnhideResponse>("unhide_in_discover", kind, value);
  }

  /** Undo of a removal: puts the entry back as it was. */
  async restoreDiscoverHidden(kind: DiscoverHiddenKind, entry: DiscoverHiddenEntry): Promise<DiscoverHideResponse> {
    return this.invoke<DiscoverHideResponse>("restore_discover_hidden", kind, entry);
  }

  async getDiscoverSearches(): Promise<DiscoverSearchesResponse> {
    return this.invoke<DiscoverSearchesResponse>("get_discover_searches");
  }

  /** "create" refuses a used name (`name_in_use`); "update" needs one that exists. */
  async saveDiscoverSearch(
    name: string,
    search: string,
    filters: Record<string, DiscoverSavedFilterValue>,
    mode: "create" | "replace" | "update",
  ): Promise<DiscoverSearchesResponse> {
    return this.invoke<DiscoverSearchesResponse>("save_discover_search", name, search, filters, mode);
  }

  async renameDiscoverSearch(name: string, newName: string): Promise<DiscoverSearchesResponse> {
    return this.invoke<DiscoverSearchesResponse>("rename_discover_search", name, newName);
  }

  async deleteDiscoverSearch(name: string): Promise<DiscoverSearchDeleteResponse> {
    return this.invoke<DiscoverSearchDeleteResponse>("delete_discover_search", name);
  }

  /** Undo of a delete, with what the delete returned. */
  async restoreDiscoverSearch(entry: DiscoverSavedSearch, index: number, wasDefault: boolean): Promise<DiscoverSearchesResponse> {
    return this.invoke<DiscoverSearchesResponse>("restore_discover_search", entry, index, wasDefault);
  }

  /** A blank name leaves no default. */
  async setDefaultDiscoverSearch(name: string): Promise<DiscoverSearchesResponse> {
    return this.invoke<DiscoverSearchesResponse>("set_default_discover_search", name);
  }

  /** The taste behind "For you": the choices and the strongest tags. */
  async getDiscoverTaste(): Promise<DiscoverTasteOverview> {
    return this.invoke<DiscoverTasteOverview>("get_discover_taste");
  }

  async setDiscoverTaste(tag: string, choice: DiscoverTasteChoice): Promise<DiscoverTasteResponse> {
    return this.invoke<DiscoverTasteResponse>("set_discover_taste", tag, choice);
  }

  async resetDiscoverTaste(): Promise<DiscoverTasteResetResponse> {
    return this.invoke<DiscoverTasteResetResponse>("reset_discover_taste");
  }

  /** Undo of a reset; choices made since then win. */
  async restoreDiscoverTaste(taste: DiscoverTasteChoices): Promise<DiscoverTasteResponse> {
    return this.invoke<DiscoverTasteResponse>("restore_discover_taste", taste);
  }

  /** Mark all games added up to `until` (`added.until` of a search) as seen. */
  async markDiscoverSeen(until: string): Promise<DiscoverSeenResponse> {
    return this.invoke<DiscoverSeenResponse>("mark_discover_seen", until);
  }

  /** Undo of a mark, with its `since` and `previous`. */
  async restoreDiscoverSeen(until: string, previous: string): Promise<DiscoverSeenResponse> {
    return this.invoke<DiscoverSeenResponse>("restore_discover_seen", until, previous);
  }

  async searchDiscoverDevelopers(text: string): Promise<DiscoverDevelopersResponse> {
    return this.invoke<DiscoverDevelopersResponse>("search_discover_developers", text);
  }

  async getDiscoverGame(key: string): Promise<DiscoverGameResponse> {
    return this.invoke<DiscoverGameResponse>("get_discover_game", key);
  }

  async getDiscoverScreenshots(key: string): Promise<DiscoverScreenshotsResponse> {
    return this.invoke<DiscoverScreenshotsResponse>("get_discover_screenshots", key);
  }

  /** Adds the game as wishlisted from catalog data (no F95 request). */
  /**
   * Adds a catalog game as wishlisted. `selected` lists the identity keys to
   * save (default: the preview's default); catalog partners stay derived.
   */
  async addDiscoverGame(key: string, selected?: string[]): Promise<DiscoverAddResponse> {
    return this.invoke<DiscoverAddResponse>("add_discover_game", key, selected ?? null);
  }

  /** Removes a game Discover added for a download that never started; the backend decides. */
  async discardDiscoverGame(gameId: number): Promise<DiscoverDiscardResponse> {
    return this.invoke<DiscoverDiscardResponse>("discard_discover_game", gameId);
  }

  async getAddGameValues(identities: string[]): Promise<AddGameValuesResponse> {
    return this.invoke<AddGameValuesResponse>("get_add_game_values", identities);
  }

  /** Reads the shared Add game input from local data: links, work codes or a title search. */
  async lookupAddGameInput(query: string): Promise<AddGameLookupResponse> {
    return this.invoke<AddGameLookupResponse>("lookup_add_game_input", query);
  }

  /** Matches up to 500 `{name, folder}` entries against the local Discover index. */
  async matchGameNames(items: GameMatchNameInput[]): Promise<MatchGameNamesResponse> {
    return this.invoke<MatchGameNamesResponse>("match_game_names", items);
  }

  /** Matches up to 500 library games against catalog groups and the local Discover index. */
  async matchLibraryGames(
    gameIds: number[],
    includeLive?: boolean,
  ): Promise<MatchLibraryGamesResponse> {
    return this.invoke<MatchLibraryGamesResponse>(
      "match_library_games",
      gameIds,
      includeLive ?? false,
    );
  }

  /**
   * Links or replaces a catalog match onto a library game. `selected` lists the
   * identity keys to store (default: the candidate's default identity; `[]`
   * stores nothing).
   */
  async applyGameMatch(
    gameId: number,
    key: string,
    mode?: GameMatchMode,
    allowLive?: boolean,
    selected?: string[],
  ): Promise<ApplyGameMatchResponse> {
    return this.invokeLibraryChange<ApplyGameMatchResponse>(
      "apply_game_match",
      gameId,
      key,
      mode ?? "add",
      allowLive ?? false,
      selected ?? null,
    );
  }

  /** Removes a game's F95 or LC thread, keeping its other sources. */
  async unlinkGameThread(
    gameId: number,
    site: "f95" | "lc",
    allowLive?: boolean,
  ): Promise<UnlinkGameThreadResponse> {
    return this.invokeLibraryChange<UnlinkGameThreadResponse>(
      "unlink_game_thread",
      gameId,
      site,
      allowLive ?? false,
    );
  }

  /** Reverts a match or unlink when the game's threads have not changed since. */
  async undoGameMatch(
    gameId: number,
    added?: AppliedGameMatch | null,
    token?: string,
  ): Promise<UndoGameMatchResponse> {
    return this.invokeLibraryChange<UndoGameMatchResponse>(
      "undo_game_match",
      gameId,
      added ?? null,
      token ?? "",
    );
  }

  /** Background catalog suggestions for unlinked games; reading changes nothing. */
  async getMatchReview(includeRows = true): Promise<MatchReviewResponse> {
    return this.invoke<MatchReviewResponse>("get_match_review", includeRows);
  }

  /** Never suggest this catalog group, or one sharing an ID with it, for the game. */
  async rejectMatchSuggestion(gameId: number, key: string, revision: string): Promise<RejectMatchSuggestionResponse> {
    return this.invokeLibraryChange<RejectMatchSuggestionResponse>("reject_match_suggestion", gameId, key, revision);
  }

  /** Saves the selected identities of approved suggestions, each checked again. */
  async approveMatchReview(items: MatchReviewApproveItem[]): Promise<ApproveMatchReviewResponse> {
    return this.invokeLibraryChange<ApproveMatchReviewResponse>("approve_match_review", items);
  }

  /** Undoes an approved batch; a game edited since then keeps its newer links. */
  async undoMatchReview(token: string): Promise<UndoMatchReviewResponse> {
    return this.invokeLibraryChange<UndoMatchReviewResponse>("undo_match_review", token);
  }

  /** Local only: keep the game out of unsolicited suggestions. */
  async setGameMatchExcluded(gameId: number, excluded: boolean): Promise<SetGameMatchExcludedResponse> {
    return this.invokeLibraryChange<SetGameMatchExcludedResponse>("set_game_match_excluded", gameId, excluded);
  }

  /** Forgets every catalog match rejected for the game. */
  async clearGameMatchRejections(gameId: number): Promise<ClearGameMatchRejectionsResponse> {
    return this.invokeLibraryChange<ClearGameMatchRejectionsResponse>("clear_game_match_rejections", gameId);
  }

  async exportLibraryBackup(
    options: LibraryBackupOptions,
    destinationPath: string,
    passphrase: string | null = null,
  ): Promise<LibraryBackupExportResponse> {
    return this.invoke<LibraryBackupExportResponse>(
      "export_library_backup",
      options,
      destinationPath,
      passphrase,
    );
  }

  async inspectLibraryBackup(path: string, passphrase: string | null = null): Promise<LibraryBackupInspectResponse> {
    return this.invoke<LibraryBackupInspectResponse>("inspect_library_backup", path, passphrase);
  }

  async importLibraryBackup(
    path: string,
    options: LibraryBackupOptions,
    passphrase: string | null = null,
  ): Promise<LibraryBackupImportResponse> {
    return this.invoke<LibraryBackupImportResponse>(
      "import_library_backup",
      path,
      options,
      passphrase,
    );
  }

  async detectExternalLibrary(source: ExternalLibrarySource): Promise<ExternalLibraryDetectResponse> {
    return this.invoke<ExternalLibraryDetectResponse>("detect_external_library", source);
  }

  async inspectExternalLibrary(
    source: ExternalLibrarySource,
    path: string,
  ): Promise<ExternalLibraryInspectResponse> {
    return this.invoke<ExternalLibraryInspectResponse>("inspect_external_library", source, path);
  }

  async importExternalLibrary(
    source: ExternalLibrarySource,
    path: string,
    options: ExternalLibraryImportOptions,
  ): Promise<ExternalLibraryImportResponse> {
    return this.invoke<ExternalLibraryImportResponse>(
      "import_external_library",
      source,
      path,
      options,
    );
  }

  async startF95AccountRead(): Promise<F95AccountReadStartResponse> {
    return this.invokeNetwork<F95AccountReadStartResponse>("start_f95_account_read", t("frame.network.action.f95_account_read"), []);
  }

  async getF95AccountReadStatus(): Promise<F95AccountReadStatus> {
    return this.invoke<F95AccountReadStatus>("get_f95_account_read_status");
  }

  async cancelF95AccountRead(): Promise<F95AccountResponse> {
    return this.invoke<F95AccountResponse>("cancel_f95_account_read");
  }

  async importF95AccountLists(readId: string): Promise<F95AccountImportResponse> {
    return this.invokeLibraryChange<F95AccountImportResponse>("import_f95_account_lists", readId);
  }

  async browseExternalLibraryFile(source: ExternalLibrarySource, startPath = ""): Promise<string> {
    return this.invoke<string>("browse_external_library_file", source, startPath);
  }

  async getSyncStatus(): Promise<LibrarySyncStatus> { return this.invoke("get_sync_status"); }
  async setSyncFolder(path: string): Promise<LibrarySyncStatus> { return this.invoke("set_sync_folder", path); }
  async connectDropbox(): Promise<LibrarySyncStatus> { return this.invoke("connect_dropbox"); }
  async connectGdrive(): Promise<LibrarySyncStatus> { return this.invoke("connect_gdrive"); }
  async disconnectSync(): Promise<LibrarySyncStatus> { return this.invoke("disconnect_sync"); }
  async syncNow(): Promise<LibrarySyncStatus> { return this.invoke("sync_now"); }
  async pauseSync(): Promise<LibrarySyncStatus> { return this.invoke("pause_sync"); }
  async resumeSync(): Promise<LibrarySyncStatus> { return this.invoke("resume_sync"); }
  async listSyncSnapshots(): Promise<SyncSnapshotList> { return this.invoke("list_sync_snapshots"); }
  async restoreSyncSnapshot(name: string): Promise<SyncSnapshotRestore> {
    const result = await this.invoke<SyncSnapshotRestore>("restore_sync_snapshot", name);
    if (result.success) this.notifyLibraryChange(null);
    return result;
  }
  async resolveSyncChoice(choice: LibrarySyncChoice): Promise<LibrarySyncStatus> { return this.invoke("resolve_sync_choice", choice); }
  async setSyncPassphrase(passphrase: string | null): Promise<LibrarySyncStatus> { return this.invoke("set_sync_passphrase", passphrase); }
  async getOwnCoversAmount(): Promise<OwnCoversAmount> { return this.invoke("get_own_covers_amount"); }
  async setSyncOwnCovers(enabled: boolean): Promise<LibrarySyncStatus> { return this.invoke("set_sync_own_covers", enabled); }
  async unlockSync(passphrase: string): Promise<LibrarySyncStatus> { return this.invoke("unlock_sync", passphrase); }

  async browseFile(startPath = ""): Promise<string> {
    return this.invoke<string>("browse_file", startPath);
  }

  async browseRunnerFile(startPath = ""): Promise<string> {
    return this.invoke<string>("browse_runner_file", startPath);
  }

  async browseBackupFile(startPath = ""): Promise<string> {
    return this.invoke<string>("browse_backup_file", startPath);
  }

  async browseAttachmentFile(startPath = ""): Promise<string> {
    return this.invoke<string>("browse_attachment_file", startPath);
  }

  async listGameAttachments(gameId: number): Promise<GameAttachmentsResponse> {
    return this.invoke<GameAttachmentsResponse>("list_game_attachments", gameId);
  }

  async addGameAttachment(
    gameId: number,
    sourcePath: string,
  ): Promise<AddGameAttachmentResponse> {
    return this.invoke<AddGameAttachmentResponse>(
      "add_game_attachment",
      gameId,
      sourcePath,
    );
  }

  async openGameAttachment(gameId: number, name: string): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("open_game_attachment", gameId, name);
  }

  async removeGameAttachment(
    gameId: number,
    name: string,
  ): Promise<RemoveGameAttachmentResponse> {
    return this.invoke<RemoveGameAttachmentResponse>(
      "remove_game_attachment",
      gameId,
      name,
    );
  }

  async browseDirectory(startPath = ""): Promise<string> {
    return this.invoke<string>("browse_directory", startPath);
  }

  /** `gameFiles` also lists single game files: for installs, never for mods. */
  async browseArchiveFile(startPath = "", gameFiles = false): Promise<string> {
    return this.invoke<string>("browse_archive_file", startPath, gameFiles);
  }

  async lookupLcPartner(url: string): Promise<LewdCornerPartner> {
    return this.invoke<LewdCornerPartner>("lookup_lc_partner", url);
  }

  async lookupThreadDetails(url: string): Promise<ThreadDetailsResponse> {
    return this.invokeNetwork<ThreadDetailsResponse>("lookup_thread_details", t("frame.network.action.thread_lookup"), [url]);
  }

  async previewInstallDestination(options: InstallDestinationOptions): Promise<InstallDestinationResponse> {
    return this.invoke<InstallDestinationResponse>("preview_install_destination", options);
  }

  async listLibraryFolders(): Promise<LibraryFolder[]> {
    return this.invoke<LibraryFolder[]>("list_library_folders");
  }

  async planGameUninstall(gameIds: number[], rootOverrides: Record<string, string> = {}, targetId?: number): Promise<GameFilePlanResponse> {
    return this.invoke<GameFilePlanResponse>("plan_game_uninstall", gameIds, rootOverrides, targetId ?? null);
  }

  async uninstallGames(gameIds: number[], options: UninstallOptions): Promise<UninstallGamesResponse> {
    const result = await this.invoke<UninstallGamesResponse>("uninstall_games", gameIds, options);
    if (result?.uninstalled) this.notifyLibraryChange(null);
    return result;
  }

  async planGameMove(gameIds: number[], destParent: string, rootOverrides: Record<string, string> = {}): Promise<GameFilePlanResponse> {
    return this.invoke<GameFilePlanResponse>("plan_game_move", gameIds, destParent, rootOverrides);
  }

  async startGameMove(gameIds: number[], destParent: string, rootOverrides: Record<string, string> = {}): Promise<StartMoveResponse> {
    return this.invoke<StartMoveResponse>("start_game_move", gameIds, destParent, rootOverrides);
  }

  async getMoveStatus(): Promise<MoveStatus> {
    return this.invoke<MoveStatus>("get_move_status");
  }

  async cancelGameMove(cancelAll = false): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("cancel_game_move", cancelAll);
  }

  async getUpdateDownloadLinks(gameId: number, site: DownloadSite | "" = ""): Promise<UpdateDownloadLinks> {
    return this.invokeNetwork<UpdateDownloadLinks>("get_update_download_links", t("frame.network.action.download_link_check"), [gameId, site]);
  }
  async getGameChangelog(gameId: number, site: ChangelogSite): Promise<GameChangelogResponse> {
    return this.invokeNetwork<GameChangelogResponse>("get_game_changelog", t("frame.network.action.changelog_read"), [gameId, site]);
  }
  async closeUpdateDownloadLinks(gameId: number): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("close_update_download_links", gameId);
  }
  /** Adds the mirror to the download queue; `replaces` is a failed download's id. */
  async startUpdateDownload(gameId: number, linkId: string, replaces: string | null = null): Promise<ApiBasicResponse & {job_id?: string}> {
    return this.invokeNetwork<ApiBasicResponse & {job_id?: string}>("start_update_download", t("frame.network.action.download"), [gameId, linkId, replaces]);
  }
  /** A mirror of a mod build ("Get mod from thread"); it may run beside the game's own download. */
  async startModDownload(gameId: number, linkId: string, replaces: string | null = null): Promise<ApiBasicResponse & {job_id?: string}> {
    return this.invokeNetwork<ApiBasicResponse & {job_id?: string}>("start_mod_download", t("frame.network.action.mod_download"), [gameId, linkId, replaces]);
  }
  /** Opens a mod mirror in the browser and adds a mod browser row, also for an installed game. */
  async openModDownloadInBrowser(gameId: number, linkId: string, replaces: string | null = null): Promise<ApiBasicResponse & { job_id?: string }> {
    return this.invoke<ApiBasicResponse & { job_id?: string }>("open_mod_download_in_browser", gameId, linkId, replaces);
  }
  async getDownloadQueue(includeHistory = false): Promise<DownloadQueueStatus> {
    return this.invoke<DownloadQueueStatus>("get_download_queue", includeHistory);
  }
  async reorderDownloads(jobIds: string[]): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("reorder_downloads", jobIds);
  }
  /** outcome: "started", "yielded" (a running download gave up its slot) or "first" (next in line). */
  async startDownloadNow(jobId: string): Promise<StartDownloadNowResponse> {
    return this.invokeNetwork<StartDownloadNowResponse>("start_download_now", t("frame.network.action.download"), [jobId]);
  }
  async pauseDownload(jobId: string): Promise<ApiBasicResponse> { return this.invoke<ApiBasicResponse>("pause_download", jobId); }
  async resumeDownload(jobId: string): Promise<ApiBasicResponse> { return this.invokeNetwork<ApiBasicResponse>("resume_download", t("frame.network.action.download"), [jobId]); }
  async pauseAllDownloads(): Promise<ApiBasicResponse & {count?: number}> { return this.invoke<ApiBasicResponse & {count?: number}>("pause_all_downloads"); }
  async resumeAllDownloads(): Promise<ApiBasicResponse & {count?: number}> { return this.invokeNetwork<ApiBasicResponse & {count?: number}>("resume_all_downloads", t("frame.network.action.resume_of_all_paused_downloads"), []); }
  async retryDownload(jobId: string): Promise<ApiBasicResponse> { return this.invokeNetwork<ApiBasicResponse>("retry_download", t("frame.network.action.download_retry"), [jobId]); }
  async removeDownload(jobId: string): Promise<ApiBasicResponse> { return this.invoke<ApiBasicResponse>("remove_download", jobId); }
  async getDownloadRootsStatus(): Promise<DownloadRootsStatusResponse> {
    return this.invoke<DownloadRootsStatusResponse>("get_download_roots_status");
  }
  async forgetDownloadRoot(path: string): Promise<ForgetDownloadRootResponse> {
    return this.invoke<ForgetDownloadRootResponse>("forget_download_root", path);
  }
  /** Lets downloads run until the current hold (game or battery) ends. */
  async resumeDownloadsNow(): Promise<ApiBasicResponse> { return this.invoke<ApiBasicResponse>("resume_downloads_now"); }
  async findRpdlTorrents(gameId: number, version = "", refresh = false): Promise<RpdlSearchResponse> {
    return this.invokeNetwork<RpdlSearchResponse>("find_rpdl_torrents", t("frame.network.action.rpdl_search"), [gameId, version, refresh]);
  }
  async startRpdlDownload(gameId: number, torrentId: number, version = "", replaces: string | null = null): Promise<ApiBasicResponse & {job_id?: string}> {
    return this.invokeNetwork<ApiBasicResponse & {job_id?: string}>("start_rpdl_download", t("frame.network.action.torrent_download"), [gameId, torrentId, version, replaces]);
  }
  async saveRpdlTorrent(torrentId: number, folder: string): Promise<RpdlTorrentExportResponse> {
    return this.invokeNetwork<RpdlTorrentExportResponse>("save_rpdl_torrent", t("frame.network.action.rpdl_torrent_fetch"), [torrentId, folder]);
  }
  async getRpdlMagnet(torrentId: number): Promise<RpdlMagnetResponse> {
    return this.invokeNetwork<RpdlMagnetResponse>("get_rpdl_magnet", t("frame.network.action.rpdl_torrent_fetch"), [torrentId]);
  }
  async sendRpdlTorrentToWatchFolder(torrentId: number): Promise<RpdlTorrentExportResponse> {
    return this.invokeNetwork<RpdlTorrentExportResponse>("send_rpdl_torrent_to_watch_folder", t("frame.network.action.rpdl_torrent_fetch"), [torrentId]);
  }
  async answerSeedPrompt(jobId: string, seed: boolean, remember = false): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("answer_seed_prompt", jobId, seed, remember);
  }
  async stopSeeding(jobId: string): Promise<ApiBasicResponse> { return this.invoke<ApiBasicResponse>("stop_seeding", jobId); }
  /** `replaces`: the download that "Choose another" started from; a wishlisted game's browser row takes its place. */
  async openUpdateDownloadInBrowser(gameId: number, linkId: string, replaces: string | null = null): Promise<ApiBasicResponse & { job_id?: string }> {
    return this.invokeLibraryChange<ApiBasicResponse & { job_id?: string }>("open_update_download_in_browser", gameId, linkId, replaces);
  }
  async answerBrowserDownload(jobId: string, choice: "use" | "reject"): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("answer_browser_download", jobId, choice);
  }
  async chooseBrowserDownloadFile(jobId: string): Promise<ApiBasicResponse & { cancelled?: boolean }> {
    return this.invoke<ApiBasicResponse & { cancelled?: boolean }>("choose_browser_download_file", jobId);
  }
  async reopenBrowserDownload(jobId: string): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("reopen_browser_download", jobId);
  }

  /** `part` and `partCurrent` come from the download; without them the file name is read. */
  async inspectArchive(archivePath: string, gameId: number | null = null, targetId: number | null = null, libraryFolder: string | null = null, part: string | null = null, partCurrent: boolean | null = null): Promise<ArchiveInspectResponse> {
    return this.invoke<ArchiveInspectResponse>("inspect_archive", archivePath, gameId, targetId, libraryFolder, part, partCurrent);
  }

  async getAddedGameFiles(gameId: number, targetId: number | null = null): Promise<AddedGameFilesResponse> {
    return this.invoke<AddedGameFilesResponse>("get_added_game_files", gameId, targetId);
  }

  async installArchive(options: ArchiveInstallOptions): Promise<ArchiveInstallResponse> {
    return this.invokeLibraryChange<ArchiveInstallResponse>("install_archive", options);
  }

  async releaseDownloadArchive(path: string): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("release_download_archive", path);
  }

  async getArchiveInstallStatus(): Promise<ArchiveInstallStatus> {
    return this.invoke<ArchiveInstallStatus>("get_archive_install_status");
  }

  async cancelArchiveInstall(): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("cancel_archive_install");
  }

  async findDownloadOffers(): Promise<DownloadOffersResponse> {
    const now = Date.now();
    const desktop = typeof window.pywebview?.api?.find_download_offers === "function";
    if (this.downloadOfferScan?.desktop === desktop && now < this.downloadOfferScan.expires) {
      return this.downloadOfferScan.result;
    }
    const result = this.invoke<DownloadOffersResponse>("find_download_offers");
    this.downloadOfferScan = { desktop, expires: now + 60_000, result };
    return result;
  }

  async dismissDownloadOffer(key: string): Promise<ApiBasicResponse> {
    const response = await this.invoke<ApiBasicResponse>("dismiss_download_offer", key);
    const scan = this.downloadOfferScan;
    if (response.success && scan) {
      scan.result = scan.result.then(result => ({
        ...result,
        ...(result.offers ? { offers: result.offers.filter(offer => offer.key !== key) } : {}),
      }));
    }
    return response;
  }

  async installRpgmakerDependencies(
    prefix_path: string | null = null,
    proton_path: string | null = null
  ): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>(
      "install_rpgmaker_dependencies",
      prefix_path,
      proton_path,
    );
  }

  async installRpgmakerRtp(
    prefix_path: string | null = null,
    proton_path: string | null = null,
    game_id: number | null = null,
  ): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("install_rpgmaker_rtp", prefix_path, proton_path, game_id);
  }

  /** Stops the install. getInstallStatus() reports `cancelled` once its processes ended. */
  async cancelRuntimeInstall(job: RuntimeInstallJob): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("cancel_runtime_install", job);
  }

  async installRpgmakerLinuxRunner(): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("install_rpgmaker_linux_runner");
  }

  async installRpgmakerMkxpz(): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("install_rpgmaker_mkxpz");
  }

  /** Where EasyRPG Player is (Settings path, host command, wLib's copy). */
  async getEasyrpgStatus(): Promise<EasyRpgStatus> {
    return this.invoke<EasyRpgStatus>("get_easyrpg_status");
  }

  /** Downloads the pinned official EasyRPG Player in the background. */
  async installEasyrpg(): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("install_easyrpg");
  }

  async getEasyrpgInstallStatus(): Promise<EasyRpgInstallStatus> {
    return this.invoke<EasyRpgInstallStatus>("get_easyrpg_install_status");
  }

  async getRpgmakerRunnerOptions(request: RunnerOptionsRequest = {}): Promise<RunnerOptions> {
    return this.invoke<RunnerOptions>("get_rpgmaker_runner_options", request);
  }

  async getNwjsVersions(): Promise<ApiBasicResponse & { versions?: InstalledNwjsVersion[] }> {
    return this.invoke("get_nwjs_versions");
  }

  /** Asks nwjs.io for the versions to download. Only on the user's click. */
  async getNwjsDownloads(): Promise<ApiBasicResponse & { versions?: AvailableNwjsVersion[] }> {
    return this.invoke("get_nwjs_downloads");
  }

  /** Downloads in the background; the version becomes the choice of the game. */
  async downloadNwjsVersion(version: string, gameId: number): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("download_nwjs_version", version, gameId);
  }

  async getNwjsDownloadStatus(): Promise<NwjsDownloadStatus> {
    return this.invoke<NwjsDownloadStatus>("get_nwjs_download_status");
  }

  async cancelNwjsDownload(): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("cancel_nwjs_download");
  }

  /** `games`: how many went back to the default. */
  async removeNwjsVersion(version: string): Promise<ApiBasicResponse & { games?: number }> {
    return this.invokeLibraryChange("remove_nwjs_version", version);
  }

  async getRpgmakerRunnerInstallStatus(): Promise<RpgmakerRunnerInstallStatus> {
    return this.invoke<RpgmakerRunnerInstallStatus>("get_rpgmaker_runner_install_status");
  }

  async getAutoLaunchRuntime(
    exePath: string,
    autoInjectCe = false,
    customPrefix = "",
    protonVersion = "",
    sandboxed = false,
    easyrpgMode = "",
  ): Promise<AutoLaunchRuntime> {
    return this.invoke<AutoLaunchRuntime>(
      "get_auto_launch_runtime",
      exePath,
      autoInjectCe,
      customPrefix,
      protonVersion,
      sandboxed,
      easyrpgMode,
    );
  }

  async downloadProtonGe(): Promise<DownloadProtonResponse> {
    return this.invoke<DownloadProtonResponse>("download_proton_ge");
  }

  async cancelProtonDownload(): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("cancel_proton_download");
  }

  async getUmuStatus(): Promise<UmuStatus> { return this.invoke<UmuStatus>("get_umu_status"); }
  async downloadUmu(): Promise<ApiBasicResponse> { return this.invoke<ApiBasicResponse>("download_umu"); }
  async getUmuDownloadStatus(): Promise<UmuJobStatus> { return this.invoke<UmuJobStatus>("get_umu_download_status"); }
  async prepareUmuRuntime(): Promise<ApiBasicResponse> { return this.invoke<ApiBasicResponse>("prepare_umu_runtime"); }
  async getUmuRuntimeStatus(): Promise<UmuJobStatus> { return this.invoke<UmuJobStatus>("get_umu_runtime_status"); }
  async cancelUmuRuntimePrepare(): Promise<ApiBasicResponse> { return this.invoke<ApiBasicResponse>("cancel_umu_runtime_prepare"); }

  async getProtonDownloadStatus(): Promise<ProtonDownloadStatus> {
    return this.invoke<ProtonDownloadStatus>("get_proton_download_status");
  }

  async openDevTools(): Promise<void> {
    await this.invoke<void>("open_dev_tools");
  }

  async check_app_updates(): Promise<AppUpdateResponse> {
    return this.invoke<AppUpdateResponse>("check_app_updates");
  }

  /** The release that wLib knows about, without a request; no version when it knows none. */
  async getKnownAppRelease(): Promise<AppUpdateResponse> {
    return this.invoke<AppUpdateResponse>("get_known_app_release");
  }

  async get_app_version(): Promise<AppVersionResponse> {
    return this.invoke<AppVersionResponse>("get_app_version");
  }

  async startAppUpdate(): Promise<AppUpdateStartResponse> {
    return this.invoke<AppUpdateStartResponse>("start_app_update");
  }

  async getAppUpdateStatus(): Promise<AppUpdateStatus> {
    return this.invoke<AppUpdateStatus>("get_app_update_status");
  }

  async cancelAppUpdate(): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("cancel_app_update");
  }

  /** Restart into the installed update; `force` restarts while a game runs. */
  async restartAppForUpdate(force = false): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("restart_app_for_update", force);
  }

  async openAppUpdateInstaller(): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("open_app_update_installer");
  }

  async revealAppUpdateFile(): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("reveal_app_update_file");
  }

  async recheckAppUpdateInstall(): Promise<AppUpdateRecheckResponse> {
    return this.invoke<AppUpdateRecheckResponse>("recheck_app_update_install");
  }

  async isCheatEngineInstalled(): Promise<CheatEngineStatusResponse> {
    return this.invoke<CheatEngineStatusResponse>("is_cheat_engine_installed");
  }

  async downloadCheatEngine(): Promise<DownloadCheatEngineResponse> {
    return this.invoke<DownloadCheatEngineResponse>("download_cheat_engine");
  }

  async getInstallStatus(
    prefix_path: string | null = null,
    proton_path: string | null = null
  ): Promise<InstallStatusResponse> {
    return this.invoke<InstallStatusResponse>("get_install_status", prefix_path, proton_path);
  }

  async findSaveFiles(
    exe_path: string,
    title = "",
    engine = "",
    custom_prefix = "",
    proton_version = ""
  ): Promise<SaveLocation[]> {
    return this.invoke<SaveLocation[]>(
      "find_save_files",
      exe_path,
      title,
      engine,
      custom_prefix,
      proton_version,
    );
  }

  async openFolder(path: string): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("open_folder", path);
  }

  async getGameSaves(gameId: number): Promise<GameSavesResponse | ApiErrorResult> {
    return this.invoke<GameSavesResponse | ApiErrorResult>("get_game_saves", gameId);
  }

  async setGameSaveFolder(gameId: number, path: string): Promise<GameSaveFolderResponse> {
    return this.invoke<GameSaveFolderResponse>("set_game_save_folder", gameId, path);
  }

  async backupGameSaves(gameId: number): Promise<GameSaveActionResponse> {
    return this.invoke<GameSaveActionResponse>("backup_game_saves", gameId);
  }

  async importGameSaves(gameId: number, source: string): Promise<GameSaveActionResponse> {
    return this.invoke<GameSaveActionResponse>("import_game_saves", gameId, source);
  }

  async restoreGameSavesBackup(gameId: number, backupName: string): Promise<GameSaveActionResponse> {
    return this.invoke<GameSaveActionResponse>("restore_game_saves_backup", gameId, backupName);
  }

  async listRpgmSaves(gameId: number): Promise<RpgmSavesListResponse | ApiErrorResult> {
    return this.invoke<RpgmSavesListResponse | ApiErrorResult>("list_rpgm_saves", gameId);
  }

  async loadRpgmSave(gameId: number, file: string): Promise<RpgmSaveLoadResponse | ApiErrorResult> {
    return this.invoke<RpgmSaveLoadResponse | ApiErrorResult>("load_rpgm_save", gameId, file);
  }

  async writeRpgmSave(
    gameId: number,
    file: string,
    patches: RpgmPatch[],
    size: number,
    mtimeNs: string,
    revision: string,
  ): Promise<RpgmSaveWriteResponse | ApiErrorResult> {
    return this.invoke<RpgmSaveWriteResponse | ApiErrorResult>("write_rpgm_save", gameId, file, patches, size, mtimeNs, revision);
  }

  async getDataFolder(): Promise<DataFolderInfo | ApiErrorResult> {
    return this.invoke<DataFolderInfo | ApiErrorResult>("get_data_folder");
  }

  /** Checks a new data folder; "" is the default one. Changes nothing. */
  async planDataFolderChange(folder: string): Promise<DataFolderPlan | ApiErrorResult> {
    return this.invoke<DataFolderPlan | ApiErrorResult>("plan_data_folder_change", folder);
  }

  /** Closes wLib and changes the folder as the user confirmed it. */
  async startDataFolderChange(folder: string, action: string, target: string): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("start_data_folder_change", folder, action, target);
  }

  async acknowledgeDataFolderResult(): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("acknowledge_data_folder_result");
  }

  /** Checks a new save backup folder and counts the backups that would move. Changes nothing. */
  async planSaveBackupMove(folder: string): Promise<SaveBackupMovePlan | ApiErrorResult> {
    return this.invoke<SaveBackupMovePlan | ApiErrorResult>("plan_save_backup_move", folder);
  }

  /** Changes the save backup folder and moves the backups in the background; poll the status. */
  async startSaveBackupMove(folder: string, withoutMoving = false): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("start_save_backup_move", folder, withoutMoving);
  }

  async getSaveBackupMoveStatus(): Promise<SaveBackupMoveStatus | ApiErrorResult> {
    return this.invoke<SaveBackupMoveStatus | ApiErrorResult>("get_save_backup_move_status");
  }

  async cancelSaveBackupMove(): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("cancel_save_backup_move");
  }

  async openGameSaveBackup(gameId: number, backupName: string): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("open_game_save_backup", gameId, backupName);
  }

  /** The numbers of the Stats page. `error_code` "stats_off": Stats is turned off. */
  async getPlayStats(kind: StatsPeriodKind, year: number, month: number): Promise<PlayStats | ApiErrorResult> {
    return this.invoke<PlayStats | ApiErrorResult>("get_play_stats", kind, year, month);
  }

  /** Deletes the kept play history of a removed game for good. */
  async forgetRemovedGame(uid: string): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("forget_removed_game", uid);
  }

  async forgetRemovedGames(): Promise<ApiBasicResponse & { forgotten?: number }> {
    return this.invoke<ApiBasicResponse & { forgotten?: number }>("forget_removed_games");
  }

  async getStorageState(): Promise<StorageStateResponse> {
    return this.invoke<StorageStateResponse>("get_storage_state");
  }

  async startStorageScan(): Promise<ApiBasicResponse & { code?: string }> {
    return this.invoke<ApiBasicResponse & { code?: string }>("start_storage_scan");
  }

  async stopStorageScan(): Promise<ApiBasicResponse & { stopped?: boolean }> {
    return this.invoke<ApiBasicResponse & { stopped?: boolean }>("stop_storage_scan");
  }

  async previewStorageCleanup(action: StorageCleanupActionId): Promise<StorageCleanupPreviewResponse> {
    return this.invoke<StorageCleanupPreviewResponse>("preview_storage_cleanup", action);
  }

  async runStorageCleanup(previewId: string): Promise<StorageCleanupRunResponse> {
    return this.invoke<StorageCleanupRunResponse>("run_storage_cleanup", previewId);
  }

  async setStorageGameFolder(gameId: number, path: string): Promise<StorageGameFolderResponse> {
    return this.invoke<StorageGameFolderResponse>("set_storage_game_folder", gameId, path);
  }

  async clearStorageGameFolder(gameId: number): Promise<StorageGameFolderResponse> {
    return this.invoke<StorageGameFolderResponse>("clear_storage_game_folder", gameId);
  }

  async openStorageLocation(target: string): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("open_storage_location", target);
  }

  async getGameSources(gameId: number): Promise<GameSourcesResponse> {
    return this.invoke<GameSourcesResponse>("get_game_sources", gameId);
  }

  /** Why each shared field shows its value. Local data only: never a network request. */
  /** Each provider of a game and its roles now, for the compact Sources section. */
  async getGameSourceSummary(gameId: number): Promise<GameSourceSummaryResponse> {
    return this.invoke<GameSourceSummaryResponse>("get_game_source_summary", gameId);
  }

  async getGameFieldExplanations(gameId: number): Promise<GameFieldExplanationsResponse> {
    return this.invoke<GameFieldExplanationsResponse>("get_game_field_explanations", gameId);
  }

  async setGamePrimarySource(gameId: number, site: string): Promise<SourceActionResponse> {
    return this.invokeLibraryChange<SourceActionResponse>("set_game_primary_source", gameId, site);
  }

  /** Every listing the game can show, grouped by provider. Local data only. */
  async getGameSourceListings(gameId: number): Promise<GameSourceListingsResponse> {
    return this.invoke<GameSourceListingsResponse>("get_game_source_listings", gameId);
  }

  /** Choose the listing a provider uses for the game; "" goes back to automatic. */
  async setGameSourceListing(
    gameId: number,
    site: string,
    externalId: string,
  ): Promise<SourceActionResponse> {
    return this.invokeLibraryChange<SourceActionResponse>(
      "set_game_source_listing",
      gameId,
      site,
      externalId,
    );
  }

  async setGameSourceIgnored(
    gameId: number,
    site: string,
    externalId: string,
    ignored: boolean,
  ): Promise<SourceActionResponse> {
    return this.invokeLibraryChange<SourceActionResponse>(
      "set_game_source_ignored",
      gameId,
      site,
      externalId,
      ignored,
    );
  }

  /**
   * Saves a catalog partner the game shows as a source to the game itself.
   * With a reviewed suggestion's `revision`, a stale review is refused
   * (`error_code: "stale"`) and nothing is saved.
   */
  async attachGameSource(
    gameId: number,
    site: string,
    externalId: string,
    revision = "",
  ): Promise<ApiBasicResponse> {
    return this.invokeLibraryChange<ApiBasicResponse>(
      "attach_game_source",
      gameId,
      site,
      externalId,
      revision,
    );
  }

  async resetGameFields(gameId: number, fields: string[]): Promise<SourceActionResponse> {
    return this.invokeLibraryChange<SourceActionResponse>("reset_game_fields", gameId, fields);
  }

  /** Where each tag of a game comes from, and its tag policy. Local data only. */
  async getGameTagSources(gameId: number): Promise<GameTagSourcesResponse> {
    return this.invoke<GameTagSourcesResponse>("get_game_tag_sources", gameId);
  }

  /** Save a game's tag policy; its tags merge under it now (after unlock when locked). */
  async setGameTagPolicy(gameId: number, policy: GameTagPolicy): Promise<GameTagSourcesResponse> {
    return this.invokeLibraryChange<GameTagSourcesResponse>("set_game_tag_policy", gameId, policy);
  }

  /** Back to all sources and no exclusions; tags the user removed stay removed. */
  async resetGameTagPolicy(gameId: number): Promise<GameTagSourcesResponse> {
    return this.invokeLibraryChange<GameTagSourcesResponse>("reset_game_tag_policy", gameId);
  }

  /** Let a tag the user removed come back from its sources. */
  async restoreGameTag(gameId: number, tag: string): Promise<GameTagSourcesResponse> {
    return this.invokeLibraryChange<GameTagSourcesResponse>("restore_game_tag", gameId, tag);
  }

  async undoGameTagChange(token: string): Promise<GameTagSourcesResponse> {
    return this.invokeLibraryChange<GameTagSourcesResponse>("undo_game_tag_change", token);
  }

  /** Save which sources make the game's gallery; returns the new gallery. */
  async setGameGalleryChoice(gameId: number, choice: GameGalleryChoice): Promise<GameGalleryChoiceResponse> {
    return this.invokeLibraryChange<GameGalleryChoiceResponse>("set_game_gallery_choice", gameId, choice);
  }

  async undoGameGalleryChoice(token: string): Promise<GameGalleryChoiceResponse> {
    return this.invokeLibraryChange<GameGalleryChoiceResponse>("undo_game_gallery_choice", token);
  }

  /** Covers the game can follow, with source, role, size and class. Local data only. */
  async getGameCoverCandidates(gameId: number): Promise<GameCoverCandidatesResponse> {
    return this.invoke<GameCoverCandidatesResponse>("get_game_cover_candidates", gameId);
  }

  /** The global version and status tracking policies. */
  async getTrackingPolicy(): Promise<TrackingPolicyResponse> {
    return this.invoke<TrackingPolicyResponse>("get_tracking_policy");
  }

  /** Save one role's global policy; `{ mode: "automatic" }` resets it. */
  async setTrackingPolicy(role: TrackingRole, policy: TrackingRolePolicy): Promise<TrackingPolicyResponse> {
    return this.invokeLibraryChange<TrackingPolicyResponse>("set_tracking_policy", role, policy);
  }

  async resetTrackingPolicy(): Promise<TrackingPolicyResponse> {
    return this.invokeLibraryChange<TrackingPolicyResponse>("reset_tracking_policy");
  }

  /** One game's tracking: policies, what each source reported and the result. Local data only. */
  async getGameTracking(gameId: number): Promise<GameTrackingResponse> {
    return this.invoke<GameTrackingResponse>("get_game_tracking", gameId);
  }

  /** Set one role's policy for a game; null inherits the global policy again. */
  async setGameTrackingPolicy(
    gameId: number,
    role: TrackingRole,
    policy: TrackingRolePolicy | null,
  ): Promise<GameTrackingChangeResponse> {
    return this.invokeLibraryChange<GameTrackingChangeResponse>("set_game_tracking_policy", gameId, role, policy);
  }

  /** The global download order and purchase preference. Local data only. */
  async getDownloadPolicy(): Promise<DownloadPolicyResponse> {
    return this.invoke<DownloadPolicyResponse>("get_download_policy");
  }

  /** Change the given keys of the global download policy; an empty order is automatic. */
  async setDownloadPolicy(policy: DownloadPolicy): Promise<DownloadPolicyResponse> {
    return this.invoke<DownloadPolicyResponse>("set_download_policy", policy);
  }

  async resetDownloadPolicy(): Promise<DownloadPolicyResponse> {
    return this.invoke<DownloadPolicyResponse>("reset_download_policy");
  }

  /** One game's download policy, the global one and the result. Local data only. */
  async getGameDownloadPolicy(gameId: number): Promise<GameDownloadPolicyResponse> {
    return this.invoke<GameDownloadPolicyResponse>("get_game_download_policy", gameId);
  }

  /**
   * Set keys of a game's download policy; a key set to null inherits again and
   * null clears the whole policy. `replace` stores `policy` exactly (Undo).
   */
  async setGameDownloadPolicy(
    gameId: number,
    policy: { order?: DownloadSite[] | null; prefer_purchases?: boolean | null } | null,
    replace = false,
  ): Promise<GameDownloadPolicyChangeResponse> {
    return this.invokeLibraryChange<GameDownloadPolicyChangeResponse>("set_game_download_policy", gameId, policy, replace);
  }

  /** The global source order of each field. */
  async getMetadataFieldOrders(): Promise<FieldOrdersResponse> {
    return this.invoke<FieldOrdersResponse>("get_metadata_field_orders");
  }

  /** What an order would change, without saving it. Local data only. */
  async previewMetadataFieldOrder(field: OrderableField, order: string[]): Promise<FieldOrderPreviewResponse> {
    return this.invoke<FieldOrderPreviewResponse>("preview_metadata_field_order", field, order);
  }

  /** Save one field's order ([] resets it); other fields keep theirs. */
  async setMetadataFieldOrder(field: OrderableField, order: string[]): Promise<FieldOrderChangeResponse> {
    return this.invokeLibraryChange<FieldOrderChangeResponse>("set_metadata_field_order", field, order);
  }

  /** Save the orders of several fields as one change with one Undo ([] resets a field). */
  async setMetadataFieldOrders(orders: Partial<Record<OrderableField, string[]>>): Promise<FieldOrderChangeResponse> {
    return this.invokeLibraryChange<FieldOrderChangeResponse>("set_metadata_field_orders", orders);
  }

  async resetMetadataFieldOrders(): Promise<FieldOrderChangeResponse> {
    return this.invokeLibraryChange<FieldOrderChangeResponse>("reset_metadata_field_orders");
  }

  async undoMetadataFieldOrder(token: string): Promise<FieldOrdersResponse> {
    return this.invokeLibraryChange<FieldOrdersResponse>("undo_metadata_field_order", token);
  }

  /** Follow a listing for one field of a game; "" inherits again. */
  async setGameFieldChoice(gameId: number, field: OrderableField, choice: string): Promise<SourceActionResponse> {
    return this.invokeLibraryChange<SourceActionResponse>("set_game_field_choice", gameId, field, choice);
  }

  /** Copy a listing's current value of a field as the game's personal value. */
  async copyGameFieldValue(
    gameId: number,
    field: OrderableField,
    site: string,
    externalId: string,
  ): Promise<CopyFieldResponse> {
    return this.invokeLibraryChange<CopyFieldResponse>("copy_game_field_value", gameId, field, site, externalId);
  }

  async getOwnershipReview(): Promise<OwnershipReviewResponse> {
    return this.invoke<OwnershipReviewResponse>("get_ownership_review");
  }

  async applyOwnershipReview(gameIds: number[]): Promise<ApplyOwnershipReviewResponse> {
    return this.invokeLibraryChange<ApplyOwnershipReviewResponse>("apply_ownership_review", gameIds);
  }

  async dismissOwnershipReview(): Promise<ApiBasicResponse> {
    return this.invoke<ApiBasicResponse>("dismiss_ownership_review");
  }
}

export const api = new ApiService();

export { onWebviewReady };
