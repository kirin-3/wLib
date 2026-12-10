<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { useSitesOff } from "../../composables/useSitesOff";
import { ENGINE_OPTIONS, engineSaveFields, type EngineOption } from "../../utils/engines";
import { confirmAction } from "../../utils/confirm";
import { addLeaveGuard } from "../../utils/leaveGuard";
import { useControllerActions } from "../../utils/controllerActions";
import { gameCoverSrc, gameCoverError } from "../../utils/gameCover";
import CoverPlaceholder from "../CoverPlaceholder.vue";
import { ref, useTemplateRef, watch, computed, nextTick, onMounted, onBeforeUnmount } from "vue";
import { useEventListener } from "../../composables/useEventListener";
import { useRouter } from "vue-router";
import { sandboxSwitchState, networkSwitchState } from "../../utils/sandbox";
import { japaneseLocaleSwitchState, WINDOWS_TOOLS_ROUTE } from "../../utils/localeEmulator";
import { HTML_PLAYER_OPTIONS, isHtmlTarget, normalizeHtmlPlayer, resolveWebPlayer } from "../../utils/webPlayer";
import type { HtmlPlayerChoice } from "../../utils/webPlayer";
import type { LocaleEmulatorStatus, SandboxStatus } from "../../services/api";
import GameCompanionTools from "../GameCompanionTools.vue";
import TagColorPicker from "../TagColorPicker.vue";
import { colorForTag, loadTagColors } from "../../utils/tagColors";
import { pendingAreas, unsavedSummary, type PendingArea, type PendingField } from "../../utils/gameDetailPending";
import {
  IconArrowBackUp,
  IconBookFilled,
  IconCheck,
  IconChevronDown,
  IconChevronUp,
  IconDeviceFloppyFilled,
  IconCopy,
  IconExternalLinkFilled,
  IconFlameFilled,
  IconFolderOpenFilled,
  IconPaletteFilled,
  IconPlayerPlayFilled,
  IconPlayerStopFilled,
  IconDownload,
  IconRefresh,
  IconStarFilled,
  IconHeartFilled,
  IconHistory,
  IconDots,
  IconX,
  IconDeviceGamepad2Filled,
} from "@tabler/icons-vue";
import { gamePage, storeLabel, type GamePage } from "../../utils/storeLinks";
import { downloadSites, latestSiteLabel, normalizeLcThreadUrl, showLcFields } from "../../utils/lewdcorner";
import { api, onWebviewReady, type StoreLink } from "../../services/api";
import { notify, notifyError, notifyUndo } from "../../utils/toast";
import GameSeriesFields from "../library/GameSeriesFields.vue";
import GameLaunchCommands from "../library/GameLaunchCommands.vue";
import GameSeriesList from "../library/GameSeriesList.vue";
import { gamesStore } from "../../composables/useGamesStore";
import { seriesFilterOptions, NO_SERIES_FILTER } from "../../utils/series";
import { copyLink } from "../../utils/copyLink";
import {
  buildIgnoredSourceRows,
  sourceChoiceMessage,
  buildSourceRows,
  hasSourcesSection,
  otherStoreLinks,
  ratingSiteName,
  resetFieldLabel,
  resetTooltip,
  type SourceRowViewModel,
  hasCheckSource,
} from "../../utils/gameSources";
import { marked } from "marked";
import DOMPurify from "dompurify";
import { getSafeNotesLinkUrl, noteLinkUrl, noteLinkLabel, noteLinkHost, hasNoteLink } from "../../utils/notesLinks";
import { openInstallArchive } from "../../utils/installArchive";
import MenuButton, { type MenuButtonItem } from "../MenuButton.vue";
import {useUpdateDownloads} from "../../composables/useUpdateDownloads";
import { gameDownloadStatus, isUnfinished } from "../../utils/downloadQueue";
const updateDownloads = useUpdateDownloads();
import { rovingIndex, useModalKeyboard } from "../../utils/modalKeyboard";
import ScreenshotLightbox from "../ScreenshotLightbox.vue";
import { displayScreenshots, screenshotUrls, type ScreenshotUrls } from "../../utils/screenshots";
import { defaultTargetLabel, hasAvailableUpdate, isUpdateSkipped, isWishlisted, normalizeVersion, weightedRating } from "../../utils/libraryGames";
import { LANGUAGE_TAG_PREFIX, languageNames, linkLabel, parseAliasLines, parseLinkLines } from "../../utils/threadDetails";
import { easyrpgReasonText, normalizeEasyrpgMode, type EasyRpgMode } from "../../utils/easyrpg";
import type {
  AutoLaunchRuntime,
  EasyRpgStatus,
  GameAttachment,
  GameSource,
  NoteLink,
  GameRecord,
  DisplayServer,
  GameDisplayServer,
  LaunchTarget,
  PlatformCapabilities,
  PlaySession,
  PlaytimeTickDetail,
  RpgmakerLinuxRunnerStatus,
  RunnerInfo,
  UpdateGameResponse,
  GameToolEngine,
  GamescopeFilter,
  GamescopeScaler,
} from "../../services/api";
import { CONSERVATIVE_PLATFORM_CAPABILITIES } from "../../services/api";
import {
  getAutoWineControlsVisibility,
  getLaunchModeOptions,
  normalizeLaunchMode,
  resolveLaunchRuntimeOverrides,
  usesWineProtonControls,
} from "../../utils/launchMode";
import type { LaunchMode } from "../../utils/launchMode";
import { performanceToolName, performanceToolState } from "../../utils/performanceTools";
import { FILTER_OPTIONS, SCALER_OPTIONS, argsError, gamescopeEnabledForGame, normalizeResolution, resolutionError } from "../../utils/gamescope";
import { displayServerChip, gameDisplayServerOptions, normalizeDisplayServer, normalizeGameDisplayServer } from "../../utils/displayServer";
import { loadPlatformCapabilities } from "../../utils/platformCapabilities";
import { showSteamGameControl, steamIneligibleNote, steamStateLabel } from "../../utils/steam";
import {
  DEFAULT_PLAY_STATUS,
  getPlayStatusMeta,
  getPlayStatusOptions,
  normalizePlayStatus,
  type PlayStatus,
} from "../../utils/playStatus";
import PathStatus from "../PathStatus.vue";
import GameSavesSection from "../GameSavesSection.vue";
import GameToolsTab from "../GameToolsTab.vue";
import GameModsTab, { type ModSeed } from "../GameModsTab.vue";
import { modsTabLabel } from "../../utils/gameMods";

type UpdateCheckState = {
  running: boolean;
  type: "" | "success" | "error";
  message: string;
};


// One hue per engine; the text mixes toward --text-primary so it stays readable in both themes.
const ENGINE_HUES: Record<Exclude<EngineOption, "Others">, string> = {
  ADRIFT: "109, 128, 145",
  Flash: "189, 93, 56",
  Godot: "71, 140, 191",
  HTML: "191, 125, 54",
  Java: "177, 120, 45",
  QSP: "125, 82, 156",
  RAGS: "150, 80, 72",
  RPGM: "179, 128, 204",
  "Ren'Py": "176, 90, 112",
  Tads: "104, 127, 83",
  Unity: "93, 141, 147",
  "Unreal Engine": "119, 119, 132",
  WebGL: "74, 148, 161",
  "Wolf RPG": "145, 91, 53",
};

const isOpen = defineModel<boolean>({ required: true });
const props = defineProps<{
  game: GameRecord | null;
  updateCheckState: UpdateCheckState;
  isRunning?: boolean;
  /** The game is moving or waits in the move queue: its file fields are read-only. */
  moving?: boolean;
  /** The tab shown when the dialog opens (a launch refused for review opens Launch). */
  initialTab?: "Overview" | "Launch" | undefined;
}>();

const emit = defineEmits<{
  updated: [];
  remove: [game: GameRecord];
  uninstall: [game: GameRecord];
  move: [game: GameRecord];
  launch: [payload: GameRecord];
  "check-updates": [gameId: number];
  "targets-changed": [];
  stop: [gameId: number];
  /** Another game of the series was chosen in "In this series". */
  "open-game": [gameId: number];
}>();

const libraryGames = gamesStore.games;
// The store's copy follows saves made outside the form (launch commands).
const libraryGame = computed(() => libraryGames.value.find((entry) => entry.id === props.game?.id) ?? null);
const seriesSuggestions = computed(() =>
  seriesFilterOptions(libraryGames.value)
    .filter((option) => option.value !== NO_SERIES_FILTER)
    .map((option) => option.value),
);

const sandboxRouter = useRouter();
const sandboxEnabled = ref(false);
const gamemode = ref<"default" | "on" | "off">("default");
const mangohud = ref<"default" | "on" | "off">("default");
const gamescope = ref<"default" | "on" | "off">("default");
const gamescopeResolution = ref("");
const gamescopeScaler = ref<"" | GamescopeScaler>("");
const gamescopeFilter = ref<"" | GamescopeFilter>("");
const gamescopeArgs = ref("");
const performanceTools = ref({ gamemode: false, mangohud: false, gamescope: false });
const performanceDefaults = ref({ gamemode: false, mangohud: false, gamescope: false });
const toolOverrides = { gamemode, mangohud, gamescope } as const;
const gamescopeOn = computed(() => gamescopeEnabledForGame(gamescope.value, performanceDefaults.value.gamescope));
const gamescopeResolutionError = computed(() => (gamescopeOn.value ? resolutionError(gamescopeResolution.value) : ""));
const gamescopeArgsError = computed(() => (gamescopeOn.value ? argsError(gamescopeArgs.value) : ""));
const htmlPlayer = ref<HtmlPlayerChoice>("");
const htmlBuiltinDefault = ref(true);
const openPrefixTool = async (tool: "winecfg" | "winetricks") => {
  try {
    const gameId = typeof props.game?.id === "number" ? props.game.id : null;
    const result = await api.openWinePrefixTool(tool, useCustomPrefix.value ? customPrefix.value : "", protonVersion.value, gameId);
    if (!result.success) throw new Error(result.error || "Unknown error");
    notify(`Opening ${tool === "winecfg" ? "Winecfg" : "Winetricks"}…`, "success");
  } catch (error) { notifyError(String(error)); }
};
const blockNetwork = ref(false);
const sandboxStatus = ref<SandboxStatus | null>(null);
const japaneseLocale = computed(() =>
  japaneseLocaleSwitchState(platformCapabilities.value.platform, localeEmulatorStatus.value, runJapaneseLocale.value),
);
const localeEmulatorStatus = ref<LocaleEmulatorStatus | null>(null);

// Editable fields
const title = ref("");
const exePath = ref("");
// Name of the default launch target ("" shows "Default"), renamed from its row.
const defaultLabel = ref("");
const editingDefaultLabel = ref(false);
const defaultLabelDraft = ref("");
const savingDefaultLabel = ref(false);
const f95Url = ref("");
const lcUrl = ref("");
const siteLinks = ref<(StoreLink | string)[]>([]);
const newSitePage = ref("");
const siteLinkError = ref("");
const addSitePage = () => {
  const url = newSitePage.value.trim();
  if (!url) return;
  if (!siteLinks.value.some(link => (typeof link === "string" ? link : link.url) === url)) {
    siteLinks.value.push(url);
  }
  newSitePage.value = "";
  siteLinkError.value = "";
};
const lcEnabled = ref(false);
const catalogEnabled = ref(false);
const sitesOff = useSitesOff();
const canCheckUpdates = computed(() => !!props.game && hasCheckSource(props.game, sitesOff.value));
const lcPlus = ref(false);
const showLc = computed(() => showLcFields(props.game ?? {}, lcEnabled.value));
const lcError = computed(() =>
  lcUrl.value.trim() && !normalizeLcThreadUrl(lcUrl.value) ? "Enter a LewdCorner thread URL." : "",
);
const primaryPage = computed(() => props.game ? gamePage(props.game) : undefined);
const otherThreadPages = computed(() => {
  if (!props.game) return [];
  const game = props.game;
  return [
    game.f95_url ? gamePage(game, "f95") : undefined,
    game.lc_url ? gamePage(game, "lc") : undefined,
  ].filter((page): page is GamePage => page !== undefined && page.site !== primaryPage.value?.site);
});
const version = ref("");
const developer = ref("");
// F95 first-post details; aliases and links edit one per line (titles can hold commas).
const overview = ref("");
const originalTitle = ref("");
const aliasesText = ref("");
const language = ref("");
const linksText = ref("");
const finishedVersion = ref("");
const commandLineArgs = ref("");
const coverImage = ref("");
const localCoverUrl = ref("");
const localCoverName = ref("");
const coverBusy = ref(false);
const coverError = ref("");
// The cached copy belongs to the saved remote URL, so an edited URL skips it.
const cachedCover = ref({ url: "", source: "" });
const coverGame = computed(() => ({
  cover_local_url: localCoverUrl.value,
  cover_cache_url: coverImage.value === cachedCover.value.source ? cachedCover.value.url : "",
  cover_image_path: coverImage.value,
}));
const displayedCover = computed(() => gameCoverSrc(coverGame.value));
const changeLocalCover = async (remove = false) => {
  if (!props.game || coverBusy.value) return;
  const gameId = props.game.id;
  coverBusy.value = true;
  coverError.value = "";
  try {
    const result = remove ? await api.clearGameCover(gameId) : await api.chooseGameCover(gameId);
    if (props.game?.id !== gameId) return;
    if (!result.success) {
      coverError.value = result.error || "Could not update local cover.";
      return;
    }
    if ("cancelled" in result && result.cancelled) return;
    if (result.game) {
      localCoverUrl.value = result.game.cover_local_url || "";
      localCoverName.value = result.game.cover_local || "";
      coverImageFailed.value = false;
    }
    // The API dispatches wlib-refresh-library; keep this modal and unsaved edits open.
  } catch (error) {
    coverError.value = String(error);
  } finally {
    coverBusy.value = false;
  }
};
const onCoverError = (event: Event) => {
  coverImageFailed.value = !gameCoverError(event, coverGame.value);
};
const playStatus = ref<PlayStatus>(DEFAULT_PLAY_STATUS);
const isFavorite = ref(false);
const tags = ref<string[]>([]);
const engine = ref<EngineOption>("Others");
const newTag = ref("");
const latestVersion = ref("");
const skippedVersion = ref("");
const savingSkip = ref(false);
const engineMenuOpen = ref(false);
const baseTabs = ["Overview", "Journal", "Launch", "Info", "Notes"] as const;
type DetailTab = (typeof baseTabs)[number] | "Tools" | "Mods";
// The "Tools" tab holds save backups for every library game, so it is shown
// as "Saves". A game whose folder is a supported engine also gets the save
// editor and the engine tools there, and the tab is "Saves & tools".
const toolEngine = ref<GameToolEngine>("");
// Mods are only for installed games (core/api_mixins/mods.py).
const detailTabs = computed<DetailTab[]>(() => {
  if (typeof props.game?.id !== "number") return [...baseTabs];
  return isWishlisted(props.game) ? [...baseTabs, "Tools"] : [...baseTabs, "Tools", "Mods"];
});
const modsCount = ref(0);
const modsBadge = ref(false);
const modSeed = ref<ModSeed | null>(null);
const onModsSummary = (count: number, badge: boolean) => {
  modsCount.value = count;
  modsBadge.value = badge;
};
const tabLabel = (tab: DetailTab): string =>
  tab === "Tools" ? (toolEngine.value ? "Saves & tools" : "Saves") : tab === "Mods" ? modsTabLabel(modsCount.value) : tab;
const activeTab = ref<DetailTab>("Overview");
const notes = ref("");
const noteLinks = ref<NoteLink[]>([]);
const newNoteLinkUrl = ref("");
const newNoteLinkLabel = ref("");
const noteLinkError = ref("");
const notesEditing = ref(false);
const attachments = ref<GameAttachment[]>([]);
const loadingAttachments = ref(false);
const attachingFile = ref(false);
const removingAttachment = ref<string | null>(null);
let attachmentsRequestId = 0;
const coverImageFailed = ref(false);
const lightboxIndex = ref<number | null>(null);
const failedScreenshots = ref<Set<string>>(new Set());
const loadedScreenshots = ref<ScreenshotUrls[] | null>(null);
const inCatalog = ref(false);
const fullFallbacks = ref<Set<string>>(new Set());
let screenshotsRequest = 0;
const gameScreenshots = computed(() => displayScreenshots(loadedScreenshots.value ?? (props.game?.screenshots ?? []).map(screenshotUrls)));
const loadScreenshots = async () => {
  const id = props.game?.id;
  const request = ++screenshotsRequest;
  loadedScreenshots.value = null;
  inCatalog.value = false;
  fullFallbacks.value = new Set();
  failedScreenshots.value = new Set();
  if (!isOpen.value || typeof id !== "number") return;
  try {
    const result = await api.getGameScreenshots(id);
    if (request !== screenshotsRequest) return;
    if (result.success && result.screenshots) {
      loadedScreenshots.value = result.screenshots;
      inCatalog.value = result.in_catalog;
    }
  } catch { /* Stored screenshots remain available. */ }
};
watch(() => [isOpen.value, props.game?.id] as const, () => { void loadScreenshots(); }, { immediate: true });
const webPlayerExportCount = ref(0);
let webPlayerExportsRequestId = 0;
watch(() => [isOpen.value, props.game?.id] as const, async ([open, gameId]) => {
  const requestId = ++webPlayerExportsRequestId;
  webPlayerExportCount.value = 0;
  if (!open || gameId == null) return;
  try {
    const result = await api.getWebPlayerExports(gameId);
    if (requestId === webPlayerExportsRequestId && result.success) {
      webPlayerExportCount.value = result.count ?? 0;
    }
  } catch (error) {
    console.error("Could not load web player exports", error);
  }
}, { immediate: true });
watch(() => props.updateCheckState.running, (running, previous) => {
  if (previous && !running && isOpen.value) {
    void loadScreenshots();
    void loadGameSources();
  }
});

// Multi-source metadata & reset state (Tasks 7.1 & 7.2)
const rawGameSources = ref<GameSource[]>([]);
const rawIgnoredSources = ref<GameSource[]>([]);
const sourceUserSet = ref<Record<string, string>>({});
const sourcesBusy = ref(false);
let sourcesRequestId = 0;

const sourceRows = computed(() => buildSourceRows(rawGameSources.value));
const ignoredSourceRows = computed(() => buildIgnoredSourceRows(rawIgnoredSources.value));
const remainingStoreLinks = computed(() =>
  otherStoreLinks(props.game?.links, rawGameSources.value, rawIgnoredSources.value),
);
const showSourcesSection = computed(() =>
  hasSourcesSection(sourceRows.value, ignoredSourceRows.value, remainingStoreLinks.value),
);

const loadGameSources = async (explicitId?: number) => {
  const id = explicitId ?? props.game?.id;
  const request = ++sourcesRequestId;
  if (!isOpen.value || typeof id !== "number") {
    rawGameSources.value = [];
    rawIgnoredSources.value = [];
    sourceUserSet.value = {};
    return;
  }
  try {
    const result = await api.getGameSources(id);
    if (request !== sourcesRequestId) return;
    if (result.success) {
      rawGameSources.value = result.sources ?? [];
      rawIgnoredSources.value = result.ignored_sources ?? [];
      sourceUserSet.value = result.user_set ?? {};
    }
  } catch {
    // Keep existing source state on transient errors.
  }
};

watch(
  () => [isOpen.value, props.game] as const,
  ([open, game]) => {
    if (open && typeof game?.id === "number") {
      void loadGameSources(game.id);
    } else if (!open) {
      rawGameSources.value = [];
      rawIgnoredSources.value = [];
      sourceUserSet.value = {};
    }
  },
  { immediate: true },
);

const undoSourceAction = async (gameId: number, previous: Record<string, unknown>) => {
  const result = await api.updateGame(gameId, previous);
  if (!result.success) {
    throw new Error(result.error || "Could not restore previous source state");
  }
  window.dispatchEvent(new Event("wlib-refresh-library"));
  if (isOpen.value && props.game?.id === gameId) {
    await loadGameSources(gameId);
  }
};

const makePrimarySource = async (source: SourceRowViewModel) => {
  const gameId = props.game?.id;
  if (typeof gameId !== "number" || sourcesBusy.value) return;
  sourcesBusy.value = true;
  try {
    const result = await api.setGamePrimarySource(gameId, source.site);
    if (!result.success) {
      notifyError(result.error || "Could not change primary source.");
      return;
    }
    window.dispatchEvent(new Event("wlib-refresh-library"));
    await loadGameSources(gameId);
    if (result.changed && result.previous) {
      const previous = result.previous;
      notifyUndo(`Primary source set to ${source.displayName}.`, () =>
        undoSourceAction(gameId, previous),
      );
    }
  } catch (error) {
    notifyError(String(error));
  } finally {
    sourcesBusy.value = false;
  }
};

const toggleIgnoreSource = async (source: SourceRowViewModel, ignored: boolean) => {
  const gameId = props.game?.id;
  if (typeof gameId !== "number" || sourcesBusy.value) return;
  sourcesBusy.value = true;
  try {
    const result = await api.setGameSourceIgnored(gameId, source.site, source.externalId, ignored);
    if (!result.success) {
      notifyError(result.error || "Could not update source.");
      return;
    }
    window.dispatchEvent(new Event("wlib-refresh-library"));
    await loadGameSources(gameId);
    if (result.changed && result.previous) {
      const previous = result.previous;
      notifyUndo(sourceChoiceMessage(source, ignored), () => undoSourceAction(gameId, previous));
    }
  } catch (error) {
    notifyError(String(error));
  } finally {
    sourcesBusy.value = false;
  }
};

const resetFieldToSource = async (field: string) => {
  const gameId = props.game?.id;
  if (typeof gameId !== "number" || sourcesBusy.value) return;
  const expectedSourceValue = sourceUserSet.value[field];
  sourcesBusy.value = true;
  try {
    const result = await api.resetGameFields(gameId, [field]);
    if (!result.success) {
      notifyError(result.error || "Could not reset field.");
      return;
    }
    // Sync the reset form field + saved snapshot right away so even an unsaved
    // draft on this field reflects the source value immediately.
    const formKey = field === "cover_image_path" ? "cover_image" : field;
    if (expectedSourceValue !== undefined && formKey in formSetters) {
      const nextVal = formKey === "engine" ? normalizeEngine(expectedSourceValue) : expectedSourceValue;
      formSetters[formKey]?.(nextVal);
      if (savedSnapshot.value) {
        try {
          const snap = JSON.parse(savedSnapshot.value) as Record<string, unknown>;
          snap[formKey] = nextVal;
          savedSnapshot.value = JSON.stringify(snap);
        } catch {
          // Ignore malformed snapshot.
        }
      }
    }
    window.dispatchEvent(new Event("wlib-refresh-library"));
    await loadGameSources(gameId);
    if (result.changed && result.previous) {
      const previous = result.previous;
      notifyUndo(`${resetFieldLabel(field)} reset to source value.`, () =>
        undoSourceAction(gameId, previous),
      );
    }
  } catch (error) {
    notifyError(String(error));
  } finally {
    sourcesBusy.value = false;
  }
};
const hasCoverImage = computed(() => !!displayedCover.value && !coverImageFailed.value);
const galleryImages = computed(() => [
  ...(hasCoverImage.value ? [displayedCover.value] : []),
  ...gameScreenshots.value.map(image => image.full),
]);
const hasGallery = computed(() => galleryImages.value.length > 0);
const openLightboxAt = (index: number) => {
  lightboxIndex.value = index;
};
const closeLightbox = () => {
  lightboxIndex.value = null;
};
const markScreenshotFailed = (image: ScreenshotUrls) => {
  if (image.thumb !== image.full && !fullFallbacks.value.has(image.full))
    fullFallbacks.value = new Set([...fullFallbacks.value, image.full]);
  else failedScreenshots.value = new Set([...failedScreenshots.value, image.full]);
};
const runJapaneseLocale = ref(false);
const runWayland = ref(false);
const displayServer = ref<GameDisplayServer>("default");
const globalDisplayServer = ref<DisplayServer>("auto");
const displayOptions = computed(() => gameDisplayServerOptions(globalDisplayServer.value));
const displayServerNote = computed(() => gamescopeOn.value
  ? "Gamescope decides the display server for this game."
  : platformCapabilities.value.gaming_mode ? "Steam Gaming Mode decides the display server for this game." : "");
const autoInjectCe = ref(false);
const customPrefix = ref("");
const protonVersion = ref("");
const launchMode = ref<LaunchMode>("auto");
// EasyRPG Player for RPG Maker 2000/2003 games: "" host default, "on", "off".
const easyrpgMode = ref<EasyRpgMode>("");
const easyrpgStatus = ref<EasyRpgStatus | null>(null);
// Which player the default target opens in, as the launcher will resolve it.
const resolvedPlayer = computed(() =>
  resolveWebPlayer(exePath.value, launchMode.value, htmlPlayer.value, htmlBuiltinDefault.value, platformCapabilities.value.platform),
);
// "Opens in" applies to any HTML launch target, default or additional.
const htmlTargetPath = computed(() =>
  [exePath.value, ...launchTargets.value.map((target) => target.exe_path)].find(isHtmlTarget) ?? "",
);
const resolvedHtmlPlayer = computed(() =>
  resolveWebPlayer(htmlTargetPath.value, launchMode.value, htmlPlayer.value, htmlBuiltinDefault.value, platformCapabilities.value.platform),
);
const platformCapabilities = ref<PlatformCapabilities>({
  ...CONSERVATIVE_PLATFORM_CAPABILITIES,
});
const useCustomPrefix = ref(false);
const availableRunners = ref<RunnerInfo[]>([]);
const loadingRunners = ref(false);
const runnersLoaded = ref(false);
const rpgmakerLinuxRunnerAvailable = ref(false);
const rpgmakerLinuxRunnerLoaded = ref(false);
const rpgmakerLinuxRunnerError = ref("");
const autoLaunchRuntime = ref<AutoLaunchRuntime | null>(null);
let autoLaunchRuntimeTimer: ReturnType<typeof setTimeout> | null = null;
let autoLaunchRuntimeRequestId = 0;
const ceInstalled = ref(false);
const executableModifiedAt = ref<string | null>(null);
const loadingExecutableModifiedAt = ref(false);
const executableModifiedKnown = ref(false);
const executableModifiedRequestId = ref(0);
const launchTargets = ref<LaunchTarget[]>([]);
const newTargetLabel = ref("");
const newTargetPath = ref("");
const showAddLaunchTarget = ref(false);
const editingTargetId = ref<number | null>(null);
const editTargetLabel = ref("");
const editTargetPath = ref("");
const loadingLaunchTargets = ref(false);
const savingTargetId = ref<number | null>(null);
const deletingTargetId = ref<number | null>(null);
const addingLaunchTarget = ref(false);
const reorderingLaunchTargets = ref(false);
// Collections: chips toggle local state; membership is written on Save.
const collectionOptions = ref<string[]>([]);
const collectionMembership = ref<string[]>([]);
const newCollectionName = ref("");
const collectionError = ref("");
const collectionBusy = ref(false);
const actionsOpen = ref(false);
const collectionsOpen = ref(false);
const actionsContainer = useTemplateRef<HTMLElement>("actionsContainer");
const collectionsContainer = useTemplateRef<HTMLElement>("collectionsContainer");
const actionsButton = useTemplateRef<HTMLButtonElement>("actionsButton");
const collectionsButton = useTemplateRef<HTMLButtonElement>("collectionsButton");
function closePopover(kind: "actions" | "collections", focus = true) {
  if (kind === "actions") actionsOpen.value = false;
  else collectionsOpen.value = false;
  if (focus) void nextTick(() => (kind === "actions" ? actionsButton : collectionsButton).value?.focus());
}
function popoverKeydown(event: KeyboardEvent, kind: "actions" | "collections") {
  if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); closePopover(kind); return; }
  if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key) || event.target instanceof HTMLInputElement) return;
  const root = kind === "actions" ? actionsContainer.value : collectionsContainer.value;
  const items = [...(root?.querySelectorAll<HTMLElement>('[role="menuitem"], [role="menuitemcheckbox"]') || [])];
  if (!items.length) return;
  const index = items.indexOf(document.activeElement as HTMLElement);
  const next = event.key === "Home" ? 0 : event.key === "End" ? items.length - 1 : (index + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
  event.preventDefault(); items[next]?.focus();
}
function togglePopover(kind: "actions" | "collections") {
  const opening = kind === "actions" ? !actionsOpen.value : !collectionsOpen.value;
  actionsOpen.value = kind === "actions" && opening;
  collectionsOpen.value = kind === "collections" && opening;
  if (opening) void nextTick(() => (kind === "actions" ? actionsContainer : collectionsContainer).value?.querySelector<HTMLElement>('[role="menuitem"], [role="menuitemcheckbox"]')?.focus());
}
// Bumped when the modal closes so a late createCollection answer is dropped.
let collectionRequestId = 0;

// F95Zone rating (read-only, from scraper)
const pageRating = ref("");
const pageRatingCount = ref<number | null>(null);

// Personal ratings (0-5 scale)
const ratingGraphics = ref(0);
const ratingStory = ref(0);
const ratingFappability = ref(0);
const ratingGameplay = ref(0);

const saving = ref(false);
const deleting = ref(false);
const engineDropdownRef = useTemplateRef<HTMLElement>("engineDropdownRef");

const customStatuses = ref<string[]>([]);
const statuses = computed(() => getPlayStatusOptions([...customStatuses.value, playStatus.value]));
const runnerOptions = computed(() => protonVersion.value && !availableRunners.value.some((runner) => runner.path === protonVersion.value)
  ? [...availableRunners.value, { path: protonVersion.value, name: `${protonVersion.value} (custom)` }]
  : availableRunners.value);
const isNativeLaunchMode = computed(
  () => !usesWineProtonControls(launchMode.value),
);
const isRm2kGame = computed(() => autoLaunchRuntime.value?.engine === "rm2k");
const easyrpgReasonNote = computed(() =>
  easyrpgReasonText(autoLaunchRuntime.value?.engine, autoLaunchRuntime.value?.reason),
);
const autoResolvedToRpgmakerLinux = computed(
  () =>
    launchMode.value === "auto" &&
    autoLaunchRuntime.value?.runtime === "rpgmaker_linux",
);
// Visibility only: saved prefix/runner/CE values are untouched (see isNativeLaunchMode).
const wineControlsVisibility = computed(() =>
  getAutoWineControlsVisibility({
    wineProtonSupported: platformCapabilities.value.wine_proton,
    launchMode: launchMode.value,
    targets: [exePath.value, ...launchTargets.value.map((t) => t.exe_path)],
    resolvedToRpgmakerLinux: autoResolvedToRpgmakerLinux.value,
  }),
);
const showWineProtonControls = computed(
  () => wineControlsVisibility.value.showWineControls,
);
const hideWineControlsForAuto = computed(
  () => !wineControlsVisibility.value.showWineControls,
);
const showCheatEngineRow = computed(
  () => platformCapabilities.value.cheat_engine_injection && !isNativeLaunchMode.value && !hideWineControlsForAuto.value,
);
// Help for the selected runtime mode only; the warnings below the select stay as they are.
const runtimeModeHint = computed(() => {
  if (platformCapabilities.value.platform === "windows")
    return launchMode.value === "auto" ? "Auto Detect launches Windows games directly without Wine or Proton." : "";
  if (launchMode.value === "native") return "Linux Native runs the selected file directly.";
  if (launchMode.value === "rpgmaker_linux") return "RPGMaker Linux uses the external native-port runner when installed.";
  return "";
});
// Launch > Advanced is collapsed by default. It lists the options in it that
// are not at their default, and it opens when there is one, so no active
// option is hidden.
const advancedActive = computed<string[]>(() => {
  const caps = platformCapabilities.value;
  const items: string[] = [];
  if (caps.platform === "linux") {
    for (const tool of ["gamemode", "mangohud", "gamescope"] as const) {
      const value = toolOverrides[tool].value;
      if (value !== "default") items.push(`${performanceToolName(tool)} ${value}`);
    }
    if (gamescopeOn.value && (gamescopeResolution.value.trim() || gamescopeScaler.value || gamescopeFilter.value || gamescopeArgs.value.trim()))
      items.push("Gamescope options");
  }
  if (caps.japanese_locale && runJapaneseLocale.value) items.push("Japanese locale");
  if (caps.wayland) {
    const displayChip = displayServerChip(displayServer.value, globalDisplayServer.value);
    if (displayChip && !displayServerNote.value) items.push(displayChip);
    if (runWayland.value) items.push("Xwayland fixes");
  }
  if (showCheatEngineRow.value && autoInjectCe.value) items.push("Cheat Engine");
  return items;
});
const hasAdvancedLaunchOptions = computed(() => {
  const caps = platformCapabilities.value;
  return caps.platform === "linux" || caps.japanese_locale || caps.wayland || showCheatEngineRow.value;
});
const advancedOpen = ref(false);
// Until the user opens, closes or edits Advanced, it follows the loaded
// values: open when one is not at default. Values load after the window opens,
// so this also corrects the state that the previous game left.
const advancedTouched = ref(false);
watch(
  () => [isOpen.value, props.game?.id, advancedActive.value.length] as const,
  ([open, id, count], previous) => {
    const [wasOpen, previousId, previousCount] = previous ?? [false, undefined, 0];
    if (open && (!wasOpen || id !== previousId)) advancedTouched.value = false;
    if (!advancedTouched.value) advancedOpen.value = count > 0;
    else if (count > 0 && previousCount === 0) advancedOpen.value = true;
  },
  { immediate: true },
);
const onAdvancedToggle = (event: Event) => {
  const open = (event.target as HTMLDetailsElement).open;
  // A toggle that Vue caused already matches advancedOpen; any other is the user's.
  if (open !== advancedOpen.value) advancedTouched.value = true;
  advancedOpen.value = open;
};
const launchModeOptions = computed(() =>
  getLaunchModeOptions(
    platformCapabilities.value,
    rpgmakerLinuxRunnerAvailable.value,
    launchMode.value,
    autoResolvedToRpgmakerLinux.value,
  ),
);
const rpgmakerLinuxModeUnavailable = computed(
  () =>
    launchMode.value === "rpgmaker_linux" &&
    rpgmakerLinuxRunnerLoaded.value &&
    !rpgmakerLinuxRunnerAvailable.value,
);
const launchModeUnavailableOnPlatform = computed(
  () => !platformCapabilities.value.launch_modes.includes(launchMode.value),
);


// The footer Play launches the primary executable, so it needs a path to launch.
const isCurrentlyWishlisted = computed(() => !exePath.value.trim());

const hasUpdate = computed(() => hasAvailableUpdate({
  exe_path: exePath.value.trim(),
  version: version.value,
  latest_version: latestVersion.value,
  skipped_version: skippedVersion.value,
  play_status: playStatus.value,
}));
const updateSkipped = computed(() => isUpdateSkipped({
  exe_path: exePath.value,
  latest_version: latestVersion.value,
  skipped_version: skippedVersion.value,
}));
const toggleSkippedVersion = async () => {
  const gameId = props.game?.id;
  if (gameId == null || savingSkip.value) return;
  const next = updateSkipped.value ? "" : latestVersion.value;
  savingSkip.value = true;
  try {
    const result = await api.updateGame(gameId, { skipped_version: next });
    if (!result.success) throw new Error(result.error || "Could not change skipped version");
    if (props.game?.id === gameId) skippedVersion.value = next;
    notify(next ? `Skipping version ${next}.` : "Stopped skipping this version.", "success");
  } catch (error) {
    notifyError(String(error));
  } finally {
    savingSkip.value = false;
  }
  // Skipping swaps the update split button for "Stop skipping", and stopping swaps it back.
  // Move focus to the control that replaced the one the user used, so it does not fall to the page.
  if (props.game?.id !== gameId) return;
  if (next && updateSkipped.value) void nextTick(() => stopSkippingButton.value?.focus());
  else if (!next && !updateSkipped.value) void nextTick(() => updateMenu.value?.focus());
};
const stopSkippingButton = useTemplateRef<HTMLButtonElement>("stopSkippingButton");
const updateMenu = ref<InstanceType<typeof MenuButton> | null>(null);

const sessions = ref<PlaySession[]>([]);
const loadingJournal = ref(false);
const journalError = ref("");
let journalRequestId = 0;
const loadJournal = async () => {
  const gameId = props.game?.id;
  if (gameId == null) return;
  const requestId = ++journalRequestId;
  loadingJournal.value = true;
  journalError.value = "";
  try {
    const result = await api.getGamePlaySessions(gameId);
    if (requestId !== journalRequestId || props.game?.id !== gameId) return;
    if (!result.success) throw new Error(result.error || "Could not load play sessions");
    sessions.value = result.sessions || [];
  } catch (error) {
    if (requestId === journalRequestId) journalError.value = String(error);
  } finally {
    if (requestId === journalRequestId) loadingJournal.value = false;
  }
};
// Synced sessions can carry other time zones' offsets, so compare moments.
const sessionTime = (session: PlaySession) => Date.parse(session.started_at) || 0;
const newestFirst = (a: PlaySession, b: PlaySession) => sessionTime(b) - sessionTime(a) || b.id - a.id;
const journalGroups = computed(() => {
  const groups = new Map<string, { version: string; sessions: PlaySession[]; duration: number; lastPlayed: string }>();
  const newest = [...sessions.value].sort((a, b) => newestFirst(a, b));
  for (const session of newest) {
    const key = normalizeVersion(session.version);
    let group = groups.get(key);
    if (!group) {
      group = { version: session.version, sessions: [], duration: 0, lastPlayed: session.started_at };
      groups.set(key, group);
    }
    group.sessions.push(session);
    group.duration += session.duration_seconds;
  }
  return [...groups.entries()];
});
const beforeJournal = computed(() => Math.max(0,
  (props.game?.playtime_seconds || 0) - sessions.value.reduce((sum, session) => sum + session.duration_seconds, 0),
));
const newestSessionId = computed(() => [...sessions.value]
  .sort((a, b) => newestFirst(a, b))[0]?.id);
const journalDuration = (seconds: number) => {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds % 3600 / 60);
  return hours ? `${hours}h ${minutes}m` : minutes ? `${minutes}m ${seconds % 60}s` : `${seconds}s`;
};
const handleJournalTick = (event: Event) => {
  const detail = (event as CustomEvent<PlaytimeTickDetail>).detail;
  if (detail?.gameId === props.game?.id && isOpen.value && activeTab.value === "Journal") {
    void loadJournal();
  }
};

watch(() => [isOpen.value, props.game?.id, activeTab.value, props.isRunning] as const, ([open, , tab], previous) => {
  if (!open || props.game?.id !== previous?.[1]) {
    journalRequestId++;
    sessions.value = [];
    journalError.value = "";
  }
  if (open && tab === "Journal") void loadJournal();
});

const syncReadonlyMetadata = (game: GameRecord | null) => {
  latestVersion.value = game?.latest_version || "";
  skippedVersion.value = game?.skipped_version || "";
  pageRating.value = game?.rating || "";
  pageRatingCount.value = typeof game?.rating_count === "number" ? game.rating_count : null;
};

const sortLaunchTargets = (targets: LaunchTarget[]): LaunchTarget[] => {
  return targets
    .map((target) => ({ ...target }))
    .sort((a, b) => a.sort_order - b.sort_order || a.id - b.id);
};

const syncLaunchTargets = (game: GameRecord | null) => {
  launchTargets.value = sortLaunchTargets(game?.launch_targets || []);
};

const resetLaunchTargetForms = () => {
  showAddLaunchTarget.value = false;
  editingTargetId.value = null;
  newTargetLabel.value = "";
  newTargetPath.value = "";
  editTargetLabel.value = "";
  editTargetPath.value = "";
};

const isCurrentGame = (gameId: number): boolean => {
  return isOpen.value && props.game?.id === gameId;
};

const normalizeEngine = (value: string | null | undefined): EngineOption => {
  const normalized = String(value || "").trim().toLowerCase();
  if (!normalized || normalized === "unknown" || normalized === "null") {
    return "Others";
  }

  const match = ENGINE_OPTIONS.find(
    (option) => option.toLowerCase() === normalized,
  );
  return match || "Others";
};

const getEngineBadgeStyle = (value: EngineOption): string => {
  if (value === "Others") {
    return "background: var(--bg-overlay); border: 1px solid var(--border); color: var(--text-secondary)";
  }
  const rgb = ENGINE_HUES[value];
  return `background: rgba(${rgb}, 0.16); border: 1px solid rgba(${rgb}, 0.36); color: color-mix(in srgb, rgb(${rgb}) 55%, var(--text-primary))`;
};

const selectedEngineStyle = computed(() => getEngineBadgeStyle(engine.value));

const weightedRatingNote = computed(() => {
  const score = weightedRating({ rating: pageRating.value, rating_count: pageRatingCount.value });
  if (score === null || pageRatingCount.value === null) return "";
  const count = pageRatingCount.value;
  const noun = count === 1 ? "review" : "reviews";
  return `Adjusted ${score.toFixed(2)} for ${count.toLocaleString("en-US")} ${noun}`;
});

const summaryItems = computed(() => [
  {
    label: props.game?.rating_site ? `${ratingSiteName(props.game.rating_site)} rating` : "Rating",
    value: pageRating.value || "Unavailable",
    subtext: weightedRatingNote.value,
    accent: pageRating.value ? "color: var(--rating-accent)" : "",
    showStar: !!pageRating.value,
  },
  {
    label: "Playtime",
    value: formatPlaytime(props.game?.playtime_seconds),
    subtext: "",
    accent: "",
    showStar: false,
  },
  {
    label: "Last played",
    value: formatLastPlayed(props.game?.last_played),
    subtext: "",
    accent: "",
    showStar: false,
  },
]);

const ratingCategories = [
  { label: "Graphics", field: "rating_graphics", rating: ratingGraphics, icon: IconPaletteFilled },
  { label: "Story", field: "rating_story", rating: ratingStory, icon: IconBookFilled },
  { label: "Fappability", field: "rating_fappability", rating: ratingFappability, icon: IconFlameFilled },
  { label: "Gameplay", field: "rating_gameplay", rating: ratingGameplay, icon: IconDeviceGamepad2Filled },
] as const;

// Launch and info fields save explicitly; Overview fields save on click.
// Object keys keep the dirty-check string stable and let one field's baseline
// be patched without wiping the dirty state of the others. The typed keys keep
// this list and the tab map in gameDetailPending.ts the same.
const formFields = (): Record<PendingField, unknown> => ({
    gamemode: gamemode.value,
    mangohud: mangohud.value,
    gamescope: gamescope.value,
    gamescope_resolution: gamescopeResolution.value,
    gamescope_scaler: gamescopeScaler.value,
    gamescope_filter: gamescopeFilter.value,
    gamescope_args: gamescopeArgs.value,
    html_player: htmlPlayer.value,
    sandbox_enabled: sandboxEnabled.value,
    block_network: blockNetwork.value,
    title: title.value,
    exe_path: exePath.value,
    f95_url: f95Url.value,
    lc_url: lcUrl.value,
    // A typed link that was not added yet is a pending change too.
    links: newSitePage.value.trim() ? [...siteLinks.value, newSitePage.value.trim()] : siteLinks.value,
    version: version.value,
    developer: developer.value,
    overview: overview.value,
    original_title: originalTitle.value,
    aliases: aliasesText.value,
    language: language.value,
    external_links: linksText.value,
    finished_version: finishedVersion.value,
    command_line_args: commandLineArgs.value,
    cover_image: coverImage.value,
    engine: engine.value,
    run_japanese_locale: runJapaneseLocale.value,
    run_wayland: runWayland.value,
    display_server: displayServer.value,
    auto_inject_ce: autoInjectCe.value,
    use_custom_prefix: useCustomPrefix.value,
    custom_prefix: customPrefix.value,
    proton_version: protonVersion.value,
    launch_mode: launchMode.value,
    easyrpg_mode: easyrpgMode.value,
    collections: collectionMembership.value,
    progress: notes.value,
    note_links: noteLinks.value,
  });
const formSnapshot = (): string => JSON.stringify(formFields());
const savedSnapshot = ref("");
const quickFields = (): Record<string, unknown> => ({
  play_status: playStatus.value,
  is_favorite: isFavorite.value ? 1 : 0,
  tags: tags.value.join(", "),
  rating_graphics: ratingGraphics.value,
  rating_story: ratingStory.value,
  rating_fappability: ratingFappability.value,
  rating_gameplay: ratingGameplay.value,
});
const savedQuickFields = ref<Record<string, unknown>>({});
const hasUnsavedChanges = computed(() =>
  formSnapshot() !== savedSnapshot.value ||
  JSON.stringify(quickFields()) !== JSON.stringify(savedQuickFields.value),
);
// The tabs (and header collections) whose edits wait for Save changes.
const unsavedAreas = computed<PendingArea[]>(() => {
  let saved: Partial<Record<PendingField, unknown>> = {};
  try {
    saved = JSON.parse(savedSnapshot.value || "{}") as Partial<Record<PendingField, unknown>>;
  } catch { /* An unreadable baseline marks every area. */ }
  return pendingAreas(formFields(), saved);
});
const tabHasUnsaved = (tab: DetailTab): boolean => (unsavedAreas.value as string[]).includes(tab);
const unsavedText = computed(() => unsavedSummary(unsavedAreas.value));

// Ratings and tags save as they change. A short "Saved" replaces the hint
// next to their heading, so the user sees that nothing waits for Save changes.
type QuickArea = "ratings" | "tags";
const quickSaved = ref<QuickArea | null>(null);
let quickSavedTimer: ReturnType<typeof setTimeout> | undefined;
const showQuickSaved = (area: QuickArea, gameId: number | undefined, res: UpdateGameResponse | undefined) => {
  if (!res || res.success === false || typeof gameId !== "number" || !isCurrentGame(gameId)) return;
  clearTimeout(quickSavedTimer);
  quickSaved.value = area;
  quickSavedTimer = setTimeout(() => { quickSaved.value = null; }, 2000);
};
onBeforeUnmount(() => clearTimeout(quickSavedTimer));

watch(displayedCover, () => { coverImageFailed.value = false; });

const steamState = ref<{success?: boolean; state?: string; marked?: boolean; mode?: string; eligible?: boolean; reason?: string}>({});
const refreshSteamState = async () => {
  if (!props.game || platformCapabilities.value.platform !== "linux") return;
  const gameId = props.game.id;
  try {
    const state = await api.getGameSteamState(gameId);
    // A reply for a game the modal no longer shows must not land on the new one.
    if (props.game?.id === gameId) steamState.value = state;
  }
  catch (error) { console.error("Could not load Steam state", error); }
};
const setSteamMark = async (event: Event) => {
  if (!props.game) return;
  const input = event.target as HTMLInputElement;
  const wanted = input.checked;
  try {
    const result = await api.setGameSteamShortcut(props.game.id, wanted);
    if (!result.success) throw new Error(result.error || "Could not update Steam mark");
  } catch (error) {
    // The bound value did not change, so Vue will not reset the switch itself.
    input.checked = !wanted;
    notifyError(error instanceof Error ? error.message : String(error));
  }
  await refreshSteamState();
};
watch(() => [isOpen.value, props.game?.id, activeTab.value, platformCapabilities.value.platform] as const, ([open, id, tab, platform], _previous, cleanup) => {
  if (!open || !id || tab !== "Launch" || platform !== "linux") return;
  void refreshSteamState();
  const timer = setInterval(refreshSteamState, 3000);
  cleanup(() => clearInterval(timer));
});

const lastSyncedId = ref<number | null>(null);

const parseGameTags = (raw: GameRecord["tags"]): string[] => {
  if (typeof raw === "string" && raw) {
    return raw.split(",").map((t) => t.trim()).filter(Boolean);
  }
  if (Array.isArray(raw)) {
    return raw.map((tag) => String(tag).trim()).filter(Boolean);
  }
  return [];
};

const detailLinks = computed(() => parseLinkLines(linksText.value));
const languageTags = computed(() => languageNames(language.value).map((name) => LANGUAGE_TAG_PREFIX + name));

// F95 backfill must stop refilling tags once the user changed them. Saving an
// untouched tag list must not set that mark.
const userEditedTagFields = (): Record<string, unknown> =>
  props.game && tags.value.join(", ") !== parseGameTags(props.game.tags).join(", ")
    ? { tags_user_edited: true }
    : {};

// What a game record holds for each form field, keyed like formSnapshot().
const gameFormValues = (g: GameRecord): Record<string, unknown> => ({
  gamemode: g.gamemode || "default",
  mangohud: g.mangohud || "default",
  gamescope: g.gamescope || "default",
  gamescope_resolution: g.gamescope_resolution || "",
  gamescope_scaler: g.gamescope_scaler || "",
  gamescope_filter: g.gamescope_filter || "",
  gamescope_args: g.gamescope_args || "",
  html_player: normalizeHtmlPlayer(g.html_player),
  sandbox_enabled: !!g.sandbox_enabled,
  block_network: !!g.block_network,
  title: g.title || "",
  exe_path: g.exe_path || "",
  f95_url: g.f95_url || "",
  lc_url: g.lc_url || "",
  links: [...(g.links || [])],
  version: g.version || "",
  developer: g.developer || "",
  overview: g.overview || "",
  original_title: g.original_title || "",
  aliases: (g.aliases || []).join("\n"),
  language: g.language || "",
  external_links: (g.external_links || []).join("\n"),
  finished_version: g.finished_version || "",
  command_line_args: g.command_line_args || "",
  cover_image: g.cover_image_path || g.cover_image || "",
  engine: normalizeEngine(g.engine),
  run_japanese_locale: !!g.run_japanese_locale,
  run_wayland: !!g.run_wayland,
  display_server: normalizeGameDisplayServer(g.display_server),
  auto_inject_ce: !!g.auto_inject_ce,
  use_custom_prefix: !!g.custom_prefix,
  custom_prefix: g.custom_prefix || "",
  proton_version: g.proton_version || "",
  launch_mode: normalizeLaunchMode(g.launch_mode),
  easyrpg_mode: normalizeEasyrpgMode(g.easyrpg_mode),
  collections: [...(g.collections || [])],
  progress: g.progress || "",
  note_links: (g.note_links || []).map(link => ({ ...link })),
});

const formSetters: Record<string, (value: unknown) => void> = {
  gamemode: (v) => { gamemode.value = v as typeof gamemode.value; },
  mangohud: (v) => { mangohud.value = v as typeof mangohud.value; },
  gamescope: (v) => { gamescope.value = v as typeof gamescope.value; },
  gamescope_resolution: (v) => { gamescopeResolution.value = String(v); },
  gamescope_scaler: (v) => { gamescopeScaler.value = v as typeof gamescopeScaler.value; },
  gamescope_filter: (v) => { gamescopeFilter.value = v as typeof gamescopeFilter.value; },
  gamescope_args: (v) => { gamescopeArgs.value = String(v); },
  html_player: (v) => { htmlPlayer.value = normalizeHtmlPlayer(v); },
  sandbox_enabled: (v) => { sandboxEnabled.value = !!v; },
  block_network: (v) => { blockNetwork.value = !!v; },
  title: (v) => { title.value = String(v); },
  exe_path: (v) => { exePath.value = String(v); },
  f95_url: (v) => { f95Url.value = String(v); },
  lc_url: (v) => { lcUrl.value = String(v); },
  links: (v) => { siteLinks.value = v as (StoreLink | string)[]; newSitePage.value = ""; },
  version: (v) => { version.value = String(v); },
  developer: (v) => { developer.value = String(v); },
  overview: (v) => { overview.value = String(v); },
  original_title: (v) => { originalTitle.value = String(v); },
  aliases: (v) => { aliasesText.value = String(v); },
  language: (v) => { language.value = String(v); },
  external_links: (v) => { linksText.value = String(v); },
  finished_version: (v) => { finishedVersion.value = String(v); },
  command_line_args: (v) => { commandLineArgs.value = String(v); },
  cover_image: (v) => { coverImage.value = String(v); },
  engine: (v) => { engine.value = v as EngineOption; },
  run_japanese_locale: (v) => { runJapaneseLocale.value = !!v; },
  run_wayland: (v) => { runWayland.value = !!v; },
  display_server: (v) => { displayServer.value = normalizeGameDisplayServer(v); },
  auto_inject_ce: (v) => { autoInjectCe.value = !!v; },
  use_custom_prefix: (v) => { useCustomPrefix.value = !!v; },
  custom_prefix: (v) => { customPrefix.value = String(v); },
  proton_version: (v) => { protonVersion.value = String(v); },
  launch_mode: (v) => { launchMode.value = v as LaunchMode; },
  easyrpg_mode: (v) => { easyrpgMode.value = normalizeEasyrpgMode(v); },
  collections: (v) => { collectionMembership.value = [...(v as string[])]; },
  progress: (v) => { notes.value = String(v); },
  note_links: (v) => { noteLinks.value = (v as NoteLink[]).map(link => ({ ...link })); },
};

const gameQuickValues = (g: GameRecord): Record<string, unknown> => ({
  play_status: normalizePlayStatus(g.play_status, g.status),
  is_favorite: g.is_favorite ? 1 : 0,
  tags: parseGameTags(g.tags).join(", "),
  rating_graphics: g.rating_graphics || 0,
  rating_story: g.rating_story || 0,
  rating_fappability: g.rating_fappability || 0,
  rating_gameplay: g.rating_gameplay || 0,
});

const quickSetters: Record<string, (value: unknown) => void> = {
  play_status: (v) => { playStatus.value = v as PlayStatus; },
  is_favorite: (v) => { isFavorite.value = !!v; },
  tags: (v) => { tags.value = parseGameTags(String(v)); },
  rating_graphics: (v) => { ratingGraphics.value = Number(v) || 0; },
  rating_story: (v) => { ratingStory.value = Number(v) || 0; },
  rating_fappability: (v) => { ratingFappability.value = Number(v) || 0; },
  rating_gameplay: (v) => { ratingGameplay.value = Number(v) || 0; },
};

// The game changed behind the open modal (an update install rewrote its
// version and executable, or a metadata fetch filled it in). Take the new
// value for every field the user has not touched, so Play and Save don't use
// stale values; fields with unsaved edits keep them.
const refreshUntouchedFields = (g: GameRecord) => {
  const merge = (
    current: Record<string, unknown>,
    baseline: Record<string, unknown>,
    incoming: Record<string, unknown>,
    setters: Record<string, (value: unknown) => void>,
  ) => {
    for (const [key, value] of Object.entries(incoming)) {
      const saved = JSON.stringify(baseline[key]);
      if (JSON.stringify(current[key]) !== saved || JSON.stringify(value) === saved) continue;
      setters[key]?.(value);
      baseline[key] = value;
    }
  };
  let baseline: Record<string, unknown>;
  try {
    baseline = JSON.parse(savedSnapshot.value || "{}") as Record<string, unknown>;
  } catch {
    return;
  }
  merge(JSON.parse(formSnapshot()) as Record<string, unknown>, baseline, gameFormValues(g), formSetters);
  savedSnapshot.value = JSON.stringify(baseline);
  const quickBaseline = { ...savedQuickFields.value };
  merge(quickFields(), quickBaseline, gameQuickValues(g), quickSetters);
  savedQuickFields.value = quickBaseline;
};

watch(
  () => [isOpen.value, props.game] as const,
  ([isOpen, g]) => {
    if (isOpen && g && typeof g.id === "number") {
      localCoverUrl.value = g.cover_local_url || "";
      localCoverName.value = g.cover_local || "";
      cachedCover.value = { url: g.cover_cache_url || "", source: g.cover_image_path || "" };
      if (g.id !== lastSyncedId.value) {
        lastSyncedId.value = g.id;
        coverError.value = "";
        coverImageFailed.value = false;
        title.value = g.title || "";
        exePath.value = g.exe_path || "";
        defaultLabel.value = g.default_target_label || "";
        editingDefaultLabel.value = false;
        f95Url.value = g.f95_url || "";
        lcUrl.value = g.lc_url || "";
        siteLinks.value = [...(g.links || [])];
        newSitePage.value = "";
        siteLinkError.value = "";
        version.value = g.version || "";
        developer.value = g.developer || "";
        overview.value = g.overview || "";
        originalTitle.value = g.original_title || "";
        aliasesText.value = (g.aliases || []).join("\n");
        language.value = g.language || "";
        linksText.value = (g.external_links || []).join("\n");
        finishedVersion.value = g.finished_version || "";
        commandLineArgs.value = g.command_line_args || "";
        coverImage.value = g.cover_image_path || g.cover_image || "";
        playStatus.value = normalizePlayStatus(g.play_status, g.status);
        isFavorite.value = !!g.is_favorite;
        engine.value = normalizeEngine(g.engine);
        runJapaneseLocale.value = g.run_japanese_locale ? true : false;
        runWayland.value = g.run_wayland ? true : false;
        displayServer.value = normalizeGameDisplayServer(g.display_server);
        autoInjectCe.value = g.auto_inject_ce ? true : false;
        gamemode.value = g.gamemode || "default";
        mangohud.value = g.mangohud || "default";
        gamescope.value = g.gamescope || "default";
        gamescopeResolution.value = g.gamescope_resolution || "";
        gamescopeScaler.value = g.gamescope_scaler || "";
        gamescopeFilter.value = g.gamescope_filter || "";
        gamescopeArgs.value = g.gamescope_args || "";
        htmlPlayer.value = normalizeHtmlPlayer(g.html_player);
        sandboxEnabled.value = !!g.sandbox_enabled;
        blockNetwork.value = !!g.block_network;
        sandboxStatus.value = null;
        void api.getSandboxStatus().then(status => { sandboxStatus.value = status; }).catch(console.error);
        customPrefix.value = g.custom_prefix || "";
        protonVersion.value = g.proton_version || "";
        launchMode.value = normalizeLaunchMode(g.launch_mode);
        easyrpgMode.value = normalizeEasyrpgMode(g.easyrpg_mode);
        useCustomPrefix.value = !!g.custom_prefix;
        activeTab.value = props.initialTab ?? "Overview";
        notes.value = g.progress || "";
        noteLinks.value = (g.note_links || []).map(link => ({ ...link }));
        newNoteLinkUrl.value = "";
        newNoteLinkLabel.value = "";
        noteLinkError.value = "";
        notesEditing.value = false;
        newTag.value = "";
        collectionMembership.value = [...(g.collections || [])];
        newCollectionName.value = "";
        collectionError.value = "";
        resetLaunchTargetForms();
        if (typeof g.tags === "string" && g.tags) {
          tags.value = g.tags
            .split(",")
            .map((t) => t.trim())
            .filter(Boolean);
        } else if (Array.isArray(g.tags)) {
          tags.value = g.tags
            .map((tag) => String(tag).trim())
            .filter(Boolean);
        } else {
          tags.value = [];
        }
        syncReadonlyMetadata(g);
        syncLaunchTargets(g);

        ratingGraphics.value = g.rating_graphics || 0;
        ratingStory.value = g.rating_story || 0;
        ratingFappability.value = g.rating_fappability || 0;
        ratingGameplay.value = g.rating_gameplay || 0;
        attachments.value = [];
        attachmentsRequestId++;
        loadingAttachments.value = false;
        attachingFile.value = false;
        removingAttachment.value = null;
        savedSnapshot.value = formSnapshot();
        savedQuickFields.value = quickFields();
        lightboxIndex.value = null;
        failedScreenshots.value = new Set();
      } else if (savedSnapshot.value) {
        refreshUntouchedFields(g);
      }
    } else if (!isOpen) {
      lastSyncedId.value = null;
      lightboxIndex.value = null;
    }
  },
  { immediate: true },
);

watch(
  () => isOpen.value,
  async (open) => {
    if (open) {
      availableRunners.value = [];
      runnersLoaded.value = false;
      loadingRunners.value = false;
      rpgmakerLinuxRunnerLoaded.value = false;
      rpgmakerLinuxRunnerError.value = "";
      toolEngine.value = "";
      void api
        .getCollections()
        .then((collections) => {
          collectionOptions.value = collections;
        })
        .catch(console.error);
      // Start every read that doesn't depend on the platform at once. The
      // capability check only decides which controls are shown and gates the
      // RPGMaker runner status; it must not delay the Cheat Engine check.
      const loaders = [
        loadExecutableModifiedTime(),
        loadLaunchTargets(),
        loadGameExtras(),
        loadCheatEngineStatus(),
      ];
      void Promise.all(loaders);
      const capabilities = await loadPlatformCapabilities();
      platformCapabilities.value = capabilities;
      localeEmulatorStatus.value = null;
      if (capabilities.platform === "windows") {
        void api.getLocaleEmulatorStatus().then(status => { localeEmulatorStatus.value = status; }).catch(console.error);
      }
      // The HTML player default applies on every platform; GameMode/MangoHud only on Linux.
      void api.getSettings().then(value => {
        htmlBuiltinDefault.value = value.html_builtin_player !== false;
        globalDisplayServer.value = normalizeDisplayServer(value.game_display_server);
        lcEnabled.value = !!value.lc_enabled;
        catalogEnabled.value = !!value.catalog_enabled;
        lcPlus.value = !!value.lc_plus;
        performanceDefaults.value = { gamemode: !!value.gamemode_enabled, mangohud: !!value.mangohud_enabled, gamescope: !!value.gamescope_enabled };
      }).catch(console.error);
      if (capabilities.platform === "linux") {
        void api.getPerformanceTools().then(value => { performanceTools.value = value; }).catch(console.error);
      }
      if (capabilities.rpgmaker_linux) {
        void loadRpgmakerLinuxRunnerStatus();
      } else {
        syncRpgmakerLinuxRunnerStatus({
          available: false,
          path: "",
          source: "",
          configured_path: "",
          error: "RPGMaker Linux is unavailable on this platform.",
        });
      }
    } else {
      executableModifiedRequestId.value++;
      engineMenuOpen.value = false;
      newTag.value = "";
      activeTab.value = "Overview";
      notesEditing.value = false;
      executableModifiedAt.value = null;
      executableModifiedKnown.value = false;
      loadingExecutableModifiedAt.value = false;
      loadingLaunchTargets.value = false;
      launchTargets.value = [];
      attachments.value = [];
      attachmentsRequestId++;
      loadingAttachments.value = false;
      attachingFile.value = false;
      removingAttachment.value = null;
      collectionRequestId++;
      actionsOpen.value = false;
      collectionsOpen.value = false;
      collectionOptions.value = [];
      newCollectionName.value = "";
      collectionError.value = "";
      resetLaunchTargetForms();
    }
  },
);

watch(
  () => props.game?.launch_targets,
  () => {
    if (isOpen.value) {
      syncLaunchTargets(props.game);
    }
  },
  { deep: true },
);

watch(
  () => [props.game?.id, props.game?.latest_version, props.game?.rating, props.game?.rating_count, props.game?.skipped_version] as const,
  ([gameId]) => {
    if (props.game && typeof gameId === "number" && gameId === lastSyncedId.value) {
      syncReadonlyMetadata(props.game);
    }
  },
  { immediate: true },
);

watch(
  () => [activeTab.value, props.game?.id] as const,
  ([tab, gameId]) => {
    if (isOpen.value && tab === "Notes" && typeof gameId === "number") {
      void loadAttachments();
    }
  },
  { immediate: true },
);

// Keep the modal open cheap: the runner list is fetched the first time the
// user needs it, not for every game detail open.
const loadAvailableRunners = async () => {
  if (
    !platformCapabilities.value.wine_proton ||
    runnersLoaded.value ||
    loadingRunners.value
  ) {
    return;
  }
  loadingRunners.value = true;
  try {
    const res = await api.getAvailableRunners();
    if (res && res.success === false) {
      console.error("Failed to get runners:", res.error);
    } else if (res?.success) {
      availableRunners.value = res.runners || [];
      runnersLoaded.value = true;
    }
  } catch (e) {
    console.error("Failed to get runners", e);
  } finally {
    loadingRunners.value = false;
  }
};

// Only an actual user toggle loads the list; seeding a stored value does not.
const onCustomPrefixToggle = () => {
  if (useCustomPrefix.value) void loadAvailableRunners();
};

const selectEngine = (value: EngineOption) => {
  engine.value = value;
  engineMenuOpen.value = false;
};

const handleOutsideClick = (event: MouseEvent) => {
  const target = event.target;
  if (!(target instanceof Node)) return;
  if (actionsOpen.value && !actionsContainer.value?.contains(target)) closePopover("actions");
  if (collectionsOpen.value && !collectionsContainer.value?.contains(target)) closePopover("collections");
  if (engineMenuOpen.value && !engineDropdownRef.value?.contains(target)) {
    engineMenuOpen.value = false;
  }
};

onMounted(() => {
  onWebviewReady(() => { void loadTagColors().catch(console.error); });
});
useEventListener(document, "mousedown", handleOutsideClick);
useEventListener(window, "wlib-playtime-tick", handleJournalTick);

onBeforeUnmount(() => {
  journalRequestId++;
  webPlayerExportsRequestId++;
  autoLaunchRuntimeRequestId++;
  if (autoLaunchRuntimeTimer) {
    clearTimeout(autoLaunchRuntimeTimer);
    autoLaunchRuntimeTimer = null;
  }
});

const scheduleAutoLaunchRuntimeCheck = (immediate = false) => {
  if (autoLaunchRuntimeTimer) {
    clearTimeout(autoLaunchRuntimeTimer);
    autoLaunchRuntimeTimer = null;
  }
  autoLaunchRuntimeRequestId++;
  // Windows asks too: the answer says if the game is RPG Maker 2000/2003.
  if (!isOpen.value || launchMode.value !== "auto") {
    autoLaunchRuntime.value = null;
    return;
  }
  const requestId = autoLaunchRuntimeRequestId;
  const targetExe = exePath.value;
  const injectCe = autoInjectCe.value;
  const prefix = useCustomPrefix.value ? customPrefix.value : "";
  const proton = protonVersion.value;
  const isSandboxed = sandboxEnabled.value;
  const easyrpgChoice = easyrpgMode.value;

  const run = async () => {
    autoLaunchRuntimeTimer = null;
    try {
      const result = await api.getAutoLaunchRuntime(
        targetExe,
        injectCe,
        prefix,
        proton,
        isSandboxed,
        easyrpgChoice,
      );
      if (requestId === autoLaunchRuntimeRequestId && isOpen.value) {
        autoLaunchRuntime.value = result;
        if (result.engine === "rm2k" && !easyrpgStatus.value) {
          void api.getEasyrpgStatus().then((status) => { easyrpgStatus.value = status; }).catch(() => {});
        }
      }
    } catch (e) {
      console.error("Failed to resolve auto launch runtime", e);
      if (requestId === autoLaunchRuntimeRequestId) {
        autoLaunchRuntime.value = null;
      }
    }
  };

  if (immediate) {
    void run();
  } else {
    autoLaunchRuntimeTimer = setTimeout(() => {
      void run();
    }, 150);
  }
};

watch(
  [isOpen, () => platformCapabilities.value.rpgmaker_linux, launchMode, rpgmakerLinuxRunnerAvailable],
  () => {
    scheduleAutoLaunchRuntimeCheck(true);
  },
);

watch(
  [exePath, autoInjectCe, useCustomPrefix, customPrefix, protonVersion, sandboxEnabled, easyrpgMode],
  () => {
    scheduleAutoLaunchRuntimeCheck(false);
  },
);

const openSandboxFolder = async () => {
  if (!props.game) return;
  const result = await api.openGameSandboxFolder(props.game.id);
  if (!result.success) notifyError(result.error || "Could not open sandbox folder.");
};

const openWebPlayerExportsFolder = async () => {
  if (!props.game) return;
  try {
    const result = await api.openWebPlayerExportsFolder(props.game.id);
    if (!result.success) notifyError(result.error || "Could not open exports folder.");
  } catch {
    notifyError("Could not open exports folder.");
  }
};

const close = () => {
  engineMenuOpen.value = false;
  clearTimeout(quickSavedTimer);
  quickSaved.value = null;
  newTag.value = "";
  activeTab.value = "Overview";
  notesEditing.value = false;
  attachments.value = [];
  attachmentsRequestId++;
  loadingAttachments.value = false;
  attachingFile.value = false;
  removingAttachment.value = null;
  // Closed on purpose: a navigation right after must not ask again.
  removeLeaveGuard?.();
  removeLeaveGuard = null;
  isOpen.value = false;
};

// True when nothing waits for Save changes, or the user chose to discard it.
const confirmDiscard = async (): Promise<boolean> =>
  !hasUnsavedChanges.value ||
  (await confirmAction({ title: "Discard changes", message: "Discard unsaved changes to this game?", confirmLabel: "Discard", danger: true }));

// "In this series": opening another game replaces this form.
const openSeriesGame = async (gameId: number) => {
  if (!(await confirmDiscard())) return;
  emit("open-game", gameId);
};

// Every close that the user starts (X, backdrop, Esc, controller Back, the
// More actions menu, another game): don't drop unsaved form edits silently.
const requestClose = async (): Promise<boolean> => {
  if (saving.value || deleting.value) return false;
  if (!(await confirmDiscard())) return false;
  close();
  return true;
};

// The library calls this before switching the open modal to another game.
/** Show a tab from outside (the "Review mods" toast, "Add as mod"). */
const showTab = (tab: DetailTab, seed: ModSeed | null = null) => {
  if (!detailTabs.value.includes(tab)) return;
  if (tab === "Mods") modSeed.value = seed;
  selectTab(tab);
};
defineExpose({ requestClose, showTab });

// Navigation away from the library (a toast button, an extension request)
// would unmount this modal with its edits; ask first, as closing does.
let removeLeaveGuard: (() => void) | null = null;
watch(
  () => isOpen.value,
  (open) => {
    removeLeaveGuard?.();
    removeLeaveGuard = open
      ? addLeaveGuard(confirmDiscard)
      : null;
  },
  { immediate: true },
);
onBeforeUnmount(() => { removeLeaveGuard?.(); removeLeaveGuard = null; });

// Links that leave the modal for Settings must pass the same discard prompt.
const closeAndNavigate = async (hash: string) => {
  if (!(await requestClose())) return;
  void sandboxRouter.push(hash);
};
// This game's in-app download, as a status that opens the Downloads page.
const downloadJob = computed(() => (props.game ? updateDownloads.jobFor(props.game.id) : undefined));
const downloadStatusText = computed(() => gameDownloadStatus(downloadJob.value));

const modalRef = useTemplateRef<HTMLElement>("modalRef");
useControllerActions(modalRef, {
  back: () => { if (actionsOpen.value) { closePopover("actions"); return true; } if (collectionsOpen.value) { closePopover("collections"); return true; } return false; },
  play: () => launchGame(),
  prevTab: () => cycleControllerTab(-1),
  nextTab: () => cycleControllerTab(1),
  hints: [{ button: "A", label: "Select" }, { button: "B", label: "Back" }, { button: "X", label: "Play" }, { button: "LB/RB", label: "Tabs" }],
});
function cycleControllerTab(step: number) {
  const tabs = detailTabs.value;
  const index = (tabs.indexOf(activeTab.value) + step + tabs.length) % tabs.length;
  const tab = tabs[index];
  if (!tab) return;
  selectTab(tab);
  void nextTick(() => modalRef.value?.querySelector<HTMLButtonElement>(`#game-detail-tab-${tab}`)?.focus());
}
const tagColorPicker = ref<{ tag: string; anchor: HTMLElement } | null>(null);
function openTagColorPicker(event: MouseEvent | KeyboardEvent, tag: string) {
  event.preventDefault();
  const target = event.currentTarget as HTMLElement;
  tagColorPicker.value = { tag, anchor: target.querySelector<HTMLButtonElement>(".tag-name-button") || target };
}
// A record without a library id has no Saves tab: show Overview instead of an empty panel.
watch(detailTabs, (tabs) => {
  if (!tabs.includes(activeTab.value)) activeTab.value = "Overview";
});

const selectTab = (tab: DetailTab) => {
  activeTab.value = tab;
  engineMenuOpen.value = false;
  modalRef.value?.querySelector(".modal-scroll-body")?.scrollTo(0, 0);
};

const onTabKeydown = (event: KeyboardEvent, index: number) => {
  const nextIndex = rovingIndex(event.key, index, detailTabs.value.length);
  if (nextIndex === null) return;
  event.preventDefault();
  selectTab(detailTabs.value[nextIndex]!);
  (event.currentTarget as HTMLElement).parentElement?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[nextIndex]?.focus();
};
useModalKeyboard(
  modalRef,
  () => isOpen.value && !!props.game,
  () => {
    if (engineMenuOpen.value) engineMenuOpen.value = false;
    else requestClose();
  },
);

const saveQuickFields = async (
  fields: Record<string, unknown>,
): Promise<UpdateGameResponse | undefined> => {
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  try {
    const res = await api.updateGame(gameId, fields);
    if (res && res.success === false) {
      notifyError("Failed to save: " + (res.error || "Unknown error"));
      return res;
    }
    if (isCurrentGame(gameId)) {
      // The edit mark is not a form field; keeping it out of the baseline
      // stops it from reading as an unsaved change.
      const { tags_user_edited: _mark, ...baselineFields } = fields;
      Object.assign(savedQuickFields.value, baselineFields);
    }
    return res;
  } catch (e) {
    console.error("Failed to save game", e);
    notifyError("Error saving: " + String(e));
  }
};

// A backend-filled finished version (move to Completed) must show up at once
// without marking the form dirty or discarding other fields' dirty state.
const applyAutoFilledFinishedVersion = (value: string) => {
  finishedVersion.value = value;
  try {
    const baseline = JSON.parse(savedSnapshot.value || "{}") as Record<
      string,
      unknown
    >;
    baseline.finished_version = value;
    savedSnapshot.value = JSON.stringify(baseline);
  } catch {
    savedSnapshot.value = formSnapshot();
  }
};

const setPlayStatus = (value: PlayStatus) => {
  if (playStatus.value === value) return;
  playStatus.value = value;
  const gameId = props.game?.id;
  void saveQuickFields({ play_status: value }).then((res) => {
    if (
      typeof res?.finished_version === "string" &&
      typeof gameId === "number" &&
      isCurrentGame(gameId)
    ) {
      applyAutoFilledFinishedVersion(res.finished_version);
    }
  });
};

// Header play status menu: canonical statuses, then custom ones, each with its icon.
const currentStatusOption = computed(() => getPlayStatusMeta(playStatus.value));
const statusMenuItems = computed<MenuButtonItem[]>(() => statuses.value.map(s => ({
  id: s.value,
  label: s.label,
  icon: s.icon,
  iconClass: `ui-status-inline ${s.toneClass}`,
  checked: playStatus.value === s.value,
})));

const canDownloadUpdate = computed(() => !!props.game && downloadSites(props.game, {
  lc_plus: lcPlus.value,
  sites_off: sitesOff.value,
}).length > 0);
const hasUnfinishedDownload = computed(() => !!downloadJob.value && isUnfinished(downloadJob.value));
// "Get mod from thread" on the Mods tab: the build picker lists only mods and extras.
const getModFromThread = () => {
  if (props.game && canDownloadUpdate.value) updateDownloads.open(props.game, null, "", "mod");
};
const downloadUpdateDisabled = computed(() => !!props.isRunning || hasUnfinishedDownload.value);
const setupMenuItems: MenuButtonItem[] = [
  { id: "install", label: "Install from archive", icon: IconDownload },
  { id: "exe", label: "Choose executable" },
];
const chooseSetupMenuItem = (id: string) => {
  if (!props.game) return;
  if (id === "install") openInstallArchive({ gameId: props.game.id });
  else if (id === "exe") selectTab("Launch");
};
const updateMenuItems = computed<MenuButtonItem[]>(() => [
  ...(canDownloadUpdate.value ? [{ id: "install", label: "Install update", icon: IconDownload }] : []),
  { id: "skip", label: `Skip version ${latestVersion.value}`, disabled: savingSkip.value },
]);
const runUpdateMain = () => {
  if (!props.game) return;
  if (canDownloadUpdate.value) updateDownloads.open(props.game);
  else openInstallArchive({ gameId: props.game.id });
};
const chooseUpdateMenuItem = (id: string) => {
  if (!props.game) return;
  if (id === "install") openInstallArchive({ gameId: props.game.id });
  else if (id === "skip") void toggleSkippedVersion();
};

const toggleFavorite = () => {
  isFavorite.value = !isFavorite.value;
  void saveQuickFields({ is_favorite: isFavorite.value ? 1 : 0 });
};

const setRating = (category: (typeof ratingCategories)[number], star: number) => {
  category.rating.value = star;
  const gameId = props.game?.id;
  void saveQuickFields({ [category.field]: star }).then((res) => showQuickSaved("ratings", gameId, res));
};

// Each category is a radio group: screen readers hear the current value,
// and arrow keys, Home and End change it (no wrap past 1 or 5 stars).
const ratingGroupLabel = (category: (typeof ratingCategories)[number]) =>
  `${category.label} rating, ${category.rating.value ? `${category.rating.value} of 5` : "not rated"}`;
const onRatingKeydown = (event: KeyboardEvent, category: (typeof ratingCategories)[number]) => {
  const current = category.rating.value;
  const steps: Record<string, number> = { ArrowRight: current + 1, ArrowUp: current + 1, ArrowLeft: current - 1, ArrowDown: current - 1, Home: 1, End: 5 };
  const next = steps[event.key];
  if (next === undefined) return;
  event.preventDefault();
  const clamped = Math.min(5, Math.max(1, next));
  if (clamped !== category.rating.value) setRating(category, clamped);
  (event.currentTarget as HTMLElement).parentElement?.querySelectorAll<HTMLButtonElement>('[role="radio"]')[clamped - 1]?.focus();
};

const browseExe = async () => {
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  try {
    const p = await api.browseFile(exePath.value || "");
    if (p && isCurrentGame(gameId)) {
      exePath.value = p;
      void loadExecutableModifiedTime();
    }
  } catch (e) {
    console.error("Failed to browse file", e);
    notifyError("Error browsing file: " + String(e));
  }
};

const syncRpgmakerLinuxRunnerStatus = (status: RpgmakerLinuxRunnerStatus | undefined) => {
  rpgmakerLinuxRunnerAvailable.value = !!status?.available;
  rpgmakerLinuxRunnerError.value = status?.error || "";
  rpgmakerLinuxRunnerLoaded.value = true;
};

const loadRpgmakerLinuxRunnerStatus = async () => {
  try {
    const settings = await api.getSettings();
    syncRpgmakerLinuxRunnerStatus(settings?.rpgmaker_linux_runner_status);
  } catch (e) {
    console.error("Failed to load RPGMaker Linux runner status", e);
    rpgmakerLinuxRunnerAvailable.value = false;
    rpgmakerLinuxRunnerError.value = "Failed to check RPGMaker Linux runner status.";
    rpgmakerLinuxRunnerLoaded.value = true;
  }
};

const loadGameExtras = async () => {
  if (!props.game) return;
  const gameId = props.game.id;
  // Settled separately so a failed tool check never drops the custom statuses.
  const [settings, support] = await Promise.allSettled([api.getSettings(), api.getGameToolSupport(gameId)]);
  if (!isCurrentGame(gameId)) return;
  if (settings.status === "fulfilled") customStatuses.value = settings.value.custom_play_statuses || [];
  else console.error("Failed to load game settings", settings.reason);
  if (support.status === "fulfilled") toolEngine.value = support.value.engine ?? "";
  else console.error("Failed to check game tools", support.reason);
};

const loadLaunchTargets = async () => {
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  loadingLaunchTargets.value = true;
  try {
    const targets = await api.getLaunchTargets(gameId);
    if (isCurrentGame(gameId)) {
      launchTargets.value = sortLaunchTargets(targets || []);
    }
  } catch (e) {
    console.error("Failed to load launch targets", e);
    if (isCurrentGame(gameId)) {
      syncLaunchTargets(props.game);
    }
  } finally {
    if (isCurrentGame(gameId)) {
      loadingLaunchTargets.value = false;
    }
  }
};

const browseNewTargetPath = async () => {
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  try {
    const p = await api.browseFile(newTargetPath.value || exePath.value || "");
    if (p && isCurrentGame(gameId)) newTargetPath.value = p;
  } catch (e) {
    console.error("Failed to browse launch target", e);
    notifyError("Error browsing file: " + String(e));
  }
};

const browseEditTargetPath = async () => {
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  try {
    const p = await api.browseFile(editTargetPath.value || exePath.value || "");
    if (p && isCurrentGame(gameId)) editTargetPath.value = p;
  } catch (e) {
    console.error("Failed to browse launch target", e);
    notifyError("Error browsing file: " + String(e));
  }
};

const defaultLabelInput = useTemplateRef<HTMLInputElement>("defaultLabelInput");

const startRenameDefaultTarget = () => {
  defaultLabelDraft.value = defaultLabel.value;
  editingDefaultLabel.value = true;
  void nextTick(() => defaultLabelInput.value?.focus());
};

const cancelRenameDefaultTarget = () => {
  editingDefaultLabel.value = false;
  defaultLabelDraft.value = "";
};

const saveDefaultTargetLabel = async () => {
  if (savingDefaultLabel.value) return;
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  const label = defaultLabelDraft.value.trim();
  savingDefaultLabel.value = true;
  try {
    const res = await api.updateGame(gameId, { default_target_label: label });
    if (res && res.success === false) {
      notifyError("Failed to rename the default target: " + (res.error || "Unknown error"));
      return;
    }
    if (isCurrentGame(gameId)) {
      defaultLabel.value = label;
      cancelRenameDefaultTarget();
    }
    emit("targets-changed");
  } catch (e) {
    console.error("Failed to rename the default target", e);
    notifyError("Error renaming the default target: " + String(e));
  } finally {
    savingDefaultLabel.value = false;
  }
};

const startAddLaunchTarget = () => {
  editingTargetId.value = null;
  editTargetLabel.value = "";
  editTargetPath.value = "";
  showAddLaunchTarget.value = true;
};

const cancelAddLaunchTarget = () => {
  showAddLaunchTarget.value = false;
  newTargetLabel.value = "";
  newTargetPath.value = "";
};

const startEditLaunchTarget = (target: LaunchTarget) => {
  showAddLaunchTarget.value = false;
  editingTargetId.value = target.id;
  editTargetLabel.value = target.label;
  editTargetPath.value = target.exe_path;
};

const cancelEditLaunchTarget = () => {
  editingTargetId.value = null;
  editTargetLabel.value = "";
  editTargetPath.value = "";
};

const addLaunchTarget = async () => {
  if (addingLaunchTarget.value) return;
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  const label = newTargetLabel.value.trim();
  const path = newTargetPath.value.trim();
  if (!label || !path) {
    notifyError("Launch target label and executable path are required.");
    return;
  }

  addingLaunchTarget.value = true;
  try {
    const res = await api.createLaunchTarget(
      gameId,
      label,
      path,
      launchTargets.value.length,
    );
    if (res && res.success === false) {
      notifyError("Failed to add launch target: " + (res.error || "Unknown error"));
      return;
    }
    if (res.target && isCurrentGame(gameId)) {
      launchTargets.value = sortLaunchTargets([...launchTargets.value, res.target]);
      cancelAddLaunchTarget();
    }
    emit("targets-changed");
  } catch (e) {
    console.error("Failed to add launch target", e);
    notifyError("Error adding launch target: " + String(e));
  } finally {
    addingLaunchTarget.value = false;
  }
};

const saveLaunchTarget = async (target: LaunchTarget) => {
  if (savingTargetId.value !== null) return;
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  const label = editTargetLabel.value.trim();
  const path = editTargetPath.value.trim();
  if (!label || !path) {
    notifyError("Launch target label and executable path are required.");
    return;
  }

  savingTargetId.value = target.id;
  try {
    const res = await api.updateLaunchTarget(target.id, {
      label,
      exe_path: path,
      sort_order: target.sort_order,
    });
    if (res && res.success === false) {
      notifyError("Failed to save launch target: " + (res.error || "Unknown error"));
      return;
    }
    if (res.target && isCurrentGame(gameId)) {
      launchTargets.value = sortLaunchTargets(
        launchTargets.value.map((item) => (item.id === res.target?.id ? res.target : item)),
      );
      cancelEditLaunchTarget();
    }
    emit("targets-changed");
  } catch (e) {
    console.error("Failed to save launch target", e);
    notifyError("Error saving launch target: " + String(e));
  } finally {
    savingTargetId.value = null;
  }
};

const deleteLaunchTarget = async (target: LaunchTarget) => {
  if (deletingTargetId.value !== null) return;
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  if (!(await confirmAction({ title: "Remove launch target", message: `Remove launch target "${target.label}"?`, confirmLabel: "Remove", danger: true }))) return;
  deletingTargetId.value = target.id;
  try {
    const res = await api.deleteLaunchTarget(target.id);
    if (res && res.success === false) {
      notifyError("Failed to remove launch target: " + (res.error || "Unknown error"));
      return;
    }
    if (isCurrentGame(gameId)) {
      launchTargets.value = launchTargets.value.filter((item) => item.id !== target.id);
      if (editingTargetId.value === target.id) {
        cancelEditLaunchTarget();
      }
    }
    emit("targets-changed");
  } catch (e) {
    console.error("Failed to remove launch target", e);
    notifyError("Error removing launch target: " + String(e));
  } finally {
    deletingTargetId.value = null;
  }
};

const moveLaunchTarget = async (index: number, direction: -1 | 1) => {
  if (reorderingLaunchTargets.value) return;
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  const nextIndex = index + direction;
  if (nextIndex < 0 || nextIndex >= launchTargets.value.length) return;

  const reordered = [...launchTargets.value];
  const [target] = reordered.splice(index, 1);
  if (!target) return;
  reordered.splice(nextIndex, 0, target);
  launchTargets.value = reordered.map((item, sortOrder) => ({
    ...item,
    sort_order: sortOrder,
  }));

  reorderingLaunchTargets.value = true;
  try {
    const res = await api.reorderLaunchTargets(
      gameId,
      launchTargets.value.map((item) => item.id),
    );
    if (res && res.success === false) {
      notifyError("Failed to reorder launch targets: " + (res.error || "Unknown error"));
      if (isCurrentGame(gameId)) {
        await loadLaunchTargets();
      }
      return;
    }
    if (isCurrentGame(gameId)) {
      launchTargets.value = sortLaunchTargets(res.targets || []);
    }
    emit("targets-changed");
  } catch (e) {
    console.error("Failed to reorder launch targets", e);
    notifyError("Error reordering launch targets: " + String(e));
    if (isCurrentGame(gameId)) {
      await loadLaunchTargets();
    }
  } finally {
    reorderingLaunchTargets.value = false;
  }
};

const browseCustomPrefix = async () => {
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  try {
    const p = await api.browseDirectory(customPrefix.value || "");
    if (p && isCurrentGame(gameId)) {
      customPrefix.value = p;
    }
  } catch (e) {
    console.error("Failed to browse directory", e);
    if (isCurrentGame(gameId)) {
      notifyError("Error browsing directory: " + String(e));
    }
  }
};

const installRtpsToPrefix = async () => {
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  notify("RTP installation has started in the background. It may take several minutes to complete.");
  try {
    const res = await api.installRpgmakerRtp(useCustomPrefix.value ? customPrefix.value : "", protonVersion.value, gameId);
    if (!isCurrentGame(gameId)) return;
    if (res && res.success === false) {
      notifyError("Failed to install RTPs: " + (res.error || "Unknown error"));
    }
  } catch (e) {
    console.error("Failed to install RTPs", e);
    if (isCurrentGame(gameId)) {
      notifyError("Error installing RTPs: " + String(e));
    }
  }
};

// Membership is matched case-insensitively, like everywhere else.
const gameInCollection = (name: string): boolean => {
  const key = name.toLowerCase();
  return collectionMembership.value.some((entry) => entry.toLowerCase() === key);
};

const toggleModalCollection = (name: string) => {
  collectionError.value = "";
  const key = name.toLowerCase();
  collectionMembership.value = gameInCollection(name)
    ? collectionMembership.value.filter((entry) => entry.toLowerCase() !== key)
    : [...collectionMembership.value, name];
};

// Creates the collection now (empty) and selects its chip; the game joins it
// when the modal is saved, like every other membership change here.
const createModalCollection = async () => {
  if (collectionBusy.value) return;
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  const requestId = ++collectionRequestId;
  const name = newCollectionName.value.trim();
  if (!name) {
    collectionError.value = "Enter a collection name.";
    return;
  }
  collectionBusy.value = true;
  try {
    const result = await api.createCollection(name);
    // The collection list is global, so keep it fresh in any open modal.
    if (result.success && result.collections && isOpen.value) {
      collectionOptions.value = result.collections;
    }
    // Closing the modal mid-request is allowed, so the answer can arrive after it
    // was reopened (on this or another game): never touch that form's membership.
    if (requestId !== collectionRequestId || !isCurrentGame(gameId)) return;
    if (!result.success) {
      collectionError.value = result.error || "Could not create the collection.";
      return;
    }
    newCollectionName.value = "";
    collectionError.value = "";
    if (!gameInCollection(name)) collectionMembership.value = [...collectionMembership.value, name];
  } catch (e) {
    console.error("Failed to create collection", e);
    if (requestId === collectionRequestId && isCurrentGame(gameId)) {
      collectionError.value = "Error creating collection: " + String(e);
    }
  } finally {
    collectionBusy.value = false;
  }
};

const save = async () => {
  if (!props.game || typeof props.game.id !== "number" || saving.value) return;
  if (!title.value.trim()) {
    notifyError("Game title is required.");
    return;
  }
  if (lcError.value) return;
  // A typed site link that was not added with "Add link" is saved too.
  addSitePage();
  if (gamescopeResolutionError.value || gamescopeArgsError.value) {
    notifyError(`Gamescope: ${gamescopeResolutionError.value || gamescopeArgsError.value}`);
    return;
  }
  if (gamescopeResolution.value.trim()) gamescopeResolution.value = normalizeResolution(gamescopeResolution.value);
  gamescopeArgs.value = gamescopeArgs.value.trim();
  const gameId = props.game.id;
  // Snapshot before awaiting: the sync watcher replaces these if props.game changes mid-save.
  const previousCollections = [...(props.game.collections || [])];
  const desiredCollections = [...collectionMembership.value];
  // The form can still be edited while the request is in flight; only this
  // snapshot was submitted, so it is the only state that may become the saved baseline.
  const submittedSnapshot = formSnapshot();
  const submittedQuickFields = quickFields();
  let savedEngine: unknown;
  try {
    savedEngine = (JSON.parse(savedSnapshot.value || "{}") as Record<string, unknown>).engine;
  } catch {
    savedEngine = undefined;
  }
  saving.value = true;
  try {
    siteLinkError.value = "";
    const res = await api.updateGame(gameId, {
      title: title.value.trim(),
      exe_path: exePath.value.trim(),
      f95_url: f95Url.value.trim(),
      ...(showLc.value ? { lc_url: normalizeLcThreadUrl(lcUrl.value) } : {}),
      ...(JSON.stringify(siteLinks.value) !== JSON.stringify(props.game.links || [])
        ? { links: siteLinks.value } : {}),
      version: version.value,
      developer: developer.value.trim(),
      overview: overview.value.trim(),
      original_title: originalTitle.value.trim(),
      aliases: parseAliasLines(aliasesText.value, props.game.aliases),
      language: language.value.trim(),
      external_links: parseLinkLines(linksText.value),
      finished_version: finishedVersion.value,
      command_line_args: commandLineArgs.value,
      cover_image_path: coverImage.value,
      ...submittedQuickFields,
      ...userEditedTagFields(),
      progress: notes.value,
      note_links: noteLinks.value.map(link => ({ ...link })),
      ...engineSaveFields(normalizeEngine(engine.value), savedEngine),
      gamemode: gamemode.value,
      mangohud: mangohud.value,
      gamescope: gamescope.value,
      gamescope_resolution: gamescopeResolution.value,
      gamescope_scaler: gamescopeScaler.value,
      gamescope_filter: gamescopeFilter.value,
      gamescope_args: gamescopeArgs.value,
      html_player: htmlPlayer.value,
      sandbox_enabled: sandboxEnabled.value,
      block_network: blockNetwork.value,
      run_japanese_locale: platformCapabilities.value.japanese_locale
        ? runJapaneseLocale.value
        : !!props.game.run_japanese_locale,
      run_wayland: platformCapabilities.value.wayland
        ? runWayland.value
        : !!props.game.run_wayland,
      ...(platformCapabilities.value.wayland ? { display_server: displayServer.value } : {}),
      auto_inject_ce: platformCapabilities.value.cheat_engine_injection
        ? autoInjectCe.value
        : !!props.game.auto_inject_ce,
      ...resolveLaunchRuntimeOverrides({
        wineProtonSupported: platformCapabilities.value.wine_proton,
        // Keep hidden prefix/runner values so switching to a non-Wine mode doesn't erase them;
        // the launcher already ignores them outside Wine/Proton launches.
        usesWineProtonRuntime: true,
        useCustomPrefix: useCustomPrefix.value,
        customPrefix: customPrefix.value,
        protonVersion: protonVersion.value,
        storedCustomPrefix: props.game.custom_prefix || "",
        storedProtonVersion: props.game.proton_version || "",
      }),
      launch_mode: launchMode.value,
      easyrpg_mode: easyrpgMode.value,
      latest_version: latestVersion.value,
    });
    if (res && res.success === false) {
      if (res.error_code === "unknown_site" || res.error_code === "thread_conflict") {
        siteLinkError.value = res.error || "Could not save this site page.";
      } else {
        notifyError("Failed to save game: " + (res.error || "Unknown error"));
      }
    } else {
      const membershipChanged =
        JSON.stringify(previousCollections) !==
        JSON.stringify(desiredCollections);
      if (membershipChanged) {
        const collectionsResult = await api.setGameCollections(
          gameId,
          desiredCollections,
        );
        if (collectionsResult && collectionsResult.success === false) {
          notifyError(
            "Failed to save collections: " +
              (collectionsResult.error || "Unknown error"),
          );
          // The game fields were saved, but the membership was not. Keep the
          // modal open so Save can retry the collections instead of closing
          // with the membership change silently dropped. The parent's updated
          // handler closes the modal, so refresh the library directly instead.
          window.dispatchEvent(new Event("wlib-refresh-library"));
          return;
        }
      }
      const stillCurrent = isCurrentGame(gameId);
      if (stillCurrent) {
        savedSnapshot.value = submittedSnapshot;
        savedQuickFields.value = submittedQuickFields;
      }
      if (stillCurrent && !hasUnsavedChanges.value) {
        emit("updated");
        close();
      } else {
        // Edits made while the request ran were not submitted. Keep the modal
        // open with them marked unsaved instead of closing over them. The
        // parent's updated handler would close it, so refresh the library
        // behind the modal directly.
        window.dispatchEvent(new Event("wlib-refresh-library"));
        if (stillCurrent) notify("Saved. Changes made while saving are still unsaved.", "success");
      }
    }
  } catch (e) {
    console.error("Failed to save game", e);
    notifyError("Error saving game: " + String(e));
  } finally {
    saving.value = false;
  }
};

// Remove, Uninstall and Move close the window, so they ask first about
// unsaved edits, as the close button does.
const deleteGame = async () => {
  if (!props.game || deleting.value) return;
  const game = props.game;
  actionsOpen.value = false;
  if (!(await requestClose())) return;
  emit("remove", game);
};

const fileAction = async (kind: "uninstall" | "move") => {
  if (!props.game || deleting.value) return;
  const game = props.game;
  actionsOpen.value = false;
  if (!(await requestClose())) return;
  if (kind === "uninstall") emit("uninstall", game);
  else emit("move", game);
};

const buildLaunchPayload = (targetPath: string): GameRecord | null => {
  if (props.game) {
    const runtimeOverrides = resolveLaunchRuntimeOverrides({
      wineProtonSupported: platformCapabilities.value.wine_proton,
      usesWineProtonRuntime: !isNativeLaunchMode.value,
      useCustomPrefix: useCustomPrefix.value,
      customPrefix: customPrefix.value,
      protonVersion: protonVersion.value,
      storedCustomPrefix: props.game.custom_prefix || "",
      storedProtonVersion: props.game.proton_version || "",
    });
    return {
      ...props.game,
      title: title.value,
      exe_path: targetPath,
      f95_url: f95Url.value,
      version: version.value,
      command_line_args: commandLineArgs.value,
      cover_image_path: coverImage.value,
      play_status: playStatus.value,
      is_favorite: !!isFavorite.value,
      tags: tags.value.join(", "),
      engine: normalizeEngine(engine.value),
      run_japanese_locale: platformCapabilities.value.japanese_locale
        ? !!runJapaneseLocale.value
        : !!props.game.run_japanese_locale,
      run_wayland: platformCapabilities.value.wayland
        ? !!runWayland.value
        : !!props.game.run_wayland,
      ...(platformCapabilities.value.wayland ? { display_server: displayServer.value } : {}),
      auto_inject_ce: platformCapabilities.value.cheat_engine_injection
        ? !isNativeLaunchMode.value && !!autoInjectCe.value
        : !!props.game.auto_inject_ce,
      custom_prefix: runtimeOverrides.custom_prefix,
      proton_version: runtimeOverrides.proton_version,
      launch_mode: launchMode.value,
    };
  }
  return null;
};

const launchGame = () => {
  if (props.isRunning) return;
  const payload = buildLaunchPayload(exePath.value);
  if (payload) emit("launch", payload);
};

const launchTarget = (target: LaunchTarget) => {
  if (props.isRunning) return;
  const payload = buildLaunchPayload(target.exe_path);
  if (payload) emit("launch", payload);
};

const requestUpdateCheck = () => {
  if (props.game && canCheckUpdates.value) {
    emit("check-updates", props.game.id);
  }
};

const addTag = () => {
  const t = newTag.value.trim();
  newTag.value = "";
  if (t && !tags.value.includes(t)) {
    tags.value.push(t);
    const gameId = props.game?.id;
    void saveQuickFields({ tags: tags.value.join(", "), tags_user_edited: true }).then((res) => showQuickSaved("tags", gameId, res));
  }
};

const removeTag = (tag: string) => {
  tags.value = tags.value.filter((t) => t !== tag);
  const gameId = props.game?.id;
  void saveQuickFields({ tags: tags.value.join(", "), tags_user_edited: true }).then((res) => showQuickSaved("tags", gameId, res));
};

const formatPlaytime = (seconds: number | null | undefined): string => {
  if (!seconds) return "0.0 hrs";
  return (seconds / 3600).toFixed(1) + " hrs";
};

const formatLastPlayed = (dateString: string | null | undefined): string => {
  if (!dateString) return "Never";
  return new Date(dateString).toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
};

const formatTimestamp = (dateString: string | null | undefined): string => {
  if (!dateString) return "Unknown";
  return new Date(dateString).toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
};

const loadCheatEngineStatus = async () => {
  try {
    const ceCheck = await api.isCheatEngineInstalled();
    ceInstalled.value = ceCheck.installed;
  } catch (e) {
    console.error("Failed to check cheat engine status", e);
  }
};

const loadExecutableModifiedTime = async () => {
  const requestId = executableModifiedRequestId.value + 1;
  executableModifiedRequestId.value = requestId;
  executableModifiedAt.value = null;
  executableModifiedKnown.value = false;

  const path = exePath.value.trim();
  if (!path || !isOpen.value) {
    loadingExecutableModifiedAt.value = false;
    executableModifiedKnown.value = !path;
    return;
  }

  loadingExecutableModifiedAt.value = true;
  try {
    const result = await api.getExecutableModifiedTime(path);
    if (executableModifiedRequestId.value !== requestId || !isOpen.value) {
      return;
    }

    executableModifiedKnown.value = true;
    executableModifiedAt.value = result.success ? result.modified_at : null;
  } catch (e) {
    if (executableModifiedRequestId.value !== requestId || !isOpen.value) {
      return;
    }

    executableModifiedKnown.value = true;
    executableModifiedAt.value = null;
    console.error("Failed to load executable modified time", e);
  } finally {
    if (executableModifiedRequestId.value === requestId) {
      loadingExecutableModifiedAt.value = false;
    }
  }
};

const executableModifiedDisplay = computed(() => {
  if (loadingExecutableModifiedAt.value) return "Loading...";
  if (!executableModifiedKnown.value) return "Unknown";
  if (!executableModifiedAt.value) return "Unavailable";
  return formatTimestamp(executableModifiedAt.value);
});

const threadMainPostEditedDisplay = computed(() => {
  const lastEditAt = props.game?.thread_main_post_last_edit_at || null;
  const checkedAt = props.game?.thread_main_post_checked_at || null;

  if (lastEditAt) return formatTimestamp(lastEditAt);
  if (checkedAt) return "Not edited";
  return "Unknown";
});

// The Overview footnote shows only the times that are known.
const overviewTimestamps = computed(() => {
  const parts: string[] = [];
  if (!loadingExecutableModifiedAt.value && executableModifiedKnown.value && executableModifiedAt.value) {
    parts.push(`Exe modified: ${executableModifiedDisplay.value}`);
  }
  if (threadMainPostEditedDisplay.value !== "Unknown") {
    parts.push(`Thread updated: ${threadMainPostEditedDisplay.value}`);
  }
  return parts;
});

const openInBrowser = async (url: string) => {
  if (url) {
    try {
      const res = await api.openInBrowser(url);
      if (res && res.success === false) {
        notifyError("Failed to open browser: " + (res.error || "Unknown error"));
      }
    } catch (e) {
      console.error("Failed to open browser", e);
      notifyError("Error opening browser: " + String(e));
    }
  }
};

const notesHtml = computed(() => {
  const rendered = marked.parse(notes.value || "", { async: false });
  const html = typeof rendered === "string" ? rendered : "";
  return DOMPurify.sanitize(html);
});

const onNotesLinkClick = async (event: MouseEvent) => {
  const target = event.target as HTMLElement | null;
  const anchor = target?.closest?.("a") as HTMLAnchorElement | null;
  if (!anchor) return;
  event.preventDefault();
  const safeUrl = getSafeNotesLinkUrl(anchor.getAttribute("href"));
  if (!safeUrl) return;
  try {
    const res = await api.openInBrowser(safeUrl);
    if (res && res.success === false) {
      notifyError("Failed to open browser: " + (res.error || "Unknown error"));
    }
  } catch (e) {
    console.error("Failed to open notes link", e);
    notifyError("Error opening browser: " + String(e));
  }
};

const addNoteLink = () => {
  const url = noteLinkUrl(newNoteLinkUrl.value);
  if (!url) {
    noteLinkError.value = "Only http and https links can be added (up to 2048 characters).";
    return;
  }
  if (hasNoteLink(noteLinks.value, url)) {
    noteLinkError.value = "This link is already listed.";
    return;
  }
  noteLinks.value.push({ url, label: newNoteLinkLabel.value.trim().slice(0, 200) });
  newNoteLinkUrl.value = "";
  newNoteLinkLabel.value = "";
  noteLinkError.value = "";
};

const openNoteLink = async (url: string) => {
  try {
    const result = await api.openInBrowser(url);
    if (result?.success === false) notifyError("Failed to open browser: " + (result.error || "Unknown error"));
  } catch (error) {
    notifyError("Error opening browser: " + String(error));
  }
};

const formatAttachmentSize = (bytes: number): string => {
  if (!Number.isFinite(bytes) || bytes < 0) return "";
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB"];
  let value = bytes / 1024;
  let unit = units[0]!;
  for (const next of units) {
    unit = next;
    if (value < 1024 || next === "GB") break;
    value /= 1024;
  }
  return `${value >= 100 ? Math.round(value) : value.toFixed(1)} ${unit}`;
};

const loadAttachments = async () => {
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  const requestId = ++attachmentsRequestId;
  loadingAttachments.value = true;
  try {
    const res = await api.listGameAttachments(gameId);
    if (requestId !== attachmentsRequestId || !isCurrentGame(gameId)) return;
    if (res && res.success === false) {
      notifyError("Failed to load attachments: " + (res.error || "Unknown error"));
      attachments.value = [];
    } else {
      attachments.value = res?.attachments || [];
    }
  } catch (e) {
    console.error("Failed to load attachments", e);
    if (requestId === attachmentsRequestId && isCurrentGame(gameId)) {
      attachments.value = [];
    }
  } finally {
    if (requestId === attachmentsRequestId && isCurrentGame(gameId)) {
      loadingAttachments.value = false;
    }
  }
};

const attachFile = async () => {
  if (attachingFile.value || !props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  attachingFile.value = true;
  try {
    const picked = await api.browseAttachmentFile("");
    if (!picked) return;
    if (!isCurrentGame(gameId)) return;
    const res = await api.addGameAttachment(gameId, picked);
    if (!isCurrentGame(gameId)) return;
    if (res && res.success === false) {
      notifyError("Failed to attach file: " + (res.error || "Unknown error"));
      if ((res as { error_code?: string }).error_code === "attachment_missing") {
        await loadAttachments();
      }
      return;
    }
    attachments.value = res?.attachments || res?.attachment
      ? res.attachments || (res.attachment ? [res.attachment] : [])
      : attachments.value;
    await loadAttachments();
  } catch (e) {
    console.error("Failed to attach file", e);
    if (isCurrentGame(gameId)) {
      notifyError("Error attaching file: " + String(e));
    }
  } finally {
    attachingFile.value = false;
  }
};

const openAttachment = async (name: string) => {
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  try {
    const res = await api.openGameAttachment(gameId, name);
    if (!isCurrentGame(gameId)) return;
    if (res && res.success === false) {
      notifyError("Failed to open attachment: " + (res.error || "Unknown error"));
      if ((res as { error_code?: string }).error_code === "attachment_missing") {
        await loadAttachments();
      }
    }
  } catch (e) {
    console.error("Failed to open attachment", e);
    if (isCurrentGame(gameId)) {
      notifyError("Error opening attachment: " + String(e));
    }
  }
};

const removeAttachment = async (name: string) => {
  if (removingAttachment.value !== null || !props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  if (!(await confirmAction({ title: "Remove attachment", message: `Remove ${name}? The attached copy will be deleted.`, confirmLabel: "Remove", danger: true }))) return;
  removingAttachment.value = name;
  try {
    const res = await api.removeGameAttachment(gameId, name);
    if (!isCurrentGame(gameId)) return;
    if (res && res.success === false) {
      notifyError("Failed to remove attachment: " + (res.error || "Unknown error"));
      if ((res as { error_code?: string }).error_code === "attachment_missing") {
        await loadAttachments();
      }
      return;
    }
    attachments.value = res?.attachments || [];
  } catch (e) {
    console.error("Failed to remove attachment", e);
    if (isCurrentGame(gameId)) {
      notifyError("Error removing attachment: " + String(e));
    }
  } finally {
    removingAttachment.value = null;
  }
};
</script>

<template>
  <div
    v-if="isOpen && game"
    class="fixed inset-0 z-50 flex items-center justify-center p-4"
  >
    <!-- No backdrop blur here: it was removed for speed. A darker scrim keeps the page behind as quiet as the blurred scrim of the other dialogs. -->
    <div
      class="absolute inset-0 bg-black/85"
      @click="requestClose"
    ></div>

    <div
      ref="modalRef"
      role="dialog"
      aria-modal="true"
      aria-labelledby="game-detail-title"
      tabindex="-1"
      class="modal-content relative flex h-[min(calc(var(--app-vh)*0.9),52rem)] w-full max-w-[56rem] flex-col overflow-hidden rounded-xl"
    >
      <div class="detail-close absolute z-10">
        <button
          @click="requestClose"
          aria-label="Close"
          title="Close (Esc)"
          class="modal-close-btn transition-colors"
          style="color: var(--text-muted); background: var(--bg-raised); border: 1px solid var(--border)"
        >
          <IconX class="ui-action-icon" />
        </button>
      </div>

      <header class="detail-header px-6 py-5">
        <div class="game-header">
          <button
            v-if="hasCoverImage && hasGallery"
            type="button"
            class="game-cover game-cover-button"
            aria-label="View cover and screenshots"
            @click="openLightboxAt(0)"
          >
            <img :src="displayedCover" :alt="`${title || game.title} cover`" @error="onCoverError" />
          </button>
          <div v-else class="game-cover">
            <img v-if="hasCoverImage" :src="displayedCover" :alt="`${title || game.title} cover`" @error="onCoverError" />
            <CoverPlaceholder v-else :title="game.title" class="h-full w-full" />
          </div>
          <div class="game-info">
            <div class="game-title-row">
              <h2 id="game-detail-title" class="game-title flex-1 min-w-0" :title="title || game.title">{{ title || game.title || 'Untitled game' }}</h2>
              <div class="modal-toolbar-group shrink-0">
                <button
                  type="button"
                  class="modal-toolbar-action favorite-toggle"
                  :class="{ 'favorite-toggle--on': isFavorite }"
                  aria-label="Favorite"
                  :title="isFavorite ? 'Remove from favorites' : 'Mark as favorite'"
                  :aria-pressed="isFavorite"
                  @click="toggleFavorite"
                >
                  <IconHeartFilled class="ui-action-icon" aria-hidden="true" />
                </button>
                <div ref="actionsContainer" class="header-popover-anchor" @keydown="popoverKeydown($event, 'actions')">
                  <button ref="actionsButton" type="button" class="modal-toolbar-action" aria-label="More actions" title="More actions" aria-haspopup="menu" :aria-expanded="actionsOpen" @click="togglePopover('actions')"><IconDots class="ui-action-icon" /></button>
                  <div v-if="actionsOpen" role="menu" aria-label="Game actions" class="header-popover actions-popover">
                    <template v-if="props.game && !isWishlisted(props.game)">
                      <button role="menuitem" class="popover-item" :disabled="deleting || moving" :title="moving ? 'This game is being moved. Wait for the move to finish.' : ''" @click="fileAction('uninstall')">Uninstall...</button>
                      <button role="menuitem" class="popover-item" :disabled="deleting || moving" :title="moving ? 'This game is being moved. Wait for the move to finish.' : ''" @click="fileAction('move')">Move...</button>
                    </template>
                    <button role="menuitem" class="popover-item" :disabled="deleting" @click="deleteGame">Remove from library</button>
                  </div>
                </div>
              </div>
            </div>
            <p v-if="game.developer" class="game-developer">by {{ game.developer }}</p>
            <div class="game-badges">
              <span class="identity-badge" :style="selectedEngineStyle">{{ engine }}</span>
              <span v-if="version" class="identity-badge version-badge">{{ version }}</span>
              <span v-if="game.series" class="identity-badge version-badge series-badge" data-testid="game-series-chip" :title="`Series: ${game.series}`">
                <span class="truncate">{{ game.series }}</span>
                <span v-if="game.series_order" style="color: var(--text-muted)">#{{ game.series_order }}</span>
              </span>
              <span v-if="hasUpdate" class="identity-badge update-badge">
                Update: {{ latestVersion }}
                <span v-if="latestSiteLabel(game)" style="color: var(--text-muted)">{{ latestSiteLabel(game) }}</span>
              </span>
              <span v-for="name in collectionMembership" :key="name" class="collection-chip collection-chip-active">{{ name }}</span>
              <div ref="collectionsContainer" class="header-popover-anchor" @keydown="popoverKeydown($event, 'collections')">
                <button ref="collectionsButton" type="button" class="collection-chip" aria-haspopup="menu" :aria-expanded="collectionsOpen" @click="togglePopover('collections')">+ Collection</button>
                <div v-if="collectionsOpen" role="menu" aria-label="Collections" class="header-popover collection-popover">
                  <p v-if="!collectionOptions.length" class="text-xs" style="color: var(--text-muted)">No collections yet.</p>
                  <button v-for="name in collectionOptions" :key="name" type="button" role="menuitemcheckbox" :aria-checked="gameInCollection(name)" class="popover-item" @click="toggleModalCollection(name)">{{ gameInCollection(name) ? '✓ ' : '' }}{{ name }}</button>
                  <div class="flex gap-2 mt-2">
                    <input v-model="newCollectionName" aria-label="New collection name" type="text" placeholder="New collection" class="modal-input flex-1 min-w-0 !py-1.5 !text-xs" @keydown.enter.prevent="createModalCollection" />
                    <button class="modal-btn" :disabled="collectionBusy" @click="createModalCollection">Add</button>
                  </div>
                  <p v-if="collectionError" role="alert" class="text-xs mt-2" style="color: var(--danger-text)">{{ collectionError }}</p>
                </div>
              </div>
            </div>
            <div class="game-actions">
              <MenuButton
                radio
                class="play-status-menu"
                :class="currentStatusOption.toneClass"
                :items="statusMenuItems"
                menu-label="Play status"
                :button-label="`Play status: ${currentStatusOption.label}`"
                button-title="Play status"
                @select="setPlayStatus"
              >
                <component :is="currentStatusOption.icon" class="ui-status-icon" aria-hidden="true" />
                <span>{{ currentStatusOption.label }}</span>
              </MenuButton>
              <MenuButton
                v-if="isCurrentlyWishlisted && canDownloadUpdate"
                split
                class="update-menu"
                :items="setupMenuItems"
                menu-label="More setup actions"
                button-label="More setup actions"
                :main-disabled="hasUnfinishedDownload"
                @main="runUpdateMain"
                @select="chooseSetupMenuItem"
              >
                <template #main>
                  <IconDownload class="ui-action-icon" aria-hidden="true" />
                  Download game
                </template>
              </MenuButton>
              <MenuButton
                v-else-if="hasUpdate && props.game"
                ref="updateMenu"
                split
                class="update-menu"
                :items="updateMenuItems"
                menu-label="More update actions"
                button-label="More update actions"
                :main-disabled="canDownloadUpdate && downloadUpdateDisabled"
                :main-title="canDownloadUpdate ? undefined : 'Install the new version from a downloaded archive'"
                @main="runUpdateMain"
                @select="chooseUpdateMenuItem"
              >
                <template #main>
                  <IconDownload class="ui-action-icon" aria-hidden="true" />
                  {{ canDownloadUpdate ? "Download update" : "Install update" }}
                </template>
              </MenuButton>
              <template v-else-if="updateSkipped">
                <span class="text-sm" style="color: var(--text-secondary)">Version {{ skippedVersion }} skipped</span>
                <button ref="stopSkippingButton" type="button" @click="toggleSkippedVersion"
                  :disabled="savingSkip" class="modal-toolbar-action ui-action-btn"
                  style="color: var(--text-primary)">
                  Stop skipping {{ skippedVersion }}
                </button>
              </template>
              <button
                v-if="primaryPage"
                @click="openInBrowser(primaryPage.url)"
                class="modal-toolbar-action ui-action-btn"
                style="color: var(--text-primary)"
              >
                <IconExternalLinkFilled class="ui-action-icon" />
                Open {{ primaryPage.label }}
              </button>
              <button
                v-if="primaryPage"
                type="button"
                class="modal-toolbar-action ui-action-btn"
                style="color: var(--text-primary)"
                :title="`Copy ${primaryPage.label} link`"
                :aria-label="`Copy ${primaryPage.label} link`"
                @click="copyLink(primaryPage.url)"
              >
                <IconCopy class="ui-action-icon" aria-hidden="true" />
              </button>
              <template v-for="page in otherThreadPages" :key="page.site">
                <button type="button" @click="openInBrowser(page.url)" class="modal-toolbar-action ui-action-btn">
                  <IconExternalLinkFilled class="ui-action-icon" />
                  Open {{ page.label }}
                </button>
                <button type="button" class="modal-toolbar-action ui-action-btn"
                  :title="`Copy ${page.label} link`" :aria-label="`Copy ${page.label} link`" @click="copyLink(page.url)">
                  <IconCopy class="ui-action-icon" aria-hidden="true" />
                </button>
              </template>
              <button
                v-if="canCheckUpdates"
                @click="requestUpdateCheck"
                :disabled="updateCheckState.running"
                class="modal-toolbar-action ui-action-btn"
                style="color: var(--text-primary)"
              >
                <IconRefresh class="ui-action-icon" :class="updateCheckState.running ? 'animate-spin' : ''" />
                {{ updateCheckState.running ? "Checking..." : "Check updates" }}
              </button>
              <button v-if="downloadStatusText" type="button" @click="closeAndNavigate('/downloads')"
                class="modal-toolbar-action ui-action-btn" style="color: var(--brand)"
                :title="`${downloadStatusText}. Open Downloads`" data-testid="game-download-status">
                {{ downloadStatusText }}
              </button>
              <button
                v-if="isCurrentlyWishlisted && props.game && !canDownloadUpdate"
                @click="openInstallArchive({ gameId: props.game.id })"
                class="modal-toolbar-action ui-action-btn"
                style="color: var(--text-primary)"
                title="Install this wishlisted game from a downloaded archive"
              >
                <IconDownload class="ui-action-icon" />
                Install from archive
              </button>
            </div>
          </div>
        </div>
      </header>

      <div class="detail-tabs px-6" role="tablist" aria-label="Game details">
        <button
          v-for="(tab, index) in detailTabs"
          :key="tab"
          :id="`game-detail-tab-${tab}`"
          role="tab"
          :aria-selected="activeTab === tab"
          :aria-controls="`game-detail-panel-${tab}`"
          :tabindex="activeTab === tab ? 0 : -1"
          :aria-describedby="tabHasUnsaved(tab) ? 'game-detail-tab-unsaved' : undefined"
          class="detail-tab"
          @click="selectTab(tab)"
          @keydown="onTabKeydown($event, index)"
        >{{ tabLabel(tab) }}<span v-if="tabHasUnsaved(tab)" class="detail-tab-dot" aria-hidden="true"></span><span v-if="tab === 'Mods' && modsBadge" class="detail-tab-dot detail-tab-dot--mods" data-mods-badge aria-label="Mods were turned off by an update"></span></button>
        <span id="game-detail-tab-unsaved" class="sr-only">Unsaved changes</span>
      </div>

      <div class="modal-scroll-body min-h-0 overflow-y-auto p-6 flex-1">
        <section v-show="activeTab === 'Overview'" id="game-detail-panel-Overview" role="tabpanel" aria-labelledby="game-detail-tab-Overview" tabindex="0" class="space-y-6">
          <div class="grid grid-cols-2 gap-3 sm:grid-cols-3">
            <div
              v-for="(item, index) in summaryItems"
              :key="item.label"
              class="summary-card"
              :class="{ 'col-span-2 sm:col-span-1': index === summaryItems.length - 1 && summaryItems.length % 2 === 1 }"
            >
              <p class="summary-label">{{ item.label }}</p>
              <p class="summary-value" :style="item.accent">
                <IconStarFilled
                  v-if="item.showStar"
                  class="summary-star"
                />
                {{ item.value }}
              </p>
              <p v-if="item.subtext" class="summary-subtext">{{ item.subtext }}</p>
            </div>
          </div>

          <GameSeriesList v-if="game.series" :game="game" :games="libraryGames" @open="openSeriesGame" />

          <div v-if="showSourcesSection" class="space-y-3" data-testid="game-sources-section">
            <h3 class="modal-label">Sources</h3>
            <div v-if="sourceRows.length" class="sources-list">
              <div
                v-for="source in sourceRows"
                :key="`${source.site}:${source.externalId}`"
                class="source-row"
              >
                <div class="source-row-main">
                  <span class="source-site-badge" :data-site="source.site">{{ source.displayName }}</span>
                  <button
                    type="button"
                    class="source-link-btn"
                    :title="source.url"
                    @click="api.openInBrowser(source.url)"
                  >
                    <span class="truncate">{{ source.externalId }}</span>
                    <IconExternalLinkFilled class="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  </button>
                  <span v-if="source.rating" class="source-rating">
                    <IconStarFilled class="h-3 w-3 shrink-0" aria-hidden="true" />
                    {{ source.rating }}
                  </span>
                  <span v-if="source.statusLabel" class="source-catalog-badge">{{ source.statusLabel }}</span>
                  <span v-if="source.fromCatalog" class="source-catalog-badge">From catalog</span>
                </div>
                <div class="source-row-actions">
                  <span v-if="source.siteOff" class="source-catalog-badge">Turned off in Settings</span>
                  <span v-else-if="source.turnedOff" class="source-catalog-badge">Turned off</span>
                  <span v-else-if="source.primary" class="source-primary-badge">Primary</span>
                  <button
                    v-else-if="source.canMakePrimary"
                    type="button"
                    class="source-action-btn"
                    :disabled="sourcesBusy"
                    @click="makePrimarySource(source)"
                  >
                    Make primary
                  </button>
                  <button
                    v-if="source.canTurnOff"
                    type="button"
                    class="source-action-btn source-action-subtle"
                    :disabled="sourcesBusy"
                    @click="toggleIgnoreSource(source, !source.turnedOff)"
                  >
                    {{ source.turnedOff ? "Turn on" : "Turn off" }}
                  </button>
                  <button
                    v-if="source.canIgnore"
                    type="button"
                    class="source-action-btn source-action-subtle"
                    :disabled="sourcesBusy"
                    @click="toggleIgnoreSource(source, true)"
                  >
                    Ignore
                  </button>
                </div>
              </div>
            </div>

            <details v-if="ignoredSourceRows.length" class="ignored-sources-disclosure">
              <summary class="ignored-sources-summary">
                Ignored from catalog ({{ ignoredSourceRows.length }})
              </summary>
              <div class="sources-list mt-2">
                <div
                  v-for="source in ignoredSourceRows"
                  :key="`ignored:${source.site}:${source.externalId}`"
                  class="source-row source-row-ignored"
                >
                  <div class="source-row-main">
                    <span class="source-site-badge" :data-site="source.site">{{ source.displayName }}</span>
                    <button
                      type="button"
                      class="source-link-btn"
                      :title="source.url"
                      @click="api.openInBrowser(source.url)"
                    >
                      <span class="truncate">{{ source.externalId }}</span>
                      <IconExternalLinkFilled class="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    </button>
                    <span class="source-catalog-badge">From catalog</span>
                  </div>
                  <div class="source-row-actions">
                    <button
                      type="button"
                      class="source-action-btn"
                      :disabled="sourcesBusy"
                      @click="toggleIgnoreSource(source, false)"
                    >
                      Stop ignoring
                    </button>
                  </div>
                </div>
              </div>
            </details>

            <div v-if="remainingStoreLinks.length" class="flex flex-wrap gap-2">
              <button
                v-for="link in remainingStoreLinks"
                :key="`${link.source}:${link.id}`"
                type="button"
                class="modal-toolbar-action ui-action-btn"
                @click="api.openInBrowser(link.url)"
              >
                <IconExternalLinkFilled class="ui-action-icon" />{{ storeLabel(link.source) }} · {{ link.id }}
              </button>
            </div>
          </div>
          <!-- LC-only games have no F95 thread to load from, so they show the strip only when it has images. -->
          <div v-if="game.f95_url || gameScreenshots.length">
            <h3 class="modal-label mb-3">Screenshots</h3>
            <div v-if="gameScreenshots.length" class="screenshot-strip" role="group" aria-label="Game screenshots">
              <button
                v-for="(image, index) in gameScreenshots"
                v-show="!failedScreenshots.has(image.full)"
                :key="`${image.full}-${index}`"
                type="button"
                class="screenshot-thumb-button"
                :aria-label="`View screenshot ${index + 1}`"
                @click="openLightboxAt(index + (hasCoverImage ? 1 : 0))"
              >
                <img
                  :src="fullFallbacks.has(image.full) ? image.full : image.thumb"
                  :alt="`Screenshot ${index + 1}`"
                  loading="lazy"
                  class="screenshot-thumb"
                  @error="markScreenshotFailed(image)"
                />
              </button>
            </div>
            <div v-else class="screenshot-empty">
              <p class="text-xs" style="color: var(--text-muted)">{{ inCatalog ? "This thread has no screenshots." : "Screenshots load from the F95 thread." }}</p>
              <button
                v-if="!inCatalog"
                type="button"
                class="modal-btn"
                :disabled="updateCheckState.running"
                @click="requestUpdateCheck"
              >
                {{ updateCheckState.running ? "Checking..." : "Check thread now" }}
              </button>
            </div>
          </div>

          <div>
            <div class="instant-save-heading mb-3">
              <h3
                class="ui-section-heading text-sm font-bold"
                style="color: var(--text-secondary)"
              >
                <IconStarFilled class="ui-section-icon" />
                Your ratings
              </h3>
              <span class="instant-save-note">
                <span role="status"><template v-if="quickSaved === 'ratings'"><IconCheck class="instant-save-icon" aria-hidden="true" />Saved</template></span>
                <span v-if="quickSaved !== 'ratings'">Saved as you change it</span>
              </span>
            </div>
            <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div
                v-for="cat in ratingCategories"
                :key="cat.field"
                class="grid grid-cols-[1fr_auto] items-center gap-2 rounded-lg p-3"
                style="background: var(--bg-raised); border: 1px solid var(--border)"
              >
                <span class="rating-label col-span-2" style="color: var(--text-secondary)">
                  <component :is="cat.icon" class="w-4 h-4 shrink-0" style="color: var(--brand)" />
                  {{ cat.label }}
                </span>
                <div class="flex gap-1" role="radiogroup" :aria-label="ratingGroupLabel(cat)">
                  <button
                    v-for="star in 5"
                    :key="star"
                    type="button"
                    role="radio"
                    :aria-checked="cat.rating.value === star"
                    :tabindex="star === (cat.rating.value || 1) ? 0 : -1"
                    @click="setRating(cat, star)"
                    @keydown="onRatingKeydown($event, cat)"
                    :aria-label="`Rate ${cat.label} ${star} of 5`"
                    class="transition-transform hover:scale-110"
                  >
                    <IconStarFilled
                      class="w-5 h-5"
                      :style="
                        star > cat.rating.value
                          ? 'color: var(--border)'
                          : 'color: var(--rating-accent)'
                      "
                    />
                  </button>
                </div>
                <span
                  class="text-xs font-mono ml-auto"
                  style="color: var(--text-muted)"
                  aria-hidden="true"
                  >{{ cat.rating.value }}/5</span
                >
              </div>
            </div>
          </div>

          <div>
            <div class="instant-save-heading mb-3">
              <h3 class="modal-label !mb-0">Tags ({{ tags.length }})</h3>
              <span class="instant-save-note">
                <span role="status"><template v-if="quickSaved === 'tags'"><IconCheck class="instant-save-icon" aria-hidden="true" />Saved</template></span>
                <span v-if="quickSaved !== 'tags'">Saved as you change it</span>
              </span>
            </div>
            <div>
              <p v-if="!tags.length" class="text-xs mb-2" style="color: var(--text-muted)">No tags yet.</p>
              <div class="flex flex-wrap gap-1.5 mb-2">
                <span
                  v-for="tag in tags"
                  :key="tag"
                  class="tag-pill text-xs px-2 py-0.5 rounded-full flex items-center gap-1"
                  @contextmenu="openTagColorPicker($event, tag)"
                  :data-tag-color="colorForTag(tag)"
                  :style="colorForTag(tag) ? undefined : { background: 'var(--bg-raised)', border: '1px solid var(--border)', color: 'var(--text-secondary)' }"
                >
                  <button type="button" :aria-label="`Set color for ${tag}`" @click="openTagColorPicker($event, tag)" @keydown.shift.f10.prevent="openTagColorPicker($event, tag)" class="tag-name-button">{{ tag }}</button>
                  <button
                    @click="removeTag(tag)"
                    :aria-label="`Remove tag ${tag}`"
                    class="hover:text-[var(--danger-text)] transition-colors ml-0.5"
                    style="color: inherit"
                  >
                    &times;
                  </button>
                </span>
              </div>
              <div class="flex gap-2">
                <input
                  v-model="newTag"
                  aria-label="New tag"
                  type="text"
                  placeholder="Add a tag..."
                  @keydown.enter.prevent="addTag"
                  class="modal-input flex-1 !py-1.5 !text-xs"
                />
                <button @click="addTag" class="modal-btn">Add tag</button>
              </div>
            </div>
          </div>
          <p v-if="overviewTimestamps.length" class="detail-timestamps">
            <span v-for="part in overviewTimestamps" :key="part">{{ part }}</span>
          </p>
        </section>

        <section v-show="activeTab === 'Launch'" id="game-detail-panel-Launch" role="tabpanel" aria-labelledby="game-detail-tab-Launch" tabindex="0" class="launch-panel">
          <section class="launch-group space-y-4" aria-labelledby="launch-group-exe">
            <h3 id="launch-group-exe" class="detail-group-heading">Executable and launch targets</h3>
            <div>
              <label for="detail-exe" class="modal-label">Executable path</label>
              <div class="flex gap-2">
                <input
                  v-model="exePath" id="detail-exe"
                  type="text"
                  class="modal-input flex-1 font-mono"
                  :readonly="moving"
                  :aria-describedby="moving ? 'detail-moving-note' : undefined"
                  @change="loadExecutableModifiedTime"
                />
                <button @click="browseExe" class="modal-btn ui-action-btn" :disabled="moving">
                  <IconFolderOpenFilled class="ui-action-icon" />
                  Browse
                </button>
              </div>
              <PathStatus :path="exePath" kind="file" />
              <p v-if="moving" id="detail-moving-note" class="text-xs mt-1" style="color: var(--text-muted)">This game is being moved. Its file paths change when the move ends.</p>
            </div>

            <div>
              <div class="instant-save-heading mb-1">
                <h4 class="modal-label !mb-0">Launch targets</h4>
                <span class="instant-save-note">Saved as you change it</span>
              </div>
              <div class="launch-target-panel">
                <div class="launch-target-row launch-target-card">
                  <div class="launch-target-main">
                    <div v-if="editingDefaultLabel" class="launch-target-form">
                      <label class="launch-target-field">
                        <span class="launch-target-field-label">Label</span>
                        <input
                          ref="defaultLabelInput"
                          v-model="defaultLabelDraft"
                          type="text"
                          class="modal-input w-full"
                          placeholder="Default"
                          @keydown.enter.prevent="saveDefaultTargetLabel"
                          @keydown.esc.stop.prevent="cancelRenameDefaultTarget"
                        />
                      </label>
                      <div class="launch-target-form-actions">
                        <button @click="cancelRenameDefaultTarget" class="modal-btn">Cancel</button>
                        <button
                          @click="saveDefaultTargetLabel"
                          :disabled="savingDefaultLabel"
                          class="modal-btn ui-action-btn disabled:opacity-50"
                        >
                          {{ savingDefaultLabel ? "Saving..." : "Save name" }}
                        </button>
                      </div>
                    </div>
                    <div v-else class="launch-target-name">{{ defaultTargetLabel({ default_target_label: defaultLabel }) }}</div>
                    <div class="launch-target-path" :title="exePath">
                      {{ exePath || "No executable selected" }}
                    </div>
                  </div>
                  <button v-if="!isRunning && game && exePath.trim()" @click="launchGame" class="launch-target-action ui-play-btn ui-action-btn">
                    <IconPlayerPlayFilled class="ui-action-icon" />
                    Play
                  </button>
                  <button v-if="game && !editingDefaultLabel" @click="startRenameDefaultTarget" class="launch-target-action">
                    Rename
                  </button>
                </div>

                <div v-if="loadingLaunchTargets" class="launch-target-empty">
                  Loading launch targets...
                </div>

                <div
                  v-for="(target, index) in launchTargets"
                  :key="target.id"
                  class="launch-target-card"
                >
                  <div v-if="editingTargetId === target.id" class="launch-target-form">
                    <label class="launch-target-field">
                      <span class="launch-target-field-label">Label</span>
                      <input
                        v-model="editTargetLabel"
                        type="text"
                        class="modal-input w-full"
                        placeholder="Part 2"
                      />
                    </label>
                    <div class="launch-target-field launch-target-field-path">
                      <span class="launch-target-field-label">Path</span>
                      <div class="launch-target-path-input">
                        <input
                          v-model="editTargetPath"
                          type="text"
                          class="modal-input flex-1 min-w-0 font-mono"
                          placeholder="/path/to/part2.exe"
                        />
                        <button @click="browseEditTargetPath" class="modal-btn">
                          Browse
                        </button>
                      </div>
                      <PathStatus :path="editTargetPath" kind="file" />
                    </div>
                    <div class="launch-target-form-actions">
                      <button @click="cancelEditLaunchTarget" class="modal-btn">
                        Cancel
                      </button>
                      <button
                        @click="saveLaunchTarget(target)"
                        :disabled="savingTargetId === target.id"
                        class="modal-btn ui-action-btn disabled:opacity-50"
                      >
                        {{ savingTargetId === target.id ? "Saving..." : "Save target" }}
                      </button>
                    </div>
                  </div>

                  <div v-else class="launch-target-row">
                    <div class="launch-target-main">
                      <div class="launch-target-name">{{ target.label }}</div>
                      <div class="launch-target-path" :title="target.exe_path">
                        {{ target.exe_path }}
                      </div>
                    </div>
                    <div class="launch-target-actions">
                      <div class="launch-target-order-actions">
                        <button
                          @click="moveLaunchTarget(index, -1)"
                          :disabled="index === 0 || reorderingLaunchTargets"
                          class="launch-target-order-btn disabled:opacity-50"
                          :aria-label="`Move ${target.label} up`"
                          title="Move up"
                        >
                          <IconChevronUp class="ui-action-icon" />
                        </button>
                        <button
                          @click="moveLaunchTarget(index, 1)"
                          :disabled="index === launchTargets.length - 1 || reorderingLaunchTargets"
                          class="launch-target-order-btn disabled:opacity-50"
                          :aria-label="`Move ${target.label} down`"
                          title="Move down"
                        >
                          <IconChevronDown class="ui-action-icon" />
                        </button>
                      </div>
                      <button v-if="!isRunning && game && target.exe_path.trim()" @click="launchTarget(target)" class="launch-target-action ui-play-btn ui-action-btn">
                        <IconPlayerPlayFilled class="ui-action-icon" />
                        Play
                      </button>
                      <button @click="startEditLaunchTarget(target)" class="launch-target-action">
                        Edit
                      </button>
                      <button
                        @click="deleteLaunchTarget(target)"
                        :disabled="deletingTargetId === target.id"
                        class="launch-target-action disabled:opacity-50"
                        style="color: var(--danger-text)"
                      >
                        {{ deletingTargetId === target.id ? "Removing..." : "Remove" }}
                      </button>
                    </div>
                  </div>
                </div>

                <div v-if="showAddLaunchTarget" class="launch-target-card">
                  <div class="launch-target-form">
                    <label class="launch-target-field">
                      <span class="launch-target-field-label">Label</span>
                      <input
                        v-model="newTargetLabel"
                        type="text"
                        class="modal-input w-full"
                        placeholder="Part 2"
                      />
                    </label>
                    <div class="launch-target-field launch-target-field-path">
                      <span class="launch-target-field-label">Path</span>
                      <div class="launch-target-path-input">
                        <input
                          v-model="newTargetPath"
                          type="text"
                          class="modal-input flex-1 min-w-0 font-mono"
                          placeholder="/path/to/part2.exe"
                        />
                        <button @click="browseNewTargetPath" class="modal-btn">
                          Browse
                        </button>
                      </div>
                      <PathStatus :path="newTargetPath" kind="file" />
                    </div>
                    <div class="launch-target-form-actions">
                      <button @click="cancelAddLaunchTarget" class="modal-btn">
                        Cancel
                      </button>
                      <button
                        @click="addLaunchTarget"
                        :disabled="addingLaunchTarget"
                        class="modal-btn ui-action-btn disabled:opacity-50"
                      >
                        {{ addingLaunchTarget ? "Adding..." : "Add target" }}
                      </button>
                    </div>
                  </div>
                </div>

                <button
                  v-else
                  @click="startAddLaunchTarget"
                  class="launch-target-add-button"
                >
                  + Add launch target
                </button>
              </div>
            </div>

            <div>
              <label for="detail-command" class="modal-label">{{ launchMode === 'custom' ? 'Command' : 'Command-line arguments' }}</label>
              <input
                v-model="commandLineArgs"
                id="detail-command"
                type="text"
                placeholder="e.g. gamemoderun %command% --fullscreen"
                class="modal-input w-full font-mono"
              />
              <p v-if="launchMode === 'custom'" class="text-xs mt-2" style="color: var(--text-muted)">Use %command% for the target path, or run a command as written in the game folder.</p>
            </div>
          </section>

          <section class="launch-group space-y-4" aria-labelledby="launch-group-runtime">
            <h3 id="launch-group-runtime" class="detail-group-heading">Runtime</h3>
            <div>
              <label for="detail-runtime" class="modal-label">Runtime mode</label>
              <select v-model="launchMode" id="detail-runtime" class="modal-input w-full">
                <option
                  v-for="option in launchModeOptions"
                  :key="option.value"
                  :value="option.value"
                >
                  {{ option.label }}
                </option>
              </select>
              <p
                v-if="launchMode === 'auto' && autoResolvedToRpgmakerLinux"
                data-testid="auto-launch-runtime-note"
                class="text-xs mt-2 font-medium"
                style="color: var(--success-text)"
              >
                Auto Detect → RPGMaker Linux
              </p>
              <p
                v-else-if="launchMode === 'auto' && autoLaunchRuntime?.runtime === 'easyrpg'"
                data-testid="auto-launch-runtime-note"
                class="text-xs mt-2 font-medium"
                style="color: var(--success-text)"
              >
                Auto Detect → EasyRPG Player
              </p>
              <p
                v-else-if="launchMode === 'auto' && easyrpgReasonNote"
                data-testid="auto-launch-runtime-note"
                class="text-xs mt-2"
                style="color: var(--text-secondary)"
              >
                Auto Detect → Wine / Proton ({{ easyrpgReasonNote }})
                <button v-if="autoLaunchRuntime?.reason === 'easyrpg_missing'" type="button" class="underline" style="color: var(--brand)" @click="closeAndNavigate('/settings#easyrpg')">Install</button>
              </p>
              <p
                v-else-if="launchMode === 'auto' && autoLaunchRuntime?.reason === 'wine_settings'"
                data-testid="auto-launch-runtime-note"
                class="text-xs mt-2"
                style="color: var(--text-secondary)"
              >
                Auto Detect → Wine / Proton (Wine/Proton settings are active on this game).
              </p>
              <p v-if="runtimeModeHint" class="text-xs mt-2" style="color: var(--text-muted)">{{ runtimeModeHint }}</p>
              <p
                v-if="launchModeUnavailableOnPlatform"
                class="text-xs mt-2"
                style="color: var(--warning-text)"
              >
                This stored launch mode is unavailable on
                {{ platformCapabilities.platform }}. Choose Auto Detect to
                launch on this platform; the value is preserved until you save.
              </p>
              <p
                v-if="rpgmakerLinuxModeUnavailable"
                class="text-xs mt-2"
                style="color: var(--warning-text)"
              >
                This game is set to RPGMaker Linux, but the runner is not detected.
                Install it or set the runner path in Settings before launching.
                {{ rpgmakerLinuxRunnerError }}
              </p>
            </div>

            <div v-if="isRm2kGame" data-testid="easyrpg-choice">
              <template v-if="platformCapabilities.platform === 'windows'">
                <label class="flex items-center justify-between text-sm">
                  <span>Play with EasyRPG</span>
                  <input type="checkbox" role="switch" class="sandbox-switch" :checked="easyrpgMode === 'on'"
                    data-testid="easyrpg-windows-switch" @change="easyrpgMode = ($event.target as HTMLInputElement).checked ? 'on' : ''" />
                </label>
                <p class="text-xs mt-1" style="color: var(--text-secondary)">Runs this RPG Maker 2000/2003 game with EasyRPG Player in place of RPG_RT.exe.</p>
              </template>
              <template v-else>
                <label for="detail-easyrpg" class="modal-label">EasyRPG Player</label>
                <select id="detail-easyrpg" v-model="easyrpgMode" class="modal-input w-full" data-testid="easyrpg-select">
                  <option value="">Default (on when installed)</option>
                  <option value="on">On</option>
                  <option value="off">Off (use Wine / Proton)</option>
                </select>
                <p class="text-xs mt-1" style="color: var(--text-secondary)">Used by Auto Detect for this RPG Maker 2000/2003 game.</p>
              </template>
              <p v-if="easyrpgStatus && !easyrpgStatus.available && easyrpgMode !== 'off'" class="text-xs mt-1" style="color: var(--warning-text)">
                EasyRPG Player is not installed.
                <button type="button" class="underline" style="color: var(--brand)" @click="closeAndNavigate('/settings#easyrpg')">Install in Settings</button>
              </p>
            </div>

            <div v-if="htmlTargetPath">
              <label for="detail-html-player" class="modal-label">Opens in</label>
              <select id="detail-html-player" v-model="htmlPlayer" class="modal-input w-full">
                <option v-for="option in HTML_PLAYER_OPTIONS" :key="option.value" :value="option.value">{{ option.value === '' ? `Use Settings default (${htmlBuiltinDefault ? 'Built-in player' : 'System browser'})` : option.label }}</option>
              </select>
              <p class="text-xs mt-2" style="color:var(--text-secondary)">{{ resolvedHtmlPlayer === 'builtin' ? "The built-in player runs the game in a wLib window with playtime, Stop, sandbox and No internet. Its saves are kept by wLib." : resolvedHtmlPlayer === 'browser' ? "Opens your default browser. Playtime, Stop, sandbox and No internet do not apply, and saves stay in that browser." : "This launch mode runs the file as a program, not in a player." }}</p>
              <div v-if="webPlayerExportCount > 0" class="flex flex-wrap gap-2 mt-2">
                <button class="modal-btn" @click="openWebPlayerExportsFolder">Open exports folder</button>
              </div>
            </div>
            <div v-else-if="webPlayerExportCount > 0" class="flex flex-wrap gap-2">
              <button class="modal-btn" @click="openWebPlayerExportsFolder">Open exports folder</button>
            </div>

            <template v-if="showWineProtonControls && !hideWineControlsForAuto">
              <div>
                <label for="game-runner" class="modal-label">Runner (Wine / Proton)</label>
                <select id="game-runner" v-model="protonVersion" class="modal-input w-full" @focus="loadAvailableRunners">
                  <option value="">{{ loadingRunners ? 'Loading runners...' : '(Use Global Default)' }}</option>
                  <option v-for="runner in runnerOptions" :key="runner.path" :value="runner.path">{{ runner.name }}</option>
                </select>
              </div>

              <div>
                <div class="flex items-center gap-2">
                  <span class="text-sm font-medium" style="color: var(--text-primary)">Use custom Wine prefix</span>
                  <label class="relative inline-flex items-center cursor-pointer ml-auto">
                    <input
                      type="checkbox"
                      v-model="useCustomPrefix"
                      aria-label="Use custom Wine prefix"
                      class="sr-only peer"
                      @change="onCustomPrefixToggle"
                    />
                    <div class="ui-toggle"></div>
                  </label>
                </div>
                <p class="text-xs mt-1 pr-12" style="color: var(--text-muted)">
                  Isolate this game's save files and dependencies from the global prefix.
                </p>
                <div v-if="useCustomPrefix" class="mt-3 p-4 rounded-lg space-y-4" style="background: var(--bg-inset); border: 1px dashed var(--border);">
                  <div>
                    <label for="detail-prefix" class="modal-label">Custom prefix path</label>
                    <div class="flex gap-2">
                      <input
                        v-model="customPrefix" id="detail-prefix"
                        type="text"
                        placeholder="/home/user/games/my_game_prefix"
                        class="modal-input flex-1 font-mono text-xs"
                        :readonly="moving"
                      />
                      <button @click="browseCustomPrefix" class="modal-btn ui-action-btn" :disabled="moving">
                        <IconFolderOpenFilled class="ui-action-icon" />
                        Browse
                      </button>
                    </div>
                    <PathStatus :path="customPrefix" kind="dir" />
                  </div>

                  <div class="flex gap-2"><button class="modal-btn" @click="openPrefixTool('winecfg')">Winecfg</button><button class="modal-btn" @click="openPrefixTool('winetricks')">Winetricks</button></div>
                  <div v-if="wineControlsVisibility.showRtpInstaller" class="pt-2 border-t border-[var(--border)]">
                    <button
                      @click="installRtpsToPrefix"
                      class="w-full text-xs font-medium px-4 py-2 rounded-lg transition-colors"
                      style="background: var(--brand-glow); color: var(--brand); border: 1px solid var(--brand-deep);"
                    >
                      Install RTPs to this prefix
                    </button>
                  </div>
                </div>
              </div>
            </template>
          </section>

          <section class="launch-group space-y-4" aria-labelledby="launch-group-isolation">
            <h3 id="launch-group-isolation" class="detail-group-heading">Isolation</h3>
            <div class="space-y-2">
              <label class="flex items-center justify-between text-sm">
                <span>Run in sandbox</span>
                <input v-model="sandboxEnabled" type="checkbox" role="switch" class="sandbox-switch" :disabled="sandboxSwitchState(resolvedPlayer, sandboxStatus).disabled" />
              </label>
              <p class="text-xs" style="color:var(--text-secondary)">{{ sandboxSwitchState(resolvedPlayer, sandboxStatus).note }} <button v-if="sandboxSwitchState(resolvedPlayer, sandboxStatus).needsSettings" class="underline" style="color:var(--brand)" @click="closeAndNavigate('/settings#sandbox')">Set up</button></p>
              <p v-if="sandboxEnabled && showWineProtonControls" class="text-xs" style="color:var(--text-secondary)">Sandboxed Wine/Proton games use their own Wine prefix unless a custom prefix is set. Sandboxed Proton games create a temporary runtime copy on each launch and cannot use Cheat Engine auto-injection.</p>
              <div class="flex flex-wrap gap-2">
                <button class="modal-btn" @click="openSandboxFolder">Open sandbox folder</button>
              </div>
            </div>
            <div class="space-y-2">
              <label class="flex items-center justify-between text-sm">
                <span>No internet</span>
                <input v-model="blockNetwork" type="checkbox" role="switch" class="sandbox-switch" :disabled="networkSwitchState(resolvedPlayer, platformCapabilities.platform, sandboxEnabled).disabled" />
              </label>
              <p class="text-xs" style="color:var(--text-secondary)">{{ networkSwitchState(resolvedPlayer, platformCapabilities.platform, sandboxEnabled).note }}</p>
            </div>
          </section>

          <section v-if="showSteamGameControl(platformCapabilities.platform, steamState)" class="launch-group space-y-2" aria-labelledby="launch-group-steam">
            <div class="instant-save-heading">
              <h3 id="launch-group-steam" class="detail-group-heading">Steam</h3>
              <span class="instant-save-note">Saved as you change it</span>
            </div>
            <label class="flex items-center justify-between text-sm"><span>Show in Steam</span>
              <input :checked="steamState.marked" :disabled="!steamState.eligible" type="checkbox" role="switch" class="sandbox-switch" @change="setSteamMark" />
            </label>
            <p v-if="!steamState.eligible" class="text-xs" style="color:var(--text-secondary)">{{ steamIneligibleNote(steamState.reason) }}</p>
            <p v-else class="text-xs" style="color:var(--text-secondary)">{{ steamStateLabel(steamState.state) }}</p>
            <p v-if="steamState.eligible && steamState.mode === 'all-installed'" class="text-xs" style="color:var(--text-secondary)">All installed games are included; this mark is saved for marked mode.</p>
          </section>

          <section v-if="isOpen && game && platformCapabilities.companion_tools" class="launch-group space-y-2">
            <div class="instant-save-heading">
              <h3 id="game-custom-tools-heading" class="detail-group-heading">Custom tools</h3>
              <span class="instant-save-note">Saved as you change it</span>
            </div>
            <GameCompanionTools :key="game.id" :game-id="game.id" @settings="closeAndNavigate('/settings#custom-tools')" />
          </section>

          <section v-if="isOpen && game" class="launch-group space-y-2" aria-labelledby="launch-group-commands">
            <div class="instant-save-heading">
              <h3 id="launch-group-commands" class="detail-group-heading">Launch commands</h3>
              <span class="instant-save-note">Saved as you change it</span>
            </div>
            <GameLaunchCommands class="detail-fields" :key="game.id" :game="libraryGame || game" :windows="platformCapabilities.platform === 'windows'" @settings="closeAndNavigate('/settings#launch-commands')" />
          </section>

          <details
            v-if="hasAdvancedLaunchOptions"
            class="launch-group launch-advanced"
            data-testid="launch-advanced"
            :open="advancedOpen"
            @toggle="onAdvancedToggle"
          >
            <summary class="launch-advanced-summary">
              <IconChevronDown class="launch-advanced-chevron" aria-hidden="true" />
              <span class="detail-group-heading">Advanced</span>
              <span class="launch-advanced-state" data-testid="launch-advanced-state">{{ advancedActive.length ? `${advancedActive.length} changed: ${advancedActive.join(", ")}` : "All at default" }}</span>
            </summary>
            <div class="space-y-4 pt-4" @change="advancedTouched = true" @input="advancedTouched = true">
              <div v-if="platformCapabilities.platform === 'linux'" class="grid grid-cols-1 gap-4 sm:grid-cols-3">
                <div v-for="tool in (['gamemode', 'mangohud', 'gamescope'] as const)" :key="tool">
                  <label :for="`detail-${tool}`" class="modal-label">{{ performanceToolName(tool) }}</label>
                  <select :id="`detail-${tool}`" :value="toolOverrides[tool].value" @change="toolOverrides[tool].value = ($event.target as HTMLSelectElement).value as 'default' | 'on' | 'off'" class="modal-input w-full" :disabled="performanceToolState(tool, performanceTools[tool], sandboxEnabled, launchMode).disabled">
                    <option value="default">Default ({{ performanceDefaults[tool] ? 'On' : 'Off' }})</option><option value="on">On</option><option value="off">Off</option>
                  </select>
                  <p class="text-xs" style="color:var(--text-secondary)">{{ performanceToolState(tool, performanceTools[tool], sandboxEnabled, launchMode).note }}</p>
                </div>
              </div>
              <div v-if="platformCapabilities.platform === 'linux' && gamescopeOn" class="grid grid-cols-2 gap-4" data-testid="gamescope-overrides">
                <p class="col-span-2 text-xs" style="color:var(--text-secondary)">Gamescope options for this game. Empty fields use the Settings values.</p>
                <div>
                  <label for="detail-gamescope-resolution" class="modal-label">Game resolution</label>
                  <input id="detail-gamescope-resolution" v-model="gamescopeResolution" type="text" class="modal-input w-full" placeholder="Settings value (for example 816x624)" :aria-invalid="!!gamescopeResolutionError" />
                  <p v-if="gamescopeResolutionError" class="text-xs" role="alert" style="color:var(--danger-text)">{{ gamescopeResolutionError }}</p>
                </div>
                <div>
                  <label for="detail-gamescope-scaler" class="modal-label">Scaler</label>
                  <select id="detail-gamescope-scaler" v-model="gamescopeScaler" class="modal-input w-full">
                    <option value="">Settings value</option>
                    <option v-for="option in SCALER_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
                  </select>
                </div>
                <div>
                  <label for="detail-gamescope-filter" class="modal-label">Filter</label>
                  <select id="detail-gamescope-filter" v-model="gamescopeFilter" class="modal-input w-full">
                    <option value="">Settings value</option>
                    <option v-for="option in FILTER_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
                  </select>
                </div>
                <div>
                  <label for="detail-gamescope-args" class="modal-label">Extra arguments</label>
                  <input id="detail-gamescope-args" v-model="gamescopeArgs" type="text" class="modal-input w-full font-mono" placeholder="Added after the Settings arguments" :aria-invalid="!!gamescopeArgsError" />
                  <p v-if="gamescopeArgsError" class="text-xs" role="alert" style="color:var(--danger-text)">{{ gamescopeArgsError }}</p>
                </div>
              </div>

              <div v-if="platformCapabilities.japanese_locale" data-testid="japanese-locale-row">
                <div class="flex items-center gap-2">
                  <span class="text-sm font-medium" style="color: var(--text-primary)">
                    {{ japaneseLocale.label }}
                  </span>
                  <label class="relative inline-flex items-center ml-auto" :class="japaneseLocale.disabled ? 'cursor-not-allowed opacity-50' : 'cursor-pointer'">
                    <input
                      type="checkbox"
                      v-model="runJapaneseLocale"
                      :aria-label="japaneseLocale.label"
                      :disabled="japaneseLocale.disabled"
                      class="sr-only peer"
                    />
                    <div class="ui-toggle"></div>
                  </label>
                </div>
                <p class="text-xs mt-1 pr-12" style="color: var(--text-muted)">
                  Enable this if the game has unreadable text (Mojibake) or crashes due to missing Japanese fonts.
                </p>
                <p
                  v-if="japaneseLocale.note"
                  class="text-xs mt-1 pr-12"
                  style="color: var(--text-muted)"
                  data-testid="japanese-locale-note"
                >
                  {{ japaneseLocale.note }}
                  <button v-if="japaneseLocale.needsSettings" type="button" aria-label="Set up Locale Emulator" class="underline" style="color:var(--brand)" @click="closeAndNavigate(WINDOWS_TOOLS_ROUTE)">Set up</button>
                </p>
              </div>

              <div v-if="platformCapabilities.wayland">
                <label for="detail-display-server" class="modal-label">Display server</label>
                <select id="detail-display-server" v-model="displayServer" class="modal-input w-full"
                  :aria-describedby="displayServerNote ? 'detail-display-help detail-display-note' : 'detail-display-help'">
                  <option v-for="option in displayOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
                </select>
                <p id="detail-display-help" class="text-xs mt-1" style="color: var(--text-secondary)">
                  Choose X11 for tools that require X11 windows. Wayland uses native Wayland where supported and falls back to X11.
                </p>
                <p v-if="displayServerNote" id="detail-display-note" class="text-xs mt-1" style="color: var(--text-secondary)">
                  {{ displayServerNote }}
                </p>
              </div>

              <div v-if="platformCapabilities.wayland">
                <div class="flex items-center gap-2">
                  <span class="text-sm font-medium" style="color: var(--text-primary)">
                    Xwayland fixes
                  </span>
                  <label class="relative inline-flex items-center cursor-pointer ml-auto">
                    <input
                      type="checkbox"
                      v-model="runWayland"
                      aria-label="Xwayland fixes"
                      class="sr-only peer"
                    />
                    <div class="ui-toggle"></div>
                  </label>
                </div>
                <p class="text-xs mt-1 pr-12" style="color: var(--text-muted)">
                  Apply fixes for games that crash, freeze, or stutter on Xwayland.
                </p>
              </div>

              <div v-if="showCheatEngineRow" :style="ceInstalled ? '' : 'opacity: 0.7'">
                <div class="flex items-center gap-2">
                  <span class="text-sm font-medium" style="color: var(--text-primary)">
                    Auto-Launch & Inject Cheat Engine
                  </span>
                  <span
                    v-if="!ceInstalled"
                    class="text-[0.6875rem] uppercase px-1.5 py-0.5 rounded font-bold"
                    style="background: var(--bg-overlay); color: var(--text-muted); border: 1px solid var(--border)"
                  >
                    Not installed
                  </span>
                  <label
                    class="relative inline-flex items-center ml-auto"
                    :class="ceInstalled ? 'cursor-pointer' : 'cursor-not-allowed'"
                  >
                    <input
                      type="checkbox"
                      v-model="autoInjectCe"
                      aria-label="Auto-Launch & Inject Cheat Engine"
                      :disabled="!ceInstalled"
                      class="sr-only peer"
                    />
                    <div class="ui-toggle"></div>
                  </label>
                </div>
                <p class="text-xs mt-1 pr-12" style="color: var(--text-muted)">
                  Spawns Cheat Engine inside the same virtual Wine sandbox immediately after the game starts.
                </p>
              </div>
            </div>
          </details>
        </section>

        <section v-show="activeTab === 'Journal'" id="game-detail-panel-Journal" role="tabpanel" aria-labelledby="game-detail-tab-Journal" tabindex="0" class="journal-panel space-y-6">
          <p v-if="loadingJournal && !sessions.length" role="status">Loading play sessions...</p>
          <div v-else-if="journalError" role="alert">
            <p>Could not load play sessions: {{ journalError }}</p>
            <button class="modal-btn mt-3 min-h-11" @click="loadJournal">Retry</button>
          </div>
          <template v-else>
            <div v-if="!sessions.length" class="journal-empty">
              <IconHistory class="journal-empty-icon" aria-hidden="true" />
              <p class="font-semibold">No sessions have been recorded yet.</p>
              <p class="journal-empty-text">
                Each time you play this game from wLib, the journal records when you started, how long you played and which version it was. Sessions are grouped by version.
              </p>
              <button
                v-if="!isRunning && !isCurrentlyWishlisted"
                type="button"
                class="modal-btn ui-action-btn mt-1"
                @click="launchGame"
              >
                <IconPlayerPlayFilled class="ui-action-icon" aria-hidden="true" />Play now
              </button>
            </div>
            <div v-if="beforeJournal > 0" class="journal-before">
              <span>Before journal</span><span>{{ journalDuration(beforeJournal) }}</span>
            </div>
            <div v-for="[key, group] in journalGroups" :key="key" class="journal-version">
              <h3 class="font-semibold break-words">{{ key ? group.version : 'Unknown version' }}</h3>
              <p class="text-sm mt-1 mb-3" style="color: var(--text-secondary)">
                {{ journalDuration(group.duration) }} · {{ group.sessions.length }} {{ group.sessions.length === 1 ? 'session' : 'sessions' }} · Last played {{ formatLastPlayed(group.lastPlayed) }}
              </p>
              <ul class="journal-sessions">
                <li v-for="session in group.sessions" :key="session.id" class="journal-session">
                  <time :datetime="session.started_at">{{ formatTimestamp(session.started_at) }}</time>
                  <span v-if="isRunning && !session.ended_at && session.id === newestSessionId" class="text-sm">In progress</span>
                  <span class="journal-duration">{{ journalDuration(session.duration_seconds) }}</span>
                </li>
              </ul>
            </div>
          </template>
        </section>

        <section v-show="activeTab === 'Info'" id="game-detail-panel-Info" role="tabpanel" aria-labelledby="game-detail-tab-Info" tabindex="0" class="space-y-6">
          <div class="grid grid-cols-2 gap-4">
            <div class="col-span-2">
              <div class="field-label-row">
                <label for="detail-title" class="modal-label !mb-0">Title</label>
                <button
                  v-if="sourceUserSet.title"
                  type="button"
                  class="field-reset-btn"
                  :disabled="sourcesBusy"
                  :title="resetTooltip('title', sourceUserSet.title)"
                  :aria-label="resetTooltip('title', sourceUserSet.title)"
                  @click="resetFieldToSource('title')"
                >
                  <IconArrowBackUp class="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Reset</span>
                </button>
              </div>
              <input v-model="title" id="detail-title" type="text" class="modal-input w-full" />
            </div>

            <div class="col-span-2">
              <div class="field-label-row">
                <label for="detail-developer" class="modal-label !mb-0">Developer</label>
                <button
                  v-if="sourceUserSet.developer"
                  type="button"
                  class="field-reset-btn"
                  :disabled="sourcesBusy"
                  :title="resetTooltip('developer', sourceUserSet.developer)"
                  :aria-label="resetTooltip('developer', sourceUserSet.developer)"
                  @click="resetFieldToSource('developer')"
                >
                  <IconArrowBackUp class="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Reset</span>
                </button>
              </div>
              <input v-model="developer" id="detail-developer" type="text" placeholder="Creator or studio" class="modal-input w-full" />
            </div>

            <div class="col-span-2">
              <GameSeriesFields class="detail-fields" :game="game" :suggestions="seriesSuggestions" />
            </div>

            <div class="col-span-2">
              <div class="field-label-row">
                <label for="detail-original-title" class="modal-label !mb-0">Original title</label>
                <button
                  v-if="sourceUserSet.original_title"
                  type="button"
                  class="field-reset-btn"
                  :disabled="sourcesBusy"
                  :title="resetTooltip('original_title', sourceUserSet.original_title)"
                  :aria-label="resetTooltip('original_title', sourceUserSet.original_title)"
                  @click="resetFieldToSource('original_title')"
                >
                  <IconArrowBackUp class="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Reset</span>
                </button>
              </div>
              <input v-model="originalTitle" id="detail-original-title" type="text" placeholder="Title in the original language" class="modal-input w-full" />
            </div>

            <div class="col-span-2">
              <label for="detail-aliases" class="modal-label">Aliases</label>
              <textarea v-model="aliasesText" id="detail-aliases" rows="2" placeholder="Other titles, one per line" class="modal-input w-full" />
            </div>

            <div class="col-span-2">
              <div class="field-label-row">
                <label for="detail-language" class="modal-label !mb-0">Language</label>
                <button
                  v-if="sourceUserSet.language"
                  type="button"
                  class="field-reset-btn"
                  :disabled="sourcesBusy"
                  :title="resetTooltip('language', sourceUserSet.language)"
                  :aria-label="resetTooltip('language', sourceUserSet.language)"
                  @click="resetFieldToSource('language')"
                >
                  <IconArrowBackUp class="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Reset</span>
                </button>
              </div>
              <input v-model="language" id="detail-language" type="text" placeholder="English, Japanese" class="modal-input w-full" />
              <p v-if="languageTags.length" class="text-xs mt-1" style="color: var(--text-muted)">
                Filter tags: {{ languageTags.join(", ") }}
              </p>
            </div>

            <div class="col-span-2">
              <div class="field-label-row">
                <label for="detail-overview" class="modal-label !mb-0">Overview</label>
                <button
                  v-if="sourceUserSet.overview"
                  type="button"
                  class="field-reset-btn"
                  :disabled="sourcesBusy"
                  :title="resetTooltip('overview', sourceUserSet.overview)"
                  :aria-label="resetTooltip('overview', sourceUserSet.overview)"
                  @click="resetFieldToSource('overview')"
                >
                  <IconArrowBackUp class="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Reset</span>
                </button>
              </div>
              <textarea v-model="overview" id="detail-overview" rows="6" placeholder="What the game is about" class="modal-input w-full" />
            </div>

            <div class="col-span-2">
              <label for="detail-links" class="modal-label">Developer links</label>
              <textarea v-model="linksText" id="detail-links" rows="3" placeholder="One URL per line: Patreon, itch.io, Discord…" class="modal-input w-full font-mono" />
              <div v-if="detailLinks.length" class="flex flex-wrap gap-2 mt-2">
                <button v-for="url in detailLinks" :key="url" type="button" class="modal-toolbar-action ui-action-btn" :title="url" @click="api.openInBrowser(url)">
                  <IconExternalLinkFilled class="ui-action-icon" />{{ linkLabel(url) }}
                </button>
              </div>
            </div>

            <div>
              <label for="detail-version" class="modal-label">Version</label>
              <input
                v-model="version" id="detail-version"
                type="text"
                placeholder="v1.0"
                class="modal-input w-full font-mono"
                style="color: var(--brand)"
              />
            </div>

            <div>
              <label for="detail-finished-version" class="modal-label">Finished version</label>
              <input
                v-model="finishedVersion" id="detail-finished-version"
                type="text"
                placeholder="Not finished"
                class="modal-input w-full font-mono"
                style="color: var(--brand)"
              />
            </div>

            <div class="relative" ref="engineDropdownRef">
              <div class="field-label-row">
                <label for="detail-engine" class="modal-label !mb-0">Engine</label>
                <button
                  v-if="sourceUserSet.engine"
                  type="button"
                  class="field-reset-btn"
                  :disabled="sourcesBusy"
                  :title="resetTooltip('engine', sourceUserSet.engine)"
                  :aria-label="resetTooltip('engine', sourceUserSet.engine)"
                  @click="resetFieldToSource('engine')"
                >
                  <IconArrowBackUp class="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Reset</span>
                </button>
              </div>
              <button
                id="detail-engine"
                type="button"
                :aria-expanded="engineMenuOpen"
                class="engine-select modal-input w-full"
                @click="engineMenuOpen = !engineMenuOpen"
              >
                <span class="identity-badge" :style="selectedEngineStyle">
                  {{ engine }}
                </span>
                <IconChevronDown
                  class="h-4 w-4 shrink-0 transition-transform"
                  :class="engineMenuOpen ? 'rotate-180' : ''"
                  style="color: var(--text-muted)"
                />
              </button>
              <div
                v-if="engineMenuOpen"
                class="engine-menu"
              >
                <button
                  v-for="option in ENGINE_OPTIONS"
                  :key="option"
                  type="button"
                  class="engine-menu-item"
                  @click="selectEngine(option)"
                >
                  <span class="identity-badge" :style="getEngineBadgeStyle(option)">
                    {{ option }}
                  </span>
                  <IconCheck
                    v-if="engine === option"
                    class="h-4 w-4 shrink-0"
                    style="color: var(--text-secondary)"
                  />
                </button>
              </div>
            </div>

            <div class="col-span-2">
              <label for="detail-url" class="modal-label">F95Zone URL</label>
              <input
                v-model="f95Url" id="detail-url"
                type="text"
                placeholder="https://f95zone.to/threads/..."
                class="modal-input w-full"
                style="color: var(--brand)"
              />
            </div>

            <template v-if="showLc">
              <div class="col-span-2">
                <label for="detail-lc-url" class="modal-label">LewdCorner thread URL</label>
                <input
                  id="detail-lc-url"
                  v-model="lcUrl"
                  type="text"
                  placeholder="https://lewdcorner.com/threads/..."
                  class="modal-input w-full"
                  style="color: var(--brand)"
                  :aria-invalid="!!lcError"
                  :aria-describedby="lcError ? 'detail-lc-error' : undefined"
                />
                <p v-if="lcError" id="detail-lc-error" class="text-xs mt-2" style="color: var(--danger-text)" role="alert">{{ lcError }}</p>
              </div>
            </template>

            <div class="col-span-2">
              <label for="detail-site-url" class="modal-label">Site links</label>
              <ul v-if="siteLinks.length" class="space-y-2 mb-2">
                <li v-for="(link, index) in siteLinks" :key="typeof link === 'string' ? link : link.url" class="flex items-center gap-2 min-w-0">
                  <span class="min-w-0 truncate" :title="typeof link === 'string' ? link : link.url">
                    {{ typeof link === "string" ? link : `${storeLabel(link.source)} · ${link.url}` }}
                  </span>
                  <button type="button" class="modal-btn !py-1 !text-xs"
                    :aria-label="`Remove ${typeof link === 'string' ? link : storeLabel(link.source)} link`"
                    @click="siteLinks.splice(index, 1); siteLinkError = ''">Remove</button>
                </li>
              </ul>
              <div class="flex items-center gap-2">
                <input id="detail-site-url" v-model="newSitePage" class="modal-input min-w-0 flex-1"
                  type="url" placeholder="https://…" @keydown.enter.prevent="addSitePage"
                  :aria-invalid="!!siteLinkError" :aria-describedby="siteLinkError ? 'detail-site-error' : undefined" />
                <button type="button" class="modal-btn" :disabled="!newSitePage.trim()" @click="addSitePage">Add link</button>
              </div>
              <p v-if="siteLinkError" id="detail-site-error" class="text-xs mt-2" style="color: var(--danger-text)" role="alert">{{ siteLinkError }}</p>
            </div>


            <div class="col-span-2">
              <div class="field-label-row">
                <label for="detail-cover" class="modal-label !mb-0">Cover image URL</label>
                <button
                  v-if="sourceUserSet.cover_image_path"
                  type="button"
                  class="field-reset-btn"
                  :disabled="sourcesBusy || moving"
                  :title="resetTooltip('cover_image_path', sourceUserSet.cover_image_path)"
                  :aria-label="resetTooltip('cover_image_path', sourceUserSet.cover_image_path)"
                  @click="resetFieldToSource('cover_image_path')"
                >
                  <IconArrowBackUp class="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Reset</span>
                </button>
              </div>
              <input
                v-model="coverImage" id="detail-cover"
                type="text"
                placeholder="https://..."
                class="modal-input w-full"
                :readonly="moving"
              />
              <div class="flex flex-wrap gap-2 mt-2">
                <button type="button" class="modal-btn" :disabled="coverBusy || moving" @click="changeLocalCover()">Choose image file…</button>
                <button v-if="localCoverName" type="button" class="modal-btn" :disabled="coverBusy" @click="changeLocalCover(true)">Remove local cover</button>
              </div>
              <p v-if="coverError" role="alert" class="text-sm mt-2" style="color: var(--danger-text)">{{ coverError }}</p>
            </div>
          </div>
        </section>

        <section v-show="activeTab === 'Notes'" id="game-detail-panel-Notes" role="tabpanel" aria-labelledby="game-detail-tab-Notes" tabindex="0" class="space-y-6">
          <div>
            <div class="flex items-center justify-between mb-3">
              <h3 class="modal-label !mb-0">Notes</h3>
              <button
                v-if="!notesEditing"
                type="button"
                class="modal-btn"
                @click="notesEditing = true"
              >
                Edit
              </button>
              <button
                v-else
                type="button"
                class="modal-btn"
                @click="notesEditing = false"
              >
                Preview
              </button>
            </div>
            <div v-if="!notesEditing">
              <div
                v-if="notes.trim()"
                class="notes-markdown"
                v-html="notesHtml"
                @click="onNotesLinkClick"
              ></div>
              <div
                v-else
                class="rounded-lg p-4 text-sm"
                style="background: var(--bg-raised); border: 1px solid var(--border); color: var(--text-muted)"
              >
                <p class="mb-3">No notes yet. Track routes, choices, or progress for this game.</p>
                <button type="button" class="modal-btn" @click="notesEditing = true">
                  Start writing
                </button>
              </div>
            </div>
            <div v-else>
              <textarea
                v-model="notes"
                aria-label="Game notes"
                rows="10"
                placeholder="# Notes&#10;&#10;Track routes, choices, and progress here. Markdown is supported."
                class="modal-input w-full font-mono notes-editor"
              ></textarea>
              <p class="text-xs mt-2" style="color: var(--text-muted)">
                Markdown is supported. Changes save with Save changes.
              </p>
            </div>
          </div>

          <div class="min-w-0">
            <h3 class="modal-label">Links</h3>
            <form class="flex flex-wrap gap-2 mb-2" @submit.prevent="addNoteLink">
              <input v-model="newNoteLinkUrl" aria-label="Link URL" @input="noteLinkError = ''" placeholder="https://example.com/guide" class="modal-input flex-1 min-w-0" />
              <input v-model="newNoteLinkLabel" aria-label="Link label" placeholder="Label (optional)" maxlength="200" class="modal-input flex-1 min-w-0" />
              <button type="submit" class="modal-btn">Add link</button>
            </form>
            <p v-if="noteLinkError" class="text-xs mb-2" role="alert" style="color: var(--danger-text)">{{ noteLinkError }}</p>
            <p v-if="!noteLinks.length" class="text-xs" style="color: var(--text-muted)">No links added.</p>
            <ul v-else class="space-y-2 min-w-0">
              <li v-for="(link, index) in noteLinks" :key="link.url" class="flex items-center gap-2 min-w-0 rounded-lg p-2" style="background: var(--bg-raised); border: 1px solid var(--border)">
                <button type="button" class="flex-1 min-w-0 text-left" :title="link.url" @click="openNoteLink(link.url)">
                  <span class="block truncate text-sm" style="color: var(--text-primary)">{{ noteLinkLabel(link) }}</span>
                  <span class="block truncate text-xs" style="color: var(--text-muted)">{{ noteLinkHost(link) }}</span>
                </button>
                <button type="button" class="modal-btn !py-1 !text-xs" @click="noteLinks.splice(index, 1)">Remove</button>
              </li>
            </ul>
          </div>

          <div>
            <div class="flex items-center justify-between mb-3">
              <h3 class="modal-label !mb-0">Attachments</h3>
              <button
                type="button"
                class="modal-btn ui-action-btn disabled:opacity-50"
                :disabled="attachingFile"
                @click="attachFile"
              >
                {{ attachingFile ? "Attaching..." : "Attach file" }}
              </button>
            </div>
            <div
              v-if="loadingAttachments"
              class="text-xs"
              style="color: var(--text-muted)"
            >
              Loading attachments...
            </div>
            <p
              v-else-if="!attachments.length"
              class="text-xs"
              style="color: var(--text-muted)"
            >
              No files attached.
            </p>
            <ul v-else class="space-y-2">
              <li
                v-for="item in attachments"
                :key="item.name"
                class="flex items-center gap-2 rounded-lg p-2"
                style="background: var(--bg-raised); border: 1px solid var(--border)"
              >
                <button
                  type="button"
                  class="flex-1 min-w-0 text-left"
                  :title="`Open ${item.name}`"
                  @click="openAttachment(item.name)"
                >
                  <span class="block truncate text-sm" style="color: var(--text-primary)">{{ item.name }}</span>
                  <span class="block text-xs" style="color: var(--text-muted)">{{ formatAttachmentSize(item.size) }}</span>
                </button>
                <button
                  type="button"
                  class="modal-btn !py-1 !text-xs disabled:opacity-50"
                  :disabled="removingAttachment === item.name"
                  @click="removeAttachment(item.name)"
                >
                  {{ removingAttachment === item.name ? "Removing..." : "Remove" }}
                </button>
              </li>
            </ul>
          </div>
        </section>

        <section
          v-if="game && typeof game.id === 'number'"
          v-show="activeTab === 'Tools'"
          id="game-detail-panel-Tools"
          role="tabpanel"
          aria-labelledby="game-detail-tab-Tools"
          tabindex="0"
          class="space-y-6"
        >
          <p class="text-xs" style="color: var(--text-muted)">Changes here apply at once. They do not wait for Save changes.</p>
          <GameSavesSection :game-id="game.id" :active="isOpen && activeTab === 'Tools'" />
          <GameToolsTab v-if="toolEngine" :game-id="game.id" :engine="toolEngine" :active="isOpen && activeTab === 'Tools'" />
        </section>
        <section
          v-if="game && detailTabs.includes('Mods')"
          v-show="activeTab === 'Mods'"
          id="game-detail-panel-Mods"
          role="tabpanel"
          aria-labelledby="game-detail-tab-Mods"
          tabindex="0"
        >
          <GameModsTab
            :game-id="game.id"
            :game-version="game.version || ''"
            :open="isOpen"
            :active="isOpen && activeTab === 'Mods'"
            :is-running="!!isRunning"
            :seed="modSeed"
            :thread-supported="canDownloadUpdate"
            @summary="onModsSummary"
            @seed-used="modSeed = null"
            @get-from-thread="getModFromThread"
          />
        </section>
      </div>

      <div
        class="px-6 py-4"
        style="border-top: 1px solid var(--border); background: var(--bg-inset)"
      >
        <p
          v-if="updateCheckState.message"
          class="mb-3 rounded-md border px-3 py-2 text-xs"
          :style="
            updateCheckState.type === 'error'
              ? 'background: var(--danger-bg); border-color: var(--danger-border); color: var(--danger-text)'
              : 'background: var(--success-bg); border-color: var(--success-border); color: var(--success-text)'
          "
        >
          {{ updateCheckState.message }}
        </p>
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="ml-auto flex flex-wrap items-center justify-end gap-3">
            <template v-if="hasUnsavedChanges">
              <span class="text-xs" style="color: var(--text-muted)">{{ unsavedText }}</span>
              <button
                @click="save"
                :disabled="saving || !title.trim()"
                class="save-btn ui-action-btn disabled:opacity-50"
              >
                <IconDeviceFloppyFilled class="ui-action-icon" />
                {{ saving ? "Saving..." : "Save changes" }}
              </button>
            </template>
            <button
              @click="game && isCurrentlyWishlisted ? selectTab('Launch') : isRunning && game ? emit('stop', game.id) : launchGame()"
              :title="game && isCurrentlyWishlisted ? 'Choose an executable in the Launch tab' : isRunning ? 'Stop the game and all processes in its Wine prefix.' : 'Play game'"
              class="launch-btn footer-launch-btn ui-action-btn"
              :class="isCurrentlyWishlisted ? 'ui-setup-btn' : isRunning ? 'ui-stop-btn' : 'ui-play-btn'"
            >
              <IconDownload v-if="isCurrentlyWishlisted" class="ui-action-icon" aria-hidden="true" />
              <IconPlayerStopFilled v-else-if="isRunning" class="ui-action-icon" />
              <IconPlayerPlayFilled v-else class="ui-action-icon" />
              {{ game && isCurrentlyWishlisted ? 'Set up' : isRunning ? 'Stop' : 'Play' }}
            </button>
          </div>
        </div>
      </div>
    </div>
    <ScreenshotLightbox
      :images="galleryImages"
      :cover-game="coverGame"
      :start-index="lightboxIndex"
      @close="closeLightbox"
    />
    <TagColorPicker v-if="tagColorPicker" :key="tagColorPicker.tag" :tag="tagColorPicker.tag" :anchor="tagColorPicker.anchor" @close="tagColorPicker = null" />
  </div>
</template>

<style scoped>
.favorite-toggle { display: inline-flex; align-items: center; justify-content: center; min-width: 2.375rem; padding-inline: .5rem; color: var(--text-muted); }
.favorite-toggle--on { color: var(--rating-accent); border-color: color-mix(in srgb, var(--rating-accent) 45%, transparent); background: color-mix(in srgb, var(--rating-accent) 14%, transparent); }
.play-status-menu :deep(.menu-button-toggle) { border-color: var(--ui-status-border, var(--border)); background: var(--ui-status-bg, var(--bg-raised)); color: var(--ui-status-text, var(--text-secondary)); font-weight: 600; }
.play-status-menu :deep(.menu-button-toggle:hover:not(:disabled)) { border-color: var(--ui-status-text, var(--border-hover)); background: var(--ui-status-bg, var(--bg-overlay)); }
.header-popover-anchor { position: relative; }
.header-popover { position: absolute; z-index: 30; top: calc(100% + .3rem); padding: .5rem; min-width: 14rem; border: 1px solid var(--border); border-radius: .5rem; background: var(--bg-surface); box-shadow: 0 6px 20px #0003; }
.actions-popover { right: 0; }
.collection-popover { left: 0; max-height: 16rem; overflow-y: auto; width: 17rem; }
.popover-item { display: block; width: 100%; text-align: left; padding: .5rem; border-radius: .3rem; color: var(--text-primary); }
.popover-item:hover, .popover-item:focus-visible { background: var(--bg-overlay); }

.journal-panel {
  color: var(--text-primary);
}
.journal-empty {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 0.5rem;
  max-width: 34rem;
  padding: 1.5rem 0;
}
.journal-empty-icon {
  width: 1.5rem;
  height: 1.5rem;
  color: var(--text-muted);
}
.journal-empty-text {
  font-size: 0.875rem;
  color: var(--text-secondary);
}
.journal-before,
.journal-session {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px 16px;
  padding: 12px 0;
  border-bottom: 1px solid var(--border);
}
.journal-before {
  justify-content: space-between;
}
.journal-duration {
  margin-left: auto;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.journal-sessions {
  list-style: none;
  padding: 0;
}
.detail-header,
.detail-tabs {
  flex-shrink: 0;
  border-bottom: 1px solid var(--border);
}

.game-header {
  display: grid;
  grid-template-columns: 7rem minmax(0, 1fr);
  align-items: stretch;
  gap: 1.25rem;
  padding-right: 2.875rem;
}

/* The cover takes the full height of the text column, so its top edge lines up with the title row
   and its bottom edge with the action row. */
.game-info {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.game-title-row {
  display: flex;
  align-items: flex-start;
  gap: 0.75rem;
}

/* Square icon buttons, the same size as the close button next to them. */
.game-title-row .modal-toolbar-action {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 2.375rem;
  min-width: 0;
  padding: 0;
}

.game-developer {
  margin-top: 0.125rem;
  font-size: 0.875rem;
  color: var(--text-secondary);
  overflow-wrap: anywhere;
}

.game-badges,
.game-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}

.game-badges {
  margin-top: 0.75rem;
}
.series-badge {
  display: inline-flex;
  max-width: 16rem;
  gap: 0.25rem;
}

/* margin-top: auto keeps the action row on the bottom edge of the cover when the text is short. */
.game-actions {
  margin-top: auto;
  padding-top: 0.75rem;
}

/* Same top edge and gap as the favorite and actions buttons in the header. */
.detail-close {
  top: 1.25rem;
  right: 1.5rem;
}

.game-cover {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 7rem;
  min-height: 8.75rem;
  overflow: hidden;
  border: 1px solid var(--border);
  border-radius: 0.625rem;
  background: var(--bg-inset);
  color: var(--text-muted);
}

/* Out of flow, so the image's own size never makes the header taller than the text. */
.game-cover img {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.game-title {
  /* Centers the first line on the 2.375rem favorite and actions buttons. */
  padding-top: 0.3rem;
  font-size: 1.375rem;
  font-weight: 700;
  line-height: 1.3;
  color: var(--text-primary);
  overflow-wrap: anywhere;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.version-badge {
  background: var(--bg-raised);
  border: 1px solid var(--border);
  color: var(--text-secondary);
}

.update-badge {
  background: color-mix(in srgb, var(--warning-text) 12%, var(--bg-surface));
  border: 1px solid color-mix(in srgb, var(--warning-text) 35%, transparent);
  color: var(--warning-text);
}

.footer-launch-btn {
  justify-content: center;
  min-width: 6.5rem;
}

.detail-tabs {
  display: flex;
  gap: 1.5rem;
  overflow-x: auto;
  scrollbar-width: thin;
}

.detail-tab {
  flex-shrink: 0;
  padding: 0.875rem 0.25rem;
  border-bottom: 2px solid transparent;
  font-size: 0.875rem;
  font-weight: 600;
  color: var(--text-muted);
}

.detail-tab:hover {
  color: var(--text-primary);
}

/* Unsaved edits wait in this tab. Amber reads apart from the brand-coloured active tab. */
.detail-tab-dot {
  display: inline-block;
  width: 0.4375rem;
  height: 0.4375rem;
  margin-left: 0.375rem;
  border-radius: 9999px;
  background: var(--warning-text);
  vertical-align: 0.125rem;
}
/* Mods were turned off by a game update (not unsaved edits). */
.detail-tab-dot--mods { background: var(--brand); }

/* Launch tab: groups in one column, split by a thin rule. */
.launch-panel {
  display: flex;
  flex-direction: column;
  gap: 1.25rem;
}

.launch-group + .launch-group {
  border-top: 1px solid var(--border);
  padding-top: 1.25rem;
}

.launch-advanced-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 0.25rem 0.5rem;
  cursor: pointer;
  list-style: none;
  border-radius: 0.375rem;
}

.launch-advanced-summary::-webkit-details-marker {
  display: none;
}

.launch-advanced-summary:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}

.launch-advanced-chevron {
  width: 1rem;
  height: 1rem;
  align-self: center;
  flex-shrink: 0;
  color: var(--text-muted);
  transform: rotate(-90deg);
  transition: transform 0.15s ease;
}

.launch-advanced[open] .launch-advanced-chevron {
  transform: none;
}

.launch-advanced-state {
  font-size: 0.75rem;
  color: var(--text-muted);
}

@media (prefers-reduced-motion: reduce) {
  .launch-advanced-chevron {
    transition: none;
  }
}

/* A section heading with the quiet "saves at once" note on the right. */
.instant-save-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.25rem 0.75rem;
}

.instant-save-note {
  display: inline-flex;
  align-items: center;
  font-size: 0.75rem;
  color: var(--text-muted);
}

.instant-save-note [role="status"] {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  color: var(--success-text);
}

.instant-save-icon {
  width: 0.875rem;
  height: 0.875rem;
}

.detail-tab[aria-selected="true"] {
  border-bottom-color: var(--brand);
  color: var(--brand);
}

.detail-tab:focus-visible,
.launch-target-order-btn:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}

.detail-timestamps {
  display: flex;
  flex-wrap: wrap;
  gap: 0.25rem 1rem;
  font-size: 0.75rem;
  color: var(--text-muted);
}

.game-cover-button {
  cursor: pointer;
  padding: 0;
}

.game-cover-button:hover {
  border-color: var(--brand);
}

.game-cover-button:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}

.screenshot-strip {
  display: flex;
  gap: 0.5rem;
  height: 6rem;
  overflow-x: auto;
  overflow-y: hidden;
  padding-bottom: 0.25rem;
}

.screenshot-thumb-button {
  flex: 0 0 auto;
  height: 6rem;
  border-radius: 0.5rem;
  overflow: hidden;
  border: 1px solid var(--border);
  background: var(--bg-inset);
  padding: 0;
  cursor: pointer;
}

.screenshot-thumb-button:hover {
  border-color: var(--brand);
}

.screenshot-thumb-button:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}

.screenshot-thumb {
  height: 6rem;
  width: auto;
  display: block;
  object-fit: cover;
}

.screenshot-empty {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  height: 6rem;
  padding: 0.75rem;
  border-radius: 0.5rem;
  border: 1px dashed var(--border);
  background: var(--bg-inset);
}

@media (max-width: 640px) {
  /* The info column dissolves into the grid, so the action row can use the full width under the cover. */
  .game-header {
    grid-template-columns: 4.5rem minmax(0, 1fr);
    align-items: start;
    column-gap: 0.75rem;
    row-gap: 0;
    padding-right: 2.875rem;
  }

  .game-info {
    display: contents;
  }

  .game-info > * {
    grid-column: 2;
  }

  .game-cover {
    grid-row: 1 / span 3;
    width: 4.5rem;
    height: 6rem;
    min-height: 0;
  }

  .game-info > .game-actions {
    grid-column: 1 / -1;
    margin-right: -2.875rem;
  }

  .game-title {
    font-size: 1.125rem;
  }

}

.modal-content {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  box-shadow: var(--shadow-modal);
  contain: layout paint;
  will-change: transform, opacity;
}

.modal-scroll-body {
  contain: content;
  will-change: scroll-position;
}

/* Child components (series fields, launch commands) carry .detail-fields and
   use these field classes too. */
.modal-label,
.detail-fields :deep(.modal-label) {
  display: block;
  font-size: 0.75rem;
  font-weight: 500;
  color: var(--text-secondary);
  margin-bottom: 0.25rem;
}

.modal-input,
.detail-fields :deep(.modal-input) {
  min-width: 0;
  background: var(--bg-raised);
  border: 1px solid var(--border);
  border-radius: 0.5rem;
  padding: 0.5rem 0.75rem;
  font-size: 0.875rem;
  color: var(--text-primary);
  transition: all 0.15s ease;
}
.modal-input:focus,
.detail-fields :deep(.modal-input:focus) {
  outline: none;
  border-color: var(--brand);
  box-shadow: 0 0 0 3px var(--brand-glow);
}

.modal-btn,
.detail-fields :deep(.modal-btn) {
  background: var(--bg-overlay);
  border: 1px solid var(--border-hover);
  color: var(--text-primary);
  padding: 0.5rem 0.75rem;
  border-radius: 0.5rem;
  font-size: 0.75rem;
  font-weight: 500;
  transition: all 0.15s ease;
}
.modal-btn:hover,
.detail-fields :deep(.modal-btn:hover) {
  background: var(--border-hover);
}

.launch-target-panel {
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
  padding: 0.5rem;
  border: 1px solid var(--border);
  border-radius: 0.5rem;
  background: var(--bg-surface);
}

.launch-target-card {
  border: 1px solid var(--border);
  border-radius: 0.5rem;
  background: var(--bg-raised);
}

.sources-list {
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
}

.source-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem 0.75rem;
  padding: 0.5rem 0.75rem;
  border-radius: 0.5rem;
  border: 1px solid var(--border);
  background: var(--bg-raised);
}

.source-row-ignored {
  opacity: 0.8;
}

.source-row-main {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.45rem;
  min-width: 0;
}

.source-site-badge {
  display: inline-flex;
  align-items: center;
  padding: 0.15rem 0.5rem;
  border-radius: 9999px;
  font-size: 0.7rem;
  font-weight: 600;
  letter-spacing: 0.01em;
  background: var(--bg-overlay);
  border: 1px solid var(--border);
  color: var(--text-primary);
}

.source-link-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  max-width: 14rem;
  padding: 0.15rem 0.4rem;
  border-radius: 0.375rem;
  font-size: 0.75rem;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  color: var(--brand);
  background: transparent;
  border: 1px solid transparent;
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

.source-link-btn:hover {
  background: var(--bg-overlay);
  border-color: var(--border);
}

.source-link-btn:focus-visible,
.source-action-btn:focus-visible,
.ignored-sources-summary:focus-visible,
.field-reset-btn:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}

.source-rating {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  font-size: 0.75rem;
  font-weight: 600;
  color: var(--rating-accent);
}

.source-catalog-badge {
  font-size: 0.7rem;
  font-weight: 500;
  padding: 0.1rem 0.45rem;
  border-radius: 9999px;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  color: var(--text-muted);
}

.source-row-actions {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  margin-left: auto;
}

.source-primary-badge {
  display: inline-flex;
  align-items: center;
  padding: 0.2rem 0.55rem;
  border-radius: 9999px;
  font-size: 0.7rem;
  font-weight: 600;
  color: var(--brand);
  background: color-mix(in srgb, var(--brand) 14%, transparent);
  border: 1px solid color-mix(in srgb, var(--brand) 38%, transparent);
}

.source-action-btn {
  display: inline-flex;
  align-items: center;
  padding: 0.25rem 0.6rem;
  border-radius: 0.4rem;
  font-size: 0.72rem;
  font-weight: 500;
  color: var(--text-primary);
  background: var(--bg-overlay);
  border: 1px solid var(--border-hover);
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

.source-action-btn:hover:not(:disabled) {
  background: var(--border-hover);
}

.source-action-subtle {
  color: var(--text-secondary);
  background: transparent;
  border-color: var(--border);
}

.source-action-subtle:hover:not(:disabled) {
  color: var(--text-primary);
  background: var(--bg-overlay);
}

.source-action-btn:disabled,
.field-reset-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.ignored-sources-disclosure {
  border-radius: 0.5rem;
  border: 1px dashed var(--border);
  padding: 0.45rem 0.65rem;
  background: var(--bg-inset, var(--bg-surface));
}

.ignored-sources-summary {
  cursor: pointer;
  font-size: 0.75rem;
  font-weight: 500;
  color: var(--text-secondary);
  list-style: none;
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  border-radius: 0.25rem;
}

.ignored-sources-summary::-webkit-details-marker {
  display: none;
}

.ignored-sources-summary::before {
  content: "▸";
  font-size: 0.7rem;
  color: var(--text-muted);
  transition: transform 0.15s ease;
}

.ignored-sources-disclosure[open] > .ignored-sources-summary::before {
  transform: rotate(90deg);
}

.field-label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  margin-bottom: 0.25rem;
}

.field-reset-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  padding: 0.12rem 0.45rem;
  border-radius: 0.375rem;
  font-size: 0.7rem;
  font-weight: 500;
  color: var(--text-secondary);
  background: var(--bg-raised);
  border: 1px solid var(--border);
  transition: color 0.15s ease, background-color 0.15s ease, border-color 0.15s ease;
}

.field-reset-btn:hover:not(:disabled) {
  color: var(--brand);
  border-color: color-mix(in srgb, var(--brand) 50%, var(--border));
  background: var(--bg-overlay);
}

.launch-target-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  min-height: 3.25rem;
  padding: 0.55rem 0.6rem;
}

.launch-target-main {
  min-width: 0;
  flex: 1;
}

.launch-target-form {
  display: grid;
  grid-template-columns: minmax(8rem, 0.8fr) minmax(14rem, 1.6fr);
  gap: 0.6rem;
  padding: 0.65rem;
}

.launch-target-field {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 0.25rem;
}

.launch-target-field-label {
  font-size: 0.7rem;
  color: var(--text-secondary);
}

.launch-target-field-path {
  min-width: 0;
}

.launch-target-path-input {
  display: flex;
  min-width: 0;
  gap: 0.4rem;
}

.launch-target-form-actions {
  grid-column: 1 / -1;
  display: flex;
  justify-content: flex-end;
  gap: 0.4rem;
}

.launch-target-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 0.8rem;
  font-weight: 600;
  color: var(--text-primary);
}

.launch-target-path,
.launch-target-empty {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: monospace;
  font-size: 0.75rem;
  color: var(--text-muted);
}

.launch-target-empty {
  padding: 0.4rem 0.6rem;
}

.launch-target-actions {
  display: flex;
  align-items: center;
  gap: 0.35rem;
  flex-shrink: 0;
}

.launch-target-action,
.launch-target-order-btn,
.launch-target-add-button {
  background: var(--bg-overlay);
  border: 1px solid var(--border-hover);
  color: var(--text-primary);
  border-radius: 0.45rem;
  font-size: 0.75rem;
  font-weight: 500;
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}

.launch-target-action {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  min-height: 2rem;
  padding: 0.4rem 0.6rem;
}

.launch-target-order-actions {
  display: flex;
  gap: 0.25rem;
}

.launch-target-order-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 2rem;
  padding: 0.35rem 0.45rem;
  color: var(--text-secondary);
}

.launch-target-add-button {
  align-self: flex-start;
  min-height: 2rem;
  padding: 0.4rem 0.65rem;
  color: var(--text-secondary);
}

.launch-target-action:hover:not(:disabled),
.launch-target-order-btn:hover:not(:disabled),
.launch-target-add-button:hover:not(:disabled) {
  background: var(--border-hover);
  color: var(--text-primary);
}

.launch-target-action.ui-play-btn,
.launch-target-action.ui-play-btn:hover:not(:disabled) {
  background: var(--play);
  border-color: var(--play);
  color: var(--on-play);
}

@media (max-width: 768px) {
  .launch-target-row {
    flex-direction: column;
    align-items: stretch;
  }

  .launch-target-form {
    grid-template-columns: 1fr;
  }

  .launch-target-actions {
    justify-content: flex-start;
    flex-wrap: wrap;
  }

  .launch-target-form-actions {
    justify-content: flex-start;
  }
}

.summary-card {
  background: var(--bg-raised);
  border: 1px solid var(--border);
  border-radius: 0.625rem;
  padding: 0.75rem 0.875rem;
}

.summary-label {
  margin: 0;
  font-size: 0.75rem;
  color: var(--text-secondary);
}

.summary-value {
  margin: 0.25rem 0 0;
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  font-size: 0.875rem;
  font-weight: 600;
  color: var(--text-primary);
}

.summary-star {
  width: 0.85rem;
  height: 0.85rem;
  color: var(--rating-accent);
  flex-shrink: 0;
}

.summary-subtext {
  margin: 0.2rem 0 0;
  font-size: 0.75rem;
  color: var(--text-secondary);
}

.rating-label {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  flex-shrink: 0;
  font-size: 0.75rem;
}

.identity-badge {
  display: inline-flex;
  align-items: center;
  min-height: 1.75rem;
  line-height: 1;
  gap: 0.35rem;
  border-radius: 0.5rem;
  padding: 0.3rem 0.55rem;
  font-size: 0.75rem;
  font-weight: 600;
}

.engine-select {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  min-height: 2.375rem;
  padding-top: 0.375rem;
  padding-bottom: 0.375rem;
  text-align: left;
}

.engine-select .identity-badge {
  padding: 0.25rem 0.5rem;
}

.engine-menu {
  position: absolute;
  z-index: 20;
  top: calc(100% + 0.5rem);
  left: 0;
  right: 0;
  max-height: 16rem;
  overflow-y: auto;
  border: 1px solid var(--border-hover);
  border-radius: 0.75rem;
  background: var(--bg-surface);
  box-shadow: var(--shadow-card);
  padding: 0.4rem;
}

.engine-menu-item {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  border-radius: 0.5rem;
  padding: 0.4rem;
}

.engine-menu-item:hover {
  background: var(--bg-raised);
}

.modal-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
}

.modal-toolbar-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}

.modal-toolbar-group--end {
  margin-left: auto;
}

.modal-toolbar-action,
.footer-action {
  background: var(--bg-raised);
  border: 1px solid var(--border);
  border-radius: 0.5rem;
  min-height: 2.375rem;
  padding: 0.5rem 0.75rem;
  font-size: 0.75rem;
  font-weight: 500;
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}

.modal-toolbar-action:hover:not(:disabled),
.footer-action:hover:not(:disabled) {
  background: var(--bg-overlay);
  border-color: var(--border-hover);
}

.modal-toolbar-action:disabled,
.footer-action:disabled {
  opacity: 0.6;
}

.modal-close-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 2.375rem;
  height: 2.375rem;
  border-radius: 0.5rem;
}

.collection-chip {
  display: inline-flex;
  align-items: center;
  min-height: 1.75rem;
  line-height: 1;
  padding: 0.3rem 0.55rem;
  border: 1px dashed var(--border-hover);
  border-radius: 0.5rem;
  background: transparent;
  color: var(--text-secondary);
  font-size: 0.75rem;
  font-weight: 600;
  transition: background-color 0.15s ease, color 0.15s ease,
    border-color 0.15s ease;
}
.collection-chip:hover {
  background: var(--bg-overlay);
  color: var(--text-primary);
}
.collection-chip:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.collection-chip-active {
  background: var(--brand-glow);
  border-style: solid;
  border-color: color-mix(in srgb, var(--brand) 40%, transparent);
  color: var(--brand);
}
.collection-chip-active:hover {
  background: var(--brand-glow);
  color: var(--brand);
}

.launch-btn,
.save-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.5rem;
  border-radius: 0.5rem;
  min-height: 2.375rem;
  padding: 0.5rem 1rem;
  font-size: 0.875rem;
  font-weight: 600;
  transition: background-color 0.15s ease, border-color 0.15s ease, box-shadow 0.15s ease;
}

.launch-btn.ui-play-btn {
  border: 1px solid var(--play);
}

.save-btn {
  background: var(--brand);
  border: 1px solid var(--brand);
  box-shadow: var(--shadow-brand);
  color: var(--on-brand);
}

.line-clamp-2 {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.notes-editor {
  min-height: 12rem;
  resize: vertical;
}

.notes-markdown {
  color: var(--text-primary);
  background: var(--bg-raised);
  border: 1px solid var(--border);
  border-radius: 0.625rem;
  padding: 1rem 1.25rem;
  max-height: 24rem;
  overflow-y: auto;
  line-height: 1.6;
  font-size: 0.875rem;
  overflow-wrap: anywhere;
}

.notes-markdown :deep(h1),
.notes-markdown :deep(h2),
.notes-markdown :deep(h3),
.notes-markdown :deep(h4) {
  color: var(--text-primary);
  font-weight: 700;
  margin: 1rem 0 0.5rem;
  line-height: 1.3;
}

.notes-markdown :deep(h1:first-child),
.notes-markdown :deep(h2:first-child),
.notes-markdown :deep(h3:first-child),
.notes-markdown :deep(p:first-child),
.notes-markdown :deep(ul:first-child),
.notes-markdown :deep(ol:first-child) {
  margin-top: 0;
}

.notes-markdown :deep(h1) { font-size: 1.25rem; }
.notes-markdown :deep(h2) {
  font-size: 1.125rem;
  border-bottom: 1px solid var(--border);
  padding-bottom: 0.25rem;
}
.notes-markdown :deep(h3) { font-size: 1rem; }

.notes-markdown :deep(p) {
  margin: 0.5rem 0;
  color: var(--text-primary);
}

.notes-markdown :deep(ul) {
  list-style-type: disc;
  margin: 0.5rem 0 0.5rem 1.5rem;
}

.notes-markdown :deep(ol) {
  list-style-type: decimal;
  margin: 0.5rem 0 0.5rem 1.5rem;
}

.notes-markdown :deep(li) { margin-bottom: 0.25rem; }
.notes-markdown :deep(li::marker) { color: var(--text-muted); }

.notes-markdown :deep(a) {
  color: var(--brand);
  text-decoration: underline;
  text-underline-offset: 2px;
}

.notes-markdown :deep(a:hover) { filter: brightness(1.2); }

.notes-markdown :deep(code) {
  background: var(--bg-overlay);
  border: 1px solid var(--border);
  padding: 0.1rem 0.3rem;
  border-radius: 4px;
  font-family: monospace;
  font-size: 0.85em;
  color: var(--text-primary);
}

.notes-markdown :deep(pre) {
  background: var(--bg-inset);
  border: 1px solid var(--border);
  padding: 1rem;
  border-radius: 8px;
  overflow-x: auto;
  margin: 0.75rem 0;
}

.notes-markdown :deep(pre code) {
  background: transparent;
  border: none;
  padding: 0;
}

.notes-markdown :deep(blockquote) {
  border-left: 2px solid var(--brand);
  padding-left: 0.75rem;
  margin: 0.75rem 0;
  color: var(--text-secondary);
}

.notes-markdown :deep(table) {
  width: 100%;
  border-collapse: collapse;
  margin: 0.75rem 0;
  font-size: 0.8125rem;
}

.notes-markdown :deep(th),
.notes-markdown :deep(td) {
  border: 1px solid var(--border);
  padding: 0.4rem 0.6rem;
  text-align: left;
}

.notes-markdown :deep(th) {
  background: var(--bg-overlay);
  color: var(--text-primary);
  font-weight: 600;
}

.notes-markdown :deep(td) { color: var(--text-secondary); }

.notes-markdown :deep(hr) {
  border: none;
  border-top: 1px solid var(--border);
  margin: 1rem 0;
}

.notes-markdown :deep(img) { max-width: 100%; }
</style>
