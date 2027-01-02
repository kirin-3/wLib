<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { useSitesOff } from "../../composables/useSitesOff";
import { ENGINE_OPTIONS, engineLabel, isRpgMakerEngine, type EngineOption } from "../../utils/engines";
import SettingsHelpLink from "../settings/SettingsHelpLink.vue";
import { confirmAction } from "../../utils/confirm";
import { addLeaveGuard } from "../../utils/leaveGuard";
import { refreshControllerHints, useControllerActions, type ControllerHandlers } from "../../utils/controllerActions";
import { focusCandidates } from "../../utils/spatialFocus";
import { startPoller, type Poller } from "../../utils/polling";
import { detailCoverFit, gameCoverSrc, gameCoverError } from "../../utils/gameCover";
import { readCoverText } from "../../utils/coverLink";
import { detailFacts, type DetailFact } from "../../utils/detailFacts";
import { dayText, dayTimeText } from "../../utils/dateText";
import { removedTagsMessage, restoreTag, type RemovedTag } from "../../utils/removedTags";
import ListingPreview from "../ListingPreview.vue";
import GameFieldSources from "../GameFieldSources.vue";
import GameTagSources from "../GameTagSources.vue";
import GameGallerySources from "../GameGallerySources.vue";
import GameTrackingSources from "../GameTrackingSources.vue";
import GameDownloadSources from "../GameDownloadSources.vue";
import GameMetadataLocks from "../GameMetadataLocks.vue";
import FieldLockMark from "../FieldLockMark.vue";
import GameCoverPicker from "../GameCoverPicker.vue";
import GameScreenshots from "../GameScreenshots.vue";
import CoverBackdrop, { type LoadedCover } from "../CoverBackdrop.vue";
import CoverPlaceholder from "../CoverPlaceholder.vue";
import { ref, shallowRef, useTemplateRef, watch, computed, nextTick, onMounted, onBeforeUnmount, type Component, type Ref } from "vue";
import { useEventListener } from "../../composables/useEventListener";
import { useRouter } from "vue-router";
import { sandboxSwitchState, networkSwitchState } from "../../utils/sandbox";
import { japaneseLocaleSwitchState, WINDOWS_TOOLS_ROUTE } from "../../utils/localeEmulator";
import { HTML_PLAYER_OPTIONS, isHtmlTarget, normalizeHtmlPlayer, resolveWebPlayer } from "../../utils/webPlayer";
import type { HtmlPlayerChoice } from "../../utils/webPlayer";
import type {
  GameSourceSummaryResponse,
  LocaleEmulatorStatus,
  MakeVersionDefaultResponse,
  SandboxStatus,
  SourceListingProvider,
} from "../../services/api";
import GameCompanionTools from "../GameCompanionTools.vue";
import TagColorPicker from "../TagColorPicker.vue";
import ContextMenu from "../ContextMenu.vue";
import { useFilterLinkMenu } from "../../composables/useFilterLinkMenu";
import { filterLinkHint, filterLinkName, type FilterLink, type FilterTarget } from "../../utils/filterLinks";
import { colorForTag, loadTagColors } from "../../utils/tagColors";
import { INSTANT_FIELDS, TEXT_FIELDS, closePromptMessage, isDetailField, isSaveShortcut, isTextField, unsavedFieldsMessage, type InstantField, type PendingField, type TextField, type UnsavedField } from "../../utils/gameDetailPending";
import FieldSaveFeedback from "../FieldSaveFeedback.vue";
import { headerSettleTop, isHeaderCompact, scrollTopForTabChange, tabRevealScrollLeft } from "../../utils/detailHeader";
import { tvModeActive } from "../../utils/tvMode";
import { useFieldAutosave, type FieldSaveState } from "../../composables/useFieldAutosave";
import { useSaveStatus, type SaveRetry } from "../../composables/useSaveStatus";
import {
  IconArrowBackUp,
  IconBookFilled,
  IconCheck,
  IconChevronDown,
  IconChevronUp,
  IconExternalLinkFilled,
  IconFileText,
  IconFileZip,
  IconFlameFilled,
  IconFolderOpenFilled,
  IconPackage,
  IconPaletteFilled,
  IconPlayerPlayFilled,
  IconPlayerStopFilled,
  IconDownload,
  IconRefresh,
  IconStarFilled,
  IconHeartFilled,
  IconHistory,
  IconDots,
  IconLoader2,
  IconX,
  IconDeviceGamepad2Filled,
} from "@tabler/icons-vue";
import { gamePage, openPageText, storeLabel, type GamePage } from "../../utils/storeLinks";
import { changelogTarget } from "../../utils/gameChangelog";
import ChangelogDialog from "../ChangelogDialog.vue";
import { downloadSites, latestSiteLabel, normalizeLcThreadUrl, showLcFields } from "../../utils/lewdcorner";
import { api, onWebviewReady, type BookmarkCandidate, type PersonalBookmark, type StoreLink } from "../../services/api";
import {
  addPersonalBookmark,
  bookmarkDisplayHost,
  bookmarkDisplayLabel,
  removePersonalBookmark,
  updatePersonalBookmark,
  validateBookmarkLabel,
  validateBookmarkUrl,
} from "../../utils/personalBookmarks";
import { notify, notifyError, notifyUndo } from "../../utils/toast";
import {
  applyBulkGameMatches,
  formatMigrateToast,
  type FindLinksCatalogState,
} from "../../utils/bulkActions";
import { visibleRejections } from "../../utils/matchReview";
import { folderNameFromExePath, selectedLinkFields } from "../../utils/gameMatch";
import FindLinksReviewDialog, {
  type FindLinksReviewEntry,
  type FindLinksReviewSelection,
} from "../FindLinksReviewDialog.vue";
import GameSeriesFields from "../library/GameSeriesFields.vue";
import GameLaunchCommands from "../library/GameLaunchCommands.vue";
import GameRunnerOptions from "../GameRunnerOptions.vue";
import GameSeriesList from "../library/GameSeriesList.vue";
import { useVersionDefault } from "../../composables/useVersionDefault";
import { gamesStore } from "../../composables/useGamesStore";
import { rollbackSkipCandidate, updateTrialCardText } from "../../utils/updateTrial";
import { seriesFilterOptions, NO_SERIES_FILTER } from "../../utils/series";
import { copyLink } from "../../utils/copyLink";
import { footerAction, INSTALL_UPDATE_LABEL, initialMoreMenuItem, isUpdateShortcut, moreMenuItems, updateKind, type FooterAction, type MoreMenuItem, type UpdateKind } from "../../utils/detailActions";
import { placePopover } from "../../utils/popoverPlacement";
import { integrationsSummary } from "../../utils/launchIntegrations";
import {
  buildIgnoredSourceRows,
  sourceChoiceMessage,
  buildSourceRows,
  hasSourcesSection,
  otherStoreLinks,
  shownRating,
  resetFieldLabel,
  resetTooltip,
  type SourceRowViewModel,
  hasCheckSource,
  describeSuggestion,
  siteLabel,
  buildSourceSummaryRows,
  sourceFallbackText,
  sourcesLineText,
} from "../../utils/gameSources";
import {
  buildListingGroups,
  listingChoiceMessage,
  otherListingCount,
  type ListingGroupView,
  type ListingRowView,
} from "../../utils/sourceListings";
import { marked } from "marked";
import DOMPurify from "dompurify";
import { getSafeNotesLinkUrl, noteLinkUrl, noteLinkLabel, noteLinkHost, hasNoteLink } from "../../utils/notesLinks";
import { offerGamePart } from "../../utils/gamePartOffer";
import { openInstallArchive } from "../../utils/installArchive";
import MenuButton, { type MenuButtonItem } from "../MenuButton.vue";
import VersionText from "../VersionText.vue";
import {useUpdateDownloads} from "../../composables/useUpdateDownloads";
import { awaitsSeedAnswer, gameDownloadStatus, isUnfinished, jobHasVersion } from "../../utils/downloadQueue";
import { gameCheckLine, updateKeepsText, updateModsNote } from "../../utils/gameUpdateStatus";
const updateDownloads = useUpdateDownloads();
import { modalStack, rovingIndex, useModalKeyboard } from "../../utils/modalKeyboard";
import { focusAfterRemoval, focusIfLost } from "../../utils/removalFocus";
import ScreenshotLightbox from "../ScreenshotLightbox.vue";
import { useOwnScreenshots } from "../../composables/useOwnScreenshots";
import { formatFixed, formatList, formatNumber, t, tCount, tCountPlain } from "../../i18n";
import type { GameScreenshot, GameScreenshotsResponse } from "../../services/api";
import { defaultTargetLabel, formatVersionTargetLabel, gameFolder, gameOwnership, hasAvailableUpdate, isArchived, isInstalled, isUpdateSkipped, isPartLaunchTarget, isVersionLaunchTarget, partVersionText, forgetTargetText, launchTargetDisplayLabel, launchTargetVersionBadge, normalizeVersion, OWNERSHIP_LABELS, OWNERSHIP_VALUES, splitLaunchTargets, tagFilterLabel, type GameOwnership } from "../../utils/libraryGames";
import { LANGUAGE_TAG_PREFIX, languageNames, linkLabel, linkLinesError, parseAliasLines, parseLinkLines } from "../../utils/threadDetails";
import {
  DEVELOPMENT_STATUS_LABELS,
  DEVELOPMENT_STATUS_VALUES,
  TRANSLATION_STATUS_LABELS,
  TRANSLATION_STATUS_VALUES,
  parseDevelopmentStatus,
  parseTranslationStatus,
  parseUserScreenshotLines,
  publisherError,
  releaseDateError,
  resolveDisplayedDevelopmentStatus,
  summarizePersonalRating,
  userScreenshotLinesError,
  type DevelopmentStatus,
  type TranslationStatus,
} from "../../utils/manualDetails";
import {
  LOCKABLE_FIELDS,
  coerceMetadataLocked,
  fieldLockDescription,
  fieldLockState,
  normalizeLockedFields,
  resetDisabledReason,
  toggleLockedField,
  type LockableField,
} from "../../utils/metadataLocks";
import { easyrpgReasonText, normalizeEasyrpgMode, type EasyRpgMode } from "../../utils/easyrpg";
import { normalizeNwjsVersion, normalizeRunnerScripts } from "../../utils/runnerOptions";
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
  VersionEvent,
  GameToolEngine,
  GamescopeFilter,
  GamescopeScaler,
} from "../../services/api";
import { CONSERVATIVE_PLATFORM_CAPABILITIES } from "../../services/api";
import {
  effectiveLaunchMode,
  getAutoWineControlsVisibility,
  getLaunchModeOptions,
  getTargetLaunchModeOptions,
  launchModeLabel,
  normalizeLaunchMode,
  normalizeTargetLaunchMode,
  resolveLaunchRuntimeOverrides,
  usesWineProtonControls,
} from "../../utils/launchMode";
import type { LaunchMode, TargetLaunchMode } from "../../utils/launchMode";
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
import {
  buildJournalGroups,
  compareSessionsNewestFirst,
  journalDuration,
  versionEventLabel,
} from "../../utils/playJournal";
import TText from "../TText.vue";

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
  toggleUpdateChecks: (game: GameRecord) => Promise<void>;
  isRunning?: boolean;
  backingUpSaves?: boolean;
  /** The game is moving or waits in the move queue: its file fields are read-only. */
  moving?: boolean;
  /** That job copies the game and keeps its original folder. */
  copying?: boolean;
  /**
   * The tab shown when the dialog opens. "Launch commands" opens Launch with
   * Integrations expanded (a launch refused for command review).
   */
  initialTab?: "Overview" | "Launch" | "Launch commands" | undefined;
}>();

const emit = defineEmits<{
  remove: [game: GameRecord];
  uninstall: [game: GameRecord, targetId?: number];
  move: [game: GameRecord];
  launch: [payload: GameRecord];
  "check-updates": [gameId: number];
  "targets-changed": [];
  stop: [gameId: number];
  /** Another game of the series was chosen in "In this series". */
  "open-game": [gameId: number];
  /** A tag, the developer or the engine was chosen: show the games that share it. */
  filter: [link: FilterLink];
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
const htmlPlayer = ref<HtmlPlayerChoice>("");
const htmlBuiltinDefault = ref(true);
const openPrefixTool = async (tool: "winecfg" | "winetricks") => {
  try {
    const gameId = typeof props.game?.id === "number" ? props.game.id : null;
    const result = await api.openWinePrefixTool(tool, useCustomPrefix.value ? customPrefix.value : "", protonVersion.value, gameId);
    if (!result.success) throw new Error(result.error || t("frame.unknown_error"));
    notify(t("game.launch_tab.opening", { name: tool === "winecfg" ? "Winecfg" : "Winetricks" }), "success");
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
const sitePageInput = useTemplateRef<HTMLInputElement>("sitePageInput");
const siteLinkClientError = ref("");
const personalBookmarks = ref<PersonalBookmark[]>([]);
const pendingBookmarkCandidate = ref<BookmarkCandidate | null>(null);
const pendingBookmarkLabel = ref("");
const pendingBookmarkError = ref("");
const detailBookmarkConfirmLabel = useTemplateRef<HTMLInputElement>("detailBookmarkConfirmLabel");
const newBookmarkUrl = ref("");
const newBookmarkLabel = ref("");
const newBookmarkError = ref("");
const detailNewBookmarkUrlInput = useTemplateRef<HTMLInputElement>("detailNewBookmarkUrlInput");
const editingBookmarkIndex = ref<number | null>(null);
const editBookmarkLabel = ref("");
const editBookmarkUrl = ref("");
const editBookmarkError = ref("");
const detailEditBookmarkLabel = useTemplateRef<HTMLInputElement[]>("detailEditBookmarkLabel");
const siteLinkUrl = (link: StoreLink | string) => (typeof link === "string" ? link : link.url);
watch(newSitePage, () => {
  siteLinkClientError.value = "";
  pendingBookmarkCandidate.value = null;
  pendingBookmarkLabel.value = "";
  pendingBookmarkError.value = "";
});
// "Add link" classifies the URL first: known threads/stores save in `links`,
// unfamiliar valid web hosts ask for explicit bookmark confirmation, and
// invalid or malformed known-site addresses show an error with no fallback.
const addSitePage = async () => {
  const url = newSitePage.value.trim();
  if (!url) return;
  siteLinkClientError.value = "";
  pendingBookmarkCandidate.value = null;
  pendingBookmarkLabel.value = "";
  pendingBookmarkError.value = "";
  const gameId = props.game?.id;
  const classified = await api.classifyManualLink(url, f95Url.value, lcUrl.value).catch(() => null);
  if (gameId == null || !isCurrentGame(gameId) || newSitePage.value.trim() !== url) return;
  if (!classified) {
    siteLinkClientError.value = t("game.links_tab.could_not_check_this_address");
    return;
  }
  if (classified.kind === "unknown_host" && classified.url) {
    pendingBookmarkCandidate.value = { url: classified.url, host: classified.host || "" };
    await nextTick();
    detailBookmarkConfirmLabel.value?.focus();
    return;
  }
  if (
    classified.kind === "invalid" ||
    classified.kind === "malformed_known_site" ||
    classified.kind === "thread_conflict"
  ) {
    siteLinkClientError.value = classified.error || t("game.links_tab.could_not_add_this_site");
    return;
  }
  newSitePage.value = "";
  if (siteLinks.value.some(link => siteLinkUrl(link) === url)) return;
  siteLinks.value = [...siteLinks.value, url];
  if (!(await saveInstantField("links")) && !newSitePage.value) newSitePage.value = url;
};
const confirmPendingBookmark = async () => {
  const candidate = pendingBookmarkCandidate.value;
  if (!candidate) return;
  pendingBookmarkError.value = "";
  const labelRes = validateBookmarkLabel(pendingBookmarkLabel.value);
  if (!labelRes.ok) {
    pendingBookmarkError.value = labelRes.error;
    return;
  }
  const added = addPersonalBookmark(personalBookmarks.value, {
    label: labelRes.label,
    url: candidate.url,
  });
  if (!added.ok) {
    pendingBookmarkError.value = added.error;
    return;
  }
  if (added.duplicate) {
    pendingBookmarkError.value = t("game.links_tab.this_bookmark_address_is_already");
    return;
  }
  personalBookmarks.value = added.bookmarks;
  const saved = await saveInstantField("personal_bookmarks");
  if (!saved) {
    pendingBookmarkError.value = t("game.links_tab.could_not_save_this_bookmark");
    return;
  }
  pendingBookmarkCandidate.value = null;
  pendingBookmarkLabel.value = "";
  newSitePage.value = "";
  await nextTick();
  sitePageInput.value?.focus();
};
const cancelPendingBookmark = async () => {
  pendingBookmarkCandidate.value = null;
  pendingBookmarkLabel.value = "";
  pendingBookmarkError.value = "";
  await nextTick();
  sitePageInput.value?.focus();
};
const addPersonalBookmarkEntry = async () => {
  newBookmarkError.value = "";
  const urlRes = validateBookmarkUrl(newBookmarkUrl.value);
  if (!urlRes.ok) {
    newBookmarkError.value = urlRes.error;
    return;
  }
  const input = newBookmarkUrl.value;
  const gameId = props.game?.id;
  const classified = await api.classifyManualLink(urlRes.url, f95Url.value, lcUrl.value).catch(() => null);
  if (input !== newBookmarkUrl.value || gameId == null || !isCurrentGame(gameId)) return;
  if (!classified?.success && classified?.kind !== "thread_conflict") {
    newBookmarkError.value = classified?.error || t("game.links_tab.could_not_check_this_address");
    return;
  }
  const added = addPersonalBookmark(personalBookmarks.value, {
    label: newBookmarkLabel.value,
    url: urlRes.url,
  });
  if (!added.ok) {
    newBookmarkError.value = added.error;
    return;
  }
  if (added.duplicate) {
    newBookmarkError.value = t("game.links_tab.this_bookmark_address_is_already");
    return;
  }
  personalBookmarks.value = added.bookmarks;
  if (!(await saveInstantField("personal_bookmarks"))) return;
  newBookmarkUrl.value = "";
  newBookmarkLabel.value = "";
  await nextTick();
  detailNewBookmarkUrlInput.value?.focus();
};
const startEditBookmark = async (index: number) => {
  const current = personalBookmarks.value[index];
  if (!current) return;
  editingBookmarkIndex.value = index;
  editBookmarkLabel.value = current.label;
  editBookmarkUrl.value = current.url;
  editBookmarkError.value = "";
  await nextTick();
  detailEditBookmarkLabel.value?.[0]?.focus();
};
const focusBookmarkEditButton = async (index: number) => {
  await nextTick();
  modalRef.value?.querySelector<HTMLButtonElement>(`[data-bookmark-edit="${index}"]`)?.focus();
};
const saveEditBookmark = async () => {
  const index = editingBookmarkIndex.value;
  if (index === null) return;
  const current = personalBookmarks.value[index];
  if (!current) return;
  editBookmarkError.value = "";
  const urlRes = validateBookmarkUrl(editBookmarkUrl.value);
  if (!urlRes.ok) {
    editBookmarkError.value = urlRes.error;
    return;
  }
  if (urlRes.url !== current.url) {
    const input = editBookmarkUrl.value;
    const gameId = props.game?.id;
    const classified = await api.classifyManualLink(urlRes.url, f95Url.value, lcUrl.value).catch(() => null);
    if (input !== editBookmarkUrl.value || gameId == null || !isCurrentGame(gameId) || index !== editingBookmarkIndex.value || personalBookmarks.value[index] !== current) return;
    if (!classified?.success && classified?.kind !== "thread_conflict") {
      editBookmarkError.value = classified?.error || t("game.links_tab.could_not_check_this_address");
      return;
    }
  }
  const updated = updatePersonalBookmark(personalBookmarks.value, index, {
    label: editBookmarkLabel.value,
    url: urlRes.url,
  });
  if (!updated.ok) {
    editBookmarkError.value = updated.error;
    return;
  }
  personalBookmarks.value = updated.bookmarks;
  if (!(await saveInstantField("personal_bookmarks"))) return;
  editingBookmarkIndex.value = null;
  editBookmarkError.value = "";
  await focusBookmarkEditButton(index);
};
const cancelEditBookmark = async () => {
  const index = editingBookmarkIndex.value;
  editingBookmarkIndex.value = null;
  editBookmarkError.value = "";
  if (index !== null) await focusBookmarkEditButton(index);
};
const removePersonalBookmarkEntry = (index: number) => {
  if (editingBookmarkIndex.value === index) {
    editingBookmarkIndex.value = null;
    editBookmarkError.value = "";
  } else if (editingBookmarkIndex.value !== null && editingBookmarkIndex.value > index) {
    editingBookmarkIndex.value -= 1;
  }
  personalBookmarks.value = removePersonalBookmark(personalBookmarks.value, index);
  focusAfterRemove("bookmarks", index, "#detail-bookmark-url");
  void saveInstantField("personal_bookmarks");
};
const openBookmark = async (url: string) => {
  const checked = validateBookmarkUrl(url);
  if (!checked.ok) {
    notifyError(checked.error);
    return;
  }
  await openInBrowser(checked.url);
};
const removeSitePage = (index: number) => {
  siteLinks.value = siteLinks.value.filter((_, position) => position !== index);
  focusAfterRemove("site-links", index, "#detail-site-url");
  void saveInstantField("links");
};
const lcEnabled = ref(false);
const catalogEnabled = ref(false);
const sitesOff = useSitesOff();
const canCheckUpdates = computed(() => !!props.game && hasCheckSource(props.game, sitesOff.value));
const lcPlus = ref(false);
const showLc = computed(() => showLcFields(props.game ?? {}, lcEnabled.value));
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
const publisher = ref("");
const releaseDate = ref("");
const translationStatus = ref<TranslationStatus | "">("");
const developmentStatus = ref<DevelopmentStatus | "">("");
const userScreenshotsText = ref("");
const translationStatusOptions = TRANSLATION_STATUS_VALUES.map((value) => ({
  value,
  label: TRANSLATION_STATUS_LABELS[value],
}));
const developmentStatusOptions = DEVELOPMENT_STATUS_VALUES.map((value) => ({
  value,
  label: DEVELOPMENT_STATUS_LABELS[value],
}));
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
// The saved cover link, when it has a temporary key (Python knows the list of keys).
const temporaryCoverLink = ref("");
const showsTemporaryCover = computed(() => !!temporaryCoverLink.value && coverImage.value.trim() === temporaryCoverLink.value);
const coverText = (value: string) => readCoverText(value, platformCapabilities.value.platform === "windows");
/** The saved link shows again in the field after a path became the local cover. */
const saveCoverFile = async (gameId: number, path: string): Promise<void> => {
  const result = await api.setGameCoverFile(gameId, path);
  if (!result?.success) throw new FieldSaveError(result?.error || t("game.cover_tools.could_not_update_local_cover"));
  if (!isCurrentGame(gameId)) return;
  if (result.game) {
    localCoverUrl.value = result.game.cover_local_url || "";
    localCoverName.value = result.game.cover_local || "";
    coverImageFailed.value = false;
  }
  coverError.value = "";
  notify(t("game.info.local_cover_set"), "success");
};
const changeLocalCover = async (remove = false) => {
  if (!props.game || coverBusy.value) return;
  const gameId = props.game.id;
  coverBusy.value = true;
  coverError.value = "";
  try {
    const result = remove ? await api.clearGameCover(gameId) : await api.chooseGameCover(gameId);
    if (props.game?.id !== gameId) return;
    if (!result.success) {
      coverError.value = result.error || t("game.cover_tools.could_not_update_local_cover");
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
// One image dropped on this game: a preview only until "Use this cover" or "Add to screenshots".
const droppedCover = ref<{ stageId: string; previewUrl: string; name: string; gameId: number } | null>(null);
const droppedCoverError = ref("");
const droppedCoverUse = useTemplateRef<HTMLButtonElement>("droppedCoverUse");
const forgetDroppedCover = () => {
  const stageId = droppedCover.value?.stageId;
  droppedCover.value = null;
  if (stageId) void api.discardDroppedCover(stageId).catch(() => undefined);
};
onBeforeUnmount(forgetDroppedCover);
const cancelDroppedCover = () => {
  droppedCoverError.value = "";
  const hadFocus = !!droppedCover.value && modalRef.value?.contains(document.activeElement) === true;
  forgetDroppedCover();
  // The bar's buttons go away: keep keyboard and controller focus in the dialog.
  if (hadFocus) void nextTick(() => modalRef.value?.focus());
};
const useDroppedCover = (cover: { stageId: string; previewUrl: string; name: string; gameId: number }) => {
  // A drop for another game than the one shown now changes nothing.
  if (!isOpen.value || coverBusy.value || props.game?.id !== cover.gameId) {
    return false;
  }
  forgetDroppedCover();
  droppedCoverError.value = "";
  droppedCover.value = cover;
  void nextTick(() => droppedCoverUse.value?.focus());
  return true;
};
const applyDroppedCover = async () => {
  const cover = droppedCover.value;
  if (!cover || coverBusy.value) return;
  if (props.game?.id !== cover.gameId) {
    cancelDroppedCover();
    return;
  }
  coverBusy.value = true;
  droppedCoverError.value = "";
  try {
    // The stage is spent either way.
    const hadFocus = modalRef.value?.contains(document.activeElement) === true;
    droppedCover.value = null;
    if (hadFocus) void nextTick(() => modalRef.value?.focus());
    const result = await api.applyDroppedCover(cover.stageId, cover.gameId);
    if (props.game?.id !== cover.gameId) return;
    if (!result.success) {
      droppedCoverError.value = result.error || t("game.cover_tools.could_not_use_the_dropped");
      return;
    }
    if (result.game) {
      localCoverUrl.value = result.game.cover_local_url || "";
      localCoverName.value = result.game.cover_local || "";
      coverImageFailed.value = false;
    }
  } catch (error) {
    droppedCoverError.value = String(error);
  } finally {
    coverBusy.value = false;
  }
};
const addDroppedToScreenshots = () => {
  const image = droppedCover.value;
  // While another add runs the image stays here: the stage works only once.
  if (!image || coverBusy.value || screenshotsBusy.value) return;
  if (props.game?.id !== image.gameId) {
    cancelDroppedCover();
    return;
  }
  // The stage is spent either way.
  const hadFocus = modalRef.value?.contains(document.activeElement) === true;
  droppedCover.value = null;
  droppedCoverError.value = "";
  if (hadFocus) void nextTick(() => modalRef.value?.focus());
  void ownScreenshots.addDropped(image.gameId, image.stageId);
};
const playStatus = ref<PlayStatus>(DEFAULT_PLAY_STATUS);
const ownership = ref<GameOwnership>("owned");
const isFavorite = ref(false);
const tags = ref<string[]>([]);
// Reloads "Where tags come from" after any tag change.
const tagsRevision = ref(0);
watch(tags, () => { tagsRevision.value += 1; }, { deep: true });
const onTagSourcesChanged = (text: string) => {
  const gameId = props.game?.id;
  if (typeof gameId !== "number") return;
  tags.value = parseGameTags(text);
  gamesStore.patch(gameId, { tags: text });
};
const engine = ref<EngineOption>("Others"); // i18n-ignore: a saved value
const newTag = ref("");
// Tags show plain; "Edit tags" adds the remove buttons and the add field.
const tagsEditing = ref(false);
// "Original title" and "Aliases" are rare: a closed group in Info. A failed save opens it.
const otherTitlesOpen = ref(false);
const latestVersion = ref("");
const skippedVersion = ref("");
const savingSkip = ref(false);
// Launch says what starts (executable, targets, arguments); Compatibility says
// how it runs (runtime, Wine / Proton, isolation, Advanced).
const baseTabs = ["Overview", "Journal", "Launch", "Compatibility", "Info", "Notes"] as const; // i18n-ignore: ids; tabLabel() has the text
type DetailTab = (typeof baseTabs)[number] | "Tools" | "Mods";
// The "Tools" tab holds save backups for every library game, so it is shown
// as "Saves". A game whose folder is a supported engine also gets the save
// editor and the engine tools there, and the tab is "Saves & tools".
const toolEngine = ref<GameToolEngine>("");
// Mods are only for installed games (core/api_mixins/mods.py).
const detailTabs = computed<DetailTab[]>(() => {
  if (typeof props.game?.id !== "number") return [...baseTabs];
  return isInstalled(props.game) ? [...baseTabs, "Tools", "Mods"] : [...baseTabs, "Tools"]; // i18n-ignore: ids
});
const modsCount = ref(0);
const modsBadge = ref(false);
// Mods that are on: a game update turns them off.
const enabledMods = ref(0);
const modSeed = ref<ModSeed | null>(null);
const onModsSummary = (count: number, badge: boolean) => {
  modsCount.value = count;
  modsBadge.value = badge;
};
const tabLabel = (tab: DetailTab): string =>
  tab === "Tools" ? (toolEngine.value ? t("game.tab.saves_tools") : t("game.tab.saves"))
    : tab === "Mods" ? modsTabLabel(modsCount.value) : t(`game.tab.${tab.toLowerCase() as Lowercase<Exclude<DetailTab, "Tools" | "Mods">>}`);
const activeTab = ref<DetailTab>("Overview") /* i18n-ignore: the id of a tab */;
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
const loadedScreenshots = ref<GameScreenshot[] | null>(null);
// The whole last gallery answer: choice, sources, hidden count.
const galleryResponse = ref<GameScreenshotsResponse | null>(null);
const inCatalog = ref(false);
// "unavailable": a store listing has screenshots only in optional catalog data.
const optionalGalleryMissing = ref(false);
let screenshotsRequest = 0;
// Only the bridge response has applied provider preferences and resolved
// authenticated media. Never bind raw record URLs while waiting or on error.
const loadScreenshots = async () => {
  const id = props.game?.id;
  const request = ++screenshotsRequest;
  loadedScreenshots.value = null;
  galleryResponse.value = null;
  inCatalog.value = false;
  optionalGalleryMissing.value = false;
  if (!isOpen.value || typeof id !== "number") return;
  try {
    const result = await api.getGameScreenshots(id);
    if (request !== screenshotsRequest) return;
    if (result.success && result.screenshots) applyGallery(result);
  } catch { /* Leave the gallery empty when eligibility is unknown. */ }
};
const applyGallery = (result: GameScreenshotsResponse) => {
  galleryResponse.value = result;
  loadedScreenshots.value = result.screenshots;
  inCatalog.value = result.in_catalog;
  // A forum thread has its own gallery and its own "Check thread now".
  optionalGalleryMissing.value = result.optional_gallery === "unavailable"
    && !(props.game?.f95_url || "").trim() && !(props.game?.lc_url || "").trim();
};
// A new gallery choice: show its gallery at once (no second request).
const onGalleryChanged = (result: GameScreenshotsResponse) => {
  screenshotsRequest++;
  lightboxIndex.value = null;
  applyGallery(result);
};
// The user's own files and links: a change shows at once, and the open strip stays as it is.
const ownScreenshots = useOwnScreenshots({
  gameId: () => props.game?.id,
  isOpen: () => isOpen.value,
  loaded: loadedScreenshots,
  apply: (gallery) => {
    screenshotsRequest++;
    applyGallery(gallery);
  },
});
const { shown: gameScreenshots, adding: addingScreenshots, busy: screenshotsBusy } = ownScreenshots;
// Discard the previous listing's images when the source or package changes,
// including while an image is open in the lightbox.
const refreshGallery = () => {
  lightboxIndex.value = null;
  void loadScreenshots();
};
watch(() => {
  const game = props.game;
  return isOpen.value && game
    ? JSON.stringify([game.id, game.f95_url, game.lc_url, game.lc_mode, game.links, game.source_listings, game.ignored_sources])
    : "";
}, refreshGallery, { immediate: true });
useEventListener(window, "wlib-catalog-gallery-changed", () => {
  if (isOpen.value) refreshGallery();
});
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
// Every listing per provider (support-multiple-source-listings).
const rawListingProviders = ref<SourceListingProvider[]>([]);
const sourceUserSet = ref<Record<string, string>>({});
const sourcesBusy = ref(false);
let sourcesRequestId = 0;
const migrateCatalogState = ref<FindLinksCatalogState>("ready");
const migrateBusy = ref(false);
const migrateReviewOpen = ref(false);
const migrateReviewEntries = ref<FindLinksReviewEntry[]>([]);

const migrateDisabledReason = computed(() => {
  if (migrateCatalogState.value === "off") return t("game.sources_tab.needs_the_game_catalog");
  if (migrateCatalogState.value === "preparing") return t("game.sources_tab.catalog_is_still_being_prepared");
  return "";
});

const refreshMigrateCatalogState = async () => {
  try {
    const status = await api.getDiscoverStatus();
    if (!status.enabled) migrateCatalogState.value = "off";
    else if (status.ready) migrateCatalogState.value = "ready";
    else migrateCatalogState.value = "preparing";
  } catch {
    migrateCatalogState.value = "preparing";
  }
};

// The effective roles, suggestions and fallbacks of the game's sources.
const sourceSummary = ref<GameSourceSummaryResponse | null>(null);
const summaryRows = computed(() => buildSourceSummaryRows(sourceSummary.value?.providers ?? []));
// Retained links can find partners that supply no active fields yet.
const additionalSuggestions = computed(() =>
  (sourceSummary.value?.suggestions ?? [])
    .filter(item => item.revision && !summaryRows.value.some(row =>
      row.site === item.site && row.externalId === item.external_id && row.canAttach,
    ))
    .map(item => ({
      site: item.site,
      displayName: siteLabel(item.site),
      externalId: item.external_id,
      benefit: describeSuggestion(item.benefits, item.observed),
    })),
);
const summaryFallbacks = computed(() =>
  (sourceSummary.value?.fallbacks ?? []).map((item) => ({ ...item, text: sourceFallbackText(item) })),
);
const summaryCatalogMissing = computed(() => sourceSummary.value?.catalog === "missing");
// Sources is one closed line at the end of Overview. Open, it holds everything
// about the game's sources. What needs the user stays visible either way.
const sourcesOpen = ref(false);
const sourceListingsOpen = ref(false);
// Declared here because the immediate game watcher below resets it.
const changelogOpen = ref(false);
// The control that opened the listings, so Escape returns focus to it.
let listingsOpener: HTMLElement | null = null;
const openerOf = (event?: Event): HTMLElement | null =>
  event?.currentTarget instanceof HTMLElement ? event.currentTarget : null;
const focusSoon = (target: () => HTMLElement | null | undefined) =>
  void nextTick(() => target()?.focus({ preventScroll: false }));
/** After a removal: the Remove button of the next row (`data-remove`), else `fallback`. */
const focusAfterRemove = (list: string, index: number, fallback: string) =>
  void focusAfterRemoval(() => modalRef.value, `[data-remove="${list}"]`, index, fallback);
const inDialog = (selector: string) => modalRef.value?.querySelector<HTMLElement>(selector);

/** Open Sources. Its line is often at the bottom edge, so it moves up to show what opened. */
const openSources = () => {
  sourcesOpen.value = true;
  void nextTick(() =>
    inDialog("[data-testid='game-sources-section']")?.scrollIntoView({ block: "start", behavior: detailScrollBehavior() }));
};
/** Close Sources; focus goes back to its line. */
const closeSources = () => {
  sourcesOpen.value = false;
  sourceListingsOpen.value = false;
  listingsOpener = null;
  focusSoon(() => inDialog("[data-testid='sources-manage-toggle']"));
};
/** Open "All other listings" (and Sources, when closed) and focus it. */
const openListings = (event?: Event) => {
  const opener = openerOf(event);
  listingsOpener = opener?.closest("#detail-sources-manage") ? opener : null;
  sourcesOpen.value = true;
  sourceListingsOpen.value = true;
  focusSoon(() => inDialog("[data-testid='source-listings'] > summary"));
};
/** Escape in Sources: first out of listings opened from a source row, then out of Sources. */
const backOutOfSources = () => {
  const opener = listingsOpener;
  if (!opener || !document.activeElement?.closest("[data-testid='source-listings']")) {
    closeSources();
    return;
  }
  sourceListingsOpen.value = false;
  listingsOpener = null;
  // A reload can render the row again: find the same control by site.
  const site = opener.closest<HTMLElement>("[data-summary-site]")?.dataset.summarySite;
  focusSoon(() => opener.isConnected
    ? opener
    : inDialog(`[data-summary-site='${CSS.escape(site ?? "")}'] [data-summary-alternates]`)
      ?? inDialog("[data-testid='source-listings'] > summary"));
};

// Overview entries that lead to a section of Info: every "Where … come from"
// choice (from Sources), the tags and screenshots choices (from their own
// headings) and the lock list. Drafts stay: the Info panel is only hidden
// while another tab shows.
type InfoPath = "data" | "tags" | "gallery" | "locks";
const INFO_PATH_SECTIONS: Record<InfoPath, string> = {
  data: "info-data",
  tags: "tag-sources",
  gallery: "gallery-sources",
  locks: "metadata-protection-card",
};
const infoReturn = ref<{ path: InfoPath; opener: HTMLElement | null } | null>(null);
const infoReturnLabel = computed(() => (infoReturn.value?.path === "data" ? t("game.sources_tab.back_to_sources") : t("game.sources_tab.back_to_overview")));
const openInfoPath = (path: InfoPath, event?: Event, field?: LockableField) => {
  // From a field in Info itself there is no way back to offer.
  const opener = openerOf(event);
  infoReturn.value = activeTab.value === "Overview" ? { path, opener } : null;
  selectTab("Info");
  void nextTick(() => {
    if (path === "locks") {
      void metadataLocksRef.value?.show(field);
      return;
    }
    const section = inDialog(`[data-testid='${INFO_PATH_SECTIONS[path]}']`);
    const toggle = section?.querySelector<HTMLButtonElement>("button[aria-expanded]");
    // The group of all choices shows closed rows to pick from; one choice opens.
    if (path !== "data" && toggle?.getAttribute("aria-expanded") === "false") toggle.click();
    section?.scrollIntoView({ block: "start", behavior: detailScrollBehavior() });
    toggle?.focus({ preventScroll: true });
  });
};
/** Back from Info to Overview, focusing the control that led there. */
const returnFromInfo = () => {
  const target = infoReturn.value;
  if (!target) return false;
  infoReturn.value = null;
  selectTab("Overview");
  focusSoon(() => target.opener?.isConnected ? target.opener : inDialog(`[data-info-path='${target.path}']`));
  return true;
};
// Any other tab change ends the way back.
watch(activeTab, (tab) => {
  if (tab !== "Info") infoReturn.value = null;
});
const metadataLocksRef = useTemplateRef<{ show: (field?: LockableField) => Promise<void>; close: () => void }>("metadataLocks");
const showLocks = (field: LockableField, event: Event) => openInfoPath("locks", event, field);

// Migrate disables its button while it matches: remember it to focus it again.
let migrateOpener: HTMLElement | null = null;
/** The Migrate button once its review closed; the dialog focuses it again. */
const takeMigrateOpener = (): HTMLElement | null => {
  const opener = migrateOpener;
  migrateOpener = null;
  return opener?.isConnected ? opener : null;
};
const openSingleMigrate = async (event?: Event) => {
  const game = props.game;
  if (!game || migrateBusy.value || migrateDisabledReason.value) return;
  migrateOpener = openerOf(event);
  migrateBusy.value = true;
  try {
    const resp = await api.matchLibraryGames([game.id], true);
    if (!resp?.success) {
      if (resp?.error_code === "catalog_off") {
        migrateCatalogState.value = "off";
        notifyError(t("game.sources_tab.catalog_needed_error"));
      } else if (resp?.error_code === "not_ready") {
        migrateCatalogState.value = "preparing";
        notifyError(t("game.sources_tab.catalog_not_ready_error"));
      } else {
        notifyError(resp?.error || t("game.sources_tab.could_not_match_this_game"));
      }
      return;
    }
    const result = resp.results?.[String(game.id)];
    if (!result && resp.no_additions?.includes(game.id)) {
      notify(t("game.sources_tab.no_useful_sources_to_add"), "info");
      return;
    }
    if (!result) {
      notifyError(t("game.sources_tab.could_not_match_this_game"));
      return;
    }
    migrateReviewEntries.value = [
      {
        game,
        folder: result.folder ?? folderNameFromExePath(game.exe_path),
        result,
        allowLive: true,
      },
    ];
    migrateReviewOpen.value = true;
  } catch (error) {
    notifyError(String(error));
  } finally {
    migrateBusy.value = false;
    if (!migrateReviewOpen.value) {
      const opener = takeMigrateOpener();
      void nextTick(() => opener?.focus());
    }
  }
};

const applySingleMigrate = async (selections: FindLinksReviewSelection[]) => {
  const pick = selections[0];
  const entry = migrateReviewEntries.value[0];
  if (!pick || !entry) return;
  const game = pick.game;
  const removedSites = new Set(entry.result.removed_sites ?? []);
  const liveTargets: string[] = [];
  if (pick.action === "unlink") {
    for (const site of pick.sites) {
      if (!removedSites.has(site)) {
        const url = site === "f95" ? (game.f95_url || "").trim() : (game.lc_url || "").trim();
        const name = site === "f95" ? "F95Zone" : "LewdCorner";
        liveTargets.push(url ? t("game.sources_tab.thread_at", { name, url }) : t("game.sources_tab.thread", { name }));
      }
    }
  } else if (pick.mode === "replace") {
    const found = entry.result.candidates.find((c) => c.key === pick.key);
    const cand = found ? selectedLinkFields(found, pick.selected) : null;
    const existingF95 = (game.f95_url || "").trim();
    const existingLc = (game.lc_url || "").trim();
    if (cand?.f95_url && existingF95 && cand.f95_url !== existingF95 && !removedSites.has("f95")) {
      liveTargets.push(t("game.sources_tab.thread_at", { name: "F95Zone", url: existingF95 }));
    }
    if (cand?.lc_url && existingLc && cand.lc_url !== existingLc && !removedSites.has("lc")) {
      liveTargets.push(t("game.sources_tab.thread_at", { name: "LewdCorner", url: existingLc }));
    }
  }
  if (liveTargets.length) {
    const isUnlink = pick.action === "unlink";
    const confirmed = await confirmAction({
      title: isUnlink ? t("game.sources_tab.apply_single_migrate.title") : t("game.sources_tab.apply_single_migrate.replace_current_thread"),
      message: isUnlink
        ? t("game.sources_tab.unlink_question", { threads: formatList(liveTargets) })
        : t("game.sources_tab.replace_question", { threads: formatList(liveTargets) }),
      confirmLabel: isUnlink ? t("game.sources_tab.apply_single_migrate.confirm_button") : t("common.button.replace"),
      danger: true,
    });
    if (!confirmed) return;
  }

  migrateBusy.value = true;
  try {
    const result = await api.withLibraryBatch(() =>
      applyBulkGameMatches(
        [pick],
        (gameId, key, mode, allowLive, selected) =>
        api.applyGameMatch(gameId, key, mode, allowLive, selected),
        (gameId, added, token) => api.undoGameMatch(gameId, added, token),
        (gameId, site, allowLive) => api.unlinkGameThread(gameId, site, allowLive),
      ),
    );
    await loadGameSources(game.id);
    if (result.changed) {
      notifyUndo(
        formatMigrateToast(result.changed, result.skipped, result.failed, result.versionSkippedGames),
        async () => {
          await api.withLibraryBatch(result.undo);
          if (isOpen.value && props.game?.id === game.id) {
            await loadGameSources(game.id);
          }
        },
      );
    } else {
      notifyError(t("game.sources_tab.could_not_update_this_games"));
    }
  } catch (error) {
    notifyError(String(error));
  } finally {
    migrateBusy.value = false;
  }
};

const sourceRows = computed(() => buildSourceRows(rawGameSources.value));
const listingGroups = computed(() => buildListingGroups(rawListingProviders.value));
const otherListings = computed(() => otherListingCount(listingGroups.value));
const ignoredSourceRows = computed(() => buildIgnoredSourceRows(rawIgnoredSources.value));
const sourceSummaryRow = (source: SourceRowViewModel) =>
  summaryRows.value.find((row) => row.site === source.site && row.externalId === source.externalId);
// While Sources is closed, a catalog match the user can save still shows.
const suggestedRows = computed(() =>
  sourcesOpen.value ? [] : sourceRows.value.filter((row) => sourceBenefitText(row)));
// A chosen listing that is gone shows without opening Sources.
const listingNotes = computed(() => (sourcesOpen.value ? [] : listingGroups.value.filter((group) => group.note)));
const sourceGone = computed(() => !!props.game?.source_issues?.includes("source_gone"));
const sourceSiteOff = computed(() => !!props.game?.source_issues?.includes("source_off"));
// Migrate stands in the notice when the game needs a (new) source, else inside Sources.
const migrateInNotice = computed(() => sourceGone.value || (gameIsUnlinked.value && !matchExcluded.value));
const sourcesLine = computed(() => (matchExcluded.value && !sourceRows.value.length ? t("game.sources_tab.local_only") : sourcesLineText(sourceRows.value)));
const remainingStoreLinks = computed(() =>
  otherStoreLinks(props.game?.links, rawGameSources.value, rawIgnoredSources.value),
);
const showSourcesSection = computed(() =>
  hasSourcesSection(sourceRows.value, ignoredSourceRows.value, remainingStoreLinks.value),
);

// Catalog match review choices: local only and rejected matches.
const gameIsUnlinked = computed(() => {
  const game = props.game;
  return Boolean(game) && !(game?.f95_url || "").trim() && !(game?.lc_url || "").trim() && !(game?.links ?? []).length;
});
const matchExcluded = computed(() => props.game?.match_excluded === true);
const rejectedIds = computed(() => visibleRejections(props.game?.match_rejections ?? [], sitesOff.value));
const matchRejectionCount = computed(() => props.game?.match_rejections?.length ?? 0);
const showCatalogMatchChoices = computed(
  () => gameIsUnlinked.value || matchExcluded.value || matchRejectionCount.value > 0,
);
const matchChoiceBusy = ref(false);
const matchChoiceError = ref("");

const setMatchExcluded = async (event: Event) => {
  const game = props.game;
  const input = event.target as HTMLInputElement;
  if (!game || matchChoiceBusy.value) return;
  const value = input.checked;
  matchChoiceBusy.value = true;
  matchChoiceError.value = "";
  try {
    const res = await api.setGameMatchExcluded(game.id, value);
    if (res.success) gamesStore.patch(game.id, { match_excluded: value });
    else {
      input.checked = !value;
      matchChoiceError.value = res.error || t("game.sources_tab.could_not_save");
    }
  } finally {
    matchChoiceBusy.value = false;
  }
};

const resetMatchRejections = async () => {
  const game = props.game;
  if (!game || matchChoiceBusy.value) return;
  matchChoiceBusy.value = true;
  matchChoiceError.value = "";
  try {
    const res = await api.clearGameMatchRejections(game.id);
    if (res.success) gamesStore.patch(game.id, { match_rejections: [] });
    else matchChoiceError.value = res.error || t("game.sources_tab.could_not_reset");
  } finally {
    matchChoiceBusy.value = false;
  }
};

// Bumped after each sources load, so "Where fields come from" reads again.
const sourcesRevision = ref(0);
const sourceLoadFailed = ref(false);
const clearSourceReview = () => {
  rawGameSources.value = [];
  rawIgnoredSources.value = [];
  rawListingProviders.value = [];
  sourceUserSet.value = {};
  sourceSummary.value = null;
};
const loadGameSources = async (explicitId?: number) => {
  const id = explicitId ?? props.game?.id;
  if (!isOpen.value || typeof id !== "number" || id !== props.game?.id) return;
  const request = ++sourcesRequestId;
  sourceLoadFailed.value = false;
  try {
    const [result, listings, summary] = await Promise.all([
      api.getGameSources(id),
      api.getGameSourceListings(id),
      api.getGameSourceSummary(id),
    ]);
    if (request !== sourcesRequestId) return;
    if (!result.success || !listings.success || !summary.success) {
      clearSourceReview();
      sourceLoadFailed.value = true;
      return;
    }
    rawGameSources.value = result.sources ?? [];
    rawIgnoredSources.value = result.ignored_sources ?? [];
    sourceUserSet.value = result.user_set ?? {};
    rawListingProviders.value = listings.providers ?? [];
    sourceSummary.value = summary;
    sourcesRevision.value += 1;
  } catch {
    if (request !== sourcesRequestId) return;
    clearSourceReview();
    sourceLoadFailed.value = true;
  }
};

watch(
  () => [isOpen.value, props.game] as const,
  ([open, game], previous) => {
    if (!open || game?.id !== previous?.[1]?.id) {
      ++sourcesRequestId;
      clearSourceReview();
      sourceLoadFailed.value = false;
      migrateReviewOpen.value = false;
      changelogOpen.value = false;
      sourcesOpen.value = false;
      sourceListingsOpen.value = false;
      listingsOpener = null;
      infoReturn.value = null;
      metadataLocksRef.value?.close();
    }
    if (open && typeof game?.id === "number") {
      void loadGameSources(game.id);
      void refreshMigrateCatalogState();
    }
  },
  { immediate: true },
);

const undoSourceAction = async (gameId: number, previous: Record<string, unknown>) => {
  const result = await api.updateGame(gameId, previous);
  if (!result.success) {
    throw new Error(result.error || t("game.sources_tab.could_not_restore_previous_source"));
  }
  // api.updateGame already sent the library refresh for this game.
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
      notifyError(result.error || t("game.sources_tab.could_not_change_primary_source"));
      return;
    }
    // The API call already sent the library refresh (partial when it named the game).
    await loadGameSources(gameId);
    if (result.changed && result.previous) {
      const previous = result.previous;
      notifyUndo(t("game.sources_tab.primary_source_set", { display_name: source.displayName }), () =>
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
      notifyError(result.error || t("game.sources_tab.could_not_update_source"));
      return;
    }
    // The API call already sent the library refresh (partial when it named the game).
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

// Choose the listing a provider uses ("" for automatic). A catalog listing is
// only followed for details; it never becomes a link of the game.
const chooseListing = async (group: ListingGroupView, externalId: string) => {
  const gameId = props.game?.id;
  if (typeof gameId !== "number" || sourcesBusy.value) return;
  sourcesBusy.value = true;
  try {
    const result = await api.setGameSourceListing(gameId, group.site, externalId);
    if (!result.success) {
      notifyError(result.error || t("game.sources_tab.could_not_change_the_listing"));
      return;
    }
    await loadGameSources(gameId);
    if (result.changed && result.previous) {
      const previous = result.previous;
      notifyUndo(listingChoiceMessage(group.displayName, externalId), () => undoSourceAction(gameId, previous));
    }
  } catch (error) {
    notifyError(String(error));
  } finally {
    sourcesBusy.value = false;
  }
};

const toggleListing = async (group: ListingGroupView, row: ListingRowView, ignored: boolean) => {
  const gameId = props.game?.id;
  if (typeof gameId !== "number" || sourcesBusy.value) return;
  sourcesBusy.value = true;
  try {
    const result = await api.setGameSourceIgnored(gameId, row.site, row.externalId, ignored);
    if (!result.success) {
      notifyError(result.error || t("game.sources_tab.could_not_update_the_listing"));
      return;
    }
    await loadGameSources(gameId);
    if (result.changed && result.previous) {
      const previous = result.previous;
      const listing = { name: group.displayName, id: row.externalId };
      const message = row.own
        ? ignored ? t("game.sources_tab.listing_turned_off", listing) : t("game.sources_tab.listing_turned_on", listing)
        : ignored ? t("game.sources_tab.listing_ignored", listing) : t("game.sources_tab.listing_not_ignored", listing);
      notifyUndo(message, () =>
        undoSourceAction(gameId, previous),
      );
    }
  } catch (error) {
    notifyError(String(error));
  } finally {
    sourcesBusy.value = false;
  }
};

// Another forum thread replaces the game's thread only through Migrate.
const replaceThread = async (group: ListingGroupView, row: ListingRowView) => {
  const game = props.game;
  if (!game || !row.replaceKey || sourcesBusy.value || migrateBusy.value) return;
  const confirmed = await confirmAction({
    title: t("game.sources_tab.replace_thread.title"),
    message: t("game.sources_tab.replace_thread.message", { display_name: group.displayName, external_id: row.externalId }),
    confirmLabel: t("common.button.replace"),
    danger: true,
  });
  if (!confirmed) return;
  migrateBusy.value = true;
  try {
    // The user confirmed above that the current thread state is cleared.
    const result = await api.applyGameMatch(game.id, row.replaceKey, "replace", true, [row.key]);
    if (!result.success) {
      notifyError(result.error || t("game.sources_tab.could_not_replace_the_thread"));
      return;
    }
    await loadGameSources(game.id);
    const added = result.added ?? null;
    const token = result.undo_token ?? "";
    notifyUndo(t("game.sources_tab.thread_replaced", { display_name: group.displayName, external_id: row.externalId }), async () => {
      const undone = await api.undoGameMatch(game.id, added, token);
      if (!undone.success) throw new Error(undone.error || t("game.sources_tab.could_not_restore_the_thread"));
      if (isOpen.value && props.game?.id === game.id) await loadGameSources(game.id);
    });
  } catch (error) {
    notifyError(String(error));
  } finally {
    migrateBusy.value = false;
  }
};

// Save a catalog partner to the game: it becomes the game's own source.
const attachSource = async (source: Pick<SourceRowViewModel, "site" | "displayName" | "externalId">) => {
  const gameId = props.game?.id;
  if (typeof gameId !== "number" || sourcesBusy.value) return;
  sourcesBusy.value = true;
  try {
    const found = reviewedSuggestion(source);
    const revision = found?.revision ?? "";
    const result = await api.attachGameSource(gameId, source.site, source.externalId, revision);
    if (!result.success) {
      if (result.error_code === "stale") {
        // Something changed since the review: show the current state again.
        await loadGameSources(gameId);
        sourcesOpen.value = true;
        notifyError(t("game.sources_tab.this_suggestion_changed_check"));
        return;
      }
      notifyError(result.error || t("game.sources_tab.could_not_save_the_source"));
      return;
    }
    await loadGameSources(gameId);
    notify(t("game.sources_tab.saved_to_this_game", { display_name: source.displayName }), "success");
    // The button is gone with its suggestion.
    if (!sourcesOpen.value) focusSoon(() => inDialog("[data-testid='sources-manage-toggle']"));
  } catch (error) {
    notifyError(String(error));
  } finally {
    sourcesBusy.value = false;
  }
};

const metadataLocked = ref(false);
const lockedFields = ref<LockableField[]>([]);
type LockKey = LockableField | "metadata_locked";
const lockStatus = Object.fromEntries(
  [...LOCKABLE_FIELDS, "metadata_locked"].map(key => [key, useSaveStatus()]),
) as Record<LockKey, ReturnType<typeof useSaveStatus>>;
// Every field writes the full list. Keep only one write in flight so a slower
// response or rollback cannot undo a newer choice.
const lockBusy = computed(() => Object.values(lockStatus).some(status => status.state.value === "saving"));
let lockGeneration = 0;
const clearLockStates = () => {
  lockGeneration++;
  for (const status of Object.values(lockStatus)) status.clear();
};

// Shown in the lock list, the only place that changes a lock.
const lockFeedback = computed(() => Object.fromEntries(
  Object.entries(lockStatus).map(([key, status]) => [key, { state: status.state.value, error: status.error.value, retry: status.retry.value }]),
) as Record<LockKey, { state: FieldSaveState; error: string; retry: SaveRetry }>);

const lockStateOf = (field: LockableField) =>
  fieldLockState(metadataLocked.value, lockedFields.value, field);
const isFieldProtected = (field: LockableField): boolean => lockStateOf(field).locked;
const resetGuardReason = (field: LockableField): string =>
  resetDisabledReason(field, lockStateOf(field));
/** The note beside a locked field, for the field's aria-describedby. */
const lockNoteId = (field: LockableField) => (isFieldProtected(field) ? `lock-note-${field}` : undefined);

const toggleLock = async (key: LockKey) => {
  const gameId = props.game?.id;
  if (typeof gameId !== "number" || lockBusy.value || sourcesBusy.value) return;
  if (key !== "metadata_locked" && metadataLocked.value) return;
  const generation = lockGeneration;
  const previousMaster = metadataLocked.value;
  const previousFields = lockedFields.value;
  const patch = key === "metadata_locked"
    ? { metadata_locked: !previousMaster }
    : { locked_fields: toggleLockedField(previousFields, key) };
  if (patch.locked_fields) lockedFields.value = patch.locked_fields;
  else metadataLocked.value = patch.metadata_locked;

  const saved = await lockStatus[key].run(async () => {
    const result = await api.updateGame(gameId, patch);
    if (!result.success) throw new Error(result.error || t("game.locks_tab.could_not_save_metadata_lock"));
  }, () => (isCurrentGame(gameId) ? toggleLock(key) : undefined));
  if (generation !== lockGeneration || !isCurrentGame(gameId)) return;
  if (!saved) {
    if (key === "metadata_locked") metadataLocked.value = previousMaster;
    else lockedFields.value = previousFields;
    return;
  }
  gamesStore.patch(gameId, patch);
  void loadGameSources(gameId);
  if (key === "metadata_locked" || key === "screenshots") void loadScreenshots();
};

const resetFieldToSource = async (field: LockableField) => {
  const gameId = props.game?.id;
  if (typeof gameId !== "number" || sourcesBusy.value || lockBusy.value) return;
  const guardReason = resetGuardReason(field);
  if (guardReason) {
    notifyError(guardReason);
    return;
  }
  const expectedSourceValue = sourceUserSet.value[field];
  sourcesBusy.value = true;
  try {
    const result = await api.resetGameFields(gameId, [field]);
    if (!result.success) {
      notifyError(result.error || t("game.locks_tab.could_not_reset_field"));
      return;
    }
    // Show the source value in the field at once, and take it as the saved
    // value, so the field does not save the old text again on blur.
    const formKey = field === "cover_image_path" ? "cover_image" : field;
    if (expectedSourceValue !== undefined && isDetailField(formKey)) {
      const nextVal = formKey === "engine" ? normalizeEngine(expectedSourceValue) : expectedSourceValue;
      formSetters[formKey](nextVal);
      setBaseline(formKey, nextVal);
    }
    // The API call already sent the library refresh (partial when it named the game).
    await loadGameSources(gameId);
    if (result.changed && result.previous) {
      const previous = result.previous;
      notifyUndo(t("game.locks_tab.reset_to_source_value", { reset_field: resetFieldLabel(field) }), () =>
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
const runJapaneseLocale = ref(false);
const runWayland = ref(false);
const displayServer = ref<GameDisplayServer>("default");
const globalDisplayServer = ref<DisplayServer>("auto");
const displayOptions = computed(() => gameDisplayServerOptions(globalDisplayServer.value));
const displayServerNote = computed(() => gamescopeOn.value
  ? t("game.compatibility.gamescope_decides_the_display_server")
  : platformCapabilities.value.gaming_mode ? t("game.compatibility.steam_gaming_mode_decides") : "");
const autoInjectCe = ref(false);
const customPrefix = ref("");
const protonVersion = ref("");
const launchMode = ref<LaunchMode>("auto");
// EasyRPG Player for RPG Maker 2000/2003 games: "" host default, "on", "off".
const easyrpgMode = ref<EasyRpgMode>("");
const easyrpgStatus = ref<EasyRpgStatus | null>(null);
// RPG Maker Linux runner: scripts at start and the NW.js version, both "" for the default.
const runnerScripts = ref("");
const nwjsVersion = ref("");
// The default target's own mode. On Linux each target can have one; without it, it follows Runtime mode.
const defaultLaunchMode = ref<TargetLaunchMode>("");
const targetMode = (ownMode: unknown): LaunchMode =>
  effectiveLaunchMode(launchMode.value, ownMode, platformCapabilities.value.platform);
const defaultMode = computed(() => targetMode(defaultLaunchMode.value));
// Every executable of the game with the mode it starts with, the default first.
const modeTargets = computed(() => [
  { path: exePath.value, launchMode: defaultMode.value },
  ...launchTargets.value.map((target) => ({ path: target.exe_path, launchMode: targetMode(target.launch_mode) })),
]);
// Which player the default target opens in, as the launcher will resolve it.
const resolvedPlayer = computed(() =>
  resolveWebPlayer(exePath.value, defaultMode.value, htmlPlayer.value, htmlBuiltinDefault.value, platformCapabilities.value.platform),
);
// "Opens in" applies to any HTML launch target, default or additional.
const htmlTarget = computed(() => modeTargets.value.find((target) => isHtmlTarget(target.path)));
const resolvedHtmlPlayer = computed(() =>
  resolveWebPlayer(htmlTarget.value?.path ?? "", htmlTarget.value?.launchMode, htmlPlayer.value, htmlBuiltinDefault.value, platformCapabilities.value.platform),
);
const platformCapabilities = ref<PlatformCapabilities>({
  ...CONSERVATIVE_PLATFORM_CAPABILITIES,
});
const useCustomPrefix = ref(false);
// What the RPG Maker Linux runner can do for this game depends on how each target starts.
const runnerOptionsRequest = computed(() => ({
  targets: modeTargets.value.map((target) => ({ exe_path: target.path, launch_mode: target.launchMode })),
  auto_inject_ce: autoInjectCe.value,
  custom_prefix: useCustomPrefix.value ? customPrefix.value : "",
  proton_version: protonVersion.value,
  sandboxed: sandboxEnabled.value,
}));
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
const versionWarnings = ref<Record<number, string>>({});
watch(launchTargets, async (targets, _, onCleanup) => {
  let stale = false;
  onCleanup(() => { stale = true; });
  versionWarnings.value = {};
  if (!props.game || !targets.some(isVersionLaunchTarget)) return;
  const plan = await api.planGameUninstall([props.game.id]);
  if (!stale) versionWarnings.value = Object.fromEntries((plan.games?.[0]?.versions ?? []).map(v => [v.target_id, v.nested || ""]));
});
const newTargetLabel = ref("");
const newTargetPath = ref("");
const newTargetVersion = ref("");
const newTargetDetectedRoot = ref("");
const showAddLaunchTarget = ref(false);
const editingTargetId = ref<number | null>(null);
const editTargetLabel = ref("");
const editTargetPath = ref("");
const editTargetVersion = ref("");
const editTargetLaunchMode = ref<TargetLaunchMode>("");
const defaultLaunchModeDraft = ref<TargetLaunchMode>("");
const editTargetDetectedRoot = ref("");
const loadingLaunchTargets = ref(false);
const savingTargetId = ref<number | null>(null);
const deletingTargetId = ref<number | null>(null);
const addingLaunchTarget = ref(false);
const reorderingLaunchTargets = ref(false);
let newRootDetectSeq = 0;
let editRootDetectSeq = 0;

const groupedLaunchTargets = computed(() => splitLaunchTargets(launchTargets.value));
// Parts and versions have folders of their own; the user cannot order them.
const installedLaunchTargets = computed(() => [...groupedLaunchTargets.value.parts, ...groupedLaunchTargets.value.versions]);
const holdsParts = computed(() => groupedLaunchTargets.value.parts.length > 0);
// The default can be an older part: then the installed version belongs to another one.
const defaultTargetVersion = computed(() => {
  const own = props.game?.default_target_version;
  return own === undefined || own === (props.game?.version ?? "").trim() ? version.value : own;
});
const defaultPartVersion = computed(() => holdsParts.value ? partVersionText(defaultLabel.value, defaultTargetVersion.value) : "");
const orderedLaunchTargets = computed(() => [
  ...installedLaunchTargets.value,
  ...groupedLaunchTargets.value.ordinary,
]);
const defaultTargetDisplayLabel = computed(() =>
  defaultTargetLabel({
    default_target_label: defaultLabel.value,
    version: defaultTargetVersion.value,
    launch_targets: launchTargets.value,
  }),
);
const editingTarget = computed(
  () => launchTargets.value.find((item) => item.id === editingTargetId.value) ?? null,
);
const showNewDetectedFolder = computed(
  () => Boolean(newTargetVersion.value.trim() && newTargetPath.value.trim() && newTargetDetectedRoot.value),
);
const showEditDetectedFolder = computed(() => {
  const target = editingTarget.value;
  if (!target) return false;
  const isVer = Boolean(editTargetVersion.value.trim()) || isVersionLaunchTarget(target);
  return isVer && Boolean(editTargetPath.value.trim() && editTargetDetectedRoot.value);
});
// Collections: each chip saves the membership at once.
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
// The styles that keep the open popover inside the dialog and the scroll area.
const popoverStyle = ref<Record<string, string>>({});
const popoverUp = ref(false);
function placeHeaderPopover() {
  const button = actionsOpen.value ? actionsButton.value : collectionsOpen.value ? collectionsButton.value : null;
  const panel = button?.parentElement?.querySelector<HTMLElement>(".header-popover");
  if (!button || !panel) return;
  const { up, maxHeight, transform } = placePopover(button, panel);
  popoverUp.value = up;
  popoverStyle.value = { maxHeight, transform };
}
useEventListener(window, "resize", placeHeaderPopover);
// A choice can change the size of the popover or move its button.
watch([collectionMembership, collectionOptions, collectionError], placeHeaderPopover, { flush: "post" });
function closePopover(kind: "actions" | "collections", focus = true) {
  if (kind === "actions") actionsOpen.value = false;
  else collectionsOpen.value = false;
  if (focus) void nextTick(() => (kind === "actions" ? actionsButton : collectionsButton).value?.focus());
}
function popoverKeydown(event: KeyboardEvent, kind: "actions" | "collections") {
  // With the menu closed, Escape on its button goes on and closes the dialog.
  if (!(kind === "actions" ? actionsOpen.value : collectionsOpen.value)) return;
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
  if (!opening) return;
  popoverStyle.value = {};
  popoverUp.value = false;
  void nextTick(async () => {
    placeHeaderPopover();
    // Focus moves once the popover is in place, so it does not scroll the header.
    await nextTick();
    if (kind === "collections") {
      collectionsContainer.value?.querySelector<HTMLElement>('[role="menuitem"], [role="menuitemcheckbox"]')?.focus();
      return;
    }
    // The first safe item takes focus, never Uninstall or Remove.
    const first = initialMoreMenuItem(moreItems.value);
    const menu = actionsContainer.value?.querySelector<HTMLElement>('[role="menu"]');
    (first ? menu?.querySelector<HTMLElement>(`[data-menu-id="${first.id}"]`) : menu)?.focus();
  });
}
// More menu: check for updates and the links that are not in the header, then the file actions.
const moreItems = computed<MoreMenuItem[]>(() => moreMenuItems({
  primaryPage: primaryPage.value,
  otherPages: otherThreadPages.value,
  canCheckUpdates: canCheckUpdates.value,
  checksOff: !!props.game?.update_checks_off,
  checkingUpdates: props.updateCheckState.running,
  update: updateReady.value ? { kind: updateAction.value, version: latestVersion.value } : undefined,
  hasFiles: !!props.game && isInstalled(props.game),
  folder: props.game ? gameFolder(props.game.exe_path || "") : "",
  deleting: deleting.value,
  moving: !!props.moving,
  copying: !!props.copying,
}));
const runMoreItem = (item: MoreMenuItem) => {
  if (item.disabled) return;
  const action = item.action;
  if (action.kind === "update") {
    void openUpdate();
    return;
  }
  // Move, Uninstall and Remove close the menu themselves; the others give focus back to More.
  if (action.kind === "toggle-checks") {
    closePopover("actions");
    if (props.game) void props.toggleUpdateChecks(props.game);
    return;
  }
  if (action.kind === "check-updates" || action.kind === "open" || action.kind === "copy" || action.kind === "open-folder") closePopover("actions");
  if (action.kind === "check-updates") requestUpdateCheck();
  else if (action.kind === "open-folder") void openGameFolder(action.path);
  else if (action.kind === "open") openInBrowser(action.url);
  else if (action.kind === "copy") void copyLink(action.url);
  else if (action.kind === "move") fileAction("move");
  else if (action.kind === "uninstall") fileAction("uninstall");
  else void deleteGame();
};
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

const deleting = ref(false);

const customStatuses = ref<string[]>([]);
const statuses = computed(() => getPlayStatusOptions([...customStatuses.value, playStatus.value]));
const runnerOptions = computed(() => protonVersion.value && !availableRunners.value.some((runner) => runner.path === protonVersion.value)
  ? [...availableRunners.value, { path: protonVersion.value, name: t("game.compatibility.runner_custom", { path: protonVersion.value }) }]
  : availableRunners.value);
const isRm2kGame = computed(() => autoLaunchRuntime.value?.engine === "rm2k");
const easyrpgReasonNote = computed(() =>
  easyrpgReasonText(autoLaunchRuntime.value?.engine, autoLaunchRuntime.value?.reason),
);
const autoResolvedToRpgmakerLinux = computed(
  () =>
    defaultMode.value === "auto" &&
    autoLaunchRuntime.value?.runtime === "rpgmaker_linux",
);
// Visibility only: saved prefix/runner/CE values are untouched (see buildLaunchPayload).
const wineControlsVisibility = computed(() =>
  getAutoWineControlsVisibility({
    wineProtonSupported: platformCapabilities.value.wine_proton,
    targets: modeTargets.value,
    resolvedToRpgmakerLinux: autoResolvedToRpgmakerLinux.value,
    // The picker shows an engine it does not list as "Others": read the stored name then.
    rpgMaker: isRpgMakerEngine(
      engine.value === "Others" ? props.game?.engine : engine.value,
      autoLaunchRuntime.value?.engine ?? "",
    ),
  }),
);
const showWineProtonControls = computed(
  () => wineControlsVisibility.value.showWineControls,
);
const hideWineControlsForAuto = computed(
  () => !wineControlsVisibility.value.showWineControls,
);
const showCheatEngineRow = computed(
  () => platformCapabilities.value.cheat_engine_injection && !hideWineControlsForAuto.value,
);
// Help for the selected runtime mode only; the warnings below the select stay as they are.
const runtimeModeHint = computed(() => {
  if (platformCapabilities.value.platform === "windows")
    return launchMode.value === "auto" ? t("game.compatibility.auto_detect_launches_windows_games") : "";
  if (launchMode.value === "native") return t("game.compatibility.linux_native_runs_the_selected");
  if (launchMode.value === "rpgmaker_linux") return t("game.compatibility.rpgmaker_linux_runner_plays");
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
      items.push(t("game.compatibility.gamescope_options"));
  }
  if (caps.japanese_locale && runJapaneseLocale.value) items.push(t("game.compatibility.japanese_locale"));
  if (caps.wayland) {
    const displayChip = displayServerChip(displayServer.value, globalDisplayServer.value);
    if (displayChip && !displayServerNote.value) items.push(displayChip);
    if (runWayland.value) items.push(t("game.compatibility.xwayland_fixes"));
  }
  if (showCheatEngineRow.value && autoInjectCe.value) items.push(t("game.compatibility.cheat_engine"));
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
// Launch > Integrations (Steam, Custom tools, Launch commands) is collapsed;
// its summary says what is set. It opens for commands that wait for review.
const integrationsOpen = ref(false);
const companionToolsShown = ref<number | null>(null);
const launchCommandsUnderReview = computed(() => {
  const record = libraryGame.value ?? props.game;
  return !!record?.launch_commands_review && !!((record.pre_launch_command || "").trim() || (record.post_exit_command || "").trim());
});
watch(launchCommandsUnderReview, (review) => { if (review) integrationsOpen.value = true; }, { immediate: true });
const integrationsSummaryText = computed(() => {
  const record = libraryGame.value ?? props.game;
  return integrationsSummary({
    steamShown: showSteamGameControl(platformCapabilities.value.platform, steamState.value) ? !!steamState.value.marked : null,
    toolsShown: platformCapabilities.value.companion_tools ? companionToolsShown.value : null,
    beforeLaunch: record?.pre_launch_command || "",
    afterExit: record?.post_exit_command || "",
    commandsUnderReview: launchCommandsUnderReview.value,
  });
});
const onIntegrationsToggle = (event: Event) => {
  integrationsOpen.value = (event.target as HTMLDetailsElement).open;
};
const launchModeOptions = computed(() =>
  getLaunchModeOptions(
    platformCapabilities.value,
    rpgmakerLinuxRunnerAvailable.value,
    launchMode.value,
    launchMode.value === "auto" && autoResolvedToRpgmakerLinux.value,
  ),
);
const ownModesSupported = computed(() => platformCapabilities.value.platform === "linux");
const targetModeOptions = (ownMode: unknown) =>
  getTargetLaunchModeOptions(platformCapabilities.value, rpgmakerLinuxRunnerAvailable.value, launchMode.value, ownMode);
/** The badge of a target with its own mode, or "". */
const ownModeBadge = (ownMode: unknown): string => {
  const mode = ownModesSupported.value ? normalizeTargetLaunchMode(ownMode) : "";
  return mode ? launchModeLabel(mode) : "";
};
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
const needsSetup = computed(() => !exePath.value.trim());

// Play starts another launch target when the file of the default one is gone
// (core/game_launch.py), so only a game with no file at all is missing.
// Kept versions do not stand in for the default.
const missingExePath = ref("");
const exeMissing = computed(() => !!missingExePath.value && missingExePath.value === exePath.value.trim());
let exeCheckId = 0;
const checkExeExists = async () => {
  const request = ++exeCheckId;
  const path = exePath.value.trim();
  if (!isOpen.value || !path || props.isRunning) {
    if (!path || !isOpen.value) missingExePath.value = "";
    return;
  }
  const others = launchTargets.value.filter((target) => !isVersionLaunchTarget(target)).map((target) => target.exe_path);
  let found = false;
  try {
    for (const candidate of [path, ...others]) {
      const result = await api.checkPath(candidate, "file");
      if (request !== exeCheckId) return;
      // Only a clear "no" counts: without an answer the button stays Play.
      if (result?.ok !== false) { found = true; break; }
    }
  } catch (error) {
    console.warn("Could not check the executable", error);
    found = true;
  }
  if (request === exeCheckId) missingExePath.value = found ? "" : path;
};
// After the form took the values of the record ("post"), so it checks the path that shows.
watch(
  () => [isOpen.value, props.game?.id, props.game?.exe_path, props.isRunning, launchTargets.value] as const,
  () => { void checkExeExists(); },
  { immediate: true, flush: "post" },
);

const hasUpdate = computed(() => hasAvailableUpdate({
  exe_path: exePath.value.trim(),
  version: version.value,
  latest_version: latestVersion.value,
  skipped_version: skippedVersion.value,
  update_checks_off: !!props.game?.update_checks_off,
  play_status: playStatus.value,
}));
const updateSkipped = computed(() => isUpdateSkipped({
  exe_path: exePath.value,
  latest_version: latestVersion.value,
  skipped_version: skippedVersion.value,
}));

// "Up to date · checked 2 hours ago" beside the version. The times come from the
// game record, so the line follows each check; the clock only moves "ago".
const checkClock = ref(Date.now());
watch(isOpen, (open, _previous, onCleanup) => {
  if (!open) return;
  checkClock.value = Date.now();
  const timer = window.setInterval(() => { checkClock.value = Date.now(); }, 30_000);
  onCleanup(() => window.clearInterval(timer));
}, { immediate: true });
watch(() => [props.game?.update_checked_at, props.game?.update_check_failed_at], () => { checkClock.value = Date.now(); });
const checkLine = computed(() => gameCheckLine({
  installed: !needsSetup.value,
  canCheck: canCheckUpdates.value,
  checksOff: !!props.game?.update_checks_off,
  archived: isArchived({ play_status: playStatus.value }),
  version: version.value,
  latestVersion: latestVersion.value,
  skippedVersion: skippedVersion.value,
  checkedAt: props.game?.update_checked_at,
  failedAt: props.game?.update_check_failed_at,
}, checkClock.value));
const checkNowButton = useTemplateRef<HTMLButtonElement>("checkNowButton");
// A check that finds an update replaces the line: focus goes to the update menu.
watch(() => checkLine.value !== null, (shown) => {
  if (shown || !checkNowButton.value || document.activeElement !== checkNowButton.value) return;
  void nextTick(() => (updateMenu.value ?? actionsButton.value)?.focus());
});
// The line already says that a check runs and that it found nothing new; the
// status box then stays for screen readers only. It shows errors and new versions.
const checkStatusShown = computed(() =>
  props.updateCheckState.running
    ? checkLine.value === null
    : !!props.updateCheckState.message && (checkLine.value === null || props.updateCheckState.type === "error"));

const toggleSkippedVersion = async () => {
  const gameId = props.game?.id;
  if (gameId == null || savingSkip.value) return;
  const next = updateSkipped.value ? "" : latestVersion.value;
  savingSkip.value = true;
  try {
    const result = await api.updateGame(gameId, { skipped_version: next });
    if (!result.success) throw new Error(result.error || t("game.header.could_not_change_skipped_version"));
    if (props.game?.id === gameId) skippedVersion.value = next;
    notify(next ? t("game.header.skipping_version", { next }) : t("game.header.stopped_skipping_this_version"), "success", "", undefined, { key: `skip-version:${gameId}` });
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
const resumeChecks = async () => {
  const game = props.game;
  if (!game?.update_checks_off) return;
  await props.toggleUpdateChecks(game);
  await nextTick();
  if (props.game?.id === game.id && !props.game.update_checks_off) {
    (updateMenu.value ?? actionsButton.value)?.focus();
  }
};
const stopSkippingButton = useTemplateRef<HTMLButtonElement>("stopSkippingButton");
const updateMenu = ref<InstanceType<typeof MenuButton> | null>(null);

const sessions = ref<PlaySession[]>([]);
const versionEvents = ref<VersionEvent[]>([]);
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
    if (!result.success) throw new Error(result.error || t("game.could_not_load_play_sessions"));
    sessions.value = result.sessions || [];
    versionEvents.value = result.events || [];
  } catch (error) {
    if (requestId === journalRequestId) journalError.value = String(error);
  } finally {
    if (requestId === journalRequestId) loadingJournal.value = false;
  }
};
const journalGroups = computed(() =>
  buildJournalGroups(
    sessions.value,
    versionEvents.value,
    props.game
      ? {
          exe_path: props.game.exe_path,
          version: props.game.version,
          launch_targets: launchTargets.value,
        }
      : null,
  ),
);
const beforeJournal = computed(() => Math.max(0,
  (props.game?.playtime_seconds || 0) - sessions.value.reduce((sum, session) => sum + session.duration_seconds, 0),
));
const newestSessionId = computed(() => [...sessions.value]
  .sort(compareSessionsNewestFirst)[0]?.id);
const handleJournalTick = (event: Event) => {
  const detail = (event as CustomEvent<PlaytimeTickDetail>).detail;
  if (detail?.gameId === props.game?.id && isOpen.value && activeTab.value === "Journal") {
    void loadJournal();
  }
};
const handleJournalRefresh = (event: Event) => {
  if (!isOpen.value || activeTab.value !== "Journal" || props.game?.id == null) return;
  const detail = (event as CustomEvent<{ game_id?: number; gameIds?: number[] } | undefined>).detail;
  if (detail?.game_id != null && detail.game_id !== props.game.id) return;
  if (Array.isArray(detail?.gameIds) && !detail.gameIds.includes(props.game.id)) return;
  void loadJournal();
};

watch(() => [isOpen.value, props.game?.id, activeTab.value, props.isRunning] as const, ([open, , tab], previous) => {
  if (!open || props.game?.id !== previous?.[1]) {
    journalRequestId++;
    sessions.value = [];
    versionEvents.value = [];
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
    return "Others"; // i18n-ignore: a saved value
  }

  const match = ENGINE_OPTIONS.find(
    (option) => option.toLowerCase() === normalized,
  );
  return match || "Others"; // i18n-ignore: a saved value
};

const getEngineBadgeStyle = (value: EngineOption): string => {
  if (value === "Others") {
    return "background: var(--bg-overlay); border: 1px solid var(--border); color: var(--text-secondary)";
  }
  const rgb = ENGINE_HUES[value];
  // Solid, because the chip stands on the cover backdrop.
  return `background: color-mix(in srgb, rgb(${rgb}) 16%, var(--bg-surface)); border: 1px solid rgba(${rgb}, 0.36); color: color-mix(in srgb, rgb(${rgb}) 55%, var(--text-primary))`;
};

const selectedEngineStyle = computed(() => getEngineBadgeStyle(engine.value));

// The one rating Overview shows. It comes from the same source rows as the
// Sources list (primary first), so the card and the list never disagree, and
// the row that gives it does not repeat it.
const gameRating = computed(() =>
  shownRating(rawGameSources.value, {
    rating: pageRating.value,
    rating_count: pageRatingCount.value,
    rating_site: props.game?.rating_site ?? "",
    metadata_locked: metadataLocked.value,
    locked_fields: lockedFields.value,
  }),
);
const repeatsShownRating = (source: { site: string; externalId: string }) =>
  `${source.site}:${source.externalId}` === gameRating.value.sourceKey;
// What saving a catalog partner would add ("" when it adds nothing new).
// Only advertise suggestions from the current review with its approval revision.
const reviewedSuggestion = (source: { site: string; externalId: string }) =>
  sourceSummary.value?.suggestions?.find((item) =>
    item.site === source.site && item.external_id === source.externalId && item.revision,
  );
const sourceBenefitText = (source: { site: string; externalId: string; canAttach: boolean }) => {
  if (!source.canAttach) return "";
  const found = reviewedSuggestion(source);
  return found ? describeSuggestion(found.benefits, found.observed) : "";
};

// The rating adjusted for the review count only orders and filters the library,
// which shows it on the cards then, so it is not repeated here.
const ratingNote = computed(() => {
  const count = gameRating.value.ratingCount;
  return count ? tCount("game.overview.reviews", count, { count: formatNumber(count, undefined, "en-US") }) : "";
});

// Overview shows the game's description read-only, four lines at first.
// "Show more" shows only when the text is longer than that.
const synopsisText = computed(() => overview.value.trim());
const synopsisEl = useTemplateRef<HTMLElement>("synopsisEl");
const synopsisExpanded = ref(false);
const synopsisClamps = ref(false);
const measureSynopsis = () => {
  const el = synopsisEl.value;
  // A hidden tab has no size: measure again when the observer sees it.
  if (!el || synopsisExpanded.value || !el.clientHeight) return;
  synopsisClamps.value = el.scrollHeight > el.clientHeight + 1;
};
watch(synopsisEl, (el, _previous, onCleanup) => {
  if (!el || typeof ResizeObserver === "undefined") return;
  const observer = new ResizeObserver(measureSynopsis);
  observer.observe(el);
  onCleanup(() => observer.disconnect());
});
watch(synopsisText, () => {
  synopsisExpanded.value = false;
  synopsisClamps.value = false;
  void nextTick(measureSynopsis);
});

const ratingCategories = [
  { label: t("game.overview.graphics"), field: "rating_graphics", rating: ratingGraphics, icon: IconPaletteFilled },
  { label: t("game.overview.story"), field: "rating_story", rating: ratingStory, icon: IconBookFilled },
  { label: t("game.overview.fappability"), field: "rating_fappability", rating: ratingFappability, icon: IconFlameFilled },
  { label: t("game.overview.gameplay"), field: "rating_gameplay", rating: ratingGameplay, icon: IconDeviceGamepad2Filled },
] as const;

const personalRatingSummary = computed(() =>
  summarizePersonalRating({
    rating_graphics: ratingGraphics.value,
    rating_story: ratingStory.value,
    rating_fappability: ratingFappability.value,
    rating_gameplay: ratingGameplay.value,
  }),
);

const displayedDevStatus = computed(() =>
  resolveDisplayedDevelopmentStatus({
    development_status: developmentStatus.value,
    thread_completed: props.game?.thread_completed,
    thread_onhold: props.game?.thread_onhold,
    thread_abandoned: props.game?.thread_abandoned,
  }),
);

// The short facts at the top of Overview. The publisher is in the header line.
const facts = computed<DetailFact[]>(() => {
  const translation = parseTranslationStatus(translationStatus.value);
  return detailFacts({
    rating: { label: gameRating.value.label, value: gameRating.value.value, note: ratingNote.value },
    playtimeSeconds: props.game?.playtime_seconds,
    lastPlayed: dayText(props.game?.last_played),
    releaseDate: dayText(releaseDate.value),
    languages: language.value,
    translation: translation ? TRANSLATION_STATUS_LABELS[translation] : "",
    development: {
      value: displayedDevStatus.value?.label ?? "",
      note: displayedDevStatus.value?.attribution ?? "",
    },
    exeModified: executableModifiedAt.value ? executableModifiedDisplay.value : "",
    threadUpdated: threadMainPostEditedKnown.value ? threadMainPostEditedDisplay.value : "",
  });
});
const otherTitlesState = computed(() => {
  const count = aliasesText.value.split("\n").filter((line) => line.trim()).length;
  return [
    originalTitle.value.trim(),
    count ? tCountPlain("game.info.aliases_count", count) : "",
  ].filter(Boolean).join(" · ") || t("game.overview.not_set");
});

// Every field saves on its own: text fields on blur or Enter, switches,
// selects and lists as soon as they change (utils/gameDetailPending.ts). The
// keys match gameFormValues(), so a change from outside (an update install,
// a metadata fetch) can replace each field that the user is not editing.
// The custom prefix is stored only while its switch is on.
const effectivePrefix = computed<string>({
  get: () => (useCustomPrefix.value ? customPrefix.value : ""),
  set: (value) => { customPrefix.value = value; },
});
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
    links: siteLinks.value,
    personal_bookmarks: personalBookmarks.value,
    version: version.value,
    developer: developer.value,
    publisher: publisher.value,
    release_date: releaseDate.value,
    translation_status: translationStatus.value,
    development_status: developmentStatus.value,
    user_screenshots: userScreenshotsText.value,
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
    custom_prefix: effectivePrefix.value,
    proton_version: protonVersion.value,
    launch_mode: launchMode.value,
    easyrpg_mode: easyrpgMode.value,
    runner_scripts: runnerScripts.value,
    nwjs_version: nwjsVersion.value,
    collections: collectionMembership.value,
    progress: notes.value,
    note_links: noteLinks.value,
  });
const copyValue = <T,>(value: T): T => JSON.parse(JSON.stringify(value ?? null)) as T;
const sameValue = (a: unknown, b: unknown): boolean => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
// The last saved value of each field, in its form shape.
let savedFields: Partial<Record<PendingField, unknown>> = {};
const quickFields = (): Record<string, unknown> => ({
  play_status: playStatus.value,
  ownership: ownership.value,
  is_favorite: isFavorite.value ? 1 : 0,
  tags: tags.value.join(", "),
  rating_graphics: ratingGraphics.value,
  rating_story: ratingStory.value,
  rating_fappability: ratingFappability.value,
  rating_gameplay: ratingGameplay.value,
});
const savedQuickFields = ref<Record<string, unknown>>({});
// Ratings and tags save as they change and show their state next to their heading.
const ratingsStatus = useSaveStatus();
const tagsStatus = useSaveStatus();

watch(displayedCover, () => { coverImageFailed.value = false; });
// Wide covers fill the 16:9 frame; box art and square covers show whole.
const coverFit = ref<"cover" | "contain">("cover");
const onCoverLoad = (event: Event) => {
  const image = event.currentTarget;
  if (!(image instanceof HTMLImageElement)) return;
  coverFit.value = detailCoverFit(image.naturalWidth, image.naturalHeight);
  // A dropped cover is only a preview until "Use this cover".
  if (!droppedCover.value) loadedCover.value = { image, src: displayedCover.value };
};
// The header backdrop: only for the cover that shows now, so a failed or missing cover leaves the plain window color.
const loadedCover = shallowRef<LoadedCover | null>(null);
const backdropCover = computed(() =>
  hasCoverImage.value && loadedCover.value?.src === displayedCover.value ? loadedCover.value : null,
);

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
    if (!result.success) throw new Error(result.error || t("game.compatibility.could_not_update_steam_mark"));
  } catch (error) {
    // The bound value did not change, so Vue will not reset the switch itself.
    input.checked = !wanted;
    notifyError(error instanceof Error ? error.message : String(error));
  }
  await refreshSteamState();
};
watch(() => [isOpen.value, props.game?.id, activeTab.value, platformCapabilities.value.platform] as const, ([open, id, tab, platform], _previous, cleanup) => {
  if (!open || !id || tab !== "Launch" || platform !== "linux") return;
  // Reads status only: slows while the window is inactive (utils/polling.ts).
  const poller = startPoller(refreshSteamState, () => 3000);
  poller.runNow();
  cleanup(() => poller.stop());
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
const languageTags = computed(() => languageNames(language.value).map((name) => tagFilterLabel(LANGUAGE_TAG_PREFIX + name)));


// What a game record holds for each form field, keyed like formFields().
const gameFormValues = (g: GameRecord): Record<PendingField, unknown> => ({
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
  personal_bookmarks: (g.personal_bookmarks || []).map(item => ({ ...item })),
  version: g.version || "",
  developer: g.developer || "",
  publisher: g.publisher || "",
  release_date: g.release_date || "",
  translation_status: parseTranslationStatus(g.translation_status),
  development_status: parseDevelopmentStatus(g.development_status),
  user_screenshots: (g.user_screenshots || []).join("\n"),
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
  custom_prefix: g.custom_prefix || "",
  proton_version: g.proton_version || "",
  launch_mode: normalizeLaunchMode(g.launch_mode),
  easyrpg_mode: normalizeEasyrpgMode(g.easyrpg_mode),
  runner_scripts: normalizeRunnerScripts(g.runner_scripts),
  nwjs_version: normalizeNwjsVersion(g.nwjs_version),
  collections: [...(g.collections || [])],
  progress: g.progress || "",
  note_links: (g.note_links || []).map(link => ({ ...link })),
});

const formSetters: Record<PendingField, (value: unknown) => void> = {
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
  links: (v) => { siteLinks.value = v as (StoreLink | string)[]; newSitePage.value = ""; siteLinkClientError.value = ""; pendingBookmarkCandidate.value = null; },
  personal_bookmarks: (v) => { personalBookmarks.value = (v as PersonalBookmark[]).map(item => ({ ...item })); },
  version: (v) => { version.value = String(v); },
  developer: (v) => { developer.value = String(v); },
  publisher: (v) => { publisher.value = String(v); },
  release_date: (v) => { releaseDate.value = String(v); },
  translation_status: (v) => { translationStatus.value = parseTranslationStatus(v); },
  development_status: (v) => { developmentStatus.value = parseDevelopmentStatus(v); },
  user_screenshots: (v) => { userScreenshotsText.value = String(v); },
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
  // An empty stored prefix turns the switch off and keeps the typed path.
  custom_prefix: (v) => { const path = String(v ?? ""); if (path) customPrefix.value = path; useCustomPrefix.value = !!path; },
  proton_version: (v) => { protonVersion.value = String(v); },
  launch_mode: (v) => { launchMode.value = v as LaunchMode; },
  easyrpg_mode: (v) => { easyrpgMode.value = normalizeEasyrpgMode(v); },
  runner_scripts: (v) => { runnerScripts.value = normalizeRunnerScripts(v); },
  nwjs_version: (v) => { nwjsVersion.value = normalizeNwjsVersion(v); },
  collections: (v) => { collectionMembership.value = [...(v as string[])]; },
  progress: (v) => { notes.value = String(v); },
  note_links: (v) => { noteLinks.value = (v as NoteLink[]).map(link => ({ ...link })); },
};

const gameQuickValues = (g: GameRecord): Record<string, unknown> => ({
  play_status: normalizePlayStatus(g.play_status, g.status),
  ownership: gameOwnership(g),
  is_favorite: g.is_favorite ? 1 : 0,
  tags: parseGameTags(g.tags).join(", "),
  rating_graphics: g.rating_graphics || 0,
  rating_story: g.rating_story || 0,
  rating_fappability: g.rating_fappability || 0,
  rating_gameplay: g.rating_gameplay || 0,
});

const quickSetters: Record<string, (value: unknown) => void> = {
  play_status: (v) => { playStatus.value = v as PlayStatus; },
  ownership: (v) => { ownership.value = (v as GameOwnership) || "owned"; },
  is_favorite: (v) => { isFavorite.value = !!v; },
  tags: (v) => { tags.value = parseGameTags(String(v)); },
  rating_graphics: (v) => { ratingGraphics.value = Number(v) || 0; },
  rating_story: (v) => { ratingStory.value = Number(v) || 0; },
  rating_fappability: (v) => { ratingFappability.value = Number(v) || 0; },
  rating_gameplay: (v) => { ratingGameplay.value = Number(v) || 0; },
};

class FieldSaveError extends Error {}
/** The library game that already has the thread the user entered here. */
const threadOwner = ref<{ field: "f95_url" | "lc_url"; gameId: number; title: string } | null>(null);
const persistField = async (gameId: number, key: PendingField, value: unknown): Promise<UpdateGameResponse | undefined> => {
  if (key === "collections") {
    const result = await api.setGameCollections(gameId, value as string[]);
    if (!result || result.success === false) throw new FieldSaveError(result?.error || t("game.info.could_not_save_the_collections"));
    return undefined;
  }
  const fields: Record<string, unknown> =
    key === "cover_image" ? { cover_image_path: value }
    : key === "aliases" ? { aliases: parseAliasLines(String(value), props.game?.aliases) }
    : key === "external_links" ? { external_links: parseLinkLines(String(value)) }
    : key === "user_screenshots" ? { user_screenshots: parseUserScreenshotLines(String(value)) }
    : { [key]: value };
  const autoOwnFromWish =
    key === "exe_path" &&
    !String(savedFields.exe_path ?? "").trim() &&
    String(value ?? "").trim() !== "" &&
    ownership.value === "wishlist";
  if (autoOwnFromWish) {
    fields.ownership = "owned";
  }
  const result = await api.updateGame(gameId, fields);
  if (key === "f95_url" || key === "lc_url") {
    // Another library game has this thread: this file can become a part of it.
    threadOwner.value = result?.success === false && result.same_thread && typeof result.existing_game_id === "number" && exePath.value.trim() && isCurrentGame(gameId)
      ? { field: key, gameId: result.existing_game_id, title: result.existing_title || t("game.links_tab.that_game") }
      : null;
  }
  if (!result || result.success === false) throw new FieldSaveError(result?.error || t("game.info.could_not_save"));
  if (autoOwnFromWish && isCurrentGame(gameId)) {
    ownership.value = "owned";
    savedQuickFields.value.ownership = "owned";
  }
  if (key === "user_screenshots" && isCurrentGame(gameId)) {
    void loadScreenshots();
  }
  if (key === "cover_image" && isCurrentGame(gameId)) {
    temporaryCoverLink.value = result.cover_link_temporary ? String(value) : "";
  }
  return result;
};

type TextRule = {
  value: Ref<string>;
  /** The form of the value that is saved and then shown. */
  normalize?: (value: string) => string;
  /** Why the value cannot be saved, or "". */
  validate?: (value: string) => string;
};
const trimmed = (value: string) => value.trim();
const TEXT_RULES: Record<TextField, TextRule> = {
  title: { value: title, normalize: trimmed, validate: (v) => (v.trim() ? "" : t("game.info.enter_a_title")) },
  // Clearing the executable marks the game as Not installed while keeping its ownership.
  exe_path: { value: exePath, normalize: trimmed },
  command_line_args: { value: commandLineArgs },
  custom_prefix: { value: effectivePrefix },
  gamescope_resolution: {
    value: gamescopeResolution,
    normalize: (v) => (v.trim() ? normalizeResolution(v) : ""),
    validate: (v) => (gamescopeOn.value ? resolutionError(v) : ""),
  },
  gamescope_args: { value: gamescopeArgs, normalize: trimmed, validate: (v) => (gamescopeOn.value ? argsError(v) : "") },
  version: { value: version },
  finished_version: { value: finishedVersion },
  developer: { value: developer, normalize: trimmed },
  publisher: { value: publisher, normalize: trimmed, validate: publisherError },
  release_date: { value: releaseDate, normalize: trimmed, validate: releaseDateError },
  user_screenshots: {
    value: userScreenshotsText,
    normalize: (v) => parseUserScreenshotLines(v).join("\n"),
    validate: userScreenshotLinesError,
  },
  overview: { value: overview, normalize: trimmed },
  original_title: { value: originalTitle, normalize: trimmed },
  aliases: { value: aliasesText, normalize: (v) => parseAliasLines(v, props.game?.aliases).join("\n") },
  language: { value: language, normalize: trimmed },
  external_links: { value: linksText, normalize: (v) => parseLinkLines(v).join("\n"), validate: linkLinesError },
  f95_url: { value: f95Url, normalize: trimmed },
  lc_url: {
    value: lcUrl,
    normalize: (v) => (v.trim() ? normalizeLcThreadUrl(v) : ""),
    validate: (v) => (v.trim() && !normalizeLcThreadUrl(v) ? t("game.info.enter_a_lewdcorner_thread_url") : ""),
  },
  cover_image: {
    value: coverImage,
    normalize: (v) => {
      const cover = coverText(v);
      return cover.kind === "link" ? cover.link : cover.kind === "empty" ? "" : v;
    },
    // A path that an older wLib stored stays until the user changes it.
    validate: (v) => (coverText(v).kind === "other" && v !== savedFields.cover_image ? t("game.message.cover_link_not_valid") : ""),
  },
  progress: { value: notes },
};

const makeTextSaver = (key: TextField) => {
  const rule = TEXT_RULES[key];
  return useFieldAutosave<string>({
    value: rule.value,
    ...(rule.validate ? { validate: rule.validate } : {}),
    enabled: () => isOpen.value && typeof props.game?.id === "number",
    save: async (raw) => {
      const gameId = props.game?.id;
      if (typeof gameId !== "number") throw new FieldSaveError(t("game.info.game_was_not_found"));
      let next = rule.normalize ? rule.normalize(raw) : raw;
      const cover = key === "cover_image" ? coverText(raw) : null;
      if (cover?.kind === "path") {
        await saveCoverFile(gameId, cover.path);
        next = String(savedFields.cover_image ?? "");
      } else {
        await persistField(gameId, key, next);
      }
      if (isCurrentGame(gameId)) {
        if (rule.value.value === raw && next !== raw) rule.value.value = next;
        setBaseline(key, next);
      }
      return next;
    },
  });
};
const textSavers = Object.fromEntries(TEXT_FIELDS.map((key) => [key, makeTextSaver(key)])) as Record<TextField, ReturnType<typeof makeTextSaver>>;
const instantStatus = Object.fromEntries(INSTANT_FIELDS.map((key) => [key, useSaveStatus()])) as Record<InstantField, ReturnType<typeof useSaveStatus>>;

// Take a value as saved: the field does not save it again, and a refresh
// from outside may replace it.
function setBaseline(key: PendingField, value: unknown) {
  savedFields[key] = copyValue(value);
  if (isTextField(key)) textSavers[key].resetSaved(String(value ?? ""));
}

const commitText = (key: TextField) => { void textSavers[key].commit(); };

const addToThreadOwner = async () => {
  const owner = threadOwner.value;
  const ownId = props.game?.id;
  if (!owner || typeof ownId !== "number") return;
  const ownTitle = title.value;
  const name = await offerGamePart({ gameId: owner.gameId, title: owner.title, exePath: exePath.value.trim(), version: version.value });
  if (name === null) return;
  if (isCurrentGame(ownId)) {
    // This game keeps no link: the thread belongs to the other one.
    threadOwner.value = null;
    TEXT_RULES[owner.field].value.value = String(savedFields[owner.field] ?? "");
    commitText(owner.field);
  }
  notify(t("game.info.is_now_a_part", { name, title: owner.title, own_title: ownTitle }), "success");
};

const LIST_FIELDS: ReadonlySet<InstantField> = new Set(["links", "personal_bookmarks", "collections", "note_links"]);
/**
 * Save a switch, select or list at once. Resolves false when the save failed:
 * the field shows why and goes back to its saved value.
 */
const saveInstantField = async (key: InstantField): Promise<boolean> => {
  const gameId = props.game?.id;
  if (typeof gameId !== "number" || !isOpen.value) return false;
  const value = copyValue(formFields()[key]);
  // "Try again" puts the choice back and saves it. The lists have their own way back:
  // a failed add returns the text to its field.
  const again = LIST_FIELDS.has(key) ? null : () => {
    if (!isCurrentGame(gameId)) return false;
    formSetters[key](copyValue(value));
    return saveInstantField(key);
  };
  const ok = await instantStatus[key].run(() => persistField(gameId, key, value), again);
  if (!isCurrentGame(gameId)) return ok;
  if (ok) setBaseline(key, value);
  else if (sameValue(formFields()[key], value)) formSetters[key](copyValue(savedFields[key]));
  return ok;
};

// The save state of a field for FieldSaveFeedback. "Saving…" and "Saved" show
// in the label row; an error shows under the control.
type FieldFeedback = { state: FieldSaveState; error: string; retry?: SaveRetry };
const feedbackOf = (key: PendingField): FieldFeedback => {
  const saver = isTextField(key) ? textSavers[key] : instantStatus[key];
  return { state: saver.state.value, error: saver.error.value, retry: saver.retry.value };
};
// The error stays under the control while the save runs again.
const hasError = (key: PendingField): boolean => {
  const { state, error } = feedbackOf(key);
  return state === "error" || (state === "saving" && !!error);
};
const statusOf = (key: PendingField): FieldFeedback => (hasError(key) ? { state: "idle", error: "" } : feedbackOf(key));
const invalidAttr = (key: PendingField): "true" | undefined => (hasError(key) ? "true" : undefined);

// A new game: its loaded values are the saved ones, and no old state shows.
const resetFieldSaves = () => {
  threadOwner.value = null;
  savedFields = copyValue(formFields());
  for (const key of TEXT_FIELDS) {
    const saver = textSavers[key];
    saver.resetSaved(String(savedFields[key] ?? ""));
    saver.state.value = "idle";
    saver.error.value = "";
    saver.retry.value = null;
  }
  for (const key of INSTANT_FIELDS) instantStatus[key].clear();
  ratingsStatus.clear();
  tagsStatus.clear();
};

// The game changed behind the open modal (an update install rewrote its
// version and executable, a metadata fetch filled it in, or a field save
// reloaded the library). Take the new value for every field the user is not
// editing, so Play uses current values; a field with an edit keeps it.
const refreshUntouchedFields = (g: GameRecord) => {
  const current = formFields();
  for (const [key, value] of Object.entries(gameFormValues(g)) as [PendingField, unknown][]) {
    const saved = savedFields[key];
    if (!sameValue(current[key], saved) || sameValue(value, saved)) continue;
    formSetters[key](value);
    setBaseline(key, value);
  }
  const quickCurrent = quickFields();
  const quickBaseline = { ...savedQuickFields.value };
  for (const [key, value] of Object.entries(gameQuickValues(g))) {
    if (!sameValue(quickCurrent[key], quickBaseline[key]) || sameValue(value, quickBaseline[key])) continue;
    quickSetters[key]?.(value);
    quickBaseline[key] = value;
  }
  savedQuickFields.value = quickBaseline;
  if (!lockBusy.value) {
    metadataLocked.value = coerceMetadataLocked(g.metadata_locked);
    lockedFields.value = normalizeLockedFields(g.locked_fields);
  }
};

watch(
  () => [isOpen.value, props.game?.id] as const,
  ([open, id]) => {
    if (droppedCover.value && (!open || droppedCover.value.gameId !== id)) cancelDroppedCover();
    droppedCoverError.value = "";
  },
);

watch(
  () => [isOpen.value, props.game] as const,
  ([isOpen, g]) => {
    if (isOpen && g && typeof g.id === "number") {
      localCoverUrl.value = g.cover_local_url || "";
      localCoverName.value = g.cover_local || "";
      cachedCover.value = { url: g.cover_cache_url || "", source: g.cover_image_path || "" };
      temporaryCoverLink.value = g.cover_link_temporary ? g.cover_image_path || "" : "";
      if (g.id !== lastSyncedId.value) {
        lastSyncedId.value = g.id;
        coverError.value = "";
        coverImageFailed.value = false;
        title.value = g.title || "";
        exePath.value = g.exe_path || "";
        defaultLabel.value = g.default_target_label || "";
        defaultLaunchMode.value = normalizeTargetLaunchMode(g.default_launch_mode);
        editingDefaultLabel.value = false;
        f95Url.value = g.f95_url || "";
        lcUrl.value = g.lc_url || "";
        siteLinks.value = [...(g.links || [])];
        newSitePage.value = "";
        siteLinkClientError.value = "";
        personalBookmarks.value = (g.personal_bookmarks || []).map(item => ({ ...item }));
        pendingBookmarkCandidate.value = null;
        pendingBookmarkLabel.value = "";
        pendingBookmarkError.value = "";
        newBookmarkUrl.value = "";
        newBookmarkLabel.value = "";
        newBookmarkError.value = "";
        editingBookmarkIndex.value = null;
        editBookmarkLabel.value = "";
        editBookmarkUrl.value = "";
        editBookmarkError.value = "";
        version.value = g.version || "";
        developer.value = g.developer || "";
        publisher.value = g.publisher || "";
        releaseDate.value = g.release_date || "";
        translationStatus.value = parseTranslationStatus(g.translation_status);
        developmentStatus.value = parseDevelopmentStatus(g.development_status);
        userScreenshotsText.value = (g.user_screenshots || []).join("\n");
        overview.value = g.overview || "";
        originalTitle.value = g.original_title || "";
        aliasesText.value = (g.aliases || []).join("\n");
        language.value = g.language || "";
        linksText.value = (g.external_links || []).join("\n");
        finishedVersion.value = g.finished_version || "";
        commandLineArgs.value = g.command_line_args || "";
        coverImage.value = g.cover_image_path || g.cover_image || "";
        playStatus.value = normalizePlayStatus(g.play_status, g.status);
        ownership.value = gameOwnership(g);
        isFavorite.value = !!g.is_favorite;
        metadataLocked.value = coerceMetadataLocked(g.metadata_locked);
        lockedFields.value = normalizeLockedFields(g.locked_fields);
        clearLockStates();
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
        runnerScripts.value = normalizeRunnerScripts(g.runner_scripts);
        nwjsVersion.value = normalizeNwjsVersion(g.nwjs_version);
        useCustomPrefix.value = !!g.custom_prefix;
        activeTab.value = props.initialTab === "Launch commands" ? "Launch" : props.initialTab ?? "Overview"; // i18n-ignore: ids of tabs
        integrationsOpen.value = props.initialTab === "Launch commands" || launchCommandsUnderReview.value;
        companionToolsShown.value = null;
        if (props.initialTab === "Launch commands") {
          void nextTick(() => modalRef.value?.querySelector<HTMLElement>('[data-testid="launch-integrations"]')?.scrollIntoView({ block: "start" }));
        }
        notes.value = g.progress || "";
        noteLinks.value = (g.note_links || []).map(link => ({ ...link }));
        newNoteLinkUrl.value = "";
        newNoteLinkLabel.value = "";
        noteLinkError.value = "";
        notesEditing.value = false;
        newTag.value = "";
        tagsEditing.value = false;
        otherTitlesOpen.value = false;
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
        resetFieldSaves();
        savedQuickFields.value = quickFields();
        lightboxIndex.value = null;
      } else {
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
      // RPG Maker runner status; it must not delay the Cheat Engine check.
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
          error: t("game.window.rpgmaker_linux_runner_is_unavailable"),
        });
      }
    } else {
      executableModifiedRequestId.value++;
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

// An update that installs new files makes the default follow the game again.
watch(
  () => props.game?.default_launch_mode,
  (mode) => {
    if (isOpen.value) defaultLaunchMode.value = normalizeTargetLaunchMode(mode);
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
// The switch saves the prefix path at once (an empty path when it is off).
const onCustomPrefixToggle = () => {
  if (useCustomPrefix.value) void loadAvailableRunners();
  commitText("custom_prefix");
};

const handleOutsideClick = (event: MouseEvent) => {
  const target = event.target;
  if (!(target instanceof Node)) return;
  if (actionsOpen.value && !actionsContainer.value?.contains(target)) closePopover("actions");
  if (collectionsOpen.value && !collectionsContainer.value?.contains(target)) closePopover("collections");
};

onMounted(() => {
  onWebviewReady(() => { void loadTagColors().catch(console.error); });
});
useEventListener(document, "mousedown", handleOutsideClick);
// The user can bring the file back in another window: a connected drive, a restored folder.
useEventListener(window, "focus", () => { if (isOpen.value) void checkExeExists(); });
useEventListener(window, "wlib-playtime-tick", handleJournalTick);
useEventListener(window, "wlib-refresh-library", handleJournalRefresh);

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
  if (!isOpen.value || defaultMode.value !== "auto") {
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
  [isOpen, () => platformCapabilities.value.rpgmaker_linux, defaultMode, rpgmakerLinuxRunnerAvailable],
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

const openGameFolder = async (path: string) => {
  try {
    const result = await api.openFolder(path);
    if (!result.success) notifyError(result.error || t("game.window.could_not_open_the_game"));
  } catch (error) {
    notifyError(String(error));
  }
};

const openSandboxFolder = async () => {
  if (!props.game) return;
  const result = await api.openGameSandboxFolder(props.game.id);
  if (!result.success) notifyError(result.error || t("game.window.could_not_open_sandbox_folder"));
};

const openWebPlayerExportsFolder = async () => {
  if (!props.game) return;
  try {
    const result = await api.openWebPlayerExportsFolder(props.game.id);
    if (!result.success) notifyError(result.error || t("game.window.could_not_open_exports_folder"));
  } catch {
    notifyError(t("game.window.could_not_open_exports_folder"));
  }
};

const close = () => {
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

// Save every field that still holds an edit (the focused one, a typed site
// link), then list the fields that are not saved.
const saveOpenFields = async (): Promise<UnsavedField[]> => {
  await Promise.all(TEXT_FIELDS.map((key) => textSavers[key].commit()));
  if (newSitePage.value.trim() && !pendingBookmarkCandidate.value) await addSitePage();
  const unsaved: UnsavedField[] = TEXT_FIELDS
    .filter((key) => textSavers[key].state.value === "error")
    .map((key) => ({ field: key, invalid: !!TEXT_RULES[key].validate?.(TEXT_RULES[key].value.value) }));
  if (newSitePage.value.trim() && !pendingBookmarkCandidate.value) unsaved.push({ field: "links", invalid: !!siteLinkClientError.value });
  if (editingBookmarkIndex.value !== null || pendingBookmarkCandidate.value || newBookmarkUrl.value.trim() || newBookmarkLabel.value.trim()) {
    unsaved.push({ field: "personal_bookmarks", invalid: !!(editBookmarkError.value || pendingBookmarkError.value || newBookmarkError.value) });
  }
  return unsaved;
};

// True when every field is saved, or the user chose to close without the ones
// that could not be saved.
const settleFields = async (): Promise<boolean> => {
  const unsaved = await saveOpenFields();
  if (!unsaved.length) return true;
  return confirmAction({
    title: t("game.window.settle_fields.title"),
    message: closePromptMessage(unsaved),
    confirmLabel: t("game.window.settle_fields.confirm_button"),
    cancelLabel: t("game.window.settle_fields.cancel_button"),
    danger: true,
  });
};

// Ctrl+S saves the open fields now and keeps the dialog open. Each field shows its
// own "Saved"; one toast gives the result, because the field may be out of view.
let savingNow = false;
const onDialogKeydown = (event: KeyboardEvent) => {
  if (isUpdateShortcut(event) && hasUpdate.value && modalStack[modalStack.length - 1]?.container.value === modalRef.value) {
    event.preventDefault();
    if (updateReady.value) void openUpdate();
    else notify(updateBlockedReason.value, "info");
    return;
  }
  if (!isSaveShortcut(event)) return;
  // The browser must not open its "Save page" dialog, even when a save already runs.
  event.preventDefault();
  if (savingNow || !isOpen.value) return;
  savingNow = true;
  void saveOpenFields()
    .then((unsaved) => {
      if (unsaved.length) notifyError(unsavedFieldsMessage(unsaved));
      else notify(t("game.window.all_changes_are_saved"), "success");
    })
    .finally(() => { savingNow = false; });
};

// "In this series": opening another game replaces this form.
const openSeriesGame = async (gameId: number) => {
  if (!(await settleFields())) return;
  emit("open-game", gameId);
};

// Every close that the user starts (X, backdrop, Esc, controller Back, another
// game) saves the open fields first. `force` closes without a question, after
// an action that ends work on this game (Remove, a confirmed Uninstall).
// `beforeClose` runs once the fields are saved; false keeps the dialog open.
let closing = false;
const requestClose = async (options: { force?: boolean; beforeClose?: () => Promise<boolean> } = {}): Promise<boolean> => {
  if (deleting.value || closing) return false;
  closing = true;
  try {
    if (options.force) await saveOpenFields();
    else if (!(await settleFields())) return false;
    if (options.beforeClose && !(await options.beforeClose())) return false;
  } finally {
    closing = false;
  }
  if (!isOpen.value) return true;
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
defineExpose({ requestClose, showTab, useDroppedCover });

// Navigation away from the library (a toast button, an extension request)
// would unmount this modal: save the open fields first, as closing does.
let removeLeaveGuard: (() => void) | null = null;
watch(
  () => isOpen.value,
  (open) => {
    removeLeaveGuard?.();
    removeLeaveGuard = open
      ? addLeaveGuard(settleFields)
      : null;
  },
  { immediate: true },
);
onBeforeUnmount(() => { removeLeaveGuard?.(); removeLeaveGuard = null; });

// Links that leave the modal for Settings save the open fields first, as closing does.
const closeAndNavigate = async (hash: string) => {
  if (!(await requestClose())) return;
  void sandboxRouter.push(hash);
};
// This game's in-app download, as a status that opens the Downloads page.
const downloadJob = computed(() => (props.game ? updateDownloads.jobFor(props.game.id) : undefined));
// The download that the update button follows; an older part is not the update.
const updateJob = computed(() => (props.game ? updateDownloads.updateJobFor(props.game.id) : undefined));
const downloadStatusText = computed(() => gameDownloadStatus(downloadJob.value));

const modalRef = useTemplateRef<HTMLElement>("modalRef");
const detailControllerHandlers: ControllerHandlers = {
  back: () => { if (actionsOpen.value) { closePopover("actions"); return true; } if (collectionsOpen.value) { closePopover("collections"); return true; } return false; },
  // X always does what the main footer button does, or says why it cannot.
  play: () => {
    if (footerMain.value.blockedReason) notify(footerMain.value.blockedReason, "info");
    else runFooterMain();
  },
  // Y opens the More menu (Check for updates, Move, Uninstall, links) from any
  // place in the dialog, so a controller user does not walk up to the header.
  search: () => togglePopover("actions"),
  prevTab: () => cycleControllerTab(-1),
  nextTab: () => cycleControllerTab(1),
  hints: () => [
    { button: "A", label: t("frame.controller.select") },
    { button: "B", label: t("frame.controller.back") },
    { button: "X", label: footerMain.value.label },
    { button: "Y", label: updateReady.value ? t("frame.controller.update_and_more") : t("frame.controller.more") },
    { button: "LB/RB", label: t("frame.controller.tabs") },
    ...(document.activeElement?.closest("[data-filter-link]") ? [{ button: t("game.window.menu"), label: t("frame.controller.options") }] : []),
  ],
};
useControllerActions(modalRef, detailControllerHandlers);
// In the source controls, left and right stay in one source row: a row's
// actions sit far to the right, so a position match could pick the summary
// buttons above instead.
const sourcesManageRef = useTemplateRef<HTMLElement>("sourcesManage");
useControllerActions(sourcesManageRef, {
  ...detailControllerHandlers,
  move: (direction) => {
    if (direction !== "left" && direction !== "right") return false;
    const active = document.activeElement;
    const row = active instanceof HTMLElement ? active.closest<HTMLElement>(".source-row") : null;
    if (!row || !active) return false;
    const inRow = focusCandidates(row);
    const next = inRow[inRow.indexOf(active as HTMLElement) + (direction === "right" ? 1 : -1)];
    if (!next) return false;
    next.focus({ preventScroll: true });
    next.scrollIntoView({ block: "nearest", inline: "nearest" });
    return true;
  },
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

// The developer, the engine badge and the tags lead to the games that share
// them. Their menu also offers Discover, and a tag's color.
const { menu: linkMenu, items: linkMenuItems, open: openLinkMenu, onKeydown: onLinkKeydown, linkOf, close: closeLinkMenu } = useFilterLinkMenu("library");
watch(() => (isOpen.value ? props.game?.id : undefined), closeLinkMenu);
const developerTarget = computed<FilterTarget>(() => ({ kind: "developer", value: developer.value.trim() }));
// The stored engine: the picker shows an engine it does not list as "Others".
const engineTarget = computed<FilterTarget>(() => ({ kind: "engine", value: (props.game?.engine ?? "").trim() }));
const tagTarget = (tag: string): FilterTarget => ({ kind: "tag", value: tag });
const TAG_MENU_ITEMS = [{ id: "set-color", label: t("game.window.set_color") }];
const followTarget = (target: FilterTarget) => emit("filter", { page: "library", target, values: [target.value] });
/** While the tags are edited, a click on a name does nothing. */
const followTag = (tag: string) => { if (!tagsEditing.value) followTarget(tagTarget(tag)); };
const tagNameButton = (event: Event) => {
  const pill = event.currentTarget as HTMLElement;
  return pill.querySelector<HTMLElement>(".tag-name-button") ?? pill;
};
function chooseLinkMenuItem(id: string): void {
  const open = linkMenu.value;
  if (!open) return;
  if (id === "set-color") { tagColorPicker.value = { tag: open.target.value, anchor: open.trigger }; return; }
  const link = linkOf(id);
  if (link) emit("filter", link);
}
// A record without a library id has no Saves tab: show Overview instead of an empty panel.
watch(detailTabs, (tabs) => {
  if (!tabs.includes(activeTab.value)) activeTab.value = "Overview";
});

// Header collapse. scrollTop and offsetHeight are both CSS pixels of the scroll box,
// so no toCssPx() conversion is needed at any interface scale.
const scrollBody = useTemplateRef<HTMLElement>("scrollBody");
const detailHeader = useTemplateRef<HTMLElement>("detailHeader");
const compactBar = useTemplateRef<HTMLElement>("compactBar");
const headerCompact = ref(false);
const detailScrollBehavior = (): ScrollBehavior =>
  document.documentElement.classList.contains("tv-mode") || document.documentElement.classList.contains("motion-off") || window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth";
// A scroll that stops part way through the collapse finishes it, so a strip of the
// full header never stays under the compact bar. Not while a pointer holds the
// scroll bar: the move would fight the drag.
let lastScrollTop = 0;
let scrollDirection: 1 | -1 = 1;
let settleTimer: number | undefined;
let scrollPointerHeld = false;
const settleHeader = () => {
  const body = scrollBody.value;
  if (!body || scrollPointerHeld) return;
  const top = headerSettleTop(body.scrollTop, detailHeader.value?.offsetHeight ?? 0, compactBar.value?.offsetHeight ?? 0, scrollDirection);
  if (top !== null) body.scrollTo({ top, behavior: detailScrollBehavior() });
};
const scheduleHeaderSettle = () => {
  window.clearTimeout(settleTimer);
  settleTimer = window.setTimeout(settleHeader, 150);
};
const onDetailScroll = () => {
  const scrollTop = scrollBody.value?.scrollTop ?? 0;
  if (scrollTop !== lastScrollTop) scrollDirection = scrollTop > lastScrollTop ? 1 : -1;
  lastScrollTop = scrollTop;
  const compact = isHeaderCompact(scrollTop);
  if (!compact && headerCompact.value && compactBar.value?.contains(document.activeElement)) {
    detailHeader.value?.querySelector<HTMLElement>("button:not(:disabled)")?.focus({ preventScroll: true });
  }
  if (compact !== headerCompact.value) headerCompact.value = compact;
  scheduleHeaderSettle();
};
useEventListener(window, "pointerup", () => {
  if (!scrollPointerHeld) return;
  scrollPointerHeld = false;
  scheduleHeaderSettle();
});
onBeforeUnmount(() => window.clearTimeout(settleTimer));
onBeforeUnmount(clearLockStates);
const scrollDetailToTop = () => {
  const body = scrollBody.value;
  if (!body) return;
  body.scrollTo({ top: 0, behavior: detailScrollBehavior() });
  // The compact bar hides at the top, so focus moves to the first control of the full header.
  detailHeader.value?.querySelector<HTMLElement>("button:not(:disabled)")?.focus({ preventScroll: true });
};
watch(() => props.game?.id, () => {
  headerCompact.value = false;
  scrollBody.value?.scrollTo(0, 0);
});
// The update check result shows in the header row, below More where the check
// starts. A collapsed header hides that row, so a toast gives the result then.
watch(() => props.updateCheckState.message, (message) => {
  if (!message || !isOpen.value || !headerCompact.value) return;
  if (props.updateCheckState.type === "error") notifyError(message);
  else notify(message, "success");
});

const selectTab = (tab: DetailTab) => {
  activeTab.value = tab;
  const body = scrollBody.value;
  if (body) body.scrollTop = scrollTopForTabChange(body.scrollTop, detailHeader.value?.offsetHeight ?? 0, compactBar.value?.offsetHeight ?? 0);
  // A narrow window or TV mode can make the tab list scroll sideways: keep the selected tab in view.
  void nextTick(() => {
    const list = modalRef.value?.querySelector<HTMLElement>(".detail-tabs");
    const button = list?.querySelector<HTMLElement>(`#game-detail-tab-${CSS.escape(tab)}`);
    if (!list || !button) return;
    // The sticky list is the offsetParent of its tabs, so offsetLeft is already relative to it.
    const tabLeft = button.offsetParent === list ? button.offsetLeft : button.offsetLeft - list.offsetLeft;
    const left = tabRevealScrollLeft(list.scrollLeft, list.clientWidth, tabLeft, button.offsetWidth);
    if (left !== list.scrollLeft) list.scrollTo({ left, behavior: detailScrollBehavior() });
  });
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
  () => isOpen.value && !!props.game && !migrateReviewOpen.value,
  // Escape (and controller Back) first leaves an Info section opened from
  // Overview, or closes Sources, focusing the control that opened it.
  () => {
    if (activeTab.value === "Info" && returnFromInfo()) return;
    else if (
      activeTab.value === "Overview" &&
      sourcesOpen.value &&
      !!document.activeElement?.closest("#detail-sources-manage")
    ) backOutOfSources();
    else void requestClose();
  },
  // Focus starts on the selected tab: Tab goes into its panel, Shift+Tab to the
  // header actions, and the arrow keys (or LB/RB) change the tab.
  // After the Migrate review closes, focus goes back to the Migrate button.
  () => takeMigrateOpener() ?? modalRef.value?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]'),
);

const saveQuickFields = async (
  fields: Record<string, unknown>,
): Promise<UpdateGameResponse | undefined> => {
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  try {
    const res = await api.updateGame(gameId, fields);
    if (res && res.success === false) {
      notifyError(t("game.error.failed_to_save", { reason: res.error || t("frame.unknown_error") }));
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
    notifyError(t("game.error.error_saving", { reason: String(e) }));
  }
};

// A backend-filled finished version (move to Completed) shows at once and is
// already saved.
const applyAutoFilledFinishedVersion = (value: string) => {
  finishedVersion.value = value;
  setBaseline("finished_version", value);
};

// Ratings and tags: a failed save shows next to them and puts back the saved value.
const saveQuickWithStatus = async (status: ReturnType<typeof useSaveStatus>, fields: Record<string, unknown>): Promise<boolean> => {
  const gameId = props.game?.id;
  if (typeof gameId !== "number") return false;
  const { tags_user_edited: _mark, ...baselineFields } = fields;
  const ok = await status.run(async () => {
    const res = await api.updateGame(gameId, fields);
    if (!res || res.success === false) throw new FieldSaveError(res?.error || t("game.header.could_not_save"));
  }, () => {
    if (!isCurrentGame(gameId)) return false;
    for (const [key, value] of Object.entries(baselineFields)) quickSetters[key]?.(value);
    return saveQuickWithStatus(status, fields);
  });
  if (!isCurrentGame(gameId)) return ok;
  if (ok) {
    Object.assign(savedQuickFields.value, baselineFields);
    return true;
  }
  const current = quickFields();
  for (const [key, value] of Object.entries(baselineFields)) {
    if (sameValue(current[key], value)) quickSetters[key]?.(savedQuickFields.value[key]);
  }
  return false;
};

const setOwnership = (value: string) => {
  const next = value as GameOwnership;
  if (ownership.value === next) return;
  ownership.value = next;
  void saveQuickFields({ ownership: next });
};
const ownershipMenuItems = computed<MenuButtonItem[]>(() =>
  OWNERSHIP_VALUES.map((value) => ({
    id: value,
    label: OWNERSHIP_LABELS[value],
    checked: ownership.value === value,
  })),
);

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

const creditLine = computed(() => [
  developerTarget.value.value ? t("game.header.by", { name: developerTarget.value.value }) : "",
  publisher.value ? t("game.header.published", { publisher: publisher.value }) : "",
].filter(Boolean).join(" · "));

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
const hasUnfinishedDownload = computed(() => !!updateJob.value && isUnfinished(updateJob.value));
// "Get mod from thread" on the Mods tab: the build picker lists only mods and extras.
const getModFromThread = () => {
  if (props.game && canDownloadUpdate.value) updateDownloads.open(props.game, null, "", "mod");
};
// Why "Download update" is off; "" when it is on. The footer says it in the same words.
const downloadBlockedReason = computed(() =>
  hasUnfinishedDownload.value ? downloadStatusText.value : props.isRunning ? t("game.header.stop_the_game_to_update") : "");
// A finished download that waits for the install. A torrent can still wait for
// the answer about seeding, which the Downloads page asks.
const needsSeedAnswer = computed(() => !!updateJob.value && awaitsSeedAnswer(updateJob.value));
const readyJob = computed(() =>
  updateJob.value?.state === "ready" && !needsSeedAnswer.value ? updateJob.value : undefined);
// The new version itself is downloaded: the update button installs it. An older one does not count.
const updateAction = computed<UpdateKind>(() => updateKind({
  canDownload: canDownloadUpdate.value,
  downloadReady: !!readyJob.value && jobHasVersion(readyJob.value, latestVersion.value),
}));
const updateBlockedReason = computed(() => (updateAction.value === "install" ? "" : downloadBlockedReason.value));
// An update that can start now: first in the More menu, and Alt+U opens it.
const updateReady = computed(() => hasUpdate.value && !updateBlockedReason.value);
// The text beside the update button. An unfinished download has its status
// button there, which is the reason too.
const updateHint = computed(() => {
  if (!hasUpdate.value) return "";
  if (updateBlockedReason.value) return hasUnfinishedDownload.value ? "" : updateBlockedReason.value;
  return updateKeepsText(enabledMods.value);
});
const updateMainTitle = computed(() => {
  if (updateBlockedReason.value) return updateBlockedReason.value;
  const action = {
    download: t("game.header.download_version_and_install", { latest_version: latestVersion.value }),
    "install-ready": t("game.header.install_the_downloaded_version_over", { latest_version: latestVersion.value }),
    install: t("game.header.install_the_new_version"),
  }[updateAction.value];
  return [action, updateModsNote(enabledMods.value), "(Alt+U)"].filter(Boolean).join(" ");
});
const gameChangelogTarget = computed(() => (props.game ? changelogTarget(props.game) : null));
const updateMenuItems = computed<MenuButtonItem[]>(() => [
  ...(gameChangelogTarget.value ? [{ id: "changelog", label: t("game.header.changelog"), icon: IconFileText }] : []),
  ...(updateAction.value === "install-ready" && canDownloadUpdate.value ? [{ id: "download", label: t("game.header.download_again"), icon: IconDownload }] : []),
  ...(updateAction.value === "install" ? [] : [{ id: "install", label: INSTALL_UPDATE_LABEL, icon: IconFileZip }]),
  { id: "skip", label: t("game.header.skip_version", { latest_version: latestVersion.value }), disabled: savingSkip.value },
]);
const runUpdateMain = () => {
  if (!props.game) return;
  if (updateAction.value === "install-ready") runFooterAction("install-ready");
  else if (updateAction.value === "download") runFooterAction("download");
  else runFooterAction("archive");
};
// From the More menu or Alt+U. An open popover closes first, so focus comes back
// to its button after the picker or the install dialog.
const openUpdate = async () => {
  if (actionsOpen.value) closePopover("actions");
  if (collectionsOpen.value) closePopover("collections");
  await nextTick();
  runUpdateMain();
};
const chooseUpdateMenuItem = async (id: string) => {
  if (!props.game) return;
  if (id === "changelog") {
    await nextTick();
    updateMenu.value?.focus();
    changelogOpen.value = true;
  } else if (id === "install") runFooterAction("archive");
  else if (id === "download") runFooterAction("download");
  else if (id === "skip") void toggleSkippedVersion();
};

const toggleFavorite = () => {
  isFavorite.value = !isFavorite.value;
  void saveQuickFields({ is_favorite: isFavorite.value ? 1 : 0 });
};

const setRating = (category: (typeof ratingCategories)[number], star: number) => {
  category.rating.value = star;
  void saveQuickWithStatus(ratingsStatus, { [category.field]: star });
};

// Each category is a radio group: screen readers hear the current value,
// and arrow keys, Home and End change it (no wrap past 1 or 5 stars).
const ratingGroupLabel = (category: (typeof ratingCategories)[number]) =>
  category.rating.value
    ? t(`game.rating.${category.field}.value`, { value: category.rating.value })
    : t(`game.rating.${category.field}.none`);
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
      commitText("exe_path");
    }
  } catch (e) {
    console.error("Failed to browse file", e);
    notifyError(t("game.error.error_browsing_file", { reason: String(e) }));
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
    console.error("Failed to load RPG Maker Linux runner status", e);
    rpgmakerLinuxRunnerAvailable.value = false;
    rpgmakerLinuxRunnerError.value = t("game.launch_tab.failed_to_check_rpgmaker_linux");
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
    notifyError(t("game.error.error_browsing_file", { reason: String(e) }));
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
    notifyError(t("game.error.error_browsing_file", { reason: String(e) }));
  }
};

const defaultLabelInput = useTemplateRef<HTMLInputElement>("defaultLabelInput");

const startEditDefaultTarget = () => {
  defaultLabelDraft.value = defaultLabel.value;
  defaultLaunchModeDraft.value = defaultLaunchMode.value;
  editingDefaultLabel.value = true;
  void nextTick(() => defaultLabelInput.value?.focus());
};

const cancelEditDefaultTarget = () => {
  editingDefaultLabel.value = false;
  defaultLabelDraft.value = "";
};

const saveDefaultTarget = async () => {
  if (savingDefaultLabel.value) return;
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  const label = defaultLabelDraft.value.trim();
  const mode = defaultLaunchModeDraft.value;
  savingDefaultLabel.value = true;
  try {
    const res = await api.updateGame(gameId, {
      default_target_label: label,
      ...(ownModesSupported.value ? { default_launch_mode: mode } : {}),
    });
    if (res && res.success === false) {
      notifyError(t("game.error.failed_to_save_the_default_target", { reason: res.error || t("frame.unknown_error") }));
      return;
    }
    if (isCurrentGame(gameId)) {
      defaultLabel.value = label;
      if (ownModesSupported.value) defaultLaunchMode.value = mode;
      cancelEditDefaultTarget();
    }
    emit("targets-changed");
  } catch (e) {
    console.error("Failed to save the default target", e);
    notifyError(t("game.error.error_saving_the_default_target", { reason: String(e) }));
  } finally {
    savingDefaultLabel.value = false;
  }
};

const refreshNewTargetDetectedRoot = async () => {
  const seq = ++newRootDetectSeq;
  const gameId = props.game?.id;
  const exe = newTargetPath.value.trim();
  const ver = newTargetVersion.value.trim();
  if (!showAddLaunchTarget.value || typeof gameId !== "number" || !exe || !ver) {
    newTargetDetectedRoot.value = "";
    return;
  }
  try {
    const res = await api.detectLaunchTargetRoot(gameId, exe, ver);
    if (seq !== newRootDetectSeq) return;
    newTargetDetectedRoot.value = res.success && res.install_root ? res.install_root : "";
  } catch {
    if (seq === newRootDetectSeq) newTargetDetectedRoot.value = "";
  }
};

const refreshEditTargetDetectedRoot = async () => {
  const seq = ++editRootDetectSeq;
  const gameId = props.game?.id;
  const target = editingTarget.value;
  const exe = editTargetPath.value.trim();
  const ver = editTargetVersion.value.trim();
  if (!target || typeof gameId !== "number" || !exe) {
    editTargetDetectedRoot.value = "";
    return;
  }
  const isVer = Boolean(ver) || isVersionLaunchTarget(target);
  if (!isVer) {
    editTargetDetectedRoot.value = "";
    return;
  }
  if (
    target.version_kind === "kept" &&
    target.install_root &&
    exe === target.exe_path
  ) {
    editTargetDetectedRoot.value = target.install_root;
    return;
  }
  try {
    const res = await api.detectLaunchTargetRoot(gameId, exe, ver);
    if (seq !== editRootDetectSeq) return;
    editTargetDetectedRoot.value = res.success && res.install_root ? res.install_root : "";
  } catch {
    if (seq === editRootDetectSeq) editTargetDetectedRoot.value = "";
  }
};

watch([showAddLaunchTarget, newTargetPath, newTargetVersion], () => {
  void refreshNewTargetDetectedRoot();
});

watch([editingTargetId, editTargetPath, editTargetVersion], () => {
  void refreshEditTargetDetectedRoot();
});

const startAddLaunchTarget = () => {
  editingTargetId.value = null;
  editTargetLabel.value = "";
  editTargetPath.value = "";
  editTargetVersion.value = "";
  editTargetDetectedRoot.value = "";
  newTargetVersion.value = "";
  newTargetDetectedRoot.value = "";
  showAddLaunchTarget.value = true;
};

const cancelAddLaunchTarget = () => {
  showAddLaunchTarget.value = false;
  newTargetLabel.value = "";
  newTargetPath.value = "";
  newTargetVersion.value = "";
  newTargetDetectedRoot.value = "";
};

const startEditLaunchTarget = (target: LaunchTarget) => {
  showAddLaunchTarget.value = false;
  editingTargetId.value = target.id;
  editTargetLabel.value = target.label;
  editTargetPath.value = target.exe_path;
  editTargetVersion.value = target.version ?? "";
  editTargetLaunchMode.value = normalizeTargetLaunchMode(target.launch_mode);
  editTargetDetectedRoot.value = target.install_root ?? "";
};

const cancelEditLaunchTarget = () => {
  editingTargetId.value = null;
  editTargetLabel.value = "";
  editTargetPath.value = "";
  editTargetVersion.value = "";
  editTargetDetectedRoot.value = "";
};

const addLaunchTarget = async () => {
  if (addingLaunchTarget.value) return;
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  const targetVersion = newTargetVersion.value.trim();
  const label = newTargetLabel.value.trim() || (targetVersion ? formatVersionTargetLabel(targetVersion) : "");
  const path = newTargetPath.value.trim();
  if (!label || !path) {
    notifyError(t("game.launch_tab.launch_target_label_and_executable"));
    return;
  }

  addingLaunchTarget.value = true;
  try {
    const res = await api.createLaunchTarget(
      gameId,
      label,
      path,
      launchTargets.value.length,
      targetVersion,
    );
    if (res && res.success === false) {
      notifyError(t("game.error.failed_to_add_launch_target", { reason: res.error || t("frame.unknown_error") }));
      return;
    }
    if (res.target && isCurrentGame(gameId)) {
      launchTargets.value = sortLaunchTargets([...launchTargets.value, res.target]);
      cancelAddLaunchTarget();
    }
    emit("targets-changed");
  } catch (e) {
    console.error("Failed to add launch target", e);
    notifyError(t("game.error.error_adding_launch_target", { reason: String(e) }));
  } finally {
    addingLaunchTarget.value = false;
  }
};

const saveLaunchTarget = async (target: LaunchTarget) => {
  if (savingTargetId.value !== null) return;
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  const targetVersion = editTargetVersion.value.trim();
  const label =
    editTargetLabel.value.trim() ||
    (!isPartLaunchTarget(target) && (targetVersion || isVersionLaunchTarget(target)) ? formatVersionTargetLabel(targetVersion) : "");
  const path = editTargetPath.value.trim();
  if (!label || !path) {
    notifyError(t("game.launch_tab.launch_target_label_and_executable"));
    return;
  }

  savingTargetId.value = target.id;
  try {
    const res = await api.updateLaunchTarget(target.id, {
      label,
      exe_path: path,
      sort_order: target.sort_order,
      version: targetVersion,
      ...(ownModesSupported.value ? { launch_mode: editTargetLaunchMode.value } : {}),
    });
    if (res && res.success === false) {
      notifyError(t("game.error.failed_to_save_launch_target", { reason: res.error || t("frame.unknown_error") }));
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
    notifyError(t("game.error.error_saving_launch_target", { reason: String(e) }));
  } finally {
    savingTargetId.value = null;
  }
};

// Marks a season or episode added earlier as a part, with the name in the form.
const markLaunchTargetPart = (target: LaunchTarget) => {
  const label = editTargetLabel.value.trim() || launchTargetDisplayLabel(target);
  void changeTargetKind(target, { version_kind: "part", label });
};
const changeTargetKind = async (target: LaunchTarget, fields: Parameters<typeof api.updateLaunchTarget>[1]) => {
  if (savingTargetId.value !== null) return;
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  savingTargetId.value = target.id;
  try {
    const res = await api.updateLaunchTarget(target.id, fields);
    if (res && res.success === false) {
      notifyError(t("game.error.failed_to_update_launch_target", { reason: res.error || t("frame.unknown_error") }));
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
    console.error("Failed to change the kind of a launch target", e);
    notifyError(t("game.error.error_updating_launch_target", { reason: String(e) }));
  } finally {
    savingTargetId.value = null;
  }
};

const applyVersionDefaultResult = (
  gameId: number,
  res: MakeVersionDefaultResponse,
) => {
  const nextTargets = sortLaunchTargets(res.targets || []);
  const nextExe = res.game?.exe_path;
  const nextVersion = res.game?.version;
  const nextDefaultLabel = res.game?.default_target_label;
  if (isCurrentGame(gameId)) {
    if (typeof nextExe === "string") {
      exePath.value = nextExe;
      setBaseline("exe_path", nextExe);
    }
    if (typeof nextVersion === "string") {
      version.value = nextVersion;
      setBaseline("version", nextVersion);
    }
    if (typeof nextDefaultLabel === "string") {
      defaultLabel.value = nextDefaultLabel;
    }
    if (res.game) defaultLaunchMode.value = normalizeTargetLaunchMode(res.game.default_launch_mode);
    launchTargets.value = nextTargets;
    cancelEditLaunchTarget();
    emit("targets-changed");
  }
};

const { makingDefaultTargetId, makeVersionTargetDefault } = useVersionDefault(applyVersionDefaultResult);

const closingUpdateTrial = ref(false);
const activeUpdateTrial = computed(() => {
  const id = props.game?.id;
  if (typeof id !== "number") return null;
  const fromStore = gamesStore.games.value.find((item) => item.id === id);
  return fromStore ? (fromStore.update_trial ?? null) : (props.game?.update_trial ?? null);
});
const updateTrialText = computed(() =>
  activeUpdateTrial.value ? updateTrialCardText(activeUpdateTrial.value) : null,
);
const updateTrialBusy = computed(
  () => closingUpdateTrial.value || makingDefaultTargetId.value !== null,
);

// An answer removes the card with its button: focus stays in the window. A refused answer keeps the button.
const focusAfterTrialAnswer = (testId: string) =>
  void focusIfLost(() => inDialog(`[data-testid="${testId}"]`) ?? inDialog("#game-detail-panel-Overview"));

const removeTrialOldVersion = () => {
  const trial = activeUpdateTrial.value;
  if (!trial || updateTrialBusy.value) return;
  fileAction("uninstall", trial.target_id);
};

const skipBrokenVersionAfterRollback = async (gameId: number, versionToSkip: string) => {
  try {
    const res = await api.updateGame(gameId, { skipped_version: versionToSkip });
    if (res && res.success === false) {
      notifyError(res.error || t("game.launch_tab.could_not_skip_this_version"));
      return;
    }
    gamesStore.patch(gameId, { skipped_version: versionToSkip });
    if (isCurrentGame(gameId)) {
      skippedVersion.value = versionToSkip;
    }
    notify(t("game.launch_tab.skipping_version", { version_to_skip: versionToSkip }), "success", "", undefined, { key: `skip-version:${gameId}` });
  } catch (error) {
    notifyError(t("game.error.could_not_skip_this_version", { reason: String(error) }));
  }
};

const rollbackTrialVersion = async () => {
  const trial = activeUpdateTrial.value;
  const currentGame = props.game;
  if (!trial || !currentGame || typeof currentGame.id !== "number" || updateTrialBusy.value) return;
  const gameId = currentGame.id;
  const fromStore = gamesStore.games.value.find((item) => item.id === gameId);
  const target =
    launchTargets.value.find((item) => item.id === trial.target_id) ||
    fromStore?.launch_targets?.find((item) => item.id === trial.target_id) ||
    currentGame.launch_targets?.find((item) => item.id === trial.target_id);
  if (!target) {
    notifyError(t("game.launch_tab.could_not_find_the_previous"));
    return;
  }
  const latestGame = fromStore ?? currentGame;
  const skipOffer = rollbackSkipCandidate(
    {
      latest_version: latestGame.latest_version,
      skipped_version: isCurrentGame(gameId) ? skippedVersion.value : latestGame.skipped_version,
      update_checks_off: latestGame.update_checks_off,
    },
    trial.version || version.value,
  );
  await makeVersionTargetDefault(
    target,
    null,
    skipOffer
      ? {
          action: {
            label: skipOffer.label,
            run: () => void skipBrokenVersionAfterRollback(gameId, skipOffer.version),
          },
        }
      : undefined,
  );
  if (isCurrentGame(gameId)) focusAfterTrialAnswer("update-trial-rollback");
};

const keepBothTrialVersions = async () => {
  const trial = activeUpdateTrial.value;
  const currentGame = props.game;
  if (!trial || !currentGame || typeof currentGame.id !== "number" || updateTrialBusy.value) return;
  const gameId = currentGame.id;
  closingUpdateTrial.value = true;
  try {
    const res = await api.closeUpdateTrial(gameId, trial.target_id);
    if (!res?.success) {
      notifyError(res?.error || t("game.launch_tab.could_not_keep_both_versions"));
      return;
    }
    gamesStore.patch(gameId, { update_trial: null });
  } catch (error) {
    notifyError(t("game.error.could_not_keep_both_versions", { reason: String(error) }));
  } finally {
    closingUpdateTrial.value = false;
    if (isCurrentGame(gameId)) focusAfterTrialAnswer("update-trial-keep-both");
  }
};

const deleteLaunchTarget = async (target: LaunchTarget) => {
  if (deletingTargetId.value !== null) return;
  const place = orderedLaunchTargets.value.findIndex((item) => item.id === target.id);
  let removed = false;
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  const file = await api.checkPath(target.exe_path, "file").catch(() => null);
  if (!isCurrentGame(gameId)) return;
  const text = forgetTargetText(target, {
    fileFound: file?.ok === true,
    canUninstall: isVersionLaunchTarget(target) && !versionWarnings.value[target.id],
  });
  if (!(await confirmAction({ ...text, confirmLabel: t("game.launch_tab.delete_launch_target.confirm_button") }))) return;
  deletingTargetId.value = target.id;
  try {
    const res = await api.deleteLaunchTarget(target.id);
    if (res && res.success === false) {
      notifyError(t("game.error.failed_to_remove_launch_target", { reason: res.error || t("frame.unknown_error") }));
      return;
    }
    if (isCurrentGame(gameId)) {
      launchTargets.value = launchTargets.value.filter((item) => item.id !== target.id);
      removed = true;
      if (editingTargetId.value === target.id) {
        cancelEditLaunchTarget();
      }
    }
    emit("targets-changed");
  } catch (e) {
    console.error("Failed to remove launch target", e);
    notifyError(t("game.error.error_removing_launch_target", { reason: String(e) }));
  } finally {
    deletingTargetId.value = null;
    if (removed) focusAfterRemove("launch-targets", place, ".launch-target-add-button");
  }
};

const moveOrdinaryLaunchTarget = async (ordinaryIndex: number, direction: -1 | 1) => {
  if (reorderingLaunchTargets.value) return;
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  const ordinary = [...groupedLaunchTargets.value.ordinary];
  const nextIndex = ordinaryIndex + direction;
  if (nextIndex < 0 || nextIndex >= ordinary.length) return;

  const [target] = ordinary.splice(ordinaryIndex, 1);
  if (!target) return;
  ordinary.splice(nextIndex, 0, target);
  const fullOrder = [...installedLaunchTargets.value, ...ordinary];
  launchTargets.value = fullOrder.map((item, sortOrder) => ({
    ...item,
    sort_order: sortOrder,
  }));

  reorderingLaunchTargets.value = true;
  try {
    const res = await api.reorderLaunchTargets(
      gameId,
      fullOrder.map((item) => item.id),
    );
    if (res && res.success === false) {
      notifyError(t("game.error.failed_to_reorder_launch_targets", { reason: res.error || t("frame.unknown_error") }));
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
    notifyError(t("game.error.error_reordering_launch_targets", { reason: String(e) }));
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
      commitText("custom_prefix");
    }
  } catch (e) {
    console.error("Failed to browse directory", e);
    if (isCurrentGame(gameId)) {
      notifyError(t("game.error.error_browsing_directory", { reason: String(e) }));
    }
  }
};

const installRtpsToPrefix = async () => {
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  notify(t("game.launch_tab.rpgmaker_runtime_files_rtp"));
  try {
    const res = await api.installRpgmakerRtp(useCustomPrefix.value ? customPrefix.value : "", protonVersion.value, gameId);
    if (!isCurrentGame(gameId)) return;
    if (res && res.success === false) {
      notifyError(t("game.error.could_not_install_the_rpg_maker_runtime_files", { reason: res.error || t("frame.unknown_error") }));
    }
  } catch (e) {
    console.error("Could not install the RPG Maker runtime files", e);
    if (isCurrentGame(gameId)) {
      notifyError(t("game.error.could_not_install_the_rpg_maker_runtime_files", { reason: String(e) }));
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
  void saveInstantField("collections");
};

// Creates the collection and adds this game to it.
const createModalCollection = async () => {
  if (collectionBusy.value) return;
  if (!props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  const requestId = ++collectionRequestId;
  const name = newCollectionName.value.trim();
  if (!name) {
    collectionError.value = t("game.header.enter_a_collection_name");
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
      collectionError.value = result.error || t("game.header.could_not_create_the_collection");
      return;
    }
    newCollectionName.value = "";
    collectionError.value = "";
    if (!gameInCollection(name)) {
      collectionMembership.value = [...collectionMembership.value, name];
      if (!(await saveInstantField("collections")) && isCurrentGame(gameId)) {
        collectionError.value = t("game.header.could_not_add_this_game", { name, reason: instantStatus.collections.error.value });
      }
    }
  } catch (e) {
    console.error("Failed to create collection", e);
    if (requestId === collectionRequestId && isCurrentGame(gameId)) {
      collectionError.value = t("game.error.error_creating_collection", { reason: String(e) });
    }
  } finally {
    collectionBusy.value = false;
  }
};

// "Remove from library" has an Undo toast and no dialog: save the open
// fields, close, then remove.
const deleteGame = async () => {
  if (!props.game || deleting.value) return;
  const game = props.game;
  actionsOpen.value = false;
  if (!(await requestClose({ force: true }))) return;
  emit("remove", game);
};

// Uninstall and Move open their dialog above this one. Focus moves to More
// first, so it comes back there when that dialog closes. The library closes
// this window after a confirmed uninstall; after a move it stays open.
const fileAction = (kind: "uninstall" | "move", targetId?: number) => {
  if (!props.game || deleting.value) return;
  const game = props.game;
  actionsOpen.value = false;
  actionsButton.value?.focus();
  if (kind === "uninstall") emit("uninstall", game, targetId);
  else emit("move", game);
};

// `launch_mode` stays the game's: the backend knows which target has its own.
const buildLaunchPayload = (targetPath: string, mode: LaunchMode): GameRecord | null => {
  if (props.game) {
    const usesWine = usesWineProtonControls(mode);
    const runtimeOverrides = resolveLaunchRuntimeOverrides({
      wineProtonSupported: platformCapabilities.value.wine_proton,
      usesWineProtonRuntime: usesWine,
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
        ? usesWine && !!autoInjectCe.value
        : !!props.game.auto_inject_ce,
      custom_prefix: runtimeOverrides.custom_prefix,
      proton_version: runtimeOverrides.proton_version,
      launch_mode: launchMode.value,
    };
  }
  return null;
};

const launchGame = () => {
  if (props.isRunning || props.backingUpSaves) return;
  const payload = buildLaunchPayload(exePath.value, defaultMode.value);
  if (payload) emit("launch", payload);
};

// The one main action of the footer: its button and controller X both run it.
const footerMain = computed(() => footerAction({
  backingUpSaves: !!props.backingUpSaves,
  installed: !needsSetup.value,
  running: !!props.isRunning,
  exeMissing: exeMissing.value,
  canDownload: canDownloadUpdate.value,
  downloadBlockedReason: needsSeedAnswer.value ? downloadStatusText.value : downloadBlockedReason.value,
  downloadReady: readyJob.value !== undefined,
  hasUpdate: hasUpdate.value,
}));
// Beside a button that installs the finished download, "Ready to install" says nothing new.
const footerDownloadStatus = computed(() => {
  const installsIt = hasUpdate.value ? updateAction.value === "install-ready" : footerMain.value.id === "install-ready";
  return installsIt ? "" : downloadStatusText.value;
});
const FOOTER_ICONS: Record<FooterAction["id"], Component> = {
  backup: IconLoader2,
  download: IconDownload,
  "install-ready": IconPackage,
  archive: IconFileZip,
  exe: IconFolderOpenFilled,
  stop: IconPlayerStopFilled,
  play: IconPlayerPlayFilled,
};
const UPDATE_ICONS: Record<UpdateKind, Component> = {
  download: IconDownload,
  "install-ready": IconPackage,
  install: IconFileZip,
};
const footerMenuItems = computed<MenuButtonItem[]>(() =>
  footerMain.value.menu.map((item) => ({ ...item, icon: FOOTER_ICONS[item.id] })));
/** Open Launch at the path field, so this also does something when the tab is open. */
const chooseExecutable = () => {
  selectTab("Launch");
  void nextTick(() => modalRef.value?.querySelector<HTMLElement>("#detail-exe")?.focus());
};
const runFooterAction = (id: FooterAction["id"]) => {
  if (!props.game) return;
  if (id === "download") updateDownloads.open(props.game);
  else if (id === "install-ready") { if (readyJob.value) void updateDownloads.install(readyJob.value); }
  else if (id === "archive") openInstallArchive({ gameId: props.game.id });
  else if (id === "exe") chooseExecutable();
  else if (id === "stop") emit("stop", props.game.id);
  else if (id === "play") launchGame();
};
const runFooterMain = () => {
  if (!footerMain.value.blockedReason) runFooterAction(footerMain.value.id);
};
const chooseFooterMenuItem = (id: string) => {
  const item = footerMain.value.menu.find((entry) => entry.id === id);
  if (item && !item.disabled) runFooterAction(item.id);
};
watch([footerMain, updateReady], () => { void nextTick(refreshControllerHints); });

const launchTarget = (target: LaunchTarget) => {
  if (props.isRunning || props.backingUpSaves) return;
  const payload = buildLaunchPayload(target.exe_path, targetMode(target.launch_mode));
  if (payload) emit("launch", payload);
};

const requestUpdateCheck = () => {
  if (props.game && canCheckUpdates.value && !props.updateCheckState.running) {
    emit("check-updates", props.game.id);
  }
};

const tagList = useTemplateRef<HTMLElement>("tagList");
const tagInput = useTemplateRef<HTMLInputElement>("tagInput");
const tagButton = (key: string) => tagList.value?.querySelector<HTMLElement>(`[data-tag-key="${CSS.escape(key)}"]`);
const toggleTagsEditing = () => {
  tagsEditing.value = !tagsEditing.value;
  if (tagsEditing.value) focusSoon(() => tagInput.value);
};
// The whole list is one Tab stop; the arrow keys, Home and End move inside it.
const tagStop = ref("");
const tagKeys = computed(() => tags.value.flatMap((tag) => (tagsEditing.value ? [`name:${tag}`, `remove:${tag}`] : [`name:${tag}`])));
const tagTabIndex = (key: string) => (key === (tagKeys.value.includes(tagStop.value) ? tagStop.value : tagKeys.value[0]) ? 0 : -1);
const onTagFocus = (event: FocusEvent) => {
  const key = event.target instanceof HTMLElement ? event.target.dataset.tagKey : undefined;
  if (key) tagStop.value = key;
};
const onTagKeydown = (event: KeyboardEvent) => {
  const index = tagKeys.value.indexOf(event.target instanceof HTMLElement ? event.target.dataset.tagKey ?? "" : "");
  if (index < 0 || event.altKey || event.ctrlKey || event.metaKey) return;
  const next = rovingIndex(event.key, index, tagKeys.value.length);
  if (next === null) return;
  event.preventDefault();
  tagButton(tagKeys.value[next]!)?.focus();
};

const saveTags = (): Promise<boolean> =>
  saveQuickWithStatus(tagsStatus, { tags: tags.value.join(", "), tags_user_edited: true });

const addTag = () => {
  const tag = newTag.value.trim();
  newTag.value = "";
  if (tag && !tags.value.includes(tag)) {
    tags.value.push(tag);
    void saveTags();
  }
};

// Removed tags that Undo can bring back, per game, newest last. One toast per
// game: each Undo restores the newest tag and offers the one before it.
const removedTags = new Map<number, { removed: RemovedTag[]; offer: number }>();
let tagUndoOffers = 0;
const offerTagUndo = (gameId: number) => {
  const entry = removedTags.get(gameId);
  if (!entry?.removed.length) {
    removedTags.delete(gameId);
    return;
  }
  // The new toast closes the older one, whose time must not end this offer.
  const offer = ++tagUndoOffers;
  entry.offer = offer;
  notifyUndo(removedTagsMessage(entry.removed), () => undoTagRemoval(gameId), {
    key: `removed-tags:${gameId}`,
    onExpire: () => { if (removedTags.get(gameId)?.offer === offer) removedTags.delete(gameId); },
  });
};
const undoTagRemoval = async (gameId: number) => {
  const last = removedTags.get(gameId)?.removed.at(-1);
  if (!last) return;
  if (isOpen.value && isCurrentGame(gameId)) {
    tags.value = restoreTag(tags.value, last);
    if (!(await saveTags())) throw new Error(tagsStatus.error.value || t("game.overview.could_not_save_the_tags"));
  } else {
    // The dialog closed or shows another game: change that game's own tags.
    const stored = gamesStore.games.value.find((game) => game.id === gameId);
    if (!stored) throw new Error(t("game.overview.game_not_in_library"));
    const result = await api.updateGame(gameId, {
      tags: restoreTag(parseGameTags(stored.tags), last).join(", "),
      tags_user_edited: true,
    });
    if (!result.success) throw new Error(result.error || t("game.overview.could_not_save_the_tags"));
  }
  removedTags.get(gameId)?.removed.pop();
  offerTagUndo(gameId);
};

const removeTag = async (tag: string) => {
  const gameId = props.game?.id;
  const place = tags.value.indexOf(tag);
  if (typeof gameId !== "number" || place < 0) return;
  const removed: RemovedTag = { tag, before: [...tags.value] };
  tags.value = tags.value.filter((t) => t !== tag);
  // Focus stays in the list, so the next tag can go too.
  const next = tags.value[place] ?? tags.value[place - 1];
  focusSoon(() => (next === undefined ? tagInput.value : tagButton(`remove:${next}`)));
  const entry = removedTags.get(gameId) ?? { removed: [], offer: 0 };
  entry.removed.push(removed);
  removedTags.set(gameId, entry);
  if (!(await saveTags())) entry.removed = entry.removed.filter((item) => item !== removed);
  if (entry.removed.length) removedTags.set(gameId, entry);
  offerTagUndo(gameId);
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
  if (loadingExecutableModifiedAt.value) return t("game.overview.loading");
  if (!executableModifiedKnown.value) return t("game.overview.unknown");
  if (!executableModifiedAt.value) return t("game.overview.unavailable");
  return dayTimeText(executableModifiedAt.value);
});

const threadMainPostEditedKnown = computed(() => !!(props.game?.thread_main_post_last_edit_at || props.game?.thread_main_post_checked_at));
const threadMainPostEditedDisplay = computed(() => {
  const lastEditAt = props.game?.thread_main_post_last_edit_at || null;
  const checkedAt = props.game?.thread_main_post_checked_at || null;

  if (lastEditAt) return dayTimeText(lastEditAt);
  if (checkedAt) return t("game.overview.not_edited");
  return t("game.overview.unknown");
});

// The Overview footnote shows only the times that are known.
const overviewTimestamps = computed(() => {
  const parts: string[] = [];
  if (!loadingExecutableModifiedAt.value && executableModifiedKnown.value && executableModifiedAt.value) {
    parts.push(t("game.overview.exe_modified", { executable_modified_display: executableModifiedDisplay.value }));
  }
  if (threadMainPostEditedKnown.value) {
    parts.push(t("game.overview.thread_updated", { thread_main_post_edited_display: threadMainPostEditedDisplay.value }));
  }
  return parts;
});

const openInBrowser = async (url: string) => {
  if (url) {
    try {
      const res = await api.openInBrowser(url);
      if (res && res.success === false) {
        notifyError(t("game.error.failed_to_open_browser", { reason: res.error || t("frame.unknown_error") }));
      }
    } catch (e) {
      console.error("Failed to open browser", e);
      notifyError(t("game.error.error_opening_browser", { reason: String(e) }));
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
      notifyError(t("game.error.failed_to_open_browser", { reason: res.error || t("frame.unknown_error") }));
    }
  } catch (e) {
    console.error("Failed to open notes link", e);
    notifyError(t("game.error.error_opening_browser", { reason: String(e) }));
  }
};

const addNoteLink = () => {
  const url = noteLinkUrl(newNoteLinkUrl.value);
  if (!url) {
    noteLinkError.value = t("game.notes.only_http_and_https_links");
    return;
  }
  if (hasNoteLink(noteLinks.value, url)) {
    noteLinkError.value = t("game.notes.this_link_is_already_listed");
    return;
  }
  const label = newNoteLinkLabel.value.trim().slice(0, 200);
  noteLinks.value = [...noteLinks.value, { url, label }];
  newNoteLinkUrl.value = "";
  newNoteLinkLabel.value = "";
  noteLinkError.value = "";
  // A link that does not save goes back into the inputs.
  void saveInstantField("note_links").then((ok) => {
    if (ok || newNoteLinkUrl.value) return;
    newNoteLinkUrl.value = url;
    newNoteLinkLabel.value = label;
  });
};

const removeNoteLink = (index: number) => {
  noteLinks.value = noteLinks.value.filter((_, position) => position !== index);
  focusAfterRemove("guides", index, "[data-guide-url]");
  void saveInstantField("note_links");
};

const openNoteLink = async (url: string) => {
  try {
    const result = await api.openInBrowser(url);
    if (result?.success === false) notifyError(t("game.error.failed_to_open_browser", { reason: result.error || t("frame.unknown_error") }));
  } catch (error) {
    notifyError(t("game.error.error_opening_browser", { reason: String(error) }));
  }
};

const formatAttachmentSize = (bytes: number): string => {
  if (!Number.isFinite(bytes) || bytes < 0) return "";
  if (bytes < 1024) return t("common.units.b", { number: formatFixed(bytes) });
  const units = ["kb", "mb", "gb"] as const;
  let value = bytes / 1024;
  let unit: (typeof units)[number] = units[0];
  for (const next of units) {
    unit = next;
    if (value < 1024 || next === "gb") break;
    value /= 1024;
  }
  return t(`common.units.${unit}`, { number: formatFixed(value >= 100 ? Math.round(value) : value, value >= 100 ? 0 : 1) });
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
      notifyError(t("game.error.failed_to_load_attachments", { reason: res.error || t("frame.unknown_error") }));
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
      notifyError(t("game.error.failed_to_attach_file", { reason: res.error || t("frame.unknown_error") }));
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
      notifyError(t("game.error.error_attaching_file", { reason: String(e) }));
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
      notifyError(t("game.error.failed_to_open_attachment", { reason: res.error || t("frame.unknown_error") }));
      if ((res as { error_code?: string }).error_code === "attachment_missing") {
        await loadAttachments();
      }
    }
  } catch (e) {
    console.error("Failed to open attachment", e);
    if (isCurrentGame(gameId)) {
      notifyError(t("game.error.error_opening_attachment", { reason: String(e) }));
    }
  }
};

const removeAttachment = async (name: string) => {
  if (removingAttachment.value !== null || !props.game || typeof props.game.id !== "number") return;
  const gameId = props.game.id;
  const place = attachments.value.findIndex((item) => item.name === name);
  if (!(await confirmAction({ title: t("game.notes.remove_attachment.title"), message: t("game.notes.remove_attachment.message", { name }), confirmLabel: t("common.button.remove"), danger: true }))) return;
  removingAttachment.value = name;
  try {
    const res = await api.removeGameAttachment(gameId, name);
    if (!isCurrentGame(gameId)) return;
    if (res && res.success === false) {
      notifyError(t("game.error.failed_to_remove_attachment", { reason: res.error || t("frame.unknown_error") }));
      if ((res as { error_code?: string }).error_code === "attachment_missing") {
        await loadAttachments();
      }
      return;
    }
    attachments.value = res?.attachments || [];
  } catch (e) {
    console.error("Failed to remove attachment", e);
    if (isCurrentGame(gameId)) {
      notifyError(t("game.error.error_removing_attachment", { reason: String(e) }));
    }
  } finally {
    removingAttachment.value = null;
    if (!attachments.value.some((item) => item.name === name)) focusAfterRemove("attachments", place, "[data-testid='attach-file']");
  }
};
</script>

<template>
  <div
    v-if="isOpen && game"
    class="detail-modal fixed inset-0 z-50 flex items-center justify-center p-4"
    :class="{ 'detail-modal--tv': tvModeActive }"
  >
    <!-- No backdrop blur here: it was removed for speed. A darker scrim keeps the page behind as quiet as the blurred scrim of the other dialogs. -->
    <div
      class="absolute inset-0 bg-black/85"
      @click="requestClose()"
    ></div>

    <div
      ref="modalRef"
      role="dialog"
      aria-modal="true"
      aria-labelledby="game-detail-title"
      data-controller-panels
      tabindex="-1"
      @keydown="onDialogKeydown"
      class="modal-content relative flex h-[min(calc(var(--app-vh)*0.9),60rem)] w-full flex-col overflow-hidden rounded-xl"
    >
      <!-- Favorite, More and Close stay in this corner in both header states. -->
      <div data-toast-ceiling class="detail-toolbar absolute z-20" :class="{ 'detail-toolbar--compact': headerCompact }">
        <button
          type="button"
          class="modal-toolbar-action favorite-toggle"
          :class="{ 'favorite-toggle--on': isFavorite }"
          :aria-label="t('game.header.favorite')"
          :title="isFavorite ? t('game.header.remove_from_favorites') : t('game.header.mark_as_favorite')"
          :aria-pressed="isFavorite"
          @click="toggleFavorite"
        >
          <IconHeartFilled class="ui-action-icon" aria-hidden="true" />
        </button>
        <div ref="actionsContainer" class="header-popover-anchor" @keydown="popoverKeydown($event, 'actions')">
          <button ref="actionsButton" type="button" class="modal-toolbar-action" :aria-label="t('game.header.more_actions')" :title="t('game.header.more_actions')" aria-haspopup="menu" :aria-expanded="actionsOpen" @click="togglePopover('actions')"><IconDots class="ui-action-icon" /></button>
          <div v-if="actionsOpen" role="menu" :aria-label="t('game.header.game_actions')" tabindex="-1" class="header-popover actions-popover" :class="{ 'header-popover--up': popoverUp }" :style="popoverStyle">
            <template v-for="item in moreItems" :key="item.id">
              <div v-if="item.separatorBefore" role="separator" class="popover-separator"></div>
              <!-- A blocked item stays focusable (aria-disabled), so arrow keys and the
                   controller reach it and read its reason. -->
              <button
                type="button"
                role="menuitem"
                class="popover-item"
                :class="{ 'popover-item--danger': item.danger }"
                :data-menu-id="item.id"
                :aria-disabled="item.disabled ? 'true' : undefined"
                :aria-describedby="item.disabled && item.title ? `detail-more-reason-${item.id}` : undefined"
                @click="runMoreItem(item)"
              >{{ item.label }}<span v-if="item.disabled && item.title" :id="`detail-more-reason-${item.id}`" class="popover-item-reason">{{ item.title }}</span></button>
            </template>
          </div>
        </div>
        <button
          @click="requestClose()"
          :aria-label="t('common.button.close')"
          :title="t('game.header.close_esc')"
          class="modal-close-btn transition-colors"
        >
          <IconX class="ui-action-icon" />
        </button>
      </div>

      <div ref="scrollBody" class="modal-scroll-body detail-scroller min-h-0 flex-1 overflow-y-auto" :class="{ 'detail-scroller--over': collectionsOpen && popoverUp }" data-controller-scroll @scroll.passive="onDetailScroll" @pointerdown="scrollPointerHeld = true">
      <!-- Compact header: shows when the tab content scrolls down. The full header scrolls under it. -->
      <div ref="compactBar" class="detail-compact-bar" :class="{ 'is-visible': headerCompact }" :inert="!headerCompact" data-testid="game-detail-compact-bar">
        <button type="button" class="compact-identity" :aria-label="title || game.title ? t('game.header.show_full', { title: title || game.title }) : t('game.header.show_full_unnamed')" :title="t('game.header.back_to_top')" @click="scrollDetailToTop">
          <span class="compact-cover" aria-hidden="true">
            <img v-if="hasCoverImage" :src="displayedCover" alt="" :style="{ objectFit: coverFit }" />
            <CoverPlaceholder v-else :title="game.title" class="h-full w-full" />
          </span>
          <span class="compact-title">{{ title || game.title || t("game.header.untitled_game") }}</span>
        </button>
        <MenuButton
          v-if="headerCompact"
          radio
          class="play-status-menu compact-status-menu"
          :class="currentStatusOption.toneClass"
          :items="statusMenuItems"
          :menu-label="t('game.header.play_status')"
          :button-label="t('game.header.play_status_now', { current_status_option: currentStatusOption.label })"
          :button-title="t('game.header.play_status')"
          @select="setPlayStatus"
        >
          <component :is="currentStatusOption.icon" class="ui-status-icon" aria-hidden="true" />
          <span>{{ currentStatusOption.label }}</span>
        </MenuButton>
      </div>

      <header ref="detailHeader" class="detail-header px-6 py-5">
        <CoverBackdrop :cover="backdropCover" />
        <div class="game-header">
          <div v-if="droppedCover" class="game-cover game-cover--dropped" data-testid="detail-dropped-cover">
            <img :src="droppedCover.previewUrl" :alt="t('game.header.new_cover', { title: title || game.title })" :style="{ objectFit: coverFit }" @load="onCoverLoad" />
          </div>
          <button
            v-else-if="hasCoverImage && hasGallery"
            type="button"
            class="game-cover game-cover-button"
            :aria-label="t('game.header.view_cover_and_screenshots')"
            @click="openLightboxAt(0)"
          >
            <img :src="displayedCover" :alt="t('game.header.cover', { title: title || game.title })" :style="{ objectFit: coverFit }" @load="onCoverLoad" @error="onCoverError" />
          </button>
          <div v-else class="game-cover">
            <img v-if="hasCoverImage" :src="displayedCover" :alt="t('game.header.cover', { title: title || game.title })" :style="{ objectFit: coverFit }" @load="onCoverLoad" @error="onCoverError" />
            <CoverPlaceholder v-else :title="game.title" class="h-full w-full" />
          </div>
          <div class="game-info">
            <div class="game-identity">
              <div class="game-title-row">
                <h2 id="game-detail-title" class="game-title flex-1 min-w-0" :title="title || game.title">{{ title || game.title || t("game.header.untitled_game") }}</h2>
              </div>
              <!-- One line at every size; the title has it all. -->
              <p v-if="creditLine" class="game-developer" :title="creditLine">
                <template v-if="developerTarget.value">
                  <span class="credit-text">{{ t("game.header.by_before_name") }}&nbsp;</span>
                  <button
                    type="button"
                    class="credit-link"
                    data-filter-link="developer"
                    :aria-label="filterLinkName(developerTarget)"
                    @click="followTarget(developerTarget)"
                    @contextmenu="openLinkMenu($event, developerTarget)"
                    @keydown="onLinkKeydown($event, developerTarget)"
                  >{{ developerTarget.value }}</button>
                  <span v-if="publisher" class="credit-text">&nbsp;·&nbsp;</span>
                </template>
                <span v-if="publisher" class="credit-publisher">{{ t("game.header.published", { publisher }) }}</span>
              </p>
            </div>
            <div v-if="droppedCover" class="dropped-cover-bar" role="group" :aria-label="t('game.header.dropped_image')" data-testid="detail-dropped-cover-bar">
              <span class="min-w-0 truncate">{{ t("game.header.dropped_image_name", { dropped_cover: droppedCover.name }) }}</span>
              <button
                ref="droppedCoverUse"
                type="button"
                class="ui-card-btn"
                data-testid="detail-dropped-cover-use"
                :disabled="coverBusy"
                @click="applyDroppedCover"
              >{{ t("game.header.use_this_cover") }}</button>
              <button type="button" class="ui-card-btn" data-testid="detail-dropped-cover-screenshot" :disabled="coverBusy || screenshotsBusy" @click="addDroppedToScreenshots">{{ t("game.header.add_to_screenshots") }}</button>
              <button type="button" class="ui-card-btn" data-testid="detail-dropped-cover-cancel" @click="cancelDroppedCover">{{ t("common.button.cancel") }}</button>
            </div>
            <p v-else-if="droppedCoverError" role="alert" class="dropped-cover-bar" style="color: var(--danger-text)" data-testid="detail-dropped-cover-error">{{ droppedCoverError }}</p>
            <div class="game-badges">
              <button
                v-if="engineTarget.value"
                type="button"
                class="identity-badge engine-link"
                :style="selectedEngineStyle"
                data-filter-link="engine"
                :aria-label="filterLinkName({ kind: 'engine', value: engine })"
                :title="filterLinkHint('engine')"
                @click="followTarget(engineTarget)"
                @contextmenu="openLinkMenu($event, engineTarget)"
                @keydown="onLinkKeydown($event, engineTarget)"
              >{{ engineLabel(engine) }}</button>
              <span v-else class="identity-badge" :style="selectedEngineStyle">{{ engineLabel(engine) }}</span>
              <!-- Plain text, not a chip: it is no button. The button is in the footer. -->
              <span v-if="hasUpdate" class="version-change" data-testid="detail-version-change" :title="version ? `${version} → ${latestVersion}` : latestVersion">
                <span class="sr-only">{{ version ? t("game.header.update_available_version_is_installed", { version, latest_version: latestVersion }) : t("game.header.update_available_version_is_new", { latest_version: latestVersion }) }}</span>
                <template v-if="version">
                  <span class="version-change-value" aria-hidden="true">{{ version }}</span>
                  <span class="version-change-arrow" aria-hidden="true">→</span>
                </template>
                <span v-else aria-hidden="true">{{ t("game.header.new_version") }}</span>
                <span class="version-change-value version-change-new" aria-hidden="true">{{ latestVersion }}</span>
                <span v-if="latestSiteLabel(game)" class="version-change-site">{{ latestSiteLabel(game) }}</span>
              </span>
              <span v-else-if="version" class="identity-badge version-badge font-mono">{{ version }}</span>
              <span v-if="checkLine" class="check-line" data-testid="detail-check-line" :data-state="updateCheckState.running ? 'checking' : checkLine.state">
                <span :title="updateCheckState.running ? undefined : checkLine.title">{{ updateCheckState.running ? t("game.header.checking_for_updates") : checkLine.text }}</span>
                <button
                  ref="checkNowButton"
                  type="button"
                  class="check-now"
                  :aria-label="t('game.header.check_for_updates_now')"
                  :title="t('game.header.check_for_updates_now')"
                  :aria-disabled="updateCheckState.running || undefined"
                  @click="requestUpdateCheck"
                >
                  <IconRefresh class="check-now-icon" :class="{ 'animate-spin': updateCheckState.running }" aria-hidden="true" />
                </button>
              </span>
              <span
                v-if="displayedDevStatus"
                class="identity-badge dev-status-badge"
                :class="`dev-status-badge--${displayedDevStatus.tone}`"
                data-testid="detail-dev-status"
                :data-origin="displayedDevStatus.origin"
                :title="displayedDevStatus.attribution"
              >
                {{ displayedDevStatus.label }}
                <span class="dev-status-attribution">{{ displayedDevStatus.origin === "manual" ? t("game.header.personal") : t("game.header.source") }}</span>
              </span>
              <span v-if="game.series" class="identity-badge version-badge series-badge" data-testid="game-series-chip" :title="t('game.header.series', { series: game.series })">
                <span class="truncate">{{ game.series }}</span>
                <span v-if="game.series_order" style="color: var(--text-muted)">#{{ game.series_order }}</span>
              </span>
              <span v-for="name in collectionMembership" :key="name" class="collection-chip collection-chip-active header-collection">{{ name }}</span>
            </div>
            <div class="game-actions">
              <MenuButton
                radio
                class="play-status-menu"
                :class="currentStatusOption.toneClass"
                :items="statusMenuItems"
                :menu-label="t('game.header.play_status')"
                :button-label="t('game.header.play_status_now', { current_status_option: currentStatusOption.label })"
                :button-title="t('game.header.play_status')"
                @select="setPlayStatus"
              >
                <component :is="currentStatusOption.icon" class="ui-status-icon" aria-hidden="true" />
                <span>{{ currentStatusOption.label }}</span>
              </MenuButton>
              <MenuButton
                radio
                class="ownership-menu"
                :items="ownershipMenuItems"
                :menu-label="t('library.ownership')"
                :button-label="t('game.header.ownership', { ownership: OWNERSHIP_LABELS[ownership] })"
                :button-title="t('library.ownership')"
                @select="setOwnership"
              >
                <span>{{ OWNERSHIP_LABELS[ownership] }}</span>
              </MenuButton>
              <div ref="collectionsContainer" class="header-popover-anchor" @keydown="popoverKeydown($event, 'collections')">
                <button ref="collectionsButton" type="button" class="collection-chip" aria-haspopup="menu" :aria-expanded="collectionsOpen" :title="collectionMembership.length ? t('game.header.in_collections', { names: collectionMembership.join(t('common.list_separator')) }) : t('game.header.add_this_game')" @click="togglePopover('collections')">
                  <span :class="{ 'collection-label-roomy': collectionMembership.length }">{{ t("game.header.collection") }}</span>
                  <!-- A low dialog has no room for the collection chips: the button counts them. -->
                  <span v-if="collectionMembership.length" class="collection-label-dense">{{ t("game.header.collections", { number: formatFixed(collectionMembership.length) }) }}</span>
                </button>
                <div v-if="collectionsOpen" role="menu" :aria-label="t('game.header.collections_label')" class="header-popover collection-popover" :class="{ 'header-popover--up': popoverUp }" :style="popoverStyle">
                  <p v-if="!collectionOptions.length" class="text-xs" style="color: var(--text-muted)">{{ t("game.header.no_collections_yet") }}</p>
                  <div v-else class="collection-popover-list" role="none">
                    <button v-for="name in collectionOptions" :key="name" type="button" role="menuitemcheckbox" :aria-checked="gameInCollection(name)" class="popover-item" @click="toggleModalCollection(name)">{{ gameInCollection(name) ? '✓ ' : '' }}{{ name }}</button>
                  </div>
                  <!-- Stays in view while a long list scrolls. -->
                  <div class="flex shrink-0 gap-2 mt-2">
                    <input v-model="newCollectionName" :aria-label="t('game.header.new_collection_name')" type="text" :placeholder="t('game.header.new_collection')" class="settings-input flex-1 min-w-0 !py-1.5 !text-xs" @keydown.enter.prevent="createModalCollection" />
                    <button class="ui-card-btn" :disabled="collectionBusy" @click="createModalCollection">{{ t("common.button.add") }}</button>
                  </div>
                  <p v-if="collectionError" role="alert" class="text-xs mt-2" style="color: var(--danger-text)">{{ collectionError }}</p>
                  <FieldSaveFeedback v-else-if="hasError('collections')" v-bind="feedbackOf('collections')" class="mt-2" />
                </div>
              </div>
              <!-- The buttons that get, update and start the game are in the footer. -->
              <template v-if="game?.update_checks_off">
                <span class="text-sm" style="color: var(--text-secondary)">{{ t("game.header.update_checks_off") }}</span>
                <button type="button" class="modal-toolbar-action ui-action-btn" @click="resumeChecks">{{ t("game.header.resume_update_checks") }}</button>
              </template>
              <template v-else-if="updateSkipped && !hasUpdate && !needsSetup">
                <span class="text-sm" style="color: var(--text-secondary)"><TText name="game.header.version_skipped" :values="{ version: skippedVersion }"><template #version="{ text }"><span class="font-mono">{{ text }}</span></template></TText></span>
                <button ref="stopSkippingButton" type="button" @click="toggleSkippedVersion"
                  :disabled="savingSkip" class="modal-toolbar-action ui-action-btn"
                  style="color: var(--text-primary)">
                  <span><TText name="game.header.stop_skipping" :values="{ version: skippedVersion }"><template #version="{ text }"><span class="font-mono">{{ text }}</span></template></TText></span>
                </button>
              </template>
              <!-- The primary thread opens from here. Copy link, other thread pages and
                   Check for updates are in the More menu. -->
              <button
                v-if="primaryPage"
                type="button"
                @click="openInBrowser(primaryPage.url)"
                class="modal-toolbar-action ui-action-btn"
                style="color: var(--text-primary)"
              >
                <IconExternalLinkFilled class="ui-action-icon" />
                {{ openPageText(primaryPage) }}
              </button>
              <!-- Always in the page, so screen readers read each new result. -->
              <p
                role="status"
                class="update-check-status"
                :class="!checkStatusShown ? 'sr-only' : updateCheckState.running ? '' : updateCheckState.type === 'error' ? 'update-check-status--error' : 'update-check-status--success'"
                data-testid="update-check-status"
              >
                <IconRefresh v-if="updateCheckState.running" class="update-check-status-icon animate-spin" aria-hidden="true" />
                {{ updateCheckState.running ? t("game.header.checking_for_updates") : updateCheckState.message }}
              </p>
            </div>
          </div>
        </div>
      </header>

      <!-- Tabs and panels: while the header is collapsed this block is at least as tall
           as the room under the compact bar, so a short panel keeps the header
           collapsed. At the top it takes only the room its content needs. -->
      <div class="detail-body" :class="{ 'detail-body--compact': headerCompact }">
      <div class="detail-tabs px-6" role="tablist" :aria-label="t('game.header.game_details')">
        <button
          v-for="(tab, index) in detailTabs"
          :key="tab"
          :id="`game-detail-tab-${tab}`"
          role="tab"
          :aria-selected="activeTab === tab"
          :aria-controls="`game-detail-panel-${tab}`"
          :tabindex="activeTab === tab ? 0 : -1"
          class="ui-tab detail-tab"
          @click="selectTab(tab)"
          @keydown="onTabKeydown($event, index)"
        >{{ tabLabel(tab) }}<span v-if="tab === 'Mods' && modsBadge" class="detail-tab-dot detail-tab-dot--mods" data-mods-badge :aria-label="t('game.header.mods_were_turned_off')"></span></button>
      </div>

      <div class="detail-panels p-6">
        <section v-show="activeTab === 'Overview'" id="game-detail-panel-Overview" role="tabpanel" aria-labelledby="game-detail-tab-Overview" tabindex="0" class="detail-overview space-y-6">
          <section
            v-if="activeUpdateTrial && updateTrialText"
            class="update-trial-card"
            aria-labelledby="update-trial-heading"
            data-testid="update-trial-card"
          >
            <h3 id="update-trial-heading" class="update-trial-heading">{{ updateTrialText.heading }}</h3>
            <p class="update-trial-body">{{ updateTrialText.body }}</p>
            <p class="update-trial-note">{{ updateTrialText.savesNote }}</p>
            <div class="update-trial-actions">
              <button
                type="button"
                class="ui-card-btn detail-target"
                data-testid="update-trial-remove"
                :disabled="updateTrialBusy"
                @click="removeTrialOldVersion"
              >{{ updateTrialText.removeLabel }}</button>
              <button
                type="button"
                class="ui-card-btn detail-target"
                data-testid="update-trial-rollback"
                :disabled="updateTrialBusy"
                @click="rollbackTrialVersion"
              >{{ updateTrialText.rollbackLabel }}</button>
              <button
                type="button"
                class="ui-card-btn detail-target"
                data-testid="update-trial-keep-both"
                :disabled="updateTrialBusy"
                @click="keepBothTrialVersions"
              >{{ updateTrialText.keepBothLabel }}</button>
            </div>
          </section>

          <!-- One line of facts; in a wide dialog they stand in a column on the right. -->
          <dl v-if="facts.length" class="detail-facts" data-testid="detail-facts">
            <div v-for="fact in facts" :key="fact.id" class="detail-fact" :class="{ 'detail-fact--wide-only': fact.wideOnly }" :data-fact="fact.id">
              <dt class="detail-fact-label">
                {{ fact.label }}
                <FieldLockMark v-if="fact.id === 'rating'" field="rating" :state="lockStateOf('rating')" data-info-path="locks" @show="showLocks" />
              </dt>
              <dd class="detail-fact-value">
                <span class="detail-fact-main" :class="{ 'detail-fact-main--rating': fact.id === 'rating' }">
                  <IconStarFilled v-if="fact.id === 'rating'" class="detail-fact-star" aria-hidden="true" />{{ fact.value }}</span>
                <span v-if="fact.note" class="detail-fact-note">{{ fact.note }}</span>
              </dd>
            </div>
          </dl>

          <section v-if="synopsisText" class="detail-synopsis" aria-labelledby="detail-synopsis-heading" data-testid="detail-synopsis">
            <h3 id="detail-synopsis-heading" class="detail-group-heading mb-2">{{ t("game.overview.description") }}</h3>
            <p
              id="detail-synopsis-text"
              ref="synopsisEl"
              class="detail-synopsis-text"
              :class="{ 'detail-synopsis-text--clamped': !synopsisExpanded }"
            >{{ synopsisText }}</p>
            <button
              v-if="synopsisClamps || synopsisExpanded"
              type="button"
              class="ui-card-btn ui-card-btn--link detail-target detail-synopsis-toggle"
              aria-controls="detail-synopsis-text"
              :aria-expanded="synopsisExpanded"
              data-testid="detail-synopsis-toggle"
              @click="synopsisExpanded = !synopsisExpanded"
            >{{ synopsisExpanded ? t("game.overview.show_less") : t("game.overview.show_more") }}</button>
          </section>

          <!-- Every game can hold own screenshots; only thread games can load some. -->
          <GameScreenshots
            :images="gameScreenshots"
            :loaded="loadedScreenshots !== null"
            :adding="addingScreenshots"
            @open="openLightboxAt($event + (hasCoverImage ? 1 : 0))"
            @add="ownScreenshots.choose"
            @move="ownScreenshots.move"
            @remove="ownScreenshots.remove"
          >
            <template #heading>
              <FieldLockMark field="screenshots" :state="lockStateOf('screenshots')" data-info-path="locks" @show="showLocks" />
            </template>
            <template #link>
              <button type="button" class="overview-heading-link" data-info-path="gallery" @click="openInfoPath('gallery', $event)">{{ t("game.overview.where_screenshots_come") }}</button>
            </template>
            <template #empty>
              <div v-if="game.f95_url || optionalGalleryMissing" class="screenshot-empty">
                <p v-if="galleryResponse?.restricted" class="text-xs" style="color: var(--text-muted)" data-gallery-restricted>
                  {{ t("game.overview.screenshots_of_this_game") }}
                </p>
                <p v-else-if="optionalGalleryMissing && !inCatalog" class="text-xs" style="color: var(--text-muted)" data-optional-gallery-missing>
                  {{ t("game.overview.store_screenshots_itch_io_steam") }}
                </p>
                <p v-else class="text-xs" style="color: var(--text-muted)">{{ inCatalog ? t("game.overview.this_thread_has_no_screenshots") : t("game.overview.screenshots_load_from_the_f95") }}</p>
                <button
                  v-if="!inCatalog && !optionalGalleryMissing && !galleryResponse?.restricted"
                  type="button"
                  class="ui-card-btn"
                  :disabled="updateCheckState.running"
                  @click="requestUpdateCheck"
                >
                  {{ updateCheckState.running ? t("game.overview.checking") : t("game.overview.check_thread_now") }}
                </button>
              </div>
            </template>
          </GameScreenshots>

          <div class="lock-scope" :class="{ 'lock-scope--editing': tagsEditing }" data-testid="overview-tags">
            <div class="overview-heading">
              <h3 class="detail-group-heading">{{ t("game.overview.tags", { number: formatFixed(tags.length) }) }}</h3>
              <FieldLockMark field="tags" :state="lockStateOf('tags')" data-info-path="locks" @show="showLocks" />
              <FieldSaveFeedback :state="tagsStatus.state.value" :error="tagsStatus.error.value" :retry="tagsStatus.retry.value" data-testid="tags-save-status" />
              <span class="overview-heading-end">
                <button type="button" class="overview-heading-link" data-info-path="tags" @click="openInfoPath('tags', $event)">{{ t("game.overview.where_tags_come") }}</button>
                <button type="button" class="source-action-btn" :aria-expanded="tagsEditing" aria-controls="detail-tag-editor" data-testid="tags-edit-toggle" @click="toggleTagsEditing">
                  {{ tagsEditing ? t("common.button.done") : tags.length ? t("game.overview.edit_tags") : t("game.overview.add_tags") }}
                </button>
              </span>
            </div>
            <p v-if="!tags.length" class="text-xs" style="color: var(--text-muted)">{{ t("game.overview.no_tags_yet") }}</p>
            <!-- One Tab stop: the arrow keys move inside the list. -->
            <div v-else ref="tagList" role="toolbar" :aria-label="t('game.overview.tags_label')" class="flex flex-wrap gap-1.5" @focusin="onTagFocus" @keydown="onTagKeydown">
              <span
                v-for="tag in tags"
                :key="tag"
                class="tag-pill detail-tag-pill text-xs rounded-(--radius-full) flex items-center"
                :class="{ 'detail-tag-pill--editing': tagsEditing }"
                @contextmenu="openLinkMenu($event, tagTarget(tag), TAG_MENU_ITEMS, tagNameButton($event))"
                @keydown="onLinkKeydown($event, tagTarget(tag), TAG_MENU_ITEMS, tagNameButton($event))"
                :data-tag-color="colorForTag(tag)"
                :style="colorForTag(tag) ? undefined : { background: 'var(--bg-raised)', border: '1px solid var(--border)', color: 'var(--text-secondary)' }"
              >
                <button
                  type="button"
                  class="tag-name-button"
                  :data-tag-key="`name:${tag}`"
                  :tabindex="tagTabIndex(`name:${tag}`)"
                  data-filter-link="tag"
                  :aria-label="filterLinkName(tagTarget(tag))"
                  :aria-disabled="tagsEditing ? 'true' : undefined"
                  :title="tagsEditing ? undefined : filterLinkHint('tag')"
                  @click="followTag(tag)"
                >{{ tag }}</button>
                <button
                  v-if="tagsEditing"
                  type="button"
                  class="tag-remove-button"
                  :data-tag-key="`remove:${tag}`"
                  :tabindex="tagTabIndex(`remove:${tag}`)"
                  :aria-label="t('game.overview.remove_tag', { tag })"
                  @click="removeTag(tag)"
                >
                  <IconX class="tag-remove-icon" aria-hidden="true" />
                </button>
              </span>
            </div>
            <div v-if="tagsEditing" id="detail-tag-editor" class="mt-2 flex gap-2">
              <input
                ref="tagInput"
                v-model="newTag"
                :aria-label="t('game.overview.new_tag')"
                :aria-describedby="lockNoteId('tags')"
                type="text"
                :placeholder="t('game.overview.add_a_tag')"
                class="settings-input flex-1 !py-1.5 !text-xs"
                @keydown.enter.prevent="addTag"
              />
              <button type="button" class="ui-card-btn" @click="addTag">{{ t("game.overview.add_tag") }}</button>
            </div>
          </div>

          <div>
            <div class="instant-save-heading mb-3">
              <h3 class="detail-group-heading">
                {{ t("game.overview.your_ratings") }}
                <span v-if="personalRatingSummary" class="ml-2 text-xs font-mono font-normal" style="color: var(--text-muted)" data-testid="personal-rating-average">
                  {{ personalRatingSummary.average }}
                </span>
              </h3>
              <FieldSaveFeedback :state="ratingsStatus.state.value" :error="ratingsStatus.error.value" :retry="ratingsStatus.retry.value" data-testid="ratings-save-status" />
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
                <div class="rating-stars" role="radiogroup" :aria-label="ratingGroupLabel(cat)">
                  <button
                    v-for="star in 5"
                    :key="star"
                    type="button"
                    role="radio"
                    :aria-checked="cat.rating.value === star"
                    :tabindex="star === (cat.rating.value || 1) ? 0 : -1"
                    @click="setRating(cat, star)"
                    @keydown="onRatingKeydown($event, cat)"
                    :aria-label="t('game.overview.rate', { cat: cat.label, star })"
                    class="rating-star"
                  >
                    <IconStarFilled
                      class="rating-star-icon"
                      :class="{ 'rating-star-icon--empty': star > cat.rating.value }"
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

          <GameSeriesList v-if="game.series" :game="game" :games="libraryGames" @open="openSeriesGame" />

          <div v-if="personalBookmarks.length" data-testid="overview-personal-bookmarks">
            <h3 class="detail-group-heading mb-2">{{ t("game.overview.personal_bookmarks") }}</h3>
            <div class="flex flex-wrap gap-2">
              <button
                v-for="bm in personalBookmarks"
                :key="bm.url"
                type="button"
                class="modal-toolbar-action ui-action-btn"
                :title="bm.url"
                @click="openBookmark(bm.url)"
              >
                <IconExternalLinkFilled class="ui-action-icon" />{{ bookmarkDisplayLabel(bm) }}
              </button>
            </div>
          </div>
          <p v-if="overviewTimestamps.length" class="detail-timestamps">
            <span v-for="part in overviewTimestamps" :key="part">{{ part }}</span>
          </p>

          <!-- Last: one closed line. What needs the user (a load error, a gone or
               missing source, a suggestion, a choice without a value) shows under
               it without opening it. -->
          <section v-if="sourceLoadFailed || additionalSuggestions.length || showSourcesSection || showCatalogMatchChoices" class="space-y-2" aria-labelledby="detail-sources-heading" data-testid="game-sources-section">
            <h3 id="detail-sources-heading" class="detail-group-heading">
              <button
                type="button"
                class="source-disclosure sources-line"
                :aria-expanded="sourcesOpen"
                aria-controls="detail-sources-manage"
                data-testid="sources-manage-toggle"
                @click="sourcesOpen ? closeSources() : openSources()"
              >
                <span class="source-disclosure-title">{{ t("game.sources_tab.sources") }}</span>
                <span class="sources-line-text" data-testid="sources-line">{{ sourcesLine }}</span>
                <span class="sources-line-action">{{ sourcesOpen ? t("common.button.close") : t("game.sources_tab.manage") }}</span>
                <IconChevronDown class="source-disclosure-chevron" aria-hidden="true" />
              </button>
            </h3>
            <p v-if="sourceLoadFailed" role="alert" class="detail-help-text">
              <TText name="game.sources_tab.could_not_load_sources_retry"><template #button="{ text }"><button type="button" class="source-action-btn" @click="loadGameSources()">{{ text }}</button></template></TText>
            </p>
            <div v-if="migrateInNotice" class="source-notice" data-testid="source-needed">
              <p class="detail-help-text">{{ sourceGone ? t("game.sources_tab.source_page_of_this_game") : t("game.sources_tab.this_game_has_no_source") }}</p>
              <button
                type="button"
                class="source-action-btn"
                data-testid="migrate-source-btn"
                :disabled="sourcesBusy || migrateBusy || !!migrateDisabledReason"
                :aria-describedby="migrateDisabledReason ? 'detail-migrate-reason' : undefined"
                :title="migrateDisabledReason || (gameIsUnlinked ? t('game.sources_tab.search_the_game_catalog') : t('game.sources_tab.find_another_source_or_replace'))"
                @click="openSingleMigrate"
              >
                {{ migrateBusy ? t("game.sources_tab.matching") : gameIsUnlinked ? t("game.sources_tab.find_sources") : t("game.sources_tab.change_source") }}
              </button>
              <span v-if="migrateDisabledReason" id="detail-migrate-reason" class="text-xs" style="color: var(--text-secondary)" data-testid="migrate-disabled-reason">{{ migrateDisabledReason }}</span>
            </div>
            <div v-if="sourceSiteOff" class="source-notice" data-testid="source-site-off">
              <p class="detail-help-text">{{ t("game.sources_tab.site_of_this_game") }}</p>
              <button type="button" class="source-action-btn" @click="closeAndNavigate('/settings#source-sites')">{{ t("game.sources_tab.open_settings") }}</button>
            </div>
            <div
              v-for="item in suggestedRows"
              :key="`suggested:${item.site}:${item.externalId}`"
              class="source-row"
              data-testid="suggested-source"
            >
              <div class="source-row-main">
                <span class="source-site-badge" :data-site="item.site">{{ item.displayName }}</span>
                <span class="text-xs">{{ item.externalId }}</span>
                <span class="source-catalog-badge" data-summary-benefits>{{ sourceBenefitText(item) }}</span>
              </div>
              <button
                type="button"
                class="source-action-btn"
                :disabled="sourcesBusy"
                :aria-label="t('game.sources_tab.save_to_game', { display_name: item.displayName, external_id: item.externalId })"
                data-source-attach
                @click="attachSource(item)"
              >{{ t("game.sources_tab.save_to_game_button") }}</button>
            </div>
            <div
              v-for="item in additionalSuggestions"
              :key="`suggestion:${item.site}:${item.externalId}`"
              class="source-row"
              data-testid="additional-source"
            >
              <div class="source-row-main">
                <span class="source-site-badge" :data-site="item.site">{{ item.displayName }}</span>
                <span class="text-xs">{{ item.externalId }}</span>
                <span class="source-catalog-badge">{{ item.benefit }}</span>
              </div>
              <button
                type="button"
                class="source-action-btn"
                :disabled="sourcesBusy"
                :aria-label="t('game.sources_tab.save_to_game', { display_name: item.displayName, external_id: item.externalId })"
                @click="attachSource(item)"
              >{{ t("game.sources_tab.save_to_game_button") }}</button>
            </div>
            <p
              v-for="fallback in summaryFallbacks"
              :key="`fallback:${fallback.field}`"
              class="detail-help-text"
              role="note"
              data-source-fallback
            >
              {{ fallback.text }}
              <button
                v-if="fallback.reason === 'policy'"
                type="button"
                class="underline"
                style="color: var(--brand-text)"
                @click="closeAndNavigate('/settings#source-sites')"
              >
                {{ t("game.sources_tab.open_settings") }}
              </button>
            </p>
            <div v-for="group in listingNotes" :key="`note:${group.site}`" class="source-notice" data-testid="source-listing-note">
              <p class="detail-help-text" role="note">{{ group.note }}</p>
              <button type="button" class="source-action-btn" @click="openListings($event)">{{ t("game.sources_tab.show_listings") }}</button>
            </div>
            <div
              v-if="sourcesOpen"
              id="detail-sources-manage"
              ref="sourcesManage"
              class="space-y-3"
              tabindex="-1"
              role="region"
              :aria-label="t('game.sources_tab.source_controls')"
              data-testid="sources-manage"
            >
              <div class="source-notice">
                <p v-if="sourceRows.length" id="detail-sources-help" class="detail-help-text" data-testid="sources-help">
                  {{ t("game.sources_tab.wlib_reads_details") }}
                </p>
                <SettingsHelpLink page="Sources-and-Metadata" anchor="sources-of-a-game" :topic="t('game.sources_tab.sources')" />
              </div>
              <p v-if="summaryCatalogMissing && sourceRows.length" class="detail-help-text" role="note" data-testid="sources-catalog-missing">
                {{ t("game.sources_tab.game_catalog_is_not_available") }}
              </p>
              <div v-if="sourceRows.length" class="sources-list" role="group" :aria-label="t('game.sources_tab.sources_and_their_roles')" data-testid="sources-summary">
                <div
                  v-for="source in sourceRows"
                  :key="`${source.site}:${source.externalId}`"
                  class="source-row"
                  :class="{ 'source-row-ignored': sourceSummaryRow(source)?.inactive }"
                  :data-summary-site="source.site"
                >
                  <div class="source-row-main">
                    <span class="source-site-badge" :data-site="source.site">{{ source.displayName }}</span>
                    <button
                      type="button"
                      class="source-link-btn"
                      :title="source.url"
                      :aria-label="t('game.sources_tab.open_page', { display_name: source.displayName, external_id: source.externalId })"
                      @click="api.openInBrowser(source.url)"
                    >
                      <span class="truncate">{{ source.externalId }}</span>
                      <IconExternalLinkFilled class="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    </button>
                    <span v-if="source.rating && !repeatsShownRating(source)" class="source-rating">
                      <IconStarFilled class="h-3 w-3 shrink-0" aria-hidden="true" />
                      {{ source.rating }}
                    </span>
                    <span v-if="source.statusLabel" class="source-catalog-badge">{{ source.statusLabel }}</span>
                    <span v-if="source.fromCatalog" class="source-catalog-badge">{{ t("game.sources_tab.from_catalog") }}</span>
                    <span v-if="sourceBenefitText(source)" class="source-catalog-badge" data-summary-benefits>
                      {{ sourceBenefitText(source) }}
                    </span>
                  </div>
                  <div class="source-row-actions">
                    <span v-if="source.siteOff" class="source-catalog-badge">{{ t("game.sources_tab.turned_off_in_settings") }}</span>
                    <span v-else-if="source.turnedOff" class="source-catalog-badge">{{ t("game.sources_tab.turned_off") }}</span>
                    <span v-else-if="source.primary" class="source-primary-badge">{{ t("game.sources_tab.primary") }}</span>
                    <button
                      v-else-if="source.canMakePrimary"
                      type="button"
                      class="source-action-btn"
                      aria-describedby="detail-sources-help"
                      :disabled="sourcesBusy"
                      @click="makePrimarySource(source)"
                    >
                      {{ t("game.sources_tab.make_primary") }}
                    </button>
                    <button
                      v-if="source.canTurnOff"
                      type="button"
                      class="source-action-btn source-action-subtle"
                      aria-describedby="detail-sources-help"
                      :disabled="sourcesBusy"
                      @click="toggleIgnoreSource(source, !source.turnedOff)"
                    >
                      {{ source.turnedOff ? t("game.sources_tab.turn") : t("game.sources_tab.turn_off") }}
                    </button>
                    <button
                      v-if="source.canAttach"
                      type="button"
                      class="source-action-btn"
                      aria-describedby="detail-sources-help"
                      :disabled="sourcesBusy"
                      data-source-attach
                      @click="attachSource(source)"
                    >
                      {{ t("game.sources_tab.save_to_game_button") }}
                    </button>
                    <button
                      v-if="source.canIgnore"
                      type="button"
                      class="source-action-btn source-action-subtle"
                      aria-describedby="detail-sources-help"
                      :disabled="sourcesBusy"
                      @click="toggleIgnoreSource(source, true)"
                    >
                      {{ t("game.sources_tab.ignore") }}
                    </button>
                  </div>
                  <div v-if="sourceSummaryRow(source)" class="source-roles-line">
                    <span class="source-roles" data-source-roles>{{ sourceSummaryRow(source)?.roleText }}</span>
                    <button
                      v-if="sourceSummaryRow(source)?.alternatesText"
                      type="button"
                      class="source-action-btn source-action-subtle"
                      data-summary-alternates
                      @click="openListings($event)"
                    >
                      {{ sourceSummaryRow(source)?.alternatesText }}
                    </button>
                  </div>
                  <p
                    v-if="source.observations.length"
                    class="source-observations"
                    :title="source.observedFrom || undefined"
                    data-source-observations
                  >
                    {{ source.observations.join(" · ") }}
                  </p>
                </div>
              </div>

              <details v-if="ignoredSourceRows.length" class="ignored-sources-disclosure">
                <summary class="ignored-sources-summary" tabindex="0">
                  {{ t("game.sources_tab.ignored_from_catalog", { number: formatFixed(ignoredSourceRows.length) }) }}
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
                      <span class="source-catalog-badge">{{ t("game.sources_tab.from_catalog") }}</span>
                    </div>
                    <div class="source-row-actions">
                      <button
                        type="button"
                        class="source-action-btn"
                        :disabled="sourcesBusy"
                        @click="toggleIgnoreSource(source, false)"
                      >
                        {{ t("game.sources_tab.stop_ignoring") }}
                      </button>
                    </div>
                  </div>
                </div>
              </details>

              <details
                v-if="listingGroups.length"
                class="ignored-sources-disclosure"
                data-testid="source-listings"
                :open="sourceListingsOpen"
                @toggle="sourceListingsOpen = ($event.target as HTMLDetailsElement).open"
              >
                <summary class="ignored-sources-summary" tabindex="0">{{ otherListings ? t("game.sources_tab.other_listings_count", { count_shown: otherListings }) : t("game.sources_tab.other_listings") }}</summary>
                <p id="detail-listings-help" class="detail-help-text mt-2">
                  {{ t("game.sources_tab.some_sites_have_more") }}
                </p>
                <div
                  v-for="group in listingGroups"
                  :key="`listings:${group.site}`"
                  class="mt-2 space-y-1"
                  :data-listing-site="group.site"
                >
                  <div class="flex items-center gap-2">
                    <span class="source-site-badge" :data-site="group.site">{{ group.displayName }}</span>
                    <button
                      v-if="group.canReset"
                      type="button"
                      class="source-action-btn source-action-subtle ml-auto"
                      :disabled="sourcesBusy"
                      data-listing-reset
                      @click="chooseListing(group, '')"
                    >
                      {{ t("game.sources_tab.use_automatic") }}
                    </button>
                  </div>
                  <p v-if="group.note" class="detail-help-text" role="status">{{ group.note }}</p>
                  <div class="sources-list">
                    <div
                      v-for="row in group.rows"
                      :key="`listing:${row.key}`"
                      class="source-row"
                      :class="{ 'source-row-ignored': row.ignored }"
                      :data-listing="row.key"
                    >
                      <div class="source-row-main">
                        <button
                          type="button"
                          class="source-link-btn"
                          :title="row.url"
                          @click="api.openInBrowser(row.url)"
                        >
                          <span class="truncate">{{ row.externalId }}</span>
                          <IconExternalLinkFilled class="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        </button>
                        <span class="source-catalog-badge">{{ row.label }}</span>
                        <span v-if="row.isChosen" class="source-catalog-badge">{{ t("game.sources_tab.your_choice") }}</span>
                      </div>
                      <div class="source-row-actions">
                        <span v-if="row.isDefault" class="source-primary-badge">{{ t("game.sources_tab.in_use") }}</span>
                        <button
                          v-else-if="row.canUse"
                          type="button"
                          class="source-action-btn"
                          aria-describedby="detail-listings-help"
                          :aria-label="t('game.sources_tab.use_listing', { display_name: group.displayName, external_id: row.externalId })"
                          :disabled="sourcesBusy"
                          data-listing-use
                          @click="chooseListing(group, row.externalId)"
                        >
                          {{ t("game.sources_tab.use") }}
                        </button>
                        <button
                          v-if="row.canReplace"
                          type="button"
                          class="source-action-btn"
                          :aria-label="t('game.sources_tab.replace_the_thread', { display_name: group.displayName, external_id: row.externalId })"
                          :disabled="sourcesBusy || migrateBusy"
                          data-listing-replace
                          @click="replaceThread(group, row)"
                        >
                          {{ t("game.sources_tab.replace_thread") }}
                        </button>
                        <button
                          v-if="row.canIgnore"
                          type="button"
                          class="source-action-btn source-action-subtle"
                          :aria-label="(row.own ? t('game.sources_tab.turn_off_listing', { display_name: group.displayName, external_id: row.externalId }) : t('game.sources_tab.ignore_listing', { display_name: group.displayName, external_id: row.externalId }))"
                          :disabled="sourcesBusy"
                          data-listing-ignore
                          @click="toggleListing(group, row, true)"
                        >
                          {{ row.own ? t("game.sources_tab.turn_off") : t("game.sources_tab.ignore") }}
                        </button>
                        <button
                          v-if="row.canRestore"
                          type="button"
                          class="source-action-btn"
                          :aria-label="(row.own ? t('game.sources_tab.turn_on_listing', { display_name: group.displayName, external_id: row.externalId }) : t('game.sources_tab.stop_ignoring_listing', { display_name: group.displayName, external_id: row.externalId }))"
                          :disabled="sourcesBusy"
                          data-listing-restore
                          @click="toggleListing(group, row, false)"
                        >
                          {{ row.own ? t("game.sources_tab.turn") : t("game.sources_tab.stop_ignoring") }}
                        </button>
                      </div>
                      <div
                        v-if="row.observations.length || row.previewUrl"
                        class="source-observations"
                        :title="row.observedFrom || undefined"
                        data-listing-observations
                      >
                        <ListingPreview
                          v-if="row.previewUrl"
                          :url="row.previewUrl"
                          class="source-observation-preview"
                        />
                        <span>{{ row.observations.join(" · ") }}</span>
                      </div>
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

              <div v-if="showCatalogMatchChoices" class="space-y-1" data-testid="catalog-match-choices">
                <label class="flex items-center justify-between gap-3 text-sm">
                  <span>{{ t("game.sources_tab.keep_local_only") }}</span>
                  <input
                    type="checkbox"
                    role="switch"
                    class="sandbox-switch"
                    :checked="matchExcluded"
                    :disabled="matchChoiceBusy"
                    aria-describedby="detail-match-excluded-note"
                    data-testid="match-excluded-toggle"
                    @change="setMatchExcluded"
                  />
                </label>
                <p id="detail-match-excluded-note" class="detail-help-text">
                  {{ t("game.sources_tab.turn_this_on_to_stop") }}
                </p>
                <div v-if="matchRejectionCount" class="flex items-center gap-2" data-testid="match-rejections">
                  <details class="detail-help-text min-w-0">
                    <summary class="cursor-pointer" tabindex="0">
                      {{ tCountPlain("game.sources_tab.rejected_matches", matchRejectionCount) }}
                    </summary>
                    <ul class="mt-1 max-h-40 overflow-y-auto break-words">
                      <li v-for="id in rejectedIds" :key="id">{{ id }}</li>
                    </ul>
                    <p v-if="rejectedIds.length < matchRejectionCount">{{ t("game.sources_tab.matches_from_sites") }}</p>
                  </details>
                  <button
                    type="button"
                    class="source-action-btn ml-auto"
                    :disabled="matchChoiceBusy"
                    data-testid="match-rejections-reset"
                    @click="resetMatchRejections"
                  >
                    {{ t("common.button.reset") }}
                  </button>
                </div>
                <p v-if="matchChoiceError" class="text-xs" style="color: var(--danger-text, var(--text-primary))" role="alert">
                  {{ matchChoiceError }}
                </p>
              </div>

              <div class="source-paths">
                <template v-if="!migrateInNotice">
                  <button
                    type="button"
                    class="source-action-btn"
                    data-testid="migrate-source-btn"
                    :disabled="sourcesBusy || migrateBusy || !!migrateDisabledReason"
                    :aria-describedby="migrateDisabledReason ? 'detail-migrate-reason' : undefined"
                    :title="migrateDisabledReason || (gameIsUnlinked ? t('game.sources_tab.search_the_game_catalog') : t('game.sources_tab.find_another_source_or_replace'))"
                    @click="openSingleMigrate"
                  >
                    {{ migrateBusy ? t("game.sources_tab.matching") : gameIsUnlinked ? t("game.sources_tab.find_sources") : t("game.sources_tab.change_source") }}
                  </button>
                  <span v-if="migrateDisabledReason" id="detail-migrate-reason" class="text-xs" style="color: var(--text-secondary)" data-testid="migrate-disabled-reason">{{ migrateDisabledReason }}</span>
                </template>
                <button type="button" class="source-action-btn source-action-subtle" data-info-path="data" @click="openInfoPath('data', $event)">
                  {{ t("game.sources_tab.choose_sources_for_fields_updates") }}
                </button>
                <button type="button" class="source-action-btn source-action-subtle ml-auto" data-testid="sources-manage-done" @click="closeSources">
                  {{ t("common.button.done") }}
                </button>
              </div>
            </div>
          </section>
        </section>

        <section v-show="activeTab === 'Launch'" id="game-detail-panel-Launch" role="tabpanel" aria-labelledby="game-detail-tab-Launch" tabindex="0" class="launch-panel">
          <section class="launch-group space-y-4" aria-labelledby="launch-group-exe">
            <div class="detail-heading-row">
              <h3 id="launch-group-exe" class="detail-group-heading">{{ t("game.launch_tab.executable_and_launch_targets") }}</h3>
              <SettingsHelpLink page="Launching-Games" anchor="executables" :topic="t('game.launch_tab.executable_and_launch_targets')" />
            </div>
            <div>
              <div class="field-label-row">
                <label for="detail-exe" class="settings-field-label">{{ t("game.launch_tab.executable_path") }}</label>
                <FieldSaveFeedback v-bind="statusOf('exe_path')" />
              </div>
              <div class="flex gap-2">
                <input
                  v-model="exePath" id="detail-exe"
                  type="text"
                  class="settings-input flex-1 font-mono"
                  :readonly="moving"
                  :aria-invalid="invalidAttr('exe_path')"
                  :aria-describedby="moving ? 'detail-moving-note' : undefined"
                  @change="loadExecutableModifiedTime"
                  @blur="commitText('exe_path')"
                  @keydown.enter.prevent="commitText('exe_path')"
                />
                <button @click="browseExe" class="ui-card-btn" :disabled="moving">
                  <IconFolderOpenFilled class="ui-action-icon" />
                  {{ t("common.button.browse") }}
                </button>
              </div>
              <FieldSaveFeedback v-if="hasError('exe_path')" v-bind="feedbackOf('exe_path')" class="mt-1" />
              <PathStatus :path="exePath" kind="file" />
              <p v-if="moving" id="detail-moving-note" class="text-xs mt-1" style="color: var(--text-muted)">{{ copying ? t("game.launch_tab.being_copied") : t("game.launch_tab.being_moved") }}</p>
            </div>

            <div>
              <h4 class="settings-field-label mb-1">{{ t("game.launch_tab.launch_targets") }}</h4>
              <div class="launch-target-panel">
                <div class="launch-target-row launch-target-card">
                  <div class="launch-target-main">
                    <div v-if="editingDefaultLabel" class="launch-target-form">
                      <label class="launch-target-field">
                        <span class="launch-target-field-label">{{ t("game.launch_tab.label") }}</span>
                        <input
                          ref="defaultLabelInput"
                          v-model="defaultLabelDraft"
                          type="text"
                          class="settings-input w-full"
                          :placeholder="t('game.launch_tab.default')"
                          @keydown.enter.prevent="saveDefaultTarget"
                          @keydown.esc.stop.prevent="cancelEditDefaultTarget"
                        />
                      </label>
                      <label v-if="ownModesSupported" class="launch-target-field">
                        <span class="launch-target-field-label">{{ t("game.launch_tab.runtime_mode") }}</span>
                        <select v-model="defaultLaunchModeDraft" class="settings-input w-full" data-testid="default-target-mode" @keydown.esc.stop.prevent="cancelEditDefaultTarget">
                          <option v-for="option in targetModeOptions(defaultLaunchMode)" :key="option.value" :value="option.value">{{ option.label }}</option>
                        </select>
                      </label>
                      <div class="launch-target-form-actions">
                        <button @click="cancelEditDefaultTarget" class="ui-card-btn">{{ t("common.button.cancel") }}</button>
                        <button
                          @click="saveDefaultTarget"
                          :disabled="savingDefaultLabel"
                          class="ui-card-btn"
                        >
                          {{ savingDefaultLabel ? t("game.launch_tab.saving") : t("game.launch_tab.save_target") }}
                        </button>
                      </div>
                    </div>
                    <div v-else class="launch-target-name-row">
                      <div class="launch-target-name" data-testid="default-target-label"><VersionText :text="defaultTargetDisplayLabel" :versions="[formatVersionTargetLabel(defaultTargetVersion)]" />
                      <span v-if="defaultPartVersion" class="launch-target-version-badge ml-2" data-testid="default-part-version">{{ defaultPartVersion }}</span>
                      </div>
                      <span v-if="ownModeBadge(defaultLaunchMode)" class="launch-target-version-badge launch-target-mode-badge" :title="t('game.launch_tab.runtime_mode_of_this_target')" data-testid="target-mode-badge">{{ ownModeBadge(defaultLaunchMode) }}</span>
                    </div>
                    <div class="launch-target-path" :title="exePath">
                      {{ exePath || t("game.launch_tab.no_executable_selected") }}
                    </div>
                  </div>
                  <button v-if="!isRunning && game && exePath.trim()" :disabled="!!backingUpSaves" @click="launchGame" class="launch-target-action ui-play-btn ui-action-btn">
                    <IconLoader2 v-if="backingUpSaves" class="ui-action-icon animate-spin" aria-hidden="true" />
                    <IconPlayerPlayFilled v-else class="ui-action-icon" />
                    {{ backingUpSaves ? t("game.launch_tab.backing_up_saves") : t("common.button.play") }}
                  </button>
                  <button v-if="game && !editingDefaultLabel" @click="startEditDefaultTarget" class="launch-target-action" :aria-label="t('game.launch_tab.edit_default_target')" data-testid="edit-default-target">
                    {{ t("common.button.edit") }}
                  </button>
                </div>

                <div v-if="loadingLaunchTargets" class="launch-target-empty">
                  {{ t("game.launch_tab.loading_launch_targets") }}
                </div>

                <template
                  v-for="(target, index) in orderedLaunchTargets"
                  :key="target.id"
                >
                  <div
                    v-if="
                      installedLaunchTargets.length > 0 &&
                      index === installedLaunchTargets.length
                    "
                    class="launch-target-separator"
                    role="separator"
                  ></div>
                  <div
                    class="launch-target-card"
                    :data-target-id="target.id"
                    :data-target-kind="target.version_kind || 'ordinary'"
                  >
                    <div v-if="editingTargetId === target.id" class="launch-target-form">
                      <label class="launch-target-field">
                        <span class="launch-target-field-label">{{ t("game.launch_tab.label") }}</span>
                        <input
                          v-model="editTargetLabel"
                          type="text"
                          class="settings-input w-full"
                          :placeholder="editTargetVersion.trim() && !isPartLaunchTarget(target) ? formatVersionTargetLabel(editTargetVersion) : t('game.launch_tab.part')"
                        />
                      </label>
                      <div class="launch-target-field launch-target-field-path">
                        <span class="launch-target-field-label">{{ t("game.launch_tab.path") }}</span>
                        <div class="launch-target-path-input">
                          <input
                            v-model="editTargetPath"
                            type="text"
                            class="settings-input flex-1 min-w-0 font-mono"
                            :placeholder="t('game.launch_tab.path_to_part2_exe')"
                          />
                          <button @click="browseEditTargetPath" class="ui-card-btn">
                            {{ t("common.button.browse") }}
                          </button>
                        </div>
                        <PathStatus :path="editTargetPath" kind="file" />
                      </div>
                      <label class="launch-target-field">
                        <span class="launch-target-field-label">{{ t("game.launch_tab.version_optional") }}</span>
                        <input
                          v-model="editTargetVersion"
                          type="text"
                          class="settings-input w-full"
                          placeholder="0.8.2"
                          data-testid="edit-target-version"
                        />
                      </label>
                      <label v-if="ownModesSupported" class="launch-target-field">
                        <span class="launch-target-field-label">{{ t("game.launch_tab.runtime_mode") }}</span>
                        <select v-model="editTargetLaunchMode" class="settings-input w-full" data-testid="edit-target-mode">
                          <option v-for="option in targetModeOptions(target.launch_mode)" :key="option.value" :value="option.value">{{ option.label }}</option>
                        </select>
                      </label>
                      <div
                        v-if="showEditDetectedFolder"
                        class="launch-target-field launch-target-detected-root"
                        data-testid="edit-target-detected-root"
                      >
                        <span class="launch-target-field-label">{{ t("game.launch_tab.install_folder") }}</span>
                        <div class="launch-target-path" :title="editTargetDetectedRoot">
                          {{ editTargetDetectedRoot }}
                        </div>
                      </div>
                      <div class="launch-target-form-actions">
                        <button
                          v-if="isVersionLaunchTarget(target)"
                          type="button"
                          @click="changeTargetKind(target, { not_a_version: true })"
                          :disabled="savingTargetId === target.id"
                          class="ui-card-btn mr-auto"
                          data-testid="not-a-version-btn"
                        >
                          {{ isPartLaunchTarget(target) ? t("game.launch_tab.not_a_part") : t("game.launch_tab.not_a_version") }}
                        </button>
                        <button
                          v-if="!isPartLaunchTarget(target)"
                          type="button"
                          @click="markLaunchTargetPart(target)"
                          :disabled="savingTargetId === target.id"
                          class="ui-card-btn"
                          :class="{ 'mr-auto': !isVersionLaunchTarget(target) }"
                          :title="t('game.launch_tab.season_episode_or_chapter')"
                          data-testid="mark-part-btn"
                        >
                          {{ t("game.launch_tab.mark_as_part") }}
                        </button>
                        <button @click="cancelEditLaunchTarget" class="ui-card-btn">
                          {{ t("common.button.cancel") }}
                        </button>
                        <button
                          @click="saveLaunchTarget(target)"
                          :disabled="savingTargetId === target.id"
                          class="ui-card-btn"
                        >
                          {{ savingTargetId === target.id ? t("game.launch_tab.saving") : t("game.launch_tab.save_target") }}
                        </button>
                      </div>
                    </div>

                    <div v-else class="launch-target-row">
                      <div class="launch-target-main">
                        <div class="launch-target-name-row">
                          <span class="launch-target-name"><VersionText :text="launchTargetDisplayLabel(target)" :versions="[target.version, formatVersionTargetLabel(target.version)]" /></span>
                          <span v-if="launchTargetVersionBadge(target)" class="launch-target-version-badge">{{ launchTargetVersionBadge(target) }}</span>
                          <span v-if="ownModeBadge(target.launch_mode)" class="launch-target-version-badge launch-target-mode-badge" :title="t('game.launch_tab.runtime_mode_of_this_target')" data-testid="target-mode-badge">{{ ownModeBadge(target.launch_mode) }}</span>
                        </div>
                        <div class="launch-target-path" :title="target.exe_path">
                          {{ target.exe_path }}
                        </div>
                      </div>
                      <div class="launch-target-actions">
                        <div
                          v-if="!isVersionLaunchTarget(target)"
                          class="launch-target-order-actions"
                        >
                          <button
                            @click="moveOrdinaryLaunchTarget(index - installedLaunchTargets.length, -1)"
                            :disabled="index === installedLaunchTargets.length || reorderingLaunchTargets"
                            class="launch-target-order-btn"
                            :aria-label="t('game.launch_tab.move_up', { target: target.label })"
                            :title="t('common.button.move_up')"
                          >
                            <IconChevronUp class="ui-action-icon" />
                          </button>
                          <button
                            @click="moveOrdinaryLaunchTarget(index - installedLaunchTargets.length, 1)"
                            :disabled="index === orderedLaunchTargets.length - 1 || reorderingLaunchTargets"
                            class="launch-target-order-btn"
                            :aria-label="t('game.launch_tab.move_down', { target: target.label })"
                            :title="t('common.button.move_down')"
                          >
                            <IconChevronDown class="ui-action-icon" />
                          </button>
                        </div>
                        <button v-if="!isRunning && game && target.exe_path.trim()" :disabled="!!backingUpSaves" @click="launchTarget(target)" class="launch-target-action ui-play-btn ui-action-btn">
                          <IconPlayerPlayFilled class="ui-action-icon" />
                          {{ t("common.button.play") }}
                        </button>
                        <button
                          v-if="isVersionLaunchTarget(target)"
                          type="button"
                          @click="makeVersionTargetDefault(target)"
                          :disabled="makingDefaultTargetId !== null || deletingTargetId === target.id"
                          class="launch-target-action"
                          data-testid="make-default-btn"
                        >
                          {{ makingDefaultTargetId === target.id ? t("game.launch_tab.switching") : t("game.launch_tab.make_default") }}
                        </button>
                        <button @click="startEditLaunchTarget(target)" class="launch-target-action">
                          {{ t("common.button.edit") }}
                        </button>
                        <!-- Neutral: it forgets the entry and deletes no file. -->
                        <button
                          data-remove="launch-targets"
                          @click="deleteLaunchTarget(target)"
                          :disabled="deletingTargetId === target.id"
                          class="launch-target-action"
                        >
                          {{ deletingTargetId === target.id ? t("game.launch_tab.removing") : t("game.launch_tab.remove_from_list") }}
                        </button>
                        <template v-if="isVersionLaunchTarget(target)">
                          <span v-if="versionWarnings[target.id]" class="text-xs">{{ versionWarnings[target.id] }}</span>
                          <button v-else class="launch-target-action launch-target-action--danger" @click="fileAction('uninstall', target.id)">{{ isPartLaunchTarget(target) ? t("game.launch_tab.uninstall_this_part") : t("game.launch_tab.uninstall_this_version") }}</button>
                        </template>
                      </div>
                    </div>
                  </div>
                </template>

                <div v-if="showAddLaunchTarget" class="launch-target-card">
                  <div class="launch-target-form">
                    <label class="launch-target-field">
                      <span class="launch-target-field-label">{{ t("game.launch_tab.label") }}</span>
                      <input
                        v-model="newTargetLabel"
                        type="text"
                        class="settings-input w-full"
                        :placeholder="newTargetVersion.trim() ? formatVersionTargetLabel(newTargetVersion) : t('game.launch_tab.part')"
                      />
                    </label>
                    <div class="launch-target-field launch-target-field-path">
                      <span class="launch-target-field-label">{{ t("game.launch_tab.path") }}</span>
                      <div class="launch-target-path-input">
                        <input
                          v-model="newTargetPath"
                          type="text"
                          class="settings-input flex-1 min-w-0 font-mono"
                          :placeholder="t('game.launch_tab.path_to_part2_exe')"
                        />
                        <button @click="browseNewTargetPath" class="ui-card-btn">
                          {{ t("common.button.browse") }}
                        </button>
                      </div>
                      <PathStatus :path="newTargetPath" kind="file" />
                    </div>
                    <label class="launch-target-field">
                      <span class="launch-target-field-label">{{ t("game.launch_tab.version_optional") }}</span>
                      <input
                        v-model="newTargetVersion"
                        type="text"
                        class="settings-input w-full"
                        placeholder="0.8.2"
                        data-testid="new-target-version"
                      />
                    </label>
                    <div
                      v-if="showNewDetectedFolder"
                      class="launch-target-field launch-target-detected-root"
                      data-testid="new-target-detected-root"
                    >
                      <span class="launch-target-field-label">{{ t("game.launch_tab.install_folder") }}</span>
                      <div class="launch-target-path" :title="newTargetDetectedRoot">
                        {{ newTargetDetectedRoot }}
                      </div>
                    </div>
                    <div class="launch-target-form-actions">
                      <button @click="cancelAddLaunchTarget" class="ui-card-btn">
                        {{ t("common.button.cancel") }}
                      </button>
                      <button
                        @click="addLaunchTarget"
                        :disabled="addingLaunchTarget"
                        class="ui-card-btn"
                      >
                        {{ addingLaunchTarget ? t("game.launch_tab.adding") : t("game.launch_tab.add_target") }}
                      </button>
                    </div>
                  </div>
                </div>

                <button
                  v-else
                  @click="startAddLaunchTarget"
                  class="launch-target-add-button"
                >
                  {{ t("game.launch_tab.add_launch_target") }}
                </button>
                <button
                  v-if="props.game && isInstalled(props.game)"
                  class="launch-target-add-button"
                  :disabled="isRunning || moving"
                  @click="openInstallArchive({ gameId: props.game.id, anotherVersion: true })"
                >
                  {{ t("game.launch_tab.install_another_version") }}
                </button>
              </div>
            </div>

            <div>
              <div class="field-label-row">
                <label for="detail-command" class="settings-field-label">{{ launchMode === 'custom' ? t("game.launch_tab.command") : t("game.launch_tab.command_line_arguments") }}</label>
                <FieldSaveFeedback v-bind="statusOf('command_line_args')" />
              </div>
              <input
                v-model="commandLineArgs"
                id="detail-command"
                type="text"
                :placeholder="t('game.launch_tab.e_g_gamemoderun_command_fullscreen')"
                class="settings-input w-full font-mono"
                :aria-invalid="invalidAttr('command_line_args')"
                @blur="commitText('command_line_args')"
                @keydown.enter.prevent="commitText('command_line_args')"
              />
              <FieldSaveFeedback v-if="hasError('command_line_args')" v-bind="feedbackOf('command_line_args')" class="mt-1" />
              <p v-if="launchMode === 'custom'" class="text-xs mt-2" style="color: var(--text-muted)">{{ t("game.launch_tab.use_command_for_the_target") }}</p>
            </div>

            <div v-if="htmlTarget">
              <div class="field-label-row">
                <label for="detail-html-player" class="settings-field-label">{{ t("game.launch_tab.opens") }}</label>
                <FieldSaveFeedback v-bind="statusOf('html_player')" />
              </div>
              <select id="detail-html-player" v-model="htmlPlayer" class="settings-input w-full" @change="saveInstantField('html_player')">
                <option v-for="option in HTML_PLAYER_OPTIONS" :key="option.value" :value="option.value">{{ option.value === '' ? (htmlBuiltinDefault ? t("game.launch_tab.use_settings_default_built") : t("game.launch_tab.use_settings_default_system_browser")) : option.label }}</option>
              </select>
              <FieldSaveFeedback v-if="hasError('html_player')" v-bind="feedbackOf('html_player')" class="mt-1" />
              <p class="text-xs mt-2" style="color:var(--text-secondary)">{{ resolvedHtmlPlayer === 'builtin' ? t("game.launch_tab.built_in_player_runs") : resolvedHtmlPlayer === 'browser' ? t("game.launch_tab.opens_your_default_browser_playtime") : t("game.launch_tab.this_launch_mode_runs") }}</p>
              <div v-if="webPlayerExportCount > 0" class="flex flex-wrap gap-2 mt-2">
                <button class="ui-card-btn" @click="openWebPlayerExportsFolder">{{ t("game.launch_tab.open_exports_folder") }}</button>
              </div>
            </div>
            <div v-else-if="webPlayerExportCount > 0" class="flex flex-wrap gap-2">
              <button class="ui-card-btn" @click="openWebPlayerExportsFolder">{{ t("game.launch_tab.open_exports_folder") }}</button>
            </div>
          </section>

          <details
            class="launch-group launch-advanced"
            data-testid="launch-integrations"
            :open="integrationsOpen"
            @toggle="onIntegrationsToggle"
          >
            <!-- tabindex: controller moves only visit elements in FOCUSABLE. -->
            <summary class="launch-advanced-summary" tabindex="0">
              <IconChevronDown class="launch-advanced-chevron" aria-hidden="true" />
              <span class="detail-group-heading">{{ t("game.launch_tab.integrations") }}</span>
              <span class="launch-advanced-state" data-testid="launch-integrations-state">{{ integrationsSummaryText }}</span>
            </summary>
            <div class="space-y-5 pt-4">
              <section v-if="showSteamGameControl(platformCapabilities.platform, steamState)" class="integration-group space-y-2" aria-labelledby="launch-group-steam">
                <div class="detail-heading-row">
                  <h4 id="launch-group-steam" class="integration-heading">Steam</h4>
                  <SettingsHelpLink page="Steam-and-Steam-Deck" topic="Steam" />
                </div>
                <label class="flex items-center justify-between text-sm"><span>{{ t("game.launch_tab.show_in_steam") }}</span>
                  <input :checked="steamState.marked" :disabled="!steamState.eligible" type="checkbox" role="switch" class="sandbox-switch" aria-describedby="detail-steam-note" @change="setSteamMark" />
                </label>
                <p v-if="!steamState.eligible" id="detail-steam-note" class="text-xs" style="color:var(--text-secondary)">{{ steamIneligibleNote(steamState.reason) }}</p>
                <p v-else id="detail-steam-note" class="text-xs" style="color:var(--text-secondary)">{{ steamStateLabel(steamState.state) }}</p>
                <p v-if="steamState.eligible && steamState.mode === 'all-installed'" class="text-xs" style="color:var(--text-secondary)">{{ t("game.launch_tab.settings_puts_all_installed_games") }}</p>
              </section>

              <section v-if="isOpen && game && platformCapabilities.companion_tools" class="integration-group space-y-2">
                <div class="detail-heading-row">
                  <h4 id="game-custom-tools-heading" class="integration-heading">{{ t("game.launch_tab.custom_tools") }}</h4>
                  <SettingsHelpLink page="Launching-Games" anchor="custom-tools" :topic="t('game.launch_tab.custom_tools')" />
                </div>
                <GameCompanionTools :key="game.id" :game-id="game.id" @settings="closeAndNavigate('/settings#custom-tools')" @summary="companionToolsShown = $event" />
              </section>

              <section v-if="isOpen && game" class="integration-group space-y-2" aria-labelledby="launch-group-commands">
                <div class="detail-heading-row">
                  <h4 id="launch-group-commands" class="integration-heading">{{ t("game.launch_tab.launch_commands") }}</h4>
                  <SettingsHelpLink page="Launching-Games" anchor="launch-commands" :topic="t('game.launch_tab.launch_commands')" />
                </div>
                <GameLaunchCommands :key="game.id" :game="libraryGame || game" :windows="platformCapabilities.platform === 'windows'" @settings="closeAndNavigate('/settings#launch-commands')" />
              </section>
            </div>
          </details>
        </section>

        <section v-show="activeTab === 'Compatibility'" id="game-detail-panel-Compatibility" role="tabpanel" aria-labelledby="game-detail-tab-Compatibility" tabindex="0" class="launch-panel">
          <section class="launch-group space-y-4" aria-labelledby="launch-group-runtime">
            <div class="detail-heading-row">
              <h3 id="launch-group-runtime" class="detail-group-heading">{{ t("game.compatibility.runtime") }}</h3>
              <SettingsHelpLink page="Launching-Games" :anchor="platformCapabilities.platform === 'windows' ? 'windows' : 'launch-modes-linux'" :topic="t('game.compatibility.runtime')" />
            </div>
            <div>
              <div class="field-label-row">
                <label for="detail-runtime" class="settings-field-label">{{ t("game.compatibility.runtime_mode") }}</label>
                <FieldSaveFeedback v-bind="statusOf('launch_mode')" />
              </div>
              <select v-model="launchMode" id="detail-runtime" class="settings-input w-full" @change="saveInstantField('launch_mode')">
                <option
                  v-for="option in launchModeOptions"
                  :key="option.value"
                  :value="option.value"
                >
                  {{ option.label }}
                </option>
              </select>
              <FieldSaveFeedback v-if="hasError('launch_mode')" v-bind="feedbackOf('launch_mode')" class="mt-1" />
              <p
                v-if="launchMode === 'auto' && autoResolvedToRpgmakerLinux"
                data-testid="auto-launch-runtime-note"
                class="text-xs mt-2 font-medium"
                style="color: var(--success-text)"
              >
                {{ t("game.compatibility.auto_detect_rpgmaker_linux_runner") }}
              </p>
              <p
                v-else-if="launchMode === 'auto' && autoLaunchRuntime?.runtime === 'easyrpg'"
                data-testid="auto-launch-runtime-note"
                class="text-xs mt-2 font-medium"
                style="color: var(--success-text)"
              >
                {{ t("game.compatibility.auto_detect_easy_rpg_player") }}
              </p>
              <p
                v-else-if="launchMode === 'auto' && easyrpgReasonNote"
                data-testid="auto-launch-runtime-note"
                class="text-xs mt-2"
                style="color: var(--text-secondary)"
              >
                {{ t("game.compatibility.auto_wine_because", { reason: easyrpgReasonNote }) }}
                <button v-if="autoLaunchRuntime?.reason === 'easyrpg_missing'" type="button" class="underline" style="color: var(--brand-text)" @click="closeAndNavigate('/settings#easyrpg')">{{ t("common.button.install") }}</button>
              </p>
              <p
                v-else-if="launchMode === 'auto' && autoLaunchRuntime?.reason === 'wine_settings'"
                data-testid="auto-launch-runtime-note"
                class="text-xs mt-2"
                style="color: var(--text-secondary)"
              >
                {{ t("game.compatibility.auto_detect_wine_proton_wine") }}
              </p>
              <p v-if="ownModeBadge(defaultLaunchMode)" data-testid="default-target-mode-note" class="text-xs mt-2" style="color: var(--text-secondary)">
                {{ t("game.compatibility.play_uses_it_is_set", { own_mode_badge: ownModeBadge(defaultLaunchMode) }) }}
              </p>
              <p v-if="runtimeModeHint" class="text-xs mt-2" style="color: var(--text-muted)">{{ runtimeModeHint }}</p>
              <p
                v-if="launchModeUnavailableOnPlatform"
                class="text-xs mt-2"
                style="color: var(--warning-text)"
              >
                {{ t("game.compatibility.mode_not_here", { system: platformCapabilities.platform === "windows" ? "Windows" : "Linux" }) }}
              </p>
              <p
                v-if="rpgmakerLinuxModeUnavailable"
                class="text-xs mt-2"
                style="color: var(--warning-text)"
              >
                {{ t("game.compatibility.this_game_is_set", { rpgmaker_linux_runner_error: rpgmakerLinuxRunnerError }) }}
              </p>
            </div>

            <div v-if="isRm2kGame" data-testid="easyrpg-choice">
              <template v-if="platformCapabilities.platform === 'windows'">
                <label class="flex items-center justify-between gap-2 text-sm">
                  <span>{{ t("game.compatibility.play_with_easy_rpg") }}</span>
                  <FieldSaveFeedback v-bind="statusOf('easyrpg_mode')" class="ml-auto" />
                  <input type="checkbox" role="switch" class="sandbox-switch" :checked="easyrpgMode === 'on'"
                    data-testid="easyrpg-windows-switch" @change="easyrpgMode = ($event.target as HTMLInputElement).checked ? 'on' : ''; saveInstantField('easyrpg_mode')" />
                </label>
                <p class="text-xs mt-1" style="color: var(--text-secondary)">{{ t("game.compatibility.runs_this_rpgmaker_2000_2003") }}</p>
              </template>
              <template v-else>
                <div class="field-label-row">
                  <label for="detail-easyrpg" class="settings-field-label">{{ t("game.compatibility.easy_rpg_player") }}</label>
                  <FieldSaveFeedback v-bind="statusOf('easyrpg_mode')" />
                </div>
                <select id="detail-easyrpg" v-model="easyrpgMode" class="settings-input w-full" data-testid="easyrpg-select" @change="saveInstantField('easyrpg_mode')">
                  <option value="">{{ t("game.compatibility.default_on_when_installed") }}</option>
                  <option value="on">{{ t("game.compatibility.on") }}</option>
                  <option value="off">{{ t("game.compatibility.off_use_wine_proton") }}</option>
                </select>
                <p class="text-xs mt-1" style="color: var(--text-secondary)">{{ t("game.compatibility.used_by_auto_detect") }}</p>
              </template>
              <FieldSaveFeedback v-if="hasError('easyrpg_mode')" v-bind="feedbackOf('easyrpg_mode')" class="mt-1" />
              <p v-if="easyrpgStatus && !easyrpgStatus.available && easyrpgMode !== 'off'" class="text-xs mt-1" style="color: var(--warning-text)">
                <TText name="game.compatibility.easy_rpg_player_is_not_installed"><template #button="{ text }"><button type="button" class="underline" style="color: var(--brand-text)" @click="closeAndNavigate('/settings#easyrpg')">{{ text }}</button></template></TText>
              </p>
            </div>

            <template v-if="showWineProtonControls && !hideWineControlsForAuto">
              <div>
                <div class="field-label-row">
                  <label for="game-runner" class="settings-field-label">{{ t("game.compatibility.runner_wine_proton") }}</label>
                  <FieldSaveFeedback v-bind="statusOf('proton_version')" />
                </div>
                <select id="game-runner" v-model="protonVersion" class="settings-input w-full" @focus="loadAvailableRunners" @change="saveInstantField('proton_version')">
                  <option value="">{{ loadingRunners ? t("game.compatibility.loading_runners") : t("game.compatibility.use_global_default") }}</option>
                  <option v-for="runner in runnerOptions" :key="runner.path" :value="runner.path">{{ runner.name }}</option>
                </select>
                <FieldSaveFeedback v-if="hasError('proton_version')" v-bind="feedbackOf('proton_version')" class="mt-1" />
              </div>

              <div>
                <div class="flex items-center gap-2">
                  <span class="text-sm font-medium" style="color: var(--text-primary)">{{ t("game.compatibility.use_custom_wine_prefix") }}</span>
                  <FieldSaveFeedback v-bind="statusOf('custom_prefix')" class="ml-auto" />
                  <label class="relative inline-flex items-center cursor-pointer">
                    <input
                      type="checkbox"
                      v-model="useCustomPrefix"
                      :aria-label="t('game.compatibility.use_custom_wine_prefix')"
                      class="sr-only peer"
                      @change="onCustomPrefixToggle"
                    />
                    <div class="ui-toggle"></div>
                  </label>
                </div>
                <p class="text-xs mt-1 pr-12" style="color: var(--text-muted)">
                  {{ t("game.compatibility.wine_prefix_is_the_folder") }}
                </p>
                <FieldSaveFeedback v-if="hasError('custom_prefix') && !useCustomPrefix" v-bind="feedbackOf('custom_prefix')" class="mt-1" />
                <div v-if="useCustomPrefix" class="mt-3 p-4 rounded-lg space-y-4" style="background: var(--bg-inset); border: 1px dashed var(--border);">
                  <div>
                    <label for="detail-prefix" class="settings-field-label mb-1">{{ t("game.compatibility.custom_prefix_path") }}</label>
                    <div class="flex gap-2">
                      <input
                        v-model="customPrefix" id="detail-prefix"
                        type="text"
                        :placeholder="t('game.compatibility.home_user_games_my_game')"
                        class="settings-input flex-1 font-mono text-xs"
                        :readonly="moving"
                        :aria-invalid="invalidAttr('custom_prefix')"
                        @blur="commitText('custom_prefix')"
                        @keydown.enter.prevent="commitText('custom_prefix')"
                      />
                      <button @click="browseCustomPrefix" class="ui-card-btn" :disabled="moving">
                        <IconFolderOpenFilled class="ui-action-icon" />
                        {{ t("common.button.browse") }}
                      </button>
                    </div>
                    <FieldSaveFeedback v-if="hasError('custom_prefix')" v-bind="feedbackOf('custom_prefix')" class="mt-1" />
                    <PathStatus :path="customPrefix" kind="dir" />
                  </div>

                  <div class="flex gap-2"><button class="ui-card-btn" @click="openPrefixTool('winecfg')">{{ t("game.compatibility.winecfg") }}</button><button class="ui-card-btn" @click="openPrefixTool('winetricks')">{{ t("game.compatibility.winetricks") }}</button></div>
                  <div v-if="wineControlsVisibility.showRtpInstaller" class="pt-3 border-t border-[var(--border)] space-y-1" data-testid="rtp-installer">
                    <button
                      type="button"
                      class="ui-card-btn detail-target"
                      aria-describedby="detail-rtp-help"
                      @click="installRtpsToPrefix"
                    >
                      {{ t("game.compatibility.install_rpgmaker_runtime_files_rtp") }}
                    </button>
                    <p id="detail-rtp-help" class="detail-help-text">
                      {{ t("game.compatibility.older_rpgmaker_games_2000") }}
                    </p>
                  </div>
                </div>
              </div>
            </template>
          </section>

          <GameRunnerOptions v-if="isOpen && game && platformCapabilities.rpgmaker_linux" :key="game.id" v-model:scripts="runnerScripts" v-model:version="nwjsVersion"
            class="launch-group" :game-id="game.id" :request="runnerOptionsRequest" :launch-arguments="commandLineArgs"
            :scripts-feedback="feedbackOf('runner_scripts')" :version-feedback="feedbackOf('nwjs_version')"
            @save-scripts="saveInstantField('runner_scripts')" @save-version="saveInstantField('nwjs_version')" @settings="closeAndNavigate('/settings#tools')" />

          <section class="launch-group space-y-4" aria-labelledby="launch-group-isolation">
            <div class="detail-heading-row">
              <h3 id="launch-group-isolation" class="detail-group-heading">{{ t("game.compatibility.isolation") }}</h3>
              <SettingsHelpLink page="Launching-Games" anchor="sandbox" :topic="t('game.compatibility.isolation')" />
            </div>
            <div class="space-y-2">
              <label class="flex items-center justify-between gap-2 text-sm">
                <span>{{ t("game.compatibility.run_in_sandbox") }}</span>
                <FieldSaveFeedback v-bind="statusOf('sandbox_enabled')" class="ml-auto" />
                <input v-model="sandboxEnabled" type="checkbox" role="switch" class="sandbox-switch" aria-describedby="detail-sandbox-note" :disabled="sandboxSwitchState(resolvedPlayer, sandboxStatus).disabled" @change="saveInstantField('sandbox_enabled')" />
              </label>
              <FieldSaveFeedback v-if="hasError('sandbox_enabled')" v-bind="feedbackOf('sandbox_enabled')" />
              <p id="detail-sandbox-note" class="text-xs" style="color:var(--text-secondary)">{{ sandboxSwitchState(resolvedPlayer, sandboxStatus).note }} <button v-if="sandboxSwitchState(resolvedPlayer, sandboxStatus).needsSettings" class="underline" style="color:var(--brand-text)" @click="closeAndNavigate('/settings#sandbox')">{{ t("game.compatibility.set_up") }}</button></p>
              <p v-if="sandboxEnabled && showWineProtonControls" class="text-xs" style="color:var(--text-secondary)">{{ t("game.compatibility.in_the_sandbox_a_wine") }}</p>
              <button v-if="sandboxStatus?.status === 'ready'" type="button" class="ui-card-btn" @click="openSandboxFolder">{{ t("game.compatibility.open_sandbox_folder") }}</button>
            </div>
            <div class="space-y-2">
              <label class="flex items-center justify-between gap-2 text-sm">
                <span>{{ t("game.compatibility.no_internet") }}</span>
                <FieldSaveFeedback v-bind="statusOf('block_network')" class="ml-auto" />
                <input v-model="blockNetwork" type="checkbox" role="switch" class="sandbox-switch" aria-describedby="detail-network-note" :disabled="networkSwitchState(resolvedPlayer, platformCapabilities.platform, sandboxEnabled, blockNetwork).disabled" @change="saveInstantField('block_network')" />
              </label>
              <FieldSaveFeedback v-if="hasError('block_network')" v-bind="feedbackOf('block_network')" />
              <p id="detail-network-note" class="text-xs" style="color:var(--text-secondary)">{{ networkSwitchState(resolvedPlayer, platformCapabilities.platform, sandboxEnabled, blockNetwork).note }}</p>
            </div>
          </section>

          <details
            v-if="hasAdvancedLaunchOptions"
            class="launch-group launch-advanced"
            data-testid="launch-advanced"
            :open="advancedOpen"
            @toggle="onAdvancedToggle"
          >
            <summary class="launch-advanced-summary" tabindex="0">
              <IconChevronDown class="launch-advanced-chevron" aria-hidden="true" />
              <span class="detail-group-heading">{{ t("game.compatibility.advanced") }}</span>
              <span class="launch-advanced-state" data-testid="launch-advanced-state">{{ advancedActive.length ? t("game.compatibility.advanced_changed", { number: advancedActive.length, names: advancedActive.join(t("common.list_separator")) }) : t("game.compatibility.all_at_default") }}</span>
            </summary>
            <div class="space-y-4 pt-4" @change="advancedTouched = true" @input="advancedTouched = true">
              <!-- A link inside <summary> would toggle the group, so the Advanced help link opens its body. -->
              <div class="detail-heading-row">
                <p class="detail-help-text">{{ t("game.compatibility.options_most_games_do") }}</p>
                <SettingsHelpLink page="Launching-Games" :anchor="platformCapabilities.platform === 'windows' ? 'windows' : 'gamemode-mangohud-and-gamescope-linux'" :topic="t('game.compatibility.advanced')" />
              </div>
              <div v-if="platformCapabilities.platform === 'linux'" class="grid grid-cols-1 gap-4 sm:grid-cols-3">
                <div v-for="tool in (['gamemode', 'mangohud', 'gamescope'] as const)" :key="tool">
                  <div class="field-label-row">
                    <label :for="`detail-${tool}`" class="settings-field-label">{{ performanceToolName(tool) }}</label>
                    <FieldSaveFeedback v-bind="statusOf(tool)" />
                  </div>
                  <select :id="`detail-${tool}`" :value="toolOverrides[tool].value" @change="toolOverrides[tool].value = ($event.target as HTMLSelectElement).value as 'default' | 'on' | 'off'; saveInstantField(tool)" class="settings-input w-full" :aria-describedby="`detail-${tool}-note`" :disabled="performanceToolState(tool, performanceTools[tool], sandboxEnabled, launchMode).disabled">
                    <option value="default">{{ performanceDefaults[tool] ? t("game.compatibility.default") : t("game.compatibility.default_off") }}</option><option value="on">{{ t("game.compatibility.on") }}</option><option value="off">{{ t("game.compatibility.off") }}</option>
                  </select>
                  <FieldSaveFeedback v-if="hasError(tool)" v-bind="feedbackOf(tool)" class="mt-1" />
                  <p :id="`detail-${tool}-note`" class="text-xs" style="color:var(--text-secondary)">{{ performanceToolState(tool, performanceTools[tool], sandboxEnabled, launchMode).note }}</p>
                </div>
              </div>
              <div v-if="platformCapabilities.platform === 'linux' && gamescopeOn" class="grid grid-cols-2 gap-4" data-testid="gamescope-overrides">
                <p class="col-span-2 text-xs" style="color:var(--text-secondary)">{{ t("game.compatibility.gamescope_options_for_this_game") }}</p>
                <div>
                  <div class="field-label-row">
                    <label for="detail-gamescope-resolution" class="settings-field-label">{{ t("game.compatibility.game_resolution") }}</label>
                    <FieldSaveFeedback v-bind="statusOf('gamescope_resolution')" />
                  </div>
                  <input id="detail-gamescope-resolution" v-model="gamescopeResolution" type="text" class="settings-input w-full" :placeholder="t('game.compatibility.settings_value_for_example_816x624')" :aria-invalid="invalidAttr('gamescope_resolution')"
                    @blur="commitText('gamescope_resolution')" @keydown.enter.prevent="commitText('gamescope_resolution')" />
                  <FieldSaveFeedback v-if="hasError('gamescope_resolution')" v-bind="feedbackOf('gamescope_resolution')" class="mt-1" />
                </div>
                <div>
                  <div class="field-label-row">
                    <label for="detail-gamescope-scaler" class="settings-field-label">{{ t("game.compatibility.scaler") }}</label>
                    <FieldSaveFeedback v-bind="statusOf('gamescope_scaler')" />
                  </div>
                  <select id="detail-gamescope-scaler" v-model="gamescopeScaler" class="settings-input w-full" @change="saveInstantField('gamescope_scaler')">
                    <option value="">{{ t("game.compatibility.settings_value") }}</option>
                    <option v-for="option in SCALER_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
                  </select>
                  <FieldSaveFeedback v-if="hasError('gamescope_scaler')" v-bind="feedbackOf('gamescope_scaler')" class="mt-1" />
                </div>
                <div>
                  <div class="field-label-row">
                    <label for="detail-gamescope-filter" class="settings-field-label">{{ t("game.compatibility.filter") }}</label>
                    <FieldSaveFeedback v-bind="statusOf('gamescope_filter')" />
                  </div>
                  <select id="detail-gamescope-filter" v-model="gamescopeFilter" class="settings-input w-full" @change="saveInstantField('gamescope_filter')">
                    <option value="">{{ t("game.compatibility.settings_value") }}</option>
                    <option v-for="option in FILTER_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
                  </select>
                  <FieldSaveFeedback v-if="hasError('gamescope_filter')" v-bind="feedbackOf('gamescope_filter')" class="mt-1" />
                </div>
                <div>
                  <div class="field-label-row">
                    <label for="detail-gamescope-args" class="settings-field-label">{{ t("game.compatibility.extra_arguments") }}</label>
                    <FieldSaveFeedback v-bind="statusOf('gamescope_args')" />
                  </div>
                  <input id="detail-gamescope-args" v-model="gamescopeArgs" type="text" class="settings-input w-full font-mono" :placeholder="t('game.compatibility.added_after_the_settings_arguments')" :aria-invalid="invalidAttr('gamescope_args')"
                    @blur="commitText('gamescope_args')" @keydown.enter.prevent="commitText('gamescope_args')" />
                  <FieldSaveFeedback v-if="hasError('gamescope_args')" v-bind="feedbackOf('gamescope_args')" class="mt-1" />
                </div>
              </div>

              <div v-if="platformCapabilities.japanese_locale" data-testid="japanese-locale-row">
                <div class="flex items-center gap-2">
                  <span class="text-sm font-medium" style="color: var(--text-primary)">
                    {{ japaneseLocale.label }}
                  </span>
                  <FieldSaveFeedback v-bind="statusOf('run_japanese_locale')" class="ml-auto" />
                  <label class="relative inline-flex items-center" :class="japaneseLocale.disabled ? 'cursor-not-allowed' : 'cursor-pointer'">
                    <input
                      type="checkbox"
                      v-model="runJapaneseLocale"
                      :aria-label="japaneseLocale.label"
                      :aria-describedby="japaneseLocale.note ? 'japanese-locale-note' : undefined"
                      :disabled="japaneseLocale.disabled"
                      class="sr-only peer"
                      @change="saveInstantField('run_japanese_locale')"
                    />
                    <div class="ui-toggle"></div>
                  </label>
                </div>
                <p class="text-xs mt-1 pr-12" style="color: var(--text-muted)">
                  {{ t("game.compatibility.turn") }}
                </p>
                <FieldSaveFeedback v-if="hasError('run_japanese_locale')" v-bind="feedbackOf('run_japanese_locale')" class="mt-1" />
                <p
                  v-if="japaneseLocale.note"
                  id="japanese-locale-note"
                  class="text-xs mt-1 pr-12"
                  style="color: var(--text-muted)"
                  data-testid="japanese-locale-note"
                >
                  {{ japaneseLocale.note }}
                  <button v-if="japaneseLocale.needsSettings" type="button" :aria-label="t('game.compatibility.set_up_locale_emulator')" class="underline" style="color:var(--brand-text)" @click="closeAndNavigate(WINDOWS_TOOLS_ROUTE)">{{ t("game.compatibility.set_up") }}</button>
                </p>
              </div>

              <div v-if="platformCapabilities.wayland">
                <div class="field-label-row">
                  <label for="detail-display-server" class="settings-field-label">{{ t("game.compatibility.display_server") }}</label>
                  <FieldSaveFeedback v-bind="statusOf('display_server')" class="ml-auto" />
                  <SettingsHelpLink page="Launching-Games" anchor="display-server-linux" :topic="t('game.compatibility.display_server')" />
                </div>
                <select id="detail-display-server" v-model="displayServer" class="settings-input w-full" @change="saveInstantField('display_server')"
                  :aria-describedby="displayServerNote ? 'detail-display-help detail-display-note' : 'detail-display-help'">
                  <option v-for="option in displayOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
                </select>
                <FieldSaveFeedback v-if="hasError('display_server')" v-bind="feedbackOf('display_server')" class="mt-1" />
                <p id="detail-display-help" class="text-xs mt-1" style="color: var(--text-secondary)">
                  {{ t("game.compatibility.how_the_game_window_connects") }}
                </p>
                <p v-if="displayServerNote" id="detail-display-note" class="text-xs mt-1" style="color: var(--text-secondary)">
                  {{ displayServerNote }}
                </p>
              </div>

              <div v-if="platformCapabilities.wayland">
                <div class="flex items-center gap-2">
                  <span class="text-sm font-medium" style="color: var(--text-primary)">
                    {{ t("game.compatibility.xwayland_fixes") }}
                  </span>
                  <FieldSaveFeedback v-bind="statusOf('run_wayland')" class="ml-auto" />
                  <label class="relative inline-flex items-center cursor-pointer">
                    <input
                      type="checkbox"
                      v-model="runWayland"
                      :aria-label="t('game.compatibility.xwayland_fixes')"
                      class="sr-only peer"
                      @change="saveInstantField('run_wayland')"
                    />
                    <div class="ui-toggle"></div>
                  </label>
                </div>
                <p class="text-xs mt-1 pr-12" style="color: var(--text-muted)">
                  {{ t("game.compatibility.xwayland_runs_x11_games") }}
                </p>
                <FieldSaveFeedback v-if="hasError('run_wayland')" v-bind="feedbackOf('run_wayland')" class="mt-1" />
              </div>

              <div v-if="showCheatEngineRow">
                <div class="flex items-center gap-2">
                  <span class="text-sm font-medium" style="color: var(--text-primary)">
                    {{ t("game.compatibility.start_cheat_engine") }}
                  </span>
                  <span
                    v-if="!ceInstalled"
                    id="detail-ce-missing"
                    class="text-xs px-1.5 py-0.5 rounded-sm font-semibold"
                    style="background: var(--bg-overlay); color: var(--text-secondary); border: 1px solid var(--border)"
                  >
                    {{ t("game.compatibility.not_installed") }}
                  </span>
                  <FieldSaveFeedback v-bind="statusOf('auto_inject_ce')" class="ml-auto" />
                  <label
                    class="relative inline-flex items-center"
                    :class="ceInstalled ? 'cursor-pointer' : 'cursor-not-allowed'"
                  >
                    <input
                      type="checkbox"
                      v-model="autoInjectCe"
                      :aria-label="t('game.compatibility.start_cheat_engine')"
                      :aria-describedby="ceInstalled ? 'detail-ce-help' : 'detail-ce-missing detail-ce-help'"
                      :disabled="!ceInstalled"
                      class="sr-only peer"
                      @change="saveInstantField('auto_inject_ce')"
                    />
                    <div class="ui-toggle"></div>
                  </label>
                </div>
                <p id="detail-ce-help" class="text-xs mt-1 pr-12" style="color: var(--text-muted)">
                  {{ t("game.compatibility.cheat_engine_help") }}
                  <button v-if="!ceInstalled" type="button" class="underline" style="color: var(--brand-text)" @click="closeAndNavigate('/settings#tools')">{{ t("game.compatibility.install_in_settings") }}</button>
                </p>
                <FieldSaveFeedback v-if="hasError('auto_inject_ce')" v-bind="feedbackOf('auto_inject_ce')" class="mt-1" />
              </div>
            </div>
          </details>
        </section>

        <section v-show="activeTab === 'Journal'" id="game-detail-panel-Journal" role="tabpanel" aria-labelledby="game-detail-tab-Journal" tabindex="0" class="journal-panel space-y-6">
          <p v-if="loadingJournal && !sessions.length && !versionEvents.length" role="status">{{ t("game.journal.loading_play_sessions") }}</p>
          <div v-else-if="journalError" role="alert">
            <p>{{ t("game.journal.could_not_load_play_sessions", { journal_error: journalError }) }}</p>
            <button class="ui-card-btn mt-3 min-h-11" @click="loadJournal">{{ t("common.button.retry") }}</button>
          </div>
          <template v-else>
            <div v-if="!sessions.length && !versionEvents.length" class="journal-empty">
              <IconHistory class="journal-empty-icon" aria-hidden="true" />
              <p class="font-semibold">{{ t("game.journal.no_sessions_have_been_recorded") }}</p>
              <p class="journal-empty-text">
                {{ t("game.journal.each_time_you_play") }}
              </p>
              <button
                v-if="!isRunning && !needsSetup"
                type="button"
                class="ui-card-btn mt-1"
                @click="launchGame"
              >
                <IconPlayerPlayFilled class="ui-action-icon" aria-hidden="true" />{{ t("game.journal.play_now") }}
              </button>
            </div>
            <div v-if="beforeJournal > 0" class="journal-before">
              <span>{{ t("game.journal.played_before_wlib_tracked_sessions") }}</span><span>{{ journalDuration(beforeJournal) }}</span>
            </div>
            <div v-for="group in journalGroups" :key="group.key" class="journal-version" :data-journal-version="group.key || 'unknown'">
              <div class="journal-version-head">
                <h3 class="font-semibold break-words" :class="{ 'font-mono': group.key }">{{ group.key ? group.version : t("game.journal.unknown_version") }}</h3>
                <span v-if="group.isDefault" class="journal-badge journal-badge--default" data-testid="journal-state-badge">{{ t("game.journal.default") }}</span>
                <span v-else-if="group.isOnDisk" class="journal-badge journal-badge--disk" data-testid="journal-state-badge">{{ t("game.journal.on_disk") }}</span>
              </div>
              <p class="text-sm mt-1 mb-3" style="color: var(--text-secondary)">
                <template v-if="group.notPlayed">{{ t("game.journal.not_played") }}</template>
                <template v-else>
                  {{ journalDuration(group.duration) }} · {{ tCountPlain("common.count.sessions", group.sessions.length) }} · {{ dayText(group.lastPlayed) ? t("game.journal.last_played", { date: dayText(group.lastPlayed) }) : t("game.journal.last_played_never") }}
                </template>
              </p>
              <ul v-if="group.events.length" class="journal-events" :aria-label="t('game.journal.version_history')">
                <li v-for="event in group.events" :key="event.id" class="journal-event">
                  <span class="journal-event-kind">{{ versionEventLabel(event.kind) }}</span>
                  <time :datetime="event.at" :title="dayTimeText(event.at)" class="journal-event-date">{{ dayText(event.at) }}</time>
                </li>
              </ul>
              <ul v-if="group.sessions.length" class="journal-sessions">
                <li v-for="session in group.sessions" :key="session.id" class="journal-session">
                  <time :datetime="session.started_at">{{ dayTimeText(session.started_at) }}</time>
                  <span v-if="isRunning && !session.ended_at && session.id === newestSessionId" class="text-sm">{{ t("game.journal.in_progress") }}</span>
                  <span class="journal-duration">{{ journalDuration(session.duration_seconds) }}</span>
                </li>
              </ul>
            </div>
          </template>
        </section>

        <section v-show="activeTab === 'Info'" id="game-detail-panel-Info" role="tabpanel" aria-labelledby="game-detail-tab-Info" tabindex="0" class="launch-panel">
          <section class="launch-group space-y-4" aria-labelledby="info-main-heading">
            <h3 id="info-main-heading" class="detail-group-heading">{{ t("game.info.main_details") }}</h3>
            <div class="info-grid">
              <div class="info-third">
                <div class="field-label-row">
                  <label for="detail-version" class="settings-field-label">{{ t("game.info.version") }}</label>
                  <FieldSaveFeedback v-bind="statusOf('version')" />
                </div>
                <input
                  v-model="version" id="detail-version"
                  type="text"
                  :placeholder="t('game.info.v1')"
                  class="settings-input w-full font-mono"
                  style="color: var(--brand-text)"
                  :aria-invalid="invalidAttr('version')"
                  @blur="commitText('version')"
                  @keydown.enter.prevent="commitText('version')"
                />
                <FieldSaveFeedback v-if="hasError('version')" v-bind="feedbackOf('version')" class="mt-1" />
              </div>

              <div class="info-third">
                <div class="field-label-row">
                  <label for="detail-finished-version" class="settings-field-label">{{ t("game.info.finished_version") }}</label>
                  <FieldSaveFeedback v-bind="statusOf('finished_version')" />
                </div>
                <input
                  v-model="finishedVersion" id="detail-finished-version"
                  type="text"
                  :placeholder="t('game.info.not_finished')"
                  class="settings-input w-full font-mono"
                  style="color: var(--brand-text)"
                  :aria-invalid="invalidAttr('finished_version')"
                  @blur="commitText('finished_version')"
                  @keydown.enter.prevent="commitText('finished_version')"
                />
                <FieldSaveFeedback v-if="hasError('finished_version')" v-bind="feedbackOf('finished_version')" class="mt-1" />
              </div>

              <div class="info-third lock-scope">
                <div class="field-label-row">
                  <label for="detail-engine" class="settings-field-label">{{ t("game.info.engine") }}</label>
                  <FieldLockMark field="engine" :state="lockStateOf('engine')" @show="showLocks" />
                  <FieldSaveFeedback v-bind="statusOf('engine')" class="ml-auto" />
                  <button
                    v-if="sourceUserSet.engine"
                    type="button"
                    class="field-reset-btn"
                    data-testid="reset-field-engine"
                    :data-reset-locked="isFieldProtected('engine') ? 'true' : 'false'"
                    :disabled="sourcesBusy || lockBusy || isFieldProtected('engine')"
                    :aria-describedby="isFieldProtected('engine') ? 'detail-lock-desc-engine' : undefined"
                    :title="resetGuardReason('engine') || resetTooltip('engine', sourceUserSet.engine)"
                    :aria-label="resetGuardReason('engine') || resetTooltip('engine', sourceUserSet.engine)"
                    @click="resetFieldToSource('engine')"
                  >
                    <IconArrowBackUp class="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{{ t("common.button.reset") }}</span>
                  </button>
                </div>
                <p id="detail-lock-desc-engine" class="sr-only">{{ resetGuardReason('engine') || fieldLockDescription('engine', lockStateOf('engine')) }}</p>
                <select id="detail-engine" v-model="engine" class="settings-input w-full" :aria-describedby="lockNoteId('engine')" :aria-invalid="invalidAttr('engine')" @change="saveInstantField('engine')">
                  <option v-for="option in ENGINE_OPTIONS" :key="option" :value="option">{{ engineLabel(option) }}</option>
                </select>
                <FieldSaveFeedback v-if="hasError('engine')" v-bind="feedbackOf('engine')" class="mt-1" />
              </div>

              <div class="info-full lock-scope">
                <div class="field-label-row">
                  <label for="detail-title" class="settings-field-label">{{ t("game.info.title") }}</label>
                  <FieldLockMark field="title" :state="lockStateOf('title')" @show="showLocks" />
                  <FieldSaveFeedback v-bind="statusOf('title')" class="ml-auto" />
                  <button
                    v-if="sourceUserSet.title"
                    type="button"
                    class="field-reset-btn"
                    data-testid="reset-field-title"
                    :data-reset-locked="isFieldProtected('title') ? 'true' : 'false'"
                    :disabled="sourcesBusy || lockBusy || isFieldProtected('title')"
                    :aria-describedby="isFieldProtected('title') ? 'detail-lock-desc-title' : undefined"
                    :title="resetGuardReason('title') || resetTooltip('title', sourceUserSet.title)"
                    :aria-label="resetGuardReason('title') || resetTooltip('title', sourceUserSet.title)"
                    @click="resetFieldToSource('title')"
                  >
                    <IconArrowBackUp class="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{{ t("common.button.reset") }}</span>
                  </button>
                </div>
                <p id="detail-lock-desc-title" class="sr-only">{{ resetGuardReason('title') || fieldLockDescription('title', lockStateOf('title')) }}</p>
                <input v-model="title" id="detail-title" :aria-describedby="lockNoteId('title')" type="text" class="settings-input w-full" :aria-invalid="invalidAttr('title')" @blur="commitText('title')" @keydown.enter.prevent="commitText('title')" />
                <FieldSaveFeedback v-if="hasError('title')" v-bind="feedbackOf('title')" class="mt-1" />
              </div>

              <div class="info-half lock-scope">
                <div class="field-label-row">
                  <label for="detail-developer" class="settings-field-label">{{ t("game.info.developer") }}</label>
                  <FieldLockMark field="developer" :state="lockStateOf('developer')" @show="showLocks" />
                  <FieldSaveFeedback v-bind="statusOf('developer')" class="ml-auto" />
                  <button
                    v-if="sourceUserSet.developer"
                    type="button"
                    class="field-reset-btn"
                    data-testid="reset-field-developer"
                    :data-reset-locked="isFieldProtected('developer') ? 'true' : 'false'"
                    :disabled="sourcesBusy || lockBusy || isFieldProtected('developer')"
                    :aria-describedby="isFieldProtected('developer') ? 'detail-lock-desc-developer' : undefined"
                    :title="resetGuardReason('developer') || resetTooltip('developer', sourceUserSet.developer)"
                    :aria-label="resetGuardReason('developer') || resetTooltip('developer', sourceUserSet.developer)"
                    @click="resetFieldToSource('developer')"
                  >
                    <IconArrowBackUp class="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{{ t("common.button.reset") }}</span>
                  </button>
                </div>
                <p id="detail-lock-desc-developer" class="sr-only">{{ resetGuardReason('developer') || fieldLockDescription('developer', lockStateOf('developer')) }}</p>
                <input v-model="developer" id="detail-developer" :aria-describedby="lockNoteId('developer')" type="text" :placeholder="t('game.info.creator_or_studio')" class="settings-input w-full" :aria-invalid="invalidAttr('developer')" @blur="commitText('developer')" @keydown.enter.prevent="commitText('developer')" />
                <FieldSaveFeedback v-if="hasError('developer')" v-bind="feedbackOf('developer')" class="mt-1" />
              </div>

              <div class="info-half">
                <div class="field-label-row">
                  <label for="detail-publisher" class="settings-field-label">{{ t("game.info.publisher") }}</label>
                  <FieldSaveFeedback v-bind="statusOf('publisher')" class="ml-auto" />
                </div>
                <input v-model="publisher" id="detail-publisher" type="text" :placeholder="t('game.info.publisher_or_distributor')" class="settings-input w-full" :aria-invalid="invalidAttr('publisher')" @blur="commitText('publisher')" @keydown.enter.prevent="commitText('publisher')" />
                <FieldSaveFeedback v-if="hasError('publisher')" v-bind="feedbackOf('publisher')" class="mt-1" />
              </div>
            </div>
          </section>

          <section class="launch-group space-y-4" aria-labelledby="info-more-heading">
            <h3 id="info-more-heading" class="detail-group-heading">{{ t("game.info.more_details") }}</h3>
            <div class="info-grid">
              <div class="info-full lock-scope">
                <div class="field-label-row">
                  <label for="detail-overview" class="settings-field-label">{{ t("game.info.description") }}</label>
                  <FieldLockMark field="overview" :state="lockStateOf('overview')" @show="showLocks" />
                  <FieldSaveFeedback v-bind="statusOf('overview')" class="ml-auto" />
                  <button
                    v-if="sourceUserSet.overview"
                    type="button"
                    class="field-reset-btn"
                    data-testid="reset-field-overview"
                    :data-reset-locked="isFieldProtected('overview') ? 'true' : 'false'"
                    :disabled="sourcesBusy || lockBusy || isFieldProtected('overview')"
                    :aria-describedby="isFieldProtected('overview') ? 'detail-lock-desc-overview' : undefined"
                    :title="resetGuardReason('overview') || resetTooltip('overview', sourceUserSet.overview)"
                    :aria-label="resetGuardReason('overview') || resetTooltip('overview', sourceUserSet.overview)"
                    @click="resetFieldToSource('overview')"
                  >
                    <IconArrowBackUp class="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{{ t("common.button.reset") }}</span>
                  </button>
                </div>
                <p id="detail-lock-desc-overview" class="sr-only">{{ resetGuardReason('overview') || fieldLockDescription('overview', lockStateOf('overview')) }}</p>
                <textarea v-model="overview" id="detail-overview" :aria-describedby="lockNoteId('overview')" rows="6" :placeholder="t('game.info.what_the_game_is_about')" class="settings-input w-full" :aria-invalid="invalidAttr('overview')" @blur="commitText('overview')" />
                <FieldSaveFeedback v-if="hasError('overview')" v-bind="feedbackOf('overview')" class="mt-1" />
              </div>

              <div class="info-full lock-scope">
                <div class="field-label-row">
                  <label for="detail-language" class="settings-field-label">{{ t("game.info.languages") }}</label>
                  <FieldLockMark field="language" :state="lockStateOf('language')" @show="showLocks" />
                  <FieldSaveFeedback v-bind="statusOf('language')" class="ml-auto" />
                  <button
                    v-if="sourceUserSet.language"
                    type="button"
                    class="field-reset-btn"
                    data-testid="reset-field-language"
                    :data-reset-locked="isFieldProtected('language') ? 'true' : 'false'"
                    :disabled="sourcesBusy || lockBusy || isFieldProtected('language')"
                    :aria-describedby="isFieldProtected('language') ? 'detail-lock-desc-language' : undefined"
                    :title="resetGuardReason('language') || resetTooltip('language', sourceUserSet.language)"
                    :aria-label="resetGuardReason('language') || resetTooltip('language', sourceUserSet.language)"
                    @click="resetFieldToSource('language')"
                  >
                    <IconArrowBackUp class="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{{ t("common.button.reset") }}</span>
                  </button>
                </div>
                <p id="detail-lock-desc-language" class="sr-only">{{ resetGuardReason('language') || fieldLockDescription('language', lockStateOf('language')) }}</p>
                <input v-model="language" id="detail-language" :aria-describedby="lockNoteId('language')" type="text" :placeholder="t('game.info.english_japanese')" class="settings-input w-full" :aria-invalid="invalidAttr('language')" @blur="commitText('language')" @keydown.enter.prevent="commitText('language')" />
                <FieldSaveFeedback v-if="hasError('language')" v-bind="feedbackOf('language')" class="mt-1" />
                <p v-if="languageTags.length" class="text-xs mt-1" style="color: var(--text-muted)">
                  {{ t("game.info.filter_tags", { tags: languageTags.join(t("common.list_separator")) }) }}
                </p>
              </div>

              <div class="info-third">
                <div class="field-label-row">
                  <label for="detail-release-date" class="settings-field-label">{{ t("game.info.release_date") }}</label>
                  <FieldSaveFeedback v-bind="statusOf('release_date')" class="ml-auto" />
                </div>
                <input v-model="releaseDate" id="detail-release-date" type="text" inputmode="numeric" :placeholder="t('game.info.yyyy_mm_dd')" class="settings-input w-full font-mono" :aria-invalid="invalidAttr('release_date')" @blur="commitText('release_date')" @keydown.enter.prevent="commitText('release_date')" />
                <FieldSaveFeedback v-if="hasError('release_date')" v-bind="feedbackOf('release_date')" class="mt-1" />
              </div>

              <div class="info-third">
                <div class="field-label-row">
                  <label for="detail-development-status" class="settings-field-label">{{ t("game.info.development_status") }}</label>
                  <FieldSaveFeedback v-bind="statusOf('development_status')" class="ml-auto" />
                </div>
                <select v-model="developmentStatus" id="detail-development-status" class="settings-input w-full" :aria-invalid="invalidAttr('development_status')" @change="saveInstantField('development_status')">
                  <option value="">{{ t("game.info.not_set_use_source_status") }}</option>
                  <option v-for="option in developmentStatusOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
                </select>
                <FieldSaveFeedback v-if="hasError('development_status')" v-bind="feedbackOf('development_status')" class="mt-1" />
              </div>

              <div class="info-third">
                <div class="field-label-row">
                  <label for="detail-translation-status" class="settings-field-label">{{ t("game.info.translation_status") }}</label>
                  <FieldSaveFeedback v-bind="statusOf('translation_status')" class="ml-auto" />
                </div>
                <select v-model="translationStatus" id="detail-translation-status" class="settings-input w-full" :aria-invalid="invalidAttr('translation_status')" @change="saveInstantField('translation_status')">
                  <option value="">{{ t("game.info.not_set") }}</option>
                  <option v-for="option in translationStatusOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
                </select>
                <FieldSaveFeedback v-if="hasError('translation_status')" v-bind="feedbackOf('translation_status')" class="mt-1" />
              </div>

              <div class="info-full">
                <GameSeriesFields :game="game" :suggestions="seriesSuggestions" />
              </div>
            </div>
            <details class="launch-advanced" data-testid="info-other-titles" :open="otherTitlesOpen || hasError('original_title') || hasError('aliases')" @toggle="otherTitlesOpen = ($event.target as HTMLDetailsElement).open">
              <summary class="launch-advanced-summary" tabindex="0">
                <IconChevronDown class="launch-advanced-chevron" aria-hidden="true" />
                <span class="detail-group-heading">{{ t("game.info.other_titles") }}</span>
                <span class="launch-advanced-state">{{ otherTitlesState }}</span>
              </summary>
              <div class="info-grid mt-3">
                <div class="info-full lock-scope">
                  <div class="field-label-row">
                    <label for="detail-original-title" class="settings-field-label">{{ t("game.info.original_title") }}</label>
                    <FieldLockMark field="original_title" :state="lockStateOf('original_title')" @show="showLocks" />
                    <FieldSaveFeedback v-bind="statusOf('original_title')" class="ml-auto" />
                    <button
                      v-if="sourceUserSet.original_title"
                      type="button"
                      class="field-reset-btn"
                      data-testid="reset-field-original_title"
                      :data-reset-locked="isFieldProtected('original_title') ? 'true' : 'false'"
                      :disabled="sourcesBusy || lockBusy || isFieldProtected('original_title')"
                      :aria-describedby="isFieldProtected('original_title') ? 'detail-lock-desc-original_title' : undefined"
                      :title="resetGuardReason('original_title') || resetTooltip('original_title', sourceUserSet.original_title)"
                      :aria-label="resetGuardReason('original_title') || resetTooltip('original_title', sourceUserSet.original_title)"
                      @click="resetFieldToSource('original_title')"
                    >
                      <IconArrowBackUp class="h-3.5 w-3.5" aria-hidden="true" />
                      <span>{{ t("common.button.reset") }}</span>
                    </button>
                  </div>
                  <p id="detail-lock-desc-original_title" class="sr-only">{{ resetGuardReason('original_title') || fieldLockDescription('original_title', lockStateOf('original_title')) }}</p>
                  <input v-model="originalTitle" id="detail-original-title" :aria-describedby="lockNoteId('original_title')" type="text" :placeholder="t('game.info.title_in_the_original_language')" class="settings-input w-full" :aria-invalid="invalidAttr('original_title')" @blur="commitText('original_title')" @keydown.enter.prevent="commitText('original_title')" />
                  <FieldSaveFeedback v-if="hasError('original_title')" v-bind="feedbackOf('original_title')" class="mt-1" />
                </div>

                <div class="info-full lock-scope">
                  <div class="field-label-row">
                    <label for="detail-aliases" class="settings-field-label">{{ t("game.info.aliases") }}</label>
                    <FieldLockMark field="aliases" :state="lockStateOf('aliases')" @show="showLocks" />
                    <FieldSaveFeedback v-bind="statusOf('aliases')" class="ml-auto" />
                  </div>
                  <p id="detail-lock-desc-aliases" class="sr-only">{{ fieldLockDescription('aliases', lockStateOf('aliases')) }}</p>
                  <textarea v-model="aliasesText" id="detail-aliases" :aria-describedby="lockNoteId('aliases')" rows="2" :placeholder="t('game.info.other_titles_one_per_line')" class="settings-input w-full" :aria-invalid="invalidAttr('aliases')" @blur="commitText('aliases')" />
                  <FieldSaveFeedback v-if="hasError('aliases')" v-bind="feedbackOf('aliases')" class="mt-1" />
                </div>
              </div>
            </details>
          </section>

          <section class="launch-group space-y-4" aria-labelledby="info-artwork-heading">
            <h3 id="info-artwork-heading" class="detail-group-heading">{{ t("game.info.artwork") }}</h3>
            <div class="info-grid">
              <div class="info-full lock-scope">
                <div class="field-label-row">
                  <label for="detail-cover" class="settings-field-label">{{ t("game.info.cover_image_url") }}</label>
                  <FieldLockMark field="cover_image_path" :state="lockStateOf('cover_image_path')" @show="showLocks" />
                  <FieldSaveFeedback v-bind="statusOf('cover_image')" class="ml-auto" />
                  <button
                    v-if="sourceUserSet.cover_image_path"
                    type="button"
                    class="field-reset-btn"
                    data-testid="reset-field-cover_image_path"
                    :data-reset-locked="isFieldProtected('cover_image_path') ? 'true' : 'false'"
                    :disabled="sourcesBusy || moving || isFieldProtected('cover_image_path')"
                    :aria-describedby="isFieldProtected('cover_image_path') ? 'detail-lock-desc-cover_image_path' : undefined"
                    :title="resetGuardReason('cover_image_path') || resetTooltip('cover_image_path', sourceUserSet.cover_image_path)"
                    :aria-label="resetGuardReason('cover_image_path') || resetTooltip('cover_image_path', sourceUserSet.cover_image_path)"
                    @click="resetFieldToSource('cover_image_path')"
                  >
                    <IconArrowBackUp class="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{{ t("common.button.reset") }}</span>
                  </button>
                </div>
                <p id="detail-lock-desc-cover_image_path" class="sr-only">{{ resetGuardReason('cover_image_path') || fieldLockDescription('cover_image_path', lockStateOf('cover_image_path')) }}</p>
                <input
                  v-model="coverImage" id="detail-cover" :aria-describedby="[lockNoteId('cover_image_path'), showsTemporaryCover ? 'detail-cover-temporary' : ''].filter(Boolean).join(' ') || undefined"
                  type="text"
                  :placeholder="t('game.info.https')"
                  class="settings-input w-full"
                  :readonly="moving"
                  :aria-invalid="invalidAttr('cover_image')"
                  @blur="commitText('cover_image')"
                  @keydown.enter.prevent="commitText('cover_image')"
                />
                <FieldSaveFeedback v-if="hasError('cover_image')" v-bind="feedbackOf('cover_image')" class="mt-1" />
                <p v-if="showsTemporaryCover" id="detail-cover-temporary" class="text-sm mt-1" style="color: var(--text-muted)" data-testid="detail-cover-temporary">{{ t("game.info.cover_link_temporary") }}</p>
                <div class="flex flex-wrap gap-2 mt-2">
                  <button type="button" class="ui-card-btn" :disabled="coverBusy || moving" @click="changeLocalCover()">{{ t("game.info.choose_image_file") }}</button>
                  <button v-if="localCoverName" type="button" class="ui-card-btn" :disabled="coverBusy" @click="changeLocalCover(true)">{{ t("game.info.remove_local_cover") }}</button>
                </div>
                <GameCoverPicker
                  v-if="game && typeof game.id === 'number'"
                  class="mt-2"
                  :game-id="game.id"
                  :busy="coverBusy || moving || sourcesBusy"
                  @changed="void loadGameSources(game.id)"
                />
                <p v-if="coverError" role="alert" class="text-sm mt-2" style="color: var(--danger-text)">{{ coverError }}</p>
              </div>

              <div class="info-full">
                <div class="field-label-row">
                  <label for="detail-user-screenshots" class="settings-field-label">{{ t("game.info.screenshot_urls") }}</label>
                  <FieldSaveFeedback v-bind="statusOf('user_screenshots')" class="ml-auto" />
                </div>
                <textarea v-model="userScreenshotsText" id="detail-user-screenshots" rows="3" :placeholder="t('game.info.one_http_or_https_image')" class="settings-input w-full font-mono" :aria-invalid="invalidAttr('user_screenshots')" @blur="commitText('user_screenshots')" />
                <p class="text-xs mt-1" style="color: var(--text-muted)">{{ t("game.info.your_screenshot_links_stay_separate") }}</p>
                <FieldSaveFeedback v-if="hasError('user_screenshots')" v-bind="feedbackOf('user_screenshots')" class="mt-1" />
              </div>
            </div>
          </section>

          <section class="launch-group space-y-4" aria-labelledby="info-links-heading" data-testid="info-links">
            <h3 id="info-links-heading" class="detail-group-heading">{{ t("game.info.links") }}</h3>
            <div>
              <div class="field-label-row">
                <label for="detail-url" class="settings-field-label">{{ t("game.links_tab.f95zone_thread_url") }}</label>
                <FieldSaveFeedback v-bind="statusOf('f95_url')" />
              </div>
              <input
                v-model="f95Url" id="detail-url"
                type="text"
                :placeholder="t('game.links_tab.https_f95zone_to_threads')"
                class="settings-input w-full"
                style="color: var(--brand-text)"
                :aria-invalid="invalidAttr('f95_url')"
                @blur="commitText('f95_url')"
                @keydown.enter.prevent="commitText('f95_url')"
              />
              <FieldSaveFeedback v-if="hasError('f95_url')" v-bind="feedbackOf('f95_url')" class="mt-1" />
              <button v-if="hasError('f95_url') && threadOwner?.field === 'f95_url'" type="button" class="ui-card-btn mt-2" data-testid="offer-part" @click="addToThreadOwner">{{ t("game.links_tab.add_this_games_file", { title: threadOwner.title }) }}</button>
            </div>

            <template v-if="showLc">
              <div>
                <div class="field-label-row">
                  <label for="detail-lc-url" class="settings-field-label">{{ t("game.links_tab.lewdcorner_thread_url") }}</label>
                  <FieldSaveFeedback v-bind="statusOf('lc_url')" />
                </div>
                <input
                  id="detail-lc-url"
                  v-model="lcUrl"
                  type="text"
                  :placeholder="t('game.links_tab.https_lewdcorner_com_threads')"
                  class="settings-input w-full"
                  style="color: var(--brand-text)"
                  :aria-invalid="invalidAttr('lc_url')"
                  @blur="commitText('lc_url')"
                  @keydown.enter.prevent="commitText('lc_url')"
                />
                <FieldSaveFeedback v-if="hasError('lc_url')" v-bind="feedbackOf('lc_url')" class="mt-1" />
              <button v-if="hasError('lc_url') && threadOwner?.field === 'lc_url'" type="button" class="ui-card-btn mt-2" data-testid="offer-part" @click="addToThreadOwner">{{ t("game.links_tab.add_this_games_file", { title: threadOwner.title }) }}</button>
              </div>
            </template>

            <div>
              <div class="field-label-row">
                <label for="detail-site-url" class="settings-field-label">{{ t("game.links_tab.other_site_pages") }}</label>
                <FieldSaveFeedback v-bind="statusOf('links')" />
              </div>
              <p class="text-xs mb-2" style="color: var(--text-muted)">{{ t("game.links_tab.dlsite_vndb_and_other_known") }}</p>
              <ul v-if="siteLinks.length" class="space-y-2 mb-2">
                <li v-for="(link, index) in siteLinks" :key="typeof link === 'string' ? link : link.url" class="flex items-center gap-2 min-w-0 text-sm">
                  <span class="min-w-0 truncate" :title="typeof link === 'string' ? link : link.url">
                    {{ typeof link === "string" ? link : `${storeLabel(link.source)} · ${link.url}` }}
                  </span>
                  <button type="button" class="ui-card-btn !py-1 !text-xs"
                    :aria-label="t('game.links_tab.remove_link', { name: typeof link === 'string' ? link : storeLabel(link.source) })"
                    data-remove="site-links" @click="removeSitePage(index)">{{ t("common.button.remove") }}</button>
                </li>
              </ul>
              <div class="flex items-center gap-2">
                <input id="detail-site-url" ref="sitePageInput" v-model="newSitePage" class="settings-input min-w-0 flex-1"
                  type="url" :placeholder="t('game.links_tab.https')" @keydown.enter.prevent="addSitePage"
                  :aria-invalid="invalidAttr('links') || !!siteLinkClientError" />
                <button type="button" class="ui-card-btn" :disabled="!newSitePage.trim()" @click="addSitePage">{{ t("game.links_tab.add_link") }}</button>
              </div>
              <div
                v-if="pendingBookmarkCandidate"
                class="mt-2 rounded-lg p-3 space-y-2"
                style="background: var(--bg-raised); border: 1px solid var(--border)"
                role="region"
                :aria-label="t('game.links_tab.confirm_personal_bookmark')"
                data-testid="detail-bookmark-confirm"
              >
                <p class="text-xs" style="color: var(--text-secondary)">
                  <TText name="game.links_tab.unknown_site" :values="{ url: pendingBookmarkCandidate.url }"><template #url="{ text }"><span class="font-mono" style="color: var(--text-primary)">{{ text }}</span></template></TText>
                </p>
                <p class="text-xs" style="color: var(--text-muted)">
                  {{ t("game.links_tab.bookmarks_are_personal_references_only") }}
                </p>
                <div>
                  <label for="detail-bookmark-confirm-label" class="settings-field-label mb-1">{{ t("game.links_tab.label_optional") }}</label>
                  <input
                    id="detail-bookmark-confirm-label"
                    ref="detailBookmarkConfirmLabel"
                    v-model="pendingBookmarkLabel"
                    type="text"
                    :placeholder="t('game.links_tab.creator_page_devlog')"
                    class="settings-input w-full"
                    @keydown.enter.prevent="confirmPendingBookmark"
                    @keydown.esc.stop.prevent="cancelPendingBookmark"
                  />
                  <p v-if="pendingBookmarkError" class="text-xs mt-1" style="color: var(--danger-text)" role="alert">{{ pendingBookmarkError }}</p>
                </div>
                <div class="flex items-center gap-2">
                  <button type="button" class="ui-card-btn" data-testid="detail-bookmark-confirm-save" @click="confirmPendingBookmark">{{ t("game.links_tab.save_as_bookmark") }}</button>
                  <button type="button" class="ui-card-btn" data-testid="detail-bookmark-confirm-cancel" @click="cancelPendingBookmark">{{ t("common.button.cancel") }}</button>
                </div>
              </div>
              <p v-else-if="siteLinkClientError" class="text-xs mt-2" style="color: var(--danger-text)" role="alert" data-testid="site-link-error">{{ siteLinkClientError }}</p>
              <FieldSaveFeedback v-else-if="hasError('links')" v-bind="feedbackOf('links')" class="mt-2" data-testid="site-link-error" />
            </div>

            <div data-testid="detail-personal-bookmarks">
              <div class="field-label-row">
                <label for="detail-bookmark-url" class="settings-field-label">{{ t("game.links_tab.personal_bookmarks") }}</label>
                <FieldSaveFeedback v-bind="statusOf('personal_bookmarks')" />
              </div>
              <p class="text-xs mb-2" style="color: var(--text-muted)">
                {{ t("game.links_tab.personal_web_references_bookmarks_never") }}
              </p>
              <ul v-if="personalBookmarks.length" class="space-y-2 mb-2">
                <li
                  v-for="(bm, index) in personalBookmarks"
                  :key="bm.url"
                  class="rounded-lg p-2"
                  style="background: var(--bg-raised); border: 1px solid var(--border)"
                >
                  <template v-if="editingBookmarkIndex === index">
                    <div class="space-y-2">
                      <input
                        ref="detailEditBookmarkLabel"
                        v-model="editBookmarkLabel"
                        type="text"
                        :placeholder="t('game.links_tab.label_optional')"
                        :aria-label="t('game.links_tab.edit_bookmark_label')"
                        class="settings-input w-full"
                        @keydown.enter.prevent="saveEditBookmark"
                        @keydown.esc.stop.prevent="cancelEditBookmark"
                      />
                      <input
                        v-model="editBookmarkUrl"
                        type="url"
                        :placeholder="t('game.links_tab.https')"
                        :aria-label="t('game.links_tab.edit_bookmark_url')"
                        class="settings-input w-full font-mono"
                        @keydown.enter.prevent="saveEditBookmark"
                        @keydown.esc.stop.prevent="cancelEditBookmark"
                      />
                      <p v-if="editBookmarkError" class="text-xs" style="color: var(--danger-text)" role="alert" data-testid="bookmark-edit-error">{{ editBookmarkError }}</p>
                      <div class="flex items-center gap-2">
                        <button type="button" class="ui-card-btn !py-1 !text-xs" data-testid="bookmark-edit-save" @click="saveEditBookmark">{{ t("common.button.save") }}</button>
                        <button type="button" class="ui-card-btn !py-1 !text-xs" data-testid="bookmark-edit-cancel" @click="cancelEditBookmark">{{ t("common.button.cancel") }}</button>
                      </div>
                    </div>
                  </template>
                  <template v-else>
                    <div class="flex items-center gap-2 min-w-0">
                      <button type="button" class="flex-1 min-w-0 text-left" :title="bm.url" @click="openBookmark(bm.url)">
                        <span class="block truncate text-sm" style="color: var(--text-primary)">{{ bookmarkDisplayLabel(bm) }}</span>
                        <span class="block truncate text-xs font-mono" style="color: var(--text-muted)">{{ bookmarkDisplayHost(bm.url) }}</span>
                      </button>
                      <button type="button" class="ui-card-btn !py-1 !text-xs" :aria-label="t('game.links_tab.open_bookmark', { bookmark_display: bookmarkDisplayLabel(bm) })" @click="openBookmark(bm.url)">{{ t("common.button.open") }}</button>
                      <button type="button" class="ui-card-btn !py-1 !text-xs" :data-bookmark-edit="index" :aria-label="t('game.links_tab.edit_bookmark', { bookmark_display: bookmarkDisplayLabel(bm) })" @click="startEditBookmark(index)">{{ t("common.button.edit") }}</button>
                      <button type="button" class="ui-card-btn !py-1 !text-xs" :aria-label="t('game.links_tab.remove_bookmark', { bookmark_display: bookmarkDisplayLabel(bm) })" data-remove="bookmarks" @click="removePersonalBookmarkEntry(index)">{{ t("common.button.remove") }}</button>
                    </div>
                  </template>
                </li>
              </ul>
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <input
                  id="detail-bookmark-url"
                  ref="detailNewBookmarkUrlInput"
                  v-model="newBookmarkUrl"
                  type="url"
                  :placeholder="t('game.links_tab.https_example_com_page')"
                  :aria-label="t('game.links_tab.personal_bookmark_url')"
                  class="settings-input w-full font-mono"
                  :aria-invalid="!!newBookmarkError || invalidAttr('personal_bookmarks')"
                  @keydown.enter.prevent="addPersonalBookmarkEntry"
                />
                <div class="flex items-center gap-2">
                  <input
                    id="detail-bookmark-label"
                    v-model="newBookmarkLabel"
                    type="text"
                    :placeholder="t('game.links_tab.label_optional')"
                    :aria-label="t('game.links_tab.personal_bookmark_label')"
                    class="settings-input min-w-0 flex-1"
                    @keydown.enter.prevent="addPersonalBookmarkEntry"
                  />
                  <button type="button" class="ui-card-btn" :disabled="!newBookmarkUrl.trim()" @click="addPersonalBookmarkEntry">{{ t("game.links_tab.add_bookmark") }}</button>
                </div>
              </div>
              <p v-if="newBookmarkError" class="text-xs mt-1" style="color: var(--danger-text)" role="alert" data-testid="bookmark-add-error">{{ newBookmarkError }}</p>
              <FieldSaveFeedback v-else-if="hasError('personal_bookmarks')" v-bind="feedbackOf('personal_bookmarks')" class="mt-2" />
            </div>

            <div class="lock-scope">
              <div class="field-label-row">
                <label for="detail-links" class="settings-field-label">{{ t("game.links_tab.developer_links") }}</label>
                <FieldLockMark field="external_links" :state="lockStateOf('external_links')" @show="showLocks" />
                <FieldSaveFeedback v-bind="statusOf('external_links')" class="ml-auto" />
              </div>
              <p id="detail-lock-desc-external_links" class="sr-only">{{ fieldLockDescription('external_links', lockStateOf('external_links')) }}</p>
              <textarea v-model="linksText" id="detail-links" :aria-describedby="lockNoteId('external_links')" rows="3" :placeholder="t('game.links_tab.one_url_per_line_patreon')" class="settings-input w-full font-mono" :aria-invalid="invalidAttr('external_links')" @blur="commitText('external_links')" />
              <FieldSaveFeedback v-if="hasError('external_links')" v-bind="feedbackOf('external_links')" class="mt-1" />
              <div v-if="detailLinks.length" class="flex flex-wrap gap-2 mt-2">
                <button v-for="url in detailLinks" :key="url" type="button" class="modal-toolbar-action ui-action-btn" :title="url" @click="api.openInBrowser(url)">
                  <IconExternalLinkFilled class="ui-action-icon" />{{ linkLabel(url) }}
                </button>
              </div>
            </div>
          </section>

          <section v-if="game && typeof game.id === 'number'" class="launch-group space-y-3" aria-labelledby="info-data-heading" data-testid="info-data">
            <div v-if="infoReturn?.path === 'data'" class="source-return-bar">
              <button type="button" class="source-action-btn" data-testid="info-return" @click="returnFromInfo">{{ infoReturnLabel }}</button>
            </div>
            <h3 id="info-data-heading" class="detail-group-heading">{{ t("game.links_tab.where_data_comes") }}</h3>
            <GameFieldSources
              :game-id="game.id"
              :revision="sourcesRevision"
              :busy="sourcesBusy || lockBusy || metadataLocked"
              @changed="void loadGameSources(game.id)"
              @show-lock="showLocks"
              @reset="resetFieldToSource"
            />
            <div v-if="infoReturn?.path === 'tags'" class="source-return-bar">
              <button type="button" class="source-action-btn" data-testid="info-return" @click="returnFromInfo">{{ infoReturnLabel }}</button>
            </div>
            <GameTagSources
              :game-id="game.id"
              :revision="tagsRevision"
              :busy="sourcesBusy || lockBusy"
              @changed="onTagSourcesChanged"
            />
            <div v-if="infoReturn?.path === 'gallery'" class="source-return-bar">
              <button type="button" class="source-action-btn" data-testid="info-return" @click="returnFromInfo">{{ infoReturnLabel }}</button>
            </div>
            <GameGallerySources
              :game-id="game.id"
              :gallery="galleryResponse"
              :busy="sourcesBusy || lockBusy"
              @changed="onGalleryChanged"
            />
            <GameTrackingSources
              :game-id="game.id"
              :busy="sourcesBusy"
            />
            <GameDownloadSources
              :game-id="game.id"
              :busy="sourcesBusy"
            />
          </section>

          <div class="launch-group space-y-3">
            <div v-if="infoReturn?.path === 'locks'" class="source-return-bar">
              <button type="button" class="source-action-btn" data-testid="info-return" @click="returnFromInfo">{{ infoReturnLabel }}</button>
            </div>
            <GameMetadataLocks
              ref="metadataLocks"
              :metadata-locked="metadataLocked"
              :locked-fields="lockedFields"
              :busy="lockBusy || sourcesBusy"
              :feedback="lockFeedback"
              @toggle="toggleLock"
            />
          </div>
        </section>

        <section v-show="activeTab === 'Notes'" id="game-detail-panel-Notes" role="tabpanel" aria-labelledby="game-detail-tab-Notes" tabindex="0" class="space-y-6">
          <div>
            <div class="flex items-center justify-between mb-3">
              <h3 class="detail-group-heading">{{ t("game.notes.notes") }}</h3>
              <FieldSaveFeedback v-bind="statusOf('progress')" class="ml-auto mr-3" />
              <!-- With no notes, the empty state's "Start writing" is the only way in. -->
              <button
                v-if="!notesEditing && notes.trim()"
                type="button"
                class="ui-card-btn"
                @click="notesEditing = true"
              >
                {{ t("common.button.edit") }}
              </button>
              <button
                v-else-if="notesEditing"
                type="button"
                class="ui-card-btn"
                @click="notesEditing = false"
              >
                {{ t("game.notes.preview") }}
              </button>
            </div>
            <FieldSaveFeedback v-if="hasError('progress')" v-bind="feedbackOf('progress')" class="mb-2" />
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
                <p class="mb-3">{{ t("game.notes.no_notes_yet_track_routes") }}</p>
                <button type="button" class="ui-card-btn" @click="notesEditing = true">
                  {{ t("game.notes.start_writing") }}
                </button>
              </div>
            </div>
            <div v-else>
              <textarea
                v-model="notes"
                :aria-label="t('game.notes.game_notes')"
                rows="10"
                :placeholder="t('game.notes.notes_track_routes_choices')"
                class="settings-input w-full font-mono notes-editor"
                :aria-invalid="invalidAttr('progress')"
                @blur="commitText('progress')"
              ></textarea>
              <p class="text-xs mt-2" style="color: var(--text-muted)">
                {{ t("game.notes.markdown_is_supported") }}
              </p>
            </div>
          </div>

          <div class="min-w-0">
            <div class="field-label-row">
              <h3 class="detail-group-heading">{{ t("game.notes.guides") }}</h3>
              <FieldSaveFeedback v-bind="statusOf('note_links')" />
            </div>
            <form class="flex flex-wrap gap-2 mb-2" @submit.prevent="addNoteLink">
              <input v-model="newNoteLinkUrl" data-guide-url :aria-label="t('game.notes.guide_url')" @input="noteLinkError = ''" :placeholder="t('game.notes.https_example_com_walkthrough')" class="settings-input flex-1 min-w-0" />
              <input v-model="newNoteLinkLabel" :aria-label="t('game.notes.guide_label')" :placeholder="t('game.notes.label_optional')" maxlength="200" class="settings-input flex-1 min-w-0" />
              <button type="submit" class="ui-card-btn">{{ t("game.notes.add_guide") }}</button>
            </form>
            <p v-if="noteLinkError" class="text-xs mb-2" role="alert" style="color: var(--danger-text)">{{ noteLinkError }}</p>
            <FieldSaveFeedback v-if="hasError('note_links')" v-bind="feedbackOf('note_links')" class="mb-2" />
            <p v-if="!noteLinks.length" class="text-xs" style="color: var(--text-muted)">{{ t("game.notes.no_guides_yet_add_walkthroughs") }}</p>
            <ul v-else class="space-y-2 min-w-0">
              <li v-for="(link, index) in noteLinks" :key="link.url" class="flex items-center gap-2 min-w-0 rounded-lg p-2" style="background: var(--bg-raised); border: 1px solid var(--border)">
                <button type="button" class="flex-1 min-w-0 text-left" :title="link.url" @click="openNoteLink(link.url)">
                  <span class="block truncate text-sm" style="color: var(--text-primary)">{{ noteLinkLabel(link) }}</span>
                  <span class="block truncate text-xs" style="color: var(--text-muted)">{{ noteLinkHost(link) }}</span>
                </button>
                <button type="button" class="ui-card-btn !py-1 !text-xs" :aria-label="t('game.notes.remove_guide', { note_link: noteLinkLabel(link) })" data-remove="guides" @click="removeNoteLink(index)">{{ t("common.button.remove") }}</button>
              </li>
            </ul>
          </div>

          <div>
            <div class="flex items-center justify-between mb-3">
              <h3 class="detail-group-heading">{{ t("game.notes.attachments") }}</h3>
              <button
                type="button"
                class="ui-card-btn"
                :disabled="attachingFile"
                data-testid="attach-file"
                @click="attachFile"
              >
                {{ attachingFile ? t("game.notes.attaching") : t("game.notes.attach_file") }}
              </button>
            </div>
            <div
              v-if="loadingAttachments"
              class="text-xs"
              style="color: var(--text-muted)"
            >
              {{ t("game.notes.loading_attachments") }}
            </div>
            <p
              v-else-if="!attachments.length"
              class="text-xs"
              style="color: var(--text-muted)"
            >
              {{ t("game.notes.no_files_attached") }}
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
                  :title="t('game.notes.open', { item: item.name })"
                  @click="openAttachment(item.name)"
                >
                  <span class="block truncate text-sm" style="color: var(--text-primary)">{{ item.name }}</span>
                  <span class="block text-xs" style="color: var(--text-muted)">{{ formatAttachmentSize(item.size) }}</span>
                </button>
                <button
                  type="button"
                  class="ui-card-btn !py-1 !text-xs"
                  :disabled="removingAttachment === item.name"
                  data-remove="attachments"
                  :aria-label="removingAttachment === item.name ? undefined : t('game.notes.remove', { item: item.name })"
                  @click="removeAttachment(item.name)"
                >
                  {{ removingAttachment === item.name ? t("game.notes.removing") : t("common.button.remove") }}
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
            :versions="installedLaunchTargets"
            :game-id="game.id"
            :game-version="defaultTargetVersion"
            :default-label="defaultLabel"
            :open="isOpen"
            :active="isOpen && activeTab === 'Mods'"
            :is-running="!!isRunning"
            :seed="modSeed"
            :thread-supported="canDownloadUpdate"
            @summary="onModsSummary"
            @enabled-count="enabledMods = $event"
            @seed-used="modSeed = null"
            @get-from-thread="getModFromThread"
          />
        </section>
      </div>
      </div>
      </div>

      <div
        data-controller-footer
        data-toast-floor
        class="detail-footer px-6 py-4"
        style="border-top: 1px solid var(--border); background: var(--bg-inset)"
      >
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="ml-auto flex flex-wrap items-center justify-end gap-3">
            <!-- Play and Update are the two main actions, so both are green and sit together. -->
            <div v-if="props.game && (hasUpdate || footerDownloadStatus)" class="footer-update-group">
              <!-- The game's download, in the one place that shows in both header states. -->
              <button
                v-if="footerDownloadStatus"
                type="button"
                class="modal-toolbar-action ui-action-btn footer-download-status"
                :aria-label="t('game.footer.open_downloads', { footer_download_status: footerDownloadStatus })"
                :title="t('game.footer.open_downloads', { footer_download_status: footerDownloadStatus })"
                data-testid="game-download-status"
                @click="closeAndNavigate('/downloads')"
              >{{ footerDownloadStatus }}</button>
              <span v-if="updateHint" id="game-detail-update-hint" class="footer-update-hint">{{ updateHint }}</span>
              <MenuButton
                v-if="hasUpdate"
                ref="updateMenu"
                split
                align="end"
                class="update-menu update-menu--primary"
                data-testid="game-detail-update"
                :items="updateMenuItems"
                :menu-label="t('game.footer.more_update_actions')"
                :button-label="t('game.footer.more_update_actions')"
                :main-describedby="updateHint && !updateBlockedReason ? 'game-detail-update-hint' : undefined"
                :main-disabled="!!updateBlockedReason"
                :main-disabled-reason="updateBlockedReason"
                :main-title="updateMainTitle"
                main-keyshortcuts="Alt+U"
                @main="runUpdateMain"
                @select="chooseUpdateMenuItem"
              >
                <template #main>
                  <component :is="UPDATE_ICONS[updateAction]" class="ui-action-icon" aria-hidden="true" />
                  <template v-if="updateAction === 'download'">{{ t("game.footer.download_update") }}</template>
                  <template v-else-if="updateAction === 'install-ready'">{{ t("game.footer.install_update") }}</template>
                  <!-- A narrow footer shows "Install update…", so Play stays on the same line. -->
                  <template v-else>
                    <span class="footer-wide-text">{{ INSTALL_UPDATE_LABEL }}</span>
                    <span class="footer-narrow-text">{{ t("game.footer.install_update_short") }}</span>
                  </template>
                </template>
              </MenuButton>
            </div>
            <span v-if="footerMain.hint" id="game-detail-main-hint" class="footer-update-hint" data-testid="game-detail-main-hint">{{ footerMain.hint }}</span>
            <MenuButton
              v-if="footerMenuItems.length"
              split
              align="end"
              :class="footerMain.id === 'exe' ? 'footer-menu' : 'footer-menu update-menu--primary'"
              data-testid="game-detail-main"
              :items="footerMenuItems"
              :menu-label="t('game.footer.more_ways_to_install')"
              :button-label="t('game.footer.more_ways_to_install')"
              :main-describedby="footerMain.hint ? 'game-detail-main-hint' : undefined"
              :main-disabled="!!footerMain.blockedReason"
              :main-disabled-reason="footerMain.blockedReason"
              :main-title="footerMain.blockedReason || footerMain.title"
              @main="runFooterMain"
              @select="chooseFooterMenuItem"
            >
              <template #main>
                <component :is="FOOTER_ICONS[footerMain.id]" class="ui-action-icon" aria-hidden="true" />
                {{ footerMain.label }}
              </template>
            </MenuButton>
            <button
              v-else
              type="button"
              :disabled="!!footerMain.blockedReason"
              :title="footerMain.title"
              :aria-describedby="footerMain.hint ? 'game-detail-main-hint' : undefined"
              class="launch-btn footer-launch-btn ui-action-btn"
              data-testid="game-detail-main"
              :class="{ 'ui-setup-btn': footerMain.id === 'exe', 'ui-stop-btn': footerMain.id === 'stop', 'ui-play-btn': footerMain.id === 'play' || footerMain.id === 'backup' }"
              @click="runFooterMain"
            >
              <component :is="FOOTER_ICONS[footerMain.id]" class="ui-action-icon" :class="{ 'animate-spin': footerMain.id === 'backup' }" aria-hidden="true" />
              {{ footerMain.label }}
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
    <ContextMenu
      v-if="linkMenu"
      :key="`${linkMenu.target.kind}:${linkMenu.target.value}`"
      :title="linkMenu.target.value"
      :items="linkMenuItems"
      :x="linkMenu.x"
      :y="linkMenu.y"
      :trigger="linkMenu.trigger"
      @select="chooseLinkMenuItem"
      @close="closeLinkMenu"
    />
    <TagColorPicker v-if="tagColorPicker" :key="tagColorPicker.tag" :tag="tagColorPicker.tag" :anchor="tagColorPicker.anchor" @close="tagColorPicker = null" />
    <FindLinksReviewDialog
      v-model="migrateReviewOpen"
      :entries="migrateReviewEntries"
      :title="gameIsUnlinked ? t('game.footer.find_sources') : t('game.footer.change_source')"
      :submit-label="t('common.button.apply')"
      @apply="applySingleMigrate"
    />
    <ChangelogDialog
      :game="changelogOpen ? (props.game ?? null) : null"
      @close="changelogOpen = false"
    />
  </div>
</template>

<style scoped>
.favorite-toggle { display: inline-flex; align-items: center; justify-content: center; min-width: 2.375rem; padding-inline: .5rem; color: var(--text-muted); }
.favorite-toggle--on { color: var(--favorite); background: color-mix(in srgb, var(--favorite) 14%, var(--bg-surface)); }
/* The tint lies on a solid fill: the menu stands on the cover backdrop. */
.play-status-menu :deep(.menu-button-toggle) { --button-hover-text: var(--ui-status-text, var(--text-secondary)); border-color: var(--ui-status-border, var(--border)); background: linear-gradient(var(--ui-status-bg, transparent), var(--ui-status-bg, transparent)), var(--bg-surface); color: var(--ui-status-text, var(--text-secondary)); font-weight: 600; }
.play-status-menu :deep(.menu-button-toggle:hover:not(:disabled)) { border-color: var(--ui-status-text, var(--border-hover)); background: linear-gradient(var(--ui-status-bg, transparent), var(--ui-status-bg, transparent)), var(--bg-raised); }
.header-popover-anchor { position: relative; }
.header-popover { position: absolute; z-index: 30; top: calc(100% + .3rem); padding: .5rem; min-width: 14rem; border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border)); border-radius: var(--radius-lg); background: var(--bg-surface); box-shadow: 0 6px 20px #0003; }
.actions-popover { right: 0; }
.header-popover--up { top: auto; bottom: calc(100% + .3rem); }
/* A popover that opens upward covers the corner toolbar, not the other way round. */
.detail-scroller--over { position: relative; z-index: 21; }
.collection-popover { left: 0; display: flex; flex-direction: column; width: 17rem; }
.collection-popover-list { min-height: 0; max-height: 13rem; overflow-y: auto; }
.popover-item { display: block; width: 100%; text-align: left; padding: .5rem; border-radius: var(--radius-sm); color: var(--text-primary); }
.popover-item:hover, .popover-item:focus-visible { background: var(--bg-overlay); }
.popover-item[aria-disabled="true"] { color: var(--text-muted); cursor: not-allowed; }
.popover-item[aria-disabled="true"]:hover { background: transparent; }
.popover-item-reason { display: block; font-size: 0.75rem; font-weight: 400; color: var(--text-muted); }
.popover-item--danger { color: var(--danger-text); }
.popover-separator { height: 1px; margin: .375rem .25rem; background: var(--border); }
.actions-popover { min-width: 15rem; overflow-y: auto; }
.actions-popover:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.actions-popover .popover-item { min-height: var(--detail-target); font-size: 0.875rem; }

/* The update check result, in the header row below More where the check starts. */
.update-check-status {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  min-height: var(--detail-target);
  padding: 0.25rem 0.625rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-surface);
  font-size: 0.75rem;
  color: var(--text-secondary);
}
.update-check-status--success { border-color: var(--success-border); background: linear-gradient(var(--success-bg), var(--success-bg)), var(--bg-surface); color: var(--success-text); }
.update-check-status--error { border-color: var(--danger-border); background: linear-gradient(var(--danger-bg), var(--danger-bg)), var(--bg-surface); color: var(--danger-text); }
.update-check-status-icon { width: 0.875rem; height: 0.875rem; flex-shrink: 0; }

/* Launch > Integrations: three small groups inside one disclosure. */
.integration-heading {
  font-size: 0.75rem;
  font-weight: 600;
  color: var(--text-secondary);
}
.integration-group + .integration-group {
  padding-top: 1rem;
  border-top: 1px solid var(--border);
}

.journal-panel {
  font-size: 0.875rem;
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
.journal-version-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.journal-badge {
  display: inline-flex;
  align-items: center;
  padding: 0.15rem 0.55rem;
  border-radius: var(--radius-full);
  font-size: 0.75rem;
  font-weight: 600;
  line-height: 1.25;
  color: var(--text-primary);
  background: var(--bg-raised);
  border: 1px solid var(--border-hover);
}
.journal-badge--default {
  background: color-mix(in srgb, var(--brand) 14%, var(--bg-surface));
  border-color: color-mix(in srgb, var(--brand) 55%, transparent);
}
.journal-events {
  list-style: none;
  padding: 0;
  margin: 0 0 0.75rem;
  display: flex;
  flex-wrap: wrap;
  gap: 0.375rem 1.25rem;
}
.journal-event {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 0.375rem;
  font-size: 0.875rem;
}
.journal-event-kind {
  color: var(--text-primary);
  font-weight: 500;
}
.journal-event-date {
  color: var(--text-secondary);
}
.detail-header {
  position: relative;
  flex-shrink: 0;
}
.detail-tabs {
  flex-shrink: 0;
  border-bottom: 1px solid var(--border);
}

/* Controls on the cover backdrop: solid fills, and an edge of 3:1 or more on the brightest (light theme: darkest)
   backdrop. --border-control only reaches 3:1 on the plain fills. The toolbar keeps them over the compact bar. */
.detail-header,
.detail-toolbar {
  --header-edge: var(--text-muted);
}
.detail-toolbar :is(.modal-toolbar-action, .modal-close-btn),
.game-actions .modal-toolbar-action,
.game-actions button.collection-chip {
  border: var(--button-border-width) solid var(--header-edge);
  background-color: var(--bg-raised);
}
.detail-toolbar :is(.modal-toolbar-action, .modal-close-btn):hover,
.game-actions :is(.modal-toolbar-action, button.collection-chip):hover {
  border-color: var(--text-secondary);
  background-color: var(--bg-overlay);
}
.detail-toolbar .modal-close-btn { color: var(--text-secondary); }
.game-actions .ownership-menu :deep(.menu-button-trigger) { --button-border: var(--header-edge); }
.game-actions .play-status-menu :deep(.menu-button-toggle) { border-color: color-mix(in srgb, var(--ui-status-text, var(--header-edge)) 80%, var(--text-primary)); }
.game-badges .header-collection { background: linear-gradient(var(--brand-glow), var(--brand-glow)), var(--bg-surface); }

/* Sizes the header layout reads. Coarse pointers and TV mode get 44px targets. */
.detail-modal {
  --detail-btn: 2.375rem;
  --detail-bar-h: 3.5rem;
  --detail-target: 2.25rem;
}
/* 56rem up to a 90rem window; from there it grows, to 74rem in a 105rem window. */
.detail-modal .modal-content {
  max-width: clamp(56rem, calc(var(--app-vw) * 1.2 - 52rem), 74rem);
}
@media (pointer: coarse) {
  .detail-modal {
    --detail-btn: 2.75rem;
    --detail-bar-h: 4rem;
    --detail-target: 2.75rem;
  }
}
/* TV mode: the detail view fills the window. The footer runs on under the
   controller hints bar (2.5rem, the same room the app shell keeps for it). */
.detail-modal--tv {
  --detail-btn: 2.75rem;
  --detail-bar-h: 4rem;
  --detail-target: 2.75rem;
  padding: 0;
}
.detail-modal--tv .modal-content {
  height: 100%;
  max-width: none;
  border-width: 0;
  border-radius: 0;
}
.detail-modal--tv .modal-content .detail-footer {
  padding-block: 0.75rem calc(0.75rem + 2.5rem);
}

/* Favorite, More and Close: one set of controls for both header states. */
.detail-toolbar {
  top: 1.25rem;
  right: 1.5rem;
  display: flex;
  align-items: center;
  gap: 0.5rem;
  transition: transform 220ms cubic-bezier(0.16, 1, 0.3, 1);
}
.detail-toolbar--compact {
  transform: translateY(calc((var(--detail-bar-h) - var(--detail-btn)) / 2 - 1.25rem));
}
.detail-toolbar .modal-toolbar-action,
.detail-toolbar .modal-close-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: var(--detail-btn);
  min-width: 0;
  height: var(--detail-btn);
  min-height: 0;
  padding: 0;
}

/* The full header, tabs and panels scroll together. Focus moved by keyboard or
   controller stays clear of the compact bar and the stuck tab list. A margin on
   the targets, not padding on the scroll box: the stuck tabs themselves must not
   scroll when they take focus. */
.detail-header :deep(*) {
  scroll-margin-top: var(--detail-bar-h);
}
.detail-panels :deep(*) {
  scroll-margin-top: calc(var(--detail-bar-h) + 3.5rem);
}
/* A collapsed header stays collapsed on a short panel: tabs and panels fill the
   room under the compact bar. Only while collapsed, so a short panel at the top
   gets no scroll bar. */
.detail-body--compact {
  min-height: calc(100% - var(--detail-bar-h));
}

/* Compact header: in the flow at the top with a negative margin, so it takes no room
   and covers the top of the full header only when it shows. */
.detail-compact-bar {
  position: sticky;
  top: 0;
  z-index: 6;
  display: flex;
  align-items: center;
  gap: 0.75rem;
  height: var(--detail-bar-h);
  margin-bottom: calc(-1 * var(--detail-bar-h));
  padding: 0 calc(3 * var(--detail-btn) + 1rem + 1.5rem + 0.75rem) 0 1.25rem;
  border-bottom: 1px solid var(--border);
  background: var(--bg-surface);
  visibility: hidden;
  opacity: 0;
  transform: translateY(-0.375rem);
  transition: opacity 160ms ease-out, transform 220ms cubic-bezier(0.16, 1, 0.3, 1), visibility 0s linear 220ms;
}
.detail-compact-bar.is-visible {
  visibility: visible;
  opacity: 1;
  transform: none;
  transition-delay: 0s;
}
.compact-identity {
  display: inline-flex;
  flex: 0 1 auto;
  align-items: center;
  gap: 0.75rem;
  min-width: 0;
  min-height: var(--detail-target);
  padding: 0.25rem 0.5rem 0.25rem 0.25rem;
  border-radius: var(--radius-lg);
  color: var(--text-primary);
  text-align: left;
}
.compact-identity:hover {
  background: var(--bg-overlay);
}
.compact-identity:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.compact-cover {
  position: relative;
  flex-shrink: 0;
  width: 4rem;
  height: 2.25rem;
  overflow: hidden;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-inset);
}
.compact-cover img {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
}
.compact-title {
  min-width: 0;
  overflow: hidden;
  font-size: 1rem;
  font-weight: 700;
  line-height: 1.3;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.compact-status-menu {
  flex-shrink: 0;
}
/* A narrow dialog keeps the title; play status stays in the full header. */
@container game-detail (max-width: 36rem) {
  .compact-status-menu {
    display: none;
  }
}
@media (prefers-reduced-motion: reduce) {
  .detail-toolbar,
  .detail-compact-bar {
    transition: none;
  }
}

/* The cover stands beside the title and the badges; the action row takes the full
   width under both, so a wide cover never makes the actions wrap. */
.game-header {
  /* Over the backdrop, and no stacking context, so the menus still open over the tabs. */
  position: relative;
  --detail-cover-w: 12rem;
  display: grid;
  grid-template: auto auto 1fr auto / var(--detail-cover-w) minmax(0, 1fr);
  column-gap: 1.25rem;
}
/* Its rows are cells of the header grid. */
.game-info {
  display: contents;
}
.game-cover {
  grid-area: 1 / 1 / 4 / 2;
  align-self: start;
}
.game-identity,
.dropped-cover-bar,
.game-badges {
  grid-column: 2;
  min-width: 0;
}
.dropped-cover-bar { grid-row: 2; }
.game-badges { grid-row: 3; align-self: start; }
.game-actions { grid-area: 4 / 1 / 5 / 3; }
/* A wide dialog has room for a larger cover and title, with the actions beside the cover. */
@container game-detail (min-width: 66rem) {
  .game-header { --detail-cover-w: 20rem; }
  .game-cover { grid-row-end: 5; }
  .game-actions { grid-column-start: 2; }
}

/* The title keeps clear of the corner toolbar; the rows under it start below the toolbar. */
.game-title-row {
  display: flex;
  align-items: flex-start;
  gap: 0.75rem;
  min-height: var(--detail-btn);
  padding-right: calc(3 * var(--detail-btn) + 1rem + 0.75rem);
}

/* One line: a long developer or publisher is cut on its own, so the
   developer's focus ring is not. */
.game-developer {
  display: flex;
  margin-top: 0.125rem;
  font-size: 0.875rem;
  color: var(--text-secondary);
  white-space: nowrap;
}
.credit-text {
  flex: none;
}
.credit-link,
.credit-publisher {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
}
.credit-link {
  /* A taller target without a taller line. */
  margin-block: -0.125rem;
  padding-block: 0.125rem;
  border-radius: var(--radius-sm);
  color: inherit;
  text-decoration: underline;
  text-decoration-color: var(--border-control);
  text-underline-offset: 0.2em;
}
.detail-tag-pill:not(.detail-tag-pill--editing) .tag-name-button:hover {
  text-decoration: underline;
  text-underline-offset: 0.2em;
}
.credit-link:hover {
  color: var(--text-primary);
  text-decoration-color: currentColor;
}
.credit-link:focus-visible,
.engine-link:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 1px;
}
.engine-link:hover {
  text-decoration: underline;
  text-underline-offset: 0.2em;
}
.tag-name-button[aria-disabled="true"] {
  cursor: default;
}
.collection-label-dense {
  display: none;
}
/* One height for the whole action row: 38px, or 44px on coarse pointers and in TV mode. */
.game-actions :deep(.menu-button-trigger),
.game-actions .modal-toolbar-action,
.game-actions button.collection-chip {
  min-height: var(--detail-btn);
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

.game-actions {
  margin-top: 0.75rem;
}

/* One 16:9 frame at the top, whatever the height of the text: most covers are wide
   banners. A square or upright cover shows whole inside it (detailCoverFit). */
.game-cover {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  aspect-ratio: 16 / 9;
  overflow: hidden;
  border: 1px solid var(--border);
  border-radius: var(--radius-chip);
  background: var(--bg-inset);
  color: var(--text-muted);
}

/* Out of flow, so the image's own size never changes the frame. */
.game-cover img {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
}

.game-title {
  /* Centers the first line on the 2.375rem favorite and actions buttons. */
  padding-top: 0.25rem;
  font-size: 1.5rem;
  font-weight: var(--dialog-title-weight);
  letter-spacing: var(--dialog-title-tracking);
  line-height: 1.25;
  color: var(--text-primary);
  overflow-wrap: anywhere;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

@container game-detail (min-width: 66rem) {
  .game-title {
    padding-top: 0;
    font-size: 1.875rem;
  }
}

/* A low dialog (TV mode on a Steam Deck, a small window, a large interface scale):
   the header takes less height, so the tab content gets the room. The cover, the title
   and the developer share the height of the corner toolbar, and the badges and the
   actions share one row when they fit. Every control stays; the collection chips
   become a count. */
@container game-detail (max-height: 37.5rem) {
  .detail-header {
    padding-block: 0.75rem;
  }
  .detail-toolbar {
    top: 0.75rem;
  }
  .detail-toolbar--compact {
    transform: translateY(calc((var(--detail-bar-h) - var(--detail-btn)) / 2 - 0.75rem));
  }
  .game-header {
    --detail-cover-h: calc(var(--detail-btn) + 0.5rem);
    --detail-cover-w: calc(var(--detail-cover-h) * 16 / 9);
    display: flex;
    flex-flow: row wrap;
    align-items: center;
    gap: 0.5rem;
  }
  /* It uses a part of the header padding, so it costs no height. */
  .game-cover {
    align-self: center;
    width: var(--detail-cover-w);
    margin-block: -0.375rem -0.125rem;
  }
  .dropped-cover-bar {
    flex: 0 0 100%;
    margin: 0;
  }
  .game-identity {
    flex: 1 1 calc(100% - var(--detail-cover-w) - 1rem);
    margin-left: 0.5rem;
    min-height: var(--detail-btn);
    padding-right: calc(3 * var(--detail-btn) + 1rem + 0.75rem);
  }
  .game-title-row {
    min-height: 0;
    padding-right: 0;
  }
  .game-title {
    padding-top: 0;
    font-size: 1.25rem;
    -webkit-line-clamp: 1;
    overflow-wrap: normal;
    word-break: break-all;
  }
  .game-badges,
  .game-actions {
    align-self: center;
    margin-top: 0;
  }
  .game-badges .header-collection,
  .collection-label-roomy {
    display: none;
  }
  .collection-label-dense {
    display: inline;
  }
  .detail-panels {
    padding-top: 1rem;
  }
  .detail-footer {
    padding-block: 0.75rem;
  }
}

/* A narrow dialog: the cover stands beside the corner toolbar and the text goes under
   both, so the title is not cut to a few letters. A low dialog has no height for that. */
@container game-detail (max-width: 26rem) or ((max-width: 36rem) and (min-height: 37.51rem)) {
  .game-header {
    --detail-cover-w: 7rem;
    display: flex;
    flex-flow: row wrap;
    gap: 0.5rem;
  }
  .game-cover {
    width: var(--detail-cover-w);
    margin-block: 0;
  }
  .game-info > * {
    flex: 0 0 100%;
    margin-inline: 0;
  }
  .game-title-row {
    min-height: 0;
    padding-right: 0;
  }
  .game-identity {
    padding-right: 0;
  }
}

/* A dropped cover waits here until "Use this cover". */
.game-cover--dropped {
  outline: 2px dashed var(--brand);
  outline-offset: 2px;
}
.dropped-cover-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
  margin-top: 0.25rem;
  font-size: 0.8125rem;
  color: var(--text-secondary);
}

.version-badge {
  background: var(--bg-raised);
  border: 1px solid var(--border);
  color: var(--text-secondary);
}

/* Red text needs a solid fill on the cover backdrop. */
p.dropped-cover-bar {
  padding: 0.375rem 0.625rem;
  border-radius: var(--radius-md);
  background: var(--bg-surface);
}

/* "0.8.2 → 0.9.1", as in the Updates rows: text only, so it does not look like a
   button. A long version wraps to two lines before it is cut; the title has it all. */
.version-change {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 0.125rem 0.375rem;
  min-width: 0;
  max-width: 100%;
  font-size: 0.75rem;
  color: var(--text-secondary);
}
.version-change-value {
  display: -webkit-box;
  max-width: 100%;
  overflow: hidden;
  overflow-wrap: anywhere;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  font-family: var(--font-data);
}
.version-change-new {
  font-weight: 600;
  color: var(--success-text);
}
.version-change-arrow {
  color: var(--text-secondary);
}

/* What the last update check found, with Check now beside it. */
.check-line {
  display: inline-flex;
  align-items: center;
  gap: 0.125rem;
  min-width: 0;
  font-size: 0.75rem;
  color: var(--text-secondary);
}
.check-now {
  position: relative;
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  width: 1.625rem;
  height: 1.625rem;
  border-radius: var(--radius-md);
  color: var(--text-secondary);
}
/* The full target size without a taller badge row. */
.check-now::after {
  content: "";
  position: absolute;
  inset: calc((1.625rem - var(--detail-target)) / 2);
}
.check-now:hover:not([aria-disabled="true"]) {
  background: var(--bg-overlay);
  color: var(--text-primary);
}
.check-now[aria-disabled="true"] { cursor: default; }
.check-now:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 1px;
}
.check-now-icon {
  width: 0.875rem;
  height: 0.875rem;
}

/* Update split button: the fixed Play green, never the accent. Disabled keeps the
   shared dashed style from MenuButton. */
.footer-update-group {
  display: inline-flex;
  align-items: center;
  gap: 0.75rem;
}
.footer-download-status {
  color: var(--brand-text);
  font-variant-numeric: tabular-nums;
}
.footer-update-hint {
  font-size: 0.75rem;
  color: var(--text-secondary);
}
.update-menu--primary :deep(.menu-button-trigger:not(:disabled, [aria-disabled="true"])) {
  --button-hover-border: var(--play);
  --button-hover-text: var(--on-play);
  background: var(--play);
  border-color: var(--play);
  color: var(--on-play);
  font-size: 0.875rem;
  font-weight: 600;
}
.update-menu--primary :deep(.menu-button-trigger:hover:not(:disabled, [aria-disabled="true"])),
.update-menu--primary.menu-button--open :deep(.menu-button-toggle) {
  background: var(--play);
  border-color: var(--play);
  filter: brightness(1.15);
}
/* A thin light seam keeps the chevron readable as its own button. */
.update-menu--primary :deep(.menu-button-toggle:not(:disabled, [aria-disabled="true"])) {
  border-left-color: color-mix(in srgb, var(--on-play) 45%, var(--play));
}
.update-menu--primary :deep(.menu-button-trigger:focus-visible) {
  position: relative;
  z-index: 1;
}

.footer-launch-btn {
  justify-content: center;
  min-width: 6.5rem;
}
.footer-narrow-text { display: none; }
.footer-launch-btn.ui-setup-btn {
  color: var(--text-primary);
}
.footer-menu :deep(.menu-button-trigger) {
  font-size: 0.875rem;
  font-weight: 600;
}

@container game-detail (max-width: 36rem) {
  .footer-wide-text { display: none; }
  .footer-narrow-text { display: inline; }
}

/* The tab list sticks under the compact bar while the panel scrolls. */
.detail-tabs {
  position: sticky;
  top: var(--detail-bar-h);
  z-index: 5;
  display: flex;
  gap: var(--tab-gap);
  overflow-x: auto;
  scrollbar-width: thin;
  background: var(--bg-surface);
}

.detail-tab {
  flex-shrink: 0;
  padding: 0.875rem var(--tab-indent);
  border-bottom: 2px solid transparent;
  font-size: 0.875rem;
  font-weight: var(--tab-weight, 600);
  color: var(--text-muted);
}

/* 44px with the border: a low dialog (see the header) has no room to spare. */
@container game-detail (max-height: 37.5rem) {
  .detail-tab {
    padding-block: 0.6875rem;
  }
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
  border-radius: var(--radius-full);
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
  min-height: var(--detail-target);
  flex-wrap: wrap;
  /* The line sits in the middle of the 36px target, so the chevron and the text line up. */
  align-content: center;
  align-items: baseline;
  gap: 0.25rem 0.5rem;
  cursor: pointer;
  list-style: none;
  border-radius: var(--radius-md);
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

/* A field whose value cannot be saved: the danger edge, next to the message under it. */
.detail-panels :deep(.settings-input[aria-invalid="true"]) {
  border-color: var(--danger-text);
}

/* A section heading with its save state on the right. */
.instant-save-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.25rem 0.75rem;
}

.detail-tab[aria-selected="true"] {
  border-bottom-color: var(--tab-active-line, var(--brand-mark));
  color: var(--tab-active-text, var(--brand-text));
}

.launch-target-order-btn:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
/* Inside the tab list: it scrolls sideways, so an outer ring would be cut off at the top and bottom. */
.detail-tab:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: -2px;
  border-radius: var(--radius-md);
}
/* Controller focus (thicker ring) also stays inside the tab; TV mode gives the label room for it. */
html[data-input="controller"] .detail-tab:focus {
  outline-offset: -4px;
  border-radius: var(--radius-md);
  box-shadow: none !important;
}
/* Controller focus outside TV mode: the 3px ring needs room beside the label too.
   A smaller gap keeps the labels where they were (1rem + 2 x 0.5rem = the 2rem of 1.5rem + 2 x 0.25rem). */
html[data-input="controller"] .detail-modal:not(.detail-modal--tv) .detail-tab {
  padding-inline: max(var(--tab-indent), 0.5rem);
}
html[data-input="controller"] .detail-modal:not(.detail-modal--tv) .detail-tabs {
  gap: min(var(--tab-gap), 1rem);
}
.detail-modal--tv .detail-tab {
  padding-inline: max(var(--tab-indent), 0.625rem);
}
.detail-modal--tv .detail-tabs {
  gap: min(var(--tab-gap), 0.75rem);
}

/* Small controls with a 36px target (44px on coarse pointers and in TV mode). */
.detail-target,
.detail-panels label:has(> .sandbox-switch) {
  min-height: var(--detail-target);
}

/* Stars stay 20px; each button is a full target, with no gap between them. */
.rating-stars {
  display: flex;
  margin-inline: calc((1.25rem - var(--detail-target)) / 2);
}
.rating-star {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: var(--detail-target);
  height: var(--detail-target);
  border-radius: var(--radius-md);
}
.rating-star-icon {
  width: 1.25rem;
  height: 1.25rem;
  color: var(--rating-accent);
  transition: transform var(--motion-fast) ease, color var(--motion-fast) ease, fill var(--motion-fast) ease;
}
/* An empty star is an outline in the muted text color: 3:1 or more on the card in
   both themes (non-text contrast), so an unrated category never looks blank. */
.rating-star-icon--empty {
  color: var(--text-muted);
  fill: transparent;
  stroke: currentColor;
  stroke-width: 1.5;
  stroke-linejoin: round;
}
.rating-star:hover .rating-star-icon {
  transform: scale(1.1);
}
/* Hover preview: the empty stars up to the pointer take the rating color as an outline. */
.rating-stars:has(.rating-star:hover) .rating-star:not(:hover ~ .rating-star) .rating-star-icon--empty {
  color: var(--rating-accent);
}
.rating-star:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: -2px;
}

/* Tag chip: the name and the remove button are each a full-height target. */
.detail-tag-pill {
  padding: 0;
}
.detail-tag-pill .tag-name-button {
  min-height: var(--detail-target);
  padding: 0 0.75rem;
  border-radius: var(--radius-full);
}
.detail-tag-pill--editing .tag-name-button {
  padding-right: 0.125rem;
  border-radius: var(--radius-full) 0 0 var(--radius-full);
}
.tag-remove-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: var(--detail-target);
  min-height: var(--detail-target);
  border-radius: 0 var(--radius-full) var(--radius-full) 0;
  color: inherit;
  transition: color var(--motion-fast) ease, background-color var(--motion-fast) ease;
}
.tag-remove-button:hover {
  color: var(--danger-text);
  background: color-mix(in srgb, var(--danger-text) 12%, transparent);
}
.tag-name-button:focus-visible,
.tag-remove-button:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: -2px;
}
.tag-remove-icon {
  width: 0.875rem;
  height: 0.875rem;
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

.screenshot-empty {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  height: 6rem;
  padding: 0.75rem;
  border-radius: var(--radius-lg);
  border: 1px dashed var(--border);
  background: var(--bg-inset);
}

@media (max-width: 640px) {
  .game-title {
    font-size: 1.125rem;
  }
}

.modal-content {
  /* The size is fixed, so the header can also follow the height. */
  container: game-detail / size;
  background: var(--bg-surface);
  border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border));
  box-shadow: var(--shadow-modal);
  contain: layout paint;
  will-change: transform, opacity;
}

.modal-scroll-body {
  contain: content;
  will-change: scroll-position;
}

.launch-target-panel {
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
  padding: 0.5rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--bg-surface);
}

.launch-target-card {
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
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
  border-radius: var(--radius-lg);
  border: 1px solid var(--border);
  background: var(--bg-raised);
}

.source-row-ignored {
  opacity: 0.8;
}

.source-roles-line {
  flex-basis: 100%;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
  min-width: 0;
}

.source-roles {
  font-size: 0.75rem;
  line-height: 1.35;
  color: var(--text-secondary);
  overflow-wrap: anywhere;
}

.source-paths {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}

.source-return-bar {
  display: flex;
  justify-content: flex-start;
}

#detail-sources-manage:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 4px;
  border-radius: var(--radius-lg);
}

.source-observations {
  flex-basis: 100%;
  display: flex;
  align-items: center;
  gap: 0.5rem;
  margin: 0;
  font-size: 0.75rem;
  line-height: 1.35;
  color: var(--text-muted);
  overflow-wrap: anywhere;
}

.source-observation-preview {
  width: 2.5rem;
  height: 3.25rem;
  flex-shrink: 0;
  object-fit: cover;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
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
  border-radius: var(--radius-full);
  font-size: 0.75rem;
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
  min-height: var(--detail-target);
  padding: 0.25rem 0.5rem;
  border-radius: var(--radius-md);
  font-size: 0.75rem;
  font-family: var(--font-data);
  color: var(--brand-text);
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
  font-size: 0.75rem;
  font-weight: 500;
  padding: 0.1rem 0.45rem;
  border-radius: var(--radius-full);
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

/* Primary text on a light accent tint: the accent marks it, the text keeps 4.5:1
   for every accent preset in both themes. */
.source-primary-badge {
  display: inline-flex;
  align-items: center;
  padding: 0.2rem 0.55rem;
  border-radius: var(--radius-full);
  font-size: 0.75rem;
  font-weight: 600;
  color: var(--text-primary);
  background: color-mix(in srgb, var(--brand) 14%, var(--bg-surface));
  border: 1px solid color-mix(in srgb, var(--brand) 55%, transparent);
}

.source-action-btn {
  display: inline-flex;
  align-items: center;
  min-height: var(--detail-target);
  padding: 0.25rem 0.75rem;
  border-radius: var(--radius-md);
  font-size: 0.75rem;
  font-weight: var(--button-weight, 500);
  color: var(--button-text);
  background: var(--button-bg);
  border: var(--button-border-width) solid var(--button-border);
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

.source-action-btn:hover:not(:disabled) {
  background: var(--button-hover-bg);
  border-color: var(--button-hover-border, var(--button-border));
  color: var(--button-hover-text, var(--button-text));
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
  cursor: not-allowed;
}

.ignored-sources-disclosure {
  border-radius: var(--radius-lg);
  border: 1px dashed var(--border);
  padding: 0.45rem 0.65rem;
  background: var(--bg-inset, var(--bg-surface));
}

.ignored-sources-summary {
  min-height: var(--detail-target);
  cursor: pointer;
  font-size: 0.75rem;
  font-weight: 500;
  color: var(--text-secondary);
  list-style: none;
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  border-radius: var(--radius-sm);
}

.ignored-sources-summary::-webkit-details-marker {
  display: none;
}

.ignored-sources-summary::before {
  content: "▸";
  font-size: 0.75rem;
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
  min-height: var(--detail-target);
  padding: 0.25rem 0.625rem;
  border-radius: var(--radius-md);
  font-size: 0.75rem;
  font-weight: 500;
  color: var(--text-secondary);
  background: var(--bg-raised);
  border: 1px solid var(--border);
  transition: color 0.15s ease, background-color 0.15s ease, border-color 0.15s ease;
}

.field-reset-btn:hover:not(:disabled) {
  color: var(--brand-text);
  border-color: color-mix(in srgb, var(--brand) 50%, var(--border));
  background: var(--bg-overlay);
}

.launch-target-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  min-height: 3.25rem;
  padding: 0.55rem 0.6rem;
}

/* Long buttons, as in other languages, go below the name. */
.launch-target-main {
  min-width: 0;
  flex: 1 1 8rem;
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
  font-size: 0.75rem;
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

.launch-target-name-row {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  min-width: 0;
}

.launch-target-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 0.8125rem;
  font-weight: 600;
  color: var(--text-primary);
}

.launch-target-version-badge {
  flex-shrink: 0;
  padding: 0.1rem 0.4rem;
  border-radius: var(--radius-md);
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-family: var(--font-data);
  font-size: 0.75rem;
  line-height: 1.3;
}

.launch-target-mode-badge {
  font-family: inherit;
}

.launch-target-separator {
  height: 1px;
  margin: 0.1rem 0.25rem;
  background: var(--border);
}

.launch-target-detected-root {
  justify-content: center;
}

.launch-target-path,
.launch-target-empty {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: var(--font-data);
  font-size: 0.75rem;
  color: var(--text-muted);
}

.launch-target-empty {
  padding: 0.4rem 0.6rem;
}

.launch-target-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.35rem;
}

.launch-target-action,
.launch-target-order-btn,
.launch-target-add-button {
  background: var(--button-bg);
  border: var(--button-border-width) solid var(--button-border);
  color: var(--button-text);
  border-radius: var(--radius-lg);
  font-size: 0.75rem;
  font-weight: var(--button-weight, 500);
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}

.launch-target-action {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  min-height: var(--detail-target);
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
  min-width: var(--detail-target);
  min-height: var(--detail-target);
  padding: 0.35rem 0.45rem;
  color: var(--text-secondary);
}

.launch-target-add-button {
  align-self: flex-start;
  min-height: var(--detail-target);
  padding: 0.4rem 0.65rem;
  color: var(--text-secondary);
}

.launch-target-action:hover:not(:disabled),
.launch-target-order-btn:hover:not(:disabled),
.launch-target-add-button:hover:not(:disabled) {
  background: var(--button-hover-bg);
  border-color: var(--button-hover-border, var(--button-border));
  color: var(--button-hover-text, var(--button-text));
}

/* Deletes a folder: the danger look of the shared buttons. */
.launch-target-action--danger {
  --button-hover-border: var(--danger-border);
  --button-hover-text: var(--danger-text);
  background: transparent;
  border-color: var(--danger-border);
  color: var(--danger-text);
}
.launch-target-action--danger:hover:not(:disabled) {
  background: var(--danger-bg);
  color: var(--danger-text);
}

.launch-target-action.ui-play-btn,
.launch-target-action.ui-play-btn:hover:not(:disabled) {
  background: var(--play);
  border-color: var(--play);
  color: var(--on-play);
}

@media (max-width: 768px) {
  .launch-target-row {
    flex-flow: column;
    align-items: stretch;
  }
  .launch-target-main {
    flex-basis: auto;
  }

  .launch-target-form {
    grid-template-columns: 1fr;
  }

  .launch-target-actions {
    justify-content: flex-start;
  }

  .launch-target-form-actions {
    justify-content: flex-start;
  }
}

/* The open question about a new version, first in Overview. */
.update-trial-card {
  padding: 1rem 1.125rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-xl);
  background: var(--bg-raised);
  display: flex;
  flex-direction: column;
  gap: 0.375rem;
}
.update-trial-heading {
  font-size: 1rem;
  font-weight: 600;
  color: var(--text-primary);
  margin: 0;
}
.update-trial-body {
  font-size: 0.875rem;
  color: var(--text-secondary);
  margin: 0;
}
.update-trial-note {
  font-size: 0.75rem;
  color: var(--text-muted);
  margin: 0;
}
.update-trial-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-top: 0.5rem;
}

/* The facts at the top of Overview: label and value on one line, only what is known. */
.detail-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 0.375rem 1.5rem;
}
.detail-fact {
  display: flex;
  align-items: baseline;
  gap: 0.5rem;
  min-width: 0;
}
.detail-fact--wide-only {
  display: none;
}
.detail-fact-label {
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
  gap: 0.125rem;
  font-size: 0.75rem;
  color: var(--text-secondary);
}
.detail-fact-value {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 0 0.5rem;
  min-width: 0;
  margin: 0;
  font-size: 0.875rem;
  color: var(--text-primary);
  overflow-wrap: anywhere;
}
.detail-fact-main {
  font-weight: 600;
}
.detail-fact-main--rating {
  color: var(--rating-accent);
}
.detail-fact-star {
  display: inline-block;
  width: 0.85rem;
  height: 0.85rem;
  margin-right: 0.25rem;
  vertical-align: -0.125em;
}
.detail-fact-note {
  font-size: 0.75rem;
  color: var(--text-secondary);
}

/* A heading on Overview with its lock mark, save state and small links. */
.overview-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.25rem 0.5rem;
  min-height: var(--detail-target);
  margin-bottom: 0.5rem;
}
.overview-heading-end {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
  margin-left: auto;
}
.overview-heading > .overview-heading-link {
  margin-left: auto;
}
.overview-heading-link {
  min-height: var(--detail-target);
  padding-inline: 0.25rem;
  border-radius: var(--radius-md);
  font-size: 0.75rem;
  color: var(--text-secondary);
  text-decoration: underline;
  text-decoration-color: var(--border-hover);
  text-underline-offset: 3px;
}
.overview-heading-link:hover {
  color: var(--text-primary);
  text-decoration-color: currentColor;
}
.overview-heading-link:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}

/* A locked field says what the lock means while it is edited. */
.lock-scope:focus-within :deep(.field-lock-note),
.lock-scope--editing :deep(.field-lock-note) {
  display: block;
}

/* Sources, closed: one line. */
.sources-line-text {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  font-size: 0.8125rem;
  font-weight: 400;
  color: var(--text-secondary);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sources-line-action {
  flex-shrink: 0;
  font-size: 0.75rem;
  font-weight: 500;
  color: var(--text-primary);
}
.source-notice {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem 0.75rem;
}
.source-notice > .detail-help-text {
  flex: 1 1 18rem;
}

/* Info fields: short values share a row, long ones take the full width. */
.info-grid {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 1rem;
}
.info-grid > * { grid-column: span 6; }
.info-grid > .info-third { grid-column: span 2; }
/* A Reset button makes one label row taller: both fields still stand on one line. */
.info-grid > .info-half { grid-column: span 3; align-self: end; }
@container game-detail (max-width: 36rem) {
  .info-grid > .info-third { grid-column: span 3; }
  .info-grid > .info-third + .info-third + .info-third,
  .info-grid > .info-half { grid-column: span 6; }
}

/* A wide dialog: the facts stand in their own column on the right, and the text and
   lists keep the line length they have in a narrower dialog. The facts cover all rows
   (rows with no section have no height, because margins make the space, not gaps). */
@container game-detail (min-width: 66rem) {
  .detail-overview:has(> .detail-facts) {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 18rem;
    column-gap: 2rem;
    align-items: start;
  }
  .detail-overview > * {
    grid-column: 1;
    min-width: 0;
  }
  .detail-overview > .detail-facts {
    grid-column: 2;
    grid-row: 1 / span 30;
    display: block;
    margin-block: 0;
    padding: 0.375rem 1rem;
    border: 1px solid var(--border);
    border-radius: var(--radius-xl);
    background: var(--bg-raised);
  }
  .detail-facts > .detail-fact,
  .detail-facts > .detail-fact--wide-only {
    display: grid;
    grid-template-columns: 6.5rem minmax(0, 1fr);
    gap: 0.75rem;
    padding-block: 0.5rem;
  }
  .detail-fact + .detail-fact {
    border-top: 1px solid var(--border);
  }
  .detail-fact-value {
    flex-direction: column;
    gap: 0.125rem;
  }
  /* The same times stand in the facts here. */
  .detail-timestamps {
    display: none;
  }
}

/* A group heading with its user-guide link at the end of the line. The link keeps
   a full target without making the row taller. */
.settings-help-link {
  min-height: var(--detail-target);
  margin-block: calc((1.5rem - var(--detail-target)) / 2);
}
.detail-heading-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
}
.detail-heading-row > .detail-group-heading,
.detail-heading-row > .integration-heading { margin: 0; }
/* A Help link beside a text of more than one line stands at its first line. */
.source-notice:has(> .settings-help-link),
.detail-heading-row:has(> .detail-help-text) { align-items: flex-start; }
/* Prose in every tab and child component: at most about 75 characters a line. In Inter
   one ch (a digit) is wider than an average letter, so that is 54ch.
   A block that is not a paragraph takes .detail-prose. */
.detail-panels :deep(:is(p:not(.truncate, .source-observations), li:not(:has(> *)), .detail-prose)) {
  max-width: 54ch;
}
/* In a row with a button, the button stays at the right edge. */
.detail-panels :deep(p.flex-1) { margin-inline-end: auto; }
.detail-help-text {
  font-size: 0.75rem;
  line-height: 1.125rem;
  color: var(--text-secondary);
}

/* The game's description on Overview: read-only, four lines until "Show more". */
.detail-synopsis-text {
  font-size: 0.875rem;
  line-height: 1.375rem;
  color: var(--text-primary);
  white-space: pre-line;
  overflow-wrap: anywhere;
}
.detail-synopsis-text--clamped {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 4;
  line-clamp: 4;
  overflow: hidden;
}
.detail-synopsis-toggle {
  margin-top: 0.25rem;
}
.detail-synopsis-toggle:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}

.dev-status-badge {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  border: 1px solid var(--border);
  background: var(--bg-raised);
  color: var(--text-primary);
}
.dev-status-badge--finished { color: var(--success-text); }
.dev-status-badge--onhold { color: var(--warning-text); }
.dev-status-badge--abandoned { color: var(--danger-text); }
.dev-status-attribution {
  font-size: 0.75rem;
  font-weight: 500;
  color: var(--text-muted);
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
  border-radius: var(--radius-lg);
  padding: 0.3rem 0.55rem;
  font-size: 0.75rem;
  font-weight: 600;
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
  border-radius: var(--radius-lg);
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
  cursor: not-allowed;
}

.modal-close-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 2.375rem;
  height: 2.375rem;
  border-radius: var(--radius-lg);
}

.launch-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.5rem;
  border-radius: var(--radius-lg);
  min-height: 2.375rem;
  padding: 0.5rem 1rem;
  font-size: 0.875rem;
  font-weight: 600;
  transition: background-color 0.15s ease, border-color 0.15s ease, box-shadow 0.15s ease;
}

.launch-btn.ui-play-btn {
  border: 1px solid var(--play);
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
  border-radius: var(--radius-chip);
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
  color: var(--brand-text);
  text-decoration: underline;
  text-underline-offset: 2px;
}

.notes-markdown :deep(a:hover) { filter: brightness(1.2); }

.notes-markdown :deep(code) {
  background: var(--bg-overlay);
  border: 1px solid var(--border);
  padding: 0.1rem 0.3rem;
  border-radius: var(--radius-sm);
  font-family: var(--font-data);
  font-size: 0.85em;
  color: var(--text-primary);
}

.notes-markdown :deep(pre) {
  background: var(--bg-inset);
  border: 1px solid var(--border);
  padding: 1rem;
  border-radius: var(--radius-lg);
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
