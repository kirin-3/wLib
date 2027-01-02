<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { useKeptScroll, useKeptValue, usePageResume } from "../composables/usePageResume";
import { keepValue } from "../utils/pageResume";
import { refreshEventGameIds } from "../utils/libraryRefresh";
import { useSitesOff } from "../composables/useSitesOff";
import {
  emptyFilterSet,
  type LibraryFilterSet,
  type SourceMatch,
  type TagMatch,
} from "../utils/libraryFilters";
import {
  MAX_FILTER_GROUPS,
  activeFilterGroupCount,
  addFilterGroup,
  buildFilterChipUnits,
  clampSelectedGroup,
  cloneFilterSet,
  deleteFilterGroup,
  effectiveFilterGroups,
  filterGroupsHaveRules,
  gameMatchesFilterGroups,
  removeChipInFilterGroups,
  type GroupFilterChip,
} from "../utils/libraryFilterGroups";
import { onRadioGroupKeydown } from "../utils/radioGroup";
import { confirmAction, confirmThreeWay } from "../utils/confirm";
import { addLeaveGuard } from "../utils/leaveGuard";
import {
  addSmartEditGroup,
  buildPresetFromEditState,
  deleteSmartEditGroup,
  removeSmartEditChip,
  restoreParkedUserFilters,
  selectSmartEditGroup,
  selectedSmartEditGroup,
  smartCollectionEditCanSave,
  smartCollectionEditHasChanges,
  renameSmartCollectionEditSeries,
  startSmartCollectionEditState,
  type SmartCollectionEditState,
} from "../utils/smartCollectionEdit";
import { countGamesWithoutRatingData, formatUnratedExcludedNote } from "../utils/libraryRating";
import {
  installPillDisplay,
  isQuickFilterLocked,
  ownershipPillDisplay,
  pinnedTagKeysWithLocked,
  ratingPillDisplay,
  sourceIssuePillDisplay,
  statusPillDisplay,
  threadStatePillDisplay,
  triStatePillDisplay,
} from "../utils/smartCollectionDisplay";
import { controllerFocusText, refreshControllerHints, useControllerActions } from "../utils/controllerActions";
import { createLaunchGuard, focusedGameActionHint, stopGameConfirmOptions } from "../utils/libraryLaunchGuard";
import { bulkRemoveWithHiddenConfirmOptions, summarizeLibrarySelection } from "../utils/librarySelectionSummary";
import {
  describeLibraryNoResults,
  getEffectiveLaunchTargets,
  libraryDisplayState,
  type EffectiveLaunchTarget,
} from "../utils/libraryGames";
import { discoverSession } from "../utils/discoverView";
import { dropFilter, filterMessage, focusIsFree, handOverFilter, libraryFilterSet, takeFilter, type FilterLink } from "../utils/filterLinks";
import {
  NO_SERIES_FILTER,
  renameSeriesFilterValue,
  seriesFilterKey,
  seriesFilterOptions,
  seriesJoinTarget,
  seriesNameError,
} from "../utils/series";
import ContextMenu, { type ContextMenuItem } from "../components/ContextMenu.vue";
import GameCard from "../components/library/GameCard.vue";
import { cardsNeedOriginals } from "../utils/gameCover";
import { followGlide } from "../utils/scrollGlide";
import GameRow from "../components/library/GameRow.vue";
import LibraryViewMenu from "../components/library/LibraryViewMenu.vue";
import { runningGameIds, refreshRunningGames } from "../composables/useRunningGames";
import { onScopeDispose, ref, shallowRef, useTemplateRef, computed, nextTick, onMounted, onUnmounted, toRaw, watch } from "vue";
import { useEventListener } from "../composables/useEventListener";
import { openModalCount, takeDropFor, useLibraryDropHost } from "../composables/useNativeDrop";
import { showDroppedScreenshots, whileAddingDropped } from "../composables/useOwnScreenshots";
import { DROP_MESSAGES, type DropSurface } from "../utils/nativeDrop";
import { gamesStore } from "../composables/useGamesStore";
import {
  FOCUS_HOLD_MS,
  createFirstFrame,
  gridColumnCount,
  keptLibraryWindow,
  measuredPitch,
  nextMetrics,
  renderWindow,
  sameWindow,
  showsOtherGames,
  type RenderWindow,
  type WindowMetrics,
  type WindowView,
} from "../utils/libraryWindow";
import {
  formatStickyContextSummary,
  shouldShowStickyContext,
  stickyScrollPaddingTop,
} from "../utils/libraryStickyContext";
import { tvModeActive } from "../utils/tvMode";
import { toCssPx } from "../utils/interfaceScalePreference";
import TagColorPicker from "../components/TagColorPicker.vue";
import FilterPill from "../components/FilterPill.vue";
import { colorForTag, loadTagColors } from "../utils/tagColors";
import { onBeforeRouteLeave, useRoute, useRouter } from "vue-router";
import {
  IconArchive,
  IconBan,
  IconCheck,
  IconChevronDown,
  IconCircleCheck,
  IconPlayerPause,
  IconProgress,
  IconArrowDown,
  IconArrowLeft,
  IconArrowUp,
  IconCircleDot,
  IconClock,
  IconHistory,
  IconColumns2Filled,
  IconDeviceGamepad2,
  IconDeviceGamepad2Filled,
  IconDots,
  IconFilterFilled,
  IconLibraryPlus,
  IconLayoutGridFilled,
  IconPanoramaHorizontalFilled,
  IconLayoutListFilled,
  IconFolderPlus,
  IconPlus,
  IconLink,
  IconSparkles,
  IconZoom,
  IconHeartFilled,
  IconListCheck,
  IconDice5,
  IconLock,
  IconTrash,
  IconX,
  IconAlertTriangle,
  IconRefresh,
  IconRefreshOff,
  IconChevronRight,
  IconCompass,
  IconExternalLink,
  IconFileImport,
  IconPuzzle,
} from "@tabler/icons-vue";
import { api, onWebviewReady } from "../services/api";
import type { AddGameExtra, CatalogMatchSelection, CompanionTool, GameRecord, LaunchMode, OwnershipReviewCandidate, OwnScreenshotsResponse, PersonalBookmark, StoreLink } from "../services/api";
import AddGameModal from "../components/modals/AddGameModal.vue";
import OwnershipReviewDialog from "../components/modals/OwnershipReviewDialog.vue";
import { useOnboarding } from "../composables/useOnboarding";
import { ownershipReviewBannerSummary } from "../utils/ownershipReview";
import {
  ADD_GAME_FAILED,
  addedGameMessage,
  addGameErrorFromResult,
  type AddedGameHiddenBy,
  type AddGameError,
} from "../utils/addGameForm";
import ImportFolderModal from "../components/modals/ImportFolderModal.vue";
import GameDetailModal from "../components/modals/GameDetailModal.vue";
import type { ModSeed } from "../components/GameModsTab.vue";
import MenuButton, { type MenuButtonItem } from "../components/MenuButton.vue";
import {
  getPlayStatusOptions,
  normalizePlayStatus,
} from "../utils/playStatus";
import {
  DEFAULT_FILTER_SECTIONS,
  DEFAULT_LIBRARY_VIEW_STATE,
  buildFilterPresetFromGroups,
  hasStatusFilter,
  loadSmartCollections,
  normalizeActiveCollection,
  normalizeLibraryViewState,
  readPresetsForSave,
  restoreSavedLibraryViewState,
  saveLibraryViewState,
  toggleStatusFilter,
  toggleSortState,
  chooseSortField,
  LIST_ONLY_SORT_FIELDS,
  SORT_FIELD_LABELS,
  sortOrderLabel,
  sortOrderPhrase,
  VALID_SORT_FIELDS,
  type CollectionTabKind,
  type SmartCollection,
  type SortState,
  type FilterCollection,
  type FilterInstallState,
  type FilterMinRating,
  type FilterSections,
  type SourceIssueFilter,
  SOURCE_ISSUE_FILTER_LABELS,
  SOURCE_ISSUE_FILTER_GROUPS,
  SOURCE_ISSUE_FILTER_VALUES,
  type ThreadStateFilter,
  THREAD_STATE_FILTER_LABELS,
  THREAD_STATE_FILTER_VALUES,
  type LayoutMode,
  type CardSize,
  type LibraryFilterPreset,
  type LibraryViewState,
  type FilterOwnership,
  type SortDir,
  type SortField,
  QUICK_FILTER_LABELS,
} from "../utils/libraryViewState";
import { loadPlatformCapabilities } from "../utils/platformCapabilities";
import { filtersPaneMode, libraryFiltersPaneOpen } from "../utils/navLayout";
import { useWindowCssWidth } from "../utils/windowWidth";
import { dismissToast, notify, notifyError, notifyUndo } from "../utils/toast";
import {
  approveItems,
  formatApproveOutcome,
  formatUndoOutcome,
  reviewButtonLabel,
  reviewEntries,
  withoutCandidate,
  withoutGame,
  type MatchReviewEntry,
} from "../utils/matchReview";
import {
  addTagCsv, applyBulkGameMatches, blockNetworkSnapshot, checksSnapshot, engineSnapshot, findLinksNothingMessage, formatMigrateToast, isAutoApplyMatch, launchModeApplicable, launchModeSnapshot,
  noInternetOnApplicable, removeTagCsv, runBulk, runBulkSaveBackup, runtimeSnapshot, sandboxSnapshot, statusSnapshot, tagsSnapshot,
  versionSnapshot, wineApplicable, type FindLinksCatalogState, type GameMatchApplyEntry,
} from "../utils/bulkActions";
import BulkActionBar from "../components/BulkActionBar.vue";
import FindLinksReviewDialog, {
  type FindLinksReviewEntry,
  type FindLinksReviewSelection,
} from "../components/FindLinksReviewDialog.vue";
import { chunkArray, defaultSelection, folderNameFromExePath } from "../utils/gameMatch";
import { isEngine } from "../utils/engines";
import BulkWineDialog, { type WineChoice } from "../components/BulkWineDialog.vue";
import { isPendingRemoval, scheduleRemoval } from "../utils/pendingRemovals";
import { isPendingUninstallRemoval, scheduleUninstall, withPendingUninstall } from "../utils/pendingUninstalls";
import UninstallDialog from "../components/UninstallDialog.vue";
import MoveGameDialog from "../components/MoveGameDialog.vue";
import TText from "../components/TText.vue";
import WebMediaDialog from "../components/WebMediaDialog.vue";
import { useWebMediaConversion } from "../composables/useWebMediaConversion";
import { WEB_MEDIA_CONVERTING, WEB_MEDIA_UNSUPPORTED } from "../utils/webMedia";
import type { LaunchGameResponse, WebMediaInfo } from "../services/api";
import MoveQueuePanel from "../components/library/MoveQueuePanel.vue";
import { useGameMoves } from "../composables/useGameMoves";
import type { UninstallOptions } from "../services/api";
import { useLibrarySelection } from "../composables/useLibrarySelection";
import { modalStack, useModalKeyboard } from "../utils/modalKeyboard";
import { isSearchShortcut } from "../utils/searchShortcut";
import { sandboxLaunchError } from "../utils/sandbox";
import { localeEmulatorLaunchError } from "../utils/localeEmulator";
import { launchCommandLaunchError } from "../utils/launchCommands";
import { randomPickPool } from "../utils/randomPick";
import RandomPickDialog from "../components/library/RandomPickDialog.vue";
import { offerGamePart } from "../utils/gamePartOffer";
import { openInstallArchive } from "../utils/installArchive";
import {
  LIBRARY_SOURCES,
  librarySourceOptions,
  keptTagFilterOptions,
  countUntaggedGames,
  NO_TAGS_FILTER,
  tagFilterLabel,
  compareLibraryGames,
  gameFolder,
  gameOwnership,
  formatLibrarySummary,
  gameTags,
  hasAvailableUpdate,
  isInstalled,
  isUpdateSkipped,
  isWishlisted,
  OWNERSHIP_LABELS,
  OWNERSHIP_VALUES,
  matchesGameSearch,
  engineFilterKey,
  toggleExcludedFilterValue,
  toggleIncludedFilterValue,
  orderTagOptions,
  tagFilterKey,
} from "../utils/libraryGames";

interface UpdateNotice {
  type: "" | "success" | "error";
  message: string;
}

interface ModalUpdateState extends UpdateNotice {
  running: boolean;
}

import { downloadSites, normalizeLcThreadUrl } from "../utils/lewdcorner";
import { hasCheckSource } from "../utils/gameSources";
import { extensionGameId, readStoreLinks, gamePage } from "../utils/storeLinks";
import { copyLink } from "../utils/copyLink";
import { launchNoticeMessage } from "../utils/webPlayer";
import { updateCheckRunning } from "../composables/useUpdateCheckState";
import { updateCheckErrorText } from "../utils/updateCheck";
import { useUpdateDownloads } from "../composables/useUpdateDownloads";
import { formatFixed, t, tCountPlain } from "../i18n";
import { awaitsSeedAnswer, gameDownloadStatus } from "../utils/downloadQueue";
import { downloadReviewIds, openDownloadReview } from "../utils/downloadReview";
import { resolveLibraryUpdateAction } from "../utils/libraryUpdateAction";
import {
  LIBRARY_FIRST_RUN_LEAD,
  LIBRARY_FIRST_RUN_LOCAL_NOTE,
  LIBRARY_FIRST_RUN_OPTIONAL_HEADING,
  libraryFirstRunActions,
  type LibraryFirstRunActionId,
} from "../utils/libraryFirstRun";

interface AddGamePayload {
  catalog_match?: CatalogMatchSelection;
  links?: (StoreLink | string)[];
  personal_bookmarks?: PersonalBookmark[];
  title: string;
  original_title?: string;
  exe_path: string;
  ownership?: Exclude<FilterOwnership, "">;
  f95_url?: string;
  lc_url?: string;
  lc_dismissed?: string;
  thread_completed?: boolean;
  thread_onhold?: boolean;
  thread_states_seen_at?: string;
  thread_abandoned?: boolean;
  version?: string;
  cover_image?: string;
  tags?: string;
  rating?: string;
  developer?: string;
  engine?: string;
  launch_mode?: LaunchMode;
  command_line_args?: string;
  screenshots?: string[];
  cleared_fields?: AddGameExtra["cleared_fields"];
  request_id?: string;
  entered_identities?: string[];
  site_tags?: string[];
  dropped_cover_stage?: string;
  collections?: string[];
}

interface PlaytimeTickDetail {
  gameId?: number;
  delta?: number;
  isFinal?: boolean;
  lastPlayedVersion?: string;
  sessionId?: number;
}

const readQueryValue = (value: unknown): string => {
  if (Array.isArray(value)) {
    return typeof value[0] === "string" ? value[0] : "";
  }
  return typeof value === "string" ? value : "";
};

const route = useRoute();
const router = useRouter();
// Shared with the other views. The list is shallow: change a game with
// gamesStore.patch(), never by editing the object.
const games = gamesStore.games;
const hasGames = computed(() => games.value.length > 0);
const gamesLoaded = gamesStore.loaded;
const loadError = ref<string | null>(null);
// The bridge's reason for the failed load, when it gave one.
const loadErrorCause = gamesStore.error;
const displayState = computed(() => libraryDisplayState(gamesLoaded.value, loadError.value, games.value.length, filteredGames.value.length));
const customStatuses = ref<string[]>([]);
// True once Settings has answered, so the custom status list is authoritative.
const customStatusesLoaded = ref(false);
const catalogEnabled = ref(false);
// Sites turned off in Settings: no update source, no filter option.
const sitesOff = useSitesOff();
const canCheckGame = (game: GameRecord) => hasCheckSource(game, sitesOff.value);
const sourceOptions = computed(() =>
  librarySourceOptions(sitesOff.value, [...paneFilterSources.value, ...paneFilterExcludedSources.value]),
);
const lcPlus = ref(false);
const updateDownloads = useUpdateDownloads();
// User-defined manual collections and smart collections shown as tabs; activeCollection "" means "All".
const userCollections = ref<string[]>([]);
const collectionsLoaded = ref(false);
const activeCollection = ref(DEFAULT_LIBRARY_VIEW_STATE.activeCollection);
const activeCollectionKind = ref<CollectionTabKind>(DEFAULT_LIBRARY_VIEW_STATE.activeCollectionKind);
const tabSort = ref<SortState | null>(null);
const newCollectionName = ref("");
const showNewCollectionInline = ref(false);
const createCollectionKind = ref<CollectionTabKind>("manual");
const collectionError = ref("");
const renamingCollection = ref<{ name: string; kind: CollectionTabKind } | null>(null);
const renameCollectionDraft = ref("");
const newCollectionInput = useTemplateRef<HTMLInputElement>("newCollectionInput");
const addCollectionButton = useTemplateRef<HTMLButtonElement>("addCollectionButton");
const collectionTabsElement = useTemplateRef<HTMLElement>("collectionTabsElement");
const createCollectionMenu = ref<{ x: number; y: number } | null>(null);
const createCollectionMenuElement = useTemplateRef<HTMLElement>("createCollectionMenuElement");
const collectionTabMenu = ref<{ name: string; kind: CollectionTabKind; x: number; y: number } | null>(null);
const collectionTabMenuElement = useTemplateRef<HTMLElement>("collectionTabMenuElement");
// Stored smart collections (`library_filter_presets` setting).
const savedPresets = ref<LibraryFilterPreset[]>([]);
const smartCollections = computed<SmartCollection[]>(() => loadSmartCollections(savedPresets.value));
const activeSmartCollection = computed<SmartCollection | null>(() => {
  if (activeCollectionKind.value !== "smart" || !activeCollection.value) return null;
  const key = activeCollection.value.toLowerCase();
  return smartCollections.value.find((entry) => entry.name.toLowerCase() === key) ?? null;
});
// True once Settings has answered, so a save can't treat "not loaded" as empty.
const presetsLoaded = ref(false);
const newPresetName = ref("");
const presetError = ref("");
// "Save as smart collection" in the active-filter chip row opens an inline name field.
const savePresetOpen = ref(false);
const savePresetButton = useTemplateRef<HTMLButtonElement>("savePresetButton");
const savePresetInput = useTemplateRef<HTMLInputElement>("savePresetInput");
// Smart collection edit mode: a draft that replaces the user's filters in the
// pane and chip row without touching the persisted user filter refs.
const smartEdit = ref<SmartCollectionEditState | null>(null);
const smartEditDirty = computed(() => !!smartEdit.value && smartCollectionEditHasChanges(smartEdit.value));
const smartEditCanSave = computed(() => !!smartEdit.value && smartCollectionEditCanSave(smartEdit.value));
const smartEditError = ref("");
const smartEditSaveAsNewOpen = ref(false);
const smartEditNewName = ref("");
const smartEditSaveAsNewInput = useTemplateRef<HTMLInputElement>("smartEditSaveAsNewInput");
const smartEditSaveAsNewButton = useTemplateRef<HTMLButtonElement>("smartEditSaveAsNewButton");
const showAddModal = ref(false);
const showImportModal = ref(false);
const showDetailModal = ref(false);
interface DroppedCover { stageId: string; previewUrl: string; name: string }
const detailModal = ref<{
  requestClose: (options?: { force?: boolean; beforeClose?: () => Promise<boolean> }) => Promise<boolean>;
  showTab: (tab: "Mods", seed?: ModSeed | null) => void;
  useDroppedCover: (cover: DroppedCover & { gameId: number }) => boolean;
} | null>(null);
const addModal = useTemplateRef<{
  acceptsDrops: () => boolean;
  hasGameFile: () => boolean;
  useDroppedFile: (path: string) => boolean;
  useDroppedCover: (cover: DroppedCover) => boolean;
}>("addModal");
const importModal = useTemplateRef<{
  acceptsDroppedFolder: () => boolean;
  useDroppedFolder: (path: string) => boolean;
}>("importModal");
const selectedGame = ref<GameRecord | null>(null);
const openLaunchTargetMenuId = ref<number | null>(null);
const searchInput = useTemplateRef<HTMLInputElement>("searchInput");
const tagSearchQuery = ref("");
const markingUpdatedIds = ref(new Set<number>());
const contextMenu = ref<{ game: GameRecord; x: number; y: number } | null>(
  null,
);
const contextMenuElement = useTemplateRef<HTMLElement>("contextMenuElement");
const contextTools = ref<CompanionTool[]>([]);
let contextToolsRequest = 0;
const loadingCompanionId = ref<number | null>(null);
const launchContextTool = async (tool: CompanionTool) => {
  const game = contextMenu.value?.game;
  if (!game || loadingCompanionId.value !== null) return;
  loadingCompanionId.value = tool.id;
  try {
    const result = await api.launchCompanionTool(game.id, tool.id);
    if (!result.success) notifyError(t("library.launch.tool_failed", { name: tool.name }) + `\n\n${result.error || t("frame.unknown_error")}`);
    else closeContextMenu();
  } catch (cause) { notifyError(t("library.failed_to_launch", { tool: tool.name, reason: String(cause) })); }
  finally { loadingCompanionId.value = null; }
};
const loadContextTools = async (gameId: number) => {
  const request = ++contextToolsRequest;
  contextTools.value = [];
  if (!runningGameIds.value.has(gameId)) return;
  try {
    const capabilities = await loadPlatformCapabilities();
    if (!capabilities.companion_tools || request !== contextToolsRequest) return;
    const result = await api.listLaunchableCompanionTools(gameId);
    if (request !== contextToolsRequest || contextMenu.value?.game.id !== gameId || !runningGameIds.value.has(gameId)) return;
    contextTools.value = result.success ? result.tools || [] : [];
    await nextTick();
    if (request === contextToolsRequest && contextMenu.value && contextMenuElement.value) {
      contextMenu.value.y = Math.max(8, Math.min(contextMenu.value.y, window.innerHeight - contextMenuElement.value.getBoundingClientRect().height - 8));
    }
  } catch (cause) { console.error("Could not load custom tools", cause); }
};
// "actions" is the button list; "collections" switches the body to the
// membership checklist so no second popup needs positioning.
const contextMenuView = ref<"actions" | "collections">("actions");
const contextNewCollectionName = ref("");
const contextNewCollectionError = ref("");
let contextMenuTrigger: HTMLElement | null = null;

const tableColumns: Array<{ id: string; sortKey?: SortField; label: string; class?: string }> = [
  { id: "title", sortKey: "title", label: t("library.column.title"), class: "col-title" },
  { id: "version", sortKey: "version", label: t("library.column.version"), class: "col-version" },
  { id: "play_status", sortKey: "play_status", label: t("library.column.status"), class: "col-status" },
  { id: "state", label: t("library.column.state"), class: "col-state" },
  { id: "engine", sortKey: "engine", label: t("library.column.engine"), class: "col-engine" },
  { id: "playtime_seconds", sortKey: "playtime_seconds", label: t("library.column.playtime"), class: "col-playtime" },
  { id: "last_played", sortKey: "last_played", label: t("library.column.last_played"), class: "col-last-played" },
];

const updateCount = computed(
  () => games.value.filter((game) => hasAvailableUpdate(game)).length,
);
const librarySummary = computed(() => formatLibrarySummary(games.value.length, updateCount.value));
const collections: Array<{
  value: FilterCollection;
  label: string;
  description?: string;
  icon: typeof IconClock;
}> = [ // i18n-ignore: only the values
  { value: "All", label: t("library.quick.no_quick_filter"), icon: IconLayoutGridFilled },
  { value: "Favorites", label: QUICK_FILTER_LABELS["Favorites"], icon: IconHeartFilled },
  { value: "Updates available", label: QUICK_FILTER_LABELS["Updates available"], description: t("library.quick.different_release_is_available"), icon: IconArrowUp },
  { value: "Update checks off", label: QUICK_FILTER_LABELS["Update checks off"], description: t("library.quick.games_you_stopped_checking"), icon: IconRefreshOff },
  { value: "New since finished", label: QUICK_FILTER_LABELS["New since finished"], description: t("library.quick.newer_than_finished"), icon: IconSparkles },
  { value: "Unplayed update", label: QUICK_FILTER_LABELS["Unplayed update"], description: t("library.quick.installed_version_differs"), icon: IconCircleDot },
  { value: "Recently played", label: QUICK_FILTER_LABELS["Recently played"], icon: IconHistory },
];

// Search & Filter state
const searchQuery = ref("");
const selection = useLibrarySelection();
const selectedIds = selection.selectedIds;
const selecting = ref(false);
const bulkBar = ref<InstanceType<typeof BulkActionBar> | null>(null);
const libraryControllerScope = useTemplateRef<HTMLElement>("libraryControllerScope");
const focusedGame = (): GameRecord | undefined => {
  const card = (document.activeElement as HTMLElement | null)?.closest<HTMLElement>("[data-game-id]");
  return games.value.find((item) => String(item.id) === card?.dataset.gameId);
};
useControllerActions(libraryControllerScope, {
  play: () => {
    const game = focusedGame();
    if (game) void toggleGame(game);
  },
  back: () => {
    if (bulkBar.value?.closeMenu()) return true;
    if (createCollectionMenu.value) { closeCreateCollectionMenu(); return true; }
    if (collectionTabMenu.value) { closeCollectionTabMenu(); return true; }
    if (savePresetOpen.value) { closeSavePreset(); return true; }
    if (smartEditSaveAsNewOpen.value) { closeSmartEditSaveAsNew(); return true; }
    if (smartEdit.value) { void cancelSmartCollectionEdit(); return true; }
    return dismissSearchOrSelection();
  },
  menu: () => {
    if (selectedIds.value.size) bulkBar.value?.focusFirst();
    else (document.activeElement as HTMLElement | null)?.dispatchEvent(new KeyboardEvent("keydown", { key: "ContextMenu", bubbles: true, cancelable: true }));
  },
  search: () => { if (searchInput.value) { controllerFocusText(searchInput.value); searchInput.value.select(); } },
  prevTab: () => cycleControllerCollection(-1),
  nextTab: () => cycleControllerCollection(1),
  hints: () => !hasGames.value ? [
    { button: "A", label: t("frame.controller.select") },
    { button: "B", label: smartEdit.value ? t("frame.controller.cancel") : t("frame.controller.back") },
    { button: "LB/RB", label: t("frame.controller.collections") },
  ] : [
    { button: "A", label: selectionMode.value ? t("frame.controller.toggle_selection") : t("frame.controller.open") },
    { button: "B", label: smartEdit.value ? t("frame.controller.cancel") : selectionMode.value ? t("frame.controller.clear_selection") : t("frame.controller.back") },
    { button: "X", label: focusedGameActionHint(focusedGame(), runningGameIds.value) },
    { button: "Y", label: t("frame.controller.search") },
    { button: t("library.controls.menu"), label: selectedIds.value.size ? t("frame.controller.bulk_actions") : t("frame.controller.actions") },
    { button: "LB/RB", label: t("frame.controller.collections") },
  ],
});
function cycleControllerCollection(step: number) {
  const tabs = [...(collectionTabsElement.value?.querySelectorAll<HTMLButtonElement>("[data-collection-tab]") ?? [])];
  if (!tabs.length) return;
  const current = tabs.findIndex(
    tab =>
      (tab.dataset.collection ?? "") === activeCollection.value &&
      (tab.dataset.collectionKind || "manual") === activeCollectionKind.value,
  );
  const tab = tabs[(current + step + tabs.length) % tabs.length];
  if (tab) {
    const kind: CollectionTabKind = tab.dataset.collectionKind === "smart" ? "smart" : "manual";
    void selectCollectionTab(tab.dataset.collection ?? "", kind);
  }
}
const filterStatuses = ref<string[]>([
  ...DEFAULT_LIBRARY_VIEW_STATE.filterStatuses,
]);
const filterCollection = ref<FilterCollection>(
  DEFAULT_LIBRARY_VIEW_STATE.filterCollection,
);
const filterSources = ref<string[]>([...DEFAULT_LIBRARY_VIEW_STATE.filterSources]);
const filterEngines = ref<string[]>([
  ...DEFAULT_LIBRARY_VIEW_STATE.filterEngines,
]);
const filterTags = ref<string[]>([...DEFAULT_LIBRARY_VIEW_STATE.filterTags]);
const filterExcludedSources = ref<string[]>([...DEFAULT_LIBRARY_VIEW_STATE.filterExcludedSources]);
const filterExcludedEngines = ref<string[]>([...DEFAULT_LIBRARY_VIEW_STATE.filterExcludedEngines]);
const filterExcludedTags = ref<string[]>([...DEFAULT_LIBRARY_VIEW_STATE.filterExcludedTags]);
const filterSeries = ref<string[]>([...DEFAULT_LIBRARY_VIEW_STATE.filterSeries]);
const filterExcludedSeries = ref<string[]>([...DEFAULT_LIBRARY_VIEW_STATE.filterExcludedSeries]);
const filterTagMatch = ref<TagMatch>(DEFAULT_LIBRARY_VIEW_STATE.filterTagMatch);
const filterSourceMatch = ref<SourceMatch>(DEFAULT_LIBRARY_VIEW_STATE.filterSourceMatch);
const filterGroups = ref<LibraryFilterSet[]>([emptyFilterSet()]);
const selectedFilterGroup = ref<number>(0);
const tagColorPicker = ref<{ tag: string; anchor: HTMLElement } | null>(null);
function openTagColorPicker(event: MouseEvent | KeyboardEvent, tag: string) {
  event.preventDefault();
  tagColorPicker.value = { tag, anchor: event.currentTarget as HTMLElement };
}
const filterOwnership = ref<FilterOwnership>(DEFAULT_LIBRARY_VIEW_STATE.filterOwnership);
const filterInstallState = ref<FilterInstallState>(DEFAULT_LIBRARY_VIEW_STATE.filterInstallState);
const filterMinRating = ref<FilterMinRating>(DEFAULT_LIBRARY_VIEW_STATE.filterMinRating);
const filterThreadStates = ref<ThreadStateFilter[]>([...DEFAULT_LIBRARY_VIEW_STATE.filterThreadStates]);
const filterSourceIssues = ref<SourceIssueFilter[]>([...DEFAULT_LIBRARY_VIEW_STATE.filterSourceIssues]);
// Suggestions apart from source problems (`SOURCE_ISSUE_FILTER_GROUPS`).
const sourceIssueGroups = SOURCE_ISSUE_FILTER_GROUPS.map((group) => ({
  id: group.id,
  label: group.label,
  options: group.values.map((value) => ({ value, label: SOURCE_ISSUE_FILTER_LABELS[value] })),
}));
// The Thread state section's options, in the order of the stored values.
const threadStateIcons: Record<ThreadStateFilter, typeof IconCircleCheck> = {
  finished: IconCircleCheck,
  onhold: IconPlayerPause,
  abandoned: IconBan,
  ongoing: IconProgress,
};
const threadStateOptions = THREAD_STATE_FILTER_VALUES.map((value) => ({
  value,
  label: THREAD_STATE_FILTER_LABELS[value],
  icon: threadStateIcons[value],
}));
const paneFilterCollection = computed<FilterCollection>({
  get: () => (smartEdit.value ? selectedSmartEditGroup(smartEdit.value).filterCollection : filterCollection.value),
  set: (value) => {
    if (smartEdit.value) selectedSmartEditGroup(smartEdit.value).filterCollection = value;
    else filterCollection.value = value;
  },
});
const paneFilterStatuses = computed<string[]>({
  get: () => (smartEdit.value ? selectedSmartEditGroup(smartEdit.value).filterStatuses : filterStatuses.value),
  set: (value) => {
    if (smartEdit.value) selectedSmartEditGroup(smartEdit.value).filterStatuses = value;
    else filterStatuses.value = value;
  },
});
const paneFilterOwnership = computed<FilterOwnership>({
  get: () => (smartEdit.value ? selectedSmartEditGroup(smartEdit.value).filterOwnership : filterOwnership.value),
  set: (value) => {
    if (smartEdit.value) selectedSmartEditGroup(smartEdit.value).filterOwnership = value;
    else filterOwnership.value = value;
  },
});
const paneFilterInstallState = computed<FilterInstallState>({
  get: () => (smartEdit.value ? selectedSmartEditGroup(smartEdit.value).filterInstallState : filterInstallState.value),
  set: (value) => {
    if (smartEdit.value) selectedSmartEditGroup(smartEdit.value).filterInstallState = value;
    else filterInstallState.value = value;
  },
});
const paneFilterMinRating = computed<FilterMinRating>({
  get: () => (smartEdit.value ? selectedSmartEditGroup(smartEdit.value).filterMinRating : filterMinRating.value),
  set: (value) => {
    if (smartEdit.value) selectedSmartEditGroup(smartEdit.value).filterMinRating = value;
    else filterMinRating.value = value;
  },
});
const paneFilterThreadStates = computed<ThreadStateFilter[]>({
  get: () => (smartEdit.value ? selectedSmartEditGroup(smartEdit.value).filterThreadStates : filterThreadStates.value),
  set: (value) => {
    if (smartEdit.value) selectedSmartEditGroup(smartEdit.value).filterThreadStates = value;
    else filterThreadStates.value = value;
  },
});
const paneFilterSourceIssues = computed<SourceIssueFilter[]>({
  get: () => (smartEdit.value ? selectedSmartEditGroup(smartEdit.value).filterSourceIssues : filterSourceIssues.value),
  set: (value) => {
    if (smartEdit.value) selectedSmartEditGroup(smartEdit.value).filterSourceIssues = value;
    else filterSourceIssues.value = value;
  },
});
const paneFilterSources = computed<string[]>({
  get: () => (smartEdit.value ? selectedSmartEditGroup(smartEdit.value).filterSources : filterSources.value),
  set: (value) => {
    if (smartEdit.value) selectedSmartEditGroup(smartEdit.value).filterSources = value;
    else filterSources.value = value;
  },
});
const paneFilterEngines = computed<string[]>({
  get: () => (smartEdit.value ? selectedSmartEditGroup(smartEdit.value).filterEngines : filterEngines.value),
  set: (value) => {
    if (smartEdit.value) selectedSmartEditGroup(smartEdit.value).filterEngines = value;
    else filterEngines.value = value;
  },
});
const paneFilterTags = computed<string[]>({
  get: () => (smartEdit.value ? selectedSmartEditGroup(smartEdit.value).filterTags : filterTags.value),
  set: (value) => {
    if (smartEdit.value) selectedSmartEditGroup(smartEdit.value).filterTags = value;
    else filterTags.value = value;
  },
});
const paneFilterExcludedSources = computed<string[]>({
  get: () => (smartEdit.value ? selectedSmartEditGroup(smartEdit.value).filterExcludedSources : filterExcludedSources.value),
  set: (value) => {
    if (smartEdit.value) selectedSmartEditGroup(smartEdit.value).filterExcludedSources = value;
    else filterExcludedSources.value = value;
  },
});
const paneFilterExcludedEngines = computed<string[]>({
  get: () => (smartEdit.value ? selectedSmartEditGroup(smartEdit.value).filterExcludedEngines : filterExcludedEngines.value),
  set: (value) => {
    if (smartEdit.value) selectedSmartEditGroup(smartEdit.value).filterExcludedEngines = value;
    else filterExcludedEngines.value = value;
  },
});
const paneFilterExcludedTags = computed<string[]>({
  get: () => (smartEdit.value ? selectedSmartEditGroup(smartEdit.value).filterExcludedTags : filterExcludedTags.value),
  set: (value) => {
    if (smartEdit.value) selectedSmartEditGroup(smartEdit.value).filterExcludedTags = value;
    else filterExcludedTags.value = value;
  },
});
const paneFilterSeries = computed<string[]>({
  get: () => (smartEdit.value ? selectedSmartEditGroup(smartEdit.value).filterSeries : filterSeries.value),
  set: (value) => {
    if (smartEdit.value) selectedSmartEditGroup(smartEdit.value).filterSeries = value;
    else filterSeries.value = value;
  },
});
const paneFilterExcludedSeries = computed<string[]>({
  get: () => (smartEdit.value ? selectedSmartEditGroup(smartEdit.value).filterExcludedSeries : filterExcludedSeries.value),
  set: (value) => {
    if (smartEdit.value) selectedSmartEditGroup(smartEdit.value).filterExcludedSeries = value;
    else filterExcludedSeries.value = value;
  },
});
const paneFilterTagMatch = computed<TagMatch>({
  get: () => (smartEdit.value ? selectedSmartEditGroup(smartEdit.value).filterTagMatch : filterTagMatch.value),
  set: (value) => {
    if (smartEdit.value) selectedSmartEditGroup(smartEdit.value).filterTagMatch = value;
    else filterTagMatch.value = value;
  },
});
const paneFilterSourceMatch = computed<SourceMatch>({
  get: () => (smartEdit.value ? selectedSmartEditGroup(smartEdit.value).filterSourceMatch : filterSourceMatch.value),
  set: (value) => {
    if (smartEdit.value) selectedSmartEditGroup(smartEdit.value).filterSourceMatch = value;
    else filterSourceMatch.value = value;
  },
});

const toggleThreadStateFilter = (value: ThreadStateFilter): void => {
  const checked = !paneFilterThreadStates.value.includes(value);
  const others = paneFilterThreadStates.value.filter((entry) => entry !== value);
  // Keep the section's order so the chips and saved smart collections read the same way.
  paneFilterThreadStates.value = THREAD_STATE_FILTER_VALUES.filter(
    (entry) => others.includes(entry) || (checked && entry === value),
  );
};
const toggleSourceIssueFilter = (value: SourceIssueFilter): void => {
  const checked = !paneFilterSourceIssues.value.includes(value);
  const others = paneFilterSourceIssues.value.filter((entry) => entry !== value);
  paneFilterSourceIssues.value = SOURCE_ISSUE_FILTER_VALUES.filter(
    (entry) => others.includes(entry) || (checked && entry === value),
  );
};
const cardSize = ref<CardSize>(DEFAULT_LIBRARY_VIEW_STATE.cardSize);
const cardScales = [0.75, 0.875, 1, 1.25, 1.5] as const;
const layoutMode = ref<LayoutMode>(DEFAULT_LIBRARY_VIEW_STATE.layoutMode);
const sortBy = ref<SortField>(DEFAULT_LIBRARY_VIEW_STATE.sortBy);
const sortDir = ref<SortDir>(DEFAULT_LIBRARY_VIEW_STATE.sortDir);

const isFiltersCollapsed = ref(DEFAULT_LIBRARY_VIEW_STATE.isFiltersCollapsed);
const filterSections = ref<FilterSections>({ ...DEFAULT_FILTER_SECTIONS });

const normalizeF95Url = (rawUrl: unknown): string => {
  if (typeof rawUrl !== "string") return "";

  const trimmed = rawUrl.trim();
  if (!trimmed) return "";

  try {
    const parsed = new URL(trimmed);
    const match = parsed.pathname.match(
      /^\/threads\/(?:(.+)\.)?(\d+)(?:\/.*)?$/,
    );
    if (match) {
      const slug = (match[1] || "").replace(/^\.+|\.+$/g, "");
      parsed.pathname = slug
        ? `/threads/${slug}.${match[2]}/`
        : `/threads/${match[2]}/`;
    }
    parsed.search = "";
    parsed.hash = "";
    return parsed.toString();
  } catch (_error) {
    return trimmed;
  }
};

const extractThreadIdFromUrl = (rawUrl: unknown): string => {
  const normalized = normalizeF95Url(rawUrl);
  const match = normalized.match(/\/threads\/(?:.+\.)?(\d+)\/?$/);
  return match ? (match[1] ?? "") : "";
};

const urlsMatchByThreadIdentity = (left: unknown, right: unknown): boolean => {
  const leftThreadId = extractThreadIdFromUrl(left);
  const rightThreadId = extractThreadIdFromUrl(right);

  if (leftThreadId && rightThreadId) {
    return leftThreadId === rightThreadId;
  }

  return normalizeF95Url(left) === normalizeF95Url(right);
};

const effectiveSort = computed<SortState>(() =>
  smartEdit.value
    ? smartEdit.value.sort
    : tabSort.value ?? { sortBy: sortBy.value, sortDir: sortDir.value },
);

const applySortState = (state: SortState) => {
  if (smartEdit.value) {
    smartEdit.value.sort = { sortBy: state.sortBy, sortDir: state.sortDir };
    return;
  }
  if (activeCollectionKind.value === "smart" && activeCollection.value) {
    tabSort.value = { sortBy: state.sortBy, sortDir: state.sortDir };
    return;
  }
  sortBy.value = state.sortBy;
  sortDir.value = state.sortDir;
};
// List view column headers.
const toggleSort = (field: SortField) => applySortState(toggleSortState(effectiveSort.value, field));
// The View menu's sort fields.
const setSortField = (field: string) => {
  if (VALID_SORT_FIELDS.has(field as SortField)) applySortState(chooseSortField(effectiveSort.value, field as SortField));
};

const selectCollection = (collection: FilterCollection) => {
  if (quickFilterLocked(collection)) return;
  paneFilterCollection.value = collection;
  if (collection === "Recently played") {
    applySortState({ sortBy: "last_played", sortDir: "desc" });
  }
};

// Wide windows show the filters pane beside the games, and its open state is
// saved. Narrower windows show it as a drawer over the games; the drawer always
// starts closed and its state is not saved (see utils/navLayout.ts).
const windowCssWidth = useWindowCssWidth();
// The toolbar wraps independently of the window and the filters pane.
const searchPlaceholder = ref(t("library.search_games"));
const filtersAsDrawer = computed(() => filtersPaneMode(windowCssWidth.value) === "drawer");
const filtersDrawerOpen = ref(false);
const showLibraryTools = computed(() => hasGames.value || !!smartEdit.value);
const filtersPaneShown = computed(() => showLibraryTools.value && (filtersAsDrawer.value ? filtersDrawerOpen.value : !isFiltersCollapsed.value));
const filtersPane = useTemplateRef<HTMLElement>("filtersPane");
const closeFiltersDrawer = () => { filtersDrawerOpen.value = false; };
// Focus moves into the drawer, Tab stays in it, Escape closes it, and focus
// returns to the Filters button.
useModalKeyboard(filtersPane, () => filtersAsDrawer.value && filtersDrawerOpen.value, closeFiltersDrawer);
const toggleFiltersPane = () => {
  if (filtersAsDrawer.value) filtersDrawerOpen.value = !filtersDrawerOpen.value;
  else isFiltersCollapsed.value = !isFiltersCollapsed.value;
};
watch(filtersAsDrawer, (drawer) => {
  // A drawer that is open when the window widens stays open as the pane.
  if (!drawer && filtersDrawerOpen.value) isFiltersCollapsed.value = false;
  filtersDrawerOpen.value = false;
});
// The closed pane is empty until it opens for the first time: a pill for each
// tag of the library is more than half of the page.
const filtersPaneBuilt = ref(false);
watch(filtersPaneShown, (shown) => { if (shown) filtersPaneBuilt.value = true; }, { flush: "sync" });
// The app sidebar collapses while the pane is open beside the games.
watch([filtersAsDrawer, filtersPaneShown], ([drawer, shown]) => { libraryFiltersPaneOpen.value = !drawer && shown; });
watch(showLibraryTools, shown => { if (!shown) closeFiltersDrawer(); });

const toggleFilterSection = (section: keyof FilterSections) => {
  filterSections.value[section] = !filterSections.value[section];
};

const allStatuses = computed(() =>
  getPlayStatusOptions([
    ...customStatuses.value,
    ...games.value.map((game) =>
      normalizePlayStatus(game.play_status, game.status),
    ),
  ]),
);

// The View menu: layout, sort field, sort order and card size in one place.
// It and the list view column headers change the same sort state.
const SORT_MENU_FIELDS: SortField[] = [
  "title", "version", "play_status", "engine", "date_added", "last_played",
  "recent_activity", "playtime_seconds", "rating", "weighted_rating", "own_rating", "series",
];
const layoutOptions: Array<{ value: LayoutMode; label: string; icon: typeof IconClock }> = [
  { value: "grid", label: t("library.header.grid"), icon: IconLayoutGridFilled },
  { value: "list", label: t("library.header.list"), icon: IconLayoutListFilled },
  { value: "compact", label: t("library.header.compact"), icon: IconColumns2Filled },
  { value: "banner", label: t("library.header.banner"), icon: IconPanoramaHorizontalFilled },
];
const sortSummary = computed(
  () => `${SORT_FIELD_LABELS[effectiveSort.value.sortBy]}, ${sortOrderPhrase(effectiveSort.value.sortBy, effectiveSort.value.sortDir)}`,
);
const ascSortOrderLabel = computed(() => sortOrderLabel(effectiveSort.value.sortBy, "asc"));
const descSortOrderLabel = computed(() => sortOrderLabel(effectiveSort.value.sortBy, "desc"));
// Version, status and engine are list columns; other layouts offer them only while they are the active sort.
const viewSortOptions = computed(() =>
  SORT_MENU_FIELDS.filter(
    (field) =>
      layoutMode.value === "list" ||
      !LIST_ONLY_SORT_FIELDS.has(field) ||
      effectiveSort.value.sortBy === field,
  ).map((field) => ({ value: field, label: SORT_FIELD_LABELS[field] })),
);
// Every way to add games besides the Add Game dialog. "Browse catalog" shows only while the catalog is on.
const addMenuItems = computed<MenuButtonItem[]>(() => [
  { id: "import", label: t("library.header.import_folder"), icon: IconFolderPlus },
  { id: "archive", label: t("library.header.install_from_archive"), icon: IconArchive },
  { id: "external", label: t("library.header.import_another_library"), icon: IconFileImport },
  ...(catalogEnabled.value ? [{ id: "discover", label: t("library.header.browse_catalog"), icon: IconCompass }] : []),
  ...(matchReviewCount.value ? [{ id: "suggestions", label: t("library.header.suggested_matches"), icon: IconLink }] : []),
]);
const chooseAddMenuItem = (id: string) => {
  if (id === "import") showImportModal.value = true;
  else if (id === "archive") openInstallArchive();
  else if (id === "external") void router.push({ path: "/import-export", hash: "#external" });
  else if (id === "discover") void router.push("/discover");
  else if (id === "suggestions") void openMatchReview();
};

// Rules locked by the active smart collection tab (cleared while editing its rules,
// and only locked per pill when the smart collection has a single AND group).
const lockedSmartRules = computed<LibraryFilterSet | null>(() => {
  if (smartEdit.value) return null;
  const smart = activeSmartCollection.value;
  return smart && smart.groups.length === 1 ? smart.groups[0]! : null;
});
const quickFilterLocked = (value: FilterCollection): boolean =>
  isQuickFilterLocked(lockedSmartRules.value, value);
const statusPill = (status: string) =>
  statusPillDisplay(lockedSmartRules.value, paneFilterStatuses.value, status);
const ownershipPill = (value: Exclude<FilterOwnership, "">) =>
  ownershipPillDisplay(lockedSmartRules.value, paneFilterOwnership.value, value);
const installPill = (value: Exclude<FilterInstallState, "">) =>
  installPillDisplay(lockedSmartRules.value, paneFilterInstallState.value, value);
const ratingPill = (value: Exclude<FilterMinRating, "">) =>
  ratingPillDisplay(lockedSmartRules.value, paneFilterMinRating.value, value);
const threadStatePill = (value: ThreadStateFilter) =>
  threadStatePillDisplay(lockedSmartRules.value, paneFilterThreadStates.value, value);
const sourceIssuePill = (value: SourceIssueFilter) =>
  sourceIssuePillDisplay(lockedSmartRules.value, paneFilterSourceIssues.value, value);
const sourcePill = (source: string) =>
  triStatePillDisplay(
    lockedSmartRules.value?.filterSources ?? [],
    lockedSmartRules.value?.filterExcludedSources ?? [],
    paneFilterSources.value,
    paneFilterExcludedSources.value,
    source,
  );
const enginePill = (engine: string) =>
  triStatePillDisplay(
    lockedSmartRules.value?.filterEngines ?? [],
    lockedSmartRules.value?.filterExcludedEngines ?? [],
    paneFilterEngines.value,
    paneFilterExcludedEngines.value,
    engine,
    engineFilterKey,
  );
const seriesPill = (value: string) =>
  triStatePillDisplay(
    lockedSmartRules.value?.filterSeries ?? [],
    lockedSmartRules.value?.filterExcludedSeries ?? [],
    paneFilterSeries.value,
    paneFilterExcludedSeries.value,
    value,
    seriesFilterKey,
  );
const tagPill = (tag: string) =>
  triStatePillDisplay(
    lockedSmartRules.value?.filterTags ?? [],
    lockedSmartRules.value?.filterExcludedTags ?? [],
    paneFilterTags.value,
    paneFilterExcludedTags.value,
    tag,
    tagFilterKey,
  );

// Source, engine and tag pills: a click toggles include, and the pill's
// exclude button, Alt+click or the minus key toggles exclude. Tags are
// case-insensitive, so every spelling of the tag leaves both lists.
type FilterValueToggle = typeof toggleIncludedFilterValue;
const setSourceFilter = (toggle: FilterValueToggle, source: string) => {
  const next = toggle(paneFilterSources.value, paneFilterExcludedSources.value, source);
  paneFilterSources.value = next.included;
  paneFilterExcludedSources.value = next.excluded;
};
const setEngineFilter = (toggle: FilterValueToggle, engine: string) => {
  const next = toggle(paneFilterEngines.value, paneFilterExcludedEngines.value, engine, engineFilterKey);
  paneFilterEngines.value = next.included;
  paneFilterExcludedEngines.value = next.excluded;
};
const setSeriesFilter = (toggle: FilterValueToggle, value: string) => {
  const next = toggle(paneFilterSeries.value, paneFilterExcludedSeries.value, value, seriesFilterKey);
  paneFilterSeries.value = next.included;
  paneFilterExcludedSeries.value = next.excluded;
};
const setTagFilter = (toggle: FilterValueToggle, tag: string) => {
  const next = toggle(paneFilterTags.value, paneFilterExcludedTags.value, tag, tagFilterKey);
  paneFilterTags.value = next.included;
  paneFilterExcludedTags.value = next.excluded;
};

// Status filters keep the spelling they were restored with, so the checkbox
// matches case-insensitively and toggling it clears every spelling of the name.
const statusFilterActive = (status: string): boolean =>
  hasStatusFilter(paneFilterStatuses.value, status);

const toggleStatusFilterValue = (status: string): void => {
  paneFilterStatuses.value = toggleStatusFilter(
    paneFilterStatuses.value,
    status,
    !statusFilterActive(status),
  );
};

// Ownership, install state and rating are single-choice pills: a click picks the value,
// and a click on the picked value clears the filter.
const ownershipOptions: Array<{ value: Exclude<FilterOwnership, "">; label: string }> =
  OWNERSHIP_VALUES.map((value) => ({ value, label: OWNERSHIP_LABELS[value] }));
const toggleOwnership = (value: FilterOwnership): void => {
  paneFilterOwnership.value = paneFilterOwnership.value === value ? "" : value;
};
const installStateOptions: Array<{ value: Exclude<FilterInstallState, "">; label: string }> = [
  { value: "installed", label: t("library.install.installed") },
  { value: "not_installed", label: t("library.install.not_installed") },
];
const toggleInstallState = (value: FilterInstallState): void => {
  paneFilterInstallState.value = paneFilterInstallState.value === value ? "" : value;
};
const ratingOptions: Array<{ value: Exclude<FilterMinRating, "">; label: string }> = [
  { value: "3.5", label: "3.5+" },
  { value: "4.0", label: "4.0+" },
  { value: "4.5", label: "4.5+" },
];
const toggleMinRating = (value: FilterMinRating): void => {
  paneFilterMinRating.value = paneFilterMinRating.value === value ? "" : value;
};

const normalizeEngineFilterValue = engineFilterKey;

// Derived unique values for filter pills
const uniqueEngines = computed(() => {
  const set = new Set<string>();
  games.value.forEach((g) => {
    const engine = normalizeEngineFilterValue(g.engine);
    if (engine) set.add(engine);
  });
  return [...set].sort();
});

// The Series section: each series with its count, then "No series".
const seriesOptions = computed(() => seriesFilterOptions(games.value));
const uniqueSeries = computed(() =>
  seriesOptions.value.filter((option) => option.value !== NO_SERIES_FILTER).map((option) => option.value),
);

// Rename and Remove for one series: Shift+F10, the context menu key or a
// right click on its pill opens the menu.
const seriesMenu = shallowRef<{ name: string; trigger: HTMLElement; x: number; y: number } | null>(null);
const seriesMenuItems: ContextMenuItem[] = [
  { id: "rename", label: t("library.series.rename_series") },
  { id: "remove", label: t("library.series.remove_series") },
];
const renamingSeries = ref("");
const renameSeriesDraft = ref("");
const seriesError = ref("");
const openSeriesMenu = (name: string, event: MouseEvent | KeyboardEvent) => {
  event.preventDefault();
  if (name === NO_SERIES_FILTER) return;
  const trigger = (event.currentTarget as HTMLElement | null) ?? (event.target as HTMLElement);
  const rect = trigger.getBoundingClientRect();
  const fromPointer = event instanceof MouseEvent && event.type === "contextmenu" && (event.clientX || event.clientY);
  seriesMenu.value = {
    name,
    trigger,
    x: fromPointer ? event.clientX : rect.left,
    y: fromPointer ? event.clientY : rect.bottom + 4,
  };
};
const chooseSeriesMenuItem = (id: string) => {
  const name = seriesMenu.value?.name;
  if (!name) return;
  if (id === "rename") void startSeriesRename(name);
  else if (id === "remove") void removeSeries(name);
};
const startSeriesRename = async (name: string) => {
  seriesError.value = "";
  renamingSeries.value = name;
  renameSeriesDraft.value = name;
  filterSections.value = { ...filterSections.value, series: true };
  await nextTick();
  const input = document.querySelector<HTMLInputElement>("[data-series-rename-input]");
  input?.focus();
  input?.select();
};
const cancelSeriesRename = () => {
  renamingSeries.value = "";
  renameSeriesDraft.value = "";
  seriesError.value = "";
};
const commitSeriesRename = async () => {
  const oldName = renamingSeries.value;
  const newName = renameSeriesDraft.value.trim();
  if (!oldName) return;
  if (!newName || newName === oldName) {
    cancelSeriesRename();
    return;
  }
  const tooLong = seriesNameError(newName);
  if (tooLong) {
    seriesError.value = tooLong;
    return;
  }
  const joins = seriesJoinTarget(uniqueSeries.value, oldName, newName);
  if (
    joins &&
    !(await confirmAction({
      title: t("library.series.commit_series_rename.title"),
      message: t("library.series.commit_series_rename.message", { joins, old_name: oldName }),
      confirmLabel: t("library.series.commit_series_rename.confirm_button"),
    }))
  ) {
    return;
  }
  const result = await api.renameSeries(oldName, newName);
  if (!result.success) {
    seriesError.value = result.error || t("library.series.could_not_rename_the_series");
    return;
  }
  const stored = result.name || newName;
  filterSeries.value = renameSeriesFilterValue(filterSeries.value, oldName, stored);
  filterExcludedSeries.value = renameSeriesFilterValue(filterExcludedSeries.value, oldName, stored);
  filterGroups.value = filterGroups.value.map((group) => ({
    ...group,
    filterSeries: renameSeriesFilterValue(group.filterSeries, oldName, stored),
    filterExcludedSeries: renameSeriesFilterValue(group.filterExcludedSeries, oldName, stored),
  }));
  if (smartEdit.value) renameSmartCollectionEditSeries(smartEdit.value, oldName, stored);
  cancelSeriesRename();
};
const removeSeries = async (name: string) => {
  const result = await api.renameSeries(name, "");
  if (!result.success) {
    notifyError(result.error || t("library.series.could_not_remove_the_series"));
    return;
  }
  const before = result.before || [];
  notifyUndo(tCountPlain("library.series.removed_the_series_from_games", before.length, { name }), async () => {
    const positions = Object.fromEntries(before.map((entry) => [entry.id, entry.series_order]));
    const undo = await api.setGamesSeries(before.map((entry) => entry.id), name, positions);
    if (!undo.success) notifyError(undo.error || t("library.series.could_not_undo_removing"));
  });
};

const untaggedCount = computed(() => countUntaggedGames(games.value));
const noTagsPill = computed(() => tagPill(NO_TAGS_FILTER));
const tagSearchInput = useTemplateRef<HTMLInputElement>("tagSearchInput");
const setNoTagsFilter = (toggle: FilterValueToggle) => {
  setTagFilter(toggle, NO_TAGS_FILTER);
  // Cleared at zero, the pill goes away and takes the focus with it.
  void nextTick(() => {
    if (document.activeElement === document.body) tagSearchInput.value?.focus({ preventScroll: true });
  });
};
const tagOptions = computed(() => keptTagFilterOptions(games.value));
const uniqueTags = computed(() => tagOptions.value.map((option) => option.label));

// Active tags sit in a pinned group at the top of the tag list. The group comes
// from a snapshot that only updates while the user is not working in the list,
// so a pill never moves under the pointer or focus between two clicks.
const pinnedTagKeys = ref<string[]>([]);
const tagList = useTemplateRef<HTMLElement>("tagList");
let tagListPointerInside = false;
let tagListFocusInside = false;
let tagListPointerDown = false;
let restoringTagFocus = false;
const settlePinnedTags = () => {
  const list = tagList.value;
  const active = document.activeElement;
  // A focused pill that changes group is a new element, so keep its focus.
  // The pill's exclude button has no data-tag; its pill's main button has.
  const focusedTag =
    list && active instanceof HTMLElement && list.contains(active)
      ? (active.closest(".filter-pill")?.querySelector<HTMLElement>("[data-tag]") ?? active).dataset.tag
      : undefined;
  pinnedTagKeys.value = pinnedTagKeysWithLocked(
    lockedSmartRules.value,
    paneFilterTags.value,
    paneFilterExcludedTags.value,
  );
  if (focusedTag === undefined) return;
  void nextTick(() => {
    const pill = [...(tagList.value?.querySelectorAll<HTMLElement>("[data-tag]") ?? [])].find(
      (element) => element.dataset.tag === focusedTag,
    );
    if (!pill || pill === document.activeElement) return;
    restoringTagFocus = true;
    pill.focus({ preventScroll: true });
    restoringTagFocus = false;
  });
};
const orderedTags = computed(() =>
  orderTagOptions(tagOptions.value, pinnedTagKeys.value, tagSearchQuery.value),
);
const onTagListPointerEnter = () => { tagListPointerInside = true; };
const onTagListPointerLeave = () => {
  tagListPointerInside = false;
  if (!tagListFocusInside) settlePinnedTags();
};
// Pointer clicks also focus the pill. Only keyboard and controller focus keep
// the list engaged after the pointer leaves.
const onTagListPointerDown = () => {
  tagListPointerDown = true;
  tagListFocusInside = false;
};
const onTagListFocusIn = () => {
  if (!tagListPointerDown && !restoringTagFocus) tagListFocusInside = true;
  tagListPointerDown = false;
};
const onTagListFocusOut = (event: FocusEvent) => {
  const next = event.relatedTarget;
  if (next instanceof Node && tagList.value?.contains(next)) return;
  tagListFocusInside = false;
  tagListPointerDown = false;
  settlePinnedTags();
};
watch(
  [
    paneFilterTags,
    paneFilterExcludedTags,
    selectedFilterGroup,
    () => smartEdit.value?.selectedGroup ?? 0,
    () => smartEdit.value?.name ?? "",
    () => activeSmartCollection.value?.name ?? "",
  ],
  () => {
    if (!tagListPointerInside && !tagListFocusInside) settlePinnedTags();
  },
  { deep: true },
);
watch(tagSearchQuery, settlePinnedTags);
watch(filtersPaneShown, (shown) => { if (shown) settlePinnedTags(); });
watch(() => filterSections.value.tags, (open) => { if (open) settlePinnedTags(); });

const chipLabels = computed(() => ({
  statusLabels: Object.fromEntries(allStatuses.value.map(status => [status.value.toLowerCase(), status.label])),
  sourceLabels: Object.fromEntries(LIBRARY_SOURCES.map(source => [source.key, source.label])),
}));

const smartRuleChipUnits = computed(() => {
  const smart = !smartEdit.value ? activeSmartCollection.value : null;
  if (!smart) return [];
  return buildFilterChipUnits(smart.groups, -1, chipLabels.value).filter((unit) => !unit.empty);
});

const userFilterSet = computed<LibraryFilterSet>(() => ({
  filterCollection: filterCollection.value,
  filterStatuses: filterStatuses.value,
  filterOwnership: filterOwnership.value,
  filterInstallState: filterInstallState.value,
  filterMinRating: filterMinRating.value,
  filterThreadStates: filterThreadStates.value,
  filterSourceIssues: filterSourceIssues.value,
  filterSources: filterSources.value,
  filterEngines: filterEngines.value,
  filterTags: filterTags.value,
  filterExcludedSources: filterExcludedSources.value,
  filterExcludedEngines: filterExcludedEngines.value,
  filterExcludedTags: filterExcludedTags.value,
  filterSeries: filterSeries.value,
  filterExcludedSeries: filterExcludedSeries.value,
  filterTagMatch: filterTagMatch.value,
  filterSourceMatch: filterSourceMatch.value,
}));

const effectiveUserFilterGroups = computed<LibraryFilterSet[]>(() =>
  effectiveFilterGroups(filterGroups.value, selectedFilterGroup.value, userFilterSet.value),
);

const activePaneGroups = computed<LibraryFilterSet[]>(() =>
  smartEdit.value ? smartEdit.value.draftGroups : effectiveUserFilterGroups.value,
);

const activeSelectedGroup = computed<number>(() =>
  smartEdit.value ? smartEdit.value.selectedGroup : selectedFilterGroup.value,
);

const activeChipUnits = computed(() =>
  buildFilterChipUnits(activePaneGroups.value, activeSelectedGroup.value, chipLabels.value),
);
const hasActiveFilters = computed(() => filterGroupsHaveRules(activePaneGroups.value));
const activeFilterCount = computed(() => activeFilterGroupCount(activePaneGroups.value));

const applyUserFilterGroups = (groups: readonly LibraryFilterSet[], selectedIndex = 0) => {
  const next = groups.length ? groups.map(cloneFilterSet) : [emptyFilterSet()];
  const clamped = clampSelectedGroup(next, selectedIndex);
  filterGroups.value = next;
  selectedFilterGroup.value = clamped;
  applyUserFilterSet(next[clamped]!);
};

const selectActiveFilterGroup = (index: number) => {
  if (smartEdit.value) {
    selectSmartEditGroup(smartEdit.value, index);
    return;
  }
  const committed = effectiveUserFilterGroups.value.map(cloneFilterSet);
  const clamped = clampSelectedGroup(committed, index);
  filterGroups.value = committed;
  selectedFilterGroup.value = clamped;
  applyUserFilterSet(committed[clamped]!);
};

const openFiltersPaneForGroupEdit = () => {
  if (filtersAsDrawer.value) filtersDrawerOpen.value = true;
  else isFiltersCollapsed.value = false;
  void nextTick(() => {
    filtersPane.value?.querySelector<HTMLElement>(".filter-section-toggle")?.focus();
  });
};

const addOrFilterGroup = () => {
  if (smartEdit.value) {
    addSmartEditGroup(smartEdit.value);
    openFiltersPaneForGroupEdit();
    return;
  }
  const next = addFilterGroup(effectiveUserFilterGroups.value, selectedFilterGroup.value);
  applyUserFilterGroups(next.groups, next.selectedIndex);
  openFiltersPaneForGroupEdit();
};

const deleteActiveFilterGroup = () => {
  if (smartEdit.value) {
    deleteSmartEditGroup(smartEdit.value);
    return;
  }
  const next = deleteFilterGroup(
    effectiveUserFilterGroups.value,
    selectedFilterGroup.value,
    selectedFilterGroup.value,
  );
  applyUserFilterGroups(next.groups, next.selectedIndex);
};

const onGroupUnitClick = (event: MouseEvent, groupIndex: number) => {
  if (event.target instanceof Element && event.target.closest("button")) return;
  selectActiveFilterGroup(groupIndex);
};

const removeFilterChip = (chip: GroupFilterChip) => {
  if (smartEdit.value) {
    removeSmartEditChip(smartEdit.value, chip.groupIndex, chip);
    return;
  }
  const next = removeChipInFilterGroups(
    effectiveUserFilterGroups.value,
    selectedFilterGroup.value,
    chip.groupIndex,
    chip,
  );
  applyUserFilterGroups(next.groups, next.selectedIndex);
};
const clearFilters = () => {
  searchQuery.value = "";
  clearFilterValues();
};
// Clears every filter of every group (and resets to one group with default match choices), keeping search.
const clearFilterValues = () => {
  if (smartEdit.value) {
    smartEdit.value.draftGroups = [emptyFilterSet()];
    smartEdit.value.selectedGroup = 0;
    return;
  }
  applyUserFilterGroups([emptyFilterSet()], 0);
};
const clearSourceFilters = () => {
  paneFilterSources.value = [];
  paneFilterExcludedSources.value = [];
};
const clearEngineFilters = () => {
  paneFilterEngines.value = [];
  paneFilterExcludedEngines.value = [];
};
const clearTagFilters = () => {
  paneFilterTags.value = [];
  paneFilterExcludedTags.value = [];
};
const clearSeriesFilters = () => {
  paneFilterSeries.value = [];
  paneFilterExcludedSeries.value = [];
};

const applyLibraryViewState = (state: LibraryViewState) => {
  layoutMode.value = state.layoutMode;
  cardSize.value = state.cardSize;
  sortBy.value = state.sortBy;
  sortDir.value = state.sortDir;
  applyUserFilterGroups(state.filterGroups, state.filterSelectedGroup);
  isFiltersCollapsed.value = state.isFiltersCollapsed;
  filterSections.value = { ...state.filterSections };
  activeCollection.value = state.activeCollection;
  activeCollectionKind.value = state.activeCollectionKind;
};

const buildLibraryViewState = (): LibraryViewState =>
  normalizeLibraryViewState({
    layoutMode: layoutMode.value,
    cardSize: cardSize.value,
    sortBy: sortBy.value,
    sortDir: sortDir.value,
    filterCollection: filterCollection.value,
    filterStatuses: filterStatuses.value,
    filterInstallState: filterInstallState.value,
    filterMinRating: filterMinRating.value,
    filterThreadStates: filterThreadStates.value,
    filterSourceIssues: filterSourceIssues.value,
    filterSources: filterSources.value,
    filterEngines: filterEngines.value,
    filterTags: filterTags.value,
    filterExcludedSources: filterExcludedSources.value,
    filterExcludedEngines: filterExcludedEngines.value,
    filterExcludedTags: filterExcludedTags.value,
    filterSeries: filterSeries.value,
    filterExcludedSeries: filterExcludedSeries.value,
    filterTagMatch: filterTagMatch.value,
    filterSourceMatch: filterSourceMatch.value,
    filterGroups: effectiveUserFilterGroups.value,
    filterSelectedGroup: selectedFilterGroup.value,
    isFiltersCollapsed: isFiltersCollapsed.value,
    filterSections: filterSections.value,
    activeCollection: activeCollection.value,
    activeCollectionKind: activeCollectionKind.value,
  });

const sameStringArray = (
  left: readonly string[],
  right: readonly string[],
): boolean =>
  left.length === right.length &&
  left.every((value, index) => value === right[index]);

const persistLibraryViewState = () => {
  saveLibraryViewState(localStorage, buildLibraryViewState());
};

const restoreLibraryViewState = () => {
  applyLibraryViewState(restoreSavedLibraryViewState(localStorage));
};

// Sorting depends only on the games and the sort order, so typing in the
// search box re-filters an already sorted list instead of sorting again.
const sortedGames = computed(() =>
  [...games.value].sort((a, b) =>
    compareLibraryGames(a, b, effectiveSort.value.sortBy, effectiveSort.value.sortDir),
  ),
);
// The search filter follows typing after a short pause; clearing is instant.
const appliedSearch = ref("");
let searchTimer: ReturnType<typeof setTimeout> | undefined;
watch(searchQuery, (value) => {
  if (searchTimer) clearTimeout(searchTimer);
  if (!value.trim()) { appliedSearch.value = ""; return; }
  searchTimer = setTimeout(() => { appliedSearch.value = value; }, 150);
}, { immediate: true });
onUnmounted(() => { if (searchTimer) clearTimeout(searchTimer); });

const libraryGames = computed(() =>
  sortedGames.value
    .filter((game) => !isPendingRemoval(game.id) && !isPendingUninstallRemoval(game.id))
    .map(withPendingUninstall),
);

// A saved collection evaluates its own rules across the entire library.
const smartPreview = computed(() => {
  const rules = activePaneGroups.value;
  const count = libraryGames.value.filter(game => gameMatchesFilterGroups(game, rules)).length;
  return activeCollection.value && !smartEdit.value
    ? tCountPlain("library.smart.matches_collection_not_saved", count)
    : tCountPlain("library.smart.matches", count);
});

const filteredGames = computed(() => {
  let result = libraryGames.value;
  // In smart collection edit mode the view is scoped by the edited draft alone,
  // not the stored rules plus the draft or the user's own filters.
  if (smartEdit.value) {
    if (appliedSearch.value.trim())
      result = result.filter((game) =>
        matchesGameSearch(game, appliedSearch.value),
      );
    const draftGroups = smartEdit.value.draftGroups;
    return result.filter((game) => gameMatchesFilterGroups(game, draftGroups));
  }
  // The selected collection tab limits everything below it.
  if (activeCollection.value) {
    if (activeCollectionKind.value === "smart") {
      const smart = activeSmartCollection.value;
      if (smart) {
        result = result.filter((game) => gameMatchesFilterGroups(game, smart.groups));
      }
    } else {
      const activeKey = activeCollection.value.toLowerCase();
      result = result.filter((game) =>
        (game.collections || []).some(
          (name) => name.toLowerCase() === activeKey,
        ),
      );
    }
  }
  if (appliedSearch.value.trim())
    result = result.filter((game) =>
      matchesGameSearch(game, appliedSearch.value),
    );
  const groups = effectiveUserFilterGroups.value;
  return result.filter((game) => gameMatchesFilterGroups(game, groups));
});

// Keep selected games across search and filters; drop only games that leave the library.
watch(() => libraryGames.value.map((game) => game.id), (ids) => selection.prune(ids));

// --- Empty and no-results states ----------------------------------------------
const activeCollectionGameCount = computed(() => {
  if (smartEdit.value) {
    const draftGroups = smartEdit.value.draftGroups;
    return games.value.filter(
      (game) =>
        !isPendingRemoval(game.id) &&
        !isPendingUninstallRemoval(game.id) &&
        gameMatchesFilterGroups(game, draftGroups),
    ).length;
  }
  if (activeCollection.value && activeCollectionKind.value === "smart") {
    const smart = activeSmartCollection.value;
    if (!smart) return 0;
    return games.value.filter(
      (game) =>
        !isPendingRemoval(game.id) &&
        !isPendingUninstallRemoval(game.id) &&
        gameMatchesFilterGroups(game, smart.groups),
    ).length;
  }
  const key = activeCollection.value.toLowerCase();
  return games.value.filter(
    (game) =>
      !isPendingRemoval(game.id) &&
      !isPendingUninstallRemoval(game.id) &&
      (!key || (game.collections || []).some((name) => name.toLowerCase() === key)),
  ).length;
});
const effectiveMinRating = computed<FilterMinRating>(() => {
  const fromGroups = activePaneGroups.value.find((group) => Boolean(group.filterMinRating))?.filterMinRating ?? "";
  if (smartEdit.value) return fromGroups;
  const fromSmart = activeSmartCollection.value?.groups.find((group) => Boolean(group.filterMinRating))?.filterMinRating ?? "";
  return fromGroups || fromSmart;
});
const showAdjustedRating = computed(
  () => Boolean(effectiveMinRating.value) || effectiveSort.value.sortBy === "weighted_rating",
);
const unratedExcludedCount = computed(() => {
  if (!effectiveMinRating.value) return 0;
  let scoped = libraryGames.value;
  if (!smartEdit.value && activeCollection.value && activeCollectionKind.value === "manual") {
    const activeKey = activeCollection.value.toLowerCase();
    scoped = scoped.filter((game) =>
      (game.collections || []).some((name) => name.toLowerCase() === activeKey),
    );
  }
  if (appliedSearch.value.trim()) {
    scoped = scoped.filter((game) => matchesGameSearch(game, appliedSearch.value));
  }
  if (smartEdit.value) {
    return countGamesWithoutRatingData(scoped, activePaneGroups.value, null);
  }
  return countGamesWithoutRatingData(scoped, effectiveUserFilterGroups.value, activeSmartCollection.value?.groups ?? null);
});
const unratedExcludedNote = computed(() => formatUnratedExcludedNote(unratedExcludedCount.value));

const noResultsQuickFilter = computed<FilterCollection>(() =>
  activePaneGroups.value.length === 1 ? activePaneGroups.value[0]!.filterCollection : "All", // i18n-ignore: a saved value
);
const otherFilterCount = computed(
  () => activeFilterCount.value - (noResultsQuickFilter.value !== "All" ? 1 : 0),
);
const noResults = computed(() => describeLibraryNoResults({
  collection: activeCollection.value,
  collectionKind: activeCollectionKind.value,
  collectionGameCount: activeCollectionGameCount.value,
  quickFilter: noResultsQuickFilter.value,
  otherFilterCount: otherFilterCount.value,
  search: appliedSearch.value,
  unratedExcludedCount: unratedExcludedCount.value,
}));
const noResultsSearch = computed(() => appliedSearch.value.trim());
const noResultsIcon = computed(() => {
  if (noResults.value.kind === "smart-collection-empty") return IconSparkles;
  if (noResults.value.kind === "collection-empty") return IconListCheck;
  if (noResults.value.kind === "quick-filter-empty") {
    return collections.find((item) => item.value === filterCollection.value)?.icon ?? IconZoom;
  }
  return IconZoom;
});
// "Look in Discover" only while the catalog is on and installed. Asked each
// time the state shows, because Settings can turn the catalog off.
const discoverAvailable = ref(false);
let discoverStatusRequest = 0;
watch(
  () => displayState.value === "no-results" && noResults.value.kind === "no-match" && !!noResultsSearch.value,
  async (needed) => {
    const request = ++discoverStatusRequest;
    if (!needed) return;
    try {
      const status = await api.getDiscoverStatus();
      if (request === discoverStatusRequest) {
        discoverAvailable.value = status.success !== false && status.enabled !== false && !!status.installed;
      }
    } catch {
      if (request === discoverStatusRequest) discoverAvailable.value = false;
    }
  },
  { immediate: true },
);
const lookInDiscover = () => {
  discoverSession.search = noResultsSearch.value;
  discoverSession.scrollTop = 0;
  void router.push("/discover");
};
const clearSearch = () => {
  searchQuery.value = "";
  searchInput.value?.focus();
};
const GETTING_STARTED_URL = "https://github.com/kirin-3/wLib/wiki/Getting-Started";
const openGettingStarted = async () => {
  try {
    const result = await api.openInBrowser(GETTING_STARTED_URL);
    if (!result.success) notifyError(t("library.guide_failed") + `\n\n${result.error || t("frame.unknown_error")}`);
  } catch (cause) {
    notifyError(t("library.could_not_open_the_user", { reason: String(cause) }));
  }
};
// The first-run ways to add games, after the primary "Import a folder".
// Local ways first, then the optional site integrations (utils/libraryFirstRun.ts).
const FIRST_RUN_ICONS: Record<LibraryFirstRunActionId, typeof IconClock> = {
  add: IconPlus,
  external: IconFileImport,
  extension: IconPuzzle,
  discover: IconCompass,
};
const runFirstRunAction = (id: LibraryFirstRunActionId) => {
  if (id === "add") showAddModal.value = true;
  else if (id === "external") void router.push("/import-export#external");
  else if (id === "extension") void router.push("/extension");
  else void router.push("/discover");
};
const firstRunGroups = computed(() => libraryFirstRunActions({ catalogEnabled: catalogEnabled.value }));

// Sticky context bar (F13): shown once the header, tabs and toolbar scroll out of view.
const libraryHeaderContext = useTemplateRef<HTMLElement>("libraryHeaderContext");
const stickyBarElement = useTemplateRef<HTMLElement>("stickyBarElement");
const stickyContextVisible = ref(false);
const stickyBarHeight = ref(40);
const stickyContext = computed(() =>
  formatStickyContextSummary({
    activeCollection: activeCollection.value,
    activeCollectionKind: activeCollectionKind.value,
    filteredCount: filteredGames.value.length,
    totalCount: libraryGames.value.length,
    activeFilterCount: activeFilterCount.value,
  }),
);
const resultAnnouncement = ref("");
watch([displayState, () => filteredGames.value.length, () => games.value.length, appliedSearch], ([state, count, total, query], _, onCleanup) => {
  if (state !== "list" && state !== "no-results") {
    resultAnnouncement.value = "";
    return;
  }
  const timer = setTimeout(() => {
    const text = query.trim();
    resultAnnouncement.value = count === total
      ? text ? tCountPlain("library.results.all_for", count, { text }) : tCountPlain("common.count.games", count)
      : text ? t("library.results.some_for", { count_shown: count, total, text }) : t("library.results.some", { count_shown: count, total });
  }, 200);
  onCleanup(() => clearTimeout(timer));
}, { immediate: true });

const bottomStack = useTemplateRef<HTMLElement>("bottomStack");
const bottomInset = ref(0);
const libraryScrollerStyle = computed(() => {
  const pad = stickyScrollPaddingTop(stickyBarHeight.value, stickyContextVisible.value);
  return {
    scrollPaddingTop: pad > 0 ? `${pad}px` : undefined,
    scrollPaddingBottom: bottomInset.value ? `${bottomInset.value}px` : undefined,
  };
});
const measureStickyBarHeight = () => {
  if (!stickyContextVisible.value || !stickyBarElement.value) return;
  const measured = toCssPx(stickyBarElement.value.getBoundingClientRect().height);
  if (measured > 0 && Math.abs(measured - stickyBarHeight.value) > 0.5) {
    stickyBarHeight.value = measured;
  }
};
const updateStickyContext = () => {
  const scroller = libraryScroller.value;
  const header = libraryHeaderContext.value;
  if (!scroller || !header || !scroller.isConnected) {
    stickyContextVisible.value = false;
    return;
  }
  const nextVisible = shouldShowStickyContext({
    headerBottomCssPx: toCssPx(header.getBoundingClientRect().bottom),
    scrollerTopCssPx: toCssPx(scroller.getBoundingClientRect().top),
    scrollTopCssPx: scroller.scrollTop,
    hasGames: displayState.value === "list",
    currentlyVisible: stickyContextVisible.value,
  });
  if (nextVisible !== stickyContextVisible.value) {
    stickyContextVisible.value = nextVisible;
  }
  measureStickyBarHeight();
};

// Only the cards near the visible area are in the page (see utils/libraryWindow.ts).
// Empty space above and below them keeps the full scroll height.
const libraryScroller = useTemplateRef<HTMLElement>("libraryScroller");
// The list scrolls inside its own wrapper, even when the page also scrolls.
const listScroller = useTemplateRef<HTMLElement>("listScroller");
const windowScroller = () => (layoutMode.value === "list" ? listScroller.value : libraryScroller.value);
// The grid div or the list tbody, whichever layout is shown.
const windowContainer = ref<HTMLElement | null>(null);
let windowMetrics: WindowMetrics | null = null;
// Set when the layout changes; only then is the pitch taken again (see nextMetrics).
let pitchStale = true;
let measuredWidth = -1;
const originalCovers = ref(false);
const shownWindow = shallowRef<RenderWindow>(renderWindow(0, null, { top: 0, height: 0 }));
let windowView: WindowView = { top: 0, height: 0 };
// The focused card's game: its rows stay in the page while focus is near the screen.
let focusedGameId: number | null = null;
let focusMovedAt = -Infinity;
let focusHoldTimer: ReturnType<typeof setTimeout> | undefined;
// The few rows of a first frame do not give the exact pitch. A new pitch would
// move the page, so the old one stays until the other rows are there.
let keepPitch = false;
// Other cards appear: render the ones on screen first.
const firstFrame = createFirstFrame(() => {
  pitchStale = true;
  updateWindow();
});
const updateWindow = () => {
  const focus = focusedGameId === null ? -1 : filteredGames.value.findIndex((game) => game.id === focusedGameId);
  const moving = performance.now() - focusMovedAt < FOCUS_HOLD_MS;
  const next = renderWindow(filteredGames.value.length, windowMetrics, windowView, focus < 0 ? null : focus, moving, !firstFrame.active);
  if (!sameWindow(next, shownWindow.value)) shownWindow.value = next;
};
const measureWindow = () => {
  const scroller = windowScroller();
  const container = windowContainer.value;
  if (!scroller || !container || !container.isConnected) {
    updateWindow();
    return;
  }
  if (container.clientWidth !== measuredWidth) {
    measuredWidth = container.clientWidth;
    pitchStale = true;
  }
  const style = getComputedStyle(container);
  const columns = layoutMode.value === "list" ? 1 : gridColumnCount(style.gridTemplateColumns);
  const items = container.querySelectorAll<HTMLElement>(":scope > [data-game-id]");
  // Rectangles are in viewport pixels; scroll offsets, the row gap and the
  // padding are in CSS pixels. They differ under the interface scale's zoom.
  const firstItem = items[0];
  if (firstItem) {
    const first = firstItem.getBoundingClientRect();
    // List thumbnails are small. A card's rectangle already has the interface scale.
    originalCovers.value = layoutMode.value !== "list" && cardsNeedOriginals(first.width * window.devicePixelRatio, originalCovers.value);
    const rows = Math.ceil(items.length / columns);
    const lastRowTop = items[(rows - 1) * columns]?.getBoundingClientRect().top ?? first.top;
    const pitch = measuredPitch(toCssPx(first.top), toCssPx(lastRowTop), rows, toCssPx(first.height), Number.parseFloat(style.rowGap) || 0);
    if (pitch > 0) {
      windowMetrics = nextMetrics(windowMetrics, { columns, pitch }, pitchStale && !(firstFrame.active && keepPitch));
      pitchStale = false;
    }
  }
  const stickyInset = layoutMode.value !== "list" && stickyContextVisible.value ? stickyBarHeight.value : 0;
  const origin = toCssPx(container.getBoundingClientRect().top - scroller.getBoundingClientRect().top) - scroller.clientTop + scroller.scrollTop;
  windowView = { top: scroller.scrollTop + stickyInset - origin, height: Math.max(0, scroller.clientHeight - stickyInset) };
  Object.assign(keptLibraryWindow, { key: `${layoutMode.value} ${cardSize.value}`, metrics: windowMetrics, height: windowView.height });
  updateWindow();
};
const focusFirstResult = async (event: KeyboardEvent) => {
  if (event.isComposing || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
  event.preventDefault();
  clearTimeout(searchTimer);
  appliedSearch.value = searchQuery.value;
  const first = filteredGames.value[0];
  if (!first) return;
  // A previous search may have unmounted the list, or left its first row virtualized.
  await nextTick();
  windowScroller()?.scrollTo({ top: 0, behavior: "instant" });
  measureWindow();
  await nextTick();
  if (document.activeElement === searchInput.value)
    windowContainer.value?.querySelector<HTMLElement>(`[data-game-id="${first.id}"]`)?.focus();
};
/** Focus a game after the list changed, unless a dialog is open or the user went on to another control. */
const focusShownGame = async (id?: number) => {
  measureWindow();
  await nextTick();
  if (modalStack.length || !focusIsFree(windowContainer.value)) return;
  const card = id === undefined ? "[data-game-id][data-controller-primary]" : `[data-game-id="${id}"]`;
  // Without an id, the place was just restored and must stay.
  (windowContainer.value?.querySelector<HTMLElement>(card) ?? searchInput.value)?.focus({ preventScroll: id === undefined });
};
const renderedGames = computed(() => {
  const { start, end } = shownWindow.value;
  const list = filteredGames.value;
  return start === 0 && end >= list.length ? list : list.slice(start, end);
});
watch([filteredGames, layoutMode, cardSize], ([games, layout, size], [oldGames, oldLayout, oldSize]) => {
  const sameLayout = layout === oldLayout && size === oldSize;
  if (sameLayout && !showsOtherGames(oldGames, games, shownWindow.value, (game) => game.id)) return;
  firstFrame.hold();
  keepPitch = sameLayout;
  updateWindow();
});
// Measure again after the shown cards change: the columns and the position come
// from them. The pitch is taken again only after a layout change.
watch([filteredGames, layoutMode, cardSize], () => {
  pitchStale = true;
  measureWindow();
  updateStickyContext();
}, { flush: "post" });
watch(shownWindow, measureWindow, { flush: "post" });
watch([displayState, tvModeActive], () => {
  updateStickyContext();
}, { flush: "post" });
watch(stickyContextVisible, () => {
  measureStickyBarHeight();
  measureWindow();
}, { flush: "post" });
// Scroll padding helps native navigation, but focus can already be in place
// when the sticky actions appear or wrap. Leave room for the focus outline.
const revealAboveActions = () => {
  const target = document.activeElement;
  const scroller = libraryScroller.value;
  const stack = bottomStack.value;
  if (!stack || !scroller || !target?.matches(":focus-visible") || !windowContainer.value?.contains(target)) return;
  const rect = target.getBoundingClientRect();
  const overlap = toCssPx(rect.bottom - stack.getBoundingClientRect().top) + 6;
  if (overlap > 0) scroller.scrollTop += Math.ceil(overlap);
};
let windowResize: ResizeObserver | null = null;
watch([libraryScroller, listScroller, windowContainer, libraryHeaderContext, bottomStack, searchInput], (elements) => {
  windowResize?.disconnect();
  if (!bottomStack.value) bottomInset.value = 0;
  if (typeof ResizeObserver === "undefined") return;
  windowResize ??= new ResizeObserver((entries) => {
    const search = entries.find(entry => entry.target === searchInput.value);
    if (search) {
      // contentRect excludes both icon gutters. Allow 24em for the full prompt.
      const em = parseFloat(getComputedStyle(search.target).fontSize);
      searchPlaceholder.value = search.contentRect.width >= 24 * em
        ? t("library.search_titles_aliases_developer_tags")
        : t("library.search_games");
    }
    if (bottomStack.value && entries.some(entry => entry.target === bottomStack.value)) {
      bottomInset.value = Math.ceil(toCssPx(bottomStack.value.getBoundingClientRect().height)) + 6;
      revealAboveActions();
    }
    measureWindow();
    updateStickyContext();
  });
  for (const element of elements) if (element) windowResize.observe(element, { box: "border-box" });
}, { flush: "post" });
onUnmounted(() => {
  windowResize?.disconnect();
  firstFrame.stop();
  clearTimeout(focusHoldTimer);
});
// A single floating comparison keeps full versions readable without changing
// row pitch. Anchor it to the focused control as keyboard scrolling settles.
const versionTip = shallowRef<{ game: GameRecord; style: { left: string; top?: string; bottom?: string } } | null>(null);
const updateVersionTip = () => {
  const target = document.activeElement;
  const item = target?.closest<HTMLElement>("[data-game-id]");
  if (!target || !item || !windowContainer.value?.contains(item) || !target.matches(":focus-visible")) {
    versionTip.value = null;
    return;
  }
  const clipped = Array.from(item.querySelectorAll(".card-version, .row-version-text, .update-marker-version"))
    .some((el) => el.scrollWidth > el.clientWidth);
  const game = clipped && renderedGames.value.find((entry) => entry.id === Number(item.dataset.gameId));
  if (!game || !hasAvailableUpdate(game)) {
    versionTip.value = null;
    return;
  }
  const rect = target.getBoundingClientRect();
  const left = `clamp(0.5rem, ${toCssPx(rect.left)}px, var(--app-vw) - 26.5rem)`;
  const style = rect.top > window.innerHeight - rect.bottom
    ? { left, bottom: `${toCssPx(window.innerHeight - rect.top) + 6}px` }
    : { left, top: `${toCssPx(rect.bottom) + 6}px` };
  versionTip.value = { game, style };
};
const trackWindowFocus = (event: FocusEvent) => {
  revealAboveActions();
  updateVersionTip();
  const target = event.target instanceof Element ? event.target : null;
  const card = windowContainer.value && target && windowContainer.value.contains(target) ? target.closest<HTMLElement>("[data-game-id]") : null;
  const id = card ? Number(card.dataset.gameId) : null;
  if (id === focusedGameId) return;
  focusedGameId = id;
  if (id === null) return;
  // Keep the focused card while the smooth scroll catches up, then let the
  // distance limit apply again.
  focusMovedAt = performance.now();
  clearTimeout(focusHoldTimer);
  focusHoldTimer = setTimeout(updateWindow, FOCUS_HOLD_MS + 50);
  measureWindow();
};
const libraryGridStyle = computed(() => ({
  "--card-scale": cardScales[cardSize.value],
  paddingTop: `${shownWindow.value.padTop}px`,
  paddingBottom: `calc(3rem + ${shownWindow.value.padBottom}px)`,
}));
const handleCardClick = (game: GameRecord, event: MouseEvent | KeyboardEvent) => {
  const ids = filteredGames.value.map((item) => item.id);
  if (event.shiftKey) selection.selectRange(ids, game.id);
  else if (event.ctrlKey || event.metaKey || selecting.value || selectedIds.value.size) selection.toggle(game.id);
  else openDetail(game);
  if (!selectedIds.value.size) selecting.value = false;
};
const toggleFromMenu = (gameId: number) => {
  selection.toggle(gameId);
  if (!selectedIds.value.size) selecting.value = false;
  closeContextMenu();
};
const clearSelection = () => { selection.clear(); selecting.value = false; };
// Cards and rows expose their selected state only in selection mode, so a card
// that opens details is not announced as an unchecked item.
const selectionMode = computed(() => selecting.value || selectedIds.value.size > 0);
const dismissSearchOrSelection = () => {
  if (searchQuery.value && document.activeElement === searchInput.value) {
    clearSearch();
    return true;
  }
  if (!selectionMode.value) return false;
  clearSelection();
  return true;
};
const libraryItemHint = computed(() =>
  selectionMode.value
    ? t("library.hint.enter_toggles_selection_shift_enter")
    : t("library.hint.enter_opens_details_ctrl_enter"),
);

const visibleGameIds = computed(() => new Set(filteredGames.value.map((game) => game.id)));
const selectionSummary = computed(() =>
  summarizeLibrarySelection(libraryGames.value, visibleGameIds.value, selectedIds.value),
);
const selectedGames = computed(() => selectionSummary.value.selected);
const hiddenSelectedIds = computed(() => new Set(selectionSummary.value.hidden.map((game) => game.id)));
const bulkBusy = ref(false);
// Kept current by the app-wide update-status poll.
const bulkChecking = updateCheckRunning;
const bulkSavesBusy = ref(false);
const bulkWineOpen = ref(false);
const uninstallVersion = ref<number>();
const uninstallOpen = ref(false);
const uninstallTargets = ref<GameRecord[]>([]);
const uninstallHiddenIds = ref<ReadonlySet<number>>(new Set());
const moveOpen = ref(false);
const moveTargets = ref<GameRecord[]>([]);
const moveHiddenIds = ref<ReadonlySet<number>>(new Set());
const gameMoves = useGameMoves();
// The built-in player's video dialog, opened from a launch result.
const webMediaOpen = ref(false);
const webMediaGame = ref<GameRecord | null>(null);
const webMediaTarget = ref("");
const webMediaInfo = ref<WebMediaInfo | null>(null);
const webMediaCode = ref("");
const webMediaDialog = ref<InstanceType<typeof WebMediaDialog> | null>(null);
const webMediaJobs = useWebMediaConversion();
const openUninstall = (targets: GameRecord[], hiddenIds: ReadonlySet<number> = new Set(), targetId?: number) => {
  uninstallVersion.value = targetId;
  const installed = targets.filter((game) => isInstalled(game));
  if (!installed.length) { notifyError(t("library.bulk.none_installed_error")); return; }
  uninstallTargets.value = installed;
  uninstallHiddenIds.value = new Set(installed.filter((game) => hiddenIds.has(game.id)).map((game) => game.id));
  uninstallOpen.value = true;
};
const openMove = (targets: GameRecord[], hiddenIds: ReadonlySet<number> = new Set()) => {
  const installed = targets.filter((game) => isInstalled(game));
  if (!installed.length) { notifyError(t("library.bulk.none_installed_error")); return; }
  moveTargets.value = installed;
  moveHiddenIds.value = new Set(installed.filter((game) => hiddenIds.has(game.id)).map((game) => game.id));
  moveOpen.value = true;
};
// Game Detail stays open under the Uninstall dialog, so Cancel goes back to it.
// A confirmed uninstall of the shown game closes it.
const confirmUninstall = (targets: GameRecord[], options: UninstallOptions) => {
  if (showDetailModal.value && targets.some((game) => game.id === selectedGame.value?.id)) {
    void detailModal.value?.requestClose({ force: true });
  }
  scheduleUninstall(targets, options);
};
const moveStarted = (queued: number) => {
  if (queued) notify(tCountPlain("library.bulk.games_move_in_the_background", queued), "info");
  gameMoves.refresh();
};
const bulkPlatform = ref("");
const bulkTagSuggestions = computed(() => [...new Set(games.value.flatMap((game) => gameTags(game)))].sort((a, b) => a.localeCompare(b)));
const eligibleUpdates = computed(() => selectedGames.value.filter((game) => hasAvailableUpdate(game)));
const eligibleDownloads = computed(() => downloadReviewIds(eligibleUpdates.value, game => ({
  canDownload: canDownloadGameUpdate(game),
  running: runningGameIds.value.has(game.id) || updateDownloads.runningGames.value.includes(game.id),
  downloadJob: updateDownloads.updateJobFor(game.id),
})));
const eligibleChecks = computed(() => selectedGames.value.filter(canCheckGame));
const eligibleF95Refreshes = computed(() => selectedGames.value.filter((game) => !!game.f95_url));
const findLinksCatalogState = ref<FindLinksCatalogState>("ready");
const findLinksReviewOpen = ref(false);
const findLinksReviewEntries = ref<FindLinksReviewEntry[]>([]);
const refreshFindLinksCatalogState = async () => {
  try {
    const status = await api.getDiscoverStatus();
    if (!status?.success) return;
    if (!status.enabled) findLinksCatalogState.value = "off";
    else if (status.ready) findLinksCatalogState.value = "ready";
    else findLinksCatalogState.value = "preparing";
  } catch {
    // Keep last known state if bridge call fails.
  }
};
watch(
  () => selectedIds.value.size > 0,
  (hasSelection) => {
    if (hasSelection) void refreshFindLinksCatalogState();
  },
);
onMounted(() => {
  onWebviewReady(() => {
    void loadPlatformCapabilities().then((capabilities) => { bulkPlatform.value = capabilities.platform; });
    void refreshFindLinksCatalogState();
  });
});
type BulkUpdate = (id: number, fields: Record<string, unknown>) => Promise<{ success?: boolean | undefined; error?: string | undefined }>;
const bulkUpdate: BulkUpdate = (id, fields) => api.updateGame(id, fields);
// Shared by the newer field actions: one library refresh, one summary toast, one Undo.
const bulkResultText = ({ changed, skipped, failed }: { changed: number; skipped: number; failed: number }): string =>
  failed
    ? t("library.bulk.changed_skipped_failed", { changed, skipped, failed })
    : t("library.bulk.changed_skipped", { changed, skipped });
const runBulkFields = async (
  targets: GameRecord[],
  apply: (game: GameRecord) => Promise<{ success?: boolean | undefined; error?: string | undefined }> | null,
  snapshot: (game: GameRecord) => () => Promise<{ success?: boolean | undefined; error?: string | undefined }>,
) => {
  bulkBusy.value = true;
  try {
    const result = await api.withLibraryBatch(() => runBulk(targets, async (game) => apply(game), snapshot));
    if (result.changed) notifyUndo(bulkResultText(result), () => api.withLibraryBatch(result.undo));
    else notifyError(t("library.bulk.none_changed", { skipped: result.skipped, failed: result.failed }));
  } finally { bulkBusy.value = false; }
};
const applyBulkWine = (choice: WineChoice) => {
  const running = runningGameIds.value;
  void runBulkFields(
    [...selectedGames.value],
    (game) => {
      if (!wineApplicable(game, running)) return null;
      const fields: Record<string, unknown> = {};
      if (choice.prefix.mode === "folder" && (game.custom_prefix || "") !== choice.prefix.path) fields.custom_prefix = choice.prefix.path;
      if (choice.prefix.mode === "default" && (game.custom_prefix || "") !== "") fields.custom_prefix = "";
      if (choice.runner.mode === "set" && (game.proton_version || "") !== choice.runner.path) fields.proton_version = choice.runner.path;
      if (choice.runner.mode === "global" && (game.proton_version || "") !== "") fields.proton_version = "";
      return Object.keys(fields).length ? bulkUpdate(game.id, fields) : null;
    },
    (game) => runtimeSnapshot(game, bulkUpdate),
  );
};
const bulkBackupSaves = async (targets: GameRecord[]) => {
  if (bulkSavesBusy.value) return;
  bulkSavesBusy.value = true;
  try {
    const counts = await runBulkSaveBackup(targets, (id) => api.backupGameSaves(id));
    const summary = counts.failed
      ? t("library.bulk.backed_up_skipped_failed", { backed_up: counts.backedUp, skipped: counts.skipped, failed: counts.failed })
      : t("library.bulk.backed_up_skipped", { backed_up: counts.backedUp, skipped: counts.skipped });
    if (counts.backedUp || !counts.failed) notify(summary, counts.failed ? "info" : "success", t("library.bulk.save_backup"));
    else notifyError(summary);
  } finally { bulkSavesBusy.value = false; }
};
// Bulk "Set series…": one call; Undo puts each game back in its old series.
const bulkSetSeries = async (games: GameRecord[], name: string) => {
  bulkBusy.value = true;
  try {
    const result = await api.setGamesSeries(games.map((game) => game.id), name.trim());
    if (!result.success) {
      notifyError(result.error || t("library.bulk.could_not_set_the_series"));
      return;
    }
    const before = result.before || [];
    const message = result.name
      ? tCountPlain("library.series.put_in", before.length, { name: result.name })
      : tCountPlain("library.series.took_out", before.length);
    notifyUndo(message, async () => {
      const groups = new Map<string, number[]>();
      for (const entry of before) groups.set(entry.series, [...(groups.get(entry.series) || []), entry.id]);
      for (const [series, ids] of groups) {
        const undo = await api.setGamesSeries(ids, series);
        if (!undo.success) {
          notifyError(undo.error || t("library.bulk.could_not_undo_the_series"));
          return;
        }
      }
    });
  } finally {
    bulkBusy.value = false;
  }
};
const runBulkGameMatchApply = async (
  entries: GameMatchApplyEntry[],
  alreadySkipped: number,
  openReviewCount: number,
  noAdditions = 0,
) => {
  if (!entries.length) {
    if (!openReviewCount) {
      notify(findLinksNothingMessage(alreadySkipped, noAdditions), "info");
    }
    return;
  }
  const result = await api.withLibraryBatch(() =>
    applyBulkGameMatches(
      entries,
      (gameId, key, mode, allowLive, selected) =>
        api.applyGameMatch(gameId, key, mode, allowLive, selected),
      (gameId, added, token) => api.undoGameMatch(gameId, added, token),
      (gameId, site, allowLive) => api.unlinkGameThread(gameId, site, allowLive),
    ),
  );
  const totalSkipped = alreadySkipped + result.skipped;
  if (result.changed) {
    notifyUndo(
      formatMigrateToast(result.changed, totalSkipped, result.failed, result.versionSkippedGames),
      () => api.withLibraryBatch(result.undo),
    );
  } else {
    notifyError(result.failed
      ? t("library.bulk.none_updated_failed", { skipped: totalSkipped, failed: result.failed })
      : t("library.bulk.none_updated", { skipped: totalSkipped }));
  }
};

const bulkFindLinks = async (allSelected: GameRecord[]) => {
  // Every selected game: linked games can gain sources, never lose threads.
  const applicable = allSelected;
  if (!applicable.length) return;
  bulkBusy.value = true;
  try {
    const matchedById: Record<string, NonNullable<Awaited<ReturnType<typeof api.matchLibraryGames>>["results"]>[string]> = {};
    let backendSkipped = 0;
    let noAdditions = 0;
    for (const chunk of chunkArray(applicable.map((game) => game.id))) {
      const resp = await api.matchLibraryGames(chunk);
      if (!resp?.success) {
        if (resp?.error_code === "catalog_off") {
          findLinksCatalogState.value = "off";
          notifyError(t("library.bulk.find_or_change_sources_needs"));
        } else if (resp?.error_code === "not_ready") {
          findLinksCatalogState.value = "preparing";
          notifyError(t("library.bulk.catalog_not_ready_error"));
        } else {
          notifyError(resp?.error || t("library.bulk.could_not_match_games"));
        }
        return;
      }
      if (resp.results) {
        Object.assign(matchedById, resp.results);
      }
      backendSkipped += resp.skipped?.length ?? 0;
      noAdditions += resp.no_additions?.length ?? 0;
    }

    const sureEntries: GameMatchApplyEntry[] = [];
    const reviewEntries: FindLinksReviewEntry[] = [];
    for (const game of applicable) {
      const result = matchedById[String(game.id)];
      if (!result) continue;
      if (isAutoApplyMatch(result) && result.match) {
        const selected = defaultSelection(result.match);
        // A sure match that adds nothing new (every site taken) needs no write.
        if (selected.length) {
          sureEntries.push({ game, action: "apply", key: result.match.key, mode: "add", selected });
        }
      } else {
        reviewEntries.push({
          game,
          folder: result.folder ?? folderNameFromExePath(game.exe_path),
          result,
        });
      }
    }

    await runBulkGameMatchApply(sureEntries, backendSkipped, reviewEntries.length, noAdditions);

    if (reviewEntries.length) {
      findLinksReviewEntries.value = reviewEntries;
      findLinksReviewOpen.value = true;
    }
  } finally {
    bulkBusy.value = false;
  }
};

const applyFindLinksReview = async (selections: FindLinksReviewSelection[]) => {
  if (!selections.length) return;
  bulkBusy.value = true;
  try {
    await runBulkGameMatchApply(selections, 0, 0);
  } finally {
    bulkBusy.value = false;
  }
};

const bulkAction = async (action: string, value = "") => {
  if (bulkBusy.value) return;
  const summary = selectionSummary.value;
  if (action === "review-downloads") {
    await openDownloadReview(router, eligibleDownloads.value);
    return;
  }
  const games = [...summary.selected];
  if (action === "remove") {
    if (summary.hiddenCount > 0) {
      const confirmed = await confirmAction(bulkRemoveWithHiddenConfirmOptions(summary));
      if (!confirmed) return;
    }
    scheduleRemoval(games);
    return;
  }
  if (action === "uninstall") { openUninstall(games, hiddenSelectedIds.value); return; }
  if (action === "move") { openMove(games, hiddenSelectedIds.value); return; }
  if (action === "backup-saves") { await bulkBackupSaves(games); return; }
  if (action === "stop-checks" || action === "resume-checks") {
    const off = action === "stop-checks";
    await runBulkFields(games, (game) => {
      if (off ? game.update_checks_off || !canCheckGame(game) : !game.update_checks_off) return null;
      return bulkUpdate(game.id, { update_checks_off: off });
    }, (game) => checksSnapshot(game, bulkUpdate));
    return;
  }
  if (action === "launch-mode") {
    const running = runningGameIds.value;
    await runBulkFields(games, (game) => launchModeApplicable(game, value, running) ? bulkUpdate(game.id, { launch_mode: value }) : null, (game) => launchModeSnapshot(game, bulkUpdate));
    return;
  }
  if (action === "sandbox-on" || action === "sandbox-off") {
    const enable = action === "sandbox-on";
    const affectedGames = games.filter((game) => !!game.sandbox_enabled !== enable);
    const affected = affectedGames.length;
    if (!enable && affected) {
      const blocked = bulkPlatform.value === "windows"
        ? affectedGames.filter((game) => !!game.block_network).length
        : 0;
      const blockedNote = blocked
        ? ` ${tCountPlain("library.bulk.no_internet_note", blocked)}`
        : "";
      const message = tCountPlain("library.bulk.sandbox_off_question", affected) + blockedNote;
      if (!(await confirmAction({ title: t("library.bulk.bulk_action.title"), message, confirmLabel: t("library.bulk.bulk_action.confirm_button"), danger: true }))) return;
    }
    await runBulkFields(games, (game) => !!game.sandbox_enabled === enable ? null : bulkUpdate(game.id, { sandbox_enabled: enable }), (game) => sandboxSnapshot(game, bulkUpdate));
    return;
  }
  if (action === "no-internet-on" || action === "no-internet-off") {
    const enable = action === "no-internet-on";
    if (!enable) {
      const affected = games.filter((game) => !!game.block_network).length;
      if (affected && !(await confirmAction({
        title: t("library.bulk.bulk_action.turn_no_internet_off"),
        message: tCountPlain("library.bulk.bulk_action.message", affected),
        confirmLabel: t("library.bulk.bulk_action.no_internet_off"),
        danger: true,
      }))) return;
    }
    await runBulkFields(
      games,
      (game) => {
        const applies = enable ? noInternetOnApplicable(game, bulkPlatform.value) : !!game.block_network;
        return applies ? bulkUpdate(game.id, { block_network: enable }) : null;
      },
      (game) => blockNetworkSnapshot(game, bulkUpdate),
    );
    return;
  }
  if (action === "add-tag" || action === "remove-tag") {
    await runBulkFields(games, (game) => {
      const csv = action === "add-tag" ? addTagCsv(game, value) : removeTagCsv(game, value);
      return csv === null ? null : bulkUpdate(game.id, { tags: csv, tags_user_edited: true });
    }, (game) => tagsSnapshot(game, bulkUpdate));
    return;
  }
  if (action === "series") {
    await bulkSetSeries(games, value);
    return;
  }
  if (action === "engine") {
    await runBulkFields(games, (game) => isEngine(game.engine, value) ? null : bulkUpdate(game.id, { engine: value }), (game) => engineSnapshot(game, bulkUpdate));
    return;
  }
  if (action === "find-links") {
    await bulkFindLinks(games);
    return;
  }
  if (action === "refresh-info") {
    const ids = games.filter((game) => !!game.f95_url).map((game) => game.id);
    if (!ids.length || bulkChecking.value) return;
    bulkBusy.value = true;
    try {
      const result = await api.checkAllUpdates(ids, { refreshInfo: true });
      if (!result.success) throw new Error(result.error || t("library.bulk.could_not_start_the_f95"));
      bulkChecking.value = true;
      notify(tCountPlain("library.bulk.refreshing_f95_info_for_games", ids.length, { number_2: formatFixed(games.length - ids.length) }), "info", t("library.bulk.f95_info_refresh"), { label: t("library.bulk.open_updates"), run: () => { void router.push("/updates"); } });
    } catch (error) { notifyError(String(error)); } finally { bulkBusy.value = false; }
    return;
  }
  if (action === "check") {
    const ids = games.filter(canCheckGame).map((game) => game.id);
    if (!ids.length || bulkChecking.value) return;
    bulkBusy.value = true;
    try {
      const result = await api.checkAllUpdates(ids);
      if (!result.success) throw new Error(result.error || t("library.bulk.could_not_start_update_check"));
      bulkChecking.value = true;
      notify(tCountPlain("library.bulk.checking_games_skipped", ids.length, { number_2: formatFixed(games.length - ids.length) }), "info", t("library.bulk.update_check"), { label: t("library.bulk.open_updates"), run: () => { void router.push("/updates"); } });
    } catch (error) { notifyError(String(error)); } finally { bulkBusy.value = false; }
    return;
  }
  bulkBusy.value = true;
  try {
    // One library refresh for the whole batch, not one per game.
    const result = await api.withLibraryBatch(() => runBulk(games, async (game) => {
      if (action === "status") return normalizePlayStatus(game.play_status, game.status) === value ? null : api.updateGame(game.id, { play_status: value });
      if (action === "favorite" || action === "unfavorite") {
        const favorite = action === "favorite";
        return !!game.is_favorite === favorite ? null : api.updateGame(game.id, { is_favorite: favorite });
      }
      if (action === "add" || action === "remove-collection") {
        const old = game.collections || [];
        const has = old.some((name) => name.toLowerCase() === value.toLowerCase());
        if ((action === "add") === has) return null;
        return api.setGameCollections(game.id, action === "add" ? [...old, value] : old.filter((name) => name.toLowerCase() !== value.toLowerCase()));
      }
      if (!hasAvailableUpdate(game)) return null;
      return action === "updated" ? api.markGameUpdated(game) : api.updateGame(game.id, { skipped_version: game.latest_version || "" });
    }, (game) => {
      if (action === "status") return statusSnapshot(game, (id, fields) => api.updateGame(id, fields));
      if (action === "updated") return versionSnapshot(game, (id, fields) => api.updateGame(id, fields));
      if (action === "add" || action === "remove-collection") { const old = [...(game.collections || [])]; return () => api.setGameCollections(game.id, old); }
      const fields = action === "skip" ? { skipped_version: game.skipped_version || "" } : { is_favorite: !!game.is_favorite };
      return () => api.updateGame(game.id, fields);
    }));
    if (result.changed) notifyUndo(bulkResultText(result), () => api.withLibraryBatch(result.undo));
    else notifyError(t("library.bulk.none_changed", { skipped: result.skipped, failed: result.failed }));
  } finally { bulkBusy.value = false; }
};

// Tab counts show each collection's size and ignore the active filters.
const collectionCounts = computed(() => {
  const valid = new Set(userCollections.value.map((name) => name.toLowerCase()));
  const counts = new Map<string, number>();
  games.value.forEach((game) =>
    (game.collections || []).forEach((name) => {
      const key = name.toLowerCase();
      if (!valid.has(key)) return;
      counts.set(key, (counts.get(key) || 0) + 1);
    }),
  );
  return counts;
});

const collectionCount = (name: string): number =>
  collectionCounts.value.get(name.toLowerCase()) || 0;

// Smart tab counts depend only on games and the smart collection rules, never
// on search or the user's own filters.
const smartCounts = computed(() => {
  const counts = new Map<string, number>();
  const allGames = games.value;
  for (const smart of smartCollections.value) {
    let total = 0;
    for (const game of allGames) {
      if (gameMatchesFilterGroups(game, smart.groups)) total += 1;
    }
    counts.set(smart.name.toLowerCase(), total);
  }
  return counts;
});

const smartCount = (name: string): number =>
  smartCounts.value.get(name.toLowerCase()) || 0;

const applyTabSortForSmart = (name: string) => {
  const key = name.toLowerCase();
  const smart = smartCollections.value.find((entry) => entry.name.toLowerCase() === key);
  tabSort.value = smart?.sort ? { ...smart.sort } : null;
};

// The sort of a smart collection that the page had before it was unloaded in
// the tray. It comes back once the collections are there.
let keptTabSort: SortState | null = null;
const applyKeptTabSort = () => {
  const kept = keptTabSort;
  keptTabSort = null;
  if (kept?.sortBy && kept.sortDir && activeCollectionKind.value === "smart" && activeCollection.value) tabSort.value = { ...kept };
};

const endSmartEdit = () => {
  if (smartEdit.value) {
    const parked = restoreParkedUserFilters(smartEdit.value);
    smartEdit.value = null;
    applyUserFilterGroups(parked.groups, parked.selectedGroup);
  }
  smartEditError.value = "";
  smartEditSaveAsNewOpen.value = false;
  smartEditNewName.value = "";
};

const selectCollectionTab = async (name: string, kind: CollectionTabKind = "manual") => {
  const nextKind: CollectionTabKind = name ? kind : "manual";
  if (
    smartEdit.value &&
    (activeCollection.value !== name || activeCollectionKind.value !== nextKind)
  ) {
    if (!(await confirmLeaveSmartEdit())) return;
  }
  activeCollection.value = name;
  activeCollectionKind.value = nextKind;
  if (nextKind === "smart" && name) applyTabSortForSmart(name);
  else tabSort.value = null;
  void scrollSelectedCollectionTabIntoView();
};

const applyCollectionsFromPayload = (collections: string[] | undefined) => {
  if (Array.isArray(collections)) {
    userCollections.value = [...collections];
    collectionsLoaded.value = true;
  }
};

const validateNewSmartCollectionName = (
  rawName: string,
  options: { allowReplaceSmart?: boolean; ignoreSmartName?: string } = {},
): string => {
  const name = rawName.trim();
  if (!name || name.length > 40) return t("library.collection.collection_names_must_contain_1");
  const key = name.toLowerCase();
  if (key === "all") return t("library.collection.all_is_reserved");
  if (userCollections.value.some((entry) => entry.toLowerCase() === key)) {
    return t("library.collection.collection_named_already_exists", { name });
  }
  if (!options.allowReplaceSmart) {
    const ignored = options.ignoreSmartName?.toLowerCase();
    if (
      savedPresets.value.some(
        (preset) => preset.name.toLowerCase() === key && preset.name.toLowerCase() !== ignored,
      )
    ) {
      return t("library.collection.collection_named_already_exists", { name });
    }
  }
  return "";
};

const ensurePresetsLoadedForSave = async (): Promise<boolean> => {
  if (presetsLoaded.value) return true;
  const loaded = await readPresetsForSave(() => api.getSettings(), savedPresets.value, false);
  if (!loaded.loaded) return false;
  savedPresets.value = loaded.presets;
  presetsLoaded.value = true;
  return true;
};

const applyUserFilterSet = (set: LibraryFilterSet) => {
  filterCollection.value = set.filterCollection;
  filterStatuses.value = [...set.filterStatuses];
  filterOwnership.value = set.filterOwnership;
  filterInstallState.value = set.filterInstallState;
  filterMinRating.value = set.filterMinRating;
  filterThreadStates.value = [...set.filterThreadStates];
  filterSourceIssues.value = [...set.filterSourceIssues];
  filterSources.value = [...set.filterSources];
  filterEngines.value = [...set.filterEngines];
  filterTags.value = [...set.filterTags];
  filterExcludedSources.value = [...set.filterExcludedSources];
  filterExcludedEngines.value = [...set.filterExcludedEngines];
  filterExcludedTags.value = [...set.filterExcludedTags];
  filterSeries.value = [...set.filterSeries];
  filterExcludedSeries.value = [...set.filterExcludedSeries];
  filterTagMatch.value = set.filterTagMatch;
  filterSourceMatch.value = set.filterSourceMatch;
};

const saveCurrentFiltersAsSmartCollection = async (rawName: string): Promise<string> => {
  const name = rawName.trim();
  const nameError = validateNewSmartCollectionName(name, { allowReplaceSmart: true });
  if (nameError) return nameError;
  if (!(await ensurePresetsLoadedForSave())) {
    return t("library.collection.could_not_load_your_smart");
  }
  const existing = savedPresets.value.find(
    (preset) => preset.name.toLowerCase() === name.toLowerCase(),
  );
  if (
    existing &&
    !(await confirmAction({
      title: t("library.collection.save_current_filters_as_smart_collection.title"),
      message: t("library.collection.save_current_filters_as_smart_collection.message", { name }),
      confirmLabel: t("common.button.replace"),
      danger: true,
    }))
  ) {
    return "__cancelled__";
  }
  const previousGroups = effectiveUserFilterGroups.value.map(cloneFilterSet);
  const previousSelectedGroup = selectedFilterGroup.value;
  const previousSort: SortState = { sortBy: sortBy.value, sortDir: sortDir.value };
  const previousCollection = activeCollection.value;
  const previousCollectionKind = activeCollectionKind.value;
  const previousTabSort = tabSort.value ? { ...tabSort.value } : null;
  const replacedPreset = existing ? { ...existing } : null;

  const preset: LibraryFilterPreset = buildFilterPresetFromGroups(
    name,
    effectiveUserFilterGroups.value,
    { sortBy: sortBy.value, sortDir: sortDir.value },
  );
  const next = existing
    ? savedPresets.value.map((entry) => (entry === existing ? preset : entry))
    : [...savedPresets.value, preset];
  const result = await api.saveLibraryFilterPresets(next);
  if (!result.success) {
    return result.error || t("library.collection.could_not_save_the_smart");
  }
  savedPresets.value = next;
  applyUserFilterGroups([emptyFilterSet()], 0);
  activeCollection.value = preset.name;
  activeCollectionKind.value = "smart";
  applyTabSortForSmart(preset.name);
  void scrollSelectedCollectionTabIntoView();
  notifyUndo(t("library.collection.saved", { name: preset.name }), async () => {
    const targetKey = preset.name.toLowerCase();
    const restored = replacedPreset
      ? savedPresets.value.map((entry) =>
          entry.name.toLowerCase() === targetKey ? replacedPreset : entry,
        )
      : savedPresets.value.filter(
          (entry) => entry.name.toLowerCase() !== targetKey,
        );
    const undoResult = await api.saveLibraryFilterPresets(restored);
    if (!undoResult.success) {
      notifyError(undoResult.error || t("library.collection.could_not_undo_saving"));
      return;
    }
    savedPresets.value = restored;
    if (smartEdit.value?.name.toLowerCase() === targetKey) endSmartEdit();
    activeCollection.value = previousCollection;
    activeCollectionKind.value = previousCollectionKind;
    tabSort.value = previousTabSort ? { ...previousTabSort } : null;
    applyUserFilterGroups(previousGroups, previousSelectedGroup);
    sortBy.value = previousSort.sortBy;
    sortDir.value = previousSort.sortDir;
    void scrollSelectedCollectionTabIntoView();
  });
  return "";
};

const openCreateCollectionMenu = async (event: MouseEvent | KeyboardEvent) => {
  closeCollectionTabMenu(false);
  const trigger =
    (event.currentTarget as HTMLElement | null) || addCollectionButton.value;
  const rect = trigger?.getBoundingClientRect?.();
  const rawX = rect ? rect.left : 8;
  const rawY = rect ? rect.bottom + 4 : 8;
  createCollectionMenu.value = { x: Math.max(8, rawX), y: Math.max(8, rawY) };
  await nextTick();
  const menu = createCollectionMenuElement.value;
  if (createCollectionMenu.value && menu) {
    createCollectionMenu.value = {
      x: Math.max(
        8,
        Math.min(createCollectionMenu.value.x, window.innerWidth - menu.getBoundingClientRect().width - 8),
      ),
      y: Math.max(
        8,
        Math.min(createCollectionMenu.value.y, window.innerHeight - menu.getBoundingClientRect().height - 8),
      ),
    };
  }
  menu?.querySelector<HTMLButtonElement>("button")?.focus();
};

const closeCreateCollectionMenu = (restoreFocus = true) => {
  if (!createCollectionMenu.value) return;
  createCollectionMenu.value = null;
  if (restoreFocus) addCollectionButton.value?.focus();
};

const toggleCreateCollectionMenu = (event: MouseEvent) => {
  if (createCollectionMenu.value) closeCreateCollectionMenu();
  else void openCreateCollectionMenu(event);
};

const openManageCollections = () => {
  closeCreateCollectionMenu(false);
  void router.push("/settings#collections");
};

const startInlineCollectionCreate = async (kind: CollectionTabKind = "manual") => {
  closeCreateCollectionMenu(false);
  collectionError.value = "";
  createCollectionKind.value = kind;
  showNewCollectionInline.value = true;
  await nextTick();
  newCollectionInput.value?.focus();
};

const cancelInlineCollectionCreate = () => {
  showNewCollectionInline.value = false;
  createCollectionKind.value = "manual";
  newCollectionName.value = "";
  collectionError.value = "";
};

const createCollectionFromTab = async () => {
  const name = newCollectionName.value.trim();
  if (!name) {
    collectionError.value = t("library.collection.enter_a_collection_name");
    return;
  }
  if (createCollectionKind.value === "smart") {
    const error = await saveCurrentFiltersAsSmartCollection(name);
    if (error === "__cancelled__") return;
    if (error) {
      collectionError.value = error;
      return;
    }
    cancelInlineCollectionCreate();
    return;
  }
  const result = await api.createCollection(name);
  if (!result.success) {
    collectionError.value = result.error || t("library.collection.could_not_create_the_collection");
    return;
  }
  applyCollectionsFromPayload(result.collections);
  cancelInlineCollectionCreate();
};

const handleFloatingMenuKeyboard = (
  event: KeyboardEvent,
  menuElement: HTMLElement | null,
  close: (restoreFocus?: boolean) => void,
) => {
  if (event.key === "Escape") {
    event.preventDefault();
    event.stopPropagation();
    close(true);
    return;
  }
  if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
  const items = [...(menuElement?.querySelectorAll<HTMLButtonElement>('button[role="menuitem"]') ?? [])];
  if (!items.length) return;
  event.preventDefault();
  event.stopPropagation();
  const current = items.indexOf(document.activeElement as HTMLButtonElement);
  let next = 0;
  if (event.key === "ArrowDown") next = current < 0 ? 0 : (current + 1) % items.length;
  else if (event.key === "ArrowUp") next = current < 0 ? items.length - 1 : (current - 1 + items.length) % items.length;
  else if (event.key === "End") next = items.length - 1;
  items[next]?.focus();
};

let collectionTabMenuTrigger: HTMLElement | null = null;
const openCollectionTabMenu = async (
  name: string,
  kind: CollectionTabKind,
  event: MouseEvent | KeyboardEvent,
) => {
  event.preventDefault();
  closeCreateCollectionMenu(false);
  collectionTabMenuTrigger =
    (event.target as HTMLElement)?.closest?.("button") ||
    (event.currentTarget as HTMLElement) ||
    null;
  const rect = collectionTabMenuTrigger?.getBoundingClientRect?.();
  const isContextClick =
    event instanceof MouseEvent && event.type === "contextmenu" && (event.clientX !== 0 || event.clientY !== 0);
  const rawX = isContextClick ? event.clientX : rect ? rect.left : 8;
  const rawY = isContextClick ? event.clientY : rect ? rect.bottom + 4 : 8;
  collectionTabMenu.value = { name, kind, x: Math.max(8, rawX), y: Math.max(8, rawY) };
  await nextTick();
  // The menu is 15rem wide: clamp against its measured size so actions
  // stay inside the window next to a tab near the right edge.
  const menu = collectionTabMenuElement.value;
  if (collectionTabMenu.value && menu) {
    collectionTabMenu.value = {
      ...collectionTabMenu.value,
      x: Math.max(
        8,
        Math.min(collectionTabMenu.value.x, window.innerWidth - menu.getBoundingClientRect().width - 8),
      ),
      y: Math.max(
        8,
        Math.min(collectionTabMenu.value.y, window.innerHeight - menu.getBoundingClientRect().height - 8),
      ),
    };
  }
  menu?.querySelector<HTMLButtonElement>("button")?.focus();
};

const closeCollectionTabMenu = (restoreFocus = true) => {
  if (!collectionTabMenu.value) return;
  collectionTabMenu.value = null;
  if (restoreFocus) collectionTabMenuTrigger?.focus();
};

const toggleCollectionTabMenu = (
  name: string,
  kind: CollectionTabKind,
  event: MouseEvent,
) => {
  if (collectionTabMenu.value?.name === name && collectionTabMenu.value.kind === kind) {
    closeCollectionTabMenu(true);
    return;
  }
  void openCollectionTabMenu(name, kind, event);
};

const startCollectionRename = async (name: string, kind: CollectionTabKind = "manual") => {
  closeCollectionTabMenu(false);
  collectionError.value = "";
  renamingCollection.value = { name, kind };
  renameCollectionDraft.value = name;
  await nextTick();
  const input = collectionTabsElement.value?.querySelector<HTMLInputElement>(
    "[data-rename-input]",
  );
  input?.focus();
  input?.select();
};

const cancelCollectionRename = () => {
  renamingCollection.value = null;
  renameCollectionDraft.value = "";
  collectionError.value = "";
};

const commitCollectionRename = async () => {
  const target = renamingCollection.value;
  const newName = renameCollectionDraft.value.trim();
  if (!target) return;
  const { name: oldName, kind } = target;
  if (!newName || newName === oldName) {
    cancelCollectionRename();
    return;
  }
  if (kind === "smart") {
    const nameError = validateNewSmartCollectionName(newName, { ignoreSmartName: oldName });
    if (nameError) {
      collectionError.value = nameError;
      return;
    }
    if (!(await ensurePresetsLoadedForSave())) {
      collectionError.value = t("library.collection.could_not_load_your_smart_collections");
      return;
    }
    const oldKey = oldName.toLowerCase();
    const next = savedPresets.value.map((preset) =>
      preset.name.toLowerCase() === oldKey ? { ...preset, name: newName } : preset,
    );
    const result = await api.saveLibraryFilterPresets(next);
    if (!result.success) {
      collectionError.value = result.error || t("library.collection.could_not_rename_the_smart");
      return;
    }
    savedPresets.value = next;
    if (
      activeCollectionKind.value === "smart" &&
      activeCollection.value.toLowerCase() === oldKey
    ) {
      activeCollection.value = newName;
    }
    // Edits in progress belong to the renamed collection; under the old name a
    // later Save would add a second collection instead of updating this one.
    if (smartEdit.value && smartEdit.value.name.toLowerCase() === oldKey) {
      smartEdit.value.name = newName;
    }
    cancelCollectionRename();
    return;
  }
  const result = await api.renameCollection(oldName, newName);
  if (!result.success) {
    collectionError.value = result.error || t("library.collection.could_not_rename_the_collection");
    return;
  }
  applyCollectionsFromPayload(result.collections);
  if (
    activeCollectionKind.value === "manual" &&
    activeCollection.value.toLowerCase() === oldName.toLowerCase()
  ) {
    activeCollection.value = newName;
  }
  cancelCollectionRename();
};

const deleteCollectionFromTab = async (name: string, kind: CollectionTabKind = "manual") => {
  closeCollectionTabMenu(false);
  if (kind === "smart") {
    if (
      !(await confirmAction({
        title: t("library.collection.delete_collection_from_tab.title"),
        message: t("library.collection.delete_collection_from_tab.message", { name }),
        confirmLabel: t("common.button.delete"),
        danger: true,
      }))
    ) {
      return;
    }
    if (!(await ensurePresetsLoadedForSave())) {
      notifyError(t("library.collection.could_not_load_your_smart_collections"));
      return;
    }
    const key = name.toLowerCase();
    const next = savedPresets.value.filter((preset) => preset.name.toLowerCase() !== key);
    const result = await api.saveLibraryFilterPresets(next);
    if (!result.success) {
      notifyError(result.error || t("library.collection.could_not_delete_the_smart"));
      return;
    }
    // The user confirmed the delete, so its unsaved edits go too. Asking to
    // save them on the way to "All" would write the deleted collection back.
    if (smartEdit.value?.name.toLowerCase() === key) endSmartEdit();
    if (
      activeCollectionKind.value === "smart" &&
      activeCollection.value.toLowerCase() === key
    ) {
      await selectCollectionTab("", "manual");
    }
    savedPresets.value = next;
    return;
  }
  const count = collectionCount(name);
  const message = count
    ? tCountPlain("library.collection.delete_with_games", count, { name })
    : t("library.collection.delete_empty", { name });
  if (!(await confirmAction({ title: t("library.collection.delete_collection_from_tab.delete_collection"), message, confirmLabel: t("common.button.delete"), danger: true }))) return;
  const result = await api.deleteCollection(name);
  if (!result.success) {
    notifyError(result.error || t("library.collection.could_not_delete_the_collection"));
    return;
  }
  if (
    activeCollectionKind.value === "manual" &&
    activeCollection.value.toLowerCase() === name.toLowerCase()
  ) {
    await selectCollectionTab("", "manual");
  }
  applyCollectionsFromPayload(result.collections);
};

const saveSmartCollectionEdit = async (): Promise<boolean> => {
  if (!smartEdit.value || !smartEditCanSave.value) return false;
  smartEditError.value = "";
  if (!(await ensurePresetsLoadedForSave())) {
    smartEditError.value = t("library.collection.could_not_load_your_smart_collections");
    return false;
  }
  const targetKey = smartEdit.value.name.toLowerCase();
  const updated = buildPresetFromEditState(smartEdit.value);
  const exists = savedPresets.value.some((preset) => preset.name.toLowerCase() === targetKey);
  const next = exists
    ? savedPresets.value.map((preset) => (preset.name.toLowerCase() === targetKey ? updated : preset))
    : [...savedPresets.value, updated];
  const result = await api.saveLibraryFilterPresets(next);
  if (!result.success) {
    smartEditError.value = result.error || t("library.collection.could_not_save_the_smart");
    return false;
  }
  const savedSort = { ...smartEdit.value.sort };
  savedPresets.value = next;
  tabSort.value = savedSort;
  endSmartEdit();
  notify(t("library.collection.saved", { name: updated.name }), "success");
  return true;
};

const openSmartEditSaveAsNew = async () => {
  if (!smartEdit.value || !smartEditCanSave.value) return;
  smartEditError.value = "";
  smartEditNewName.value = "";
  smartEditSaveAsNewOpen.value = true;
  await nextTick();
  if (smartEditSaveAsNewInput.value) controllerFocusText(smartEditSaveAsNewInput.value);
};

const closeSmartEditSaveAsNew = () => {
  smartEditSaveAsNewOpen.value = false;
  smartEditNewName.value = "";
  smartEditError.value = "";
  void nextTick(() => smartEditSaveAsNewButton.value?.focus());
};

const saveSmartCollectionEditAsNew = async () => {
  if (!smartEdit.value || !smartEditCanSave.value) return;
  smartEditError.value = "";
  const nameError = validateNewSmartCollectionName(smartEditNewName.value);
  if (nameError) {
    smartEditError.value = nameError;
    return;
  }
  if (!(await ensurePresetsLoadedForSave())) {
    smartEditError.value = t("library.collection.could_not_load_your_smart_collections");
    return;
  }
  const created = buildPresetFromEditState(smartEdit.value, smartEditNewName.value);
  const next = [...savedPresets.value, created];
  const result = await api.saveLibraryFilterPresets(next);
  if (!result.success) {
    smartEditError.value = result.error || t("library.collection.could_not_save_the_smart");
    return;
  }
  const previousCollection = activeCollection.value;
  const previousCollectionKind = activeCollectionKind.value;
  const previousTabSort = tabSort.value ? { ...tabSort.value } : null;
  const createdSort = { ...smartEdit.value.sort };
  savedPresets.value = next;
  endSmartEdit();
  activeCollection.value = created.name;
  activeCollectionKind.value = "smart";
  tabSort.value = createdSort;
  void scrollSelectedCollectionTabIntoView();
  notifyUndo(t("library.collection.saved", { name: created.name }), async () => {
    const targetKey = created.name.toLowerCase();
    const restored = savedPresets.value.filter(
      (entry) => entry.name.toLowerCase() !== targetKey,
    );
    const undoResult = await api.saveLibraryFilterPresets(restored);
    if (!undoResult.success) {
      notifyError(undoResult.error || t("library.collection.could_not_undo_saving"));
      return;
    }
    savedPresets.value = restored;
    if (smartEdit.value?.name.toLowerCase() === targetKey) endSmartEdit();
    activeCollection.value = previousCollection;
    activeCollectionKind.value = previousCollectionKind;
    tabSort.value = previousTabSort ? { ...previousTabSort } : null;
    void scrollSelectedCollectionTabIntoView();
  });
};

const confirmLeaveSmartEdit = async (): Promise<boolean> => {
  if (!smartEdit.value) return true;
  if (!smartEditDirty.value) {
    endSmartEdit();
    return true;
  }
  const canSave = smartEditCanSave.value;
  const choice = await confirmThreeWay({
    title: t("library.collection.confirm_leave_smart_edit.title"),
    message: canSave
      ? t("library.collection.confirm_leave_smart_edit.message", { smart_edit: smartEdit.value.name })
      : t("library.collection.confirm_leave_smart_edit.has_unsaved_changes_but_needs", { smart_edit: smartEdit.value.name }),
    confirmLabel: t("common.button.save"),
    confirmDisabled: !canSave,
    secondaryLabel: t("library.collection.discard"),
    secondaryDanger: true,
    cancelLabel: t("library.collection.confirm_leave_smart_edit.cancel_button"),
  });
  if (choice === "cancel") return false;
  if (choice === "confirm") return await saveSmartCollectionEdit();
  endSmartEdit();
  return true;
};

const cancelSmartCollectionEdit = async () => {
  await confirmLeaveSmartEdit();
};

// --- Links from a game's tag, developer or engine (utils/filterLinks.ts) ---------
interface FilterLinkSnapshot {
  groups: LibraryFilterSet[];
  selectedGroup: number;
  collection: string;
  collectionKind: CollectionTabKind;
  /** Null for the collection's stored sort, also while the collections still load. */
  tabSort: SortState | null;
  search: string;
  scrollTop: number;
  listScrollTop: number;
}
let filterLinkToast: number | null = null;
const closeFilterLinkToast = () => {
  if (filterLinkToast !== null) dismissToast(filterLinkToast);
  filterLinkToast = null;
};
onUnmounted(closeFilterLinkToast);
const setSearchNow = (text: string) => {
  searchQuery.value = text;
  appliedSearch.value = text;
};
/** Show All games with one value as the only filter. `values` are its spellings. */
const applyFilterTarget = async ({ target, values }: FilterLink) => {
  const before: FilterLinkSnapshot = {
    groups: effectiveUserFilterGroups.value.map(cloneFilterSet),
    selectedGroup: selectedFilterGroup.value,
    collection: activeCollection.value,
    collectionKind: activeCollectionKind.value,
    tabSort: tabSort.value ? { ...tabSort.value } : null,
    search: searchQuery.value,
    scrollTop: libraryScroller.value?.scrollTop ?? 0,
    listScrollTop: listScroller.value?.scrollTop ?? 0,
  };
  applyUserFilterGroups([libraryFilterSet(target.kind, values)]);
  setSearchNow("");
  await selectCollectionTab("");
  filterLinkToast = notifyUndo(filterMessage(target), () => undoFilterTarget(before), { key: "filter-link", keepFocus: true });
  // The dialog gives focus back to the card that opened it, then the list changes.
  await nextTick();
  libraryScroller.value?.scrollTo({ top: 0, behavior: "instant" });
  listScroller.value?.scrollTo({ top: 0, behavior: "instant" });
  await focusShownGame(filteredGames.value[0]?.id);
};
const undoFilterTarget = async (before: FilterLinkSnapshot) => {
  filterLinkToast = null;
  if (!(await confirmLeaveSmartEdit())) return;
  // The collection can be gone since then, and its stored sort can be new.
  const smart = before.collectionKind === "smart";
  const ready = smart ? presetsLoaded.value : collectionsLoaded.value;
  const collection = ready
    ? normalizeActiveCollection(before.collection, userCollections.value, before.collectionKind, smartCollections.value.map((entry) => entry.name))
    : before.collection;
  applyUserFilterGroups(before.groups, before.selectedGroup);
  setSearchNow(before.search);
  await selectCollectionTab(collection, before.collectionKind);
  if (smart && collection && before.tabSort) tabSort.value = { ...before.tabSort };
  await nextTick();
  // The list needs its full height before it can scroll.
  measureWindow();
  await nextTick();
  libraryScroller.value?.scrollTo({ top: before.scrollTop, behavior: "instant" });
  listScroller.value?.scrollTo({ top: before.listScrollTop, behavior: "instant" });
  await focusShownGame();
};
/** The dialog saves its fields, then a rule edit asks, then the dialog closes. */
const followFilterLink = async (link: FilterLink) => {
  if (!(await detailModal.value?.requestClose({ beforeClose: confirmLeaveSmartEdit }))) return;
  if (link.page === "library") {
    await applyFilterTarget(link);
    return;
  }
  handOverFilter(link);
  const opened = await router.push("/discover").then((failure) => !failure, () => false);
  if (!opened) dropFilter();
};

// The Library unmounts on another page, so unsaved rule edits would be lost
// without asking. Query-only changes on this route do not leave it.
onBeforeRouteLeave(() => confirmLeaveSmartEdit());

const startSmartCollectionEdit = async (name: string) => {
  closeCollectionTabMenu(false);
  if (smartEdit.value) {
    if (smartEdit.value.name.toLowerCase() === name.toLowerCase()) return;
    if (!(await confirmLeaveSmartEdit())) return;
  }
  const key = name.toLowerCase();
  const smart = smartCollections.value.find((entry) => entry.name.toLowerCase() === key);
  if (!smart) return;
  if (
    activeCollectionKind.value !== "smart" ||
    activeCollection.value.toLowerCase() !== key
  ) {
    activeCollection.value = smart.name;
    activeCollectionKind.value = "smart";
    tabSort.value = smart.sort ? { ...smart.sort } : null;
    void scrollSelectedCollectionTabIntoView();
  }
  const fallbackSort: SortState = tabSort.value ?? { sortBy: sortBy.value, sortDir: sortDir.value };
  smartEdit.value = startSmartCollectionEditState(smart, fallbackSort, {
    groups: effectiveUserFilterGroups.value,
    selectedGroup: selectedFilterGroup.value,
  });
  smartEditError.value = "";
  smartEditSaveAsNewOpen.value = false;
  smartEditNewName.value = "";
  savePresetOpen.value = false;
  if (filtersAsDrawer.value) filtersDrawerOpen.value = true;
  else isFiltersCollapsed.value = false;
};

// Arrow keys move focus and selection across the tab strip.
const handleCollectionTabsKeyboard = (event: KeyboardEvent) => {
  const target = event.target as HTMLElement | null;
  // Leave caret keys alone in the inline rename/create controls. No tab button
  // lives inside that form, so this also stops the keys from stealing focus
  // while a rename is being typed.
  if (target?.tagName === "INPUT" || target?.closest("form")) return;
  if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
  const tabs = [
    ...(collectionTabsElement.value?.querySelectorAll<HTMLButtonElement>(
      "[data-collection-tab]",
    ) ?? []),
  ];
  if (!tabs.length) return;
  event.preventDefault();
  const activeEl = document.activeElement as HTMLButtonElement | null;
  if (activeEl?.hasAttribute("data-collection-tab-more")) {
    const activeIdx = Math.max(0, tabs.findIndex((t) => t.getAttribute("aria-selected") === "true"));
    if (event.key === "ArrowLeft") {
      tabs[activeIdx]?.focus();
      return;
    }
    const targetIdx =
      event.key === "Home"
        ? 0
        : event.key === "End"
          ? tabs.length - 1
          : (activeIdx + 1) % tabs.length;
    const tab = tabs[targetIdx];
    tab?.focus();
    if (tab) {
      const kind: CollectionTabKind = tab.dataset.collectionKind === "smart" ? "smart" : "manual";
      void selectCollectionTab(tab.dataset.collection ?? "", kind);
    }
    return;
  }
  const index = tabs.indexOf(activeEl as HTMLButtonElement);
  let next: number;
  if (event.key === "ArrowLeft") next = index === -1 ? 0 : (index - 1 + tabs.length) % tabs.length;
  else if (event.key === "ArrowRight") next = index === -1 ? 0 : (index + 1) % tabs.length;
  else if (event.key === "Home") next = 0;
  else next = tabs.length - 1;
  const tab = tabs[next];
  tab?.focus();
  if (tab) {
    const kind: CollectionTabKind = tab.dataset.collectionKind === "smart" ? "smart" : "manual";
    void selectCollectionTab(tab.dataset.collection ?? "", kind);
  }
};

const scrollSelectedCollectionTabIntoView = async () => {
  await nextTick();
  collectionTabsElement.value
    ?.querySelector('[aria-selected="true"]')
    ?.scrollIntoView({ block: "nearest", inline: "nearest" });
};

const gameInCollection = (game: GameRecord, name: string): boolean => {
  const key = name.toLowerCase();
  return (game.collections || []).some((entry) => entry.toLowerCase() === key);
};

// The context menu holds its own copy of the game, so membership is written to
// both it and the library list. Updating before the save lets a second toggle
// build on the first even while the first is still in flight.
const setLocalMembership = (gameId: number, names: string[]) => {
  gamesStore.patch(gameId, { collections: names });
  if (contextMenu.value?.game.id === gameId) contextMenu.value.game.collections = names;
};

const toggleGameCollection = async (game: GameRecord, name: string) => {
  const key = name.toLowerCase();
  const current =
    games.value.find((entry) => entry.id === game.id)?.collections || game.collections || [];
  const next = current.some((entry) => entry.toLowerCase() === key)
    ? current.filter((entry) => entry.toLowerCase() !== key)
    : [...current, name];
  setLocalMembership(game.id, next);
  const result = await api.setGameCollections(game.id, next);
  if (!result.success) {
    notifyError(result.error || t("library.collection.could_not_update_the_collection"));
    // Undo the optimistic change first so the open menu is right even if the
    // reload fails, then take whatever the database actually stored.
    setLocalMembership(game.id, current);
    await loadGames();
    const refreshed = games.value.find((entry) => entry.id === game.id);
    if (refreshed) setLocalMembership(game.id, refreshed.collections || []);
  }
};

const createCollectionForGame = async (game: GameRecord, name: string) => {
  const result = await api.createCollection(name, game.id);
  if (!result.success) return result.error || t("library.collection.could_not_create_the_collection");
  applyCollectionsFromPayload(result.collections);
  await loadGames();
  const refreshed = games.value.find((entry) => entry.id === game.id);
  if (refreshed) setLocalMembership(game.id, refreshed.collections || []);
  return "";
};

const contextCreateForGame = async (game: GameRecord) => {
  const name = contextNewCollectionName.value.trim();
  if (!name) {
    contextNewCollectionError.value = t("library.collection.enter_a_collection_name");
    return;
  }
  const error = await createCollectionForGame(game, name);
  if (error) {
    contextNewCollectionError.value = error;
    return;
  }
  contextNewCollectionName.value = "";
  contextNewCollectionError.value = "";
};

// Saving current filters as a smart collection from the chip row.
const saveFilterPreset = async () => {
  const error = await saveCurrentFiltersAsSmartCollection(newPresetName.value);
  if (error === "__cancelled__") return;
  if (error) {
    presetError.value = error;
    return;
  }
  newPresetName.value = "";
  presetError.value = "";
  savePresetOpen.value = false;
  void nextTick(() => {
    if (document.activeElement === document.body) {
      collectionTabsElement.value?.querySelector<HTMLElement>('[aria-selected="true"]')?.focus();
    }
  });
};

const openSavePreset = async () => {
  presetError.value = "";
  savePresetOpen.value = true;
  await nextTick();
  if (savePresetInput.value) controllerFocusText(savePresetInput.value);
};

// The chip row (and its save field) disappears when the last filter is removed
// or when the user switches to a smart tab.
watch(
  [hasActiveFilters, activeCollectionKind],
  ([active, kind]) => {
    if ((!active || kind === "smart") && savePresetOpen.value) {
      savePresetOpen.value = false;
      newPresetName.value = "";
      presetError.value = "";
    }
  },
);

const closeSavePreset = () => {
  savePresetOpen.value = false;
  newPresetName.value = "";
  presetError.value = "";
  void nextTick(() => savePresetButton.value?.focus());
};

const updatingId = ref<number | null>(null);
const modalUpdateState = ref<ModalUpdateState>({
  running: false,
  type: "",
  message: "",
});
let modalUpdateTimeout: ReturnType<typeof setTimeout> | null = null;
// The game the modal's update check and its notice belong to.
const modalUpdateGameId = ref<number | null>(null);
const idleUpdateState: ModalUpdateState = { running: false, type: "", message: "" };
const shownModalUpdateState = computed(() =>
  selectedGame.value && modalUpdateGameId.value === selectedGame.value.id ? modalUpdateState.value : idleUpdateState,
);

const clearModalUpdateState = () => {
  if (modalUpdateTimeout) {
    clearTimeout(modalUpdateTimeout);
    modalUpdateTimeout = null;
  }
  modalUpdateState.value = { running: false, type: "", message: "" };
};

const showModalUpdateNotice = (type: UpdateNotice["type"], message: string) => {
  if (modalUpdateTimeout) {
    clearTimeout(modalUpdateTimeout);
  }
  modalUpdateState.value = { running: false, type, message };
  modalUpdateTimeout = setTimeout(() => {
    modalUpdateState.value = { running: false, type: "", message: "" };
    modalUpdateTimeout = null;
  }, 5000);
};

const closeLaunchTargetMenus = () => {
  openLaunchTargetMenuId.value = null;
};

const toggleLaunchTargetMenu = (game: GameRecord) => {
  openLaunchTargetMenuId.value =
    openLaunchTargetMenuId.value === game.id ? null : game.id;
};

// `ids`: load only these games (a partial refresh event); otherwise the whole list.
const loadGames = async (ids: number[] | null = null) => {
  if (!gamesLoaded.value) loadError.value = null;
  if (!(await (ids ? gamesStore.refreshGames(ids) : gamesStore.refresh()))) {
    if (!gamesLoaded.value) loadError.value = t("library.your_library_could");
    return;
  }
  loadError.value = null;
  if (selectedGame.value) {
    const selectedId = selectedGame.value.id;
    const updated = games.value.find((g) => g.id === selectedId);
    // An unchanged game keeps its object, so the open modal is left alone.
    if (updated && updated !== toRaw(selectedGame.value)) selectedGame.value = updated;
  }
};

const loadRunningGames = () => refreshRunningGames(() => api.getRunningGames());

// Sync and imports can replace the collection list and presets, not just games.
let settingsRequest = 0;
const loadLibrarySettings = async () => {
  const request = ++settingsRequest;
  try {
    const settings = await api.getSettings();
    // A slow older read must not overwrite collections or presets that a
    // newer sync/import refresh already applied.
    if (request !== settingsRequest) return;
    catalogEnabled.value = !!settings.catalog_enabled;
    lcPlus.value = !!settings.lc_plus;
    customStatuses.value = settings.custom_play_statuses || [];
    customStatusesLoaded.value = true;
    const hadPresets = presetsLoaded.value;
    applyCollectionsFromPayload(settings.collections);
    savedPresets.value = settings.library_filter_presets || [];
    presetsLoaded.value = true;
    // Apply the restored smart tab's stored sort once settings arrive.
    if (!hadPresets && activeCollectionKind.value === "smart" && activeCollection.value) {
      const normalized = normalizeActiveCollection(
        activeCollection.value,
        userCollections.value,
        "smart",
        smartCollections.value.map((entry) => entry.name),
      );
      if (normalized) {
        activeCollection.value = normalized;
        applyTabSortForSmart(normalized);
      } else {
        activeCollection.value = "";
        activeCollectionKind.value = "manual";
        tabSort.value = null;
      }
      applyKeptTabSort();
    }
  } catch (error) {
    console.error("Failed to load library settings", error);
  }
};

const handleLibraryRefresh = (event: Event) => {
  // A change that named its games reloads only them; a change to one game
  // does not change the collections or presets, so their settings stay.
  const ids = refreshEventGameIds(event);
  void loadGames(ids);
  void loadRunningGames();
  if (!ids) void loadLibrarySettings();
  if (ownershipReviewCandidates.value.length > 0) {
    void loadOwnershipReview();
  }
};

// --- One-time legacy ownership upgrade review -------------------------------
const onboarding = useOnboarding();
// Setup can change the catalog while this view stays mounted behind it.
// Update both entry points immediately and supersede any older settings read.
watch(onboarding.open, (open) => {
  if (open) return;
  catalogEnabled.value = onboarding.catalogEnabled.value;
  void loadLibrarySettings();
});
const openSourcesFromIntro = () => {
  void onboarding.dismissIntro();
  void router.push({ path: "/settings", hash: "#sources" });
};
const ownershipReviewCandidates = ref<OwnershipReviewCandidate[]>([]);
const ownershipReviewOpen = ref(false);
const ownershipReviewSubmitting = ref(false);
const ownershipReviewError = ref("");

const loadOwnershipReview = async () => {
  try {
    const res = await api.getOwnershipReview();
    if (res.success && !res.dismissed && Array.isArray(res.candidates)) {
      ownershipReviewCandidates.value = res.candidates;
      if (res.candidates.length === 0) ownershipReviewOpen.value = false;
    } else {
      ownershipReviewCandidates.value = [];
      ownershipReviewOpen.value = false;
    }
  } catch (err) {
    console.error("Failed to load ownership review", err);
  }
};

const openOwnershipReview = () => {
  ownershipReviewError.value = "";
  ownershipReviewOpen.value = true;
};

const applyOwnershipReview = async (gameIds: number[]) => {
  if (ownershipReviewSubmitting.value) return;
  ownershipReviewSubmitting.value = true;
  ownershipReviewError.value = "";
  try {
    const res = await api.applyOwnershipReview(gameIds);
    if (!res.success) {
      ownershipReviewError.value = res.error || t("library.ownership.could_not_update_ownership");
      return;
    }
    ownershipReviewCandidates.value = [];
    ownershipReviewOpen.value = false;
    const count = res.updated ?? 0;
    if (count > 0) {
      notify(
        tCountPlain("library.ownership.marked_games_as_owned", count),
        "success",
        t("library.ownership.ownership_updated"),
      );
    }
  } catch (err) {
    ownershipReviewError.value = err instanceof Error ? err.message : t("library.ownership.could_not_update_ownership");
  } finally {
    ownershipReviewSubmitting.value = false;
  }
};

const dismissOwnershipReview = async () => {
  if (ownershipReviewSubmitting.value) return;
  ownershipReviewSubmitting.value = true;
  ownershipReviewError.value = "";
  try {
    const res = await api.dismissOwnershipReview();
    if (!res.success) {
      ownershipReviewError.value = res.error || t("library.ownership.could_not_dismiss_ownership_review");
      return;
    }
    ownershipReviewCandidates.value = [];
    ownershipReviewOpen.value = false;
  } catch (err) {
    ownershipReviewError.value = err instanceof Error ? err.message : t("library.ownership.could_not_dismiss_ownership_review");
  } finally {
    ownershipReviewSubmitting.value = false;
  }
};

// --- Catalog match review ------------------------------------------------------
// Background suggestions for unlinked games (core/match_review.py). Nothing is
// saved until the user applies; Later hides the bar until new suggestions come.
const matchReviewCount = ref(0);
const matchReviewHiddenAt = ref(-1);
const matchReviewOpen = ref(false);
const matchReviewBusy = ref(false);
const matchReviewProgress = ref("");
const matchReviewEntries = ref<MatchReviewEntry[]>([]);
const showMatchReviewBar = computed(
  () => !!matchReviewProgress.value || (matchReviewCount.value > 0 && matchReviewCount.value > matchReviewHiddenAt.value),
);

const loadMatchReviewCount = async () => {
  try {
    const res = await api.getMatchReview(false);
    matchReviewCount.value = res.success ? (res.count ?? 0) : 0;
  } catch (err) {
    console.error("Failed to load match review", err);
  }
};

const handleMatchReviewEvent = (event: Event) => {
  const detail = (event as CustomEvent<{ count?: unknown }>).detail;
  const count = typeof detail?.count === "number" ? detail.count : 0;
  matchReviewCount.value = count;
  if (count === 0) matchReviewHiddenAt.value = -1;
};

const openMatchReview = async () => {
  if (matchReviewBusy.value || matchReviewProgress.value) return;
  matchReviewBusy.value = true;
  try {
    const res = await api.getMatchReview(true);
    if (!res.success) {
      notifyError(res.error || t("library.matches.could_not_load_suggested_matches"));
      return;
    }
    const byId = new Map(games.value.map((game) => [game.id, game]));
    matchReviewEntries.value = reviewEntries(res.rows ?? [], byId);
    matchReviewCount.value = matchReviewEntries.value.length;
    if (!matchReviewEntries.value.length) {
      notify(t("library.matches.no_suggested_matches_right_now"), "info");
      return;
    }
    matchReviewOpen.value = true;
  } finally {
    matchReviewBusy.value = false;
  }
};

const hideMatchReview = () => {
  matchReviewHiddenAt.value = matchReviewCount.value;
};

const rejectMatchSuggestion = async (game: GameRecord, key: string) => {
  const row = matchReviewEntries.value.find(entry => entry.game.id === game.id);
  if (!row) return;
  const res = await api.rejectMatchSuggestion(game.id, key, row.revision);
  if (!res.success) {
    notifyError(res.error || t("library.matches.could_not_save_the_rejection"));
    return;
  }
  matchReviewEntries.value = withoutCandidate(matchReviewEntries.value, game.id, key, res.revision);
  matchReviewCount.value = matchReviewEntries.value.length;
  if (!matchReviewEntries.value.length) matchReviewOpen.value = false;
};

const excludeFromMatchReview = async (game: GameRecord) => {
  const res = await api.setGameMatchExcluded(game.id, true);
  if (!res.success) {
    notifyError(res.error || t("library.matches.could_not_save_the_choice"));
    return;
  }
  matchReviewEntries.value = withoutGame(matchReviewEntries.value, game.id);
  matchReviewCount.value = matchReviewEntries.value.length;
  if (!matchReviewEntries.value.length) matchReviewOpen.value = false;
  notifyUndo(t("library.matches.stays_local_only", { title: game.title }), async () => {
    await api.setGameMatchExcluded(game.id, false);
  });
};

const runReviewChange = async <T,>(progress: string, action: () => Promise<T>) => {
  matchReviewProgress.value = progress;
  try {
    return await action();
  } catch (err) {
    notifyError(err instanceof Error ? err.message : t("library.matches.could_not_update_suggested_matches"));
    return null;
  } finally {
    matchReviewProgress.value = "";
    void loadMatchReviewCount();
  }
};

const applyMatchReview = async (selections: FindLinksReviewSelection[]) => {
  if (matchReviewProgress.value) return;
  const revisions = new Map(matchReviewEntries.value.map(entry => [entry.game.id, entry.revision]));
  const items = approveItems(selections.flatMap(pick => {
    const revision = revisions.get(pick.game.id);
    return pick.action === "apply" && revision
      ? [{ game: pick.game, key: pick.key, selected: pick.selected, revision }]
      : [];
  }));
  if (!items.length) return;
  const res = await runReviewChange(t("library.matches.linking_selected_games"), () => api.approveMatchReview(items));
  if (!res) return;
  if (!res.success) {
    notifyError(res.error || t("library.matches.could_not_link_the_games"));
    return;
  }
  const applied = res.applied ?? [];
  const failed = res.failed ?? [];
  const message = formatApproveOutcome(applied.length, failed);
  if (applied.length && res.undo_token) {
    const token = res.undo_token;
    notifyUndo(message, async () => {
      const undo = await runReviewChange(t("library.matches.undoing_selected_links"), () => api.undoMatchReview(token));
      if (!undo) return;
      if (!undo.success) {
        notifyError(undo.error || t("library.matches.could_not_undo"));
        return;
      }
      if (undo.kept?.length) notify(formatUndoOutcome(undo.restored?.length ?? 0, undo.kept), "info");
    });
  } else if (failed.length) {
    notifyError(message);
  }
};

// --- Random game -------------------------------------------------------------
// The pool is what the library shows now (tab, search, filters) without
// wishlist entries (utils/randomPick.ts).
const randomPickOpen = ref(false);
const randomPool = computed(() => randomPickPool(filteredGames.value));
const openRandomPick = () => {
  if (!randomPool.value.length) {
    notify(t("library.no_installed_games_match"), "info", t("library.random_game"));
    return;
  }
  randomPickOpen.value = true;
};
const playRandomPick = (game: GameRecord) => {
  if (!runningGameIds.value.has(game.id)) void toggleGame(game);
};

// Set just before a dialog opens on a tab other than Overview; cleared on close.
const detailInitialTab = ref<"Overview" | "Launch" | "Launch commands">("Overview"); // i18n-ignore: the id of a tab
watch(showDetailModal, (open) => { if (!open) detailInitialTab.value = "Overview"; });
const openDetail = (game: GameRecord) => {
  closeContextMenu(false);
  clearModalUpdateState();
  selectedGame.value = game;
  showDetailModal.value = true;
};

// Game Detail's "In this series" list opens another game in the same dialog.
const openSeriesGame = (gameId: number) => {
  const game = games.value.find((entry) => entry.id === gameId);
  if (game) openDetail(game);
};





const handleLaunchTargetsChanged = async () => {
  await loadGames();
};

const runSingleGameUpdateCheck = async (game: GameRecord) => {
  if (!canCheckGame(game)) {
    return {
      type: "error" as const,
      message: t("library.update_check.run_single_game_update_check.message", { title: game.title }),
    };
  }

  updatingId.value = game.id;
  try {
    const result = await api.checkGameForUpdates(game.id);
    if (result && result.success) {
      await loadGames();
      if (result.checks_off) {
        const message = result.version
          ? t("library.update_check.off_latest", { title: game.title, version: result.version })
          : t("library.update_check.off", { title: game.title });
        return { type: "success" as const, message };
      }
      if (result.no_version) {
        return {
          type: "success" as const,
          message: `${game.title}: ${result.note ?? t("library.update_check.checked_no_version_to_compare")}`,
        };
      }
      if (result.note) notify(result.note, "info");
      if (result.newly_abandoned) notify(t("library.update_check.was_abandoned_by_its_developer", { title: game.title }), "info");
      if (result.newly_finished) {
        notify(t("library.update_check.was_completed_by_its_developer", { title: game.title }), "success");
        return { type: "" as const, message: "" };
      }
      if (result.has_update) {
        return {
          type: "success" as const,
          message: t("library.update_check.run_single_game_update_check.new_version_available", { title: game.title, version: result.version }),
        };
      }

      return {
        type: "success" as const,
        message: t("library.update_check.run_single_game_update_check.no_new_update_found", { title: game.title, version: result.version }),
      };
    }

    // The game's record has the time of the failed check.
    await loadGames([game.id]);
    const { message, detail } = updateCheckErrorText(result ?? {});
    const reason = `${message}${detail ? ` (${detail})` : ""}`;
    return {
      type: "error" as const,
      message: `${game.title}: ${reason}`,
    };
  } catch (e) {
    console.error("Update check failed", e);
    return {
      type: "error" as const,
      message: `${game.title}: ${String(e) || t("library.update_check.update_check_failed")}`,
    };
  } finally {
    updatingId.value = null;
  }
};

const launchGuard = createLaunchGuard();
const backingUpGameIds = ref<Set<number>>(new Set());
const setGameBackingUp = (gameId: number, active: boolean) => {
  const has = backingUpGameIds.value.has(gameId);
  if (has === active) return;
  const next = new Set(backingUpGameIds.value);
  if (active) next.add(gameId);
  else next.delete(gameId);
  backingUpGameIds.value = next;
};
useEventListener(window, "wlib-launch-stage", (event: Event) => {
  const detail = (event as CustomEvent<{ gameId?: number | null; stage?: string }>).detail;
  if (typeof detail?.gameId !== "number") return;
  setGameBackingUp(detail.gameId, detail.stage === "backing_up_saves");
});
const stoppingGameIds = new Set<number>();
let previousRunningIds = new Set<number>();
watch(
  () => [...runningGameIds.value],
  (nextIds) => {
    const nextSet = new Set(nextIds);
    for (const id of previousRunningIds) {
      if (!nextSet.has(id)) launchGuard.clear(id);
    }
    previousRunningIds = nextSet;
    refreshControllerHints();
  },
);
watch(
  () => [selectedIds.value.size, Boolean(smartEdit.value), hasGames.value],
  () => refreshControllerHints(),
);

const launchGameFast = async (game: GameRecord, exePath = game.exe_path, skipSwitchBackup = false) => {
  if (!isInstalled(game)) {
    openDetail(game);
    return;
  }
  if (launchGuard.isGuarded(game.id)) return;
  launchGuard.recordLaunch(game.id);
  closeLaunchTargetMenus();
  try {
    const result = await api.launchGame(
      game.id,
      exePath,
      game.command_line_args || "",
      game.run_japanese_locale || false,
      game.run_wayland || false,
      game.auto_inject_ce || false,
      game.custom_prefix || "",
      game.proton_version || "",
      game.launch_mode || "auto",
      game.display_server,
      skipSwitchBackup,
    );
    setGameBackingUp(game.id, false);
    if (result && !result.success) {
      launchGuard.clear(game.id);
      if (result.error_code === "save_backup_failed" || result.code === "save_backup_failed") {
        const launchAnyway = await confirmAction({
          title: t("library.launch.launch_game_fast.title"),
          message: `${result.error || t("library.launch.save_backup_failed")}\n\n${t("library.launch.without_backup")}`,
          confirmLabel: t("library.launch.launch_game_fast.confirm_button"),
          cancelLabel: t("common.button.cancel"),
          danger: true,
        });
        if (launchAnyway) {
          await launchGameFast(game, exePath, true);
        }
        return;
      }
      if (result.code === WEB_MEDIA_UNSUPPORTED || result.code === WEB_MEDIA_CONVERTING) {
        openWebMediaDialog(game, exePath, result);
        return;
      }
      if (result.code === 'umu_missing' || result.code === 'umu_runtime_missing') {
        notify(result.error || t("library.launch.proton_needs_umu_setup"), 'error', t("library.launch.could_not_launch_game"), { label: t("library.launch.open_proton_settings"), run: () => { void router.push('/settings#umu'); } });
        return;
      }
      const commandError = launchCommandLaunchError(result.code || result.error_code, result.error, result.open);
      if (commandError) {
        const action = commandError.open === "game"
          ? { label: t("library.launch.review_commands"), run: () => { detailInitialTab.value = "Launch commands"; openDetail(game); } }
          : commandError.open === "settings"
            ? { label: t("library.launch.review_commands"), run: () => { void router.push("/settings#launch-commands"); } }
            : undefined;
        notify(commandError.message, "error", t("library.launch.could_not_launch_game"), action);
        return;
      }
      const localeError = localeEmulatorLaunchError(result.code || result.error_code, result.error);
      if (localeError) {
        notify(localeError.message, "error", t("library.launch.could_not_launch_game"), { label: localeError.action, run: () => { void router.push(localeError.route); } });
        return;
      }
      const sandboxError = sandboxLaunchError(result.code || result.error_code, result.error);
      if (sandboxError) notify(sandboxError.message, "error", t("library.launch.could_not_launch_game"), sandboxError.openSettings ? { label: t("library.launch.open_sandbox_settings"), run: () => { void router.push('/settings#sandbox'); } } : undefined);
      else notifyError(t("library.launch.failed_to_launch_game", { reason: result.error }));
    } else if (result?.success) {
      if (result.notice) notify(launchNoticeMessage(result.notice), "info", t("library.launch.game_launched"));
      // Reconcile with the registry: HTML is untracked and short commands may already have exited.
      await loadRunningGames();
      if (!runningGameIds.value.has(game.id)) launchGuard.clear(game.id);
    } else {
      launchGuard.clear(game.id);
    }
  } catch (e) {
    setGameBackingUp(game.id, false);
    launchGuard.clear(game.id);
    console.error("Launch failed", e);
  }
};

const openWebMediaDialog = (game: GameRecord, exePath: string, result: LaunchGameResponse) => {
  webMediaGame.value = game;
  webMediaTarget.value = exePath;
  webMediaInfo.value = result.media ?? null;
  webMediaCode.value = result.code || "";
  if (result.code === WEB_MEDIA_CONVERTING) webMediaJobs.follow(game.id, game.title, () => void launchGameFast(game, exePath));
  webMediaOpen.value = true;
};

const relaunchWebMediaGame = async () => {
  const game = webMediaGame.value;
  webMediaOpen.value = false;
  if (game) await launchGameFast(game, webMediaTarget.value);
};

const webMediaConvert = async () => {
  const game = webMediaGame.value;
  if (!game) return;
  const exePath = webMediaTarget.value;
  try {
    const result = await webMediaJobs.start(game.id, game.title, () => void launchGameFast(game, exePath));
    if (!result.success) {
      notifyError(result.error || t("library.launch.could_not_start_the_conversion"));
      webMediaOpen.value = false;
      return;
    }
    webMediaDialog.value?.showProgress();
  } catch (error) {
    notifyError(String(error));
    webMediaOpen.value = false;
  }
};

const webMediaUseBrowser = async () => {
  const game = webMediaGame.value;
  if (!game) return;
  try {
    const result = await api.updateGame(game.id, { html_player: "browser" });
    if (result.success === false) { notifyError(result.error || t("library.launch.could_not_change_where")); webMediaOpen.value = false; return; }
    await loadGames();
    await relaunchWebMediaGame();
  } catch (error) {
    notifyError(String(error));
    webMediaOpen.value = false;
  }
};

const webMediaPlayAnyway = async () => {
  const game = webMediaGame.value;
  if (!game) return;
  try {
    const result = await api.setWebMediaPlayAnyway(game.id);
    if (result.success === false) { notifyError(result.error || t("library.launch.could_not_start_the_game")); webMediaOpen.value = false; return; }
    await relaunchWebMediaGame();
  } catch (error) {
    notifyError(String(error));
    webMediaOpen.value = false;
  }
};

const stopGame = async (gameId: number) => {
  if (launchGuard.isGuarded(gameId) || stoppingGameIds.has(gameId)) return;
  const game =
    games.value.find((entry) => entry.id === gameId) ||
    (selectedGame.value?.id === gameId ? selectedGame.value : null);
  stoppingGameIds.add(gameId);
  try {
    const confirmed = await confirmAction(stopGameConfirmOptions(game?.title));
    if (!confirmed || !runningGameIds.value.has(gameId)) return;
    const result = await api.stopGame(gameId);
    if (result.success === false) notifyError(result.error || t("library.launch.could_not_stop_game"));
    else launchGuard.clear(gameId);
  } catch (error) {
    notifyError(String(error));
  } finally {
    stoppingGameIds.delete(gameId);
  }
};

const toggleGame = async (game: GameRecord): Promise<void> => {
  if (!isInstalled(game)) {
    openDetail(game);
    return;
  }
  if (launchGuard.isGuarded(game.id)) return;
  if (runningGameIds.value.has(game.id)) await stopGame(game.id);
  else await launchGameFast(game);
};

const launchSelectedTarget = async (
  game: GameRecord,
  target: EffectiveLaunchTarget,
) => {
  closeLaunchTargetMenus();
  await launchGameFast(game, target.exe_path);
};

const launchTargetFromSelect = (game: GameRecord, event: Event) => {
  const select = event.target as HTMLSelectElement;
  const target = getEffectiveLaunchTargets(game).find(
    (entry) => entry.id === select.value,
  );
  select.value = "";
  if (target) void launchSelectedTarget(game, target);
};

// Handle incoming extension import
watch(
  () => route.query,
  async (q) => {
    if (!q) return;
    const action = readQueryValue(q.action);
    const queryUrl = readQueryValue(q.f95url);
    if (action === "import" && (queryUrl || readQueryValue(q.lcurl) || readStoreLinks(readQueryValue(q.links)).length)) {
      await loadGames();
      if (route.query !== q) return;
      if (showDetailModal.value && detailModal.value) {
        const closed = await detailModal.value.requestClose();
        if (route.query !== q) return;
        if (!closed) {
          void router.replace({ path: "/", query: {} });
          return;
        }
      }
      // Keep the import query until the dialog closes so its archive hand-off
      // can identify the extension entry point and retain all seed metadata.
      showAddModal.value = true;
    }
    // Ctrl+N from any view (App.vue).
    if (action === "add") {
      showAddModal.value = true;
      void router.replace({ path: "/", query: {} });
    }
    // "Scan a folder" at the end of setup.
    if (action === "scan") {
      showImportModal.value = true;
      void router.replace({ path: "/", query: {} });
    }
    if (action === "open" && (queryUrl || extensionGameId(q.gameId))) {
      // Fetch directly: on mount, the view's own loadGames() supersedes one awaited here.
      try {
        await gamesStore.refresh();
        if (route.query !== q) return;
        const lcUrl = normalizeLcThreadUrl(queryUrl);
        const gameId = extensionGameId(q.gameId);
        const match = games.value.find((g) =>
          gameId ? g.id === gameId : lcUrl ? normalizeLcThreadUrl(g.lc_url) === lcUrl : urlsMatchByThreadIdentity(g.f95_url, queryUrl),
        );
        if (match && showDetailModal.value && selectedGame.value && selectedGame.value.id !== match.id) {
          // Switch games through the modal's own close so unsaved edits get the
          // discard prompt and the next open reloads every per-game panel.
          const closed = await detailModal.value?.requestClose();
          if (route.query !== q) return;
          if (closed) {
            await nextTick();
            if (route.query !== q) return;
            openDetail(match);
          }
        } else if (match) {
          openDetail(match);
        }
        // "Review mods" and "Add as mod" open the Mods tab.
        if (match && readQueryValue(q.tab) === "mods" && showDetailModal.value && selectedGame.value?.id === match.id) {
          await nextTick();
          const archive = readQueryValue(q.modArchive);
          detailModal.value?.showTab(
            "Mods",
            archive ? { path: archive, madeFor: readQueryValue(q.madeFor), jobId: readQueryValue(q.jobId) } : null,
          );
        }
      } catch (e) {
        console.error("Failed to open game from URL", e);
      }
      // Consume the request: an identical route push is ignored as a duplicate,
      // so a leftover query would swallow the next "Open in wLib" for this game.
      if (route.query === q) void router.replace({ path: "/", query: {} });
    }
  },
  { immediate: true },
);

// Desktop drops (App.vue sends them here): each kind opens its normal preview;
// nothing launches, imports or installs before the user confirms there.
const librarySurface = (): DropSurface => {
  const modals = openModalCount();
  if (showDetailModal.value && selectedGame.value) {
    return modals > 1 ? { kind: "busy" } : { kind: "game_editor", gameId: selectedGame.value.id };
  }
  if (showAddModal.value) {
    return modals > 1 || !addModal.value?.acceptsDrops() ? { kind: "busy" } : { kind: "add_game", hasFile: addModal.value?.hasGameFile() ?? true };
  }
  if (showImportModal.value) {
    return modals > 1 ? { kind: "busy" } : { kind: "import_folder", idle: importModal.value?.acceptsDroppedFolder() === true };
  }
  if (modals > 0 || contextMenu.value || createCollectionMenu.value || collectionTabMenu.value) return { kind: "busy" };
  return { kind: "library" };
};
useLibraryDropHost({
  surface: librarySurface,
  handle: async (route, detail) => {
    const result = route.use === "cover" && route.gameId !== undefined && (detail.count ?? 0) > 1
      ? await whileAddingDropped(route.gameId, () => takeDropFor(detail, route))
      : await takeDropFor(detail, route);
    if (!result) return;
    if (result.kind === "screenshots") {
      // Several images on an open game: the bridge added them to that game.
      if (route.gameId !== undefined) showDroppedScreenshots(route.gameId, result as OwnScreenshotsResponse);
      return;
    }
    const path = result.path || "";
    const cover = result.kind === "image" && result.stage_id && result.preview_url
      ? { stageId: result.stage_id, previewUrl: result.preview_url, name: result.name || "" }
      : null;
    const changed = () => {
      if (cover) void api.discardDroppedCover(cover.stageId).catch(() => undefined);
      notify(DROP_MESSAGES.busy, "error");
    };
    if (route.use === "cover") {
      if (!cover || route.gameId === undefined || !detailModal.value?.useDroppedCover({ ...cover, gameId: route.gameId })) {
        changed();
      }
      return;
    }
    if (route.use === "add_game") {
      if (!showAddModal.value) return changed();
      if (cover) {
        if (!addModal.value?.useDroppedCover(cover)) changed();
      } else if (!addModal.value?.useDroppedFile(path)) notify(DROP_MESSAGES.addGameHasFile, "error");
      return;
    }
    if (route.use === "import_folder") {
      if (!showImportModal.value || !importModal.value?.useDroppedFolder(path)) changed();
      return;
    }
    if (route.use !== "library" || librarySurface().kind !== "library") return changed();
    if (result.kind === "folder") {
      showImportModal.value = true;
      await nextTick();
      if (!importModal.value?.useDroppedFolder(path)) notify(DROP_MESSAGES.importBusy, "error");
    } else if (result.kind === "archive") {
      openInstallArchive({ archivePath: path });
    } else if (result.kind === "game") {
      showAddModal.value = true;
      await nextTick();
      // A kept draft with its own file stays as it is.
      if (!addModal.value?.useDroppedFile(path)) notify(DROP_MESSAGES.addGameHasFile, "error");
    }
  },
});

const addingGame = ref(false);
// The last failed add; the dialog shows it at the field it belongs to.
const addGameError = ref<AddGameError | null>(null);
watch(showAddModal, () => { addGameError.value = null; });

const handleAddGame = async (gameData: AddGamePayload) => {
  if (addingGame.value) return;
  addingGame.value = true;
  addGameError.value = null;
  try {
    const result = await api.addGame(
      gameData.title,
      gameData.exe_path,
      gameData.f95_url || "",
      gameData.version || "",
      gameData.cover_image || "",
      gameData.tags || "",
      gameData.rating || "",
      gameData.developer || "",
      gameData.engine || "",
      false, // run_japanese_locale
      false, // run_wayland
      false, // auto_inject_ce
      "", // custom_prefix
      "", // proton_version
      gameData.launch_mode || "auto",
      gameData.command_line_args || "",
      gameData.links || [],
      gameData.lc_url || "",
      "",
      gameData.lc_dismissed || "",
      gameData.thread_completed,
      gameData.screenshots || [],
      gameData.thread_onhold,
      gameData.thread_abandoned,
      gameData.thread_states_seen_at || "",
      gameData.original_title || "",
      gameData.ownership || "",
      gameData.personal_bookmarks,
      gameData.catalog_match,
      {
        cleared_fields: gameData.cleared_fields,
        request_id: gameData.request_id,
        entered_identities: gameData.entered_identities,
        site_tags: gameData.site_tags,
        dropped_cover_stage: gameData.dropped_cover_stage,
        collections: gameData.collections,
      },
    );
    if (result && result.success === false) {
      addGameError.value = addGameErrorFromResult(result, gameData, games.value);
      return;
    }

    if (result && result.id) {
      if (result.cover_error) notify(t("library.game_was_added_without", { cover_error: result.cover_error }), "error");
      showAddModal.value = false;
      router.replace({ path: "/", query: {} });
      await loadGames();
      announceAddedGame(result.id, !!result.attached, result.title || gameData.title);
    }
  } catch (e) {
    console.error("Failed to add game", e);
    addGameError.value = { field: "form", message: ADD_GAME_FAILED };
  } finally {
    addingGame.value = false;
  }
};

// What keeps a game off the grid, checked in the order filteredGames applies them.
const addedGameHiddenBy = (game: GameRecord): AddedGameHiddenBy => {
  if (filteredGames.value.some((entry) => entry.id === game.id)) return "";
  if (activeCollection.value && !smartEdit.value) {
    const inTab = activeCollectionKind.value === "smart"
      ? !activeSmartCollection.value || gameMatchesFilterGroups(game, activeSmartCollection.value.groups)
      : gameInCollection(game, activeCollection.value);
    if (!inTab) return "collection";
  }
  if (appliedSearch.value.trim() && !matchesGameSearch(game, appliedSearch.value)) return "search";
  return "filters";
};

// A successful add says so, names what hides the new card, and offers to open it.
const announceAddedGame = (gameId: number, attached: boolean, fallbackTitle: string) => {
  const game = games.value.find((entry) => entry.id === gameId);
  const message = addedGameMessage(game?.title || fallbackTitle, {
    wishlisted: game ? isWishlisted(game) : false,
    attached,
    hiddenBy: game ? addedGameHiddenBy(game) : "",
    collection: activeCollection.value,
  });
  // Open reads the game again: its F95 details can arrive after the toast shows.
  const open = () => {
    const current = games.value.find((entry) => entry.id === gameId);
    if (current) openDetail(current);
  };
  notify(message, "success", "", game ? { label: t("library.open"), run: open } : undefined);
};

// "Open the game" on a duplicate: the add is dropped and the existing game opens.
const openExistingFromAdd = (gameId: number) => {
  const game = games.value.find((entry) => entry.id === gameId);
  if (!game) return;
  showAddModal.value = false;
  void router.replace({ path: "/", query: {} });
  openDetail(game);
};

// The thread belongs to another library game: the file becomes a part of it.
// Cancel leaves the form as it is.
const addPartFromAdd = async (existing: { gameId: number; title: string }, exePath: string) => {
  const name = await offerGamePart({ ...existing, exePath });
  if (name === null) return;
  showAddModal.value = false;
  void router.replace({ path: "/", query: {} });
  await loadGames();
  notify(t("library.is_now_a_part", { name, title: existing.title }), "success", "", {
    label: t("library.open"),
    run: () => openExistingFromAdd(existing.gameId),
  });
};

const canDownloadGameUpdate = (game: GameRecord): boolean =>
  downloadSites(game, { lc_plus: lcPlus.value, sites_off: sitesOff.value }).length > 0;

const downloadStatusForGame = (gameId: number): string =>
  gameDownloadStatus(updateDownloads.updateJobFor(gameId));

const isDownloadRunningForGame = (gameId: number): boolean =>
  updateDownloads.updateJobFor(gameId)?.state === "running";

const isDownloadReadyForGame = (gameId: number): boolean => {
  const job = updateDownloads.updateJobFor(gameId);
  return !!job && job.state === "ready" && !awaitsSeedAnswer(job);
};

const contextUpdateAction = computed(() => {
  const game = contextMenu.value?.game;
  if (!game || !hasAvailableUpdate(game)) return null;
  return resolveLibraryUpdateAction({
    version: game.latest_version,
    canDownload: canDownloadGameUpdate(game),
    running: runningGameIds.value.has(game.id),
    downloadJob: updateDownloads.updateJobFor(game.id),
  });
});

const startGameUpdate = (game: GameRecord) => {
  const job = updateDownloads.updateJobFor(game.id);
  const action = resolveLibraryUpdateAction({
    version: game.latest_version,
    canDownload: canDownloadGameUpdate(game),
    running: runningGameIds.value.has(game.id),
    downloadJob: job,
  });
  if (action.intent === "download") {
    updateDownloads.open(game);
  } else if (action.intent === "install-file") {
    openInstallArchive({ gameId: game.id });
  } else if (action.intent === "install-ready" && job) {
    void updateDownloads.install(job);
  } else if (action.intent === "open-downloads") {
    void router.push("/downloads");
  } else if (action.intent === "blocked-running") {
    notifyError(action.blockedMessage);
  }
};

const toggleUpdateChecks = async (game: GameRecord) => {
  const off = !game.update_checks_off;
  const result = await runBulk([game], item => bulkUpdate(item.id, { update_checks_off: off }),
    item => checksSnapshot(item, bulkUpdate));
  if (!result.changed) {
    notifyError(t("library.update_check.could_not_change_update_checks"));
    return;
  }
  await loadGames([game.id]);
  notifyUndo(off ? t("library.update_check.update_checks_stopped", { title: game.title }) : t("library.update_check.update_checks_resumed", { title: game.title }), result.undo, { key: `update-checks:${game.id}` });
};

const checkUpdate = async (game: GameRecord) => {
  if (updatingId.value !== null) return;
  const feedback = await runSingleGameUpdateCheck(game);
  if (feedback.type === "error") notifyError(feedback.message);
  else if (feedback.type === "success") notify(feedback.message, "success");
};

const markAsUpdated = async (game: GameRecord) => {
  if (markingUpdatedIds.value.has(game.id)) return;
  markingUpdatedIds.value.add(game.id);
  try {
    const result = await runBulk([game], (item) => api.markGameUpdated(item),
      (item) => versionSnapshot(item, (id, fields) => api.updateGame(id, fields)));
    if (result.failed || !result.changed) throw new Error(t("library.update_check.not_marked"));
    notifyUndo(t("library.update_check.installed_version_set", { title: game.title, trim: game.latest_version?.trim() }), result.undo);
  } catch (error) {
    notifyError(String(error));
  } finally {
    markingUpdatedIds.value.delete(game.id);
  }
};

const toggleSkippedVersion = async (game: GameRecord) => {
  const skipped = isUpdateSkipped(game);
  const result = await runBulk([game], (item) => api.updateGame(item.id, {
    skipped_version: skipped ? "" : item.latest_version || "",
  }), (item) => {
    const previous = item.skipped_version || "";
    return () => api.updateGame(item.id, { skipped_version: previous });
  });
  if (result.failed) throw new Error(t("library.update_check.skip_not_changed"));
  notifyUndo(skipped ? t("library.update_check.stopped_skipping", { title: game.title, skipped_version: game.skipped_version })
    : t("library.update_check.skipping_version", { title: game.title, latest_version: game.latest_version }), result.undo, { key: `skip-version:${game.id}` });
};

const closeContextMenu = (restoreFocus = true) => {
  if (!contextMenu.value) return;
  contextMenu.value = null;
  contextToolsRequest++;
  contextTools.value = [];
  contextMenuView.value = "actions";
  contextNewCollectionName.value = "";
  contextNewCollectionError.value = "";
  if (restoreFocus) contextMenuTrigger?.focus();
};

const openContextMenu = async (
  game: GameRecord,
  event: MouseEvent | KeyboardEvent,
) => {
  if (
    event instanceof KeyboardEvent &&
    event.key !== "ContextMenu" &&
    !(event.shiftKey && event.key === "F10")
  )
    return;
  event.preventDefault();
  closeLaunchTargetMenus();
  contextMenuTrigger =
    (event.target as HTMLElement).closest<HTMLButtonElement>("button") ||
    (event.currentTarget as HTMLElement);
  const rect = contextMenuTrigger.getBoundingClientRect();
  contextMenu.value = {
    game,
    x: event instanceof MouseEvent ? event.clientX : rect.left,
    y: event instanceof MouseEvent ? event.clientY : rect.bottom,
  };
  void loadContextTools(game.id);
  await nextTick();
  if (!contextMenu.value || !contextMenuElement.value) return;
  const menu = contextMenuElement.value;
  contextMenu.value.x = Math.max(
    8,
    Math.min(contextMenu.value.x, window.innerWidth - menu.getBoundingClientRect().width - 8),
  );
  contextMenu.value.y = Math.max(
    8,
    Math.min(contextMenu.value.y, window.innerHeight - menu.getBoundingClientRect().height - 8),
  );
  menu.querySelector<HTMLButtonElement>("button:not(:disabled)")?.focus();
};

const handleContextMenuKeyboard = (event: KeyboardEvent) => {
  const targetTag = (event.target as HTMLElement).tagName;
  if ((targetTag === "SELECT" || targetTag === "INPUT") && event.key !== "Tab")
    return;
  // The collections view also holds a checkbox and a text input; without them
  // Tab would only ever cycle between Back and Add.
  const controls = [
    ...contextMenuElement.value!.querySelectorAll<HTMLElement>(
      "button:not(:disabled), select, input:not(:disabled)",
    ),
  ];
  const index = controls.indexOf(document.activeElement as HTMLElement);
  let next: number;
  if (event.key === "ArrowDown" || (event.key === "Tab" && !event.shiftKey))
    next = (index + 1) % controls.length;
  else if (event.key === "ArrowUp" || (event.key === "Tab" && event.shiftKey))
    next = (index - 1 + controls.length) % controls.length;
  else if (event.key === "Home") next = 0;
  else if (event.key === "End") next = controls.length - 1;
  else return;
  event.preventDefault();
  controls[next]?.focus();
};

const runContextAction = async (
  action:
    | "play"
    | "folder"
    | "thread"
    | "copy-thread"
    | "download-update"
    | "check"
    | "mark-updated"
    | "toggle-checks"
    | "skip-version"
    | "favorite"
    | "move"
    | "uninstall"
    | "remove"
    | "status"
    | "ownership",
  value = "",
) => {
  const game = contextMenu.value?.game;
  if (!game) return;
  closeContextMenu();
  try {
    if (action === "copy-thread") { await copyLink(gamePage(game)?.url ?? ""); return; }
    if (action === "play") return await toggleGame(game);
    if (action === "download-update") { startGameUpdate(game); return; }
    if (action === "check") return await checkUpdate(game);
    if (action === "mark-updated") return await markAsUpdated(game);
    if (action === "toggle-checks") return await toggleUpdateChecks(game);
    if (action === "skip-version") return await toggleSkippedVersion(game);
    if (action === "move") { openMove([game]); return; }
    if (action === "uninstall") { openUninstall([game]); return; }
    if (action === "remove") { scheduleRemoval([game]); return; }
    const result =
      action === "folder"
        ? await api.openFolder(gameFolder(game.exe_path))
        : action === "thread"
          ? await api.openInBrowser(gamePage(game)?.url ?? "")
          : await api.updateGame(
                game.id,
                action === "favorite"
                  ? { is_favorite: !game.is_favorite }
                  : action === "ownership"
                    ? { ownership: value as Exclude<FilterOwnership, ""> }
                    : { play_status: value },
              );
    if (!result.success) notifyError(result.error || t("library.game_action_failed"));
  } catch (error) {
    notifyError(String(error));
  }
};

const handleDocumentClick = () => {
  closeLaunchTargetMenus();
  closeCreateCollectionMenu(false);
  closeCollectionTabMenu(false);
  closeContextMenu(false);
};
// A menu can open while the library still glides after the last wheel notch.
let restOfGlide = followGlide();
watch([contextMenu, createCollectionMenu, collectionTabMenu], (menus, before) => {
  if (menus.some((menu, index) => menu && !before[index])) restOfGlide = followGlide();
}, { flush: "sync" });
const handleLibraryScroll = (event: Event) => {
  if (versionTip.value && (event.target === libraryScroller.value || event.target === listScroller.value)) updateVersionTip();
  if (event.target === libraryScroller.value) updateStickyContext();
  if (event.target === windowScroller()) measureWindow();
  if (!contextMenu.value && !createCollectionMenu.value && !collectionTabMenu.value) return;
  if (restOfGlide()) return;
  if (!contextMenuElement.value?.contains(event.target as Node))
    closeContextMenu(false);
  if (!createCollectionMenuElement.value?.contains(event.target as Node))
    closeCreateCollectionMenu(false);
  if (!collectionTabMenuElement.value?.contains(event.target as Node))
    closeCollectionTabMenu(false);
};
const handleLibraryKeyboard = (event: KeyboardEvent) => {
  if (modalStack.length) return;
  if (contextMenu.value && event.key === "Escape") {
    event.preventDefault();
    closeContextMenu();
    return;
  }
  if (createCollectionMenu.value && event.key === "Escape") {
    event.preventDefault();
    closeCreateCollectionMenu();
    return;
  }
  if (collectionTabMenu.value && event.key === "Escape") {
    event.preventDefault();
    closeCollectionTabMenu();
    return;
  }
  if (showAddModal.value || showImportModal.value || showDetailModal.value || contextMenu.value || createCollectionMenu.value || collectionTabMenu.value) return;
  if (event.key === "Escape" && openLaunchTargetMenuId.value !== null) {
    closeLaunchTargetMenus();
    event.preventDefault();
    return;
  }
  if (event.key === "Escape") versionTip.value = null;
  if (event.key === "Escape" && !event.isComposing && dismissSearchOrSelection()) {
    event.preventDefault(); return;
  }
  if (isSearchShortcut(event)) {
    if (!searchInput.value) return;
    event.preventDefault();
    searchInput.value.focus();
    searchInput.value.select();
  }
};

const handleModalUpdateCheck = async (gameId: number) => {
  const game = games.value.find((entry) => entry.id === gameId) || selectedGame.value;
  if (!game) return;

  modalUpdateGameId.value = game.id;
  modalUpdateState.value = { running: true, type: "", message: "" };
  const feedback = await runSingleGameUpdateCheck(game);
  if (modalUpdateGameId.value !== game.id) return;
  if (!showDetailModal.value || selectedGame.value?.id !== game.id) {
    // Another game is open now: report the result as a toast, not on it.
    clearModalUpdateState();
    if (feedback.type === "error") notifyError(feedback.message);
    else if (feedback.type === "success") notify(feedback.message, "success");
    return;
  }
  showModalUpdateNotice(feedback.type, feedback.message);
};

const handlePlaytimeTick = (event: Event) => {
  const detail = (event as CustomEvent<PlaytimeTickDetail>).detail || {};
  const gameId = Number(detail.gameId);
  const delta = Number(detail.delta);
  if (!Number.isInteger(gameId) || !Number.isFinite(delta) || delta < 0) return;

  const game = games.value.find((g) => g.id === gameId);
  if (!game) return;

  const played = {
    playtime_seconds: (Number(game.playtime_seconds) || 0) + delta,
    last_played: new Date().toISOString(),
    ...(typeof detail.lastPlayedVersion === "string" ? { last_played_version: detail.lastPlayedVersion } : {}),
  };
  gamesStore.patch(gameId, played);

  if (selectedGame.value && selectedGame.value.id === gameId) {
    selectedGame.value = {
      ...selectedGame.value,
      ...played,
      last_played_version: played.last_played_version || game.last_played_version || "",
    };
  }
};

watch(
  [
    layoutMode,
    cardSize,
    sortBy,
    sortDir,
    filterCollection,
    filterStatuses,
    filterOwnership,
    filterInstallState,
    filterMinRating,
    filterThreadStates,
    filterSourceIssues,
    filterSources,
    filterEngines,
    filterTags,
    filterExcludedSources,
    filterExcludedEngines,
    filterExcludedTags,
    filterSeries,
    filterExcludedSeries,
    filterTagMatch,
    filterSourceMatch,
    filterGroups,
    selectedFilterGroup,
    isFiltersCollapsed,
    filterSections,
    activeCollection,
    activeCollectionKind,
  ],
  () => {
    persistLibraryViewState();
  },
  { deep: true },
);

// A saved tab naming a deleted or renamed collection falls back to "All".
watch(userCollections, (collections) => {
  if (!collectionsLoaded.value || activeCollectionKind.value !== "manual") return;
  const normalized = normalizeActiveCollection(activeCollection.value, collections, "manual");
  if (normalized !== activeCollection.value) activeCollection.value = normalized;
});

watch(smartCollections, (smarts) => {
  if (!presetsLoaded.value || activeCollectionKind.value !== "smart") return;
  const normalized = normalizeActiveCollection(
    activeCollection.value,
    userCollections.value,
    "smart",
    smarts.map((entry) => entry.name),
  );
  if (!normalized) {
    // Gone through sync or import: its edit mode has nothing left to save into.
    endSmartEdit();
    activeCollection.value = "";
    activeCollectionKind.value = "manual";
    tabSort.value = null;
  } else if (normalized !== activeCollection.value) {
    activeCollection.value = normalized;
  }
});

watch([activeCollection, activeCollectionKind], () => {
  void scrollSelectedCollectionTabIntoView();
});

watch(uniqueEngines, (engines) => {
  const normalized = normalizeLibraryViewState(
    { filterGroups: effectiveUserFilterGroups.value, filterSelectedGroup: selectedFilterGroup.value },
    { validEngines: engines },
  );
  if (!sameStringArray(normalized.filterEngines, filterEngines.value)) {
    filterEngines.value = normalized.filterEngines;
  }
  if (!sameStringArray(normalized.filterExcludedEngines, filterExcludedEngines.value)) {
    filterExcludedEngines.value = normalized.filterExcludedEngines;
  }
  if (normalized.filterGroups.some((g, i) =>
    !sameStringArray(g.filterEngines, filterGroups.value[i]?.filterEngines ?? []) ||
    !sameStringArray(g.filterExcludedEngines, filterGroups.value[i]?.filterExcludedEngines ?? []),
  )) {
    filterGroups.value = normalized.filterGroups;
  }
});

watch(uniqueTags, (tags) => {
  const normalized = normalizeLibraryViewState(
    { filterGroups: effectiveUserFilterGroups.value, filterSelectedGroup: selectedFilterGroup.value },
    { validTags: tags },
  );
  if (!sameStringArray(normalized.filterTags, filterTags.value)) {
    filterTags.value = normalized.filterTags;
  }
  if (!sameStringArray(normalized.filterExcludedTags, filterExcludedTags.value)) {
    filterExcludedTags.value = normalized.filterExcludedTags;
  }
  if (normalized.filterGroups.some((g, i) =>
    !sameStringArray(g.filterTags, filterGroups.value[i]?.filterTags ?? []) ||
    !sameStringArray(g.filterExcludedTags, filterGroups.value[i]?.filterExcludedTags ?? []),
  )) {
    filterGroups.value = normalized.filterGroups;
  }
});

// A renamed or removed series leaves the old name in the filter: drop it, as
// for tags. "No series" stays.
watch(uniqueSeries, (series) => {
  if (!games.value.length) return;
  const normalized = normalizeLibraryViewState(
    { filterGroups: effectiveUserFilterGroups.value, filterSelectedGroup: selectedFilterGroup.value },
    { validSeries: series },
  );
  if (!sameStringArray(normalized.filterSeries, filterSeries.value)) {
    filterSeries.value = normalized.filterSeries;
  }
  if (!sameStringArray(normalized.filterExcludedSeries, filterExcludedSeries.value)) {
    filterExcludedSeries.value = normalized.filterExcludedSeries;
  }
  if (normalized.filterGroups.some((g, i) =>
    !sameStringArray(g.filterSeries, filterGroups.value[i]?.filterSeries ?? []) ||
    !sameStringArray(g.filterExcludedSeries, filterGroups.value[i]?.filterExcludedSeries ?? []),
  )) {
    filterGroups.value = normalized.filterGroups;
  }
});

// A custom status deleted in Settings (or a preset from another device) leaves
// the saved name in the view state. Unlike engines and tags it has no pill to
// uncheck, so drop it here or the library shows "No games found" with every
// filter looking clear.
watch(allStatuses, (statuses) => {
  // Wait for both sources of status names: games may still be loading, and a
  // custom status with no games yet only comes from Settings.
  if (!games.value.length || !customStatusesLoaded.value) return;
  const normalized = normalizeLibraryViewState(
    { filterGroups: effectiveUserFilterGroups.value, filterSelectedGroup: selectedFilterGroup.value },
    { validStatuses: statuses.map((status) => status.value) },
  );
  if (!sameStringArray(normalized.filterStatuses, filterStatuses.value)) {
    filterStatuses.value = normalized.filterStatuses;
  }
  if (normalized.filterGroups.some((g, i) =>
    !sameStringArray(g.filterStatuses, filterGroups.value[i]?.filterStatuses ?? []),
  )) {
    filterGroups.value = normalized.filterGroups;
  }
});

watch(showDetailModal, (open) => {
  if (!open) {
    clearModalUpdateState();
    selectedGame.value = null;
    void loadGames();
  }
});

watch(showImportModal, (open) => {
  if (!open) {
    void loadGames();
  }
});

let removeSmartEditLeaveGuard: (() => void) | null = null;
// Before the first render, so the cards of the default view are never rendered.
restoreLibraryViewState();
filtersPaneBuilt.value = filtersPaneShown.value;
if (keptLibraryWindow.key === `${layoutMode.value} ${cardSize.value}`) {
  windowMetrics = keptLibraryWindow.metrics;
  windowView = { top: 0, height: keptLibraryWindow.height };
}
firstFrame.hold();
updateWindow();
onMounted(() => {
  removeSmartEditLeaveGuard = addLeaveGuard(() => confirmLeaveSmartEdit());
  const link = takeFilter("library");
  if (link) void applyFilterTarget(link);
  libraryFiltersPaneOpen.value = !filtersAsDrawer.value && filtersPaneShown.value;
  onWebviewReady(() => {
    void loadTagColors().catch(console.error);
    void loadGames();
    void loadRunningGames();
    void loadLibrarySettings();
    void loadOwnershipReview();
    void loadMatchReviewCount();
  });
});
useEventListener(window, "wlib-refresh-library", handleLibraryRefresh);
useEventListener(window, "wlib-match-review", handleMatchReviewEvent);
useEventListener(window, "wlib-playtime-tick", handlePlaytimeTick);
useEventListener(document, "click", handleDocumentClick);
useEventListener(document, "keydown", handleLibraryKeyboard);
useEventListener(document, "scroll", handleLibraryScroll, true);
useEventListener(document, "focusin", trackWindowFocus);
useEventListener(document, "focusout", () => { versionTip.value = null; });
useEventListener(window, "resize", handleDocumentClick);

onUnmounted(() => {
  removeSmartEditLeaveGuard?.();
  removeSmartEditLeaveGuard = null;
  libraryFiltersPaneOpen.value = false;
  settingsRequest++;
  if (modalUpdateTimeout) {
    clearTimeout(modalUpdateTimeout);
  }
});

// A page in the tray may be unloaded (utils/pageResume.ts). Filters, layout and
// the shown collection are stored; the rest of the view is only here.
usePageResume("library", () => {
  if (selecting.value || selectedIds.value.size) return "games are selected";
  if (smartEdit.value || smartEditSaveAsNewOpen.value || savePresetOpen.value || showNewCollectionInline.value || renamingCollection.value || renamingSeries.value) return "a collection is being edited";
  if (showAddModal.value || showImportModal.value || showDetailModal.value || webMediaOpen.value || uninstallOpen.value || moveOpen.value
    || bulkWineOpen.value || findLinksReviewOpen.value || ownershipReviewOpen.value || matchReviewOpen.value || randomPickOpen.value) return "a dialog is open";
  if (contextMenu.value || collectionTabMenu.value || createCollectionMenu.value || seriesMenu.value || tagColorPicker.value || openLaunchTargetMenuId.value !== null) return "a menu is open";
  if (bulkBusy.value || bulkSavesBusy.value || addingGame.value || updatingId.value !== null || modalUpdateGameId.value !== null
    || markingUpdatedIds.value.size || backingUpGameIds.value.size || ownershipReviewSubmitting.value || matchReviewBusy.value || matchReviewProgress.value) return "the library works";
  return "";
});
onScopeDispose(keepValue({
  key: "library.search",
  read: () => searchQuery.value,
  write: (value) => { if (typeof value === "string") searchQuery.value = appliedSearch.value = value; },
}));
onScopeDispose(keepValue({
  key: "library.tabSort",
  read: () => tabSort.value,
  write: (value) => {
    keptTabSort = value as SortState | null;
    if (presetsLoaded.value) applyKeptTabSort();
  },
}));
useKeptValue("library.tagSearch", tagSearchQuery);
useKeptValue("library.matchReviewHiddenAt", matchReviewHiddenAt);
useKeptScroll("library", () => libraryScroller.value);
useKeptScroll("library.list", () => (layoutMode.value === "list" ? listScroller.value : null));
</script>

<template>
  <div ref="libraryControllerScope" class="h-full flex overflow-hidden">
    <!-- Filters: a pane beside the games in wide windows, a drawer over them in narrow ones. -->
    <div
      v-if="filtersAsDrawer && filtersDrawerOpen"
      class="filters-backdrop"
      aria-hidden="true"
      @click="closeFiltersDrawer"
    ></div>
    <aside
      v-if="showLibraryTools"
      ref="filtersPane"
      :inert="!filtersPaneShown"
      :aria-hidden="!filtersPaneShown"
      :role="filtersAsDrawer ? 'dialog' : undefined"
      :aria-modal="filtersAsDrawer && filtersPaneShown ? 'true' : undefined"
      :aria-labelledby="filtersAsDrawer ? 'library-filters-title' : undefined"
      :tabindex="filtersAsDrawer ? -1 : undefined"
      :class="
        filtersAsDrawer
          ? ['filters-pane filters-drawer', { 'filters-drawer--open': filtersDrawerOpen }]
          : ['filters-pane shrink-0 h-full collapse-width-transition', isFiltersCollapsed ? 'w-0 filters-pane-collapsed' : 'w-64']
      "
    >
      <div v-if="filtersPaneBuilt" class="h-full flex flex-col overflow-y-auto" :class="filtersAsDrawer ? 'w-full' : 'w-64'">
        <div v-if="filtersAsDrawer" class="filters-drawer-head">
          <h2 id="library-filters-title" class="filters-drawer-title">{{ t("library.filter.filters") }}</h2>
          <button
            type="button"
            class="ui-icon-btn filters-drawer-close"
            :aria-label="t('library.filter.close_filters')"
            :title="t('library.filter.close_filters')"
            @click="closeFiltersDrawer"
          >
            <IconX class="w-5 h-5" aria-hidden="true" />
          </button>
        </div>
        <div
          v-if="activePaneGroups.length >= 2"
          class="filters-group-bar"
          role="group"
          :aria-label="t('library.filter.filter_groups')"
          data-controller-group
        >
          <div class="filters-group-tabs">
            <button
              v-for="(_, index) in activePaneGroups"
              :key="index"
              type="button"
              class="filters-group-btn ui-action-btn"
              :class="{ 'filters-group-btn--selected': activeSelectedGroup === index }"
              :aria-label="t('library.filter.group', { value: index + 1, number: formatFixed(activePaneGroups.length) })"
              :aria-pressed="activeSelectedGroup === index"
              :aria-current="activeSelectedGroup === index ? 'true' : undefined"
              :data-filter-group-btn="index + 1"
              @click="selectActiveFilterGroup(index)"
            >
              <IconCheck v-if="activeSelectedGroup === index" class="w-3 h-3 shrink-0" aria-hidden="true" />
              <span>{{ index + 1 }}</span>
            </button>
          </div>
          <button
            type="button"
            class="filters-group-delete ui-icon-btn"
            :aria-label="t('library.filter.delete_group', { value: activeSelectedGroup + 1 })"
            :title="t('library.filter.delete_group', { value: activeSelectedGroup + 1 })"
            @click="deleteActiveFilterGroup"
          >
            <IconTrash class="w-4 h-4" aria-hidden="true" />
          </button>
        </div>
        <div
          v-if="activeSmartCollection && !smartEdit"
          class="filters-smart-banner mx-4 mt-4"
          role="region"
          :aria-label="t('library.filter.locked_rules', { active_smart_collection: activeSmartCollection.name })"
        >
          <div class="filters-smart-banner-text">
            <IconLock class="w-3.5 h-3.5 shrink-0 mt-0.5" aria-hidden="true" />
            <span><TText name="library.filter.rules_from_are_locked_use" :values="{ active_smart_collection: activeSmartCollection.name }"><template #strong="{ text }"><strong>{{ text }}</strong></template></TText></span>
          </div>
        </div>
        <div class="px-4 pb-2 pt-4">
          <div class="filter-section-head">
            <button
              type="button"
              class="filter-section-toggle ui-hover-surface"
              :aria-expanded="filterSections.collections"
              aria-controls="library-filter-collections"
              @click="toggleFilterSection('collections')"
            >
              <IconChevronDown class="filter-section-chevron" aria-hidden="true" />
              <span>{{ t("library.filter.quick_filters") }}</span>
            </button>
          </div>
          <div v-show="filterSections.collections" id="library-filter-collections" class="space-y-1 mt-3">
            <button
              v-for="collection in collections"
              :aria-description="collection.description"
              :key="collection.value"
              @click="selectCollection(collection.value)"
              :aria-pressed="paneFilterCollection === collection.value || quickFilterLocked(collection.value)"
              :aria-disabled="quickFilterLocked(collection.value) ? 'true' : undefined"
              :title="quickFilterLocked(collection.value) ? t('library.filter.locked_by_this_smart_collection') : undefined"
              class="quick-filter-btn w-full min-h-9 flex items-center gap-2 px-3 py-1.5 rounded-lg text-sm font-medium transition-colors ui-hover-surface"
              :class="{ 'quick-filter-locked': quickFilterLocked(collection.value) }"
              :style="
                paneFilterCollection === collection.value || quickFilterLocked(collection.value)
                  ? 'background: var(--bg-raised); color: var(--text-primary)'
                  : 'color: var(--text-secondary)'
              "
            >
              <component :is="collection.icon" class="w-4 h-4 shrink-0" aria-hidden="true" />
              <span class="text-left">{{ collection.label }}</span>
              <span v-if="quickFilterLocked(collection.value)" class="sr-only">{{ t("library.filter.locked_by_smart_collection") }}</span>
              <span
                v-if="collection.value === 'Updates available' && updateCount > 0"
                class="collection-count ml-auto"
                >{{ updateCount }}</span
              >
              <IconLock
                v-if="quickFilterLocked(collection.value)"
                class="w-3.5 h-3.5 shrink-0"
                :class="collection.value === 'Updates available' && updateCount > 0 ? '' : 'ml-auto'"
                style="color: var(--text-secondary)"
                aria-hidden="true"
              />
            </button>
          </div>
        </div>

        <!-- Every filter value below is a pill: a filled pill with a check is on,
             a red pill with a ban icon is excluded. The label beside each
             heading says how the picked values combine. -->
        <div class="px-4 pb-2 pt-4">
          <div class="filter-section-head">
            <button
              type="button"
              class="filter-section-toggle ui-hover-surface"
              :aria-expanded="filterSections.status"
              aria-controls="library-filter-status"
              @click="toggleFilterSection('status')"
            >
              <IconChevronDown class="filter-section-chevron" aria-hidden="true" />
              <span id="library-filter-status-label">{{ t("library.filter.play_status") }}</span>
            </button>
            <span class="filter-rule" :title="t('library.filter.shows_games_with_any')">{{ t("library.filter.any_of") }}</span>
            <button
              v-if="paneFilterStatuses.length"
              type="button"
              class="filter-clear filter-clear--icon"
              :aria-label="t('library.filter.clear_play_status_filters')"
              :title="t('library.filter.clear_play_status_filters')"
              @click="paneFilterStatuses = []"
            >
              <IconX class="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          </div>
          <div
            v-show="filterSections.status"
            id="library-filter-status"
            role="group"
            aria-labelledby="library-filter-status-label"
            class="filter-pill-list mt-3"
          >
            <FilterPill
              v-for="s in allStatuses"
              :key="s.value"
              :label="s.label"
              :state="statusPill(s.value).state"
              :locked="statusPill(s.value).locked"
              @activate="toggleStatusFilterValue(s.value)"
            >
              <template #icon>
                <component :is="s.icon" class="filter-status-icon" :class="s.toneClass" aria-hidden="true" />
              </template>
            </FilterPill>
          </div>
        </div>

        <div class="px-4 pb-2 pt-4">
          <div class="filter-section-head">
            <button
              type="button"
              class="filter-section-toggle ui-hover-surface"
              :aria-expanded="filterSections.ownership"
              aria-controls="library-filter-ownership"
              @click="toggleFilterSection('ownership')"
            >
              <IconChevronDown class="filter-section-chevron" aria-hidden="true" />
              <span id="library-filter-ownership-label">{{ t("library.filter.ownership") }}</span>
            </button>
            <span class="filter-rule" :title="t('library.filter.click_the_picked_value_again')">{{ t("library.filter.one_of") }}</span>
          </div>
          <div
            v-show="filterSections.ownership"
            id="library-filter-ownership"
            role="group"
            aria-labelledby="library-filter-ownership-label"
            class="filter-pill-list mt-3"
          >
            <FilterPill
              v-for="option in ownershipOptions"
              :key="option.value"
              :label="option.label"
              :state="ownershipPill(option.value).state"
              :locked="ownershipPill(option.value).locked"
              @activate="toggleOwnership(option.value)"
            />
          </div>
        </div>

        <div class="px-4 pb-2 pt-4">
          <div class="filter-section-head">
            <button
              type="button"
              class="filter-section-toggle ui-hover-surface"
              :aria-expanded="filterSections.install"
              aria-controls="library-filter-install"
              @click="toggleFilterSection('install')"
            >
              <IconChevronDown class="filter-section-chevron" aria-hidden="true" />
              <span id="library-filter-install-label">{{ t("library.filter.install_state") }}</span>
            </button>
            <span class="filter-rule" :title="t('library.filter.click_the_picked_value_again')">{{ t("library.filter.one_of") }}</span>
          </div>
          <div
            v-show="filterSections.install"
            id="library-filter-install"
            role="group"
            aria-labelledby="library-filter-install-label"
            class="filter-pill-list mt-3"
          >
            <FilterPill
              v-for="option in installStateOptions"
              :key="option.value"
              :label="option.label"
              :state="installPill(option.value).state"
              :locked="installPill(option.value).locked"
              @activate="toggleInstallState(option.value)"
            />
          </div>
        </div>

        <div class="px-4 pb-2 pt-4">
          <div class="filter-section-head">
            <button
              type="button"
              class="filter-section-toggle ui-hover-surface"
              :aria-expanded="filterSections.rating"
              aria-controls="library-filter-rating"
              @click="toggleFilterSection('rating')"
            >
              <IconChevronDown class="filter-section-chevron" aria-hidden="true" />
              <span id="library-filter-rating-label">{{ t("library.filter.rating") }}</span>
            </button>
            <span class="filter-rule" :title="t('library.filter.shows_games_with_an_adjusted')">{{ t("library.filter.one_of") }}</span>
          </div>
          <div v-show="filterSections.rating" id="library-filter-rating" class="mt-2">
            <p id="library-filter-rating-note" class="filter-section-note mb-2.5">
              {{ t("library.filter.adjusted_for_review_count") }}
            </p>
            <div
              role="group"
              aria-labelledby="library-filter-rating-label"
              aria-describedby="library-filter-rating-note"
              class="filter-pill-list"
            >
              <FilterPill
                v-for="option in ratingOptions"
                :key="option.value"
                :label="option.label"
                :title="t('library.filter.adjusted_rating_of_or_higher', { option: option.value })"
                :state="ratingPill(option.value).state"
                :locked="ratingPill(option.value).locked"
                @activate="toggleMinRating(option.value)"
              />
            </div>
          </div>
        </div>

        <div class="px-4 pb-2 pt-4">
          <div class="filter-section-head">
            <button
              type="button"
              class="filter-section-toggle ui-hover-surface"
              :aria-expanded="filterSections.threadStates"
              aria-controls="library-filter-thread"
              @click="toggleFilterSection('threadStates')"
            >
              <IconChevronDown class="filter-section-chevron" aria-hidden="true" />
              <span id="library-filter-thread-label">{{ t("library.filter.thread_state") }}</span>
            </button>
            <span class="filter-rule" :title="t('library.filter.shows_games_in_any')">{{ t("library.filter.any_of") }}</span>
            <button
              v-if="paneFilterThreadStates.length"
              type="button"
              class="filter-clear filter-clear--icon"
              :aria-label="t('library.filter.clear_thread_state_filters')"
              :title="t('library.filter.clear_thread_state_filters')"
              @click="paneFilterThreadStates = []"
            >
              <IconX class="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          </div>
          <div
            v-show="filterSections.threadStates"
            id="library-filter-thread"
            role="group"
            aria-labelledby="library-filter-thread-label"
            class="filter-pill-list mt-3"
          >
            <FilterPill
              v-for="option in threadStateOptions"
              :key="option.value"
              :label="option.label"
              :state="threadStatePill(option.value).state"
              :locked="threadStatePill(option.value).locked"
              @activate="toggleThreadStateFilter(option.value)"
            >
              <template #icon>
                <component :is="option.icon" aria-hidden="true" />
              </template>
            </FilterPill>
          </div>
        </div>

        <div class="px-4 pb-2 pt-4">
          <div class="filter-section-head">
            <button
              type="button"
              class="filter-section-toggle ui-hover-surface"
              :aria-expanded="filterSections.sources"
              aria-controls="library-filter-sources"
              @click="toggleFilterSection('sources')"
            >
              <IconChevronDown class="filter-section-chevron" aria-hidden="true" />
              <span id="library-filter-sources-label">{{ t("library.filter.sources") }}</span>
            </button>
            <div
              class="filter-match-switch"
              role="radiogroup"
              :aria-label="t('library.filter.source_match_mode')"
              data-controller-group
              @keydown="onRadioGroupKeydown"
            >
              <button
                type="button"
                role="radio"
                class="filter-match-option"
                :class="{ 'filter-match-option--active': paneFilterSourceMatch === 'all' }"
                :aria-checked="paneFilterSourceMatch === 'all'"
                :tabindex="paneFilterSourceMatch === 'all' ? 0 : -1"
                @click="paneFilterSourceMatch = 'all'"
              >{{ t("library.filter.all_button") }}</button>
              <button
                type="button"
                role="radio"
                class="filter-match-option"
                :class="{ 'filter-match-option--active': paneFilterSourceMatch === 'any' }"
                :aria-checked="paneFilterSourceMatch === 'any'"
                :tabindex="paneFilterSourceMatch === 'any' ? 0 : -1"
                @click="paneFilterSourceMatch = 'any'"
              >{{ t("library.filter.any") }}</button>
            </div>
            <button
              v-if="paneFilterSources.length || paneFilterExcludedSources.length"
              type="button"
              class="filter-clear filter-clear--icon"
              :aria-label="t('library.filter.clear_source_filters')"
              :title="t('library.filter.clear_source_filters')"
              @click="clearSourceFilters"
            >
              <IconX class="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          </div>
          <div
            v-show="filterSections.sources"
            id="library-filter-sources"
            role="group"
            aria-labelledby="library-filter-sources-label"
            class="filter-pill-list mt-3"
          >
            <FilterPill
              v-for="source in sourceOptions"
              :key="source.key"
              :label="source.label"
              :state="sourcePill(source.key).state"
              :locked="sourcePill(source.key).locked"
              excludable
              @activate="setSourceFilter(toggleIncludedFilterValue, source.key)"
              @exclude="setSourceFilter(toggleExcludedFilterValue, source.key)"
            />
          </div>
        </div>

        <div class="px-4 pb-2 pt-4">
          <div class="filter-section-head">
            <button
              type="button"
              class="filter-section-toggle ui-hover-surface"
              :aria-expanded="filterSections.sourceIssues"
              aria-controls="library-filter-source-issues"
              @click="toggleFilterSection('sourceIssues')"
            >
              <IconChevronDown class="filter-section-chevron" aria-hidden="true" />
              <span id="library-filter-source-issues-label">{{ t("library.filter.source_issues") }}</span>
            </button>
            <span class="filter-rule" :title="t('library.filter.shows_games_with_any_of_the_picked')">{{ t("library.filter.any_of") }}</span>
            <button
              v-if="paneFilterSourceIssues.length"
              type="button"
              class="filter-clear filter-clear--icon"
              :aria-label="t('library.filter.clear_source_issue_filters')"
              :title="t('library.filter.clear_source_issue_filters')"
              @click="paneFilterSourceIssues = []"
            >
              <IconX class="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          </div>
          <div
            v-show="filterSections.sourceIssues"
            id="library-filter-source-issues"
            role="group"
            aria-labelledby="library-filter-source-issues-label"
            class="mt-3 space-y-2"
          >
            <div
              v-for="group in sourceIssueGroups"
              :key="group.id"
              role="group"
              :aria-labelledby="`library-filter-source-issues-${group.id}`"
            >
              <p :id="`library-filter-source-issues-${group.id}`" class="filter-subgroup-label">{{ group.label }}</p>
              <div class="filter-pill-list">
                <FilterPill
                  v-for="option in group.options"
                  :key="option.value"
                  :label="option.label"
                  :state="sourceIssuePill(option.value).state"
                  :locked="sourceIssuePill(option.value).locked"
                  @activate="toggleSourceIssueFilter(option.value)"
                />
              </div>
            </div>
          </div>
        </div>

        <div class="px-4 pb-2 pt-4">
          <div class="filter-section-head">
            <button
              type="button"
              class="filter-section-toggle ui-hover-surface"
              :aria-expanded="filterSections.engines"
              aria-controls="library-filter-engines"
              @click="toggleFilterSection('engines')"
            >
              <IconChevronDown class="filter-section-chevron" aria-hidden="true" />
              <span id="library-filter-engines-label">{{ t("library.filter.engines") }}</span>
            </button>
            <span class="filter-rule" :title="t('library.filter.shows_games_made_with_any')">{{ t("library.filter.any_of") }}</span>
            <button
              v-if="paneFilterEngines.length || paneFilterExcludedEngines.length"
              type="button"
              class="filter-clear filter-clear--icon"
              :aria-label="t('library.filter.clear_engine_filters')"
              :title="t('library.filter.clear_engine_filters')"
              @click="clearEngineFilters"
            >
              <IconX class="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          </div>
          <div
            v-show="filterSections.engines"
            id="library-filter-engines"
            role="group"
            aria-labelledby="library-filter-engines-label"
            class="filter-pill-list mt-3"
          >
            <FilterPill
              v-for="engine in uniqueEngines"
              :key="engine"
              :label="engine"
              :state="enginePill(engine).state"
              :locked="enginePill(engine).locked"
              excludable
              @activate="setEngineFilter(toggleIncludedFilterValue, engine)"
              @exclude="setEngineFilter(toggleExcludedFilterValue, engine)"
            />
            <div
              v-if="!uniqueEngines.length"
              class="text-xs italic"
              style="color: var(--text-muted)"
            >
              {{ t("library.filter.no_engines_found") }}
            </div>
          </div>
        </div>

        <div v-if="seriesOptions.length || paneFilterSeries.length || paneFilterExcludedSeries.length" class="px-4 pb-2 pt-4">
          <div class="filter-section-head">
            <button
              type="button"
              class="filter-section-toggle ui-hover-surface"
              :aria-expanded="filterSections.series"
              aria-controls="library-filter-series"
              @click="toggleFilterSection('series')"
            >
              <IconChevronDown class="filter-section-chevron" aria-hidden="true" />
              <span id="library-filter-series-label">{{ t("library.filter.series") }}</span>
            </button>
            <span class="filter-rule" :title="t('library.filter.shows_games_in_any_included')">{{ t("library.filter.any_of") }}</span>
            <button
              v-if="paneFilterSeries.length || paneFilterExcludedSeries.length"
              type="button"
              class="filter-clear filter-clear--icon"
              :aria-label="t('library.filter.clear_series_filters')"
              :title="t('library.filter.clear_series_filters')"
              @click="clearSeriesFilters"
            >
              <IconX class="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          </div>
          <form
            v-if="renamingSeries"
            class="mt-3 flex items-center gap-1"
            @submit.prevent="commitSeriesRename"
          >
            <input
              v-model="renameSeriesDraft"
              data-series-rename-input
              type="text"
              maxlength="80"
              :aria-label="t('library.filter.new_series_name')"
              class="library-search-input rounded-lg px-2 py-1 text-sm flex-1 min-w-0"
              :aria-invalid="seriesError ? 'true' : undefined"
              :aria-describedby="seriesError ? 'library-series-error' : undefined"
              @keydown.escape.prevent="cancelSeriesRename"
            />
            <button type="submit" class="ui-icon-btn p-1 rounded-sm" :title="t('library.filter.save_name')" :aria-label="t('library.filter.save_series_name')">
              <IconCheck class="w-4 h-4" aria-hidden="true" />
            </button>
            <button
              type="button"
              class="ui-icon-btn p-1 rounded-sm"
              :title="t('library.filter.cancel_rename')"
              :aria-label="t('library.filter.cancel_rename')"
              @click="cancelSeriesRename"
            >
              <IconX class="w-4 h-4" aria-hidden="true" />
            </button>
          </form>
          <p v-if="seriesError" id="library-series-error" class="mt-1 text-xs" style="color: var(--danger-text)" role="alert">
            {{ seriesError }}
          </p>
          <div
            v-show="filterSections.series"
            id="library-filter-series"
            role="group"
            aria-labelledby="library-filter-series-label"
            class="filter-pill-list mt-3"
          >
            <FilterPill
              v-for="option in seriesOptions"
              :key="option.value"
              :label="option.label"
              :count="option.count"
              :state="seriesPill(option.value).state"
              :locked="seriesPill(option.value).locked"
              :title="option.value === NO_SERIES_FILTER ? t('library.filter.games_in_no_series') : t('library.filter.shift_f10_to_rename', { option: option.label })"
              :aria-haspopup="option.value === NO_SERIES_FILTER ? undefined : 'menu'"
              excludable
              @activate="setSeriesFilter(toggleIncludedFilterValue, option.value)"
              @exclude="setSeriesFilter(toggleExcludedFilterValue, option.value)"
              @contextmenu="openSeriesMenu(option.value, $event)"
              @keydown.shift.f10.prevent="openSeriesMenu(option.value, $event)"
              @keydown.context-menu.prevent="openSeriesMenu(option.value, $event)"
            />
          </div>
        </div>

        <div class="px-4 pb-6 pt-4 flex-1">
          <div class="filter-section-head">
            <button
              type="button"
              class="filter-section-toggle ui-hover-surface"
              :aria-expanded="filterSections.tags"
              aria-controls="library-filter-tags"
              @click="toggleFilterSection('tags')"
            >
              <IconChevronDown class="filter-section-chevron" aria-hidden="true" />
              <span id="library-filter-tags-label">{{ t("library.filter.tags") }}</span>
            </button>
            <div
              class="filter-match-switch"
              role="radiogroup"
              :aria-label="t('library.filter.tag_match_mode')"
              data-controller-group
              @keydown="onRadioGroupKeydown"
            >
              <button
                type="button"
                role="radio"
                class="filter-match-option"
                :class="{ 'filter-match-option--active': paneFilterTagMatch === 'all' }"
                :aria-checked="paneFilterTagMatch === 'all'"
                :tabindex="paneFilterTagMatch === 'all' ? 0 : -1"
                @click="paneFilterTagMatch = 'all'"
              >{{ t("library.filter.all_button") }}</button>
              <button
                type="button"
                role="radio"
                class="filter-match-option"
                :class="{ 'filter-match-option--active': paneFilterTagMatch === 'any' }"
                :aria-checked="paneFilterTagMatch === 'any'"
                :tabindex="paneFilterTagMatch === 'any' ? 0 : -1"
                @click="paneFilterTagMatch = 'any'"
              >{{ t("library.filter.any") }}</button>
            </div>
            <button
              v-if="paneFilterTags.length || paneFilterExcludedTags.length"
              type="button"
              class="filter-clear filter-clear--icon"
              :aria-label="t('library.filter.clear_tag_filters')"
              :title="t('library.filter.clear_tag_filters')"
              @click="clearTagFilters"
            >
              <IconX class="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          </div>
          <div v-show="filterSections.tags" id="library-filter-tags" class="mt-3">
            <input
              ref="tagSearchInput"
              v-model="tagSearchQuery"
              data-page-kept
              type="search"
              :aria-label="t('library.filter.search_tags')"
              :placeholder="t('library.filter.search_tags_placeholder')"
              class="library-search-input w-full rounded-lg px-3 py-2 text-xs mb-3"
            />
            <div v-if="untaggedCount || noTagsPill.state !== 'neutral'" class="filter-pill-list mb-2">
              <FilterPill
                :label="tagFilterLabel(NO_TAGS_FILTER)"
                :count="untaggedCount"
                :state="noTagsPill.state"
                :locked="noTagsPill.locked"
                excludable
                class="tag-pill"
                @activate="setNoTagsFilter(toggleIncludedFilterValue)"
                @exclude="setNoTagsFilter(toggleExcludedFilterValue)"
              />
            </div>
            <div
              ref="tagList"
              role="group"
              aria-labelledby="library-filter-tags-label"
              class="filter-tag-list max-h-64 overflow-y-auto"
              @pointerenter="onTagListPointerEnter"
              @pointerleave="onTagListPointerLeave"
              @pointerdown="onTagListPointerDown"
              @focusin="onTagListFocusIn"
              @focusout="onTagListFocusOut"
            >
              <div
                v-if="orderedTags.pinned.length"
                role="group"
                :aria-label="t('library.filter.active_tags')"
                class="pinned-tags filter-pill-list p-2 mb-2 rounded-lg"
              >
                <FilterPill
                  v-for="option in orderedTags.pinned"
                  :key="option.label"
                  :data-tag="option.label"
                  :label="tagFilterLabel(option.label)"
                  :count="option.count"
                  :color="colorForTag(option.label)"
                  :state="tagPill(option.label).state"
                  :locked="tagPill(option.label).locked"
                  excludable
                  class="tag-pill"
                  @activate="setTagFilter(toggleIncludedFilterValue, option.label)"
                  @exclude="setTagFilter(toggleExcludedFilterValue, option.label)"
                  @contextmenu="openTagColorPicker($event, option.label)"
                  @keydown.shift.f10.prevent="openTagColorPicker($event, option.label)"
                />
              </div>
              <div class="filter-pill-list">
                <FilterPill
                  v-for="option in orderedTags.rest"
                  :key="option.label"
                  :data-tag="option.label"
                  :label="tagFilterLabel(option.label)"
                  :count="option.count"
                  :color="colorForTag(option.label)"
                  :state="tagPill(option.label).state"
                  :locked="tagPill(option.label).locked"
                  excludable
                  class="tag-pill"
                  @activate="setTagFilter(toggleIncludedFilterValue, option.label)"
                  @exclude="setTagFilter(toggleExcludedFilterValue, option.label)"
                  @contextmenu="openTagColorPicker($event, option.label)"
                  @keydown.shift.f10.prevent="openTagColorPicker($event, option.label)"
                />
                <div
                  v-if="!orderedTags.rest.length && (tagSearchQuery.trim() || !orderedTags.pinned.length)"
                  class="text-xs italic"
                  style="color: var(--text-muted)"
                >
                  {{ uniqueTags.length ? t("library.filter.no_matching_tags") : t("library.filter.no_tags_found") }}
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </aside>

    <!-- Main Content Area -->
    <div
      ref="libraryScroller"
      class="library-scroller flex-1 min-w-0 overflow-y-auto flex flex-col relative"
      :class="{ 'is-tv-mode': tvModeActive }"
      :style="libraryScrollerStyle"
    >
      <!-- Compact sticky context bar: appears once the header, tabs and toolbar scroll out of view.
           Zero flow height prevents scroll jump; aria-hidden keeps it out of focus and screen readers. -->
      <div class="library-sticky-anchor shrink-0" aria-hidden="true">
        <div
          v-if="stickyContextVisible"
          ref="stickyBarElement"
          class="library-sticky-bar"
          data-testid="library-sticky-context"
        >
          <div class="library-sticky-left">
            <IconSparkles
              v-if="stickyContext.isSmart"
              class="w-3.5 h-3.5 shrink-0 collection-smart-mark"
              aria-hidden="true"
            />
            <span class="library-sticky-tab">{{ stickyContext.tabLabel }}</span>
            <span
              v-if="stickyContext.filterBadgeText"
              class="library-sticky-filter-badge"
              data-testid="library-sticky-filter-badge"
            >
              <IconFilterFilled class="w-3.5 h-3.5 shrink-0 library-sticky-filter-icon" aria-hidden="true" />
              <span>{{ stickyContext.filterBadgeText }}</span>
            </span>
          </div>
          <span class="library-sticky-count" data-testid="library-sticky-count">{{ stickyContext.countText }}</span>
        </div>
      </div>

      <div ref="libraryHeaderContext" class="library-header-context shrink-0">
      <header class="library-header mb-4">
        <div class="library-header-row">
          <h2
            class="ui-page-heading text-3xl font-bold tracking-tight shrink-0"
            style="color: var(--text-primary)"
          >
            <IconDeviceGamepad2 class="ui-page-heading-icon" />
            <span>{{ t("library.header.your_library") }}</span>
          </h2>
          <p v-if="librarySummary" class="library-subtitle text-sm" :title="librarySummary">
            {{ librarySummary }}
          </p>
          <!-- Always secondary: the first-run panel owns the primary action of an empty
               library, and with games, Play and the update markers lead. -->
          <MenuButton
            split
            class="library-add-menu"
            :items="addMenuItems"
            :menu-label="t('library.header.more_ways_to_add')"
            :button-label="t('library.header.more_ways_to_add')"
            :main-label="t('library.header.add_game')"
            align="end"
            @main="showAddModal = true"
            @select="chooseAddMenuItem"
          >
            <template #main>
              <IconLibraryPlus class="ui-action-icon" aria-hidden="true" />
              <span class="library-add-label">{{ t("library.collection.add_game") }}</span>
            </template>
          </MenuButton>
        </div>
      </header>

      <!-- Collection tabs -->
      <div class="library-tabs-row mb-3">
        <div
          ref="collectionTabsElement"
          class="flex items-center gap-1.5 overflow-x-auto collections-tab-strip"
          role="tablist"
          :aria-label="t('library.collection.collections')"
          @keydown="handleCollectionTabsKeyboard"
        >
          <button
            data-collection-tab=""
            data-collection=""
            data-collection-kind="manual"
            role="tab"
            :aria-selected="activeCollection === ''"
            class="collection-tab shrink-0"
            :title="t('library.collection.every_game_in_your_library')"
            @click="selectCollectionTab('', 'manual')"
          >
            {{ t("library.collection.all") }}
            <span v-if="hasGames" class="collection-count library-total" aria-hidden="true">{{ games.length }}</span>
          </button>
          <template v-for="name in userCollections" :key="`manual:${name}`">
            <form
              v-if="renamingCollection?.kind === 'manual' && renamingCollection.name === name"
              class="shrink-0 flex items-center gap-1"
              @submit.prevent="commitCollectionRename"
            >
              <input
                data-rename-input
                v-model="renameCollectionDraft"
                type="text"
                :aria-label="t('library.collection.collection_name')"
                class="library-search-input rounded-lg px-2 py-1 text-sm w-36"
                @keydown.escape.prevent="cancelCollectionRename"
              />
              <button type="submit" class="ui-icon-btn p-1 rounded-sm" :title="t('library.collection.save_name')" :aria-label="t('library.collection.save_collection_name')">
                <IconCheck class="w-4 h-4" aria-hidden="true" />
              </button>
              <button
                type="button"
                class="ui-icon-btn p-1 rounded-sm"
                :title="t('library.collection.cancel_rename')"
                :aria-label="t('library.collection.cancel_rename')"
                @click="cancelCollectionRename"
              >
                <IconX class="w-4 h-4" aria-hidden="true" />
              </button>
            </form>
            <div
              v-else
              class="collection-tab-group"
              :class="{ 'collection-tab-group--active': activeCollectionKind === 'manual' && activeCollection === name }"
              role="presentation"
            >
              <button
                data-collection-tab=""
                data-collection-kind="manual"
                :data-collection="name"
                role="tab"
                :aria-selected="activeCollectionKind === 'manual' && activeCollection === name"
                class="collection-tab shrink-0"
                :title="t('library.collection.shift_f10_to_rename', { name })"
                aria-haspopup="menu"
                @click="selectCollectionTab(name, 'manual')"
                @contextmenu.prevent.stop="openCollectionTabMenu(name, 'manual', $event)"
                @keydown.shift.f10.prevent.stop="openCollectionTabMenu(name, 'manual', $event)"
                @keydown.context-menu.prevent.stop="openCollectionTabMenu(name, 'manual', $event)"
              >
                <span class="truncate max-w-40">{{ name }}</span>
                <span class="collection-count">{{ collectionCount(name) }}</span>
              </button>
              <button
                v-if="activeCollectionKind === 'manual' && activeCollection === name"
                type="button"
                data-collection-tab-more=""
                class="collection-tab-more shrink-0"
                :aria-label="t('library.collection.collection_actions', { name })"
                :title="t('library.collection.collection_actions', { name })"
                aria-haspopup="menu"
                :aria-expanded="collectionTabMenu?.kind === 'manual' && collectionTabMenu.name === name"
                @click.stop="toggleCollectionTabMenu(name, 'manual', $event)"
              >
                <IconDots class="w-4 h-4" aria-hidden="true" />
              </button>
            </div>
          </template>
          <span
            v-if="userCollections.length && smartCollections.length"
            class="collection-tab-divider shrink-0"
            aria-hidden="true"
          ></span>
          <template v-for="smart in smartCollections" :key="`smart:${smart.name}`">
            <form
              v-if="renamingCollection?.kind === 'smart' && renamingCollection.name === smart.name"
              class="shrink-0 flex items-center gap-1"
              @submit.prevent="commitCollectionRename"
            >
              <input
                data-rename-input
                v-model="renameCollectionDraft"
                type="text"
                :aria-label="t('library.collection.smart_collection_name')"
                class="library-search-input rounded-lg px-2 py-1 text-sm w-36"
                @keydown.escape.prevent="cancelCollectionRename"
              />
              <button type="submit" class="ui-icon-btn p-1 rounded-sm" :title="t('library.collection.save_name')" :aria-label="t('library.collection.save_smart_collection_name')">
                <IconCheck class="w-4 h-4" aria-hidden="true" />
              </button>
              <button
                type="button"
                class="ui-icon-btn p-1 rounded-sm"
                :title="t('library.collection.cancel_rename')"
                :aria-label="t('library.collection.cancel_rename')"
                @click="cancelCollectionRename"
              >
                <IconX class="w-4 h-4" aria-hidden="true" />
              </button>
            </form>
            <div
              v-else
              class="collection-tab-group"
              :class="{ 'collection-tab-group--active': activeCollectionKind === 'smart' && activeCollection === smart.name }"
              role="presentation"
            >
              <button
                data-collection-tab=""
                data-collection-kind="smart"
                :data-collection="smart.name"
                role="tab"
                :aria-selected="activeCollectionKind === 'smart' && activeCollection === smart.name"
                class="collection-tab collection-tab-smart shrink-0"
                :title="t('library.collection.smart_collection_shift_f10', { smart: smart.name })"
                aria-haspopup="menu"
                @click="selectCollectionTab(smart.name, 'smart')"
                @contextmenu.prevent.stop="openCollectionTabMenu(smart.name, 'smart', $event)"
                @keydown.shift.f10.prevent.stop="openCollectionTabMenu(smart.name, 'smart', $event)"
                @keydown.context-menu.prevent.stop="openCollectionTabMenu(smart.name, 'smart', $event)"
              >
                <IconSparkles class="w-3.5 h-3.5 shrink-0 collection-smart-mark" aria-hidden="true" />
                <span class="truncate max-w-40">{{ smart.name }}</span>
                <span class="collection-count">{{ smartCount(smart.name) }}</span>
              </button>
              <button
                v-if="activeCollectionKind === 'smart' && activeCollection === smart.name"
                type="button"
                data-collection-tab-more=""
                class="collection-tab-more shrink-0"
                :aria-label="t('library.collection.collection_actions_label', { smart: smart.name })"
                :title="t('library.collection.collection_actions_hint', { smart: smart.name })"
                aria-haspopup="menu"
                :aria-expanded="collectionTabMenu?.kind === 'smart' && collectionTabMenu.name === smart.name"
                @click.stop="toggleCollectionTabMenu(smart.name, 'smart', $event)"
              >
                <IconDots class="w-4 h-4" aria-hidden="true" />
              </button>
            </div>
          </template>
          <form
            v-if="showNewCollectionInline"
            class="shrink-0 flex items-center gap-1"
            @submit.prevent="createCollectionFromTab"
          >
            <input
              ref="newCollectionInput"
              v-model="newCollectionName"
              type="text"
              :aria-label="createCollectionKind === 'smart' ? t('library.collection.new_smart_collection_name') : t('library.collection.new_collection_name')"
              :placeholder="createCollectionKind === 'smart' ? t('library.collection.smart_collection_name') : t('library.collection.collection_name')"
              maxlength="40"
              class="library-search-input rounded-lg px-2 py-1 text-sm w-40"
              @keydown.escape.prevent="cancelInlineCollectionCreate"
            />
            <button
              type="submit"
              class="ui-icon-btn p-1 rounded-sm"
              :title="createCollectionKind === 'smart' ? t('library.collection.create_smart_collection') : t('library.collection.create_collection')"
              :aria-label="createCollectionKind === 'smart' ? t('library.collection.create_smart_collection') : t('library.collection.create_collection')"
            >
              <IconCheck class="w-4 h-4" aria-hidden="true" />
            </button>
            <button
              type="button"
              class="ui-icon-btn p-1 rounded-sm"
              :title="t('common.button.cancel')"
              :aria-label="t('library.collection.cancel_new_collection')"
              @click="cancelInlineCollectionCreate"
            >
              <IconX class="w-4 h-4" aria-hidden="true" />
            </button>
          </form>
          <button
            v-else
            ref="addCollectionButton"
            type="button"
            class="collection-tab collection-tab-add shrink-0"
            :title="t('library.collection.new_collection')"
            :aria-label="t('library.collection.new_collection')"
            aria-haspopup="menu"
            :aria-expanded="!!createCollectionMenu"
            @click.stop="toggleCreateCollectionMenu($event)"
          >
            <IconPlus class="w-4 h-4" />
          </button>
        </div>
        <p
          v-if="collectionError"
          role="alert"
          class="text-xs mt-1"
          style="color: var(--danger-text)"
        >
          {{ collectionError }}
        </p>
      </div>

      <!-- Search, Filters, Select and the View menu share one row; narrow columns put search on its own row. -->
      <!-- Holds the toolbar's place while the library loads, so the cards do not move down. -->
      <div v-if="displayState === 'loading'" class="library-toolbar-skeleton mb-5" aria-hidden="true"></div>
      <div v-if="showLibraryTools" class="library-toolbar relative mb-5">
        <div v-if="hasGames" class="library-toolbar-search relative">
          <IconZoom
            class="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4"
            style="color: var(--text-muted)"
          />
          <input
            ref="searchInput"
            v-model="searchQuery"
            data-page-kept
            type="text"
            :aria-label="t('library.toolbar.search_games')"
            aria-describedby="library-search-hint"
            @keydown.down="focusFirstResult"
            :placeholder="searchPlaceholder"
            class="library-search-input w-full rounded-lg pl-10 pr-10 py-2 text-sm focus:outline-none"
          />
          <!-- Named after the field, so it differs from the no-results "Clear search" button. -->
          <button
            v-if="searchQuery"
            type="button"
            :aria-label="t('library.toolbar.clear_search_field')"
            :title="t('library.toolbar.clear_search_field')"
            class="ui-icon-btn absolute right-2 top-1/2 -translate-y-1/2 p-1 rounded-sm"
            @click="clearSearch"
          >
            <IconX class="w-4 h-4" aria-hidden="true" />
          </button>
        </div>

        <span id="library-search-hint" class="absolute left-0 top-full mt-0.5 text-xs">
          {{ t("library.toolbar.down_arrow_focuses_the_first") }}
        </span>
        <div class="library-toolbar-controls">
          <button
            @click="toggleFiltersPane"
            class="library-toolbar-btn ui-action-btn relative"
            :aria-expanded="filtersPaneShown"
            :aria-label="activeFilterCount > 0 ? t('library.toolbar.filters_active', { active_filter_count: formatFixed(activeFilterCount) }) : t('library.toolbar.filters')"
            :title="filtersPaneShown ? t('library.toolbar.hide_filters') : t('library.toolbar.show_filters')"
          >
            <IconFilterFilled class="ui-action-icon" aria-hidden="true" />
            <span class="library-toolbar-label">{{ t("library.toolbar.filters") }}</span>
            <span
              v-if="activeFilterCount > 0"
              class="library-toolbar-badge absolute -top-1.5 -right-1.5 min-w-5 h-5 rounded-(--radius-full) px-1 text-xs font-bold flex items-center justify-center"
              style="background: var(--brand); color: var(--on-brand)"
              aria-hidden="true"
            >
              {{ activeFilterCount }}
            </span>
          </button>
          <button
            type="button"
            class="library-toolbar-btn ui-action-btn"
            v-if="hasGames"
            :aria-pressed="selectionMode"
            :aria-label="t('common.button.select')"
            :title="t('library.toolbar.select_games_for_bulk_actions')"
            @click="selectionMode ? clearSelection() : (selecting = true)"
          >
            <IconListCheck class="ui-action-icon" aria-hidden="true" />
            <span class="library-toolbar-label">{{ t("common.button.select") }}</span>
          </button>
          <button
            type="button"
            class="library-toolbar-btn ui-action-btn"
            v-if="hasGames"
            :aria-label="t('library.toolbar.random_game')"
            :title="t('library.toolbar.pick_a_random_game')"
            data-testid="random-game-button"
            @click="openRandomPick"
          >
            <IconDice5 class="ui-action-icon" aria-hidden="true" />
            <span class="library-toolbar-label">{{ t("library.toolbar.random") }}</span>
          </button>

          <!-- Layout, sort, order and card size. The list column headers change the same sort. -->
          <LibraryViewMenu
            class="library-view-menu"
            :layout-mode="layoutMode"
            :layout-options="layoutOptions"
            :card-size="cardSize"
            :sort-by="effectiveSort.sortBy"
            :sort-dir="effectiveSort.sortDir"
            :sort-options="viewSortOptions"
            :asc-label="ascSortOrderLabel"
            :desc-label="descSortOrderLabel"
            :sort-summary="sortSummary"
            @select-layout="layoutMode = $event"
            @select-card-size="cardSize = $event"
            @select-sort="setSortField($event)"
            @select-dir="applySortState({ sortBy: effectiveSort.sortBy, sortDir: $event })"
          />

          <span
            v-if="filteredGames.length !== games.length"
            class="library-result-count text-xs whitespace-nowrap"
            >{{ t("library.toolbar.of", { number: formatFixed(filteredGames.length), number_2: formatFixed(games.length) }) }}</span
          >
        </div>
      </div>
      </div>

      <!-- One-time introduction of the new setup for existing installs.
           It never stacks with the ownership review: that banner waits and
           stays available after this one is dismissed. -->
      <div
        v-if="onboarding.introVisible.value"
        class="smart-edit-bar mb-3 shrink-0"
        role="region"
        :aria-label="t('library.banner.what_is_new_in_setup')"
        data-testid="setup-intro-banner"
        data-controller-group
      >
        <div class="smart-edit-bar-title">
          <IconSparkles class="w-4 h-4 shrink-0 collection-smart-mark" aria-hidden="true" />
          <span class="text-sm">
            <TText name="library.setup_note"><template #strong="{ text }"><strong>{{ text }}</strong></template></TText>
            <span v-if="onboarding.introError.value" role="alert" class="block">{{ onboarding.introError.value }}</span>
          </span>
        </div>
        <div class="smart-edit-bar-actions">
          <button
            type="button"
            class="smart-edit-btn smart-edit-btn--primary"
            data-controller-primary
            data-testid="setup-intro-sources"
            @click="openSourcesFromIntro"
          >
            {{ t("library.banner.open_sources") }}
          </button>
          <button
            type="button"
            class="smart-edit-btn"
            data-testid="setup-intro-dismiss"
            @click="void onboarding.dismissIntro()"
          >
            {{ t("library.banner.dismiss") }}
          </button>
        </div>
      </div>

      <!-- One-time legacy ownership review banner -->
      <div
        v-else-if="ownershipReviewCandidates.length > 0"
        class="smart-edit-bar mb-3 shrink-0"
        role="region"
        :aria-label="t('library.banner.review_past_games')"
        data-testid="ownership-review-banner"
        data-controller-group
      >
        <div class="smart-edit-bar-title">
          <IconSparkles class="w-4 h-4 shrink-0 collection-smart-mark" aria-hidden="true" />
          <span class="text-sm">
            <TText name="library.banner.review_and_mark_any" :values="{ ownership_review_banner_summary: ownershipReviewBannerSummary(ownershipReviewCandidates.length) }"><template #strong="{ text }"><strong>{{ text }}</strong></template></TText>
          </span>
        </div>
        <div class="smart-edit-bar-actions">
          <button
            type="button"
            class="smart-edit-btn smart-edit-btn--primary"
            data-controller-primary
            data-testid="ownership-review-open"
            @click="openOwnershipReview"
          >
            {{ t("library.banner.review_games") }}
          </button>
          <button
            type="button"
            class="smart-edit-btn"
            :disabled="ownershipReviewSubmitting"
            data-testid="ownership-review-banner-dismiss"
            @click="dismissOwnershipReview"
          >
            {{ t("library.banner.dismiss") }}
          </button>
        </div>
      </div>

      <!-- Catalog match review: background suggestions wait for approval -->
      <div
        v-if="showMatchReviewBar"
        class="smart-edit-bar mb-3 shrink-0"
        role="region"
        :aria-label="t('library.matches.suggested_catalog_matches')"
        data-testid="match-review-bar"
        data-controller-group
      >
        <div class="smart-edit-bar-title">
          <IconLink class="w-4 h-4 shrink-0 collection-smart-mark" aria-hidden="true" />
          <span v-if="matchReviewProgress" role="status" class="text-sm">{{ matchReviewProgress }}</span>
          <span v-else class="text-sm">
            {{ t("library.matches.game_catalog_found_for_games", { review_button: reviewButtonLabel(matchReviewCount) }) }}
          </span>
        </div>
        <div v-if="!matchReviewProgress" class="smart-edit-bar-actions">
          <button
            type="button"
            class="smart-edit-btn smart-edit-btn--primary"
            data-controller-primary
            data-testid="match-review-open"
            :disabled="matchReviewBusy"
            @click="openMatchReview"
          >
            {{ matchReviewBusy ? t("library.matches.loading") : t("library.matches.review") }}
          </button>
          <button
            type="button"
            class="smart-edit-btn"
            data-testid="match-review-later"
            @click="hideMatchReview"
          >
            {{ t("library.matches.later") }}
          </button>
        </div>
      </div>

      <!-- Smart collection edit mode bar -->
      <div
        v-if="smartEdit"
        class="smart-edit-bar mb-3 shrink-0"
        role="region"
        :aria-label="t('library.rules.editing_smart_collection', { smart_edit: smartEdit.name })"
        data-controller-group
      >
        <div class="smart-edit-bar-title">
          <IconSparkles class="w-4 h-4 shrink-0 collection-smart-mark" aria-hidden="true" />
          <span class="text-sm"><TText name="library.rules.editing" :values="{ smart_edit: smartEdit.name }"><template #strong="{ text }"><strong>{{ text }}</strong></template></TText></span>
          <span
            v-if="!smartEditCanSave"
            role="status"
            class="smart-edit-empty-note text-xs"
          >
            {{ t("library.rules.smart_collection_needs_at_least") }}
          </span>
          <span
            v-if="smartEditError"
            role="alert"
            class="text-xs"
            style="color: var(--danger-text)"
          >
            {{ smartEditError }}
          </span>
        </div>
        <div class="smart-edit-bar-actions">
          <form
            v-if="smartEditSaveAsNewOpen"
            class="flex flex-wrap items-center gap-1.5"
            @submit.prevent="saveSmartCollectionEditAsNew"
            @keydown.esc.stop.prevent="closeSmartEditSaveAsNew"
          >
            <input
              ref="smartEditSaveAsNewInput"
              v-model="smartEditNewName"
              type="text"
              :aria-label="t('library.rules.new_smart_collection_name')"
              aria-describedby="new-smart-preview"
              :placeholder="t('library.rules.new_smart_collection_name')"
              maxlength="40"
              class="library-search-input w-44 rounded-lg px-2 py-1 text-xs"
              :aria-invalid="!!smartEditError"
            />
            <button
              type="submit"
              class="smart-edit-btn smart-edit-btn--primary"
              data-controller-primary
              :disabled="!smartEditCanSave"
            >
              {{ t("common.button.save") }}
            </button>
            <button
              type="button"
              class="smart-edit-btn"
              @click="closeSmartEditSaveAsNew"
            >
              {{ t("common.button.cancel") }}
            </button>
            <span id="new-smart-preview" class="basis-full text-xs" role="status">{{ smartPreview }}</span>
          </form>
          <template v-else>
            <button
              type="button"
              class="smart-edit-btn smart-edit-btn--primary"
              :data-controller-primary="smartEditCanSave ? '' : undefined"
              :disabled="!smartEditCanSave"
              @click="saveSmartCollectionEdit"
            >
              {{ t("common.button.save") }}
            </button>
            <button
              ref="smartEditSaveAsNewButton"
              type="button"
              class="smart-edit-btn"
              :disabled="!smartEditCanSave"
              @click="openSmartEditSaveAsNew"
            >
              {{ t("library.rules.save_as_new") }}
            </button>
            <button
              type="button"
              class="smart-edit-btn"
              @click="cancelSmartCollectionEdit"
            >
              {{ t("common.button.cancel") }}
            </button>
          </template>
        </div>
      </div>

      <div
        v-if="activeSmartCollection && !smartEdit"
        class="smart-rules-row flex flex-wrap items-center gap-2 pb-3 shrink-0"
        role="region"
        :aria-label="t('library.rules.rules', { active_smart_collection: activeSmartCollection.name })"
      >
        <span class="smart-rules-lead">
          <IconSparkles class="w-3.5 h-3.5 shrink-0 collection-smart-mark" aria-hidden="true" />
          <span>{{ t("library.rules.lead") }}</span>
        </span>
        <template v-for="unit in smartRuleChipUnits" :key="`smart-unit:${unit.groupIndex}`">
          <span v-if="unit.groupIndex > 0" class="filter-group-or">{{ t("library.rules.or") }}</span>
          <span
            v-for="chip in unit.chips"
            :key="`smart:${chip.key}`"
            class="filter-chip filter-chip--locked px-3 py-1 rounded-(--radius-full) text-xs"
            :class="{ 'filter-chip--excluded': chip.excluded }"
            :title="t('library.rules.rule_from_this_smart_collection')"
          >
            <IconBan v-if="chip.excluded" class="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
            <IconLock v-else class="w-3 h-3 shrink-0" aria-hidden="true" />
            <span>{{ chip.label }}</span>
          </span>
        </template>
        <button
          type="button"
          class="smart-rules-edit-btn ui-action-btn"
          @click="startSmartCollectionEdit(activeSmartCollection.name)"
        >
          {{ t("library.rules.edit_rules") }}
        </button>
      </div>

      <div
        v-if="showLibraryTools && (hasActiveFilters || activePaneGroups.length > 1)"
        class="flex flex-wrap items-center gap-2 pb-3"
        role="group"
        :aria-label="smartEdit ? t('library.rules.smart_collection_rules') : t('library.rules.active_filters')"
      >
        <template v-if="activeChipUnits.length === 1">
          <button
            v-for="chip in activeChipUnits[0]!.chips"
            :key="chip.key"
            type="button"
            class="filter-chip ui-action-btn px-3 py-1 rounded-(--radius-full) text-xs"
            :class="{ 'filter-chip--excluded': chip.excluded }"
            :aria-label="t('library.rules.remove_filter', { chip: chip.label })"
            @click="removeFilterChip(chip)"
          >
            <IconBan v-if="chip.excluded" class="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
            <span>{{ chip.label }}</span>
            <IconX class="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
          </button>
        </template>
        <template v-else>
          <template v-for="unit in activeChipUnits" :key="unit.groupIndex">
            <span v-if="unit.groupIndex > 0" class="filter-group-or">{{ t("library.rules.or") }}</span>
            <div
              class="filter-group-unit"
              :class="{ 'filter-group-unit--selected': unit.selected }"
              data-filter-group-unit
              :data-group-index="unit.groupIndex"
              :data-selected="unit.selected ? 'true' : 'false'"
              @click="onGroupUnitClick($event, unit.groupIndex)"
            >
              <button
                v-if="unit.empty"
                type="button"
                class="filter-group-empty-btn ui-action-btn"
                :aria-pressed="unit.selected"
                @click.stop="selectActiveFilterGroup(unit.groupIndex)"
              >
                <IconCheck v-if="unit.selected" class="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                <span>{{ t("library.rules.group_empty", { group_number: unit.groupNumber }) }}</span>
              </button>
              <template v-else>
                <button
                  type="button"
                  class="filter-group-unit-tag ui-action-btn"
                  :class="{ 'filter-group-unit-tag--selected': unit.selected }"
                  :aria-label="t('library.rules.select_group', { group_number: unit.groupNumber, number: formatFixed(activeChipUnits.length) })"
                  :aria-pressed="unit.selected"
                  @click.stop="selectActiveFilterGroup(unit.groupIndex)"
                >
                  <IconCheck v-if="unit.selected" class="w-3 h-3 shrink-0" aria-hidden="true" />
                  <span>{{ unit.groupNumber }}</span>
                </button>
                <button
                  v-for="chip in unit.chips"
                  :key="chip.key"
                  type="button"
                  class="filter-chip ui-action-btn px-3 py-1 rounded-(--radius-full) text-xs"
                  :class="{ 'filter-chip--excluded': chip.excluded }"
                  :aria-label="t('library.rules.remove_filter_from_group', { chip: chip.label, group_number: unit.groupNumber })"
                  @click.stop="removeFilterChip(chip)"
                >
                  <IconBan v-if="chip.excluded" class="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                  <span>{{ chip.label }}</span>
                  <IconX class="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                </button>
              </template>
            </div>
          </template>
        </template>
        <button
          v-if="hasActiveFilters && activePaneGroups.length < MAX_FILTER_GROUPS"
          type="button"
          class="filter-or-btn ui-action-btn px-2.5 py-1 text-xs font-medium"
          :title="t('library.rules.add_an_or_filter_group')"
          @click="addOrFilterGroup"
        >{{ t("library.rules.or_button") }}</button>
        <template v-if="!smartEdit && activeCollectionKind !== 'smart' && hasActiveFilters">
          <button
            v-if="!savePresetOpen"
            ref="savePresetButton"
            class="filter-preset-btn ui-action-btn px-2.5 py-1 text-xs font-medium"
            :title="t('library.rules.save_the_current_filters')"
            @click="openSavePreset"
          >{{ t("library.rules.save_as_smart_collection") }}</button>
          <form
            v-else
            class="flex flex-wrap items-center gap-1.5"
            @submit.prevent="saveFilterPreset"
            @keydown.esc.stop.prevent="closeSavePreset"
          >
            <input
              ref="savePresetInput"
              v-model="newPresetName"
              type="text"
              :aria-label="t('library.rules.smart_collection_name')"
              :placeholder="t('library.rules.smart_collection_name')"
              maxlength="40"
              class="library-search-input w-44 rounded-lg px-2 py-1 text-xs"
              :aria-invalid="!!presetError"
              :aria-describedby="presetError ? 'save-preset-error save-preset-preview' : 'save-preset-preview'"
            />
            <button
              type="submit"
              class="smart-edit-btn smart-edit-btn--primary"
              :title="t('library.rules.save_the_current_filters')"
            >{{ t("common.button.save") }}</button>
            <span id="save-preset-preview" class="basis-full text-xs" role="status">{{ smartPreview }}</span>
            <span v-if="presetError" id="save-preset-error" role="alert" class="text-xs" style="color: var(--danger-text)">{{ presetError }}</span>
          </form>
        </template>
        <button v-if="!smartEdit" class="filter-clear filter-clear--all ui-action-btn" @click="clearFilters">{{ t("library.rules.clear_all") }}</button>
      </div>

      <p
        v-if="displayState === 'list' && unratedExcludedNote"
        class="rating-excluded-note pb-3 shrink-0"
        role="status"
      >
        {{ unratedExcludedNote }}
      </p>

      <p class="sr-only" role="status" aria-atomic="true">{{ resultAnnouncement }}</p>
      <!-- Keyboard help for the focused card or row (their aria-describedby). -->
      <div v-if="versionTip" class="library-version-tip" role="tooltip" :style="versionTip.style">
        <span>{{ t("library.load.installed") }}</span><bdi>{{ versionTip.game.version || t("library.load.unknown") }}</bdi>
        <span>{{ t("library.load.update") }}</span><bdi>{{ versionTip.game.latest_version }}</bdi>
      </div>
      <p id="library-item-hint" class="sr-only">{{ libraryItemHint }}</p>
      <div v-if="displayState === 'error'" class="empty-state flex-1" role="alert">
        <IconAlertTriangle class="empty-state-icon" aria-hidden="true" />
        <h3 class="empty-state-title">{{ loadError }}</h3>
        <p v-if="loadErrorCause" class="library-load-cause">{{ t("library.load.cause", { load_error_cause: loadErrorCause }) }}</p>
        <p class="empty-state-subtext">{{ t("library.load.retry_or_restart_wlib") }}</p>
        <button
          class="library-no-results-btn ui-action-btn"
          @click="loadGames()"
        >
          <IconRefresh class="ui-action-icon" aria-hidden="true" />
          {{ t("common.button.retry") }}
        </button>
      </div>
      <div v-else-if="displayState === 'loading'" class="library-skeletons grid gap-4 pb-12"
        :class="layoutMode === 'list' ? 'library-skeletons--list' : `library-cards--${layoutMode}`"
        :style="{ '--card-scale': cardScales[cardSize] }"
        role="status" :aria-label="t('library.load.loading_library')" aria-busy="true">
        <div v-for="n in 12" :key="n" class="library-skeleton rounded-xl"
          :class="`library-skeleton--${layoutMode}`" aria-hidden="true">
          <template v-if="layoutMode === 'grid'">
            <div class="library-skeleton-cover"></div>
            <div class="ui-cover-card-text">
              <div class="library-skeleton-line text-base">&nbsp;</div>
              <div class="library-skeleton-line library-skeleton-line--byline">&nbsp;</div>
              <div class="library-skeleton-line library-skeleton-line--facts">&nbsp;</div>
            </div>
          </template>
        </div>
      </div>
      <section
        v-else-if="displayState === 'empty'"
        class="empty-state library-first-run flex-1"
        aria-labelledby="library-first-run-title"
      >
        <IconDeviceGamepad2Filled class="empty-state-icon" aria-hidden="true" />
        <h3 id="library-first-run-title" class="empty-state-title">{{ t("library.first_run.add_your_games") }}</h3>
        <p class="empty-state-subtext library-first-run-lead">{{ LIBRARY_FIRST_RUN_LEAD }}</p>
        <p class="empty-state-hint library-first-run-lead">{{ LIBRARY_FIRST_RUN_LOCAL_NOTE }}</p>
        <button
          type="button"
          class="library-first-run-primary"
          data-controller-primary
          aria-describedby="library-first-run-primary-hint"
          @click="showImportModal = true"
        >
          <IconFolderPlus class="ui-action-icon" aria-hidden="true" />
          {{ t("library.first_run.import_a_folder_of_games") }}
        </button>
        <p id="library-first-run-primary-hint" class="empty-state-hint">
          {{ t("library.first_run.each_subfolder_that_holds") }}
        </p>
        <ul class="library-first-run-list" :aria-label="t('library.first_run.other_ways_to_add_games')">
          <li v-for="action in firstRunGroups.local" :key="action.id">
            <button type="button" class="library-first-run-option" @click="runFirstRunAction(action.id)">
              <component :is="FIRST_RUN_ICONS[action.id]" class="library-first-run-option-icon" aria-hidden="true" />
              <span class="library-first-run-option-text">
                <span class="library-first-run-option-label">{{ action.label }}</span>
                <span class="library-first-run-option-detail">{{ action.detail }}</span>
              </span>
              <IconChevronRight class="library-first-run-option-chevron" aria-hidden="true" />
            </button>
          </li>
        </ul>
        <h4 id="library-first-run-optional" class="library-first-run-group">
          {{ LIBRARY_FIRST_RUN_OPTIONAL_HEADING }}
        </h4>
        <ul class="library-first-run-list library-first-run-list--optional" aria-labelledby="library-first-run-optional">
          <li v-for="action in firstRunGroups.optional" :key="action.id">
            <button type="button" class="library-first-run-option" @click="runFirstRunAction(action.id)">
              <component :is="FIRST_RUN_ICONS[action.id]" class="library-first-run-option-icon" aria-hidden="true" />
              <span class="library-first-run-option-text">
                <span class="library-first-run-option-label">{{ action.label }}</span>
                <span class="library-first-run-option-detail">{{ action.detail }}</span>
              </span>
              <IconChevronRight class="library-first-run-option-chevron" aria-hidden="true" />
            </button>
          </li>
        </ul>
        <button type="button" class="library-first-run-help" @click="openGettingStarted">
          {{ t("library.first_run.guide") }}
          <IconExternalLink class="library-first-run-help-icon" aria-hidden="true" />
          <span class="sr-only">{{ t("library.first_run.opens_in_your_browser") }}</span>
        </button>
      </section>

      <div v-else-if="displayState === 'no-results'" class="empty-state library-no-results flex-1">
        <component :is="noResultsIcon" class="empty-state-icon" aria-hidden="true" />
        <div class="library-no-results-text">
          <h3 class="empty-state-title">{{ noResults.title }}</h3>
          <p v-if="noResults.detail" class="empty-state-subtext">{{ noResults.detail }}</p>
        </div>
        <div class="library-no-results-actions">
          <template v-if="noResults.kind === 'smart-collection-empty'">
            <button
              type="button"
              class="library-no-results-btn ui-action-btn"
              data-controller-primary
              @click="selectCollectionTab('', 'manual')"
            >
              {{ t("library.empty.show_all_games") }}
            </button>
          </template>
          <button
            v-else-if="noResults.kind === 'collection-empty'"
            type="button"
            class="library-no-results-btn ui-action-btn"
            data-controller-primary
            @click="selectCollectionTab('', 'manual')"
          >
            {{ t("library.empty.show_all_games") }}
          </button>
          <template v-else>
            <button
              v-if="noResultsSearch"
              type="button"
              class="library-no-results-btn ui-action-btn"
              data-controller-primary
              @click="clearSearch"
            >
              <IconX class="ui-action-icon" aria-hidden="true" />
              {{ t("library.empty.clear_search") }}
            </button>
            <button
              v-if="activeFilterCount"
              type="button"
              class="library-no-results-btn ui-action-btn"
              :data-controller-primary="noResultsSearch ? undefined : ''"
              @click="clearFilterValues"
            >
              <IconFilterFilled class="ui-action-icon" aria-hidden="true" />
              {{ noResults.kind === "quick-filter-empty" && !activeCollection ? t("library.empty.show_all_games") : t("library.empty.clear_filters") }}
            </button>
            <button
              v-if="activeCollection && noResults.kind === 'no-match'"
              type="button"
              class="library-no-results-btn ui-action-btn"
              @click="selectCollectionTab('', 'manual')"
            >
              {{ t("library.empty.look_in_all_games") }}
            </button>
            <button
              v-if="discoverAvailable && noResultsSearch && noResults.kind === 'no-match'"
              type="button"
              class="library-no-results-btn ui-action-btn"
              @click="lookInDiscover"
            >
              <IconCompass class="ui-action-icon" aria-hidden="true" />
              {{ t("library.empty.look_in_discover") }}
            </button>
          </template>
        </div>
      </div>

      <div v-else-if="layoutMode === 'list'" ref="listScroller" class="library-table-wrap mb-12">
        <table class="library-table library-window" role="grid" :aria-label="t('library.empty.games')" aria-multiselectable="true" :aria-rowcount="filteredGames.length + 1">
          <caption class="sr-only">
            {{ t("library.empty.games_in_your_library_select") }}
          </caption>
          <thead>
            <tr aria-rowindex="1">
              <th
                v-for="column in tableColumns"
                :key="column.id"
                :class="column.class"
                scope="col"
                :aria-sort="
                  column.sortKey
                    ? effectiveSort.sortBy === column.sortKey
                      ? effectiveSort.sortDir === 'asc'
                        ? 'ascending'
                        : 'descending'
                      : 'none'
                    : undefined
                "
              >
                <button
                  v-if="column.sortKey"
                  @click="toggleSort(column.sortKey)"
                  class="library-th-btn w-full text-left py-2.5 whitespace-nowrap"
                  :class="{ 'is-sorted': effectiveSort.sortBy === column.sortKey }"
                >
                  <span>{{ column.label }}</span>
                  <IconArrowUp
                    v-if="effectiveSort.sortBy === column.sortKey && effectiveSort.sortDir === 'asc'"
                    class="library-th-sort-icon"
                    aria-hidden="true"
                  />
                  <IconArrowDown
                    v-else-if="effectiveSort.sortBy === column.sortKey"
                    class="library-th-sort-icon"
                    aria-hidden="true"
                  />
                </button>
                <span v-else class="inline-block py-2.5 whitespace-nowrap font-bold">{{ column.label }}</span>
              </th>
              <th scope="col"><span class="sr-only">{{ t("library.actions") }}</span></th>
            </tr>
          </thead>
          <tbody ref="windowContainer">
            <tr v-if="shownWindow.padTop > 0" class="library-table-spacer" aria-hidden="true">
              <td :colspan="tableColumns.length + 1" :style="{ height: `${shownWindow.padTop}px` }"></td>
            </tr>
            <GameRow
              v-for="(game, index) in renderedGames"
              :key="game.id"
              :game="game"
              :row-index="shownWindow.start + index + 2"
              :move-state="gameMoves.moveStateFor(game.id).state"
              :move-percent="gameMoves.moveStateFor(game.id).percent"
              :move-copy="gameMoves.moveStateFor(game.id).copy"
              :selected="selectedIds.has(game.id)"
              :selection-mode="selectionMode"
              :running="runningGameIds.has(game.id)"
              :backing-up-saves="backingUpGameIds.has(game.id)"
              :can-download-update="canDownloadGameUpdate(game)"
              :download-status="downloadStatusForGame(game.id)"
              :download-running="isDownloadRunningForGame(game.id)"
              :download-ready="isDownloadReadyForGame(game.id)"
              :primary="shownWindow.start + index === shownWindow.primary"
              @activate="handleCardClick"
              @contextmenu="openContextMenu"
              @toggle-game="toggleGame"
              @target-select="launchTargetFromSelect"
              @download-update="startGameUpdate"
            />
            <tr v-if="shownWindow.padBottom > 0" class="library-table-spacer" aria-hidden="true">
              <td :colspan="tableColumns.length + 1" :style="{ height: `${shownWindow.padBottom}px` }"></td>
            </tr>
          </tbody>
        </table>
      </div>

      <div
        v-else
        ref="windowContainer"
        role="grid"
        :aria-label="t('library.games')"
        aria-multiselectable="true"
        :aria-rowcount="filteredGames.length"
        class="library-cards library-window grid gap-4 pb-12"
        :style="libraryGridStyle"
        :class="
          layoutMode === 'compact'
            ? 'library-cards--compact'
            : layoutMode === 'banner'
              ? 'library-cards--banner'
              : 'library-cards--grid'
        "
      >
        <GameCard
          v-for="(game, index) in renderedGames"
          :key="game.id"
          :game="game"
          :move-state="gameMoves.moveStateFor(game.id).state"
          :move-percent="gameMoves.moveStateFor(game.id).percent"
          :move-copy="gameMoves.moveStateFor(game.id).copy"
          :layout-mode="layoutMode"
          :selected="selectedIds.has(game.id)"
          :running="runningGameIds.has(game.id)"
          :backing-up-saves="backingUpGameIds.has(game.id)"
          :menu-open="openLaunchTargetMenuId === game.id"
          :updating="updatingId === game.id"
          :update-busy="updatingId !== null"
          :can-check-updates="canCheckGame(game)"
          :can-download-update="canDownloadGameUpdate(game)"
          :download-status="downloadStatusForGame(game.id)"
          :download-running="isDownloadRunningForGame(game.id)"
          :download-ready="isDownloadReadyForGame(game.id)"
          :selection-mode="selectionMode"
          :show-adjusted-rating="showAdjustedRating"
          :row-index="shownWindow.start + index + 1"
          :primary="shownWindow.start + index === shownWindow.primary"
          :original-cover="originalCovers"
          @activate="handleCardClick"
          @contextmenu="openContextMenu"
          @toggle-game="toggleGame"
          @toggle-menu="toggleLaunchTargetMenu"
          @launch-target="launchSelectedTarget"
          @check-update="checkUpdate"
          @download-update="startGameUpdate"
        />
      </div>

      <Teleport to="body">
        <div
          v-if="contextMenu"
          ref="contextMenuElement"
          data-controller-select
          role="dialog"
          :aria-label="t('library.actions_label', { title: contextMenu.game.title })"
          class="game-context-menu"
          :style="{ left: `${toCssPx(contextMenu.x)}px`, top: `${toCssPx(contextMenu.y)}px` }"
          @click.stop
          @contextmenu.prevent
          @keydown="handleContextMenuKeyboard"
        >
          <p
            class="truncate px-2 py-1 text-xs font-bold"
            :title="contextMenu.game.title"
          >
            {{ contextMenu.game.title }}
          </p>
          <template v-if="contextMenuView === 'actions'">
            <div role="separator" class="context-sep" />
            <button v-if="tvModeActive" data-testid="context-random-game" @click="closeContextMenu(false); openRandomPick()">{{ t("library.random_game") }}</button>
            <button @click="toggleFromMenu(contextMenu.game.id)">
              {{ selectedIds.has(contextMenu.game.id) ? t("library.deselect") : t("common.button.select") }}
            </button>
            <button
              @click="runContextAction('play')"
              :style="isInstalled(contextMenu.game) && runningGameIds.has(contextMenu.game.id) ? 'color: var(--danger-text)' : undefined"
            >
              {{ !isInstalled(contextMenu.game) ? t("library.set_up") : runningGameIds.has(contextMenu.game.id) ? t("common.button.stop") : t("common.button.play") }}
            </button>
            <div v-if="!(runningGameIds.has(contextMenu.game.id) && contextTools.length)" role="separator" class="context-sep" />
            <template v-if="runningGameIds.has(contextMenu.game.id) && contextTools.length">
              <div role="separator" class="context-sep" />
              <button v-for="tool in contextTools" :key="tool.id" type="button" class="context-item" :disabled="loadingCompanionId !== null" @click="launchContextTool(tool)">{{ tool.name }}</button>
              <div role="separator" class="context-sep" />
            </template>
            <button
              @click="runContextAction('folder')"
              :disabled="!gameFolder(contextMenu.game.exe_path)"
            >
              {{ t("library.open_folder") }}
            </button>
            <button
              v-if="gamePage(contextMenu.game)"
              @click="runContextAction('thread')"
            >
              {{ t("library.open_button", { label: gamePage(contextMenu.game)?.label }) }}
            </button>
            <button
              v-if="gamePage(contextMenu.game)"
              @click="runContextAction('copy-thread')"
            >
              {{ t("library.copy_link", { label: gamePage(contextMenu.game)?.label }) }}
            </button>
            <div role="separator" class="context-sep" />
            <button
              v-if="contextUpdateAction"
              type="button"
              @click="runContextAction('download-update')"
              :disabled="!!contextUpdateAction.menuDisabledReason"
              :title="contextUpdateAction.menuDisabledReason || contextUpdateAction.tagTitle"
            >
              {{ contextUpdateAction.menuLabel }}
            </button>
            <button
              @click="runContextAction('check')"
              :disabled="!canCheckGame(contextMenu.game) || updatingId !== null"
            >
              {{ t("library.check_update") }}
            </button>
            <button
              v-if="contextMenu.game.update_checks_off || canCheckGame(contextMenu.game)"
              @click="runContextAction('toggle-checks')"
            >{{ contextMenu.game.update_checks_off ? t("library.resume_update_checks") : t("library.stop_checking_for_updates") }}</button>
            <button
              v-if="!contextMenu.game.update_checks_off && (isUpdateSkipped(contextMenu.game) || hasAvailableUpdate(contextMenu.game))"
              @click="runContextAction('skip-version')"
            >{{ isUpdateSkipped(contextMenu.game) ? t("library.stop_skipping", { skipped_version: contextMenu.game.skipped_version }) : t("library.skip_version", { latest_version: contextMenu.game.latest_version }) }}</button>
            <button
              v-if="hasAvailableUpdate(contextMenu.game)"
              @click="runContextAction('mark-updated')"
              :disabled="markingUpdatedIds.has(contextMenu.game.id)"
            >
              {{ t("library.mark_as_updated", { latest_version: contextMenu.game.latest_version }) }}
            </button>
            <div role="separator" class="context-sep" />
            <label
              class="context-status flex items-center justify-between gap-2"
              ><span class="whitespace-nowrap">{{ t("library.set_status") }}</span>
              <select
                :value="
                  normalizePlayStatus(
                    contextMenu.game.play_status,
                    contextMenu.game.status,
                  )
                "
                @change="
                  runContextAction(
                    'status',
                    ($event.target as HTMLSelectElement).value,
                  )
                "
                class="context-status-select min-w-0 max-w-36"
              >
                <option
                  v-for="status in allStatuses"
                  :key="status.value"
                  :value="status.value"
                >
                  {{ status.label }}
                </option>
              </select>
            </label>
            <label
              class="context-status flex items-center justify-between gap-2"
              ><span class="whitespace-nowrap">{{ t("library.ownership") }}</span>
              <select
                :value="gameOwnership(contextMenu.game)"
                @change="
                  runContextAction(
                    'ownership',
                    ($event.target as HTMLSelectElement).value,
                  )
                "
                class="context-status-select min-w-0 max-w-36"
              >
                <option
                  v-for="option in ownershipOptions"
                  :key="option.value"
                  :value="option.value"
                >
                  {{ option.label }}
                </option>
              </select>
            </label>
            <button @click="contextMenuView = 'collections'">
              {{ t("library.collections") }}
            </button>
            <button @click="runContextAction('favorite')">
              {{ contextMenu.game.is_favorite ? t("library.unfavorite") : t("library.favorite") }}
            </button>
            <div role="separator" class="context-sep" />
            <template v-if="isInstalled(contextMenu.game)">
              <button type="button" @click="runContextAction('move')">{{ t("library.move") }}</button>
              <button type="button" class="context-item-danger" @click="runContextAction('uninstall')">{{ t("library.uninstall") }}</button>
            </template>
            <button
              type="button"
              class="context-item-danger"
              aria-describedby="context-remove-hint"
              @click="runContextAction('remove')"
            >
              <span class="context-item-label">{{ t("library.remove_from_library") }}</span>
              <span id="context-remove-hint" class="context-item-note" aria-hidden="true">{{ t("library.files_stay_on_disk") }}</span>
            </button>
          </template>
          <template v-else>
            <button
              class="flex items-center gap-2"
              @click="contextMenuView = 'actions'"
            >
              <IconArrowLeft class="w-3.5 h-3.5" />
              {{ t("common.button.back") }}
            </button>
            <div class="max-h-64 overflow-y-auto">
              <p
                v-if="!userCollections.length"
                class="px-2 py-1.5 text-xs"
                style="color: var(--text-muted)"
              >
                {{ t("library.no_collections_yet") }}
              </p>
              <label
                v-for="name in userCollections"
                :key="name"
                class="context-collection-item flex items-center gap-2 px-2 py-1.5 text-xs cursor-pointer rounded-sm ui-hover-surface"
                :style="
                  gameInCollection(contextMenu.game, name)
                    ? 'color: var(--text-primary)'
                    : 'color: var(--text-secondary)'
                "
              >
                <input
                  type="checkbox"
                  :checked="gameInCollection(contextMenu.game, name)"
                  @change="toggleGameCollection(contextMenu.game, name)"
                  class="rounded-sm"
                />
                <span class="truncate">{{ name }}</span>
              </label>
            </div>
            <form
              class="flex gap-1 px-1 pt-1"
              @submit.prevent="
                contextCreateForGame(contextMenu.game)
              "
            >
              <input
                v-model="contextNewCollectionName"
                type="text"
                :aria-label="t('library.new_collection_name')"
                :placeholder="t('library.new_collection')"
                class="library-search-input min-w-0 flex-1 rounded-sm px-1.5 py-1 text-xs"
              />
              <button
                type="submit"
                class="context-collection-add rounded-sm px-2 py-1 text-xs font-semibold border"
                style="color: var(--text-secondary); border-color: var(--border)"
              >
                {{ t("common.button.add") }}
              </button>
            </form>
            <p
              v-if="contextNewCollectionError"
              role="alert"
              class="px-2 py-1 text-xs"
              style="color: var(--danger-text)"
            >
              {{ contextNewCollectionError }}
            </p>
          </template>
        </div>

        <!-- Create collection menu -->
        <div
          v-if="createCollectionMenu"
          ref="createCollectionMenuElement"
          role="menu"
          :aria-label="t('library.create_collection')"
          class="game-context-menu"
          :style="{
            left: `${toCssPx(createCollectionMenu.x)}px`,
            top: `${toCssPx(createCollectionMenu.y)}px`,
          }"
          @click.stop
          @contextmenu.prevent
          @keydown="handleFloatingMenuKeyboard($event, createCollectionMenuElement, closeCreateCollectionMenu)"
        >
          <button role="menuitem" @click="startInlineCollectionCreate('manual')">
            {{ t("library.new_collection") }}
          </button>
          <button
            v-if="!smartEdit && activeFilterCount > 0 && activeCollectionKind !== 'smart'"
            role="menuitem"
            @click="startInlineCollectionCreate('smart')"
          >
            {{ t("library.new_smart_collection_from_current") }}
          </button>
          <div class="context-sep" role="separator"></div>
          <button role="menuitem" @click="openManageCollections">
            {{ t("library.manage_collections") }}
          </button>
        </div>

        <!-- Collection tab menu -->
        <div
          v-if="collectionTabMenu"
          ref="collectionTabMenuElement"
          role="menu"
          :aria-label="
            collectionTabMenu.kind === 'smart'
              ? t('library.actions_for_smart_collection', { collection_tab_menu: collectionTabMenu.name })
              : t('library.actions_for_collection', { collection_tab_menu: collectionTabMenu.name })
          "
          class="game-context-menu"
          :style="{
            left: `${toCssPx(collectionTabMenu.x)}px`,
            top: `${toCssPx(collectionTabMenu.y)}px`,
          }"
          @click.stop
          @contextmenu.prevent
          @keydown="handleFloatingMenuKeyboard($event, collectionTabMenuElement, closeCollectionTabMenu)"
        >
          <p class="truncate px-2 py-1 text-xs font-bold" :title="collectionTabMenu.name">
            {{ collectionTabMenu.name }}
          </p>
          <button
            v-if="collectionTabMenu.kind === 'smart'"
            role="menuitem"
            @click="startSmartCollectionEdit(collectionTabMenu.name)"
          >
            {{ t("library.edit_rules") }}
          </button>
          <button
            role="menuitem"
            @click="startCollectionRename(collectionTabMenu.name, collectionTabMenu.kind)"
          >
            {{ t("common.button.rename") }}
          </button>
          <button
            role="menuitem"
            class="context-item-danger-row"
            @click="deleteCollectionFromTab(collectionTabMenu.name, collectionTabMenu.kind)"
          >
            {{ t("common.button.delete") }}
          </button>
        </div>
      </Teleport>

      <div v-if="selectedIds.size || gameMoves.moveStatus.value?.running" ref="bottomStack" class="library-bottom-stack">
      <MoveQueuePanel :status="gameMoves.moveStatus.value" @cancel="gameMoves.cancel" />
      <BulkActionBar
        v-if="selectedIds.size"
        ref="bulkBar"
        :games="selectedGames"
        :hidden-count="selectionSummary.hiddenCount"
        :visible-count="filteredGames.length"
        :statuses="allStatuses"
        :collections="userCollections"
        :tag-suggestions="bulkTagSuggestions"
        :series-suggestions="uniqueSeries"
        :running-ids="runningGameIds"
        :platform="bulkPlatform"
        :busy="bulkBusy"
        :checking="bulkChecking"
        :saves-busy="bulkSavesBusy"
        :eligible-checks="eligibleChecks.length"
        :can-stop-count="eligibleChecks.filter(game => !game.update_checks_off).length"
        :eligible-f95-refreshes="eligibleF95Refreshes.length"
        :eligible-updates="eligibleUpdates.length"
        :eligible-downloads="eligibleDownloads.size"
        :catalog-state="findLinksCatalogState"
        @select-all="selection.selectAll([...selectedIds, ...filteredGames.map(game => game.id)])"
        @done="clearSelection"
        @action="bulkAction"
        @wine="bulkWineOpen = true"
      />
      </div>
      <BulkWineDialog v-model="bulkWineOpen" :games="selectedGames" :running-ids="runningGameIds" @apply="applyBulkWine" />
      <FindLinksReviewDialog
        v-model="findLinksReviewOpen"
        :entries="findLinksReviewEntries"
        @apply="applyFindLinksReview"
      />
      <UninstallDialog :target-id="uninstallVersion" v-model="uninstallOpen" :games="uninstallTargets" :hidden-ids="uninstallHiddenIds" @confirm="confirmUninstall" />
      <MoveGameDialog v-model="moveOpen" :games="moveTargets" :hidden-ids="moveHiddenIds" @started="moveStarted" />
      <WebMediaDialog
        ref="webMediaDialog"
        v-model="webMediaOpen"
        :game="webMediaGame"
        :media="webMediaInfo"
        :code="webMediaCode"
        @convert="webMediaConvert"
        @use-browser="webMediaUseBrowser"
        @play-anyway="webMediaPlayAnyway"
      />
      <ImportFolderModal ref="importModal" v-model="showImportModal" @copies-started="gameMoves.refresh" />
      <AddGameModal
        ref="addModal"
        v-model="showAddModal"
        :saving="addingGame"
        :error="addGameError"
        @save="handleAddGame"
        @open-game="openExistingFromAdd"
        @add-part="addPartFromAdd"
      />
      <FindLinksReviewDialog
        v-model="matchReviewOpen"
        :entries="matchReviewEntries"
        review-mode
        :title="t('library.suggested_matches')"
        :description="t('library.game_catalog_found_these_games')"
        :submit-label="t('library.link_selected')"
        :cancel-label="t('library.later')"
        @apply="applyMatchReview"
        @reject="rejectMatchSuggestion"
        @exclude="excludeFromMatchReview"
      />
      <OwnershipReviewDialog
        v-model="ownershipReviewOpen"
        :candidates="ownershipReviewCandidates"
        :submitting="ownershipReviewSubmitting"
        :error="ownershipReviewError"
        @apply="applyOwnershipReview"
        @dismiss="dismissOwnershipReview"
      />
      <RandomPickDialog
        v-model="randomPickOpen"
        :pool="randomPool"
        :running-ids="runningGameIds"
        @play="playRandomPick"
        @details="openDetail"
      />
      <GameDetailModal
        ref="detailModal"
        v-model="showDetailModal"
        :game="selectedGame"
        :initial-tab="detailInitialTab"
        :is-running="!!selectedGame && runningGameIds.has(selectedGame.id)"
        :backing-up-saves="!!selectedGame && backingUpGameIds.has(selectedGame.id)"
        :update-check-state="shownModalUpdateState"
        :toggle-update-checks="toggleUpdateChecks"
        :moving="!!selectedGame && !!gameMoves.moveStateFor(selectedGame.id).state"
        :copying="!!selectedGame && gameMoves.moveStateFor(selectedGame.id).copy"
        @remove="scheduleRemoval([$event])"
        @uninstall="(game, id) => openUninstall([game], undefined, id)"
        @move="openMove([$event])"
        @launch="launchGameFast"
        @stop="stopGame"
        @check-updates="handleModalUpdateCheck"
        @targets-changed="handleLaunchTargetsChanged"
        @open-game="openSeriesGame"
        @filter="followFilterLink"
      />
    </div>
    <TagColorPicker v-if="tagColorPicker" :key="tagColorPicker.tag" :tag="tagColorPicker.tag" :anchor="tagColorPicker.anchor" @close="tagColorPicker = null" />
    <ContextMenu
      v-if="seriesMenu"
      :key="seriesMenu.name"
      :title="t('library.series', { series_menu: seriesMenu.name })"
      :items="seriesMenuItems"
      :x="seriesMenu.x"
      :y="seriesMenu.y"
      :trigger="seriesMenu.trigger"
      @select="chooseSeriesMenuItem"
      @close="seriesMenu = null"
    />
  </div>
</template>

<style scoped>
.library-scroller {
  --scroller-pad-top: 1.25rem;
  --scroller-pad-x: 1.25rem;
  padding: 0 var(--scroller-pad-x) 1.25rem;
}
.library-header-context {
  container-type: inline-size;
  padding-top: var(--scroller-pad-top);
}
.library-scroller.is-tv-mode {
  --scroller-pad-top: 0.75rem;
  --scroller-pad-x: 1rem;
}
.library-scroller.is-tv-mode .library-header {
  margin-bottom: 0.5rem;
}
.library-scroller.is-tv-mode .library-header-row h2 {
  font-size: 1.5rem;
  line-height: 1.75rem;
}
.library-scroller.is-tv-mode .library-header-row .ui-page-heading-icon {
  width: 1.375rem;
  height: 1.375rem;
}
.library-scroller.is-tv-mode .library-tabs-row {
  margin-bottom: 0.5rem;
}
.library-sticky-anchor {
  position: sticky;
  top: 0;
  z-index: 35;
  height: 0;
  overflow: visible;
  pointer-events: none;
  margin-inline: calc(-1 * var(--scroller-pad-x));
}
.library-sticky-bar {
  pointer-events: auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  min-height: 2.375rem;
  padding: 0.4375rem var(--scroller-pad-x);
  background: var(--bg-surface);
  border-bottom: 1px solid var(--border);
  box-shadow: var(--shadow-card);
  color: var(--text-primary);
}
.library-sticky-left {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  min-width: 0;
}
.library-sticky-tab {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 0.875rem;
  font-weight: 600;
  line-height: 1.25rem;
  color: var(--text-primary);
}
.library-sticky-filter-badge {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  flex-shrink: 0;
  padding: 0.15rem 0.5rem;
  border-radius: var(--radius-full);
  border: 1px solid var(--border-hover);
  background: var(--bg-raised);
  color: var(--text-primary);
  font-size: 0.75rem;
  font-weight: 600;
  line-height: 1.15;
  font-variant-numeric: tabular-nums;
}
.library-sticky-filter-icon {
  color: var(--text-secondary);
}
.library-sticky-count {
  flex-shrink: 0;
  font-size: 0.75rem;
  font-weight: 500;
  line-height: 1rem;
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
/* The move panel sits above the bulk bar; both stay after the last row, so neither covers it. */
.library-bottom-stack { position: sticky; bottom: 0; z-index: 40; display: flex; flex-direction: column; gap: 0.5rem; }
.library-skeletons--list { grid-template-columns: 1fr; gap: 0.5rem; }
.library-skeleton { background: var(--bg-surface); border: 1px solid var(--border); animation: skeleton-pulse 1.5s ease-in-out infinite alternate; }
/* The shape of a grid card: the cover, the title, the developer line and one line of facts. */
.library-skeleton--grid { background: none; border: 0; }
.library-toolbar-skeleton { height: 2.375rem; border-radius: var(--radius-lg); background: var(--bg-surface); }
.library-skeleton-cover { aspect-ratio: 16/9; border-radius: var(--radius-xl); background: var(--bg-surface); box-shadow: 0 0 0 1px var(--border); }
.library-skeleton-line { width: 70%; border-radius: var(--radius-sm); background: var(--bg-surface); background-clip: content-box; padding-block: 0.125rem; box-sizing: border-box; height: 1.5rem; }
.library-skeleton-line--byline { width: 50%; height: 1.25rem; margin-bottom: 0.125rem; }
.library-skeleton-line--facts { width: 60%; height: 1rem; }
.library-skeleton--compact { aspect-ratio: 16/9; }
.library-skeleton--banner { aspect-ratio: 2/1; }
.library-skeleton--list { height: 48px; }
@keyframes skeleton-pulse { to { opacity: 0.5; } }
:global(.motion-off .library-skeleton) { animation: none; }
@media (prefers-reduced-motion: reduce) { .library-skeleton { animation: none; } }


/* The text under a cover has no box, so the rows stand further apart than the columns. */
.library-cards--grid {
  row-gap: 1.5rem;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, calc(220px * var(--card-scale, 1))), 1fr));
}
.library-cards--compact {
  grid-template-columns: repeat(auto-fill, minmax(min(100%, calc(180px * var(--card-scale, 1))), 1fr));
}
.library-cards--banner {
  grid-template-columns: repeat(auto-fill, minmax(min(100%, calc(420px * var(--card-scale, 1))), 1fr));
}
.collection-count {
  background: var(--brand);
  color: var(--on-brand);
  border-radius: var(--radius-sm);
  padding: 0.15rem 0.35rem;
  font-size: 0.75rem;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.collections-tab-strip {
  scrollbar-width: thin;
  /* Keeps 2px focus rings + 2px offset unclipped by the horizontal scroll box. */
  padding: 4px 2px;
  margin: -4px -2px;
}
.collection-tab {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.4rem;
  min-width: 2.25rem;
  min-height: 2.25rem;
  padding: 0.35rem 0.75rem;
  border: 1px solid transparent;
  border-radius: var(--radius-lg);
  font-size: 0.875rem;
  font-weight: 500;
  white-space: nowrap;
  transition: background-color 0.15s ease, color 0.15s ease;
}
.collection-tab:not(.collection-tab-add) {
  border-color: var(--border);
  background: var(--bg-surface);
  color: var(--text-secondary);
}
.collection-tab[aria-selected="true"] {
  border-color: var(--selected-border);
  background: var(--selected-bg);
  color: var(--selected-text);
}
.collection-tab:not([aria-selected="true"]):hover {
  background: var(--bg-overlay);
  color: var(--text-primary);
}
.collection-tab:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.collection-tab-group {
  display: inline-flex;
  align-items: stretch;
  flex-shrink: 0;
}
.collection-tab-group--active .collection-tab {
  border-top-right-radius: 0;
  border-bottom-right-radius: 0;
}
.collection-tab-more {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 2.25rem;
  min-height: 2.25rem;
  margin-left: -1px;
  padding: 0.35rem;
  border: 1px solid var(--selected-border);
  border-radius: 0 var(--radius-lg) var(--radius-lg) 0;
  background: var(--selected-bg);
  color: var(--selected-text);
  transition: background-color 0.15s ease, color 0.15s ease;
}
.collection-tab-more:hover {
  background: var(--bg-overlay);
}
.collection-tab-more:focus-visible {
  position: relative;
  z-index: 1;
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.collection-tab-add {
  min-width: 2.25rem;
  padding: 0.35rem;
  color: var(--text-muted);
}
.collection-tab-divider {
  width: 1px;
  height: 1.25rem;
  margin: 0 0.15rem;
  background: var(--border);
}
.collection-smart-mark {
  color: var(--brand);
}
.smart-edit-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem 1rem;
  padding: 0.6rem 0.85rem;
  border-radius: var(--radius-xl);
  border: 1px solid color-mix(in srgb, var(--brand) 42%, var(--border));
  background: color-mix(in srgb, var(--brand) 8%, var(--bg-surface));
  box-shadow: var(--shadow-card);
  color: var(--text-primary);
}
.smart-edit-bar-title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
  min-width: 0;
}
.smart-edit-empty-note {
  color: var(--text-secondary);
}
.smart-edit-bar-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.4rem;
}
.smart-edit-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 2.25rem;
  padding: 0.35rem 0.75rem;
  border-radius: var(--radius-lg);
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 0.8125rem;
  font-weight: 600;
  transition: background-color 0.15s ease, color 0.15s ease;
}
.smart-edit-btn:hover:not(:disabled) {
  background: var(--bg-overlay);
}
.smart-edit-btn:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
/* Disabled: flat, muted text and a dashed edge (DESIGN.md), never faded. */
.smart-edit-btn:disabled,
.smart-edit-btn--primary:disabled {
  background: var(--bg-raised);
  color: var(--text-muted);
  border-color: transparent;
  outline: 1px dashed var(--border-hover);
  outline-offset: -1px;
  filter: none;
  cursor: not-allowed;
}
.smart-edit-btn--primary {
  border-color: transparent;
  background: var(--brand);
  color: var(--on-brand);
}
.smart-edit-btn--primary:hover:not(:disabled) {
  background: var(--brand);
  filter: brightness(1.08);
}
.collection-tab .collection-count {
  background: var(--bg-overlay);
  color: var(--text-secondary);
}
.collection-tab[aria-selected="true"] .collection-count {
  background: var(--brand);
  color: var(--on-brand);
}
/* The cards move with the render window; scroll anchoring would fight it. */
.library-window {
  overflow-anchor: none;
}
.library-version-tip {
  position: fixed;
  z-index: 41;
  pointer-events: none;
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 0.25rem 0.75rem;
  max-width: min(26rem, var(--app-vw) - 1rem);
  padding: 0.625rem 0.75rem;
  border-radius: var(--radius-lg);
  background: var(--bg-overlay);
  box-shadow: var(--shadow-modal);
  color: var(--text-secondary);
  font-size: 0.75rem;
}
.library-version-tip bdi {
  color: var(--text-primary);
  font-family: var(--font-data);
  overflow-wrap: anywhere;
}
.library-table-spacer td {
  padding: 0;
  border: 0;
}
/* Relative: the absolute sr-only text in the rows must anchor to this scroll
   area, or it stretches the outer library scroller past the list. */
.library-table-wrap {
  position: relative;
  overflow: auto;
  /* Let the outer scroller take over before the list shrinks below its
     header and two stacked rows. Keep the list as the virtual viewport. */
  min-height: 14rem;
  container-type: inline-size;
  border: 1px solid var(--border);
  border-radius: var(--radius-xl);
  background: var(--bg-surface);
  box-shadow: var(--shadow-card);
}
/* A shared grid keeps the header and virtual rows aligned. Content never
   sizes a column, even as rows with very different version lengths swap in. */
.library-table,
.library-table thead,
.library-table tbody {
  display: block;
}
.library-table {
  width: 100%;
  color: var(--text-secondary);
  background: var(--bg-surface);
  font-size: 0.8125rem;
}
.library-table thead tr,
.library-table :deep(.game-row) {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 18rem 10rem 7rem 6rem 6rem 7rem 6.25rem;
  align-items: center;
}
.library-table th {
  min-width: 0;
  padding: 0.25rem 0.5rem;
  text-align: left;
  white-space: nowrap;
  color: var(--text-muted);
  font-size: 0.75rem;
  font-weight: 600;
}
.library-table thead {
  border-bottom: 1px solid var(--border);
}
.library-table th:first-child {
  padding-left: 0.75rem;
}
@container (max-width: 73rem) {
  .library-table thead tr, .library-table :deep(.game-row) {
    grid-template-columns: minmax(0, 1fr) 18rem 10rem 7rem 6rem 7rem 6.25rem;
  }
  .library-table :deep(.col-engine) { display: none; }
}
@container (max-width: 66rem) {
  .library-table thead tr, .library-table :deep(.game-row) {
    grid-template-columns: minmax(0, 1fr) 18rem 10rem 5.5rem 6.25rem 6.25rem;
  }
  .library-table :deep(.col-state) { display: none; }
}
@container (max-width: 56rem) {
  .library-table thead tr, .library-table :deep(.game-row) {
    grid-template-columns: minmax(0, 1fr) 18rem 10rem 6rem 6.25rem;
  }
  .library-table :deep(.col-last-played) { display: none; }
}
@container (max-width: 52rem) {
  .library-table thead tr, .library-table :deep(.game-row) {
    grid-template-columns: minmax(0, 1fr) 18rem 10rem 6.25rem;
  }
  .library-table :deep(.col-playtime) { display: none; }
}
@container (max-width: 46rem) {
  .library-table thead tr, .library-table :deep(.game-row) {
    grid-template-columns: minmax(0, 1fr) 14rem 6.25rem;
  }
  .library-table th.col-status { display: none; }
}
@container (max-width: 34rem) {
  .library-table thead tr {
    display: flex;
  }
  .library-table :deep(.game-row) {
    grid-template-columns: minmax(0, 1fr) 6.25rem;
  }
}
.library-table button:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 3px;
}
.library-table th button {
  min-height: 2.25rem;
}
.library-th-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  color: inherit;
  transition: color var(--motion-fast) ease;
}
.library-th-btn:hover,
.library-th-btn.is-sorted {
  color: var(--text-primary);
}
.library-th-sort-icon {
  width: 0.875rem;
  height: 0.875rem;
  flex-shrink: 0;
  color: var(--brand);
}
/* The menu frame, items, separators and disabled look are shared with the
   Discover card menu (ContextMenu.vue): see .game-context-menu in style.css. */
.game-context-menu > button.context-item-danger {
  flex-direction: column;
  align-items: flex-start;
  justify-content: center;
  gap: 0.1rem;
  color: var(--danger-text);
}
.game-context-menu > button.context-item-danger:hover,
.game-context-menu > button.context-item-danger-row:hover {
  background: var(--danger-bg);
}
.game-context-menu > button.context-item-danger-row {
  color: var(--danger-text);
}
.context-item-label {
  font-weight: 500;
}
.context-item-note {
  color: var(--text-muted);
  font-size: 0.75rem;
  font-weight: 400;
  line-height: 1.3;
}
.game-context-menu .context-status {
  min-height: 2.25rem;
  padding: 0.2rem 0.5rem;
  font-size: 0.8125rem;
}
.game-context-menu .context-status-select {
  min-height: 2.25rem;
  padding: 0.25rem 0.4rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-inset);
  color: var(--text-primary);
  font-size: 0.75rem;
  cursor: pointer;
  transition: border-color var(--motion-fast) ease;
}
.game-context-menu .context-status-select:hover {
  border-color: var(--border-hover);
}
.context-collection-item,
.context-collection-add {
  min-height: 2.25rem;
}

.filters-pane {
  background: var(--bg-surface);
  border-right: 1px solid var(--border);
}

.filters-pane-collapsed {
  border-right: 0 solid transparent;
}

/* Narrow windows: the pane slides in over the games from the left edge. */
.filters-backdrop {
  position: fixed;
  inset: 0;
  z-index: 45;
  background: var(--overlay-scrim);
}
.filters-drawer {
  position: fixed;
  top: 0;
  left: 0;
  z-index: 46;
  width: min(20rem, calc(var(--app-vw) - 3rem));
  height: var(--app-vh);
  box-shadow: var(--shadow-modal);
  transform: translateX(-100%);
  visibility: hidden;
  transition: transform var(--motion-slow) cubic-bezier(0.16, 1, 0.3, 1), visibility 0s linear var(--motion-slow);
}
.filters-drawer--open {
  transform: none;
  visibility: visible;
  transition: transform var(--motion-slow) cubic-bezier(0.16, 1, 0.3, 1), visibility 0s;
}
@media (prefers-reduced-motion: reduce) {
  .filters-drawer,
  .filters-drawer--open {
    transition: none;
  }
}
.filters-drawer-head {
  position: sticky;
  top: 0;
  z-index: 1;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  padding: 0.75rem 0.75rem 0.5rem 1rem;
  background: var(--bg-surface);
  border-bottom: 1px solid var(--border);
}
.filters-drawer-title {
  color: var(--text-primary);
  font-size: 1rem;
  font-weight: var(--dialog-title-weight);
  letter-spacing: var(--dialog-title-tracking);
}
.filters-drawer-close {
  display: grid;
  place-items: center;
  width: 2.5rem;
  height: 2.5rem;
  border-radius: var(--radius-lg);
  color: var(--text-secondary);
}

/* Filters pane OR-group switcher (only shown with 2 or more groups). */
.filters-group-bar {
  position: sticky;
  top: 0;
  z-index: 1;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: nowrap;
  gap: 0.375rem;
  padding: 0.5rem 0.75rem 0.5rem 1rem;
  background: var(--bg-surface);
  border-bottom: 1px solid var(--border);
}
.filters-drawer .filters-group-bar {
  position: static;
}
.filters-group-tabs {
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 0.25rem;
  min-width: 0;
}
.filters-group-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.2rem;
  flex: 0 0 auto;
  min-width: 2.125rem;
  height: 2rem;
  padding: 0 0.45rem;
  border: 1px solid var(--border-control);
  border-radius: var(--radius-md);
  background: var(--bg-raised);
  color: var(--text-secondary);
  font-size: 0.75rem;
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
}
.filters-group-btn:hover {
  border-color: var(--border-hover);
  color: var(--text-primary);
}
.filters-group-btn--selected,
.filters-group-btn--selected:hover {
  border-color: var(--selected-border);
  background: var(--selected-bg);
  color: var(--selected-text);
  font-weight: 700;
}
.filters-group-btn:focus-visible,
.filters-group-delete:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.filters-group-delete {
  display: grid;
  place-items: center;
  flex-shrink: 0;
  width: 2rem;
  height: 2rem;
  border-radius: var(--radius-md);
  color: var(--text-secondary);
}
.filters-group-delete:hover {
  color: var(--danger-text);
}

/* Segmented "All of | Any of" match control in Tags and Sources headers. */
.filter-match-switch {
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
  padding: 2px;
  border: 1px solid var(--border-control);
  border-radius: var(--radius-md);
  background: var(--bg-raised);
}
.filter-match-option {
  padding: 0.15rem 0.375rem;
  border-radius: var(--radius-sm);
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-secondary);
  font-size: 0.75rem;
  font-weight: 600;
  line-height: 1.2;
  white-space: nowrap;
}
.filter-match-option:hover {
  color: var(--text-primary);
}
.filter-match-option--active,
.filter-match-option--active:hover {
  border-color: var(--selected-border);
  background: var(--selected-bg);
  color: var(--selected-text);
}
.filter-match-option:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 1px;
}

/* The shared field look (.settings-input): raised fill, a control edge of
   3:1 or more, and a 1px accent ring on focus with no glow. */
.library-search-input {
  background: var(--bg-raised);
  border: 1px solid var(--border-control);
  color: var(--text-primary);
  transition: border-color 0.15s ease, box-shadow 0.15s ease, background-color 0.15s ease, color 0.15s ease;
}
.library-search-input:focus {
  outline: none;
  border-color: var(--brand);
  box-shadow: 0 0 0 1px var(--brand);
}
/* The browser default placeholder is too faint (3.3:1 on white); the
   placeholder token keeps 4.5:1 or more on the raised fill in both themes. */
.library-search-input::placeholder {
  color: var(--text-placeholder);
  opacity: 1;
}
.library-load-cause {
  max-width: 60ch;
  color: var(--text-primary);
  overflow-wrap: anywhere;
}

/* First run: one primary action, then the other ways in as a quiet list. */
.library-first-run {
  width: 100%;
  max-width: 30rem;
  margin-inline: auto;
}
.library-first-run-lead {
  max-width: 44ch;
  text-wrap: balance;
}
.library-first-run-primary {
  display: inline-flex;
  align-items: center;
  gap: 0.5rem;
  margin-top: 0.5rem;
  padding: 0.625rem 1.125rem;
  border-radius: var(--radius-chip);
  border: 1px solid var(--brand);
  background: var(--brand);
  color: var(--on-brand);
  font-size: 1rem;
  font-weight: 600;
  box-shadow: var(--shadow-brand);
  transition: background-color var(--motion-fast) ease-out, transform var(--motion-fast) ease-out;
}
.library-first-run-primary:hover {
  background: color-mix(in srgb, var(--brand) 90%, var(--text-primary));
}
.library-first-run-primary:active { transform: scale(0.97); }
.library-first-run-list {
  width: 100%;
  margin-top: 1rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-xl);
  background: var(--bg-surface);
  overflow: hidden;
  text-align: left;
}
.library-first-run-list li + li { border-top: 1px solid var(--border); }
.library-first-run-list--optional { margin-top: 0.375rem; }
.library-first-run-group {
  width: 100%;
  margin-top: 1rem;
  font-size: 0.75rem;
  font-weight: 600;
  color: var(--text-secondary);
  text-align: left;
}
.library-first-run-option {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  width: 100%;
  padding: 0.75rem 1rem;
  color: var(--text-primary);
  text-align: left;
  transition: background-color var(--motion-fast) ease-out;
}
.library-first-run-option:hover { background: var(--bg-raised); }
.library-first-run-option:focus-visible { outline-offset: -2px; }
.library-first-run-option-icon {
  width: 1.25rem;
  height: 1.25rem;
  flex-shrink: 0;
  color: var(--text-secondary);
}
.library-first-run-option-text {
  display: flex;
  flex-direction: column;
  gap: 0.125rem;
  min-width: 0;
  flex: 1;
}
.library-first-run-option-label {
  font-size: 0.875rem;
  font-weight: 600;
}
.library-first-run-option-detail {
  font-size: 0.8125rem;
  color: var(--text-secondary);
}
.library-first-run-option-chevron {
  width: 1rem;
  height: 1rem;
  flex-shrink: 0;
  color: var(--text-muted);
  transition: transform var(--motion-fast) ease-out, color var(--motion-fast) ease-out;
}
.library-first-run-option:hover .library-first-run-option-chevron {
  color: var(--text-primary);
  transform: translateX(2px);
}
.library-first-run-help {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  min-height: 2.25rem;
  margin-top: 0.5rem;
  padding: 0.25rem 0.5rem;
  border-radius: var(--radius-md);
  font-size: 0.875rem;
  color: var(--text-secondary);
  text-decoration: underline;
  text-decoration-color: var(--border-hover);
  text-underline-offset: 3px;
}
.library-first-run-help:hover {
  color: var(--text-primary);
  text-decoration-color: currentColor;
}
.library-first-run-help-icon { width: 0.875rem; height: 0.875rem; }

/* No results: the cause, then only the ways out that apply. */
.library-no-results-text {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.375rem;
  max-width: 52ch;
}
.library-no-results-text .empty-state-title {
  overflow-wrap: anywhere;
  text-wrap: balance;
}
.library-no-results-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 0.5rem;
  margin-top: 0.25rem;
}
.library-no-results-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  min-height: 2.25rem;
  padding: 0.375rem 0.75rem;
  background: var(--bg-surface);
  border: 1px solid var(--border-hover);
  border-radius: var(--radius-lg);
  color: var(--text-primary);
  font-size: 0.875rem;
  font-weight: 500;
}
.library-no-results-btn:hover {
  background: var(--bg-raised);
  border-color: var(--text-muted);
}
.library-no-results-btn:active {
  background: var(--bg-overlay);
  transform: scale(0.97);
}
@media (prefers-reduced-motion: reduce) {
  .library-first-run-primary:active,
  .library-no-results-btn:active {
    transform: none;
  }
}
.motion-off .library-first-run-primary:active,
.motion-off .library-no-results-btn:active {
  transform: none;
}

/* Active-filter chips. An excluded value keeps the pill's ban icon and red
   tone, so the row reads the same way as the pane. */
.filter-chip {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  min-height: 2.25rem;
  border: 1px solid var(--border);
  background: var(--bg-raised);
  color: var(--text-primary);
}
.filter-preset-btn {
  min-height: 2.25rem;
  border: 1px solid transparent;
  border-radius: var(--radius-lg);
  color: var(--text-secondary);
}
.filter-preset-btn:hover {
  background: var(--bg-raised);
  border-color: var(--border);
  color: var(--text-primary);
}
.filter-preset-btn:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.filter-or-btn {
  min-height: 2.25rem;
  border: 1px dashed var(--border-control);
  border-radius: var(--radius-lg);
  background: var(--bg-surface);
  color: var(--text-primary);
}
.filter-or-btn:hover {
  background: var(--bg-raised);
  border-color: var(--brand);
}
.filter-or-btn:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.filter-group-or {
  color: var(--text-secondary);
  font-size: 0.75rem;
  font-weight: 700;
  text-transform: lowercase;
  padding-inline: 0.125rem;
}
.filter-group-unit {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.375rem;
  max-width: 100%;
  padding: 0.25rem 0.375rem;
  border: 1px dashed var(--border-control);
  border-radius: var(--radius-chip);
  background: var(--bg-surface);
  cursor: pointer;
}
.filter-group-unit--selected {
  border: 2px solid var(--brand);
  background: var(--bg-raised);
}
.filter-group-unit-tag {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.15rem;
  min-width: 1.5rem;
  min-height: 1.75rem;
  padding: 0 0.35rem;
  border: 1px solid var(--border-control);
  border-radius: var(--radius-md);
  background: var(--bg-raised);
  color: var(--text-secondary);
  font-size: 0.75rem;
  font-weight: 700;
}
.filter-group-unit-tag--selected {
  border-color: var(--selected-border);
  background: var(--selected-bg);
  color: var(--selected-text);
}
.filter-group-unit-tag:focus-visible,
.filter-group-empty-btn:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.filter-group-empty-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  min-height: 2rem;
  padding: 0.2rem 0.5rem;
  border-radius: var(--radius-md);
  color: var(--text-primary);
  font-size: 0.75rem;
  font-weight: 600;
}
.filter-chip:hover {
  border-color: var(--border-hover);
  background: var(--bg-overlay);
}
.filter-chip--excluded,
.filter-chip--excluded:hover {
  border-color: var(--danger-text);
  background: var(--danger-bg);
  color: var(--danger-text);
}
.filter-chip:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.filter-chip--locked {
  min-height: 1.75rem;
  padding: 0.2rem 0.625rem;
  border-style: dashed;
  background: var(--bg-surface);
  color: var(--text-secondary);
  cursor: default;
}
.filter-chip--locked:hover {
  border-color: var(--border);
  background: var(--bg-surface);
}
.filter-chip--locked.filter-chip--excluded,
.filter-chip--locked.filter-chip--excluded:hover {
  border-color: var(--danger-text);
  background: var(--danger-bg);
  color: var(--danger-text);
}
.smart-rules-lead {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  color: var(--text-secondary);
  font-size: 0.75rem;
  font-weight: 600;
}
.smart-rules-edit-btn {
  min-height: 2.25rem;
  padding: 0.375rem 0.75rem;
  border: 1px solid var(--border-hover);
  border-radius: var(--radius-lg);
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 0.75rem;
  font-weight: 600;
}
.smart-rules-edit-btn:hover {
  background: var(--bg-overlay);
}
.smart-rules-edit-btn:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.filters-smart-banner {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  padding: 0.625rem 0.75rem;
  border: 1px dashed var(--border-hover);
  border-radius: var(--radius-lg);
  background: var(--bg-raised);
  color: var(--text-secondary);
  font-size: 0.75rem;
  line-height: 1.35;
}
.filters-smart-banner strong {
  color: var(--text-primary);
}
.filters-smart-banner-text {
  display: flex;
  align-items: flex-start;
  gap: 0.4rem;
}
.quick-filter-locked {
  border: 1px dashed var(--border-hover);
  cursor: default;
}
.filter-section-note {
  color: var(--text-muted);
  font-size: 0.75rem;
  line-height: 1.35;
}
.rating-excluded-note {
  color: var(--text-secondary);
  font-size: 0.75rem;
  line-height: 1.35;
}

/* Filter section heading: the toggle, the match rule and a Clear button. With long
   words the rule and the button go to a line of their own. */
.filter-section-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  align-items: center;
  gap: 0.375rem;
  min-height: 2.25rem;
}
.filter-section-toggle {
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  gap: 0.375rem;
  min-width: 0;
  min-height: 2.25rem;
  padding: 0.25rem 0.25rem;
  border-radius: var(--radius-md);
  color: var(--text-muted);
  font-size: 0.75rem;
  font-weight: 700;
  letter-spacing: 0.1em;
  text-align: left;
  text-transform: uppercase;
  transition: background-color 0.15s ease, color 0.15s ease;
}
.filter-section-toggle > span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.filter-section-toggle:focus-visible,
.filter-clear:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.filter-section-chevron {
  width: 0.875rem;
  height: 0.875rem;
  flex-shrink: 0;
  transition: transform 0.15s ease-out;
}
.filter-section-toggle[aria-expanded="false"] .filter-section-chevron {
  transform: rotate(-90deg);
}
.filter-rule {
  flex-shrink: 0;
  color: var(--text-muted);
  font-size: 0.75rem;
  white-space: nowrap;
  cursor: help;
}
.filter-clear {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  min-height: 2.25rem;
  padding: 0.125rem 0.25rem;
  border-radius: var(--radius-sm);
  color: var(--text-secondary);
  font-size: 0.75rem;
  font-weight: 500;
  transition: color 0.15s ease;
}
.filter-clear:hover {
  color: var(--danger-text);
}
.filter-clear--icon {
  display: grid;
  place-items: center;
  min-width: 2.25rem;
  min-height: 2.25rem;
  width: 2.25rem;
  height: 2.25rem;
  margin-right: -0.375rem;
  padding: 0;
}
.filter-clear--all {
  padding: 0.25rem 0.625rem;
  border-radius: var(--radius-lg);
}
.filter-clear--all:hover {
  background: var(--danger-bg);
  color: var(--danger-text);
}
.filter-subgroup-label {
  margin-bottom: 0.375rem;
  font-size: 0.75rem;
  color: var(--text-muted);
}
/* The row gap leaves room for a pill's exclude button on its top corner. */
.filter-pill-list {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem 0.375rem;
}
.filter-status-icon {
  color: var(--ui-status-text, currentColor);
}
/* Padding keeps the exclude button of the top and right pills inside the
   scroll area instead of clipping it or adding a sideways scroll bar. */
.filter-tag-list {
  overflow-x: hidden;
  padding: 0.5rem 0.5rem 0.25rem 0;
}
@media (prefers-reduced-motion: reduce) {
  .filter-section-chevron { transition: none; }
}

/* Heading row: the subtitle is hidden visually before the heading or "Add game" would wrap; screen readers keep it. */
.library-total {
  display: none;
}
.library-header-row {
  display: flex;
  align-items: center;
  gap: 1rem;
}
.library-subtitle {
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}
.library-add-menu {
  margin-left: auto;
}
/* Very narrow: a smaller heading and an icon-only "Add game" (its name stays). */
@container (max-width: 24rem) {
  .library-header-row h2 {
    font-size: 1.5rem;
  }
  .library-add-label {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    white-space: nowrap;
  }
}
@container (max-width: 44rem) {
  .library-total {
    display: inline;
  }
  .library-subtitle {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    white-space: nowrap;
    border: 0;
  }
}
.library-add-menu :deep(.menu-button-trigger) {
  font-size: 0.875rem;
  font-weight: 600;
}

/* One toolbar row. In a narrow column the search field takes its own row, and
   in a very narrow one the buttons drop their text (their names stay). */
.library-toolbar {
  container-type: inline-size;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem 0.75rem;
}
.library-toolbar-search {
  flex: 1 1 14rem;
  min-width: 0;
}
#library-search-hint {
  color: var(--text-secondary);
  visibility: hidden;
}
.library-toolbar-search:focus-within + #library-search-hint {
  visibility: visible;
}
.library-toolbar-controls {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  min-width: 0;
  margin-left: auto;
}
.library-toolbar-btn {
  position: relative;
  min-height: 2.375rem;
  padding: 0.375rem 0.75rem;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  color: var(--text-primary);
  font-size: 0.875rem;
  font-weight: 500;
  white-space: nowrap;
}
.library-toolbar-btn:hover {
  background: var(--bg-raised);
  border-color: var(--border-hover);
}
.library-toolbar-btn[aria-expanded="true"] {
  background: var(--bg-raised);
  border-color: var(--border-hover);
}
.library-toolbar-btn[aria-pressed="true"] {
  background: var(--selected-bg);
  border-color: var(--selected-border);
  color: var(--selected-text);
}
.library-toolbar-badge {
  font-variant-numeric: tabular-nums;
}
.library-result-count {
  color: var(--text-muted);
  font-variant-numeric: tabular-nums;
}
@container (max-width: 40rem) {
  .library-toolbar-search {
    flex-basis: 100%;
  }
  .library-toolbar-controls {
    flex: 1 1 auto;
    margin-left: 0;
  }
  .library-view-menu {
    margin-left: auto;
  }
}
@container (max-width: 34rem) {
  .library-toolbar-btn {
    padding-inline: 0.375rem;
  }
}
/* Reserve room for both counts, even in libraries with thousands of games. */
@container (26rem < width <= 31rem) {
  .library-toolbar-btn .ui-action-icon {
    display: none;
  }
}
@container (max-width: 26rem) {
  .library-toolbar-label {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    white-space: nowrap;
  }
}

.pinned-tags {
  background: var(--bg-raised);
  border: 1px solid var(--brand-deep);
}

@media (pointer: coarse) {
  .quick-filter-btn,
  .collection-tab,
  .collection-tab-more,
  .smart-rules-edit-btn,
  .smart-edit-btn,
  .filter-section-head,
  .filter-section-toggle,
  .filter-clear,
  .filter-chip:not(.filter-chip--locked),
  .filter-preset-btn,
  .library-toolbar-btn,
  .library-search-input,
  .library-no-results-btn,
  .library-first-run-help,
  .library-table th button,
  .game-context-menu .context-status,
  .game-context-menu .context-status-select,
  .context-collection-item,
  .context-collection-add {
    min-height: 2.75rem;
  }
  .collection-tab,
  .collection-tab-more,
  .collection-tab-add,
  .filter-clear--icon,
  .library-toolbar-btn {
    min-width: 2.75rem;
  }
  .filter-clear--icon {
    width: 2.75rem;
    height: 2.75rem;
  }
}
</style>
