<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { useKeptValue, usePageResume } from "../composables/usePageResume";
import { keepValue } from "../utils/pageResume";
import { useFieldAutosave } from "../composables/useFieldAutosave";
import { useGamescopeSettings } from "../composables/useGamescopeSettings";
import { useOnboarding } from "../composables/useOnboarding";
import { FILTER_OPTIONS, SCALER_OPTIONS, WINDOW_MODE_OPTIONS } from "../utils/gamescope";
import { DISPLAY_SERVER_OPTIONS, normalizeDisplayServer } from "../utils/displayServer";
import { GRAPHICS_RENDERING_OPTIONS, fallbackNote, normalizeGraphicsFallback, normalizeGraphicsRendering, type GraphicsFallback, type GraphicsRendering } from "../utils/renderingMode";
import { buildLinkBrowserOptions, privateWindowAvailability } from "../utils/linkBrowser";
import type { BrowserChoice, DisplayServer, GamescopeFilter, GamescopeScaler, GamescopeWindowMode } from "../services/api";
import FieldSaveFeedback from "../components/FieldSaveFeedback.vue";
import SettingRow from "../components/settings/SettingRow.vue";
import SettingsGroup from "../components/settings/SettingsGroup.vue";
import ToolInstallHint from "../components/settings/ToolInstallHint.vue";
import FieldOrderSettings from "../components/settings/FieldOrderSettings.vue";
import TrackingSettings from "../components/settings/TrackingSettings.vue";
import DownloadSourceSettings from "../components/settings/DownloadSourceSettings.vue";
import SettingsHelpLink from "../components/settings/SettingsHelpLink.vue";
import SettingsScopeMark from "../components/settings/SettingsScopeMark.vue";
import SiteHealthLine from "../components/settings/SiteHealthLine.vue";
import RunningGamesReadiness from "../components/settings/RunningGamesReadiness.vue";
import RunnerSetting from "../components/settings/RunnerSetting.vue";
import { runnerLabel, isRunnerPath, optionalToolsSummary, windowsReadiness, type OptionalTool, type ReadinessTarget, type UmuReadiness } from "../utils/settingsReadiness";
import { useSaveStatus } from "../composables/useSaveStatus";
import { settingsLoadSignal } from "../composables/useSettingsGroupLoad";
import { repeatChange, saveErrorText } from "../utils/saveError";
import { CLOSE_BEHAVIOR_EVENT, CLOSE_BEHAVIOR_OPTIONS, noTrayText, normalizeCloseBehavior } from "../utils/closeRequest";
import { loginEntryNotes, loginSwitchDisabled } from "../utils/loginEntry";
import type { CloseBehavior, LcPlusMode, LcPlusStatus, LoginEntryState, SettingsPayload, SourceProvider } from "../services/api";
import { lcPlusCheckReason, lcPlusDetectedText } from "../utils/lewdcorner";
import { mergeSettingsFields } from "../utils/settingsMerge";
import { readPresetsForSave, type CollectionTabKind, type LibraryFilterPreset } from "../utils/libraryViewState";
import { confirmAction } from "../utils/confirm";
import { F95_OFF_CONFIRM, siteSwitches, withSiteOn } from "../utils/sourceSites";
import { PROVIDER_ORDER } from "../utils/gameSources";
import { siteHealthStatusLine } from "../utils/sourceHealth";
import { sectionScope } from "../utils/settingsScope";
import { loadingSummary, sitesSummary as sitesSummaryOf } from "../utils/settingsSummary";
import { setNetworkPolicy } from "../composables/useSitesOff";
import { saveStatsEnabled, setStatsEnabled, statsEnabled, turnStatsOff } from "../composables/useStatsEnabled";
import { effectiveSourcesOff } from "../utils/networkPolicy";
import { buttonPreference, buttonStyle, setButtonPreference } from "../utils/controllerButtons";
import { gamingMode, setTvPreference, tvModeActive, tvPreference } from "../utils/tvMode";
import { folderSpaceText } from "../utils/installArchive";
import { DEFAULT_FOLDER_PATTERN, folderPatternError, folderPatternExample } from "../utils/folderPattern";
import { formatSize } from "../utils/torrentDownloads";
import type { LibraryFolder, SourceHealthRow } from "../services/api";
import { onScopeDispose, computed, reactive, ref, useTemplateRef, onMounted, onUnmounted, watch, nextTick, provide } from "vue";
import { onBeforeRouteLeave, useRoute } from "vue-router";
import { settingsDisclosures, settingsVisibleRows } from "../utils/settingsVisibility";
import { KEEP_PRESETS, parseBackupLimit } from "../utils/gameSaves";
import { matchPointers } from "../utils/settingsPointers";
import { matchSettings, settingsSearchTerms, type SettingsSearchSection } from "../utils/settingsSearch";
import { pickActiveSection } from "../utils/settingsNav";
import { stickyScrollPaddingTop } from "../utils/libraryStickyContext";
import { useEventListener } from "../composables/useEventListener";
import { useKeepFocus } from "../composables/useKeepFocus";
import { focusAfterRemoval, focusIfLost } from "../utils/removalFocus";
import { canInstallAgain, cancelledInstallNote } from "../utils/runtimeInstall";
import { controllerFocusText, useControllerActions } from "../utils/controllerActions";
import { focusCandidates, pickNext } from "../utils/spatialFocus";
import {
  IconAlertCircle,
  IconArrowDown,
  IconArrowUp,
  IconCheck,
  IconChevronRight,
  IconCircleCheck,
  IconDatabase,
  IconDownload,
  IconDownloadFilled,
  IconExternalLink,
  IconFolderOpen,
  IconLayout2,
  IconLoader2,
  IconPalette,
  IconPlayerPlay,
  IconSettings,
  IconSparkles,
  IconTool,
} from "@tabler/icons-vue";
import { api, onWebviewReady } from "../services/api";
import { gamesStore } from "../composables/useGamesStore";
const onboarding = useOnboarding();
import { errorReason, notify, notifyError, notifyUndo } from "../utils/toast";
import { startPoller, type Poller } from "../utils/polling";
import { motionEnabled, saveMotionPreference } from "../utils/motionPreference";
import { coverAnimation, saveCoverAnimation } from "../utils/coverAnimation";
import {
  accentPreference,
  previewAccentPreference,
  setAccentPreference,
  type AccentPreference,
  type AccentPreset,
} from "../utils/accentPreference";
import { setSidebarGirl, sidebarGirl } from "../utils/sidebarGirl";
import { setStylePreference, STYLE_OPTIONS, stylePreference } from "../utils/stylePreference";
import {
  isDarkTheme,
  setThemePreference,
  themePreference,
  type ThemePreference,
} from "../utils/themePreference";
import { INTERFACE_SCALE_OPTIONS, interfaceScale, setInterfaceScale, toCssPx } from "../utils/interfaceScalePreference";
import {
  TEXT_SIZE_OPTIONS,
  setTextSizePreference,
  textSizePreference,
} from "../utils/textSizePreference";
import type {
  CollectionsResponse,
  RuntimeInstallJob,
  RuntimeInstallStatus,
  ProtonDownloadStatus,
  PerformanceToolHints,
  PlatformCapabilities,
  RpgmakerLinuxRunnerStatus,
  RpgmakerRunnerInstallStatus,
  SaveBackupKeep,
  SettingsResponse,
  RunnerInfo,
} from "../services/api";
import { CONSERVATIVE_PLATFORM_CAPABILITIES } from "../services/api";
import { loadPlatformCapabilities } from "../utils/platformCapabilities";
import { getRpgmakerRunnerUiState } from "../utils/rpgmakerRunner";
import { validateCustomPlayStatuses } from "../utils/playStatus";
import PathStatus from "../components/PathStatus.vue";
import PathText from "../components/PathText.vue";
import CompanionToolsSettings from "../components/CompanionToolsSettings.vue";
import LaunchCommandSettings from "../components/settings/LaunchCommandSettings.vue";
import EasyRpgSettings from "../components/settings/EasyRpgSettings.vue";
import RunnerScriptsSetting from "../components/settings/RunnerScriptsSetting.vue";
import LanguageSettings from "../components/settings/LanguageSettings.vue";
import AutoSaveBackupSettings from "../components/settings/AutoSaveBackupSettings.vue";
import SaveBackupFolderSetting from "../components/settings/SaveBackupFolderSetting.vue";
import DataFolderSetting from "../components/settings/DataFolderSetting.vue";
import SandboxSettings from "../components/SandboxSettings.vue";
import LocaleEmulatorSettings from "../components/LocaleEmulatorSettings.vue";
import UmuSettings from "../components/UmuSettings.vue";
import CatalogSettings from "../components/CatalogSettings.vue";
import SteamSettings from "../components/SteamSettings.vue";
import FileHostAccounts from "../components/FileHostAccounts.vue";
import TText from "../components/TText.vue";
import TorrentSettings from "../components/TorrentSettings.vue";
import { foldForSearch, formatFixed, searchWords, t, tCountPlain, type TextName } from "../i18n";
import { MAX_ACTIVE_DOWNLOADS, clampLimitKib, limitInMebibytes } from "../utils/downloadQueue";
import type { SandboxStatus } from "../services/api";

const coverAnimationOptions = [
  { value: "always", label: t("settings.page.always") },
  { value: "hover", label: t("settings.page.on_hover") },
  { value: "never", label: t("settings.page.never") },
] as const;

const RPGMAKER_LINUX_REPO_URL =
  "https://github.com/bakustarver/rpgmakermlinux-cicpoffs";
const URM_PAGE_URL = "https://0x52.dev/mods/Universal-Ren-Py-Mod-1000";

const protonPath = ref("");
const availableRunners = ref<RunnerInfo[]>([]);
const runnersLoaded = ref(false);
const customStatuses = ref<string[]>([]);
const newStatus = ref("");
const statusError = ref("");
// Collections apply immediately through their own API.
const collectionList = ref<string[]>([]);
const smartCollectionList = ref<LibraryFilterPreset[]>([]);
// Counts the changes of these two lists, so a slower read never puts an old list back.
let listChanges = 0;
const newCollectionName = ref("");
// "Add new games to": one manual collection, "" for None. Rename and delete follow it, as in the backend.
const newGameCollection = ref("");
const newGameCollectionStatus = useSaveStatus();
const collectionError = ref("");
const renamingCollection = ref<{ kind: CollectionTabKind; name: string } | null>(null);
const renameCollectionDraft = ref("");
const urmPath = ref("");
const prefixPath = ref("");
const rpgmakerLinuxRunnerPath = ref("");
const libraryFolder = ref("");
const libraryFolders = ref<string[]>([]);
const libraryFolderStatus = ref<LibraryFolder[]>([]);
const folderStatusFailed = ref(false);
const refreshFolderStatus = async () => {
  try {
    libraryFolderStatus.value = await api.listLibraryFolders();
    folderStatusFailed.value = false;
  } catch (error) {
    console.error("Could not read the library folders", error);
    folderStatusFailed.value = true;
  }
};
// The backend lists saved folders only: a new one has no answer until its save is done.
const folderFreeSpace = (path: string) => folderSpaceText(
  libraryFolderStatus.value.find((entry) => entry.path === path),
  !folderStatusFailed.value && foldersSave.state.value !== "error",
);
// Removed folders whose save is not done yet: the Undo offer comes after it.
let removedFolders: { path: string; index: number }[] = [];
const removeLibraryFolder = (path: string) => {
  if (path === libraryFolder.value && libraryFolders.value.length > 1) return;
  const index = libraryFolders.value.indexOf(path);
  removedFolders.push({ path, index });
  libraryFolders.value = libraryFolders.value.filter((entry) => entry !== path);
  if (!libraryFolders.value.length) libraryFolder.value = "";
  void foldersSave.commit();
  void focusAfterRemoval(() => settingsRoot.value, "[data-remove-folder]:not(:disabled)", index, "#settings-add-folder");
};
const offerFolderUndo = async () => {
  const saved = savedValues.value.libraryFolders;
  const done = removedFolders.filter(({ path }) => !saved.includes(path) && !libraryFolders.value.includes(path));
  removedFolders = removedFolders.filter((folder) => !done.includes(folder) && !libraryFolders.value.includes(folder.path));
  for (const { path, index } of done) {
    notifyUndo(t("settings.page.removed_from_the_library_folders", { path }), async () => {
      // Add it to the folders of now: they can have changed since, also on another page.
      const now = await api.getSettings();
      const folders = [...(now.library_folders ?? [])];
      if (!folders.includes(path)) folders.splice(Math.min(index, folders.length), 0, path);
      const folder = now.library_folder || path;
      const result = await api.saveSettings({ library_folder: folder, library_folders: folders });
      if (!result.success) throw new Error(result.error || t("settings.page.could_not_add_the_folder"));
      window.dispatchEvent(new CustomEvent(LIBRARY_FOLDERS_RESTORED, { detail: { folder, folders } }));
    });
  }
};
// The Undo toast can outlive this page: the page that is open then takes the restored folders.
const LIBRARY_FOLDERS_RESTORED = "wlib-library-folders-restored";
useEventListener(window, LIBRARY_FOLDERS_RESTORED, (event) => {
  const { folder, folders } = (event as CustomEvent<{ folder: string; folders: string[] }>).detail;
  libraryFolder.value = folder;
  libraryFolders.value = folders;
  savedValues.value = { ...savedValues.value, libraryFolder: folder, libraryFolders: [...folders] };
  foldersSave.resetSaved(libraryValue.value);
  void foldersSave.commit(); // Nothing to save: this only clears an old error.
  persistedGeneration++;
  void refreshFolderStatus();
});
const lcSettings = [
  { key: "lc_enabled", label: t("settings.page.find_lewdcorner_threads"), words: searchWords("settings.lewdcorner.keywords", "settings.page.find_lewdcorner_threads"), description: t("settings.page.find_lewdcorner_threads_for_your_games") },
] as const;
// Save one payload at once and show "Saving…", "Saved" or the error on the row's status.
// `again` is what "Try again" does after a failure (the whole change, not only the request).
const saveNow = (status: ReturnType<typeof useSaveStatus>, payload: SettingsPayload, again: () => unknown) => status.run(async () => {
  const result = await api.saveSettings(payload);
  if (!result || result.success === false) throw new Error(result?.error || t("frame.unknown_error"));
}, again);
// "Add tags from LC, DLsite, VNDB, Steam and itch.io": on by default; a change merges every game's tags again.
const sourceTagsEnabled = ref(true);
const sourceTagsSaving = ref(false);
const sourceTagsStatus = useSaveStatus();
const saveSourceTags = async (event: Event) => {
  const previous = sourceTagsEnabled.value;
  sourceTagsEnabled.value = (event.target as HTMLInputElement).checked;
  sourceTagsSaving.value = true;
  if (!(await saveNow(sourceTagsStatus, { source_tags_enabled: sourceTagsEnabled.value }, repeatChange(event, saveSourceTags)))) sourceTagsEnabled.value = previous;
  sourceTagsSaving.value = false;
};
// The Stats page. Turning it off asks first (composables/useStatsEnabled.ts).
const statsStatus = useSaveStatus();
const statsBusy = ref(false);
const changeStats = async (event: Event) => {
  const box = event.target as HTMLInputElement;
  const save = (work: () => Promise<void>): Promise<boolean> => statsStatus.run(work, () => save(work));
  statsBusy.value = true;
  try {
    if (box.checked) await save(() => saveStatsEnabled(true));
    else await turnStatsOff(save);
  } catch (error) {
    statsStatus.fail(errorReason(error));
  } finally {
    statsBusy.value = false;
    // Cancelled or not saved: the switch shows what is true.
    box.checked = statsEnabled.value;
    void focusIfLost(() => box);
  }
};
// Store artwork content switches (device-local, on by default): a hidden
// class is never requested, a cached copy included.
const artworkKeys = ["artwork_show_mature", "artwork_show_unclassified"] as const;
type ArtworkKey = (typeof artworkKeys)[number];
const artworkValues = reactive<Record<ArtworkKey, boolean>>({ artwork_show_mature: true, artwork_show_unclassified: true });
const artworkSaving = reactive<Record<ArtworkKey, boolean>>({ artwork_show_mature: false, artwork_show_unclassified: false });
const artworkStatus: Record<ArtworkKey, ReturnType<typeof useSaveStatus>> = {
  artwork_show_mature: useSaveStatus(),
  artwork_show_unclassified: useSaveStatus(),
};
const saveArtworkSwitch = async (key: ArtworkKey, event: Event) => {
  const previous = artworkValues[key];
  artworkValues[key] = (event.target as HTMLInputElement).checked;
  artworkSaving[key] = true;
  if (!(await saveNow(artworkStatus[key], { [key]: artworkValues[key] }, repeatChange(event, (e) => saveArtworkSwitch(key, e))))) artworkValues[key] = previous;
  artworkSaving[key] = false;
};
// Settings → Sources: shared sites (`sources_off`), device override, and Local only.
const siteProviders = ref<SourceProvider[]>([]);
const siteRows = computed(() => siteSwitches(siteProviders.value));
const sitesOff = ref<string[]>([]);
const sourcesOverrideEnabled = ref(false);
const sourcesOffOverride = ref<string[]>([]);
const localOnly = ref(false);
const siteSaving = ref(false);
const overrideToggleSaving = ref(false);
const overrideSiteSaving = ref(false);
const localOnlySaving = ref(false);
const overrideToggleStatus = useSaveStatus();
const localOnlyStatus = useSaveStatus();
// One save status per site row, so "Saved" shows on the switch that changed.
const siteStatus: Record<string, ReturnType<typeof useSaveStatus>> = Object.fromEntries(
  PROVIDER_ORDER.map((id) => [id, useSaveStatus()]),
);
const overrideSiteStatus: Record<string, ReturnType<typeof useSaveStatus>> = Object.fromEntries(
  PROVIDER_ORDER.map((id) => [id, useSaveStatus()]),
);
const siteRowStatus = (id: string) => siteStatus[id] ?? siteStatus.f95!;
const overrideSiteRowStatus = (id: string) => overrideSiteStatus[id] ?? overrideSiteStatus.f95!;
const effectiveOff = computed(() =>
  effectiveSourcesOff(sitesOff.value, sourcesOverrideEnabled.value, sourcesOffOverride.value),
);
const sourceHealthRows = ref<SourceHealthRow[]>([]);
const loadSourceHealth = async () => {
  try {
    const res = await api.getSourceHealth();
    if (res && res.success !== false) {
      sourceHealthRows.value = res.rows ?? [];
    }
  } catch (error) {
    console.error("Failed to load source health", error);
  }
};
useEventListener(window, "wlib-source-health", () => {
  void loadSourceHealth();
});
const siteHealth = computed(() => Object.fromEntries(
  PROVIDER_ORDER.map((id) => [id, siteHealthStatusLine(id, sourceHealthRows.value, effectiveOff.value.includes(id))]),
));
const sitesSummary = computed(() => sitesSummaryOf({
  loaded: settingsLoaded.value && !settingsLoadError.value,
  failed: !!settingsLoadError.value,
  sites: siteRows.value.map((site) => site.id),
  off: sitesOff.value,
  problems: siteRows.value.filter((site) => siteHealth.value[site.id]?.action).map((site) => site.id),
  overridden: sourcesOverrideEnabled.value,
}));
const lcSiteOn = computed(() => !effectiveOff.value.includes("lc"));
const syncUiNetworkPolicy = () => {
  setNetworkPolicy({ sitesOff: effectiveOff.value, localOnly: localOnly.value });
};
// Sync can change the shared list while this page shows a device override.
// Keep the masked list current so "Use the synced list" restores the latest choices.
useEventListener(window, "wlib-network-policy-changed", (event) => {
  const shared = (event as CustomEvent<{ sources_off?: string[] }>).detail?.sources_off;
  if (!siteSaving.value && Array.isArray(shared)) sitesOff.value = [...shared];
});
const saveSiteOn = async (site: string, event: Event, confirmed = false) => {
  const input = event.target as HTMLInputElement;
  const on = input.checked;
  if (!confirmed && !on && site === "f95" && !(await confirmAction({ ...F95_OFF_CONFIRM }))) {
    input.checked = true;
    return;
  }
  const previous = sitesOff.value;
  sitesOff.value = withSiteOn(previous, site, on);
  siteSaving.value = true;
  if (await saveNow(siteRowStatus(site), { sources_off: sitesOff.value }, repeatChange(event, (e) => saveSiteOn(site, e, true)))) {
    syncUiNetworkPolicy();
  } else {
    sitesOff.value = previous;
    input.checked = !on;
  }
  siteSaving.value = false;
};
const saveOverrideEnabled = async (event: Event) => {
  const input = event.target as HTMLInputElement;
  const enabled = input.checked;
  const previous = sourcesOverrideEnabled.value;
  sourcesOverrideEnabled.value = enabled;
  overrideToggleSaving.value = true;
  if (await saveNow(overrideToggleStatus, { sources_override_enabled: enabled }, repeatChange(event, saveOverrideEnabled))) {
    syncUiNetworkPolicy();
  } else {
    sourcesOverrideEnabled.value = previous;
    input.checked = previous;
  }
  overrideToggleSaving.value = false;
};
const restoreSharedSites = async () => {
  const previous = sourcesOverrideEnabled.value;
  sourcesOverrideEnabled.value = false;
  overrideToggleSaving.value = true;
  if (await saveNow(overrideToggleStatus, { sources_override_enabled: false }, restoreSharedSites)) {
    syncUiNetworkPolicy();
  } else {
    sourcesOverrideEnabled.value = previous;
  }
  overrideToggleSaving.value = false;
};
const saveOverrideSiteOn = async (site: string, event: Event) => {
  const input = event.target as HTMLInputElement;
  const on = input.checked;
  const previous = sourcesOffOverride.value;
  sourcesOffOverride.value = withSiteOn(previous, site, on);
  overrideSiteSaving.value = true;
  if (await saveNow(overrideSiteRowStatus(site), { sources_off_override: sourcesOffOverride.value }, repeatChange(event, (e) => saveOverrideSiteOn(site, e)))) {
    syncUiNetworkPolicy();
  } else {
    sourcesOffOverride.value = previous;
    input.checked = !on;
  }
  overrideSiteSaving.value = false;
};
const saveLocalOnly = async (event: Event) => {
  const input = event.target as HTMLInputElement;
  const next = input.checked;
  const previous = localOnly.value;
  localOnly.value = next;
  localOnlySaving.value = true;
  if (await saveNow(localOnlyStatus, { local_only: next }, repeatChange(event, saveLocalOnly))) {
    syncUiNetworkPolicy();
  } else {
    localOnly.value = previous;
    input.checked = previous;
  }
  localOnlySaving.value = false;
};
const lcValues = reactive({ lc_enabled: false });
const lcSaving = reactive({ lc_enabled: false });
const lcStatus = { lc_enabled: useSaveStatus() };
const saveLcSetting = async (key: typeof lcSettings[number]["key"], event: Event) => {
  const previous = lcValues[key];
  lcValues[key] = (event.target as HTMLInputElement).checked;
  lcSaving[key] = true;
  if (await saveNow(lcStatus[key], { [key]: lcValues[key] }, repeatChange(event, (e) => saveLcSetting(key, e)))) {
    // Turning LC on can start an LC Plus check; read the new state back.
    void refreshLcPlus();
  } else {
    lcValues[key] = previous;
  }
  lcSaving[key] = false;
};
// "LC Plus": Auto, Yes or No. In Auto, the detected tier and "Check again".
const lcPlus = reactive<LcPlusStatus>({
  lc_plus: false, lc_plus_mode: "auto", lc_plus_detected: "", lc_plus_detected_at: "", lc_plus_check: "ready",
});
const lcPlusSaving = ref(false);
const lcPlusStatus = useSaveStatus();
const lcPlusChecking = ref(false);
const lcPlusMessage = ref("");
const lcPlusCheckDisabled = computed(() => lcPlusCheckReason(lcPlus.lc_plus_check, lcValues.lc_enabled));
const applyLcPlus = (data: Partial<LcPlusStatus>) => {
  if (data.lc_plus_mode) lcPlus.lc_plus_mode = data.lc_plus_mode;
  if (typeof data.lc_plus === "boolean") lcPlus.lc_plus = data.lc_plus;
  if (data.lc_plus_detected !== undefined) lcPlus.lc_plus_detected = data.lc_plus_detected;
  if (data.lc_plus_detected_at !== undefined) lcPlus.lc_plus_detected_at = data.lc_plus_detected_at;
  if (data.lc_plus_check) lcPlus.lc_plus_check = data.lc_plus_check;
};
const refreshLcPlus = async () => {
  try {
    const data = await api.getSettings();
    if (!lcPlusSaving.value) applyLcPlus(data);
  } catch {
    // The row keeps its last state; the next settings load reads it again.
  }
};
const saveLcPlusMode = async (event: Event) => {
  const previous = lcPlus.lc_plus_mode;
  const mode = (event.target as HTMLSelectElement).value as LcPlusMode;
  lcPlus.lc_plus_mode = mode;
  lcPlusMessage.value = "";
  lcPlusSaving.value = true;
  if (!(await saveNow(lcPlusStatus, { lc_plus_mode: mode }, repeatChange(event, saveLcPlusMode)))) lcPlus.lc_plus_mode = previous;
  lcPlusSaving.value = false;
  void refreshLcPlus();
};
const checkLcPlus = async () => {
  lcPlusChecking.value = true;
  lcPlusMessage.value = "";
  try {
    const result = await api.checkLcPlus();
    applyLcPlus(result);
    if (!result.success) lcPlusMessage.value = result.error || t("settings.page.lc_plus_not_checked");
    else if (result.checked_without_result) lcPlusMessage.value = t("settings.page.lc_plus_could");
  } catch (error) {
    lcPlusMessage.value = t("settings.page.lc_plus_not_checked_reason", { reason: String(error) });
  } finally {
    lcPlusChecking.value = false;
  }
};
const libraryFolderPattern = ref(DEFAULT_FOLDER_PATTERN);
const downloadsFolder = ref("");
const inAppDownloadFolder = ref("");
const downloadDetectionEnabled = ref(true);
const storageRecountAfterChanges = ref(false);
// The download queue settings; the Downloads page has the same four (DownloadQuickSettings.vue).
const downloadLimitKib = ref(0);
const downloadMaxActive = ref(2);
const downloadPauseWhilePlaying = ref(true);
const downloadPauseOnBattery = ref(false);
const enableLogging = ref(false);
const gamemodeEnabled = ref(false);
const mangohudEnabled = ref(false);
const performanceTools = ref({ gamemode: false, mangohud: false });
const performanceToolsLoaded = ref(false);
const performanceToolHints = ref<PerformanceToolHints>({});
const loadPerformanceTools = async (refresh = false) => {
  performanceTools.value = await api.getPerformanceTools(refresh);
  performanceToolHints.value = await api.getPerformanceToolHints().catch(() => ({}));
};
const checkingTools = ref(false);
// One check looks for all three tools, whichever "Check again" was used.
const toolCheckFailed = ref(false);
const checkToolsAgain = async (switchId: string) => {
  if (checkingTools.value) return;
  checkingTools.value = true;
  toolCheckFailed.value = false;
  try {
    await loadPerformanceTools(true);
    await gamescope.loadStatus();
    toolCheckFailed.value = gamescope.checkFailed.value;
  } catch (error) { toolCheckFailed.value = true; notifyError(errorReason(error), t("settings.page.could_not_check")); }
  finally { checkingTools.value = false; }
  // Found: the install block and its button are gone, so the switch gets the focus.
  await focusIfLost(() => document.getElementById(switchId));
};
const gamescope = useGamescopeSettings();
const gamescopeInstalled = computed(() => gamescope.status.value?.installed === true);
const gameDisplayServer = ref<DisplayServer>("auto");
const gameDisplayServerStatus = useSaveStatus();
const saveGameDisplayServer = async (event: Event) => {
  const previous = gameDisplayServer.value;
  gameDisplayServer.value = normalizeDisplayServer((event.target as HTMLSelectElement).value);
  if (!(await saveNow(gameDisplayServerStatus, { game_display_server: gameDisplayServer.value }, repeatChange(event, saveGameDisplayServer)))) gameDisplayServer.value = previous;
};
const htmlBuiltinPlayer = ref(true);
const htmlPlayerStatus = useSaveStatus();
const saveHtmlBuiltinPlayer = async (event: Event) => {
  const value = (event.target as HTMLInputElement).checked;
  const previous = htmlBuiltinPlayer.value;
  htmlBuiltinPlayer.value = value;
  if (!(await saveNow(htmlPlayerStatus, { html_builtin_player: value }, repeatChange(event, saveHtmlBuiltinPlayer)))) htmlBuiltinPlayer.value = previous;
};
const backupSavesOnVersionSwitch = ref(true);
const backupOnSwitchStatus = useSaveStatus();
const saveBackupSavesOnVersionSwitch = async (event: Event) => {
  const value = (event.target as HTMLInputElement).checked;
  const previous = backupSavesOnVersionSwitch.value;
  backupSavesOnVersionSwitch.value = value;
  if (!(await saveNow(backupOnSwitchStatus, { backup_saves_on_version_switch: value }, repeatChange(event, saveBackupSavesOnVersionSwitch)))) {
    backupSavesOnVersionSwitch.value = previous;
  }
};
// Graphics rendering applies at the next start (core/render_mode.py). After a
// GPU failure wLib sets Software and records when; Automatic clears that record.
const graphicsRendering = ref<GraphicsRendering>("auto");
const graphicsFallback = ref<GraphicsFallback | null>(null);
const graphicsRenderingChanged = ref(false);
const graphicsRenderingStatus = useSaveStatus();
const saveGraphicsRendering = async (event: Event) => {
  const value = normalizeGraphicsRendering((event.target as HTMLSelectElement).value);
  const previous = graphicsRendering.value;
  graphicsRendering.value = value;
  if (await saveNow(graphicsRenderingStatus, { graphics_rendering: value }, repeatChange(event, saveGraphicsRendering))) {
    graphicsRenderingChanged.value = true;
    if (value === "auto") graphicsFallback.value = null;
  } else {
    graphicsRendering.value = previous;
  }
};
// What closing the window does (core/app_close.py), device-local.
const closeBehavior = ref<CloseBehavior>("ask");
const trayAvailable = ref(true);
const noTray = computed(() => noTrayText(trayAvailable.value, closeBehavior.value));
const closeBehaviorStatus = useSaveStatus();
const saveCloseBehavior = async (event: Event) => {
  const value = normalizeCloseBehavior((event.target as HTMLSelectElement).value);
  const previous = closeBehavior.value;
  closeBehavior.value = value;
  if (!(await saveNow(closeBehaviorStatus, { close_behavior: value }, repeatChange(event, saveCloseBehavior)))) closeBehavior.value = previous;
};
useEventListener(window, CLOSE_BEHAVIOR_EVENT, (event: Event) => {
  closeBehavior.value = normalizeCloseBehavior((event as CustomEvent<unknown>).detail);
});
// "Start wLib when I log in": the system holds the state (core/login_entry.py).
const loginEntry = ref<LoginEntryState | null>(null);
const loginEntryStatus = useSaveStatus();
const loginNotes = computed(() => loginEntryNotes(loginEntry.value, closeBehavior.value));
const applyLoginEntry = (state: LoginEntryState) => {
  loginEntry.value = state;
  // A tray can appear while wLib runs.
  trayAvailable.value = state.tray_available;
};
const loginEntrySaving = () => loginEntryStatus.state.value === "saving";
const loadLoginEntry = async () => {
  if (loginEntrySaving()) return;
  try {
    const result = await api.getLoginEntry();
    if (result.success !== false && !loginEntrySaving()) applyLoginEntry(result);
  } catch (e) {
    console.error("Could not read the login entry", e);
  }
};
const saveLoginEntry = async (event: Event) => {
  const input = event.target as HTMLInputElement;
  const enabled = input.checked;
  const saved = await loginEntryStatus.run(async () => {
    const result = await api.setLoginEntry(enabled);
    if (result.success === false) throw new Error(result.error || t("frame.unknown_error"));
  }, repeatChange(event, saveLoginEntry));
  await loadLoginEntry();
  if (!saved) input.checked = loginEntry.value?.enabled === true;
};
onMounted(() => { void loadLoginEntry(); });
// The user may come back from the autostart settings or the Task Manager.
useEventListener(window, "focus", () => { void loadLoginEntry(); });
// Desktop notifications about downloads (synced) and no sleep while one runs (device-local).
const downloadNotifications = ref(true);
const downloadNotificationsStatus = useSaveStatus();
const saveDownloadNotifications = async (event: Event) => {
  const value = (event.target as HTMLInputElement).checked;
  downloadNotifications.value = value;
  if (!(await saveNow(downloadNotificationsStatus, { download_notifications: value }, repeatChange(event, saveDownloadNotifications)))) downloadNotifications.value = !value;
};
const keepAwakeDownloads = ref(false);
const keepAwakeStatus = useSaveStatus();
const saveKeepAwakeDownloads = async (event: Event) => {
  const value = (event.target as HTMLInputElement).checked;
  keepAwakeDownloads.value = value;
  if (!(await saveNow(keepAwakeStatus, { keep_awake_downloads: value }, repeatChange(event, saveKeepAwakeDownloads)))) keepAwakeDownloads.value = !value;
};
// Device-local browser choice and private-window switch for links (core/browsers.py).
const linkBrowser = ref("");
const linkBrowserName = ref("");
const linkPrivateWindow = ref(false);
const installedBrowsers = ref<BrowserChoice[]>([]);
const defaultBrowserId = ref("");
const defaultBrowserName = ref("");
const browsersLoaded = ref(false);
const browsersLoading = ref(false);
const linkBrowserStatus = useSaveStatus();
const linkPrivateStatus = useSaveStatus();

const ensureBrowsersLoaded = async () => {
  if (browsersLoaded.value || browsersLoading.value) return;
  browsersLoading.value = true;
  try {
    const result = await api.listBrowsers();
    if (result?.success) {
      installedBrowsers.value = Array.isArray(result.browsers) ? result.browsers : [];
      defaultBrowserId.value = result.default_id || "";
      defaultBrowserName.value = result.default_name || "";
      browsersLoaded.value = true;
    }
  } catch (error) {
    console.error("Failed to list installed browsers", error);
  } finally {
    browsersLoading.value = false;
  }
};

const linkBrowserOptions = computed(() =>
  buildLinkBrowserOptions(
    installedBrowsers.value,
    defaultBrowserName.value,
    linkBrowser.value,
    linkBrowserName.value,
    browsersLoaded.value,
  ),
);
const privateWindowState = computed(() =>
  privateWindowAvailability(
    linkBrowser.value,
    installedBrowsers.value,
    defaultBrowserId.value,
    defaultBrowserName.value,
    linkBrowserName.value,
  ),
);

const saveLinkBrowser = async (event: Event) => {
  const newId = (event.target as HTMLSelectElement).value;
  const chosen = linkBrowserOptions.value.find((opt) => opt.value === newId);
  const newName = chosen ? chosen.name : "";
  const prevId = linkBrowser.value;
  const prevName = linkBrowserName.value;
  const prevPrivate = linkPrivateWindow.value;
  const nextPrivateState = privateWindowAvailability(
    newId,
    installedBrowsers.value,
    defaultBrowserId.value,
    defaultBrowserName.value,
    newName,
  );
  const turnOffPrivate = prevPrivate && browsersLoaded.value && !nextPrivateState.available;

  linkBrowser.value = newId;
  linkBrowserName.value = newName;
  if (turnOffPrivate) linkPrivateWindow.value = false;

  const payload: SettingsPayload = {
    link_browser: newId,
    link_browser_name: newName,
    ...(turnOffPrivate ? { link_private_window: false } : {}),
  };
  if (!(await saveNow(linkBrowserStatus, payload, repeatChange(event, saveLinkBrowser)))) {
    linkBrowser.value = prevId;
    linkBrowserName.value = prevName;
    linkPrivateWindow.value = prevPrivate;
  }
};

const saveLinkPrivateWindow = async (event: Event) => {
  if (!browsersLoaded.value || !privateWindowState.value.available) return;
  const value = (event.target as HTMLInputElement).checked;
  const previous = linkPrivateWindow.value;
  linkPrivateWindow.value = value;
  if (!(await saveNow(linkPrivateStatus, { link_private_window: value }, repeatChange(event, saveLinkPrivateWindow)))) {
    linkPrivateWindow.value = previous;
  }
};
const webPlayerDevtools = ref(true);
const devtoolsStatus = useSaveStatus();
const saveWebPlayerDevtools = async (event: Event) => {
  const value = (event.target as HTMLInputElement).checked;
  const previous = webPlayerDevtools.value;
  webPlayerDevtools.value = value;
  if (!(await saveNow(devtoolsStatus, { web_player_devtools: value }, repeatChange(event, saveWebPlayerDevtools)))) webPlayerDevtools.value = previous;
};
const performanceToolStatus = { gamemode: useSaveStatus(), mangohud: useSaveStatus() };
const savePerformanceTool = async (tool: "gamemode" | "mangohud", event: Event) => {
  const value = (event.target as HTMLInputElement).checked;
  const state = tool === "gamemode" ? gamemodeEnabled : mangohudEnabled;
  const previous = state.value;
  state.value = value;
  if (!(await saveNow(performanceToolStatus[tool], { [`${tool}_enabled`]: value }, repeatChange(event, (e) => savePerformanceTool(tool, e))))) state.value = previous;
};
const openPrefixTool = async (tool: "winecfg" | "winetricks") => {
  try {
    const result = await api.openWinePrefixTool(tool, prefixPath.value, protonPath.value);
    if (!result.success) throw new Error(result.error || t("frame.unknown_error"));
    notify(tool === "winecfg" ? t("settings.page.opening_winecfg") : t("settings.page.opening_winetricks"), "success");
  } catch (error) { notifyError(errorReason(error), tool === "winecfg" ? t("settings.page.could_not_open_winecfg") : t("settings.page.could_not_open_winetricks")); }
};
// Save backups to keep per game: a preset, or "custom" with its own number.
const keepChoice = ref("all");
const savedKeep = ref<SaveBackupKeep>("all");
const keepCustom = ref("");
const keepInvalid = ref(false);
const keepInput = useTemplateRef<HTMLInputElement>("keepInput");
const keepCancel = useTemplateRef<HTMLButtonElement>("keepCancel");
const keepSelect = useTemplateRef<HTMLSelectElement>("keepSelect");
const savingKeep = ref(false);
const keepStatus = useSaveStatus();
// Previous versions to keep per game (device-local): a preset, or "custom" with its own number.
const PREV_VERSIONS_PRESETS = [1, 2, 3, 5, 10];
const prevKeepChoice = ref("1");
const savedPrevKeep = ref<SaveBackupKeep>(1);
const prevKeepCustom = ref("");
const prevKeepInvalid = ref(false);
const prevKeepInput = useTemplateRef<HTMLInputElement>("prevKeepInput");
const prevKeepCancel = useTemplateRef<HTMLButtonElement>("prevKeepCancel");
const prevKeepSelect = useTemplateRef<HTMLSelectElement>("prevKeepSelect");
const savingPrevKeep = ref(false);
const prevKeepStatus = useSaveStatus();
// Preselected old-version choice in Install update (device-local).
const updateOldVersion = ref<"remove" | "try" | "keep">("remove");
const savingUpdateOldVersion = ref(false);
const updateOldVersionStatus = useSaveStatus();
const savingLogging = ref(false);
const loggingStatus = useSaveStatus();
const protonDownload = ref<ProtonDownloadStatus | null>(null);
let protonDownloadPoller: Poller | null = null;
const installingDeps = ref(false);
const installError = ref("");
const downloadingProton = ref(false);
const protonError = ref("");
const protonNote = ref("");
const PROTON_CANCELLED = t("settings.page.cancelled_nothing_was_installed");
const installingRtps = ref(false);
const rtpError = ref("");
const ceInstalled = ref(false);
const cePath = ref("");
const installingCe = ref(false);
const ceError = ref("");
// The Wine prefix that the installers write to, from the backend.
const installPrefix = ref("");
const dllsInstalled = ref(false);
const rtpsInstalled = ref(false);
const depsProgress = ref<RuntimeInstallStatus>({
  running: false,
  done: 0,
  total: 0,
  current: "",
  error: "",
});
const rtpProgress = ref<RuntimeInstallStatus>({
  running: false,
  done: 0,
  total: 0,
  current: "",
  error: "",
});
// A cancelled install: the prefix can be partly changed, so the page says so and offers it again.
const depsNote = computed(() => cancelledInstallNote(depsProgress.value, installPrefix.value));
const rtpNote = computed(() => cancelledInstallNote(rtpProgress.value, installPrefix.value));
const depsAgain = computed(() => canInstallAgain(depsProgress.value, installPrefix.value));
const rtpAgain = computed(() => canInstallAgain(rtpProgress.value, installPrefix.value));
const settingsLoaded = ref(false);
const settingsLoading = ref(false);
const settingsLoadError = ref("");
// Groups that load their own values tell the page when they could not, so one
// Retry brings all of them back. It only loads what is missing: drafts stay.
const loadAttempt = ref(0);
const failedGroups = reactive(new Set<string>());
provide(settingsLoadSignal, {
  attempt: loadAttempt,
  report: (title, ok) => { if (ok) failedGroups.delete(title); else failedGroups.add(title); },
});
const RUNNING_GAMES_GROUP = t("settings.running_games.running_games");
const runningGamesFailed = computed(() => failedGroups.has(RUNNING_GAMES_GROUP));
const loadProblem = computed(() => settingsLoadError.value ||
  (failedGroups.size ? t("settings.page.some_not_loaded", { groups: [...failedGroups].join(t("common.list_separator")) }) : ""));
const retryButton = useTemplateRef<HTMLButtonElement>("retryButton");
// The line goes away when everything loaded: give the focus of its button to the search field.
watch(loadProblem, (problem) => {
  if (!problem && document.activeElement === retryButton.value) void nextTick(() => visibleSearch()?.focus({ preventScroll: true }));
});
const retryLoad = async () => {
  if (settingsLoading.value) return;
  loadAttempt.value++;
  if (settingsLoadError.value) await loadSettings();
  else if (runningGamesFailed.value) await loadRunningGames();
};
// The form as it was before the first settings read. Keeping it across failed
// attempts lets Retry preserve edits typed after that first attempt.
const settingsLoadBaseline = ref<ReturnType<typeof formValues> | null>(null);
const platformCapabilities = ref<PlatformCapabilities>({
  ...CONSERVATIVE_PLATFORM_CAPABILITIES,
});
const supportsLinuxRuntimes = computed(
  () => platformCapabilities.value.runtime_installers,
);
let pollTimer: ReturnType<typeof setTimeout> | null = null;
let statusRefreshTimer: ReturnType<typeof setTimeout> | null = null;
// Set when this page closes, so a late status read cannot arm a poll that
// onUnmounted has already run past.
let pageDisposed = false;
// True while this page's own downloadProton() call is pending; its finally
// block then owns resetting the button.
let protonRequestPending = false;

const defaultRpgmakerLinuxRunnerStatus: RpgmakerLinuxRunnerStatus = {
  available: false,
  path: "",
  source: "",
  configured_path: "",
  error: t("settings.page.rpgmaker_linux_runner"),
  mkxpz: { installed: false, path: "" },
  installable: {
    supported: false,
    can_install: false,
    missing_tools: [],
    reason: "",
  },
};
const rpgmakerLinuxRunnerStatus = ref<RpgmakerLinuxRunnerStatus>({
  ...defaultRpgmakerLinuxRunnerStatus,
});
const rpgmakerRunnerInstallStatus = ref<RpgmakerRunnerInstallStatus>({
  success: true,
  running: false,
  target: "",
  stage: "",
  done: 0,
  total: 0,
  error: "",
});
const rpgmakerRunnerUi = computed(() =>
  getRpgmakerRunnerUiState(
    rpgmakerLinuxRunnerStatus.value,
    rpgmakerRunnerInstallStatus.value,
  ),
);
let rpgmakerRunnerPollTimer: ReturnType<typeof setTimeout> | null = null;
const stopRpgmakerRunnerPolling = () => {
  if (rpgmakerRunnerPollTimer) {
    clearTimeout(rpgmakerRunnerPollTimer);
    rpgmakerRunnerPollTimer = null;
  }
};
const refreshRpgmakerRunnerStatus = async () => {
  try {
    const data = await api.getSettings();
    if (!pageDisposed && data?.rpgmaker_linux_runner_status) {
      rpgmakerLinuxRunnerStatus.value = data.rpgmaker_linux_runner_status;
    }
  } catch (e) {
    console.error("Failed to refresh RPG Maker Linux runner status", e);
  }
};
const pollRpgmakerRunnerInstallStatus = async (wasRunning = false) => {
  if (pageDisposed) return;
  try {
    const status = await api.getRpgmakerRunnerInstallStatus();
    if (pageDisposed) return;
    if (status && status.success !== false) {
      rpgmakerRunnerInstallStatus.value = status;
      if (status.running) {
        stopRpgmakerRunnerPolling();
        rpgmakerRunnerPollTimer = setTimeout(() => {
          rpgmakerRunnerPollTimer = null;
          void pollRpgmakerRunnerInstallStatus(true);
        }, 1000);
        return;
      }
      if (wasRunning) {
        await refreshRpgmakerRunnerStatus();
      }
    }
  } catch (e) {
    if (!pageDisposed) {
      rpgmakerRunnerInstallStatus.value = {
        ...rpgmakerRunnerInstallStatus.value,
        running: false,
        stage: "",
        error: e instanceof Error ? e.message : String(e),
      };
    }
  }
};
const startRpgmakerRunnerInstall = async (target: "runner" | "mkxpz") => {
  if (rpgmakerRunnerInstallStatus.value.running) return;
  const initialStage =
    target === "runner"
      ? t("settings.page.starting_rpgmaker_linux_runner")
      : t("settings.page.starting_mkxp_z_installation");
  rpgmakerRunnerInstallStatus.value = {
    success: true,
    running: true,
    target,
    stage: initialStage,
    done: 0,
    total: 0,
    error: "",
  };
  try {
    const res =
      target === "runner"
        ? await api.installRpgmakerLinuxRunner()
        : await api.installRpgmakerMkxpz();
    if (!res || !res.success) {
      rpgmakerRunnerInstallStatus.value = {
        success: true,
        running: false,
        target,
        stage: "",
        done: 0,
        total: 0,
        error: res?.error || t("settings.page.installation_failed"),
      };
      return;
    }
    await pollRpgmakerRunnerInstallStatus(true);
  } catch (e) {
    rpgmakerRunnerInstallStatus.value = {
      success: true,
      running: false,
      target,
      stage: "",
      done: 0,
      total: 0,
      error: e instanceof Error ? e.message : String(e),
    };
  }
};
const rpgmakerLinuxRunnerAvailable = computed(
  () => rpgmakerLinuxRunnerStatus.value.available,
);
// Not installed and no path typed: the runner is optional, so no warning colour.
const rpgmakerRunnerOptional = computed(() => !rpgmakerLinuxRunnerStatus.value.available
  && !rpgmakerLinuxRunnerStatus.value.configured_path && !rpgmakerLinuxRunnerPath.value.trim());
const rpgmakerLinuxRunnerStatusText = computed(() => {
  if (rpgmakerLinuxRunnerStatus.value.available) {
    const detected = t("settings.page.detected", { path: rpgmakerLinuxRunnerStatus.value.path });
    // A stale saved path falls back to discovery and reports why.
    return rpgmakerLinuxRunnerStatus.value.error
      ? `${detected}. ${rpgmakerLinuxRunnerStatus.value.error}`
      : detected;
  }
  return rpgmakerLinuxRunnerStatus.value.error || t("settings.page.not_detected");
});

// The setup summary at the top of Running games (Linux only). It reads the
// statuses this page and its groups already load; see utils/settingsReadiness.
const umuReadiness = ref<UmuReadiness | null>(null);
const umuSettings = useTemplateRef<{ refresh: () => Promise<void> }>("umuSettings");
const sandboxStatus = ref<SandboxStatus | null>(null);
const sandboxLoaded = ref(false);
const onSandboxStatus = (status: SandboxStatus | null) => { sandboxStatus.value = status; sandboxLoaded.value = true; };
// Whether the saved runner path exists. Named runners (Wine, GE-Proton, UMU-Proton) need no check.
const runnerPathOk = ref<boolean | null>(null);
let runnerPathRequest = 0;
const checkSavedRunnerPath = async (path: string) => {
  const request = ++runnerPathRequest;
  runnerPathOk.value = null;
  if (!isRunnerPath(path)) return;
  try {
    const result = await api.checkPath(path.trim(), "runner");
    if (request === runnerPathRequest) runnerPathOk.value = !!result?.ok;
  } catch {
    // Unknown: the summary keeps saying "checking", and the field shows its own status.
  }
};
// Launch commands from a backup wait for review: no game starts, on any system.
const launchBlocked = ref(false);
const windowsSetup = computed(() => windowsReadiness({
  runner: savedValues.value.protonPath,
  runners: runnersLoaded.value ? availableRunners.value : null,
  runnerPathOk: runnerPathOk.value,
  umu: umuReadiness.value,
}));
const performanceOptions = computed<OptionalTool[]>(() => [
  { name: "GameMode", installed: performanceToolsLoaded.value ? performanceTools.value.gamemode : null },
  { name: "MangoHud", installed: performanceToolsLoaded.value ? performanceTools.value.mangohud : null },
  { name: "Gamescope", installed: gamescope.status.value ? gamescope.status.value.installed : null },
]);
// The groups of the page's own form name no value before the settings are read, or when that read failed.
const formSummary = computed(() => loadingSummary(settingsLoaded.value && !settingsLoadError.value, !!settingsLoadError.value)?.text);
const performanceSummary = computed(() => {
  if (formSummary.value) return formSummary.value;
  const tools = performanceOptions.value;
  if (tools.some(tool => tool.installed === null)) return runningGamesFailed.value || gamescope.checkFailed.value ? t("settings.page.could_not_load") : t("settings.page.checking");
  const enabled = [gamemodeEnabled.value, mangohudEnabled.value, gamescope.values.gamescope_enabled];
  const active = tools.filter((tool, i) => tool.installed && enabled[i]);
  if (active.length) return t("settings.page.tools_on", { tools: active.map(tool => tool.name).join(t("common.list_separator")) });
  return tools.some(tool => tool.installed) ? t("settings.page.all_off") : t("settings.page.no_tools_installed");
});
const runnerSummary = computed(() => {
  if (formSummary.value) return formSummary.value;
  if (windowsSetup.value.action?.target === "wine-proton") return t("settings.page.runner_path_not_found");
  if (windowsSetup.value.usesProton === null) return runningGamesFailed.value ? t("settings.page.could_not_load") : t("settings.page.checking");
  const runner = savedValues.value.protonPath || (windowsSetup.value.usesProton ? "UMU-Proton" : "wine");
  return runnerLabel(runner, availableRunners.value);
});
const engineSummary = computed(() => {
  if (formSummary.value) return formSummary.value;
  const mod = savedValues.value.urmPath ? t("settings.page.urm_file_set") : t("settings.page.no_urm_file");
  if (!platformCapabilities.value.rpgmaker_linux) return mod;
  if (rpgmakerRunnerUi.value.installing) return t("settings.page.installing");
  return (rpgmakerLinuxRunnerStatus.value.available ? t("settings.page.rpgmaker_runner_ready") : t("settings.page.no_rpgmaker_runner")) + " · " + mod;
});
const optionalTools = computed(() => {
  const tools = [...performanceOptions.value];
  if (platformCapabilities.value.rpgmaker_linux) {
    const known = settingsLoaded.value && !settingsLoadError.value;
    tools.push(
      { name: t("settings.page.rpgmaker_runner"), installed: known ? rpgmakerLinuxRunnerStatus.value.available : null },
      { name: "mkxp-z", installed: known ? rpgmakerRunnerUi.value.mkxpzInstalled : null },
    );
  }
  if (platformCapabilities.value.sandbox) tools.push({ name: t("settings.page.sandbox_tool"), installed: sandboxLoaded.value ? sandboxStatus.value?.status === "ready" : null });
  return optionalToolsSummary(tools);
});
// Jump to the group that does the next step, and focus its main button or field.
const goToSetup = async (target: ReadinessTarget) => {
  expandTarget(document.getElementById(target));
  await revealSettings();
  scrollToSection("running-games", false, target);
  const control = target === "wine-proton"
    ? document.getElementById("settings-proton-path") ?? document.getElementById("settings-proton-runner")
    : document.querySelector<HTMLElement>(`#${target} [data-readiness-target]`);
  control?.focus({ preventScroll: true });
};

const resetKeep = () => {
  const keep = savedKeep.value;
  const custom = typeof keep === "number" && !KEEP_PRESETS.includes(keep);
  keepChoice.value = custom ? "custom" : String(keep);
  keepCustom.value = custom ? String(keep) : "";
  keepInvalid.value = false;
};

const cancelKeep = () => {
  resetKeep();
  keepStatus.clear();
  keepSelect.value?.focus();
};

const persistKeep = async (value: SaveBackupKeep) => {
  if (savingKeep.value) return;
  if (value !== savedKeep.value) {
    savingKeep.value = true;
    const saved = await saveNow(keepStatus, { save_backup_keep: value }, () => {
      if (keepChoice.value !== "custom") keepChoice.value = String(value);
      return persistKeep(value);
    });
    savingKeep.value = false;
    if (saved) {
      savedKeep.value = value;
      persistedGeneration++;
    } else if (keepChoice.value === "custom") return; // Leave the failed draft available for retry.
  }
  resetKeep();
};

const onKeepChoice = (event: Event) => {
  keepStatus.clear();
  keepInvalid.value = false;
  keepChoice.value = (event.target as HTMLSelectElement).value;
  if (keepChoice.value === "custom") {
    keepCustom.value = "";
    void nextTick(() => keepInput.value?.focus());
    return;
  }
  void persistKeep(keepChoice.value === "all" ? "all" : Number(keepChoice.value));
};

const onKeepCustom = (event: Event) => {
  if (event instanceof FocusEvent && keepCancel.value && event.relatedTarget === keepCancel.value) return;
  if (savingKeep.value || keepChoice.value !== "custom") return;
  const value = parseBackupLimit(keepCustom.value);
  keepInvalid.value = value === null;
  if (value !== null) void persistKeep(value);
};

const resetPrevKeep = () => {
  const keep = savedPrevKeep.value;
  const custom = typeof keep === "number" && !PREV_VERSIONS_PRESETS.includes(keep);
  prevKeepChoice.value = custom ? "custom" : String(keep);
  prevKeepCustom.value = custom ? String(keep) : "";
  prevKeepInvalid.value = false;
};

const cancelPrevKeep = () => {
  resetPrevKeep();
  prevKeepStatus.clear();
  prevKeepSelect.value?.focus();
};

const persistPrevKeep = async (value: SaveBackupKeep) => {
  if (savingPrevKeep.value) return;
  if (value !== savedPrevKeep.value) {
    savingPrevKeep.value = true;
    const saved = await saveNow(prevKeepStatus, { previous_versions_keep: value }, () => {
      if (prevKeepChoice.value !== "custom") prevKeepChoice.value = String(value);
      return persistPrevKeep(value);
    });
    savingPrevKeep.value = false;
    if (saved) {
      savedPrevKeep.value = value;
      persistedGeneration++;
    } else if (prevKeepChoice.value === "custom") return;
  }
  resetPrevKeep();
};

const onPrevKeepChoice = (event: Event) => {
  prevKeepStatus.clear();
  prevKeepInvalid.value = false;
  prevKeepChoice.value = (event.target as HTMLSelectElement).value;
  if (prevKeepChoice.value === "custom") {
    prevKeepCustom.value = "";
    void nextTick(() => prevKeepInput.value?.focus());
    return;
  }
  void persistPrevKeep(prevKeepChoice.value === "all" ? "all" : Number(prevKeepChoice.value));
};

const onPrevKeepCustom = (event: Event) => {
  if (event instanceof FocusEvent && prevKeepCancel.value && event.relatedTarget === prevKeepCancel.value) return;
  if (savingPrevKeep.value || prevKeepChoice.value !== "custom") return;
  const value = parseBackupLimit(prevKeepCustom.value);
  prevKeepInvalid.value = value === null;
  if (value !== null) void persistPrevKeep(value);
};

const persistUpdateOldVersion = async (raw: "remove" | "try" | "keep", previous: "remove" | "try" | "keep") => {
  if (savingUpdateOldVersion.value) return;
  updateOldVersion.value = raw;
  savingUpdateOldVersion.value = true;
  const saved = await saveNow(updateOldVersionStatus, { update_old_version: raw }, () =>
    persistUpdateOldVersion(raw, previous),
  );
  savingUpdateOldVersion.value = false;
  if (saved) {
    persistedGeneration++;
  } else {
    updateOldVersion.value = previous;
  }
};

const onUpdateOldVersionChange = (event: Event) => {
  if (savingUpdateOldVersion.value) return;
  const raw = (event.target as HTMLSelectElement).value;
  if (raw !== "remove" && raw !== "try" && raw !== "keep") return;
  void persistUpdateOldVersion(raw, updateOldVersion.value);
};

const applySettings = (data: SettingsResponse) => {
  siteProviders.value = [...(data.providers || [])];
  if (!siteSaving.value) {
    sitesOff.value = [...(data.sources_off || [])];
  }
  if (!overrideToggleSaving.value) {
    sourcesOverrideEnabled.value = data.sources_override_enabled === true;
  }
  if (!overrideSiteSaving.value) {
    sourcesOffOverride.value = [...(data.sources_off_override || [])];
  }
  if (!localOnlySaving.value) {
    localOnly.value = data.local_only === true;
  }
  syncUiNetworkPolicy();
  for (const { key } of lcSettings) if (!lcSaving[key]) lcValues[key] = !!data[key];
  if (!sourceTagsSaving.value) sourceTagsEnabled.value = data.source_tags_enabled !== false;
  if (!statsBusy.value) setStatsEnabled(data.stats_enabled !== false);
  for (const key of artworkKeys) if (!artworkSaving[key]) artworkValues[key] = data[key] !== false;
  if (!lcPlusSaving.value) applyLcPlus(data);
  customStatuses.value = [...(data.custom_play_statuses || [])];
  collectionList.value = [...(data.collections || [])];
  smartCollectionList.value = [...(data.library_filter_presets || [])];
  listChanges++;
  if (newGameCollectionStatus.state.value !== "saving") newGameCollection.value = data.new_game_collection || "";
  urmPath.value = data.urm_rpa_path || "";
  protonPath.value = data.proton_path || "";
  prefixPath.value = data.wine_prefix_path || "";
  libraryFolder.value = data.library_folder || "";
  libraryFolders.value = [...(data.library_folders || (libraryFolder.value ? [libraryFolder.value] : []))];
  void refreshFolderStatus();
  libraryFolderPattern.value = data.library_folder_pattern || DEFAULT_FOLDER_PATTERN;
  downloadsFolder.value = data.downloads_folder || "";
  inAppDownloadFolder.value = data.in_app_download_folder || "";
  downloadDetectionEnabled.value = data.download_detection_enabled !== false;
  storageRecountAfterChanges.value = data.storage_recount_after_changes === true;
  downloadLimitKib.value = data.download_limit_kib ?? 0;
  downloadMaxActive.value = data.download_max_active ?? 2;
  downloadPauseWhilePlaying.value = data.download_pause_while_playing !== false;
  downloadPauseOnBattery.value = data.download_pause_on_battery === true;
  rpgmakerLinuxRunnerPath.value = data.rpgmaker_linux_runner_path || "";
  rpgmakerLinuxRunnerStatus.value =
    data.rpgmaker_linux_runner_status || defaultRpgmakerLinuxRunnerStatus;
  enableLogging.value = !!data.enable_logging;
  gamemodeEnabled.value = !!data.gamemode_enabled;
  mangohudEnabled.value = !!data.mangohud_enabled;
  gamescope.apply(data);
  if (gameDisplayServerStatus.state.value !== "saving") gameDisplayServer.value = normalizeDisplayServer(data.game_display_server);
  htmlBuiltinPlayer.value = data.html_builtin_player !== false;
  webPlayerDevtools.value = data.web_player_devtools !== false;
  if (backupOnSwitchStatus.state.value !== "saving") {
    backupSavesOnVersionSwitch.value = data.backup_saves_on_version_switch !== false;
  }
  if (graphicsRenderingStatus.state.value !== "saving") graphicsRendering.value = normalizeGraphicsRendering(data.graphics_rendering);
  graphicsFallback.value = normalizeGraphicsFallback(data.graphics_fallback);
  if (closeBehaviorStatus.state.value !== "saving") closeBehavior.value = normalizeCloseBehavior(data.close_behavior);
  trayAvailable.value = data.tray_available !== false;
  if (downloadNotificationsStatus.state.value !== "saving") downloadNotifications.value = data.download_notifications !== false;
  if (keepAwakeStatus.state.value !== "saving") keepAwakeDownloads.value = data.keep_awake_downloads === true;
  if (linkBrowserStatus.state.value !== "saving") {
    linkBrowser.value = data.link_browser || "";
    linkBrowserName.value = data.link_browser_name || "";
  }
  if (linkPrivateStatus.state.value !== "saving") {
    linkPrivateWindow.value = data.link_private_window === true;
  }
  // Another field's autosave can reload settings while a custom limit is being edited.
  if (!savingKeep.value) {
    const editing = keepChoice.value === "custom" &&
      (savedKeep.value === "all" || keepCustom.value !== String(savedKeep.value) || keepInput.value === document.activeElement);
    savedKeep.value = data.save_backup_keep ?? "all";
    if (!editing) resetKeep();
  }
  if (!savingPrevKeep.value) {
    const editing = prevKeepChoice.value === "custom" &&
      (savedPrevKeep.value === "all" || prevKeepCustom.value !== String(savedPrevKeep.value) || prevKeepInput.value === document.activeElement);
    savedPrevKeep.value = data.previous_versions_keep ?? 1;
    if (!editing) resetPrevKeep();
  }
  if (!savingUpdateOldVersion.value) {
    const val = data.update_old_version;
    updateOldVersion.value = val === "try" || val === "keep" ? val : "remove";
  }
  savedValues.value = formValues();
};

// Values which need protection while settings are reloaded.
const formValues = () => ({
  protonPath: protonPath.value,
  prefixPath: prefixPath.value,
  rpgmakerLinuxRunnerPath: rpgmakerLinuxRunnerPath.value,
  customStatuses: [...customStatuses.value],
  urmPath: urmPath.value,
  libraryFolder: libraryFolder.value,
  libraryFolders: [...libraryFolders.value],
  libraryFolderPattern: libraryFolderPattern.value,
  downloadsFolder: downloadsFolder.value,
  inAppDownloadFolder: inAppDownloadFolder.value,
  downloadDetectionEnabled: downloadDetectionEnabled.value,
  storageRecountAfterChanges: storageRecountAfterChanges.value,
  downloadLimitKib: downloadLimitKib.value,
  downloadMaxActive: downloadMaxActive.value,
  downloadPauseWhilePlaying: downloadPauseWhilePlaying.value,
  downloadPauseOnBattery: downloadPauseOnBattery.value,
});
const savedValues = ref(formValues());
// Must come after `savedValues`: watch() reads its source once during setup.
watch(() => [settingsLoaded.value, savedValues.value.protonPath] as const, ([loaded, path]) => {
  if (loaded && supportsLinuxRuntimes.value) void checkSavedRunnerPath(path);
});

const applyFormValues = (values: ReturnType<typeof formValues>) => {
  protonPath.value = values.protonPath;
  prefixPath.value = values.prefixPath;
  rpgmakerLinuxRunnerPath.value = values.rpgmakerLinuxRunnerPath;
  customStatuses.value = [...values.customStatuses];
  urmPath.value = values.urmPath;
  libraryFolder.value = values.libraryFolder;
  libraryFolders.value = [...values.libraryFolders];
  libraryFolderPattern.value = values.libraryFolderPattern;
  downloadsFolder.value = values.downloadsFolder;
  inAppDownloadFolder.value = values.inAppDownloadFolder;
  downloadDetectionEnabled.value = values.downloadDetectionEnabled;
  storageRecountAfterChanges.value = values.storageRecountAfterChanges;
  downloadLimitKib.value = values.downloadLimitKib;
  downloadMaxActive.value = values.downloadMaxActive;
  downloadPauseWhilePlaying.value = values.downloadPauseWhilePlaying;
  downloadPauseOnBattery.value = values.downloadPauseOnBattery;
};

// The stored statuses that the list on this page was made from. A save sends them
// too, so a status that a sync brought meanwhile is not removed with its games.
let knownStatuses: string[] = [];
const statusesUnchanged = () => JSON.stringify(customStatuses.value) === JSON.stringify(savedValues.value.customStatuses);
const noteKnownStatuses = () => { if (statusesUnchanged()) knownStatuses = [...customStatuses.value]; };

// Coalesce overlapping reads while preserving focused and subsequently edited fields.
let persistedRead: Promise<SettingsResponse | null> | null = null;
let persistedGeneration = 0;
const reloadPersisted = async (submitted: ReturnType<typeof formValues>) => {
  if (!persistedRead) {
    persistedRead = (async () => {
      let data: SettingsResponse | null;
      let generation: number;
      do {
        generation = persistedGeneration;
        data = await api.getSettings();
      } while (generation !== persistedGeneration);
      return data;
    })().finally(() => { persistedRead = null; });
  }
  const data = await persistedRead;
  if (!data) throw new Error(t("settings.page.not_reloaded"));
  const current = formValues();
  const focused = (document.activeElement as HTMLElement | null)?.dataset.settingsField as keyof typeof current | undefined;
  applySettings(data);
  applyFormValues(mergeSettingsFields(formValues(), current, submitted, focused));
  noteKnownStatuses();
  return data;
};


const themeOptions: { value: ThemePreference; label: string }[] = [
  { value: "system", label: t("settings.page.system") },
  { value: "light", label: t("settings.page.light") },
  { value: "dark", label: t("settings.page.dark") },
];

// Swatch colors mirror the preset values in style.css for each theme.
const accentOptions: { value: AccentPreset; label: string; dark: string; light: string }[] = [
  { value: "pink", label: t("settings.page.pink"), dark: "#ff4f93", light: "#c01a5e" },
  { value: "magenta", label: t("settings.page.magenta"), dark: "#d152d1", light: "#b93ab9" },
  { value: "violet", label: t("settings.page.violet"), dark: "#a78bfa", light: "#7c3aed" },
  { value: "blue", label: t("settings.page.blue"), dark: "#60a5fa", light: "#2563eb" },
  { value: "cyan", label: t("settings.page.cyan"), dark: "#22d3ee", light: "#0e7490" },
  { value: "rose", label: t("settings.page.rose"), dark: "#fb7185", light: "#e11d48" },
  { value: "orange", label: t("settings.page.orange"), dark: "#fb923c", light: "#c2410c" },
];

// Keyboard arrows select immediately. Controller movement still navigates
// the buttons spatially and A applies the focused preset.
const onAccentKey = (event: KeyboardEvent, index: number) => {
  const moves: Record<string, number> = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 };
  const step = moves[event.key];
  if (!step || event.altKey || event.ctrlKey || event.metaKey) return;
  event.preventDefault();
  const radios = (event.currentTarget as HTMLElement).parentElement?.querySelectorAll<HTMLButtonElement>('[role="radio"]');
  if (!radios?.length) return;
  const next = radios[(index + step + radios.length) % radios.length];
  next?.focus();
  next?.click();
};

const isCustomAccent = computed(() => accentPreference.value.startsWith("#"));
// Keeps the picker's last color while a preset is selected.
const customAccentColor = ref("#ff4f93");
watch(
  accentPreference,
  (value) => {
    if (value.startsWith("#")) customAccentColor.value = value;
  },
  { immediate: true },
);

const onAccentColorInput = (event: Event, save: boolean): void => {
  const value = (event.target as HTMLInputElement).value as AccentPreference;
  if (save) setAccentPreference(value);
  else previewAccentPreference(value);
};

// i18n-ignore: paths and an option as they are typed
const EXAMPLES = { downloads: "~/Downloads", urm: "/path/to/0x52_URM.rpa", gamescope: "--hdr-enabled" } as const;

const shortcuts = [
  { keys: ["/", "Ctrl+F"], action: t("settings.page.search_the_library_discover") },
  { keys: ["Ctrl+N"], action: t("settings.page.add_a_game") },
  { keys: [t("settings.page.enter")], action: t("settings.page.open_the_focused_game") },
  { keys: ["Shift+F10"], action: t("settings.page.game_actions_menu") },
  { keys: [t("settings.page.esc")], action: t("settings.page.close_a_window_or_menu") },
];

const toggleLogging = async () => {
  if (savingLogging.value) return;
  const enabled = !enableLogging.value;
  enableLogging.value = enabled;
  savingLogging.value = true;
  if (!(await saveNow(loggingStatus, { enable_logging: enabled }, toggleLogging))) enableLogging.value = !enabled;
  savingLogging.value = false;
};

// The tools and jobs of Running games. A failure here leaves the loaded form valid.
const loadRunningGames = async (protonStatus?: ProtonDownloadStatus | null) => {
  try {
    let toolsProblem: unknown = null;
    if (supportsLinuxRuntimes.value) {
      // The other tools still load; the problem goes to the Retry line at the end.
      try {
        await loadPerformanceTools();
        performanceToolsLoaded.value = true;
      } catch (error) { toolsProblem = error; }
      void gamescope.loadStatus();
      await loadRunners();
      const ceCheck = await api.isCheatEngineInstalled();
      ceInstalled.value = !!ceCheck?.installed;
      cePath.value = ceCheck?.path || "";

      await pollInstallStatus();
      // An install started before leaving this page is still running; keep tracking it.
      // If this page closed while that read was in flight, do not arm a timer
      // that onUnmounted has already run past.
      if (!pageDisposed && (installingDeps.value || installingRtps.value)) startPolling();

      // The same applies to a GE-Proton download: it keeps running in the
      // backend after this page is closed, so re-attach to its progress
      // instead of offering a button the backend would refuse. Leaving again
      // before this read lands must not arm a timer nobody will clear.
      const download = protonStatus ?? await api.getProtonDownloadStatus();
      if (download?.running && !pageDisposed) {
        downloadingProton.value = true;
        protonDownload.value = download;
        startProtonDownloadPolling();
      }
    }
    if (platformCapabilities.value.rpgmaker_linux && !pageDisposed) {
      await pollRpgmakerRunnerInstallStatus(false);
    }
    if (toolsProblem) throw toolsProblem;
    failedGroups.delete(RUNNING_GAMES_GROUP);
  } catch (e) {
    console.error("Failed to load the running games tools", e);
    failedGroups.add(RUNNING_GAMES_GROUP);
  }
};

const loadSettings = async () => {
  if (settingsLoading.value) return;
  settingsLoading.value = true;
  // Values typed before the settings read lands must survive it, like edits
  // typed during a save. Keep them and mark them unsaved instead of replacing
  // them with the persisted values. A failed attempt keeps the original
  // baseline so Retry can still tell those edits apart from the defaults.
  const beforeLoad = settingsLoadBaseline.value ?? formValues();
  if (!settingsLoadBaseline.value) settingsLoadBaseline.value = beforeLoad;
  try {
    platformCapabilities.value = await loadPlatformCapabilities();
    // Read the GE-Proton status before the settings snapshot: a download that
    // finishes in between then shows up in the snapshot (or in the poll's own
    // settings read), so a stale proton_path is never loaded and saved back.
    const protonStatus = supportsLinuxRuntimes.value
      ? await api.getProtonDownloadStatus()
      : null;
    const data = await api.getSettings();
    if (!data) throw new Error(t("settings.page.empty_answer"));
    const current = formValues();
    applySettings(data);
    resetAutosaveBaselines();
    applyFormValues(mergeSettingsFields(formValues(), current, beforeLoad));
    noteKnownStatuses();
    settingsLoadBaseline.value = null;
    settingsLoadError.value = "";
    await loadRunningGames(protonStatus);
  } catch (e) {
    console.error("Failed to load settings", e);
    // Saving the default/empty form would be dangerous.
    settingsLoadError.value =
      t("settings.page.not_loaded", { reason: e instanceof Error ? e.message : String(e) });
  } finally {
    settingsLoaded.value = true;
    settingsLoading.value = false;
  }
};

const pollInstallStatus = async () => {
  if (!supportsLinuxRuntimes.value || pageDisposed) return;
  try {
    const s = await api.getInstallStatus(prefixPath.value, protonPath.value);
    if (s) {
      dllsInstalled.value = !!s.dlls_installed;
      rtpsInstalled.value = !!s.rtps_installed;
      installPrefix.value = s.prefix || "";
      if (s.deps) {
        depsProgress.value = s.deps;
        installingDeps.value = !!s.deps.running;
        installError.value = s.deps.error || "";
      }
      if (s.rtps) {
        rtpProgress.value = s.rtps;
        installingRtps.value = !!s.rtps.running;
        rtpError.value = s.rtps.error || "";
      }
    }
  } catch (e) {}
};

const runnerSetting = useTemplateRef<InstanceType<typeof RunnerSetting>>("runnerSetting");
const chooseRunner = (runner: string) => {
  protonPath.value = runner;
  void protonSave.commit();
};
const loadRunners = async () => {
  availableRunners.value = (await api.getAvailableRunners()).runners || [];
  runnersLoaded.value = true;
};

const browsePrefix = async () => {
  try {
    const p = await api.browseDirectory(prefixPath.value || "");
    if (p) {
      prefixPath.value = p;
      void prefixSave.commit();
    }
  } catch (e) {
    console.error("Browse prefix error", e);
    notifyError(t("settings.page.error_browsing_directory", { reason: String(e) }));
  }
};

const browseLibraryFolder = async () => {
  try {
    const p = await api.browseDirectory(libraryFolder.value || "");
    if (p) {
      if (libraryFolders.value.includes(p)) {
        notifyError(t("settings.page.that_folder_is_already"));
        return;
      }
      libraryFolders.value = [...libraryFolders.value, p];
      if (!libraryFolder.value) libraryFolder.value = p;
      void foldersSave.commit();
    }
  } catch (e) {
    console.error("Browse library folder error", e);
    notifyError(t("settings.page.error_browsing_directory", { reason: String(e) }));
  }
};

const browseDownloadsFolder = async () => {
  try {
    const p = await api.browseDirectory(downloadsFolder.value || "");
    if (p) {
      downloadsFolder.value = p;
      void downloadsSave.commit();
    }
  } catch (e) {
    console.error("Browse downloads folder error", e);
    notifyError(t("settings.page.error_browsing_directory", { reason: String(e) }));
  }
};

const browseInAppDownloadFolder = async () => {
  try {
    const p = await api.browseDirectory(inAppDownloadFolder.value || "");
    if (p) {
      inAppDownloadFolder.value = p;
      void inAppDownloadsSave.commit();
    }
  } catch (e) {
    console.error("Browse in-app download folder error", e);
    notifyError(t("settings.page.error_browsing_directory", { reason: String(e) }));
  }
};

// Live example for the folder pattern, using a sample game.
const patternExample = computed(() => folderPatternExample(libraryFolderPattern.value || "", libraryFolder.value));
const browseRpgmakerLinuxRunner = async () => {
  try {
    const p = await api.browseRunnerFile(rpgmakerLinuxRunnerPath.value || "");
    if (p) {
      rpgmakerLinuxRunnerPath.value = p;
      void runnerSave.commit();
    }
  } catch (e) {
    console.error("Browse RPG Maker Linux runner error", e);
    notifyError(t("settings.page.error_browsing_file", { reason: String(e) }));
  }
};

const openExternalPage = async (url: string) => {
  try {
    const result = await api.openInBrowser(url);
    if (result && result.success === false) {
      notifyError(result.error || t("settings.page.could_not_open_link"));
    }
  } catch (error) {
    notifyError(error instanceof Error ? error.message : t("settings.page.could_not_open_link"));
  }
};
const openRpgmakerLinuxRepo = () => openExternalPage(RPGMAKER_LINUX_REPO_URL);
const openUrmPage = () => openExternalPage(URM_PAGE_URL);

const stopProtonDownloadPolling = () => {
  protonDownloadPoller?.stop();
  protonDownloadPoller = null;
};

const pollProtonDownload = async () => {
  if (!downloadingProton.value) return;
  try {
    const status = await api.getProtonDownloadStatus();
    if (!downloadingProton.value) return;
    if (status?.running) {
      protonDownload.value = status;
      return;
    }
    // The download finished (or failed) while this page was open: drop the
    // progress UI and show the runner that the backend just saved, also when the
    // user chose another one meanwhile. Only an edit that is not saved stays
    // (downloadProton reports success and failure itself).
    downloadingProton.value = false;
    protonDownload.value = null;
    stopProtonDownloadPolling();
    if (status?.cancelled) {
      protonNote.value = PROTON_CANCELLED;
      void focusIfLost(() => protonButton.value);
      return;
    }
    const settings = await api.getSettings();
    if (settings?.proton_path && settings.proton_path !== savedValues.value.protonPath) {
      await loadRunners().catch((e: unknown) => console.error("Could not list the runners", e));
      if (protonPath.value === savedValues.value.protonPath) protonPath.value = settings.proton_path;
      savedValues.value = { ...savedValues.value, protonPath: settings.proton_path };
      protonSave.resetSaved(settings.proton_path);
    }
  } catch (e) {
    // Without a readable status the loop cannot see the download end, so stop
    // it and free the button instead of polling (and spinning) forever.
    console.error("Failed to read GE-Proton download status", e);
    stopProtonDownloadPolling();
    // A pending downloadProton() call still tracks the download and resets
    // the button when it returns; only a re-attached view has nothing left.
    if (!protonRequestPending) {
      downloadingProton.value = false;
      protonDownload.value = null;
    }
    protonError.value = t("settings.page.could_not_read_the_ge_proton", { reason: String(e) });
  }
};

const startProtonDownloadPolling = () => {
  if (protonDownloadPoller) return;
  // Reads status only: slows while the window is inactive (utils/polling.ts).
  protonDownloadPoller = startPoller(pollProtonDownload, () => 500);
};

const coverCache = ref({ count: 0, bytes: 0 });
const coverCacheBusy = ref(false);
const coverCacheError = ref("");
const loadCoverCache = async () => {
  try {
    const result = await api.getCoverCacheStatus();
    if (!result.success) throw new Error(result.error || t("settings.page.could_not_read_cover_cache"));
    coverCache.value = { count: result.count || 0, bytes: result.bytes || 0 };
  } catch (error) { coverCacheError.value = String(error); }
};
const deleteCachedCovers = async () => {
  if (!(await confirmAction({ title: t("settings.page.delete_cached_covers.title"), message: t("settings.page.delete_cached_covers.message"), confirmLabel: t("common.button.delete"), danger: true }))) return;
  coverCacheBusy.value = true;
  coverCacheError.value = "";
  try {
    const result = await api.purgeCoverCache();
    if (!result.success) throw new Error(result.error || t("settings.page.could_not_delete_the_cached"));
    await loadCoverCache();
  } catch (error) { coverCacheError.value = String(error); }
  finally { coverCacheBusy.value = false; }
};
onMounted(() => { void loadCoverCache(); });

const downloadProton = async () => {
  downloadingProton.value = true;
  protonError.value = "";
  protonNote.value = "";
  // Cancel works from the first status on: before that the backend may not know the download yet.
  protonDownload.value = { running: true, stage: t("settings.page.starting"), done: 0, total: 0, cancellable: false };
  protonRequestPending = true;
  startProtonDownloadPolling();
  try {
    const result = await api.downloadProtonGe();
    if (result && result.success && result.path) {
      // The backend already saved proton_path; other unsaved edits stay unsaved.
      // List the new build first, so the select shows it by name.
      await loadRunners().catch((e: unknown) => console.error("Could not list the runners", e));
      protonPath.value = result.path;
      savedValues.value = { ...savedValues.value, protonPath: result.path };
      protonSave.resetSaved(result.path);
      protonError.value = "";
      notify(t("settings.page.is_installed_and_is_now", { runner: runnerLabel(result.path, availableRunners.value) }), "success");
      void umuSettings.value?.refresh();
    } else if (result?.cancelled) {
      protonNote.value = PROTON_CANCELLED;
    } else {
      protonError.value = result?.error || t("settings.page.failed_to_download_proton");
    }
  } catch (e) {
    protonError.value = String(e);
  } finally {
    protonRequestPending = false;
    downloadingProton.value = false;
    protonDownload.value = null;
    stopProtonDownloadPolling();
    void focusIfLost(() => protonButton.value);
  }
};
const protonButton = useTemplateRef<HTMLButtonElement>("protonButton");
const canCancelProton = computed(() => !!protonDownload.value && protonDownload.value.cancellable !== false && !protonDownload.value.cancelling);
const cancelProton = async () => {
  if (!protonDownload.value || !canCancelProton.value) return;
  protonDownload.value = { ...protonDownload.value, cancelling: true };
  try {
    const result = await api.cancelProtonDownload();
    // The download can end just before the click; the next status then says how.
    if (!result.success && !result.error_code) throw new Error(result.error || t("frame.unknown_error"));
  } catch (e) { notifyError(t("settings.page.download_not_cancelled", { reason: e instanceof Error ? e.message : String(e) })); }
};

const installRtps = async () => {
  installingRtps.value = true;
  rtpError.value = "";
  try {
    const result = await api.installRpgmakerRtp(prefixPath.value, protonPath.value);
    if (result && result.success) {
      // Read the status now: it brings Cancel and clears the note of a cancelled run.
      await pollInstallStatus();
      startPolling();
    } else {
      rtpError.value = result?.error || t("settings.page.unknown_error_occurred");
      installingRtps.value = false;
    }
  } catch (e) {
    rtpError.value = String(e);
    installingRtps.value = false;
  }
};

const installDeps = async () => {
  // The question names the prefix, and the path can have changed a moment ago.
  await pollInstallStatus();
  if (installingDeps.value || dllsInstalled.value) return;
  const prefix = installPrefix.value || prefixPath.value;
  if (!(await confirmAction({
    title: t("settings.page.install_deps.title"),
    message: prefix ? t("settings.page.install_deps.message", { prefix }) : t("settings.page.install_deps.this_takes_30_minutes_or_more"),
    confirmLabel: t("common.button.install"),
  })) || installingDeps.value) return;
  installingDeps.value = true;
  installError.value = "";
  try {
    const result = await api.installRpgmakerDependencies(prefixPath.value, protonPath.value);
    if (result && result.success) {
      // Read the status now: it brings Cancel and clears the note of a cancelled run.
      await pollInstallStatus();
      startPolling();
    } else {
      installError.value = result?.error || t("settings.page.unknown_error_occurred");
      installingDeps.value = false;
    }
  } catch (e) {
    installError.value = String(e);
    installingDeps.value = false;
  }
};

const depsButton = useTemplateRef<HTMLButtonElement>("depsButton");
const rtpButton = useTemplateRef<HTMLButtonElement>("rtpButton");
const cancelInstall = async (job: RuntimeInstallJob) => {
  const progress = job === "deps" ? depsProgress : rtpProgress;
  if (!progress.value.running || progress.value.cancelling) return;
  progress.value = { ...progress.value, cancelling: true };
  try {
    const result = await api.cancelRuntimeInstall(job);
    if (!result.success && !result.error_code) throw new Error(result.error || t("frame.unknown_error"));
  } catch (e) { notifyError(t("settings.page.install_not_cancelled", { reason: e instanceof Error ? e.message : String(e) })); }
  // The status says when the processes ended, and what is true now.
  await pollInstallStatus();
};
// The Cancel button goes away with the job: give its focus to the install button.
watch(installingDeps, running => { if (!running) void focusIfLost(() => depsButton.value); });
watch(installingRtps, running => { if (!running) void focusIfLost(() => rtpButton.value); });

const startPolling = () => {
  if (pageDisposed || pollTimer) return;
  const tick = async () => {
    await pollInstallStatus();
    if (!pageDisposed && (installingDeps.value || installingRtps.value)) {
      const cancelling = depsProgress.value.cancelling || rtpProgress.value.cancelling;
      pollTimer = setTimeout(tick, cancelling ? 500 : 2000);
    } else {
      pollTimer = null;
    }
  };
  pollTimer = setTimeout(tick, 2000);
};

const downloadCe = async () => {
  installingCe.value = true;
  ceError.value = "";
  try {
    const result = await api.downloadCheatEngine();
    if (result && result.success) {
      ceInstalled.value = true;
      cePath.value = result.path || "";
    } else {
      ceError.value = result?.error || t("settings.page.unknown_error_occurred");
    }
  } catch (e) {
    ceError.value = String(e);
  } finally {
    installingCe.value = false;
  }
};

onMounted(() => {
  onWebviewReady(() => {
    loadSettings();
    void loadSourceHealth();
  });
});

onUnmounted(() => {
  pageDisposed = true;
  stopProtonDownloadPolling();
  stopRpgmakerRunnerPolling();
  if (pollTimer) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
  if (statusRefreshTimer) {
    clearTimeout(statusRefreshTimer);
    statusRefreshTimer = null;
  }
});

// Each setting owns its request queue. Reload using the last persisted values as
// the baseline so a different field's pending edit is never overwritten.
const libraryValue = computed({
  get: () => ({ folder: libraryFolder.value, folders: [...libraryFolders.value] }),
  set: value => { libraryFolder.value = value.folder; libraryFolders.value = value.folders; },
});
const makeField = <T,>(value: import("vue").Ref<T>, payload: (value: T) => SettingsPayload,
  keys: (keyof ReturnType<typeof formValues>)[], canonical: (values: ReturnType<typeof formValues>) => T,
  after?: () => Promise<void>, validate?: (value: T) => string, onSaved?: (value: T) => void) => useFieldAutosave({
  value,
  validate: (submitted) => validate?.(submitted) || undefined,
  enabled: () => settingsLoaded.value && !settingsLoading.value && !settingsLoadError.value,
  save: async (submitted) => {
    const baseline = { ...savedValues.value };
    const current = formValues();
    for (const key of keys) Object.assign(baseline, { [key]: current[key] });
    const body = payload(submitted);
    const result = await api.saveSettings(body);
    if (!result?.success) throw new Error(result?.error || t("settings.save_failed"));
    persistedGeneration++;
    onSaved?.(submitted);
    const persisted = await reloadPersisted(baseline);
    if (body.library_folders && persisted.library_folders.length < body.library_folders.length) {
      notifyError(t("settings.page.duplicate_folder_was_removed"));
    }
    if (after && !pageDisposed) await after();
    return canonical(savedValues.value);
  },
});
const refreshInstall = async () => { if (supportsLinuxRuntimes.value) await pollInstallStatus(); };
// The Steam Linux Runtime that umu needs follows the runner, so read the umu status again too.
const afterRunnerSave = async () => { await refreshInstall(); await umuSettings.value?.refresh(); };
const protonSave = makeField(protonPath, value => ({ proton_path: value }), ["protonPath"], values => values.protonPath, afterRunnerSave);
const prefixSave = makeField(prefixPath, value => ({ wine_prefix_path: value }), ["prefixPath"], values => values.prefixPath, refreshInstall);
const runnerSave = makeField(rpgmakerLinuxRunnerPath, value => ({ rpgmaker_linux_runner_path: value }), ["rpgmakerLinuxRunnerPath"], values => values.rpgmakerLinuxRunnerPath);
const urmSave = makeField(urmPath, value => ({ urm_rpa_path: value }), ["urmPath"], values => values.urmPath);
const foldersSave = makeField(libraryValue, value => ({ library_folder: value.folder, library_folders: value.folders }), ["libraryFolder", "libraryFolders"], values => ({ folder: values.libraryFolder, folders: values.libraryFolders }), offerFolderUndo);
const patternSave = makeField(libraryFolderPattern, value => ({ library_folder_pattern: value }), ["libraryFolderPattern"], values => values.libraryFolderPattern, undefined,
  // A pattern saved before this check stays as it is until the user changes it.
  value => value === savedValues.value.libraryFolderPattern ? "" : folderPatternError(value));
const savedPatternError = computed(() =>
  settingsLoaded.value && libraryFolderPattern.value === savedValues.value.libraryFolderPattern ? folderPatternError(libraryFolderPattern.value, true) : "");
const downloadsSave = makeField(downloadsFolder, value => ({ downloads_folder: value }), ["downloadsFolder"], values => values.downloadsFolder);
const inAppDownloadsSave = makeField(inAppDownloadFolder, value => ({ in_app_download_folder: value }), ["inAppDownloadFolder"], values => values.inAppDownloadFolder);
const statusesSave = makeField(customStatuses, value => ({ custom_play_statuses: value, custom_play_statuses_known: knownStatuses }), ["customStatuses"], values => values.customStatuses,
  undefined, undefined, value => { knownStatuses = [...value]; });
const detectionSave = makeField(downloadDetectionEnabled, value => ({ download_detection_enabled: value }), ["downloadDetectionEnabled"], values => values.downloadDetectionEnabled);
const storageRecountSave = makeField(storageRecountAfterChanges, value => ({ storage_recount_after_changes: value }), ["storageRecountAfterChanges"], values => values.storageRecountAfterChanges);
const limitSave = makeField(downloadLimitKib, value => ({ download_limit_kib: clampLimitKib(value) }), ["downloadLimitKib"], values => values.downloadLimitKib);
const slotsSave = makeField(downloadMaxActive, value => ({ download_max_active: value }), ["downloadMaxActive"], values => values.downloadMaxActive);
const playingSave = makeField(downloadPauseWhilePlaying, value => ({ download_pause_while_playing: value }), ["downloadPauseWhilePlaying"], values => values.downloadPauseWhilePlaying);
const batterySave = makeField(downloadPauseOnBattery, value => ({ download_pause_on_battery: value }), ["downloadPauseOnBattery"], values => values.downloadPauseOnBattery);
const autosaves = [protonSave, prefixSave, runnerSave, urmSave, foldersSave, patternSave, downloadsSave, inAppDownloadsSave, statusesSave, detectionSave, storageRecountSave, limitSave, slotsSave, playingSave, batterySave];
const resetAutosaveBaselines = () => {
  protonSave.resetSaved(protonPath.value); prefixSave.resetSaved(prefixPath.value);
  runnerSave.resetSaved(rpgmakerLinuxRunnerPath.value); urmSave.resetSaved(urmPath.value);
  foldersSave.resetSaved(libraryValue.value); patternSave.resetSaved(libraryFolderPattern.value);
  downloadsSave.resetSaved(downloadsFolder.value); inAppDownloadsSave.resetSaved(inAppDownloadFolder.value);
  statusesSave.resetSaved(customStatuses.value);
  detectionSave.resetSaved(downloadDetectionEnabled.value);
  storageRecountSave.resetSaved(storageRecountAfterChanges.value);
  limitSave.resetSaved(downloadLimitKib.value); slotsSave.resetSaved(downloadMaxActive.value);
  playingSave.resetSaved(downloadPauseWhilePlaying.value); batterySave.resetSaved(downloadPauseOnBattery.value);
};
const commitPattern = () => {
  libraryFolderPattern.value = libraryFolderPattern.value.trim() || DEFAULT_FOLDER_PATTERN;
  void patternSave.commit();
};
onBeforeRouteLeave(() => {
  commitPattern();
  runnerSetting.value?.commit();
  for (const field of autosaves) {
    void field.commit().then(() => {
      if (field.state.value === "error") notifyError(saveErrorText(field.error.value), t("settings.page.could_not_save_a_setting"));
    });
  }
});

watch([protonPath, prefixPath], () => {
  if (!settingsLoaded.value || !supportsLinuxRuntimes.value) return;
  if (pollTimer) return;
  if (statusRefreshTimer) clearTimeout(statusRefreshTimer);
  statusRefreshTimer = setTimeout(() => {
    statusRefreshTimer = null;
    void pollInstallStatus();
  }, 300);
});

const addStatus = () => {
  const name = newStatus.value.trim();
  statusError.value = validateCustomPlayStatuses([...customStatuses.value, name], customStatuses.value);
  if (statusError.value) return;
  customStatuses.value = [...customStatuses.value, name];
  newStatus.value = "";
  void statusesSave.commit();
};

const removeStatus = async (name: string) => {
  try {
    await gamesStore.refresh();
    const count = gamesStore.games.value.filter((game) => game.play_status?.toLowerCase() === name.toLowerCase()).length;
    if (!(await confirmAction({ title: t("settings.page.remove_status.title"), message: tCountPlain("settings.page.remove_status.message", count, { name }), confirmLabel: t("common.button.remove"), danger: true }))) return;
    customStatuses.value = customStatuses.value.filter((status) => status !== name);
    statusError.value = "";
    void statusesSave.commit();
  } catch (error) {
    statusError.value = String(error);
  }
};

// Collections: each action goes straight to the backend in one transaction,
// so the library tabs follow this list immediately.
// Rows rebuild and buttons turn off after a change, which would drop the focus to the page.
const collectionRows = (kind: CollectionTabKind) =>
  [...(settingsRoot.value?.querySelectorAll<HTMLElement>(`[data-collection-row="${kind}"]`) ?? [])];
const collectionIndex = (kind: CollectionTabKind, name: string) =>
  (kind === "smart" ? smartCollectionList.value.map((preset) => preset.name) : collectionList.value).indexOf(name);
/** Focus the first usable control of the row, unless the user went somewhere else in the meantime. */
const focusCollection = async (kind: CollectionTabKind, index: number, ...controls: string[]) => {
  await nextTick();
  const active = document.activeElement;
  if (active && active !== document.body && !active.closest("#collections")) return;
  const row = collectionRows(kind)[index];
  for (const control of controls) {
    const found = row?.querySelector<HTMLElement>(`${control}:not(:disabled)`);
    if (!found) continue;
    found.focus();
    if (found instanceof HTMLInputElement) found.select();
    return;
  }
};
const focusAfterCollectionRemoval = (kind: CollectionTabKind, index: number) =>
  focusAfterRemoval(() => settingsRoot.value, `[data-collection-row="${kind}"] [data-collection-remove]`, index, "#settings-new-collection");

const applyCollectionsResult = (result: CollectionsResponse) => {
  if (!result.collections) return;
  listChanges++;
  collectionList.value = [...result.collections];
};
const setSmartCollections = (presets: LibraryFilterPreset[]) => {
  listChanges++;
  smartCollectionList.value = presets;
};

// A sync or an import can change these lists while the page is open. Text that is
// being typed is kept apart from them, and a status change that is not saved stays.
const refreshLists = async () => {
  if (!settingsLoaded.value || settingsLoading.value || settingsLoadError.value) return;
  const changes = ++listChanges;
  const data = await api.getSettings().catch(() => null);
  if (!data || pageDisposed || changes !== listChanges) return;
  collectionList.value = [...(data.collections || [])];
  smartCollectionList.value = [...(data.library_filter_presets || [])];
  if (newGameCollectionStatus.state.value !== "saving") newGameCollection.value = data.new_game_collection || "";
  const renaming = renamingCollection.value;
  if (renaming && collectionIndex(renaming.kind, renaming.name) === -1) renamingCollection.value = null;
  // A running save reads the statuses again when it ends.
  if (statusesSave.state.value === "saving" || !statusesUnchanged()) return;
  customStatuses.value = [...(data.custom_play_statuses || [])];
  savedValues.value = { ...savedValues.value, customStatuses: [...customStatuses.value] };
  statusesSave.resetSaved(customStatuses.value);
  noteKnownStatuses();
};
useEventListener(window, "wlib-refresh-library", () => { void refreshLists(); });

const saveNewGameCollection = async (event: Event) => {
  const value = (event.target as HTMLSelectElement).value;
  const previous = newGameCollection.value;
  newGameCollection.value = value;
  const saved = await saveNow(newGameCollectionStatus, { new_game_collection: value }, repeatChange(event, saveNewGameCollection));
  if (!saved && newGameCollection.value === value) newGameCollection.value = previous;
};
const followNewGameCollection = (from: string, to: string) => {
  if (newGameCollection.value.toLowerCase() === from.toLowerCase()) newGameCollection.value = to;
};

const addCollection = async () => {
  const name = newCollectionName.value.trim();
  if (!name) {
    collectionError.value = t("settings.page.enter_a_collection_name");
    return;
  }
  const result = await api.createCollection(name);
  if (!result.success) {
    collectionError.value = result.error || t("settings.page.could_not_create_the_collection");
    return;
  }
  applyCollectionsResult(result);
  newCollectionName.value = "";
  collectionError.value = "";
};

const startCollectionRename = (name: string, kind: CollectionTabKind = "manual") => {
  collectionError.value = "";
  renamingCollection.value = { kind, name };
  renameCollectionDraft.value = name;
  void focusCollection(kind, collectionIndex(kind, name), "input");
};

/** Close the rename form (cancelled or saved) and focus the row's Rename button. The row keeps its place. */
const closeCollectionRename = (index: number) => {
  const kind = renamingCollection.value?.kind;
  renamingCollection.value = null;
  renameCollectionDraft.value = "";
  collectionError.value = "";
  if (kind) void focusCollection(kind, index, "[data-collection-rename]");
};
const cancelCollectionRename = () => {
  const target = renamingCollection.value;
  if (target) closeCollectionRename(collectionIndex(target.kind, target.name));
};

// The whole list is saved, so each change starts from the stored one: a sync may
// have brought, changed or removed a smart collection since this page read it.
const readSmartCollections = async (): Promise<boolean> => {
  const loaded = await readPresetsForSave(() => api.getSettings(), smartCollectionList.value, false);
  if (!loaded.loaded) return false;
  setSmartCollections(loaded.presets);
  return true;
};

const validateSmartRename = (oldName: string, rawName: string): string => {
  const name = rawName.trim();
  if (!name || name.length > 40) return t("settings.page.collection_names_must_contain");
  const key = name.toLowerCase();
  if (key === "all") return t("settings.page.all_is_reserved");
  if (collectionList.value.some((entry) => entry.toLowerCase() === key)) {
    return t("settings.page.collection_named_already_exists", { name });
  }
  const oldKey = oldName.toLowerCase();
  if (
    smartCollectionList.value.some(
      (preset) => preset.name.toLowerCase() === key && preset.name.toLowerCase() !== oldKey,
    )
  ) {
    return t("settings.page.collection_named_already_exists", { name });
  }
  return "";
};

const commitCollectionRename = async () => {
  const target = renamingCollection.value;
  const newName = renameCollectionDraft.value.trim();
  if (!target) return;
  const { kind, name: oldName } = target;
  if (!newName || newName === oldName) {
    cancelCollectionRename();
    return;
  }
  if (kind === "smart") {
    if (!(await readSmartCollections())) {
      collectionError.value = t("settings.page.could_not_load_smart_collections");
      return;
    }
    const error = collectionIndex("smart", oldName) === -1
      ? t("settings.page.smart_collection_no_longer_exists", { old_name: oldName })
      : validateSmartRename(oldName, newName);
    if (error) {
      collectionError.value = error;
      return;
    }
    const oldKey = oldName.toLowerCase();
    const next = smartCollectionList.value.map((preset) =>
      preset.name.toLowerCase() === oldKey ? { ...preset, name: newName } : preset,
    );
    const result = await api.saveLibraryFilterPresets(next);
    if (!result.success) {
      collectionError.value = result.error || t("settings.page.could_not_rename_the_smart");
      return;
    }
    const index = collectionIndex("smart", oldName);
    setSmartCollections(next);
    closeCollectionRename(index);
    return;
  }
  const result = await api.renameCollection(oldName, newName);
  if (!result.success) {
    collectionError.value = result.error || t("settings.page.could_not_rename_the_collection");
    return;
  }
  const index = collectionIndex("manual", oldName);
  applyCollectionsResult(result);
  followNewGameCollection(oldName, newName);
  closeCollectionRename(index);
};

// Stay on the same arrow; at the end of the list it is off, so take the other one.
const focusMove = (kind: CollectionTabKind, index: number, offset: -1 | 1) =>
  focusCollection(kind, index, `[data-collection-move="${offset}"]`, `[data-collection-move="${-offset}"]`);

const moveCollection = async (name: string, offset: -1 | 1) => {
  const index = collectionList.value.indexOf(name);
  const target = index + offset;
  if (index === -1 || target < 0 || target >= collectionList.value.length) return;
  const next = [...collectionList.value];
  const moved = next[index];
  const swapped = next[target];
  if (moved === undefined || swapped === undefined) return;
  next[index] = swapped;
  next[target] = moved;
  const result = await api.reorderCollections(next);
  if (!result.success) {
    collectionError.value = result.error || t("settings.page.could_not_move_the_collection");
    return;
  }
  applyCollectionsResult(result);
  collectionError.value = "";
  await focusMove("manual", target, offset);
};

const moveSmartCollection = async (name: string, offset: -1 | 1) => {
  if (!(await readSmartCollections())) {
    collectionError.value = t("settings.page.could_not_load_smart_collections");
    return;
  }
  const index = smartCollectionList.value.findIndex((preset) => preset.name === name);
  const target = index + offset;
  if (index === -1 || target < 0 || target >= smartCollectionList.value.length) return;
  const next = [...smartCollectionList.value];
  const moved = next[index];
  const swapped = next[target];
  if (!moved || !swapped) return;
  next[index] = swapped;
  next[target] = moved;
  const result = await api.saveLibraryFilterPresets(next);
  if (!result.success) {
    collectionError.value = result.error || t("settings.page.could_not_move_the_smart");
    return;
  }
  setSmartCollections(next);
  collectionError.value = "";
  await focusMove("smart", target, offset);
};

const removeCollection = async (name: string) => {
  let count = 0;
  try {
    if (!(await gamesStore.refresh())) throw new Error("Library could not be loaded");
    count = gamesStore.games.value.filter((game) =>
      (game.collections || []).some((entry) => entry.toLowerCase() === name.toLowerCase()),
    ).length;
  } catch (_error) {
    // The confirm wording works without the count too.
  }
  const message = count
    ? tCountPlain("settings.page.remove_collection.message_games", count, { name })
    : t("settings.page.remove_collection.message", { name });
  if (!(await confirmAction({ title: t("settings.page.remove_collection.title"), message, confirmLabel: t("common.button.remove"), danger: true }))) return;
  const result = await api.deleteCollection(name);
  if (!result.success) {
    collectionError.value = result.error || t("settings.page.could_not_remove_the_collection");
    return;
  }
  const index = collectionIndex("manual", name);
  applyCollectionsResult(result);
  followNewGameCollection(name, "");
  collectionError.value = "";
  await focusAfterCollectionRemoval("manual", index);
};

const removeSmartCollection = async (name: string) => {
  if (
    !(await confirmAction({
      title: t("settings.page.remove_smart_collection.title"),
      message: t("settings.page.remove_smart_collection.message", { name }),
      confirmLabel: t("common.button.remove"),
      danger: true,
    }))
  ) {
    return;
  }
  if (!(await readSmartCollections())) {
    collectionError.value = t("settings.page.could_not_load_smart_collections");
    return;
  }
  const key = name.toLowerCase();
  const next = smartCollectionList.value.filter((preset) => preset.name.toLowerCase() !== key);
  const result = await api.saveLibraryFilterPresets(next);
  if (!result.success) {
    collectionError.value = result.error || t("settings.page.could_not_remove_the_smart");
    return;
  }
  const index = collectionIndex("smart", name);
  setSmartCollections(next);
  collectionError.value = "";
  await focusAfterCollectionRemoval("smart", index);
};

const settingsRoot = useTemplateRef<HTMLElement>("settingsRoot");
useKeepFocus(settingsRoot);
const desktopSearch = useTemplateRef<HTMLInputElement>("desktopSearch");
const mobileSearch = useTemplateRef<HTMLInputElement>("mobileSearch");
// The search and section bar that stays at the top of narrow windows.
const narrowBar = useTemplateRef<HTMLElement>("narrowBar");
const narrowBarHeight = () => (narrowBar.value?.getClientRects().length ? narrowBar.value.getBoundingClientRect().height : 0);
const searchQuery = ref("");
// Settings that live on other pages. Only a search shows them.
const pointers = computed(() => matchPointers(searchQuery.value));
const visibleRows = ref<Set<string> | null>(null);
provide(settingsVisibleRows, visibleRows);
// Search temporarily opens matching groups. User toggles during a search last until the next query.
const openGroups = reactive(new Set<string>());
const closedMatches = reactive(new Set<string>());
const lockedGroups = ref(new Set<string>());
provide(settingsDisclosures, {
  expanded: id => lockedGroups.value.has(id) || (searchQuery.value.trim() ? !closedMatches.has(id) : openGroups.has(id)),
  locked: id => lockedGroups.value.has(id),
  toggle(id) {
    if (lockedGroups.value.has(id)) return;
    const groups = searchQuery.value.trim() ? closedMatches : openGroups;
    if (groups.has(id)) groups.delete(id);
    else groups.add(id);
  },
});
const expandTarget = (target: HTMLElement | null) => {
  const group = target?.closest<HTMLElement>("[data-settings-group]");
  if (group) openGroups.add(group.id);
};
const settingsRowVisible = (id: string) => !visibleRows.value || visibleRows.value.has(id);
const activeSection = ref("library");
let browserRowObserver: IntersectionObserver | null = null;
watch(
  [activeSection, visibleRows],
  ([section, rows]) => {
    if (section === "advanced" || (rows && rows.has("advanced-link-browser"))) {
      void ensureBrowsersLoaded();
    }
  },
);
onMounted(() => {
  onWebviewReady(() => {
    const rowEl = settingsRoot.value?.querySelector<HTMLElement>('[data-settings-row="advanced-link-browser"]');
    if (rowEl && typeof IntersectionObserver !== "undefined") {
      browserRowObserver = new IntersectionObserver(
        (entries) => {
          if (entries.some((entry) => entry.isIntersecting)) {
            void ensureBrowsersLoaded();
            browserRowObserver?.disconnect();
            browserRowObserver = null;
          }
        },
        { rootMargin: "200px" },
      );
      browserRowObserver.observe(rowEl);
    } else {
      void ensureBrowsersLoaded();
    }
  });
});
onUnmounted(() => {
  browserRowObserver?.disconnect();
  browserRowObserver = null;
});
const shownSectionIds = ref<string[]>([]);
const route = useRoute();
// The top-level sections, in page order. Smaller groups inside a section
// (SettingsGroup) keep the ids that were sections before, so old links such
// as /settings#sandbox still open the right place.
const pageSection = (id: string, name: TextName) => ({ id, title: t(name), words: searchWords("", name) });
const sectionRegistry = computed(() => [
  pageSection("library", "settings.library.library"),
  pageSection("downloads", "settings.downloads.downloads"),
  pageSection("running-games", "settings.running_games.running_games"),
  pageSection("sources", "settings.sources.sources"),
  pageSection("appearance", "settings.appearance.appearance"),
  ...(platformCapabilities.value.platform === "linux" ? [{ id: "steam", title: "Steam", words: "" }] : []),
  pageSection("advanced", "settings.advanced.advanced"),
]);
// Old section ids whose rows now live in a section with another id.
const SECTION_ALIASES: Record<string, string> = { general: "library", "library-downloads": "downloads" };
const shownSections = computed(() => sectionRegistry.value.filter(section => shownSectionIds.value.includes(section.id)));
const sectionVisible = (id: string) => !searchQuery.value.trim() || shownSectionIds.value.includes(id);
// Scroll a section, or a group or row inside it, to the top of <main>. A
// target inside a section stops under the section's sticky heading.
const scrollToSection = (id: string, focus = false, targetId: string | HTMLElement = id, pinMs = 400) => {
  const section = document.getElementById(id);
  const target = typeof targetId === "string" ? document.getElementById(targetId) : targetId;
  const main = settingsRoot.value?.closest<HTMLElement>("main");
  if (!section || !target || !main || !shownSectionIds.value.includes(id)) return;
  const control = focus ? focusCandidates(target).find(el => el.tabIndex >= 0 && !el.hasAttribute("data-settings-help")) : null;
  control?.focus({ preventScroll: true });
  const align = () => {
    // -1px: the target's own top line hides under the heading's bottom line.
    const heading = target === section ? 0 : Math.max(0, (section.firstElementChild?.getBoundingClientRect().height || 0) - 1);
    const distance = target.getBoundingClientRect().top - main.getBoundingClientRect().top - heading - narrowBarHeight();
    main.scrollTo({ top: main.scrollTop + toCssPx(distance), behavior: "instant" });
    if (control) {
      // A tall introductory block can put the first control below a short TV viewport.
      const visual = control.matches(".sr-only") ? control.closest("label") ?? control : control;
      const overflow = visual.getBoundingClientRect().bottom - main.getBoundingClientRect().bottom;
      if (overflow > 0) main.scrollBy({ top: toCssPx(overflow) + 8, behavior: "instant" });
    }
    // Short sections at the end cannot scroll to the top. Keep the chosen
    // section current until a scroll moves the page away from this jump.
    jumpTop = main.scrollTop;
    activeSection.value = id;
  };
  align();
  pinSection(align, pinMs);
};
// Keep native select arrows and Shift+Tab. A forward Tab should follow
// the selected section even though every section stays in the DOM.
const onSectionKey = (event: KeyboardEvent) => {
  if (event.key.startsWith("Arrow")) event.stopPropagation();
  if (event.key !== "Tab" || event.shiftKey || event.ctrlKey || event.altKey || event.metaKey) return;
  const picker = event.currentTarget as HTMLSelectElement;
  scrollToSection(picker.value, true);
  if (document.activeElement !== picker) event.preventDefault();
};
// Find the section that holds a deep-link id: a section, an old section id,
// or a group or row inside a section.
const resolveSettingsHash = (id: string): { section: string; target: string } | null => {
  if (!id) return null;
  const alias = SECTION_ALIASES[id];
  if (alias) return shownSectionIds.value.includes(alias) ? { section: alias, target: alias } : null;
  if (shownSectionIds.value.includes(id)) return { section: id, target: id };
  const element = document.getElementById(id);
  if (!element || !settingsRoot.value?.contains(element)) return null;
  const section = shownSections.value.find(item => document.getElementById(item.id)?.contains(element));
  return section ? { section: section.id, target: id } : null;
};
const cycleSection = (step: number) => {
  const list = shownSections.value;
  if (!list.length) return;
  const index = Math.max(0, list.findIndex(section => section.id === activeSection.value));
  const target = list[Math.max(0, Math.min(list.length - 1, index + step))];
  if (target) scrollToSection(target.id, true);
};
useControllerActions(settingsRoot, {
  search: () => {
    const input = visibleSearch();
    if (input) controllerFocusText(input);
  },
  prevTab: () => cycleSection(-1), nextTab: () => cycleSection(1),
  move: direction => {
    const active = document.activeElement as HTMLElement | null;
    if (!active) return false;
    if (direction === "right" && active.closest("[data-settings-nav]")) {
      scrollToSection(activeSection.value, true);
      return true;
    }
    const content = active.closest<HTMLElement>("[data-settings-content]");
    if (direction !== "left" || !content) return false;
    const box = (el: HTMLElement) => (el.matches('input[type="checkbox"], input[type="radio"], input.sr-only') ? el.closest("label") || el : el).getBoundingClientRect();
    const rect = box(active);
    const candidates = focusCandidates(content).filter(el => el !== active).map(el => ({ element: el, ...box(el).toJSON() })).filter(el => el.bottom > rect.top && el.top < rect.bottom);
    if (pickNext(rect, candidates, "left")) return false;
    const entry = settingsRoot.value?.querySelector<HTMLElement>('[data-settings-nav] [aria-current="location"]');
    if (!entry?.getClientRects().length) return false;
    entry.focus({ preventScroll: true });
    return true;
  },
  hints: [{ button: "A", label: t("frame.controller.select") }, { button: "B", label: t("frame.controller.back") }, { button: "Y", label: t("frame.controller.search") }, { button: "LB/RB", label: t("frame.controller.sections") }],
});

// Tag each top-level setting group and keep it mounted when filtering. This
// also covers conditionally rendered rows supplied by child sections.
let searchObserver: MutationObserver | null = null;
// Where the last jump to a section left <main>. While <main> stays there the
// jumped-to section stays current; any other scroll (wheel, keys, touch, the
// scrollbar, controller, focus moves) clears it. Only the jump itself sets it,
// so there is no timer.
let jumpTop: number | null = null;
let scrollFrame = 0;
let stickyObserver: ResizeObserver | null = null;
// Template refs are gone by onUnmounted; keep the scroller to remove its listener.
let scroller: HTMLElement | null = null;
let searchScheduled = false;
const stickyHeadings = () => [...(settingsRoot.value?.querySelectorAll<HTMLElement>(".settings-sections > section[id] > :first-child") ?? [])];
// Section headings stick under the narrow bar, and focus must stop below both:
// without the scroll padding, a control focused while moving up lands under the
// heading. The heights follow the interface scale and text size, so measure them.
const updateStickyInsets = () => {
  const bar = narrowBarHeight();
  settingsRoot.value?.style.setProperty("--settings-sticky-top", `${toCssPx(bar)}px`);
  const heading = Math.max(0, ...stickyHeadings().map(el => el.getBoundingClientRect().height));
  // Search can hide every section: keep the last value until a heading shows again.
  if (!heading) return;
  stickyInset = stickyScrollPaddingTop(toCssPx(bar + heading), true);
  settingsRoot.value?.style.setProperty("--settings-heading-height", `${toCssPx(heading)}px`);
  setScrollPadding(document.activeElement);
};
// Controls in the sticky parts (search, section menu, Help links) are always in
// view. With the padding on, focus or typing there would scroll the page up.
let stickyInset = 0;
const inStickyPart = (el: Element) => !!el.closest("[data-settings-sticky]") || stickyHeadings().some(heading => heading.contains(el));
const setScrollPadding = (focused: EventTarget | null) => {
  if (!scroller) return;
  scroller.style.scrollPaddingTop = focused instanceof Element && inStickyPart(focused) ? "" : `${stickyInset}px`;
};
// This page has no scroll anchoring, so rows that change height above the focused control (a status or a font that
// loads late) would push it away, also under the heading. Keep it where the user last saw it.
// `offset` is its place in the scrolled content, so a normal scroll does not change it.
let heldFocus: { el: Element; offset: number } | null = null;
const contentOffset = (el: Element, main: HTMLElement) => toCssPx(el.getBoundingClientRect().top - main.getBoundingClientRect().top) + main.scrollTop;
const holdFocus = () => {
  const el = document.activeElement;
  heldFocus = null;
  if (!scroller || !el?.closest("[data-settings-content]") || inStickyPart(el) || !el.getClientRects().length) return;
  heldFocus = { el, offset: contentOffset(el, scroller) };
};
const restoreHeldFocus = () => {
  const held = heldFocus;
  holdFocus();
  // A jump keeps its own target in place (pinSection), and a control that is scrolled away stays away.
  if (!held || !scroller || unpinSection || heldFocus?.el !== held.el) return;
  const moved = heldFocus.offset - held.offset, seenAt = held.offset - scroller.scrollTop;
  if (Math.abs(moved) > 1 && seenAt >= 0 && seenAt < scroller.clientHeight) scroller.scrollBy({ top: moved, behavior: "instant" });
};
// The browser scrolls to a control before its focus event, so choose when the old control loses focus.
useEventListener(document, "focusout", event => setScrollPadding(event.relatedTarget));
useEventListener(document, "focusin", event => { setScrollPadding(event.target); holdFocus(); });
const originalDisplay = new WeakMap<HTMLElement, string>();
const hiddenErrors = ref<HTMLElement[]>([]);
const reviewHiddenError = async () => {
  const error = hiddenErrors.value[0];
  const row = error?.closest<HTMLElement>("[data-settings-row]");
  if (!error || !row) return;
  expandTarget(row);
  await revealSettings();
  const controls = focusCandidates(error.parentElement ?? row);
  const target = row.querySelector<HTMLElement>('[aria-invalid="true"]') ??
    controls.find(el => el.matches("input, select, textarea")) ?? controls[0] ?? focusCandidates(row)[0];
  target?.focus({ preventScroll: true });
  error.scrollIntoView({ block: "center", behavior: "instant" });
};
const refreshSearch = () => {
  const root = settingsRoot.value;
  if (!root) return;
  const sections: SettingsSearchSection[] = [];
  const elements = new Map<string, HTMLElement>();
  // Each group's rows, so a group with no matching row hides with its heading.
  const groups = new Map<HTMLElement, string[]>();
  const addRow = (child: HTMLElement, fallbackId: string, rows: SettingsSearchSection["rows"], extraKeywords = "") => {
    const id = child.dataset.settingsRow || fallbackId;
    child.dataset.settingsRow = id;
    if (!child.dataset.keywords) child.dataset.keywords = "";
    if (!originalDisplay.has(child)) originalDisplay.set(child, child.style.display);
    elements.set(id, child);
    // The scope markers are not part of a setting: "sync" must not find every synced row.
    let text = child.textContent || "";
    for (const mark of child.querySelectorAll("[data-settings-scope]")) text = text.replace(mark.textContent || "", "");
    rows.push({
      id,
      label: child.querySelector(".setting-row-label, h4, h5")?.textContent || "",
      keywords: child.dataset.keywords,
      context: `${extraKeywords} ${text}`,
    });
    return id;
  };
  for (const section of sectionRegistry.value) {
    const container = root.querySelector<HTMLElement>(`#${section.id}`);
    if (!container) continue;
    const rows: SettingsSearchSection["rows"] = [];
    let index = 0;
    for (const child of Array.from(container.children)) {
      if (!(child instanceof HTMLElement)) continue;
      if (child.hasAttribute("data-settings-group")) {
        // The group title and its data-keywords count as keywords of every row in it.
        const keywords = `${child.querySelector("[data-settings-subheading] h4 [data-group-title]")?.textContent || ""} ${child.dataset.keywords || ""}`;
        const ids: string[] = [];
        let groupIndex = 0;
        for (const row of Array.from(child.children)) {
          if (!(row instanceof HTMLElement) || row.hasAttribute("data-settings-subheading")) continue;
          ids.push(addRow(row, `${child.id}-dynamic-${groupIndex++}`, rows, keywords));
        }
        groups.set(child, ids);
        continue;
      }
      if (child.matches("h3") || child.querySelector("h3")) continue;
      addRow(child, `${section.id}-dynamic-${index++}`, rows);
    }
    sections.push({ ...section, rows });
  }
  const matched = matchSettings(sections, searchQuery.value);
  shownSectionIds.value = matched.sectionIds;
  const visible = new Set(matched.rowIds);
  const locked = new Set<string>();
  for (const [group, ids] of groups) {
    // A save can fail after the user closed the group or moved to another search.
    if (group.querySelector('[data-save-error], [aria-invalid="true"], [data-settings-review]')) {
      locked.add(group.id);
      openGroups.add(group.id);
    }
    if (!originalDisplay.has(group)) originalDisplay.set(group, group.style.display);
    const show = ids.some(id => visible.has(id));
    group.style.display = show ? originalDisplay.get(group) || "" : "none";
    if (!show) continue;
    // Keep prerequisites like the sandbox tool and its installer with filtered actions.
    for (const id of ids) {
      if (elements.get(id)?.hasAttribute("data-settings-context")) visible.add(id);
    }
  }
  lockedGroups.value = locked;
  visibleRows.value = visible;
  hiddenErrors.value = searchQuery.value.trim()
    ? Array.from(root.querySelectorAll<HTMLElement>("[data-save-error]")).filter(error => {
      const id = error.closest<HTMLElement>("[data-settings-row]")?.dataset.settingsRow;
      return id && !settingsRowVisible(id);
    })
    : [];
  for (const [id, element] of elements) {
    if (!element.hasAttribute("data-settings-bound")) element.style.display = visible.has(id) ? originalDisplay.get(element) || "" : "none";
  }
  // A match inside a closed "What it installs" disclosure opens it, and closes it again when the search ends.
  const terms = settingsSearchTerms(searchQuery.value);
  for (const details of Array.from(root.querySelectorAll<HTMLDetailsElement>("details[data-settings-disclosure]"))) {
    const row = details.closest<HTMLElement>("[data-settings-row]")?.dataset.settingsRow;
    const content = foldForSearch(details.textContent || "");
    if (row && settingsRowVisible(row) && terms.some(term => content.includes(term))) {
      if (!details.open) { details.open = true; details.dataset.searchOpened = ""; }
    } else if (details.hasAttribute("data-search-opened")) {
      details.open = false;
      delete details.dataset.searchOpened;
    }
  }
  if (!shownSectionIds.value.includes(activeSection.value)) activeSection.value = shownSectionIds.value[0] || "";
  void nextTick(updateActiveSection);
  return elements.get(matched.rowIds[0] ?? "");
};
const scheduleSearch = () => {
  if (searchScheduled) return;
  searchScheduled = true;
  void nextTick(() => { searchScheduled = false; refreshSearch(); });
};
// Mark the section at the top of <main> (under the narrow bar) as current.
const updateActiveSection = () => {
  scrollFrame = 0;
  const main = settingsRoot.value?.closest<HTMLElement>("main");
  if (!main) return;
  if (jumpTop !== null) {
    if (Math.abs(main.scrollTop - jumpTop) <= 2) return;
    jumpTop = null;
  }
  const probe = main.getBoundingClientRect().top + narrowBarHeight() + 20;
  const tops = shownSections.value
    .map(item => document.getElementById(item.id))
    .filter((el): el is HTMLElement => !!el && el.getClientRects().length > 0)
    .map(el => ({ id: el.id, top: el.getBoundingClientRect().top }));
  const id = pickActiveSection(tops, probe, main);
  if (id) activeSection.value = id;
};
const onMainScroll = () => {
  if (!scrollFrame) scrollFrame = requestAnimationFrame(updateActiveSection);
};
const followSettingsHash = async () => {
  await nextTick();
  refreshSearch();
  const found = resolveSettingsHash(route.hash.slice(1));
  if (found) {
    expandTarget(document.getElementById(found.target));
    await nextTick();
    scrollToSection(found.section, false, found.target, 3000);
  } else settingsRoot.value?.closest<HTMLElement>("main")?.scrollTo({ top: 0, behavior: "instant" });
};
// Keep jumps aligned through the TV sidebar transition. Deep links also
// need time for settings above them to load and change height.
let unpinSection: (() => void) | null = null;
const pinSection = (align: () => void, duration: number) => {
  unpinSection?.();
  const root = settingsRoot.value;
  const main = root?.closest<HTMLElement>("main");
  if (!root || !main || typeof ResizeObserver === "undefined") return;
  let pinnedTop = main.scrollTop;
  const resize = new ResizeObserver(() => {
    if (Math.abs(main.scrollTop - pinnedTop) > 2) return stop();
    align();
    pinnedTop = main.scrollTop;
  });
  // Any scroll the pin did not make (wheel, keys, controller, section list) ends it.
  const onScroll = () => { if (Math.abs(main.scrollTop - pinnedTop) > 2) stop(); };
  const stop = () => {
    resize.disconnect();
    clearTimeout(timer);
    main.removeEventListener("scroll", onScroll);
    unpinSection = null;
  };
  const timer = setTimeout(stop, duration);
  main.addEventListener("scroll", onScroll, { passive: true });
  resize.observe(root);
  unpinSection = stop;
};
const visibleSearch = () => [desktopSearch.value, mobileSearch.value].find(item => item?.getClientRects().length);
const clearSearch = () => {
  searchQuery.value = "";
  visibleSearch()?.focus({ preventScroll: true });
};
let searchOrigin: { top: number; section: string } | null = null;
// Explicit jumps replace the previous location. Wait for v-show before measuring or focusing.
const revealSettings = async () => {
  searchOrigin = null;
  searchQuery.value = "";
  await nextTick();
};
// Only typing should move the viewport. Status updates also refresh the index.
watch(searchQuery, async (query, previous) => {
  closedMatches.clear();
  unpinSection?.();
  jumpTop = null;
  const main = scroller;
  if (!main) return;
  if (query.trim() && !previous.trim()) searchOrigin = { top: main.scrollTop, section: activeSection.value };
  const best = refreshSearch();
  await nextTick();
  if (query !== searchQuery.value || !main.isConnected) return;
  if (!query.trim()) {
    if (searchOrigin) {
      main.scrollTo({ top: searchOrigin.top, behavior: "instant" });
      jumpTop = main.scrollTop;
      activeSection.value = searchOrigin.section;
      searchOrigin = null;
    }
    return;
  }
  // The links to other pages come first in the results, so start there.
  if (pointers.value.length) { main.scrollTo({ top: 0, behavior: "instant" }); return; }
  const section = best?.closest("section");
  if (!best || !section) return;
  const group = best.closest<HTMLElement>("[data-settings-group]");
  // Keep the group heading when the best match starts a group or needs its setup.
  const first = group && Array.from(group.querySelectorAll<HTMLElement>("[data-settings-row]")).find(row => row.getClientRects().length);
  const target = group && (first === best || group.querySelector("[data-settings-context]")) ? group : best;
  scrollToSection(section.id, false, target);
});
watch(sectionRegistry, () => { scheduleSearch(); void followSettingsHash(); });
watch(() => route.hash, async () => {
  if (searchQuery.value) await revealSettings();
  await followSettingsHash();
});
// "/" and Ctrl+F search the library on the Library page; here they search settings.
useEventListener(document, "keydown", event => {
  if (event.defaultPrevented || event.altKey || document.querySelector('[aria-modal="true"]')) return;
  const typing = event.target instanceof Element && event.target.closest("input, textarea, select, [contenteditable]:not([contenteditable='false'])");
  const find = (event.ctrlKey || event.metaKey) && !event.shiftKey && event.key.toLowerCase() === "f";
  if (!find && !(event.key === "/" && !typing && !event.ctrlKey && !event.metaKey)) return;
  const input = visibleSearch();
  if (!input) return;
  event.preventDefault();
  input.focus({ preventScroll: true });
  input.select();
});
onMounted(() => {
  searchObserver = new MutationObserver(scheduleSearch);
  if (settingsRoot.value) searchObserver.observe(settingsRoot.value, { childList: true, subtree: true });
  scroller = settingsRoot.value?.closest("main") || null;
  scroller?.addEventListener("scroll", onMainScroll, { passive: true });
  if (typeof ResizeObserver !== "undefined") {
    stickyObserver = new ResizeObserver(() => { updateStickyInsets(); restoreHeldFocus(); });
    if (settingsRoot.value) stickyObserver.observe(settingsRoot.value);
    if (narrowBar.value) stickyObserver.observe(narrowBar.value);
    for (const heading of stickyHeadings()) stickyObserver.observe(heading);
  }
  scheduleSearch();
  void followSettingsHash();
});
onUnmounted(() => {
  searchObserver?.disconnect();
  stickyObserver?.disconnect();
  scroller?.removeEventListener("scroll", onMainScroll);
  // <main> is shared: the next page has no sticky headings.
  if (scroller) scroller.style.scrollPaddingTop = "";
  if (scrollFrame) cancelAnimationFrame(scrollFrame);
  unpinSection?.();
});

const browseUrm = async () => {
  const path = await api.browseUrmFile(urmPath.value);
  if (path) { urmPath.value = path; void urmSave.commit(); }
};

// A page in the tray may be unloaded (utils/pageResume.ts). Fields and failed
// saves hold it by themselves (data-save-state, data-saves-itself, data-draft).
usePageResume("settings", () => (renameCollectionDraft.value || newStatus.value || newCollectionName.value ? "Settings has unsaved input" : ""));
useKeptValue("settings.search", searchQuery);
onScopeDispose(keepValue({
  key: "settings.groups",
  read: () => [...openGroups],
  write: (value) => { for (const id of Array.isArray(value) ? value : []) if (typeof id === "string") openGroups.add(id); },
}));
</script>

<template>
  <div ref="settingsRoot" class="settings-page ui-page-column allow-text-selection">
    <header class="mb-8">
      <h2
        class="ui-page-heading text-3xl font-bold mb-2 tracking-tight"
        style="color: var(--text-primary)"
      >
        <IconSettings class="ui-page-heading-icon" />
        <span>{{ t("settings.page.settings") }}</span>
      </h2>
      <p class="text-sm" style="color: var(--text-secondary)">
        {{ t("settings.page.changes_save_automatically") }}
      </p>
      <p class="settings-scope-legend" data-testid="settings-scope-legend">
        <TText name="settings.page.scopes"><template #synced><SettingsScopeMark scope="synced" /></template><template #link="{ text }"><RouterLink to="/sync" class="settings-scope-link">{{ text }}</RouterLink></template><template #device><SettingsScopeMark scope="device" /></template></TText>
      </p>
    </header>

    <div
      v-if="loadProblem"
      class="settings-card rounded-xl p-4 mb-6 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between"
      role="alert"
    >
      <p class="copyable-feedback text-sm" style="color: var(--danger-text)">
        {{ loadProblem }}
      </p>
      <button
        type="button"
        ref="retryButton"
        class="ui-card-btn shrink-0"
        :aria-disabled="settingsLoading || undefined"
        @click="retryLoad"
      >
        {{ settingsLoading ? t("settings.page.retrying") : t("common.button.retry") }}
      </button>
    </div>

    <div class="lg:grid lg:grid-cols-[13rem_minmax(0,1fr)] lg:gap-8 lg:items-start">
      <aside data-settings-sticky class="hidden lg:block sticky top-4 space-y-3" :aria-label="t('settings.page.settings_navigation')">
        <label class="block text-sm" for="settings-search-desktop">{{ t("settings.page.search_settings") }}</label>
        <input id="settings-search-desktop" ref="desktopSearch" v-model="searchQuery" data-page-kept type="search" class="settings-input w-full" :placeholder="t('settings.page.try_dark_mode')" />
        <div role="status" v-show="hiddenErrors.length">
          <button type="button" class="ui-card-btn ui-card-btn--link" @click="reviewHiddenError">
            {{ t("settings.page.review_unsaved_edits", { number: formatFixed(hiddenErrors.length) }) }}
          </button>
        </div>
        <nav v-if="shownSections.length" data-settings-nav :aria-label="t('settings.page.settings_sections')" class="flex flex-col gap-1">
          <button v-for="section in shownSections" :key="section.id" :data-section-id="section.id" type="button" class="nav-entry settings-nav-item text-left rounded-lg px-3 py-2 text-sm" :class="{ 'settings-nav-active': activeSection === section.id }" :aria-current="activeSection === section.id ? 'location' : undefined" @click="scrollToSection(section.id, $event.detail === 0)">{{ section.title }}</button>
        </nav>
      </aside>
      <div data-settings-content class="min-w-0 w-full">
        <div ref="narrowBar" data-settings-sticky class="settings-narrow-bar lg:hidden flex flex-col gap-2 sm:flex-row sm:flex-wrap" role="search" :aria-label="t('settings.page.settings_search_and_sections')">
          <label class="sr-only" for="settings-search-mobile">{{ t("settings.page.search_settings") }}</label>
          <input id="settings-search-mobile" ref="mobileSearch" v-model="searchQuery" data-page-kept type="search" class="settings-input w-full min-w-0 sm:flex-1" :placeholder="t('settings.page.search_settings')" />
          <div role="status" v-show="hiddenErrors.length">
            <button type="button" class="ui-card-btn ui-card-btn--link" @click="reviewHiddenError">
              {{ t("settings.page.review_unsaved_edits", { number: formatFixed(hiddenErrors.length) }) }}
            </button>
          </div>
          <template v-if="shownSections.length">
            <label class="sr-only" for="settings-section-select">{{ t("settings.page.section") }}</label>
            <select id="settings-section-select" data-page-kept class="settings-input w-full sm:w-52 sm:shrink-0" :value="activeSection" @keydown="onSectionKey" @change="scrollToSection(($event.target as HTMLSelectElement).value)">
              <option v-for="section in shownSections" :key="section.id" :value="section.id">{{ section.title }}</option>
            </select>
          </template>
        </div>
        <div v-if="!shownSections.length && !pointers.length && searchQuery.trim()" class="settings-card rounded-xl p-6 mb-6 flex flex-wrap items-center justify-between gap-3">
          <div role="status" class="min-w-0">
            <p class="text-sm" style="color: var(--text-primary)">{{ t("settings.page.no_settings_match", { trim: searchQuery.trim() }) }}</p>
            <p class="text-xs mt-1" style="color: var(--text-secondary)">{{ t("settings.page.try_one_short_word_such") }}</p>
          </div>
          <button type="button" class="ui-card-btn" @click="clearSearch">{{ t("settings.page.clear_search") }}</button>
        </div>
        <section v-if="pointers.length" class="settings-card settings-pointers rounded-xl mb-6" aria-labelledby="settings-pointers-heading" data-testid="settings-pointers">
          <h3 id="settings-pointers-heading" class="text-xs font-semibold px-6 pt-4 pb-1" style="color: var(--text-secondary)">{{ t("settings.page.on_other_pages") }}</h3>
          <ul>
            <li v-for="pointer in pointers" :key="pointer.id">
              <RouterLink :to="pointer.route" class="settings-pointer" :data-settings-pointer="pointer.id">
                <span class="min-w-0">
                  <span class="block text-sm font-medium" style="color: var(--text-primary)">{{ pointer.title }}</span>
                  <span class="block text-xs mt-0.5" style="color: var(--text-muted)">{{ pointer.line }}</span>
                </span>
                <span class="settings-pointer-open">{{ pointer.open }}<IconChevronRight class="w-3.5 h-3.5" aria-hidden="true" /></span>
              </RouterLink>
            </li>
          </ul>
        </section>
        <fieldset :disabled="!!settingsLoadError || settingsLoading" class="settings-sections space-y-6 w-full min-w-0 border-0 p-0">
      <section v-show="sectionVisible('library')" id="library" class="settings-card rounded-xl p-6 space-y-5">
        <div class="settings-section-head">
          <h3 class="ui-section-heading text-lg font-semibold" style="color: var(--text-primary)">
            <IconLayout2 class="ui-section-icon" />
            {{ t("settings.library.library") }}
          </h3>
          <SettingsScopeMark :scope="sectionScope('library')" />
          <SettingsHelpLink page="Getting-Started" anchor="1-set-your-folders" />
        </div>

        <SettingRow data-settings-row="library-downloads-static-1" data-settings-bound v-show="settingsRowVisible('library-downloads-static-1')"
          layout="stacked" :label="t('settings.library.library_folders.label')" :data-keywords="searchWords('', 'settings.library.library_folders.label')"
          :help="t('settings.library.library_folders.help')"
          :save-state="foldersSave.state.value" :save-error="foldersSave.error.value" :save-retry="foldersSave.retry.value">
          <div class="space-y-3">
            <div v-for="path in libraryFolders" :key="path" class="settings-list-item rounded-lg p-3" style="border: 1px solid var(--border)">
              <div class="settings-list-name settings-list-name--path space-y-1">
                <PathText class="block font-mono text-sm" :path="path" />
                <div class="flex flex-wrap items-center gap-x-3 text-xs" style="color: var(--text-muted)">
                  <PathStatus class="settings-list-status" :path="path" kind="dir" />
                  <span>{{ folderFreeSpace(path) }}</span>
                </div>
              </div>
              <div class="settings-list-actions">
                <span v-if="path === libraryFolder" class="text-xs" style="color: var(--text-secondary)">{{ t("settings.library.library_folders.default") }}</span>
                <button v-else @click="libraryFolder = path; foldersSave.commit()" :disabled="!!settingsLoadError || settingsLoading" :aria-label="t('settings.library.library_folders.make_default', { path })" class="ui-card-btn">{{ t("settings.library.library_folders.make_default_button") }}</button>
                <button data-remove-folder :aria-label="t('settings.library.library_folders.remove', { path })" @click="removeLibraryFolder(path)" :disabled="!!settingsLoadError || settingsLoading || (path === libraryFolder && libraryFolders.length > 1)" :title="path === libraryFolder && libraryFolders.length > 1 ? t('settings.library.library_folders.choose_another_default_first') : t('settings.library.library_folders.remove_from_list')" class="ui-card-btn ui-card-btn--danger">{{ t("common.button.remove") }}</button>
              </div>
            </div>
            <p v-if="libraryFolders.length > 1" class="text-xs" style="color: var(--text-muted)">{{ t("settings.library.library_folders.choose_another_default_before_removing") }}</p>
            <button id="settings-add-folder" @click="browseLibraryFolder" :disabled="!!settingsLoadError || settingsLoading" class="ui-card-btn">
              <IconFolderOpen class="w-3.5 h-3.5" aria-hidden="true" />{{ t("settings.library.library_folders.add_library_folder") }}
            </button>
          </div>
        </SettingRow>

        <SettingRow data-settings-row="library-downloads-static-2" data-settings-bound v-show="settingsRowVisible('library-downloads-static-2')"
          layout="stacked" :label="t('settings.library.folder_pattern.label')" :data-keywords="searchWords('', 'settings.library.folder_pattern.label')" control-id="settings-folder-pattern"
          :save-state="patternSave.state.value" :save-error="patternSave.error.value" :save-retry="patternSave.retry.value">
          <template #help>
            <TText name="settings.library.folder_pattern.tokens_creator_title_version_engine"><template #code="{ text }"><code>{{ text }}</code></template><template #code2="{ text }"><code>{{ text }}</code></template><template #code3="{ text }"><code>{{ text }}</code></template><template #code4="{ text }"><code>{{ text }}</code></template></TText>
          </template>
          <input
            id="settings-folder-pattern"
            v-model="libraryFolderPattern"
            @blur="commitPattern()"
            @keydown.enter.prevent="commitPattern()"
            :disabled="!!settingsLoadError || settingsLoading"
            data-settings-field="libraryFolderPattern"
            type="text"
            class="settings-input w-full font-mono"
            :placeholder="DEFAULT_FOLDER_PATTERN"
            :aria-label="t('settings.library.folder_pattern.library_folder_pattern')"
            :aria-invalid="savedPatternError || patternSave.state.value === 'error' ? 'true' : undefined"
            :aria-describedby="savedPatternError ? 'settings-folder-pattern-problem' : undefined"
          />
          <p v-if="savedPatternError" id="settings-folder-pattern-problem" class="save-status-error mt-2" role="status">
            <IconAlertCircle class="w-3.5 h-3.5 shrink-0 mt-px" aria-hidden="true" />
            <span class="min-w-0">{{ savedPatternError }}</span>
          </p>
          <p class="text-xs font-mono break-all mt-2" style="color: var(--text-muted)">
            {{ t("settings.library.folder_pattern.example", { pattern_example: patternExample }) }}
          </p>
        </SettingRow>

        <SettingRow data-settings-row="general-static-2" data-settings-bound v-show="settingsRowVisible('general-static-2')"
          layout="stacked" :label="t('settings.library.play_statuses.label')" :data-keywords="searchWords('', 'settings.library.play_statuses.label')" control-id="settings-new-status"
          :help="t('settings.library.play_statuses.help')"
          :save-state="statusesSave.state.value" :save-error="statusesSave.error.value" :save-retry="statusesSave.retry.value">
          <div class="space-y-3">
            <div class="settings-field-line">
              <input
                id="settings-new-status"
                v-model="newStatus"
                data-draft
                @input="statusError = ''"
                :disabled="!!settingsLoadError || settingsLoading"
                @keydown.enter.prevent="addStatus"
                type="text"
                class="settings-input"
                :placeholder="t('settings.library.play_statuses.replay_later')"
                :aria-label="t('settings.library.play_statuses.custom_status_name')"
              />
              <button type="button" @click="addStatus" :disabled="!!settingsLoadError || settingsLoading" class="ui-card-btn">{{ t("settings.library.play_statuses.add_status") }}</button>
            </div>
            <p v-if="statusError" role="alert" class="save-status-error">{{ statusError }}</p>
            <div
              v-for="name in customStatuses"
              :key="name"
              class="ui-card-row settings-list-item"
            >
              <span class="settings-list-name text-sm" style="color: var(--text-primary)">{{ name }}</span>
              <button @click="removeStatus(name)" :disabled="!!settingsLoadError || settingsLoading" class="ui-card-btn ui-card-btn--danger" :aria-label="t('settings.library.play_statuses.remove_play_status', { name })">
                {{ t("common.button.remove") }}
              </button>
            </div>
          </div>
        </SettingRow>

        <SettingRow id="collections" data-settings-row="general-static-3" data-settings-bound :data-keywords="searchWords('settings.library.collections.keywords', 'settings.library.collections.label')" v-show="settingsRowVisible('general-static-3')"
          layout="stacked" :label="t('settings.library.collections.label')" control-id="settings-new-collection"
          :help="t('settings.library.collections.help')">
          <div class="space-y-4">
            <p v-if="collectionError" role="alert" class="save-status-error">{{ collectionError }}</p>

            <div class="space-y-2.5" role="group" aria-labelledby="settings-manual-collections-heading">
              <h4 id="settings-manual-collections-heading" class="text-xs font-semibold uppercase tracking-wider" style="color: var(--text-muted)">
                {{ t("settings.library.collections.manual") }}
              </h4>
              <div class="settings-field-line">
                <input
                  id="settings-new-collection"
                  v-model="newCollectionName"
                  data-draft
                  @keydown.enter.prevent="addCollection"
                  type="text"
                  class="settings-input"
                  :placeholder="t('settings.library.collections.short_games')"
                  :aria-label="t('settings.library.collections.new_collection_name')"
                />
                <button @click="addCollection" class="ui-card-btn">{{ t("settings.library.collections.add_collection") }}</button>
              </div>
              <p
                v-if="!collectionList.length"
                class="text-xs"
                style="color: var(--text-muted)"
              >
                {{ t("settings.library.collections.no_manual_collections_yet") }}
              </p>
              <div
                v-for="(name, index) in collectionList"
                :key="`manual:${name}`"
                data-collection-row="manual"
                class="ui-card-row settings-list-item"
              >
                <form
                  v-if="renamingCollection?.kind === 'manual' && renamingCollection.name === name"
                  class="settings-field-line w-full"
                  @submit.prevent="commitCollectionRename"
                >
                  <input
                    v-model="renameCollectionDraft"
                    type="text"
                    class="settings-input"
                    :aria-label="t('settings.library.collections.rename', { name })"
                    @keydown.escape.prevent="cancelCollectionRename"
                  />
                  <button type="submit" class="ui-card-btn ui-card-btn--primary" :title="t('settings.library.collections.save_the_new_name')">{{ t("common.button.save") }}</button>
                  <button type="button" class="ui-card-btn" :aria-label="t('settings.library.collections.cancel_rename')" @click="cancelCollectionRename">{{ t("common.button.cancel") }}</button>
                </form>
                <template v-else>
                  <span class="settings-list-name text-sm" style="color: var(--text-primary)">{{ name }}</span>
                  <div class="settings-list-actions">
                    <button
                      class="ui-card-btn settings-icon-btn"
                      :disabled="index === 0"
                      :aria-label="t('settings.library.collections.move_up', { name })"
                      :title="t('common.button.move_up')"
                      data-collection-move="-1"
                      @click="moveCollection(name, -1)"
                    >
                      <IconArrowUp class="w-3.5 h-3.5" aria-hidden="true" />
                    </button>
                    <button
                      class="ui-card-btn settings-icon-btn"
                      :disabled="index === collectionList.length - 1"
                      :aria-label="t('settings.library.collections.move_down', { name })"
                      :title="t('common.button.move_down')"
                      data-collection-move="1"
                      @click="moveCollection(name, 1)"
                    >
                      <IconArrowDown class="w-3.5 h-3.5" aria-hidden="true" />
                    </button>
                    <button class="ui-card-btn" data-collection-rename :aria-label="t('settings.library.collections.rename', { name })" @click="startCollectionRename(name, 'manual')">{{ t("common.button.rename") }}</button>
                    <button class="ui-card-btn ui-card-btn--danger" :aria-label="t('settings.library.collections.remove_collection', { name })" data-collection-remove @click="removeCollection(name)">
                      {{ t("common.button.remove") }}
                    </button>
                  </div>
                </template>
              </div>
              <div class="space-y-1">
                <div class="flex items-center justify-between gap-2">
                  <label for="settings-new-game-collection" class="settings-field-label">{{ t("settings.library.collections.add_new_games") }}</label>
                  <FieldSaveFeedback part="status" :state="newGameCollectionStatus.state.value" :error="newGameCollectionStatus.error.value" />
                </div>
                <select id="settings-new-game-collection" data-saves-itself class="settings-input w-full" :value="newGameCollection"
                  :aria-invalid="newGameCollectionStatus.error.value ? 'true' : undefined" aria-describedby="settings-new-game-collection-help"
                  :disabled="!!settingsLoadError || settingsLoading" @change="saveNewGameCollection">
                  <option value="">{{ t("settings.library.collections.none") }}</option>
                  <option v-for="name in collectionList" :key="name" :value="name">{{ name }}</option>
                </select>
                <p id="settings-new-game-collection-help" class="text-xs" style="color: var(--text-muted)">{{ t("settings.library.collections.every_game_you_add_goes") }}</p>
                <FieldSaveFeedback part="error" :state="newGameCollectionStatus.state.value" :error="newGameCollectionStatus.error.value" :retry="newGameCollectionStatus.retry.value" :subject="t('settings.library.collections.add_new_games')" />
              </div>
            </div>

            <div class="space-y-2.5 pt-2" style="border-top: 1px solid var(--border)" role="group" aria-labelledby="settings-smart-collections-heading">
              <h4 id="settings-smart-collections-heading" class="text-xs font-semibold uppercase tracking-wider" style="color: var(--text-muted)">
                {{ t("settings.library.collections.smart") }}
              </h4>
              <p
                v-if="!smartCollectionList.length"
                class="text-xs"
                style="color: var(--text-muted)"
              >
                {{ t("settings.library.collections.no_smart_collections_yet_save") }}
              </p>
              <div
                v-for="(preset, index) in smartCollectionList"
                :key="`smart:${preset.name}`"
                data-collection-row="smart"
                class="ui-card-row settings-list-item"
              >
                <form
                  v-if="renamingCollection?.kind === 'smart' && renamingCollection.name === preset.name"
                  class="settings-field-line w-full"
                  @submit.prevent="commitCollectionRename"
                >
                  <input
                    v-model="renameCollectionDraft"
                    type="text"
                    class="settings-input"
                    :aria-label="t('settings.library.collections.rename_smart_collection', { preset: preset.name })"
                    @keydown.escape.prevent="cancelCollectionRename"
                  />
                  <button type="submit" class="ui-card-btn ui-card-btn--primary" :title="t('settings.library.collections.save_the_new_name')">{{ t("common.button.save") }}</button>
                  <button type="button" class="ui-card-btn" :aria-label="t('settings.library.collections.cancel_rename')" @click="cancelCollectionRename">{{ t("common.button.cancel") }}</button>
                </form>
                <template v-else>
                  <span class="settings-list-name flex items-start gap-2 text-sm" style="color: var(--text-primary)">
                    <IconSparkles class="w-3.5 h-3.5 shrink-0 mt-[0.1875rem]" style="color: var(--brand)" aria-hidden="true" />
                    <span class="min-w-0">{{ preset.name }}</span>
                  </span>
                  <div class="settings-list-actions">
                    <button
                      class="ui-card-btn settings-icon-btn"
                      :disabled="index === 0"
                      :aria-label="t('settings.library.collections.move_smart_collection_up', { preset: preset.name })"
                      :title="t('common.button.move_up')"
                      data-collection-move="-1"
                      @click="moveSmartCollection(preset.name, -1)"
                    >
                      <IconArrowUp class="w-3.5 h-3.5" aria-hidden="true" />
                    </button>
                    <button
                      class="ui-card-btn settings-icon-btn"
                      :disabled="index === smartCollectionList.length - 1"
                      :aria-label="t('settings.library.collections.move_smart_collection_down', { preset: preset.name })"
                      :title="t('common.button.move_down')"
                      data-collection-move="1"
                      @click="moveSmartCollection(preset.name, 1)"
                    >
                      <IconArrowDown class="w-3.5 h-3.5" aria-hidden="true" />
                    </button>
                    <button class="ui-card-btn" data-collection-rename :aria-label="t('settings.library.collections.rename_smart_collection', { preset: preset.name })" @click="startCollectionRename(preset.name, 'smart')">{{ t("common.button.rename") }}</button>
                    <button
                      class="ui-card-btn ui-card-btn--danger"
                      :aria-label="t('settings.library.collections.remove_smart_collection', { preset: preset.name })"
                      data-collection-remove
                      @click="removeSmartCollection(preset.name)"
                    >
                      {{ t("common.button.remove") }}
                    </button>
                  </div>
                </template>
              </div>
            </div>
          </div>
        </SettingRow>

        <SettingRow data-settings-row="general-static-1" data-settings-bound v-show="settingsRowVisible('general-static-1')"
          :label="t('settings.library.save_backups_to_keep.label')" :data-keywords="searchWords('', 'settings.library.save_backups_to_keep.label')" control-id="save-backup-keep"
          :help="t('settings.library.save_backups_to_keep.help')"
          :save-state="keepStatus.state.value" :save-error="keepStatus.error.value" :save-retry="keepStatus.retry.value">
          <select
            id="save-backup-keep" ref="keepSelect"
            :value="keepChoice"
            :disabled="savingKeep"
            @change="onKeepChoice"
            class="settings-input"
          >
            <option value="all">{{ t("settings.library.save_backups_to_keep.keep_all") }}</option>
            <option v-for="count in KEEP_PRESETS" :key="count" :value="String(count)">
              {{ t("settings.library.save_backups_to_keep.newest", { number: formatFixed(count) }) }}
            </option>
            <option value="custom">{{ t("settings.library.save_backups_to_keep.custom") }}</option>
          </select>
          <input
            v-if="keepChoice === 'custom'"
            ref="keepInput"
            v-model="keepCustom"
            type="text"
            inputmode="numeric"
            placeholder="1–99"
            :disabled="savingKeep"
            :aria-invalid="keepInvalid"
            :aria-describedby="keepInvalid ? 'keep-error' : undefined"
            @input="keepInvalid = false; keepStatus.clear()"
            @blur="onKeepCustom"
            @keydown.enter.prevent="onKeepCustom"
            @keydown.esc.stop.prevent="cancelKeep"
            class="settings-input w-20"
            :aria-label="t('settings.library.save_backups_to_keep.number_of_save_backups')"
          />
          <button v-if="keepInvalid || (keepChoice === 'custom' && keepStatus.state.value === 'error')"
            type="button" ref="keepCancel" class="ui-card-btn" :aria-label="t('settings.library.save_backups_to_keep.cancel_save_backups_to_keep')" @click="cancelKeep">{{ t("common.button.cancel") }}</button>
          <template v-if="keepInvalid" #after>
            <p id="keep-error" data-save-error role="alert" class="save-status-error">
              {{ savedKeep === 'all' ? t("settings.library.save_backups_to_keep.enter_a_whole_number") : t("settings.library.save_backups_to_keep.enter_a_whole_number_from_1_to_99", { saved_keep: savedKeep }) }}
            </p>
          </template>
        </SettingRow>

        <AutoSaveBackupSettings />

        <SettingRow
          data-settings-row="general-backup-saves-version-switch"
          data-settings-bound
          :data-keywords="searchWords('settings.general_backup_saves_version_switch.keywords', 'settings.general_backup_saves_version_switch.label')"
          v-show="settingsRowVisible('general-backup-saves-version-switch')"
          :label="t('settings.general_backup_saves_version_switch.label')"
          control-id="backup-saves-on-version-switch"
          :help="t('settings.general_backup_saves_version_switch.help')"
          :save-state="backupOnSwitchStatus.state.value"
          :save-error="backupOnSwitchStatus.error.value" :save-retry="backupOnSwitchStatus.retry.value"
        >
          <label class="relative inline-flex items-center cursor-pointer shrink-0">
            <input
              id="backup-saves-on-version-switch"
              type="checkbox"
              role="switch"
              :checked="backupSavesOnVersionSwitch"
              @change="saveBackupSavesOnVersionSwitch"
              class="sr-only peer"
              :aria-label="t('settings.general_backup_saves_version_switch.back_up_saves_before')"
            />
            <div class="ui-toggle"></div>
          </label>
        </SettingRow>

        <SaveBackupFolderSetting />

        <SettingRow
          data-settings-row="general-update-old-version"
          data-settings-bound
          :data-keywords="searchWords('settings.general_update_old_version.keywords', 'settings.general_update_old_version.label')"
          v-show="settingsRowVisible('general-update-old-version')"
          :label="t('settings.general_update_old_version.label')"
          control-id="update-old-version"
          :help="t('settings.general_update_old_version.help')"
          :save-state="updateOldVersionStatus.state.value"
          :save-error="updateOldVersionStatus.error.value"
          :save-retry="updateOldVersionStatus.retry.value"
        >
          <select
            id="update-old-version"
            :value="updateOldVersion"
            :disabled="savingUpdateOldVersion"
            @change="onUpdateOldVersionChange"
            class="settings-input"
          >
            <option value="remove">{{ t("settings.general_update_old_version.remove") }}</option>
            <option value="try">{{ t("settings.general_update_old_version.keep_it_until_ive_tried") }}</option>
            <option value="keep">{{ t("settings.general_update_old_version.keep_it_as_a_previous") }}</option>
          </select>
        </SettingRow>

        <SettingRow
          data-settings-row="general-previous-versions-keep"
          data-settings-bound
          :data-keywords="searchWords('settings.general_previous_versions_keep.keywords', 'settings.general_previous_versions_keep.label')"
          v-show="settingsRowVisible('general-previous-versions-keep')"
          :label="t('settings.general_previous_versions_keep.label')"
          control-id="previous-versions-keep"
          :help="t('settings.general_previous_versions_keep.help')"
          :save-state="prevKeepStatus.state.value"
          :save-error="prevKeepStatus.error.value" :save-retry="prevKeepStatus.retry.value"
        >
          <select
            id="previous-versions-keep"
            ref="prevKeepSelect"
            :value="prevKeepChoice"
            :disabled="savingPrevKeep"
            @change="onPrevKeepChoice"
            class="settings-input"
          >
            <option value="all">{{ t("settings.general_previous_versions_keep.keep_all") }}</option>
            <option v-for="count in PREV_VERSIONS_PRESETS" :key="count" :value="String(count)">
              {{ count }}
            </option>
            <option value="custom">{{ t("settings.general_previous_versions_keep.custom") }}</option>
          </select>
          <input
            v-if="prevKeepChoice === 'custom'"
            ref="prevKeepInput"
            v-model="prevKeepCustom"
            type="text"
            inputmode="numeric"
            placeholder="1–99"
            :disabled="savingPrevKeep"
            :aria-invalid="prevKeepInvalid"
            :aria-describedby="prevKeepInvalid ? 'prev-keep-error' : undefined"
            @input="prevKeepInvalid = false; prevKeepStatus.clear()"
            @blur="onPrevKeepCustom"
            @keydown.enter.prevent="onPrevKeepCustom"
            @keydown.esc.stop.prevent="cancelPrevKeep"
            class="settings-input w-20"
            :aria-label="t('settings.general_previous_versions_keep.number_of_previous_versions')"
          />
          <button
            v-if="prevKeepInvalid || (prevKeepChoice === 'custom' && prevKeepStatus.state.value === 'error')"
            type="button"
            ref="prevKeepCancel"
            class="ui-card-btn"
            :aria-label="t('settings.general_previous_versions_keep.cancel_previous_versions_to_keep')"
            @click="cancelPrevKeep"
          >
            {{ t("common.button.cancel") }}
          </button>
          <template v-if="prevKeepInvalid" #after>
            <p id="prev-keep-error" data-save-error role="alert" class="save-status-error">
              {{ savedPrevKeep === 'all' ? t("settings.general_previous_versions_keep.enter_a_whole_number") : t("settings.general_previous_versions_keep.enter_a_whole_number_from_1_to_99", { saved_prev_keep: savedPrevKeep }) }}
            </p>
          </template>
        </SettingRow>

        <SettingRow
          data-settings-row="library-downloads-storage-recount"
          data-settings-bound
          :data-keywords="searchWords('settings.library_downloads_storage_recount.keywords', 'settings.library_downloads_storage_recount.label')"
          v-show="settingsRowVisible('library-downloads-storage-recount')"
          :label="t('settings.library_downloads_storage_recount.label')" control-id="settings-storage-recount"
          :help="t('settings.library_downloads_storage_recount.help')"
          :save-state="storageRecountSave.state.value" :save-error="storageRecountSave.error.value" :save-retry="storageRecountSave.retry.value"
        >
          <label class="relative inline-flex items-center cursor-pointer shrink-0">
            <input
              id="settings-storage-recount"
              type="checkbox"
              role="switch"
              v-model="storageRecountAfterChanges"
              @change="storageRecountSave.commit()"
              :disabled="!!settingsLoadError || settingsLoading"
              class="sr-only peer"
              :aria-label="t('settings.library_downloads_storage_recount.count_a_games_size_again')"
            />
            <div class="ui-toggle"></div>
          </label>
        </SettingRow>

        <SettingRow id="stats" data-settings-row="general-stats" data-settings-bound
          :data-keywords="searchWords('settings.general_stats.keywords', 'settings.general_stats.label')"
          v-show="settingsRowVisible('general-stats')"
          :label="t('settings.general_stats.label')" control-id="settings-stats"
          :help="t('settings.general_stats.help')"
          :save-state="statsStatus.state.value" :save-error="statsStatus.error.value" :save-retry="statsStatus.retry.value">
          <label class="relative inline-flex items-center cursor-pointer shrink-0">
            <input
              id="settings-stats"
              type="checkbox"
              role="switch"
              :checked="statsEnabled"
              :disabled="settingsLoading || !!settingsLoadError || statsBusy"
              class="sr-only peer"
              :aria-label="t('settings.general_stats.stats')"
              @change="changeStats"
            />
            <div class="ui-toggle"></div>
          </label>
        </SettingRow>
      </section>

      <section v-show="sectionVisible('downloads')" id="downloads" class="settings-card rounded-xl p-6 space-y-5">
        <div class="settings-section-head">
          <h3 class="ui-section-heading text-lg font-semibold" style="color: var(--text-primary)">
            <IconDownload class="ui-section-icon" />
            {{ t("settings.downloads.downloads") }}
          </h3>
          <SettingsScopeMark :scope="sectionScope('downloads')" />
          <SettingsHelpLink page="Downloads" anchor="download-settings" />
        </div>

        <SettingRow data-settings-row="library-downloads-static-3" data-settings-bound v-show="settingsRowVisible('library-downloads-static-3')"
          layout="stacked" :label="t('settings.downloads.browser_downloads_folder.label')" :data-keywords="searchWords('', 'settings.downloads.browser_downloads_folder.label')" control-id="settings-downloads-folder"
          :help="t('settings.downloads.browser_downloads_folder.help')"
          :save-state="downloadsSave.state.value" :save-error="downloadsSave.error.value" :save-retry="downloadsSave.retry.value">
          <div class="settings-field-line">
            <input
              id="settings-downloads-folder"
              v-model="downloadsFolder"
              @blur="downloadsSave.commit()"
              @keydown.enter.prevent="downloadsSave.commit()"
              :disabled="!!settingsLoadError || settingsLoading"
              data-settings-field="downloadsFolder"
              type="text"
              class="settings-input font-mono"
              :placeholder="EXAMPLES.downloads"
              :aria-label="t('settings.downloads.browser_downloads_folder.browser_downloads_folder')"
            />
            <button @click="browseDownloadsFolder" :aria-label="t('settings.downloads.browser_downloads_folder.browse_for_the_browser_downloads')" :disabled="!!settingsLoadError || settingsLoading" class="ui-card-btn">
              <IconFolderOpen class="w-3.5 h-3.5" aria-hidden="true" />{{ t("common.button.browse") }}
            </button>
          </div>
          <PathStatus :path="downloadsFolder" kind="dir" />
        </SettingRow>

        <SettingRow id="in-app-download-folder" data-settings-row="in-app-download-folder" :data-keywords="searchWords('settings.in_app_download_folder.keywords', 'settings.in_app_download_folder.label')" data-settings-bound v-show="settingsRowVisible('in-app-download-folder')"
          layout="stacked" :label="t('settings.in_app_download_folder.label')" control-id="settings-in-app-download-folder"
          :help="t('settings.in_app_download_folder.help')"
          :save-state="inAppDownloadsSave.state.value" :save-error="inAppDownloadsSave.error.value" :save-retry="inAppDownloadsSave.retry.value">
          <div class="settings-field-line">
            <input
              id="settings-in-app-download-folder"
              v-model="inAppDownloadFolder"
              @blur="inAppDownloadsSave.commit()"
              @keydown.enter.prevent="inAppDownloadsSave.commit()"
              :disabled="!!settingsLoadError || settingsLoading"
              data-settings-field="inAppDownloadFolder"
              type="text"
              class="settings-input font-mono"
              :placeholder="t('settings.in_app_download_folder.auto')"
              :aria-label="t('settings.in_app_download_folder.in_app_download_folder')"
            />
            <button @click="browseInAppDownloadFolder" :aria-label="t('settings.in_app_download_folder.browse_for_the_in_app')" :disabled="!!settingsLoadError || settingsLoading" class="ui-card-btn">
              <IconFolderOpen class="w-3.5 h-3.5" aria-hidden="true" />{{ t("common.button.browse") }}
            </button>
          </div>
          <PathStatus :path="inAppDownloadFolder" kind="dir" />
        </SettingRow>

        <SettingRow data-settings-row="library-downloads-static-4" data-settings-bound v-show="settingsRowVisible('library-downloads-static-4')"
          :label="t('settings.downloads.detect_downloaded_updates.label')" :data-keywords="searchWords('', 'settings.downloads.detect_downloaded_updates.label')" control-id="settings-detect-downloads"
          :help="t('settings.downloads.detect_downloaded_updates.help')"
          :save-state="detectionSave.state.value" :save-error="detectionSave.error.value" :save-retry="detectionSave.retry.value">
          <label class="relative inline-flex items-center cursor-pointer shrink-0">
            <input
              id="settings-detect-downloads"
              type="checkbox"
              role="switch"
              v-model="downloadDetectionEnabled"
              @change="detectionSave.commit()"
              :disabled="!!settingsLoadError || settingsLoading"
              class="sr-only peer"
              :aria-label="t('settings.downloads.detect_downloaded_updates.detect_downloaded_updates')"
            />
            <div class="ui-toggle"></div>
          </label>
        </SettingRow>

        <SettingRow data-settings-row="library-downloads-queue" :data-keywords="searchWords('settings.library_downloads_queue.keywords', 'settings.library_downloads_queue.label')" data-settings-bound v-show="settingsRowVisible('library-downloads-queue')" data-testid="settings-download-queue"
          layout="stacked" :label="t('settings.library_downloads_queue.label')"
          :help="t('settings.library_downloads_queue.help')">
          <div class="space-y-3">
            <div class="grid gap-3 sm:grid-cols-2">
              <div class="space-y-1">
                <div class="flex items-center justify-between gap-2">
                  <label for="settings-download-limit" class="settings-field-label">{{ t("settings.library_downloads_queue.speed_limit_ki_b_s") }}</label>
                  <FieldSaveFeedback part="status" :state="limitSave.state.value" :error="limitSave.error.value" />
                </div>
                <input id="settings-download-limit" data-saves-itself :aria-invalid="limitSave.error.value ? 'true' : undefined" v-model.number="downloadLimitKib" type="number" min="0" step="64" class="settings-input w-full" aria-describedby="settings-download-limit-size" :disabled="!!settingsLoadError || settingsLoading" @change="downloadLimitKib = clampLimitKib(downloadLimitKib); limitSave.commit()" />
                <p id="settings-download-limit-size" class="text-xs" style="color: var(--text-muted)" data-testid="settings-download-limit-size">{{ t("settings.library_downloads_queue.1024_ki_b_s", { size: limitInMebibytes(downloadLimitKib) }) }}</p>
                <FieldSaveFeedback part="error" :state="limitSave.state.value" :error="limitSave.error.value" :retry="limitSave.retry.value" :subject="t('settings.library_downloads_queue.speed_limit')" />
              </div>
              <div class="space-y-1">
                <div class="flex items-center justify-between gap-2">
                  <label for="settings-download-slots" class="settings-field-label">{{ t("settings.library_downloads_queue.downloads_at_the_same_time") }}</label>
                  <FieldSaveFeedback part="status" :state="slotsSave.state.value" :error="slotsSave.error.value" />
                </div>
                <select id="settings-download-slots" data-saves-itself :aria-invalid="slotsSave.error.value ? 'true' : undefined" v-model.number="downloadMaxActive" class="settings-input w-full" :disabled="!!settingsLoadError || settingsLoading" @change="slotsSave.commit()">
                  <option v-for="count in MAX_ACTIVE_DOWNLOADS" :key="count" :value="count">{{ count }}</option>
                </select>
                <FieldSaveFeedback part="error" :state="slotsSave.state.value" :error="slotsSave.error.value" :retry="slotsSave.retry.value" :subject="t('settings.library_downloads_queue.downloads_at_the_same_time')" />
              </div>
            </div>
            <div class="space-y-1">
              <label class="settings-switch-line">
                <span class="text-sm" style="color: var(--text-primary)">{{ t("settings.library_downloads_queue.pause_downloads_while_a_game") }}</span>
                <span class="flex items-center gap-3">
                  <FieldSaveFeedback part="status" class="save-status-slot" :state="playingSave.state.value" :error="playingSave.error.value" />
                  <span class="relative inline-flex">
                    <input v-model="downloadPauseWhilePlaying" data-saves-itself type="checkbox" role="switch" class="sr-only peer" :aria-label="t('settings.library_downloads_queue.pause_downloads_while_a_game')" :aria-invalid="playingSave.error.value ? 'true' : undefined" :disabled="!!settingsLoadError || settingsLoading" @change="playingSave.commit()" />
                    <span class="ui-toggle"></span>
                  </span>
                </span>
              </label>
              <FieldSaveFeedback part="error" :state="playingSave.state.value" :error="playingSave.error.value" :retry="playingSave.retry.value" :subject="t('settings.library_downloads_queue.pause_downloads_while_a_game')" />
            </div>
            <div class="space-y-1">
              <label class="settings-switch-line">
                <span class="text-sm" style="color: var(--text-primary)">{{ t("settings.library_downloads_queue.pause_downloads_on_battery_power") }}</span>
                <span class="flex items-center gap-3">
                  <FieldSaveFeedback part="status" class="save-status-slot" :state="batterySave.state.value" :error="batterySave.error.value" />
                  <span class="relative inline-flex">
                    <input v-model="downloadPauseOnBattery" data-saves-itself type="checkbox" role="switch" class="sr-only peer" :aria-label="t('settings.library_downloads_queue.pause_downloads_on_battery_power')" :aria-invalid="batterySave.error.value ? 'true' : undefined" :disabled="!!settingsLoadError || settingsLoading" @change="batterySave.commit()" />
                    <span class="ui-toggle"></span>
                  </span>
                </span>
              </label>
              <FieldSaveFeedback part="error" :state="batterySave.state.value" :error="batterySave.error.value" :retry="batterySave.retry.value" :subject="t('settings.library_downloads_queue.pause_downloads_on_battery_power')" />
            </div>
          </div>
        </SettingRow>

        <SettingRow data-settings-row="downloads-notifications" data-settings-bound :data-keywords="searchWords('settings.downloads_notifications.keywords', 'settings.downloads_notifications.label')"
          v-show="settingsRowVisible('downloads-notifications')"
          :label="t('settings.downloads_notifications.label')" control-id="settings-download-notifications"
          :help="t('settings.downloads_notifications.help')"
          :save-state="downloadNotificationsStatus.state.value" :save-error="downloadNotificationsStatus.error.value" :save-retry="downloadNotificationsStatus.retry.value">
          <label class="relative inline-flex items-center cursor-pointer shrink-0">
            <input id="settings-download-notifications" type="checkbox" role="switch" class="sr-only peer" :aria-label="t('settings.downloads_notifications.download_notifications')"
              :checked="downloadNotifications" :disabled="!!settingsLoadError || settingsLoading" @change="saveDownloadNotifications" />
            <div class="ui-toggle"></div>
          </label>
        </SettingRow>

        <SettingRow data-settings-row="downloads-keep-awake" data-settings-bound :data-keywords="searchWords('settings.downloads_keep_awake.keywords', 'settings.downloads_keep_awake.label')"
          v-show="settingsRowVisible('downloads-keep-awake')"
          :label="t('settings.downloads_keep_awake.label')" control-id="settings-keep-awake"
          :help="t('settings.downloads_keep_awake.help')"
          :save-state="keepAwakeStatus.state.value" :save-error="keepAwakeStatus.error.value" :save-retry="keepAwakeStatus.retry.value">
          <label class="relative inline-flex items-center cursor-pointer shrink-0">
            <input id="settings-keep-awake" type="checkbox" role="switch" class="sr-only peer" :aria-label="t('settings.downloads_keep_awake.keep_the_computer_awake_while')"
              :checked="keepAwakeDownloads" :disabled="!!settingsLoadError || settingsLoading" @change="saveKeepAwakeDownloads" />
            <div class="ui-toggle"></div>
          </label>
        </SettingRow>

        <DownloadSourceSettings />

        <FileHostAccounts />

        <TorrentSettings />
      </section>

      <section v-show="sectionVisible('running-games')" id="running-games" class="settings-card rounded-xl p-6 space-y-5">
        <div class="settings-section-head">
          <h3 class="ui-section-heading text-lg font-semibold" style="color: var(--text-primary)">
            <IconPlayerPlay class="ui-section-icon" />
            {{ t("settings.running_games.running_games") }}
          </h3>
          <SettingsScopeMark :scope="sectionScope('running-games')" />
          <SettingsHelpLink page="Launching-Games" />
        </div>

        <RunningGamesReadiness v-if="supportsLinuxRuntimes || launchBlocked" data-settings-row="running-games-readiness" data-settings-bound
          :data-keywords="searchWords('settings.running_games_readiness.keywords')"
          v-show="settingsRowVisible('running-games-readiness')"
          :blocked="launchBlocked" :windows="supportsLinuxRuntimes ? windowsSetup : null" :optional="supportsLinuxRuntimes ? optionalTools : null" @go="goToSetup" />

        <SettingsGroup id="wine-proton" :title="t('settings.wine_proton.title')" :summary="runnerSummary" :attention="windowsSetup.action?.target === 'wine-proton'" v-if="supportsLinuxRuntimes" :data-keywords="searchWords('settings.wine_proton.keywords', 'settings.wine_proton.title')">
          <template #description>{{ t("settings.wine_proton.windows_games_run_in_wine") }}</template>
          <template #actions><SettingsHelpLink page="Launching-Games" anchor="wine-and-proton-linux" /></template>
          <RunnerSetting ref="runnerSetting" data-settings-row="wine-proton-static-2" data-settings-bound
            :data-keywords="searchWords('settings.running_games.keywords')"
            v-show="settingsRowVisible('wine-proton-static-2')"
            :value="protonPath" :runners="runnersLoaded ? availableRunners : null" :disabled="!!settingsLoadError || settingsLoading"
            :save-state="protonSave.state.value" :save-error="protonSave.error.value" :save-retry="protonSave.retry.value"
            @change="chooseRunner">
            <div class="mt-3 flex flex-wrap items-center gap-x-3 gap-y-2">
              <button ref="protonButton" type="button" @click="downloadProton" :disabled="downloadingProton" class="ui-card-btn shrink-0">
                <IconLoader2 v-if="downloadingProton" class="w-3.5 h-3.5 animate-spin" aria-hidden="true" />
                <IconDownloadFilled v-else class="w-3.5 h-3.5" aria-hidden="true" />
                {{ downloadingProton ? t("settings.running_games.downloading_ge_proton") : t("settings.running_games.download_ge_proton_and_set") }}
              </button>
              <button v-if="protonDownload" type="button" class="ui-card-btn shrink-0" :aria-label="t('settings.running_games.cancel_ge_proton_download')" :aria-disabled="canCancelProton ? undefined : 'true'" @click="cancelProton">{{ t("common.button.cancel") }}</button>
              <p v-if="!protonDownload" class="text-xs flex-1 basis-56" style="color: var(--text-muted)">
                {{ t("settings.running_games.gets_the_newest_build") }}
              </p>
            </div>
            <div v-if="protonDownload" class="mt-3 space-y-1.5" role="status">
              <div class="flex justify-between gap-3 text-xs" style="color: var(--text-secondary)">
                <span v-if="protonDownload.cancelling">{{ t("settings.running_games.cancelling") }}</span>
                <span v-else>{{ t("settings.running_games.it_keeps_downloading", { stage: protonDownload.stage }) }}</span>
                <span v-if="protonDownload.total" class="font-mono">
                  {{ formatSize(protonDownload.done) }} / {{ formatSize(protonDownload.total) }}
                </span>
                <span v-else-if="protonDownload.done" class="font-mono">
                  {{ formatSize(protonDownload.done) }}
                </span>
              </div>
              <div class="w-full rounded-(--radius-full) h-1.5 overflow-hidden" style="background: var(--bg-raised)">
                <div
                  class="h-1.5 rounded-(--radius-full) transition-all duration-300"
                  :class="{ 'animate-pulse': !protonDownload.total }"
                  style="background: var(--brand)"
                  :style="{
                    width: protonDownload.total
                      ? (protonDownload.done / protonDownload.total) * 100 + '%'
                      : '100%',
                  }"
                ></div>
              </div>
            </div>
            <p v-if="protonNote" class="text-xs mt-2" style="color: var(--text-secondary)" role="status">{{ protonNote }}</p>
            <p v-if="protonError" class="copyable-feedback save-status-error mt-2" role="alert">
              {{ protonError }}
            </p>
          </RunnerSetting>

          <SettingRow data-settings-row="wine-proton-static-3" data-settings-bound v-show="settingsRowVisible('wine-proton-static-3')" v-if="supportsLinuxRuntimes"
            layout="stacked" :label="t('settings.running_games.default_wine_prefix_path.label')" :data-keywords="searchWords('', 'settings.running_games.default_wine_prefix_path.label')" control-id="settings-prefix-path"
            :help="(!prefixPath.trim() && installPrefix ? t('settings.running_games.default_wine_prefix_path.help', { install_prefix: installPrefix }) : t('settings.running_games.default_wine_prefix_path.wine_prefix_is_a_folder'))"
            :save-state="prefixSave.state.value" :save-error="prefixSave.error.value" :save-retry="prefixSave.retry.value">
            <div class="settings-field-line">
              <input
                id="settings-prefix-path"
                v-model="prefixPath"
                @blur="prefixSave.commit()"
                @keydown.enter.prevent="prefixSave.commit()"
                :disabled="!!settingsLoadError || settingsLoading"
                data-settings-field="prefixPath"
                type="text"
                :placeholder="t('settings.running_games.default_wine_prefix_path.auto')"
                class="settings-input"
              />
              <button @click="browsePrefix" :aria-label="t('settings.running_games.default_wine_prefix_path.browse_for_the_default_wine')" :disabled="!!settingsLoadError || settingsLoading" class="ui-card-btn">
                <IconFolderOpen class="w-3.5 h-3.5" aria-hidden="true" />
                {{ t("common.button.browse") }}
              </button>
            </div>
            <PathStatus :path="prefixPath" kind="dir" />
          </SettingRow>

          <SettingRow data-settings-row="wine-proton-static-4" data-settings-bound v-show="settingsRowVisible('wine-proton-static-4')" v-if="supportsLinuxRuntimes"
            :label="t('settings.running_games.prefix_tools.label')" :data-keywords="searchWords('', 'settings.running_games.prefix_tools.label')" :help="t('settings.running_games.prefix_tools.help')">
            <div class="flex flex-wrap gap-2">
              <button class="ui-card-btn" @click="openPrefixTool('winecfg')">{{ t("settings.running_games.prefix_tools.winecfg") }}</button>
              <button class="ui-card-btn" @click="openPrefixTool('winetricks')">{{ t("settings.running_games.prefix_tools.winetricks") }}</button>
            </div>
          </SettingRow>
        </SettingsGroup>

        <UmuSettings v-if="supportsLinuxRuntimes" ref="umuSettings" :data-keywords="searchWords('settings.umu.keywords', 'settings.umu.title')"
          :required="windowsSetup.usesProton" @status="umuReadiness = $event" />

        <LocaleEmulatorSettings v-if="platformCapabilities.platform === 'windows'" />

        <SettingsGroup id="tools" :title="t('settings.tools.title')" :data-keywords="searchWords('', 'settings.tools.title')" :summary="engineSummary">
          <template v-if="supportsLinuxRuntimes" #description>{{ t("settings.tools.all_optional_winetricks_rtp") }}</template>
          <template #actions><SettingsHelpLink page="Launching-Games" anchor="runtime-installers" /></template>
          <SettingRow data-settings-row="wine-proton-static-5" :data-keywords="searchWords('settings.running_games.rpgmaker_linux_runner.keywords', 'settings.running_games.rpgmaker_linux_runner.label')" data-settings-bound v-show="settingsRowVisible('wine-proton-static-5')" v-if="platformCapabilities.rpgmaker_linux"
            layout="stacked" :label="t('settings.running_games.rpgmaker_linux_runner.label')" control-id="settings-rpgm-path"
            :help="t('settings.running_games.rpgmaker_linux_runner.help')"
            :save-state="runnerSave.state.value" :save-error="runnerSave.error.value" :save-retry="runnerSave.retry.value">
            <template #actions>
              <button type="button" @click="openRpgmakerLinuxRepo" class="ui-card-btn shrink-0">
                <IconExternalLink class="w-3.5 h-3.5" aria-hidden="true" />{{ t("settings.running_games.rpgmaker_linux_runner.open_github") }}
              </button>
            </template>
            <div class="flex flex-col gap-3">
              <div class="settings-field-line">
                <input
                  id="settings-rpgm-path"
                  v-model="rpgmakerLinuxRunnerPath"
                  @blur="runnerSave.commit()"
                  @keydown.enter.prevent="runnerSave.commit()"
                  :disabled="!!settingsLoadError || settingsLoading"
                  data-settings-field="rpgmakerLinuxRunnerPath"
                  type="text"
                  :placeholder="t('settings.running_games.rpgmaker_linux_runner.auto')"
                  class="settings-input"
                />
                <button @click="browseRpgmakerLinuxRunner" :aria-label="t('settings.running_games.rpgmaker_linux_runner.browse_for_the_rpgmaker_linux')" :disabled="!!settingsLoadError || settingsLoading" class="ui-card-btn">
                  <IconFolderOpen class="w-3.5 h-3.5" aria-hidden="true" />
                  {{ t("common.button.browse") }}
                </button>
              </div>
              <PathStatus :path="rpgmakerLinuxRunnerPath" kind="runner" />

              <p
                class="copyable-feedback text-xs"
                :style="{ color: rpgmakerLinuxRunnerAvailable ? 'var(--success-text)' : rpgmakerRunnerOptional ? 'var(--text-muted)' : 'var(--warning-text)' }"
              >
                {{ rpgmakerRunnerOptional ? t("settings.running_games.rpgmaker_linux_runner.optional_not_installed_rpgmaker_games") : rpgmakerLinuxRunnerStatusText }}
              </p>

              <div
                v-if="rpgmakerRunnerUi.showRunnerInstall"
                data-rpgm-runner-install
                class="space-y-1"
              >
                <div class="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                  <p class="text-xs" style="color: var(--text-secondary)">
                    {{ t("settings.running_games.rpgmaker_linux_runner.downloads_the_runner_checks") }}
                  </p>
                  <button
                    type="button"
                    class="ui-card-btn shrink-0"
                    :disabled="rpgmakerRunnerUi.installDisabled || !!settingsLoadError || settingsLoading"
                    @click="startRpgmakerRunnerInstall('runner')"
                  >
                    <IconLoader2
                      v-if="rpgmakerRunnerUi.installing && rpgmakerRunnerUi.installTarget === 'runner'"
                      class="w-3.5 h-3.5 animate-spin"
                    />
                    {{ rpgmakerRunnerUi.installing && rpgmakerRunnerUi.installTarget === 'runner' ? t("settings.running_games.rpgmaker_linux_runner.installing") : t("settings.running_games.rpgmaker_linux_runner.install_runner") }}
                  </button>
                </div>
                <details class="settings-disclosure" data-settings-disclosure>
                  <summary>{{ t("settings.running_games.rpgmaker_linux_runner.what_the_installer_changes") }}</summary>
                  <div class="settings-disclosure-body space-y-1">
                    <p>
                      <TText name="settings.running_games.rpgmaker_linux_runner.it_downloads_the_pinned_v1"><template #code="{ text }"><code>{{ text }}</code></template><template #code2="{ text }"><code>{{ text }}</code></template><template #code3="{ text }"><code>{{ text }}</code></template></TText>
                    </p>
                    <p>
                      <TText name="settings.running_games.rpgmaker_linux_runner.it_can_also_add"><template #code="{ text }"><code>{{ text }}</code></template></TText>
                    </p>
                    <p>
                      {{ t("settings.running_games.rpgmaker_linux_runner.installs_run_only") }}
                    </p>
                  </div>
                </details>
              </div>

              <p
                v-else-if="rpgmakerRunnerUi.showRunnerMissingToolsNote"
                class="text-xs"
                style="color: var(--warning-text)"
              >
                {{ t("settings.running_games.rpgmaker_linux_runner.install_manually_from_github", { runner_missing_tools_reason: rpgmakerRunnerUi.runnerMissingToolsReason }) }}
              </p>

              <div
                data-rpgm-mkxpz-row
                class="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between pt-2 border-t"
                style="border-color: var(--border)"
              >
                <div class="min-w-0">
                  <p class="text-xs font-medium" style="color: var(--text-primary)">
                    {{ t("settings.running_games.rpgmaker_linux_runner.mkxp_z_module_rpgmaker_xp") }}
                  </p>
                  <p class="text-xs mt-0.5" style="color: var(--text-muted)">
                    {{ t("settings.running_games.rpgmaker_linux_runner.plays_these_older_rpgmaker_games") }}
                  </p>
                  <p
                    class="copyable-feedback text-xs mt-0.5 break-all"
                    :style="{ color: rpgmakerRunnerUi.mkxpzInstalled ? 'var(--success-text)' : 'var(--text-muted)' }"
                  >
                    {{ rpgmakerRunnerUi.mkxpzStatusText }}
                  </p>
                </div>
                <button
                  v-if="rpgmakerRunnerUi.showMkxpzInstall"
                  type="button"
                  class="ui-card-btn shrink-0"
                  :disabled="rpgmakerRunnerUi.installDisabled || !!settingsLoadError || settingsLoading"
                  @click="startRpgmakerRunnerInstall('mkxpz')"
                >
                  <IconLoader2
                    v-if="rpgmakerRunnerUi.installing && rpgmakerRunnerUi.installTarget === 'mkxpz'"
                    class="w-3.5 h-3.5 animate-spin"
                  />
                  {{ rpgmakerRunnerUi.installing && rpgmakerRunnerUi.installTarget === 'mkxpz' ? t("settings.running_games.rpgmaker_linux_runner.installing") : t("settings.running_games.rpgmaker_linux_runner.install_mkxp_z") }}
                </button>
              </div>

              <p
                v-if="rpgmakerRunnerUi.installing"
                data-rpgm-install-stage
                class="ui-callout"
                role="status"
              >
                <IconLoader2 class="w-4 h-4 shrink-0 animate-spin" style="color: var(--brand)" />
                {{ rpgmakerRunnerUi.stageText }}
              </p>

              <div
                v-if="rpgmakerRunnerUi.errorText"
                data-rpgm-install-error
                class="ui-callout ui-callout--danger flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between"
                role="alert"
              >
                <span class="break-words">{{ rpgmakerRunnerUi.errorText }}</span>
                <button
                  type="button"
                  @click="openRpgmakerLinuxRepo"
                  class="ui-card-btn shrink-0"
                >
                  {{ t("settings.running_games.rpgmaker_linux_runner.open_github") }}
                </button>
              </div>

            </div>
          </SettingRow>

          <RunnerScriptsSetting v-if="platformCapabilities.rpgmaker_linux" data-settings-row="rpgmaker-runner-scripts" data-settings-bound
            :data-keywords="searchWords('settings.rpgmaker_runner_scripts.keywords')" v-show="settingsRowVisible('rpgmaker-runner-scripts')"
            :available="rpgmakerLinuxRunnerAvailable" />

          <!-- Wine installers (Linux only) -->
          <div data-settings-row="tools-static-0" :data-keywords="searchWords('settings.running_games.rpg_maker_rpgm_winetricks')" data-settings-bound v-show="settingsRowVisible('tools-static-0')" v-if="supportsLinuxRuntimes" class="space-y-5">
            <!-- Winetricks -->
            <div>
              <div class="flex flex-wrap items-center justify-between gap-4">
                <div class="flex items-start gap-3 min-w-0 grow basis-56">
                  <span class="ui-status-badge" :class="dllsInstalled ? 'ui-status-badge--ok' : ''" aria-hidden="true">
                    <IconLoader2 v-if="installingDeps" class="w-4 h-4 animate-spin" />
                    <IconCircleCheck v-else-if="dllsInstalled" class="w-4 h-4" />
                    <IconDownload v-else class="w-4 h-4" />
                  </span>
                  <div class="min-w-0">
                    <h5 class="text-sm font-medium" style="color: var(--text-primary)">
                      {{ t("settings.running_games.rpgmaker_and_unity_fix_winetricks") }}
                    </h5>
                    <p
                      v-if="!dllsInstalled && !installingDeps"
                      class="text-xs mt-1"
                      style="color: var(--text-muted)"
                    >
                      {{ t("settings.running_games.adds_windows_fonts_video_parts") }}
                    </p>
                    <p v-if="depsNote" class="text-xs mt-1 [overflow-wrap:anywhere]" style="color: var(--text-secondary)" role="status">{{ depsNote }}</p>
                    <p v-if="installingDeps && depsProgress.cancelling" class="text-xs mt-1" style="color: var(--text-secondary)" role="status">{{ t("settings.running_games.cancelling") }}</p>
                    <p v-else-if="installingDeps" class="text-xs mt-1" style="color: var(--text-secondary)" role="status">
                      <TText name="settings.running_games.installing_deps"
                        :values="{ name: depsProgress.current, done: depsProgress.done, total: depsProgress.total }"><template #package="{ text }"><span class="font-mono">{{ text }}</span></template></TText>
                    </p>
                    <details v-if="!dllsInstalled" class="settings-disclosure mt-1" data-settings-disclosure>
                      <summary>{{ t("settings.running_games.what_it_installs") }}</summary>
                      <p class="settings-disclosure-body">
                        {{ t("settings.running_games.winetricks_packages_among_them_corefonts") }}
                      </p>
                    </details>
                    <p v-if="dllsInstalled && !installingDeps" class="text-xs mt-1" style="color: var(--success-text)">
                      {{ t("settings.running_games.installed") }}
                    </p>
                  </div>
                </div>
                <div class="flex flex-wrap gap-2 shrink-0">
                <button
                  ref="depsButton"
                  @click="installDeps"
                  :aria-label="dllsInstalled ? t('settings.running_games.installed_rpgmaker_and_unity_fix') : installingDeps ? t('settings.running_games.installing_rpgmaker_and_unity_fix') : depsAgain ? t('settings.running_games.install_again_rpgmaker_and_unity') : undefined"
                  :disabled="installingDeps || dllsInstalled"
                  class="ui-card-btn shrink-0"
                >
                  <IconLoader2 v-if="installingDeps" class="w-3.5 h-3.5 animate-spin" aria-hidden="true" />
                  {{ dllsInstalled ? t("settings.running_games.installed") : installingDeps ? t("settings.running_games.installing") : depsAgain ? t("settings.running_games.install_again") : t("settings.running_games.install_dlls") }}
                </button>
                <button v-if="depsProgress.running" type="button" class="ui-card-btn shrink-0" :aria-label="t('settings.running_games.cancel_rpgmaker_and_unity_fix')" :aria-disabled="depsProgress.cancelling ? 'true' : undefined" @click="cancelInstall('deps')">{{ t("common.button.cancel") }}</button>
                </div>
              </div>
              <div v-if="installingDeps && depsProgress.total > 0" class="mt-3 ml-11">
                <div class="w-full rounded-(--radius-full) h-1.5 overflow-hidden" style="background: var(--bg-surface)">
                  <div
                    class="h-1.5 rounded-(--radius-full) transition-all duration-500"
                    style="background: var(--brand)"
                    :style="{ width: (depsProgress.done / depsProgress.total) * 100 + '%' }"
                  ></div>
                </div>
              </div>
            </div>

            <!-- RTP -->
            <div class="ui-card-row">
              <div class="flex flex-wrap items-center justify-between gap-4">
                <div class="flex items-start gap-3 min-w-0 grow basis-56">
                  <span class="ui-status-badge" :class="rtpsInstalled ? 'ui-status-badge--ok' : ''" aria-hidden="true">
                    <IconLoader2 v-if="installingRtps" class="w-4 h-4 animate-spin" />
                    <IconCircleCheck v-else-if="rtpsInstalled" class="w-4 h-4" />
                    <IconDownload v-else class="w-4 h-4" />
                  </span>
                  <div class="min-w-0">
                    <h5 class="text-sm font-medium" style="color: var(--text-primary)">
                      {{ t("settings.running_games.rpgmaker_rtp_vx_ace_vx") }}
                    </h5>
                    <p
                      v-if="!rtpsInstalled && !installingRtps"
                      class="text-xs mt-1"
                      style="color: var(--text-muted)"
                    >
                      {{ t("settings.running_games.rtp_run_time_package") }}
                    </p>
                    <p v-if="rtpNote" class="text-xs mt-1 [overflow-wrap:anywhere]" style="color: var(--text-secondary)" role="status">{{ rtpNote }}</p>
                    <p v-if="installingRtps && rtpProgress.cancelling" class="text-xs mt-1" style="color: var(--text-secondary)" role="status">{{ t("settings.running_games.cancelling") }}</p>
                    <p v-else-if="installingRtps" class="text-xs mt-1" style="color: var(--text-secondary)" role="status">
                      <TText name="settings.running_games.installing_rtps"
                        :values="{ name: rtpProgress.current, done: rtpProgress.done, total: rtpProgress.total }"><template #package="{ text }"><span class="font-mono">{{ text }}</span></template></TText>
                    </p>
                    <p v-if="rtpsInstalled && !installingRtps" class="text-xs mt-1" style="color: var(--success-text)">
                      {{ t("settings.running_games.installed") }}
                    </p>
                  </div>
                </div>
                <div class="flex flex-wrap gap-2 shrink-0">
                <button
                  ref="rtpButton"
                  @click="installRtps"
                  :aria-label="rtpsInstalled ? t('settings.running_games.installed_rpgmaker_rtp') : installingRtps ? t('settings.running_games.installing_rpgmaker_rtp') : rtpAgain ? t('settings.running_games.install_again_rpgmaker_rtp') : undefined"
                  :disabled="installingRtps || rtpsInstalled"
                  class="ui-card-btn shrink-0"
                >
                  <IconLoader2 v-if="installingRtps" class="w-3.5 h-3.5 animate-spin" aria-hidden="true" />
                  {{ rtpsInstalled ? t("settings.running_games.installed") : installingRtps ? t("settings.running_games.installing") : rtpAgain ? t("settings.running_games.install_again") : t("settings.running_games.install_rtps") }}
                </button>
                <button v-if="rtpProgress.running" type="button" class="ui-card-btn shrink-0" :aria-label="t('settings.running_games.cancel_rpgmaker_rtp')" :aria-disabled="rtpProgress.cancelling ? 'true' : undefined" @click="cancelInstall('rtps')">{{ t("common.button.cancel") }}</button>
                </div>
              </div>
              <div v-if="installingRtps && rtpProgress.total > 0" class="mt-3 ml-11">
                <div class="w-full rounded-(--radius-full) h-1.5 overflow-hidden" style="background: var(--bg-surface)">
                  <div
                    class="h-1.5 rounded-(--radius-full) transition-all duration-500"
                    style="background: var(--brand)"
                    :style="{ width: (rtpProgress.done / rtpProgress.total) * 100 + '%' }"
                  ></div>
                </div>
              </div>
            </div>

            <!-- Cheat Engine -->
            <div class="ui-card-row">
              <div class="flex flex-wrap items-center justify-between gap-4">
                <div class="flex items-start gap-3 min-w-0 grow basis-56">
                  <span class="ui-status-badge" :class="ceInstalled ? 'ui-status-badge--ok' : ''" aria-hidden="true">
                    <IconLoader2 v-if="installingCe" class="w-4 h-4 animate-spin" />
                    <IconCircleCheck v-else-if="ceInstalled" class="w-4 h-4" />
                    <IconDownload v-else class="w-4 h-4" />
                  </span>
                  <div class="min-w-0">
                    <h5 class="text-sm font-medium" style="color: var(--text-primary)">
                      {{ t("settings.running_games.cheat_engine_lunar_engine") }}
                    </h5>
                    <p v-if="!ceInstalled" class="text-xs mt-1" style="color: var(--text-muted)">
                      {{ t("settings.running_games.cheat_engine_changes_values") }}
                    </p>
                    <p v-else class="text-xs mt-1" style="color: var(--success-text)">{{ t("settings.running_games.installed") }}</p>
                  </div>
                </div>
                <button
                  @click="downloadCe"
                  :aria-label="ceInstalled ? t('settings.running_games.installed_cheat_engine') : installingCe ? t('settings.running_games.downloading_cheat_engine') : undefined"
                  :disabled="installingCe || ceInstalled"
                  class="ui-card-btn shrink-0"
                >
                  <IconLoader2 v-if="installingCe" class="w-3.5 h-3.5 animate-spin" aria-hidden="true" />
                  {{ ceInstalled ? t("settings.running_games.installed") : installingCe ? t("settings.running_games.downloading") : t("settings.running_games.install_cheat_engine") }}
                </button>
              </div>
            </div>
          </div>

          <div data-settings-row="tools-static-1" data-settings-bound v-show="settingsRowVisible('tools-static-1')" v-if="installError || rtpError || ceError" class="space-y-1" role="alert">
            <p v-if="installError" class="copyable-feedback save-status-error">{{ installError }}</p>
            <p v-if="rtpError" class="copyable-feedback save-status-error">{{ rtpError }}</p>
            <p v-if="ceError" class="copyable-feedback save-status-error">{{ ceError }}</p>
          </div>

          <SettingRow id="renpy" data-settings-row="renpy-static-0" :data-keywords="searchWords('settings.running_games.universal_ren_py_mod.keywords', 'settings.running_games.universal_ren_py_mod.label')" data-settings-bound v-show="settingsRowVisible('renpy-static-0')"
            layout="stacked" :label="t('settings.running_games.universal_ren_py_mod.label')" control-id="urm-source"
            :help="t('settings.running_games.universal_ren_py_mod.help')"
            :save-state="urmSave.state.value" :save-error="urmSave.error.value" :save-retry="urmSave.retry.value">
            <template #actions>
              <button type="button" @click="openUrmPage" :aria-label="t('settings.running_games.universal_ren_py_mod.open_official_page_universal_ren')" class="ui-card-btn shrink-0">
                <IconExternalLink class="w-3.5 h-3.5" aria-hidden="true" />{{ t("settings.running_games.universal_ren_py_mod.open_official_page") }}
              </button>
            </template>
            <div class="settings-field-line">
              <input
                id="urm-source"
                v-model="urmPath"
                @blur="urmSave.commit()"
                @keydown.enter.prevent="urmSave.commit()"
                :disabled="!!settingsLoadError || settingsLoading"
                data-settings-field="urmPath"
                type="text"
                class="settings-input"
                :placeholder="EXAMPLES.urm"
              />
              <button @click="browseUrm" :aria-label="t('settings.running_games.universal_ren_py_mod.browse_for_the_urm_source')" :disabled="!!settingsLoadError || settingsLoading" class="ui-card-btn">
                <IconFolderOpen class="w-3.5 h-3.5" aria-hidden="true" />{{ t("common.button.browse") }}
              </button>
            </div>
            <PathStatus :path="urmPath" kind="file" />
          </SettingRow>
        </SettingsGroup>

        <SettingsGroup v-if="platformCapabilities.wayland" id="display" :title="t('settings.display.title')" :data-keywords="searchWords('', 'settings.display.title')" :summary="formSummary || DISPLAY_SERVER_OPTIONS.find(option => option.value === gameDisplayServer)?.label || t('settings.display.auto')">
          <template #actions><SettingsHelpLink page="Launching-Games" anchor="display-server-linux" /></template>
          <SettingRow data-settings-row="game-display-server" data-settings-bound :data-keywords="searchWords('settings.game_display_server.keywords', 'settings.game_display_server.label')"
            v-show="settingsRowVisible('game-display-server')"
            :label="t('settings.game_display_server.label')" control-id="settings-game-display-server"
            :help="t('settings.game_display_server.help')"
            :save-state="gameDisplayServerStatus.state.value" :save-error="gameDisplayServerStatus.error.value" :save-retry="gameDisplayServerStatus.retry.value">
            <select id="settings-game-display-server" class="settings-input w-full sm:w-auto" :value="gameDisplayServer"
              :disabled="gameDisplayServerStatus.state.value === 'saving'" @change="saveGameDisplayServer">
              <option v-for="option in DISPLAY_SERVER_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
            </select>
          </SettingRow>
        </SettingsGroup>

        <SettingsGroup id="performance" :title="t('settings.performance.title')" :data-keywords="searchWords('', 'settings.performance.title')" :summary="performanceSummary" v-if="supportsLinuxRuntimes" :description="t('settings.performance.description')">
          <template #actions><SettingsHelpLink page="Launching-Games" anchor="gamemode-mangohud-and-gamescope-linux" /></template>
          <SettingRow data-settings-row="performance-gamemode-mangohud" data-settings-bound :data-keywords="searchWords('settings.performance_gamemode_mangohud.keywords', 'settings.performance_gamemode_mangohud.label')" v-show="settingsRowVisible('performance-gamemode-mangohud')" v-if="supportsLinuxRuntimes"
            layout="stacked" :label="t('settings.performance_gamemode_mangohud.label')"
            :help="t('settings.performance_gamemode_mangohud.help')">
            <div class="space-y-3">
              <div v-for="tool in (['gamemode', 'mangohud'] as const)" :key="tool" class="space-y-1">
                <div class="flex items-center justify-between gap-3 text-sm">
                  <span class="min-w-0">
                    <span class="block" :style="{ color: performanceTools[tool] ? 'var(--text-primary)' : 'var(--text-secondary)' }">{{ tool === 'gamemode' ? 'GameMode' : 'MangoHud' }} <span v-if="performanceToolsLoaded && !performanceTools[tool]" class="text-xs" style="color: var(--text-muted)">{{ t("settings.performance_gamemode_mangohud.optional_not_installed") }}</span></span>
                    <span :id="`settings-${tool}-help`" class="settings-note block text-xs mt-0.5" style="color: var(--text-muted)">{{ tool === 'gamemode'
                      ? t("settings.performance_gamemode_mangohud.asks_your_computer_to_run")
                      : t("settings.performance_gamemode_mangohud.shows_fps_cpu_and_gpu") }}</span>
                  </span>
                  <span class="flex items-center gap-3">
                    <FieldSaveFeedback part="status" class="save-status-slot" :state="performanceToolStatus[tool].state.value" :error="performanceToolStatus[tool].error.value" />
                    <label class="relative inline-flex items-center shrink-0" :class="performanceTools[tool] ? 'cursor-pointer' : 'cursor-not-allowed'">
                      <input :id="`settings-${tool}`" data-saves-itself :aria-describedby="`settings-${tool}-help`" type="checkbox" role="switch" :aria-label="tool === 'gamemode' ? 'GameMode' : 'MangoHud'" :aria-invalid="performanceToolStatus[tool].error.value ? 'true' : undefined" class="sr-only peer" :checked="tool === 'gamemode' ? gamemodeEnabled : mangohudEnabled" :disabled="!performanceTools[tool]" @change="savePerformanceTool(tool, $event)" />
                      <div class="ui-toggle"></div>
                    </label>
                  </span>
                </div>
                <FieldSaveFeedback part="error" :state="performanceToolStatus[tool].state.value" :error="performanceToolStatus[tool].error.value" :retry="performanceToolStatus[tool].retry.value" :subject="tool === 'gamemode' ? 'GameMode' : 'MangoHud'" />
                <ToolInstallHint v-if="performanceToolsLoaded && !performanceTools[tool]" :data-testid="`settings-install-${tool}`" :name="tool === 'gamemode' ? 'GameMode' : 'MangoHud'"
                  :hint="performanceToolHints[tool]" :checking="checkingTools" :failed="toolCheckFailed" @check="checkToolsAgain(`settings-${tool}`)" />
              </div>
            </div>
          </SettingRow>

          <SettingRow data-settings-row="wine-proton-static-6" data-settings-bound :data-keywords="searchWords('settings.running_games.gamescope.keywords')" v-show="settingsRowVisible('wine-proton-static-6')" v-if="supportsLinuxRuntimes"
            label="Gamescope" control-id="settings-gamescope"
            :help="gamescope.status.value && !gamescopeInstalled
              ? t('settings.running_games.gamescope.help')
              : t('settings.running_games.gamescope.run_games_in_gamescope_to_scale')"
            :save-state="gamescope.saveStatus.state.value" :save-error="gamescope.saveStatus.error.value" :save-retry="gamescope.saveStatus.retry.value">
            <template #label>Gamescope <span v-if="gamescope.status.value && !gamescopeInstalled" class="text-xs font-normal" style="color: var(--text-muted)">{{ t("settings.running_games.gamescope.optional_not_installed") }}</span></template>
            <label class="relative inline-flex items-center shrink-0" :class="gamescopeInstalled ? 'cursor-pointer' : 'cursor-not-allowed'">
              <input id="settings-gamescope" type="checkbox" role="switch" class="sr-only peer"
                :checked="gamescope.values.gamescope_enabled" :disabled="!gamescopeInstalled"
                @change="gamescope.save('gamescope_enabled', ($event.target as HTMLInputElement).checked)" />
              <div class="ui-toggle"></div>
            </label>
            <template v-if="gamescope.status.value" #after>
            <div class="space-y-3">
            <ToolInstallHint v-if="gamescope.status.value && !gamescopeInstalled" data-testid="settings-install-gamescope" name="gamescope"
              :hint="gamescope.status.value" :checking="checkingTools" :failed="toolCheckFailed" @check="checkToolsAgain('settings-gamescope')" />
            <fieldset v-if="gamescopeInstalled" class="settings-fieldset grid gap-3 sm:grid-cols-2">
              <legend class="sr-only">{{ t("settings.running_games.gamescope.gamescope_options") }}</legend>
              <label class="settings-field-label text-xs space-y-1">
                <span class="block">{{ t("settings.running_games.gamescope.window_mode") }}</span>
                <select class="settings-input w-full" :value="gamescope.values.gamescope_window_mode"
                  @change="gamescope.save('gamescope_window_mode', ($event.target as HTMLSelectElement).value as GamescopeWindowMode)">
                  <option v-for="option in WINDOW_MODE_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
                </select>
              </label>
              <label class="settings-field-label text-xs space-y-1">
                <span class="block">{{ t("settings.running_games.gamescope.fps_limit") }}</span>
                <input v-model="gamescope.drafts.gamescope_fps_limit" type="text" inputmode="numeric" class="settings-input w-full" :placeholder="t('settings.running_games.gamescope.off')"
                  :aria-invalid="!!gamescope.errors.gamescope_fps_limit"
                  @input="gamescope.checkText('gamescope_fps_limit')" @blur="gamescope.commitText('gamescope_fps_limit')" @keydown.enter.prevent="gamescope.commitText('gamescope_fps_limit')" />
                <span v-if="gamescope.errors.gamescope_fps_limit" class="block" role="alert" style="color: var(--danger-text)">{{ gamescope.errors.gamescope_fps_limit }}</span>
              </label>
              <label class="settings-field-label text-xs space-y-1">
                <span class="block">{{ t("settings.running_games.gamescope.output_resolution") }}</span>
                <input v-model="gamescope.drafts.gamescope_output_resolution" type="text" class="settings-input w-full" :placeholder="t('settings.running_games.gamescope.auto')" aria-describedby="settings-gamescope-size-help"
                  :aria-invalid="!!gamescope.errors.gamescope_output_resolution"
                  @input="gamescope.checkText('gamescope_output_resolution')" @blur="gamescope.commitText('gamescope_output_resolution')" @keydown.enter.prevent="gamescope.commitText('gamescope_output_resolution')" />
                <span v-if="gamescope.errors.gamescope_output_resolution" class="block" role="alert" style="color: var(--danger-text)">{{ gamescope.errors.gamescope_output_resolution }}</span>
              </label>
              <label class="settings-field-label text-xs space-y-1">
                <span class="block">{{ t("settings.running_games.gamescope.game_resolution") }}</span>
                <input v-model="gamescope.drafts.gamescope_game_resolution" type="text" class="settings-input w-full" :placeholder="t('settings.running_games.gamescope.auto')" aria-describedby="settings-gamescope-size-help"
                  :aria-invalid="!!gamescope.errors.gamescope_game_resolution"
                  @input="gamescope.checkText('gamescope_game_resolution')" @blur="gamescope.commitText('gamescope_game_resolution')" @keydown.enter.prevent="gamescope.commitText('gamescope_game_resolution')" />
                <span v-if="gamescope.errors.gamescope_game_resolution" class="block" role="alert" style="color: var(--danger-text)">{{ gamescope.errors.gamescope_game_resolution }}</span>
              </label>
              <p id="settings-gamescope-size-help" class="text-xs sm:col-span-2" style="color: var(--text-muted)">{{ t("settings.running_games.gamescope.width_x_height_such") }}</p>
              <label class="settings-field-label text-xs space-y-1">
                <span class="block">{{ t("settings.running_games.gamescope.scaler") }}</span>
                <select class="settings-input w-full" :value="gamescope.values.gamescope_scaler"
                  @change="gamescope.save('gamescope_scaler', ($event.target as HTMLSelectElement).value as GamescopeScaler)">
                  <option v-for="option in SCALER_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
                </select>
              </label>
              <label class="settings-field-label text-xs space-y-1">
                <span class="block">{{ t("settings.running_games.gamescope.filter") }}</span>
                <select class="settings-input w-full" :value="gamescope.values.gamescope_filter"
                  @change="gamescope.save('gamescope_filter', ($event.target as HTMLSelectElement).value as GamescopeFilter)">
                  <option v-for="option in FILTER_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
                </select>
              </label>
              <label class="settings-field-label text-xs space-y-1 sm:col-span-2">
                <span class="block">{{ t("settings.running_games.gamescope.extra_arguments") }}</span>
                <input v-model="gamescope.drafts.gamescope_args" type="text" class="settings-input w-full font-mono" :placeholder="EXAMPLES.gamescope"
                  :aria-invalid="!!gamescope.errors.gamescope_args"
                  @input="gamescope.checkText('gamescope_args')" @blur="gamescope.commitText('gamescope_args')" @keydown.enter.prevent="gamescope.commitText('gamescope_args')" />
                <span v-if="gamescope.errors.gamescope_args" class="block" role="alert" style="color: var(--danger-text)">{{ gamescope.errors.gamescope_args }}</span>
              </label>
            </fieldset>
            </div>
            </template>
          </SettingRow>
        </SettingsGroup>

        <SettingsGroup id="html-games" :title="t('settings.html_games.title')" :data-keywords="searchWords('', 'settings.html_games.title')" :summary="formSummary || (htmlBuiltinPlayer ? t('settings.html_games.built_in_player') : t('settings.html_games.system_browser'))">
          <template #actions><SettingsHelpLink page="Launching-Games" anchor="html-and-flash-games" /></template>
          <SettingRow data-settings-row="general-static-5" data-settings-bound v-show="settingsRowVisible('general-static-5')"
            :label="t('settings.running_games.play_html_games.label')" :data-keywords="searchWords('', 'settings.running_games.play_html_games.label')" control-id="settings-html-player"
            :help="t('settings.running_games.play_html_games.help')"
            :save-state="htmlPlayerStatus.state.value" :save-error="htmlPlayerStatus.error.value" :save-retry="htmlPlayerStatus.retry.value">
            <label class="relative inline-flex items-center cursor-pointer shrink-0">
              <input
                id="settings-html-player"
                type="checkbox"
                role="switch"
                :checked="htmlBuiltinPlayer"
                @change="saveHtmlBuiltinPlayer"
                class="sr-only peer"
                :aria-label="t('settings.running_games.play_html_games.play_html_games')"
              />
              <div class="ui-toggle"></div>
            </label>
          </SettingRow>
        </SettingsGroup>

        <SandboxSettings :data-keywords="searchWords('settings.sandbox.keywords', 'settings.sandbox.title')" @status="onSandboxStatus" />

        <LaunchCommandSettings :windows="platformCapabilities.platform === 'windows'" @blocked="launchBlocked = $event" />

        <EasyRpgSettings :windows="platformCapabilities.platform === 'windows'" />

        <CompanionToolsSettings v-if="platformCapabilities.companion_tools" :data-keywords="searchWords('settings.custom_tools.keywords', 'settings.custom_tools.title')" />
      </section>

      <section v-show="sectionVisible('sources')" id="sources" class="settings-card rounded-xl p-6 space-y-5">
        <div class="settings-section-head">
          <h3 class="ui-section-heading text-lg font-semibold" style="color: var(--text-primary)">
            <IconDatabase class="ui-section-icon" />
            {{ t("settings.sources.sources") }}
          </h3>
          <SettingsScopeMark :scope="sectionScope('sources')" />
        </div>

        <CatalogSettings />

        <SettingsGroup id="network-policy" :title="t('settings.network_policy.title')" :data-keywords="searchWords('', 'settings.network_policy.title')">
          <SettingRow
            data-settings-row="local_only" data-settings-bound
            :data-keywords="searchWords('settings.local_only.keywords', 'settings.local_only.label')"
            v-show="settingsRowVisible('local_only')" data-testid="settings-local-only"
            :label="t('settings.local_only.label')" label-id="settings-local-only-label" control-id="settings-local-only"
            :help="t('settings.local_only.help')"
            :save-state="localOnlyStatus.state.value" :save-error="localOnlyStatus.error.value" :save-retry="localOnlyStatus.retry.value">
            <label class="relative inline-flex items-center cursor-pointer shrink-0">
              <input
                id="settings-local-only"
                type="checkbox"
                role="switch"
                aria-labelledby="settings-local-only-label"
                :checked="localOnly"
                :disabled="settingsLoading || !!settingsLoadError || localOnlySaving"
                class="sr-only peer"
                @change="saveLocalOnly"
              />
              <div class="ui-toggle"></div>
            </label>
          </SettingRow>

          <SettingRow
            data-settings-row="sources_override_enabled" data-settings-bound :data-settings-context="sourcesOverrideEnabled || undefined"
            :data-keywords="searchWords('settings.sources_override_enabled.keywords', 'settings.sources_override_enabled.label')"
            v-show="settingsRowVisible('sources_override_enabled')" data-testid="settings-sources-override-enabled"
            :label="t('settings.sources_override_enabled.label')" label-id="settings-sources-override-enabled-label" control-id="settings-sources-override-enabled"
            :help="t('settings.sources_override_enabled.help')"
            :save-state="overrideToggleStatus.state.value" :save-error="overrideToggleStatus.error.value" :save-retry="overrideToggleStatus.retry.value">
            <label class="relative inline-flex items-center cursor-pointer shrink-0">
              <input
                id="settings-sources-override-enabled"
                type="checkbox"
                role="switch"
                aria-labelledby="settings-sources-override-enabled-label"
                :checked="sourcesOverrideEnabled"
                :disabled="settingsLoading || !!settingsLoadError || overrideToggleSaving"
                class="sr-only peer"
                @change="saveOverrideEnabled"
              />
              <div class="ui-toggle"></div>
            </label>
            <template v-if="sourcesOverrideEnabled" #after>
              <div class="space-y-3 pt-2" data-testid="settings-device-sites-override">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <p class="text-xs" style="color: var(--text-muted)">
                    {{ t("settings.sources_override_enabled.sync_never_overwrites_this_list") }}
                  </p>
                  <button
                    type="button"
                    class="ui-card-btn shrink-0"
                    data-testid="settings-restore-shared-sites"
                    :disabled="settingsLoading || !!settingsLoadError || overrideToggleSaving"
                    @click="restoreSharedSites"
                  >{{ t("settings.sources_override_enabled.use_the_synced_list") }}</button>
                </div>
              </div>
            </template>
          </SettingRow>
          <template v-if="sourcesOverrideEnabled">
            <SettingRow v-for="site in siteRows" :key="`override-${site.id}`"
              :data-settings-row="`site-override-${site.id}`" data-settings-bound :data-keywords="`${searchWords('settings.network_policy.site_keywords')} ${site.label} ${site.id}`"
              v-show="settingsRowVisible(`site-override-${site.id}`)" :data-testid="`settings-site-override-${site.id}`"
              :label="t('settings.network_policy.on_this_device', { site: site.label })" :label-id="`settings-site-override-${site.id}-label`" :control-id="`settings-site-override-${site.id}`" :help="site.help"
              :save-state="overrideSiteRowStatus(site.id).state.value" :save-error="overrideSiteRowStatus(site.id).error.value" :save-retry="overrideSiteRowStatus(site.id).retry.value">
              <label class="relative inline-flex items-center cursor-pointer shrink-0">
                <input
                  :id="`settings-site-override-${site.id}`"
                  type="checkbox"
                  role="switch"
                  :aria-labelledby="`settings-site-override-${site.id}-label`"
                  :checked="!sourcesOffOverride.includes(site.id)"
                  :disabled="settingsLoading || !!settingsLoadError || overrideSiteSaving"
                  class="sr-only peer"
                  @change="saveOverrideSiteOn(site.id, $event)"
                />
                <div class="ui-toggle"></div>
              </label>
            </SettingRow>
          </template>
        </SettingsGroup>

        <SettingsGroup id="source-sites" :title="t('settings.source_sites.title')" :data-keywords="searchWords('', 'settings.source_sites.title')" :summary="sitesSummary.text" :attention="sitesSummary.attention">
          <template #actions><SettingsHelpLink page="Sources-and-Metadata" anchor="choose-your-sites" /></template>
          <p class="text-xs" style="color: var(--text-muted)">
            {{ t("settings.source_sites.site_that_is_off_gives") }}
          </p>
          <p v-if="sourcesOverrideEnabled" class="text-xs font-medium" style="color: var(--warning-text)" data-testid="settings-shared-sites-masked-note">
            {{ t("settings.source_sites.this_device_uses_its_own") }}
          </p>
          <SettingRow v-for="site in siteRows" :key="site.id"
            :data-settings-row="`site-${site.id}`" data-settings-bound :data-keywords="`sources sites shared synced turn off ${site.label} ${site.id}`"
            v-show="settingsRowVisible(`site-${site.id}`)" :data-testid="`settings-site-${site.id}`"
            :label="site.label" :label-id="`settings-site-${site.id}-label`" :control-id="`settings-site-${site.id}`" :help="site.help"
            :save-state="siteRowStatus(site.id).state.value" :save-error="siteRowStatus(site.id).error.value" :save-retry="siteRowStatus(site.id).retry.value">
            <label class="relative inline-flex items-center cursor-pointer shrink-0">
              <input
                :id="`settings-site-${site.id}`"
                type="checkbox"
                role="switch"
                :aria-labelledby="`settings-site-${site.id}-label`"
                :checked="!sitesOff.includes(site.id)"
                :disabled="settingsLoading || !!settingsLoadError || siteSaving"
                class="sr-only peer"
                @change="saveSiteOn(site.id, $event)"
              />
              <div class="ui-toggle"></div>
            </label>
            <template v-if="siteHealth[site.id]" #after>
              <SiteHealthLine :line="siteHealth[site.id]!" :data-testid="`settings-site-health-${site.id}`" />
            </template>
          </SettingRow>
        </SettingsGroup>

        <SettingsGroup v-if="lcSiteOn" id="lewdcorner" title="LewdCorner">
          <template #actions><SettingsHelpLink page="Sources-and-Metadata" anchor="lewdcorner" /></template>
          <SettingRow v-for="{ key, label, words, description } in lcSettings" :key="key"
            :data-settings-row="key" data-settings-bound :data-keywords="words"
            v-show="settingsRowVisible(key)"
            :label="label" :label-id="`settings-${key}-label`" :control-id="`settings-${key}`" :help="description"
            :save-state="lcStatus[key].state.value" :save-error="lcStatus[key].error.value" :save-retry="lcStatus[key].retry.value">
            <label class="relative inline-flex items-center cursor-pointer shrink-0">
              <input
                :id="`settings-${key}`"
                type="checkbox"
                role="switch"
                :aria-labelledby="`settings-${key}-label`"
                :checked="lcValues[key]"
                :disabled="settingsLoading || !!settingsLoadError || lcSaving[key]"
                class="sr-only peer"
                @change="saveLcSetting(key, $event)"
              />
              <div class="ui-toggle"></div>
            </label>
          </SettingRow>

          <SettingRow v-if="lcValues.lc_enabled" data-settings-row="lc_plus" data-settings-bound :data-keywords="searchWords('settings.lc_plus.keywords', 'settings.lc_plus.label')"
            v-show="settingsRowVisible('lc_plus')" data-testid="settings-lc-plus"
            :label="t('settings.lc_plus.label')" label-id="settings-lc_plus-label" control-id="settings-lc-plus-mode"
            :help="t('settings.lc_plus.help')"
            :save-state="lcPlusStatus.state.value" :save-error="lcPlusStatus.error.value" :save-retry="lcPlusStatus.retry.value">
            <select
              id="settings-lc-plus-mode"
              class="settings-input shrink-0"
              aria-labelledby="settings-lc_plus-label"
              :value="lcPlus.lc_plus_mode"
              :disabled="settingsLoading || !!settingsLoadError || lcPlusSaving"
              @change="saveLcPlusMode"
            >
              <option value="auto">{{ t("settings.lc_plus.auto") }}</option>
              <option value="yes">{{ t("settings.lc_plus.yes") }}</option>
              <option value="no">{{ t("settings.lc_plus.no") }}</option>
            </select>
            <template v-if="lcPlus.lc_plus_mode === 'auto'" #after>
              <div class="space-y-2">
                <div class="flex flex-wrap items-center justify-between gap-3">
                  <p class="text-xs" style="color: var(--text-secondary)" data-testid="lc-plus-detected">
                    {{ lcPlusDetectedText(lcPlus.lc_plus_detected, lcPlus.lc_plus_detected_at) }}
                  </p>
                  <button
                    type="button"
                    class="ui-card-btn shrink-0"
                    :disabled="!!lcPlusCheckDisabled || lcPlusChecking || settingsLoading || !!settingsLoadError"
                    :title="lcPlusCheckDisabled || undefined"
                    :aria-label="lcPlusChecking ? undefined : t('settings.lc_plus.check_again_lc_plus')"
                    :aria-describedby="lcPlusCheckDisabled ? 'settings-lc_plus-reason' : undefined"
                    @click="checkLcPlus"
                  >{{ lcPlusChecking ? t("settings.lc_plus.checking") : t("settings.lc_plus.check_again") }}</button>
                </div>
                <p v-if="lcPlusCheckDisabled" id="settings-lc_plus-reason" class="text-xs" style="color: var(--text-muted)">{{ lcPlusCheckDisabled }}</p>
                <p v-if="lcPlusMessage" role="status" class="text-xs" style="color: var(--warning-text)">{{ lcPlusMessage }}</p>
              </div>
            </template>
          </SettingRow>
        </SettingsGroup>

        <FieldOrderSettings />

        <TrackingSettings />

        <SettingsGroup id="source-tags" :title="t('settings.source_tags.title')" :data-keywords="searchWords('', 'settings.source_tags.title')">
          <template #actions><SettingsHelpLink page="Tags-and-Covers" anchor="tags" /></template>
          <SettingRow data-settings-row="source_tags_enabled" data-settings-bound :data-keywords="searchWords('settings.source_tags_enabled.keywords', 'settings.source_tags_enabled.label')"
            v-show="settingsRowVisible('source_tags_enabled')" data-testid="settings-source-tags"
            :label="t('settings.source_tags_enabled.label')" label-id="settings-source_tags_enabled-label" control-id="settings-source_tags_enabled"
            :help="t('settings.source_tags_enabled.help')"
            :save-state="sourceTagsStatus.state.value" :save-error="sourceTagsStatus.error.value" :save-retry="sourceTagsStatus.retry.value">
            <label class="relative inline-flex items-center cursor-pointer shrink-0">
              <input
                id="settings-source_tags_enabled"
                type="checkbox"
                role="switch"
                aria-labelledby="settings-source_tags_enabled-label"
                :checked="sourceTagsEnabled"
                :disabled="settingsLoading || !!settingsLoadError || sourceTagsSaving"
                class="sr-only peer"
                @change="saveSourceTags"
              />
              <div class="ui-toggle"></div>
            </label>
          </SettingRow>
        </SettingsGroup>

        <SettingsGroup id="artwork-content" :title="t('settings.artwork_content.title')" :data-keywords="searchWords('', 'settings.artwork_content.title')">
          <template #actions><SettingsHelpLink page="Tags-and-Covers" anchor="hide-mature-store-images" /></template>
          <SettingRow data-settings-row="artwork_show_mature" data-settings-bound
            :data-keywords="searchWords('settings.artwork_show_mature.keywords', 'settings.artwork_show_mature.label')"
            v-show="settingsRowVisible('artwork_show_mature')" data-testid="settings-artwork-mature"
            :label="t('settings.artwork_show_mature.label')" label-id="settings-artwork_show_mature-label" control-id="settings-artwork_show_mature"
            :help="t('settings.artwork_show_mature.help')"
            :save-state="artworkStatus.artwork_show_mature.state.value" :save-error="artworkStatus.artwork_show_mature.error.value" :save-retry="artworkStatus.artwork_show_mature.retry.value">
            <label class="relative inline-flex items-center cursor-pointer shrink-0">
              <input
                id="settings-artwork_show_mature"
                type="checkbox"
                role="switch"
                aria-labelledby="settings-artwork_show_mature-label"
                :checked="artworkValues.artwork_show_mature"
                :disabled="settingsLoading || !!settingsLoadError || artworkSaving.artwork_show_mature"
                class="sr-only peer"
                @change="saveArtworkSwitch('artwork_show_mature', $event)"
              />
              <div class="ui-toggle"></div>
            </label>
          </SettingRow>
          <SettingRow data-settings-row="artwork_show_unclassified" data-settings-bound
            :data-keywords="searchWords('settings.artwork_show_unclassified.keywords', 'settings.artwork_show_unclassified.label')"
            v-show="settingsRowVisible('artwork_show_unclassified')" data-testid="settings-artwork-unclassified"
            :label="t('settings.artwork_show_unclassified.label')" label-id="settings-artwork_show_unclassified-label" control-id="settings-artwork_show_unclassified"
            :help="t('settings.artwork_show_unclassified.help')"
            :save-state="artworkStatus.artwork_show_unclassified.state.value" :save-error="artworkStatus.artwork_show_unclassified.error.value" :save-retry="artworkStatus.artwork_show_unclassified.retry.value">
            <label class="relative inline-flex items-center cursor-pointer shrink-0">
              <input
                id="settings-artwork_show_unclassified"
                type="checkbox"
                role="switch"
                aria-labelledby="settings-artwork_show_unclassified-label"
                :checked="artworkValues.artwork_show_unclassified"
                :disabled="settingsLoading || !!settingsLoadError || artworkSaving.artwork_show_unclassified"
                class="sr-only peer"
                @change="saveArtworkSwitch('artwork_show_unclassified', $event)"
              />
              <div class="ui-toggle"></div>
            </label>
          </SettingRow>
        </SettingsGroup>

      </section>

      <!-- Appearance -->
      <section v-show="sectionVisible('appearance')" id="appearance" class="settings-card rounded-xl p-6 space-y-4">
        <div class="settings-section-head">
          <h3 class="ui-section-heading text-lg font-semibold" style="color: var(--text-primary)">
            <IconPalette class="ui-section-icon" />
            {{ t("settings.appearance.appearance") }}
          </h3>
          <SettingsScopeMark :scope="sectionScope('appearance')" />
        </div>

        <LanguageSettings />

        <SettingRow data-settings-row="appearance-static-8" :data-keywords="searchWords('settings.appearance.style.keywords', 'settings.appearance.style.label')" data-settings-bound v-show="settingsRowVisible('appearance-static-8')"
          :label="t('settings.appearance.style.label')" :help="t('settings.appearance.style.help')">
          <div class="motion-toggle">
            <button
              v-for="option in STYLE_OPTIONS"
              :key="option.value"
              type="button"
              class="motion-option"
              :aria-pressed="stylePreference === option.value"
              @click="setStylePreference(option.value)"
            >
              <IconCheck v-if="stylePreference === option.value" class="motion-option-check" aria-hidden="true" />{{ option.label }}
            </button>
          </div>
        </SettingRow>

        <SettingRow v-if="stylePreference === 'ink'" data-settings-row="appearance-static-9" :data-keywords="searchWords('settings.appearance.girl_in_the_sidebar.keywords', 'settings.appearance.girl_in_the_sidebar.label')" data-settings-bound v-show="settingsRowVisible('appearance-static-9')"
          :label="t('settings.appearance.girl_in_the_sidebar.label')" control-id="settings-sidebar-girl" :help="t('settings.appearance.girl_in_the_sidebar.help')">
          <label class="relative inline-flex items-center cursor-pointer shrink-0">
            <input id="settings-sidebar-girl" data-saves-itself type="checkbox" role="switch" class="sr-only peer" :aria-label="t('settings.appearance.girl_in_the_sidebar.girl_in_the_sidebar')" :checked="sidebarGirl"
              @change="setSidebarGirl(($event.target as HTMLInputElement).checked)" />
            <div class="ui-toggle"></div>
          </label>
        </SettingRow>

        <SettingRow data-settings-row="appearance-static-0" :data-keywords="searchWords('settings.appearance.theme.keywords', 'settings.appearance.theme.label')" data-settings-bound v-show="settingsRowVisible('appearance-static-0')"
          :label="t('settings.appearance.theme.label')" :help="t('settings.appearance.theme.help')">
          <div class="motion-toggle">
            <button
              v-for="option in themeOptions"
              :key="option.value"
              type="button"
              class="motion-option"
              :aria-pressed="themePreference === option.value"
              @click="setThemePreference(option.value)"
            >
              <IconCheck v-if="themePreference === option.value" class="motion-option-check" aria-hidden="true" />{{ option.label }}
            </button>
          </div>
        </SettingRow>

        <SettingRow data-settings-row="appearance-static-1" data-settings-bound v-show="settingsRowVisible('appearance-static-1')"
          :label="t('settings.appearance.accent.label')" :data-keywords="searchWords('', 'settings.appearance.accent.label')" :help="t('settings.appearance.accent.help')">
          <div class="accent-swatches flex flex-wrap justify-end gap-2 shrink-0 max-w-full" role="radiogroup" :aria-label="t('settings.appearance.accent.preset_colors')">
            <button
              v-for="(option, index) in accentOptions"
              :key="option.value"
              type="button"
              role="radio"
              class="accent-swatch"
              :class="accentPreference === option.value ? 'accent-swatch-selected' : ''"
              :style="{ background: isDarkTheme ? option.dark : option.light }"
              :aria-checked="accentPreference === option.value"
              :aria-label="option.label"
              :title="option.label"
              :tabindex="accentPreference === option.value || (isCustomAccent && index === 0) ? 0 : -1"
              @keydown="onAccentKey($event, index)"
              @click="setAccentPreference(option.value)"
            />
          </div>
          <label
            class="accent-swatch accent-swatch-custom"
            :class="isCustomAccent ? 'accent-swatch-selected' : ''"
            :style="isCustomAccent ? { background: accentPreference } : undefined"
            :title="t('settings.appearance.accent.custom')"
          >
            <input
              type="color"
              class="accent-color-input"
              data-saves-itself
              :value="customAccentColor"
              :aria-label="isCustomAccent ? t('settings.appearance.accent.custom_color_selected') : t('settings.appearance.accent.custom_color')"
              @input="onAccentColorInput($event, false)"
              @change="onAccentColorInput($event, true)"
            />
          </label>
        </SettingRow>

        <SettingRow data-settings-row="appearance-static-2" :data-keywords="searchWords('settings.appearance.text_size.keywords', 'settings.appearance.text_size.label')" data-settings-bound v-show="settingsRowVisible('appearance-static-2')"
          :label="t('settings.appearance.text_size.label')" :help="t('settings.appearance.text_size.help')">
          <div class="motion-toggle">
            <button
              v-for="option in TEXT_SIZE_OPTIONS"
              :key="option.value"
              type="button"
              class="motion-option"
              :aria-pressed="textSizePreference === option.value"
              @click="setTextSizePreference(option.value)"
            >
              <IconCheck v-if="textSizePreference === option.value" class="motion-option-check" aria-hidden="true" />{{ option.label }}
            </button>
          </div>
        </SettingRow>

        <SettingRow data-settings-row="appearance-static-3" :data-keywords="searchWords('settings.appearance.tv_mode.keywords', 'settings.appearance.tv_mode.label')" data-settings-bound v-show="settingsRowVisible('appearance-static-3')"
          :label="t('settings.appearance.tv_mode.label')" control-id="tv-mode">
          <template #help>{{ t("settings.appearance.tv_mode.help") }}<span v-if="tvPreference === 'auto'" class="block mt-0.5" data-testid="tv-mode-state">{{ gamingMode ? t("settings.appearance.tv_mode.on_now_steam_gaming_mode") : t("settings.appearance.tv_mode.off_now_auto_turns") }}</span></template>
          <select id="tv-mode" data-saves-itself class="settings-input" :value="tvPreference" @change="setTvPreference(($event.target as HTMLSelectElement).value)">
            <option value="auto">{{ t("settings.appearance.tv_mode.auto") }}</option><option value="on">{{ t("settings.appearance.tv_mode.on") }}</option><option value="off">{{ t("settings.appearance.tv_mode.off") }}</option>
          </select>
        </SettingRow>

        <SettingRow data-settings-row="appearance-static-7" :data-keywords="searchWords('settings.appearance.controller_buttons.keywords', 'settings.appearance.controller_buttons.label')" data-settings-bound v-show="settingsRowVisible('appearance-static-7')"
          :label="t('settings.appearance.controller_buttons.label')" control-id="controller-buttons">
          <template #help>
            {{ t("settings.appearance.controller_buttons.help") }}
            <span v-if="buttonPreference === 'auto'" class="block mt-0.5">
              {{ buttonStyle === 'playstation' ? t("settings.appearance.controller_buttons.auto_follows_the_last_controller") : t("settings.appearance.controller_buttons.auto_follows_the_last_controller_you") }}
            </span>
          </template>
          <select id="controller-buttons" data-saves-itself class="settings-input" :value="buttonPreference" @change="setButtonPreference(($event.target as HTMLSelectElement).value)">
            <option value="auto">{{ t("settings.appearance.controller_buttons.auto") }}</option><option value="xbox">Xbox</option><option value="playstation">PlayStation</option>
          </select>
        </SettingRow>

        <SettingRow data-settings-row="appearance-static-4" data-settings-bound v-show="settingsRowVisible('appearance-static-4')"
          :label="t('settings.appearance.interface_scale.label')" :data-keywords="searchWords('', 'settings.appearance.interface_scale.label')" control-id="interface-scale">
          <template #help>{{ t("settings.appearance.interface_scale.help") }}<span v-if="tvModeActive" class="block mt-0.5">{{ t("settings.appearance.interface_scale.tv_mode") }}</span></template>
          <select id="interface-scale" data-saves-itself class="settings-input"
            :value="interfaceScale" @change="setInterfaceScale(($event.target as HTMLSelectElement).value)">
            <option v-for="option in INTERFACE_SCALE_OPTIONS" :key="option" :value="option">{{ option }}%</option>
          </select>
          <button v-if="interfaceScale !== 100" type="button" class="ui-card-btn" :aria-label="t('settings.appearance.interface_scale.reset_interface_scale')" @click="setInterfaceScale(100)">{{ t("common.button.reset") }}</button>
        </SettingRow>

        <SettingRow data-settings-row="appearance-static-5" data-settings-bound v-show="settingsRowVisible('appearance-static-5')"
          :label="t('settings.appearance.animations.label')" :data-keywords="searchWords('', 'settings.appearance.animations.label')" control-id="settings-animations" :help="t('settings.appearance.animations.help')">
          <label class="relative inline-flex items-center cursor-pointer shrink-0">
            <input id="settings-animations" data-saves-itself type="checkbox" role="switch" class="sr-only peer" :aria-label="t('settings.appearance.animations.animations')" :checked="motionEnabled"
              @change="saveMotionPreference(($event.target as HTMLInputElement).checked)" />
            <div class="ui-toggle"></div>
          </label>
        </SettingRow>

        <SettingRow data-settings-row="appearance-static-6" :data-keywords="searchWords('settings.appearance.animate_covers.keywords', 'settings.appearance.animate_covers.label')" data-settings-bound v-show="settingsRowVisible('appearance-static-6')"
          :label="t('settings.appearance.animate_covers.label')"
          :help="motionEnabled
            ? t('settings.appearance.animate_covers.help')
            : t('settings.appearance.animate_covers.covers_stay_still_while_animations')">
          <div class="motion-toggle">
            <button
              v-for="option in coverAnimationOptions"
              :key="option.value"
              type="button"
              class="motion-option"
              :aria-pressed="coverAnimation === option.value"
              :disabled="!motionEnabled"
              @click="saveCoverAnimation(option.value)"
            >
              <IconCheck v-if="coverAnimation === option.value" class="motion-option-check" aria-hidden="true" />{{ option.label }}
            </button>
          </div>
        </SettingRow>
      </section>

      <SteamSettings v-show="sectionVisible('steam')" v-if="platformCapabilities.platform === 'linux'" />

      <section v-show="sectionVisible('advanced')" id="advanced" class="settings-card rounded-xl p-6 space-y-5">
        <div class="settings-section-head">
          <h3 class="ui-section-heading text-lg font-semibold" style="color: var(--text-primary)">
            <IconTool class="ui-section-icon" />
            {{ t("settings.advanced.advanced") }}
          </h3>
          <SettingsScopeMark :scope="sectionScope('advanced')" />
          <SettingsHelpLink page="Troubleshooting" />
        </div>

        <SettingRow data-settings-row="advanced-close-window" data-settings-bound :data-keywords="searchWords('settings.advanced_close_window.keywords', 'settings.advanced_close_window.label')"
          v-show="settingsRowVisible('advanced-close-window')"
          :label="t('settings.advanced_close_window.label')" control-id="settings-close-behavior"
          :help="t('settings.advanced_close_window.help')"
          :save-state="closeBehaviorStatus.state.value" :save-error="closeBehaviorStatus.error.value" :save-retry="closeBehaviorStatus.retry.value">
          <select id="settings-close-behavior" class="settings-input w-full sm:w-auto" :value="closeBehavior"
            :aria-describedby="noTray ? 'settings-close-behavior-no-tray' : undefined"
            :disabled="!!settingsLoadError || settingsLoading || closeBehaviorStatus.state.value === 'saving'" @change="saveCloseBehavior">
            <option v-for="option in CLOSE_BEHAVIOR_OPTIONS" :key="option.value" :value="option.value" :disabled="option.value === 'tray' && !trayAvailable">{{ option.label }}</option>
          </select>
          <template v-if="noTray" #after>
            <p id="settings-close-behavior-no-tray" class="text-xs mt-1" style="color: var(--text-secondary)" data-testid="close-behavior-no-tray">{{ noTray }}</p>
          </template>
        </SettingRow>

        <SettingRow v-if="loginEntry?.reason !== 'unsupported'" data-settings-row="advanced-login-entry" data-settings-bound :data-keywords="searchWords('settings.advanced_login_entry.keywords', 'settings.advanced_login_entry.label')"
          v-show="settingsRowVisible('advanced-login-entry')"
          :label="t('settings.advanced_login_entry.label')" control-id="settings-login-entry"
          :help="t('settings.advanced_login_entry.help')"
          :save-state="loginEntryStatus.state.value" :save-error="loginEntryStatus.error.value" :save-retry="loginEntryStatus.retry.value">
          <label class="relative inline-flex items-center cursor-pointer shrink-0">
            <input
              id="settings-login-entry"
              type="checkbox"
              role="switch"
              :checked="loginEntry?.enabled === true"
              :disabled="loginSwitchDisabled(loginEntry) || loginEntryStatus.state.value === 'saving'"
              :aria-describedby="loginNotes.length ? 'settings-login-entry-notes' : undefined"
              @change="saveLoginEntry"
              class="sr-only peer"
              :aria-label="t('settings.advanced_login_entry.start_wlib_when_i_log')"
            />
            <div class="ui-toggle"></div>
          </label>
          <template v-if="loginNotes.length" #after>
            <div id="settings-login-entry-notes" data-testid="login-entry-notes">
              <p v-for="note in loginNotes" :key="note" class="text-xs mt-1" style="color: var(--text-secondary)">{{ note }}</p>
            </div>
          </template>
        </SettingRow>

        <SettingRow data-settings-row="general-static-0" data-settings-bound v-show="settingsRowVisible('general-static-0')"
          :label="t('settings.advanced.enable_debug_logging.label')" :data-keywords="searchWords('', 'settings.advanced.enable_debug_logging.label')" control-id="settings-enable-logging"
          :help="supportsLinuxRuntimes
            ? t('settings.advanced.enable_debug_logging.help')
            : t('settings.advanced.enable_debug_logging.saves_native_launch_output')"
          :save-state="loggingStatus.state.value" :save-error="loggingStatus.error.value" :save-retry="loggingStatus.retry.value">
          <label class="relative inline-flex items-center cursor-pointer shrink-0">
            <input
              id="settings-enable-logging"
              type="checkbox"
              role="switch"
              :checked="enableLogging"
              :disabled="savingLogging"
              @change="toggleLogging"
              class="sr-only peer"
              :aria-label="t('settings.advanced.enable_debug_logging.enable_debug_logging')"
            />
            <div class="ui-toggle"></div>
          </label>
        </SettingRow>

        <SettingRow data-settings-row="general-static-6" data-settings-bound v-show="settingsRowVisible('general-static-6')"
          :label="t('settings.advanced.web_player_dev_tools.label')" :data-keywords="searchWords('', 'settings.advanced.web_player_dev_tools.label')" control-id="settings-web-devtools"
          :help="t('settings.advanced.web_player_dev_tools.help')"
          :save-state="devtoolsStatus.state.value" :save-error="devtoolsStatus.error.value" :save-retry="devtoolsStatus.retry.value">
          <label class="relative inline-flex items-center cursor-pointer shrink-0">
            <input
              id="settings-web-devtools"
              type="checkbox"
              role="switch"
              :checked="webPlayerDevtools"
              @change="saveWebPlayerDevtools"
              class="sr-only peer"
              :aria-label="t('settings.advanced.web_player_dev_tools.web_player_dev_tools_f12')"
            />
            <div class="ui-toggle"></div>
          </label>
        </SettingRow>

        <SettingRow data-settings-row="advanced-graphics-rendering" data-settings-bound :data-keywords="searchWords('settings.advanced_graphics_rendering.keywords', 'settings.advanced_graphics_rendering.label')"
          v-show="settingsRowVisible('advanced-graphics-rendering')"
          :label="t('settings.advanced_graphics_rendering.label')" control-id="settings-graphics-rendering"
          :help="t('settings.advanced_graphics_rendering.help')"
          :save-state="graphicsRenderingStatus.state.value" :save-error="graphicsRenderingStatus.error.value" :save-retry="graphicsRenderingStatus.retry.value">
          <select id="settings-graphics-rendering" class="settings-input w-full sm:w-auto" :value="graphicsRendering"
            :disabled="graphicsRenderingStatus.state.value === 'saving'" @change="saveGraphicsRendering">
            <option v-for="option in GRAPHICS_RENDERING_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
          </select>
          <template v-if="graphicsRenderingChanged || (graphicsFallback && graphicsRendering === 'software')" #after>
            <p v-if="graphicsFallback && graphicsRendering === 'software'" class="text-xs mt-1" style="color: var(--text-secondary)" data-testid="graphics-fallback-note">{{ fallbackNote(graphicsFallback) }}</p>
            <p v-if="graphicsRenderingChanged" class="text-xs mt-1" style="color: var(--text-secondary)" role="status" data-testid="graphics-restart-note">{{ t("settings.advanced_graphics_rendering.restart_wlib_to_apply") }}</p>
          </template>
        </SettingRow>

        <SettingRow
          data-settings-row="advanced-link-browser"
          data-settings-bound
          :data-keywords="searchWords('settings.advanced_link_browser.keywords', 'settings.advanced_link_browser.label')"
          v-show="settingsRowVisible('advanced-link-browser')"
          :label="t('settings.advanced_link_browser.label')"
          control-id="settings-link-browser"
          :help="t('settings.advanced_link_browser.help')"
          :save-state="linkBrowserStatus.state.value"
          :save-error="linkBrowserStatus.error.value" :save-retry="linkBrowserStatus.retry.value"
          @focusin="ensureBrowsersLoaded"
          @pointerenter="ensureBrowsersLoaded"
        >
          <select
            id="settings-link-browser"
            data-testid="settings-link-browser"
            class="settings-input w-full sm:w-auto"
            :value="linkBrowser"
            :disabled="linkBrowserStatus.state.value === 'saving'"
            @change="saveLinkBrowser"
          >
            <option v-for="option in linkBrowserOptions" :key="option.value" :value="option.value">
              {{ option.label }}
            </option>
          </select>
          <template #after>
            <div class="pt-3 mt-1 border-t space-y-1.5" style="border-color: var(--border)">
              <div class="flex flex-wrap items-center justify-between gap-3">
                <div class="min-w-0 grow basis-56">
                  <label
                    for="settings-link-private-window"
                    class="block text-sm font-medium"
                    :style="{ color: browsersLoaded && !privateWindowState.available ? 'var(--text-muted)' : 'var(--text-primary)' }"
                  >
                    {{ t("settings.advanced_link_browser.open_in_a_private_window") }}
                  </label>
                  <p
                    v-if="browsersLoaded && !privateWindowState.available"
                    id="settings-link-private-reason"
                    data-testid="link-private-reason"
                    class="text-xs mt-0.5"
                    style="color: var(--text-muted)"
                  >
                    {{ privateWindowState.reason }}
                  </p>
                  <p
                    v-else
                    id="settings-link-private-reason"
                    class="text-xs mt-0.5"
                    style="color: var(--text-muted)"
                  >
                    {{ t("settings.advanced_link_browser.applies_to_game_threads") }}
                  </p>
                </div>
                <div class="flex items-center gap-3 shrink-0">
                  <FieldSaveFeedback part="status" class="save-status-slot" :state="linkPrivateStatus.state.value" :error="linkPrivateStatus.error.value" />
                  <label
                    class="relative inline-flex items-center shrink-0"
                    :class="browsersLoaded && !privateWindowState.available ? 'cursor-not-allowed opacity-60' : 'cursor-pointer'"
                  >
                    <input
                      id="settings-link-private-window"
                      data-testid="settings-link-private-window"
                      type="checkbox"
                      role="switch"
                      :checked="linkPrivateWindow && (!browsersLoaded || privateWindowState.available)"
                      :disabled="!browsersLoaded || !privateWindowState.available || linkPrivateStatus.state.value === 'saving'"
                      aria-describedby="settings-link-private-reason"
                      :aria-label="t('settings.advanced_link_browser.open_in_a_private_window')"
                      :aria-invalid="linkPrivateStatus.error.value ? 'true' : undefined"
                      class="sr-only peer"
                      @change="saveLinkPrivateWindow"
                    />
                    <div class="ui-toggle"></div>
                  </label>
                </div>
              </div>
              <FieldSaveFeedback part="error" :state="linkPrivateStatus.state.value" :error="linkPrivateStatus.error.value" :retry="linkPrivateStatus.retry.value" :subject="t('settings.advanced_link_browser.open_in_a_private_window')" />
            </div>
          </template>
        </SettingRow>

        <DataFolderSetting />

        <SettingRow data-settings-row="library-downloads-static-0" data-settings-bound :data-keywords="searchWords('settings.advanced.keywords')" v-show="settingsRowVisible('library-downloads-static-0')"
          :label="(coverCache.count ? t('settings.advanced.label', { number: formatFixed(coverCache.count), size: formatSize(coverCache.bytes) }) : t('settings.advanced.cover_cache_empty'))"
          :help="t('settings.advanced.help')">
          <button class="ui-card-btn ui-card-btn--danger" :disabled="coverCacheBusy || !coverCache.count" @click="deleteCachedCovers">{{ t("settings.advanced.delete_cached_covers") }}</button>
          <template v-if="coverCacheError" #after>
            <p class="save-status-error" role="alert">{{ coverCacheError }}</p>
          </template>
        </SettingRow>

        <SettingRow data-settings-row="advanced-diagnostics" data-settings-bound :data-keywords="searchWords('settings.advanced_diagnostics.keywords', 'settings.advanced_diagnostics.label')" v-show="settingsRowVisible('advanced-diagnostics')"
          :label="t('settings.advanced_diagnostics.label')" :help="t('settings.advanced_diagnostics.help')">
          <RouterLink to="/diagnostics" class="ui-card-btn">{{ t("settings.advanced_diagnostics.open_diagnostics") }}</RouterLink>
        </SettingRow>

        <SettingRow data-settings-row="advanced-release-notes" data-settings-bound :data-keywords="searchWords('settings.advanced_release_notes.keywords', 'settings.advanced_release_notes.label')" v-show="settingsRowVisible('advanced-release-notes')"
          :label="t('settings.advanced_release_notes.label')" :help="t('settings.advanced_release_notes.help')">
          <RouterLink to="/whats-new" class="ui-card-btn" :aria-label="t('settings.advanced_release_notes.open_release_notes')" data-testid="settings-release-notes-open">{{ t("settings.advanced_release_notes.open") }}</RouterLink>
        </SettingRow>

        <SettingRow data-settings-row="onboarding-replay" data-settings-bound :data-keywords="searchWords('settings.onboarding_replay.keywords', 'settings.onboarding_replay.label')" v-show="settingsRowVisible('onboarding-replay')"
          :label="t('settings.onboarding_replay.label')" :help="t('settings.onboarding_replay.help')">
          <button type="button" class="ui-card-btn" @click="onboarding.replay()">{{ t("settings.onboarding_replay.show_setup_again") }}</button>
        </SettingRow>

        <SettingsGroup id="keyboard-shortcuts" :title="t('settings.keyboard_shortcuts.title')" :data-keywords="searchWords('settings.keyboard_shortcuts.keywords', 'settings.keyboard_shortcuts.title')">
          <div data-settings-row="keyboard-shortcuts-static-0" data-settings-bound v-show="settingsRowVisible('keyboard-shortcuts-static-0')">
            <dl class="settings-columns gap-x-6 gap-y-2 text-xs">
              <div
                v-for="shortcut in shortcuts"
                :key="shortcut.action"
                class="flex items-center justify-between gap-3"
              >
                <dt style="color: var(--text-secondary)">{{ shortcut.action }}</dt>
                <dd class="flex gap-1 shrink-0">
                  <kbd v-for="key in shortcut.keys" :key="key">{{ key }}</kbd>
                </dd>
              </div>
            </dl>
          </div>
        </SettingsGroup>

      </section>
        </fieldset>
      </div>
    </div>

  </div>
</template>

<style scoped>
/* No scroll anchoring here: groups that appear after their status loads would move the page on their own.
   A deep link keeps its target at the top itself (pinSection), and needs the scroll position left alone. */
.settings-page { overflow-anchor: none; --settings-target: 36px; }
/* The current section looks like the current page in the sidebar. */
/* Narrow windows have no section list: search and the section menu stay at the top of the page. */
.settings-narrow-bar {
  position: sticky;
  top: 0;
  z-index: 10;
  margin-bottom: 1.5rem;
  padding-block: 0.75rem;
  background: var(--bg-base);
  border-bottom: 1px solid var(--border);
}
.settings-scope-legend {
  max-width: none !important; /* One line, not two: it is no help text. */
  margin-top: 0.5rem;
  font-size: 0.75rem;
  line-height: 1.625rem;
  color: var(--text-muted);
}
.settings-scope-legend .settings-scope { vertical-align: middle; margin-right: 0.125rem; }
.settings-scope-link { color: var(--brand-text); text-decoration: underline; }
.settings-pointer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.25rem 1rem;
  min-height: var(--settings-target);
  padding: 0.625rem 1.5rem;
}
.settings-pointers li:last-child .settings-pointer { padding-bottom: 1rem; border-radius: 0 0 var(--radius-xl) var(--radius-xl); }
.settings-pointer:hover { background: var(--bg-raised); }
.settings-pointer:focus-visible { outline: 2px solid var(--brand); outline-offset: -2px; }
.settings-pointer-open {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  flex-shrink: 0;
  font-size: 0.75rem;
  font-weight: 600;
  color: var(--brand-text);
}
.settings-card {
  background: var(--bg-surface);
  border: 1px solid var(--border);
}

@media (any-pointer: coarse) {
  .settings-page { --settings-target: 44px; }
}
#appearance :is(button, select, .accent-swatch) {
  min-width: var(--settings-target);
  min-height: var(--settings-target);
}
.accent-swatch {
  position: relative;
  width: var(--settings-target);
  height: var(--settings-target);
  border-radius: var(--radius-full);
  border: 2px solid transparent;
  cursor: pointer;
  box-shadow: inset 0 0 0 1px var(--overlay-border);
}

.accent-swatch:focus-visible,
.accent-swatch:focus-within {
  outline: 2px solid var(--text-primary);
  outline-offset: 2px;
}

.accent-swatch-selected {
  border-color: var(--bg-surface);
  box-shadow: 0 0 0 2px var(--text-primary);
}

.accent-swatch-custom {
  border: 0;
  background: conic-gradient(#f87171, #facc15, #4ade80, #22d3ee, #818cf8, #e879f9, #f87171);
  overflow: hidden;
}

.accent-color-input {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  opacity: 0;
  cursor: pointer;
}

/* One choice of a few, side by side (Theme, Text size, Animate covers). The chosen one has the look of a chosen
   filter pill: an accent edge on the accent glow, and a check so it does not depend on the color. --brand-mark keeps
   the edge at 3:1 or more for each accent, also a custom one. The border is always there, so nothing moves. */
.motion-toggle {
  display: inline-flex;
  /* In a phone-width window the options wrap inside the card instead of running past its edge. */
  flex-wrap: wrap;
  max-width: 100%;
  padding: 0.25rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--bg-raised);
}
.motion-option {
  display: inline-flex;
  /* Wrapped options share each line's width, so the second line does not hang off one side. */
  flex: 1 1 auto;
  align-items: center;
  justify-content: center;
  gap: 0.25rem;
  padding: 0.375rem 0.75rem;
  border: 1px solid transparent;
  border-radius: var(--radius-md);
  font-size: 0.75rem;
  font-weight: 600;
  line-height: 1rem;
  color: var(--text-secondary);
  transition: background-color var(--motion-fast) ease, border-color var(--motion-fast) ease, color var(--motion-fast) ease;
}
.motion-option-check { width: 0.875rem; height: 0.875rem; flex-shrink: 0; stroke-width: 2.5; }
.motion-option:hover:not(:disabled) { color: var(--text-primary); background: var(--surface-hover); }
.motion-option[aria-pressed="true"],
.motion-option[aria-pressed="true"]:hover:not(:disabled) {
  border-color: var(--selected-border);
  background: var(--selected-bg);
  color: var(--selected-text);
}
.motion-option:disabled { color: var(--text-muted); cursor: not-allowed; }
/* Disabled (DESIGN.md): a dashed edge and muted text; the check still shows the choice. */
.motion-option[aria-pressed="true"]:disabled {
  border: 1px dashed var(--text-muted);
  background: transparent;
  color: var(--text-muted);
}

kbd {
  font-family: var(--font-data);
  font-size: 0.75rem;
  padding: 0.1rem 0.4rem;
  border-radius: var(--radius-sm);
  background: var(--bg-overlay);
  border: 1px solid var(--border-hover);
  color: var(--text-primary);
}
</style>

<style>
/* Settings text: help and body text wrap without a single word on the last line, and titles balance their lines.
   Not scoped, so it reaches the rows that live in child components. */
.settings-page :is(p, li, dd, .settings-disclosure-body) { text-wrap: pretty; }
.settings-page :is(h2, h3, h4, h5, h6, .setting-row-label) { text-wrap: balance; }
.settings-page :is(.ui-card-btn, .settings-nav-item, .settings-group-toggle, .settings-input) {
  min-height: var(--settings-target);
}
/* Buttons with only an icon. */
.settings-page :is(.settings-icon-btn, .ui-icon-btn) { min-width: var(--settings-target); min-height: var(--settings-target); }
.settings-page .settings-icon-btn { padding-inline: 0.5rem; }
/* Focus from outside the page has no focusout, so the scroll padding is still on: this margin cancels it here. */
.settings-section-head :is(a, button) { scroll-margin-top: calc(-1 * var(--settings-heading-height, 0px)); }
/* A section heading with its quiet Help link on the right. */
.settings-section-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0 0.5rem;
}
.settings-section-head > .settings-help-link { margin-left: auto; }
/* Each section's heading block stays at the top of the content area while
   its section scrolls; the next card pushes it away. Not scoped, so it also
   reaches the sections that live in child components. */
.settings-sections > section[id] > :first-child {
  position: sticky;
  /* Under the narrow windows' search bar (0 when the section list shows). */
  top: var(--settings-sticky-top, 0px);
  z-index: 5;
  /* -1px: the first block's top line lies under this line, so there is never a double line. */
  margin: -1.5rem -1.5rem -1px;
  padding: 0.75rem 1.5rem;
  min-height: calc(var(--settings-target) + 1.5rem + 1px);
  border-bottom: 1px solid var(--border);
  border-radius: calc(var(--radius-xl) - 1px) calc(var(--radius-xl) - 1px) 0 0;
  background: var(--bg-surface);
}
.settings-sections > section[id] h3.ui-section-heading {
  font-size: 1.25rem;
  line-height: 1.75rem;
  font-weight: 700;
}
/* Closed groups form a compact list. The entire row is a toggle. */
.settings-sections > section[id] > .settings-group.settings-group-collapsed:not(:first-child):not(:empty) {
  padding-top: 0;
  margin-block-end: 0;
}
.settings-group-collapsed .settings-group-toggle { padding-block: 0.625rem; }
/* Every block in a section draws its own top line (the same as .ui-card-row), so a block that settings search
   hides with v-show also hides its line. No sibling selectors: hidden blocks stay in the DOM. A table continues
   the block above it and gets no line. An empty block (nothing to show yet) draws no line either. */
.settings-sections > section[id] > :not(:first-child):not(table):not(:empty):not(.ui-callout) {
  border-top: 1px solid var(--border);
  padding-top: var(--row-gap, 1.25rem);
}
</style>
