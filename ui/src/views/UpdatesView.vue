<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { usePageResume } from "../composables/usePageResume";
import { refreshEventGameIds } from "../utils/libraryRefresh";
import { useSitesOff } from "../composables/useSitesOff";
import RowCover from "../components/RowCover.vue";
import { refreshRunningGames } from "../composables/useRunningGames";
import { ref, useTemplateRef, onMounted, onUnmounted, computed, watch, nextTick } from "vue";
import { useEventListener } from "../composables/useEventListener";
import MenuButton, { type MenuButtonItem } from "../components/MenuButton.vue";
import UpdateSettingsDialog from "../components/UpdateSettingsDialog.vue";
import ChangelogDialog from "../components/ChangelogDialog.vue";
import TText from "../components/TText.vue";
import { changelogTarget } from "../utils/gameChangelog";
import { useRoute, useRouter } from "vue-router";
import { UPDATE_SETTINGS_HASH } from "../utils/settingsPointers";
import {
  IconAlertTriangle,
  IconArrowUp,
  IconCheck,
  IconChevronDown,
  IconChevronRight,
  IconClock,
  IconCopy,
  IconDownload,
  IconExternalLink,
  IconFileZip,
  IconFolder,
  IconInfoCircle,
  IconLoader2,
  IconPlayerSkipForward,
  IconReload,
  IconSettings,
  IconSparkles,
  IconX,
} from "@tabler/icons-vue";
import { api, onWebviewReady } from "../services/api";
import { errorReason, notify, notifyError, notifyUndo } from "../utils/toast";
import { runBulk, versionSnapshot } from "../utils/bulkActions";
import { isPendingRemoval } from "../utils/pendingRemovals";
import { gamesStore } from "../composables/useGamesStore";
import { openInstallArchive } from "../utils/installArchive";
import {useUpdateDownloads} from "../composables/useUpdateDownloads";
import { gameDownloadStatus, isUnfinished } from "../utils/downloadQueue";
const updateDownloads = useUpdateDownloads();
import { downloadSites, latestSiteLabel } from "../utils/lewdcorner";
import { hasCheckSource, updateCheckDescription } from "../utils/gameSources";
import { hasAvailableUpdate } from "../utils/libraryGames";
import { getSafeNotesLinkUrl, renderedLinkHref } from "../utils/notesLinks";
import { copyPageLinkText, gamePage, libraryOpenQuery, openPageText } from "../utils/storeLinks";
import { APP_RELEASE_EVENT, APP_UPDATE_HASH, isNewerVersion } from "../utils/appVersion";
import { loadPlatformCapabilities } from "../utils/platformCapabilities";
import { downloadReviewIds, takeDownloadReview } from "../utils/downloadReview";
import { bulkDownloadDecision, type HostPlatform } from "../utils/updateDownloads";
import {
  autoCheckText,
  lastCheckText,
  shouldAdoptBackgroundCheck,
  updateCheckAnnouncement,
  updateCheckErrorText,
  updateCheckSummary,
  updatesEmptyState,
  type UpdateCheckTone,
  updateTrackingNote,
} from "../utils/updateCheck";
import {
  foldedResultIds,
  isSilentProviderLine,
  retryDisabledReason,
  sourceFailureLines,
  type SourceFailureLine,
} from "../utils/sourceHealth";
import type { BulkUpdateStartResponse, DownloadOffer, GameRecord, SourceHealthRow, UpdateStatusResponse } from "../services/api";
import { renderReleaseNotes } from "../utils/releaseNotesHtml";
import { useAppUpdate } from "../composables/useAppUpdate";
import { formatFixed, formatTime, t, tCountPlain } from "../i18n";
import { appUpdateCardView, type AppUpdateAction } from "../utils/appUpdateView";
import { copyText } from "../utils/copyText";
import { copyLink } from "../utils/copyLink";
import type { AppUpdateMethod, AutoCheckFrequency } from "../services/api";
import { startPoller, type Poller } from "../utils/polling";

interface AppUpdateState {
  version: string;
  /** Sanitized HTML of the release notes part; "" when the release has none. */
  notesHtml: string;
  url: string;
  /** "release-page" when wLib cannot update this install by itself. */
  method: AppUpdateMethod;
  /** Why an updatable install still uses the release page. */
  blockedReason: string;
}

const router = useRouter();
const route = useRoute();
const games = gamesStore.games;
const markingUpdatedIds = ref(new Set<number>());
const recheckingIds = ref(new Set<number>());
const downloadOffers = ref(new Map<number, DownloadOffer>());
const changelogGame = ref<GameRecord | null>(null);
const openChangelog = (game: GameRecord) => {
  changelogGame.value = game;
};

let offersRequest = 0;
const loadDownloadOffers = async () => {
  const request = ++offersRequest;
  try {
    const result = await api.findDownloadOffers();
    if (request !== offersRequest) return;
    const offers = result?.success ? result.offers || [] : [];
    downloadOffers.value = new Map(offers.map((offer) => [offer.game_id, offer]));
  } catch (e) {
    console.error("Failed to load download offers", e);
  }
};

// The game's download, as a short status that opens the Downloads page.
const downloadStatus = (gameId: number): string => gameDownloadStatus(updateDownloads.updateJobFor(gameId));
const hasUnfinishedDownload = (gameId: number): boolean => {
  const job = updateDownloads.updateJobFor(gameId);
  return !!job && isUnfinished(job);
};
const openDownloads = () => { void router.push("/downloads"); };

// "Install found archive" preselects the archive wLib found; "Install from file"
// opens the dialog without it, so the user can choose another file.
const installUpdate = (game: GameRecord, useOffer = true) => {
  if (status.value.running) return;
  openInstallArchive({
    gameId: game.id,
    archivePath: useOffer ? downloadOffers.value.get(game.id)?.archive_path : undefined,
  });
};

const openGame = (game: GameRecord) => {
  void router.push({ path: "/", query: libraryOpenQuery(game) });
};

const recheck = async (game: GameRecord) => {
  if (!canCheckGame(game) || recheckingIds.value.has(game.id) || status.value.running) return;
  recheckingIds.value.add(game.id);
  try {
    const result = await api.checkGameForUpdates(game.id);
    if (!result?.success) {
      // Same plain words as the failed checks list; technical text in brackets.
      const { message, detail } = updateCheckErrorText(result ?? {});
      notifyError(`${game.title}: ${message}${detail ? ` (${detail})` : ""}`);
      // The game's record has the time of the failed check.
      void gamesStore.refreshGames([game.id]);
      return;
    }
    if (result.no_version) {
      notify(`${game.title}: ${result.note ?? t("updates.page.checked_no_version_to_compare")}`, "success");
      return;
    }
    if (result.note) notify(result.note, "info");
    if (result.newly_abandoned) notify(t("updates.page.was_abandoned_by_its_developer", { title: game.title }), "info");
    if (result.newly_finished) {
      notify(t("updates.page.was_completed_by_its_developer", { title: game.title }), "success");
      return;
    }
    notify(
      result.has_update
        ? t("updates.page.latest_version", { title: game.title, version: result.version })
        : t("updates.page.no_newer_version", { title: game.title, version: result.version }),
      "success",
    );
  } catch (error) {
    notifyError(t("updates.page.could_not_check_for_updates", { title: game.title, reason: errorReason(error) }));
  } finally {
    recheckingIds.value.delete(game.id);
  }
};

const markAsUpdated = async (game: GameRecord) => {
  if (markingUpdatedIds.value.has(game.id) || status.value.running) return;
  markingUpdatedIds.value.add(game.id);
  try {
    const result = await runBulk([game], (item) => api.markGameUpdated(item),
      (item) => versionSnapshot(item, (id, fields) => api.updateGame(id, fields)));
    if (result.failed || !result.changed) throw new Error("not saved");
    notifyUndo(t("updates.page.installed_version_set", { title: game.title, version: game.latest_version?.trim() ?? "" }), result.undo);
  } catch {
    notifyError(t("updates.page.could_not_mark_as_updated", { title: game.title }));
  } finally {
    markingUpdatedIds.value.delete(game.id);
  }
};
const skipVersion = async (game: GameRecord) => {
  if (status.value.running) return;
  const result = await runBulk([game], (item) => api.updateGame(item.id, { skipped_version: item.latest_version || "" }), (item) => {
    const previous = item.skipped_version || "";
    return () => api.updateGame(item.id, { skipped_version: previous });
  });
  if (result.failed) notifyError(t("updates.page.could_not_skip_the_new", { title: game.title }));
  else notifyUndo(t("updates.page.skipping_version", { title: game.title, version: game.latest_version ?? "" }), result.undo, { key: `skip-version:${game.id}` });
};
const status = ref<UpdateStatusResponse>({
  running: false,
  total: 0,
  checked: 0,
  current: "",
  results: [],
  source_failures: [],
  delay_seconds: 2,
});
const sourceHealthRows = ref<SourceHealthRow[]>([]);
const expandedSites = ref(new Set<string>());
const nowMs = ref(Date.now());
let retryClock: ReturnType<typeof setInterval> | null = null;

const loadSourceHealth = async () => {
  try {
    const res = await api.getSourceHealth();
    if (res && res.success !== false) {
      sourceHealthRows.value = res.rows ?? [];
    }
  } catch (e) {
    console.error("Failed to load source health", e);
  }
};

const handleSourceHealthEvent = () => {
  void loadSourceHealth();
};

const toggleProviderLine = (site: string) => {
  const next = new Set(expandedSites.value);
  if (next.has(site)) next.delete(site);
  else next.add(site);
  expandedSites.value = next;
};
const lastCheckTime = ref("");
const autoCheckFreq = ref<AutoCheckFrequency>("weekly");
// On until the setting is read, so the dialog never flashes a false "off" note.
const autoCheckCatalog = ref(true);
const desktopNotifications = ref(true);
const savingNotifications = ref(false);
const notificationSettingLoaded = ref(false);
const notificationSettingError = ref("");
const lcEnabled = ref(false);
const catalogEnabled = ref(false);
const providers = ref<Awaited<ReturnType<typeof api.getSettings>>["providers"]>([]);
const sitesOff = useSitesOff();
const canCheckGame = (game: GameRecord) => hasCheckSource(game, sitesOff.value);
const lcPlus = ref(false);
const hasDownloadSite = (game: GameRecord) => downloadSites(game, {
  lc_plus: lcPlus.value,
  sites_off: sitesOff.value,
}).length > 0;
const loadUpdateSettings = async () => {
  notificationSettingError.value = "";
  try {
    const settings = await api.getSettings();
    lcEnabled.value = !!settings.lc_enabled;
    catalogEnabled.value = !!settings.catalog_enabled;
    providers.value = settings.providers || [];
    lcPlus.value = !!settings.lc_plus;
    desktopNotifications.value = settings.update_notifications !== false;
    notificationSettingLoaded.value = true;
  } catch (error) {
    notificationSettingError.value = t("updates.page.could_not_load_desktop_notifications", { reason: String(error) });
  }
};
const setDesktopNotifications = async (event: Event) => {
  const enabled = (event.target as HTMLInputElement).checked;
  savingNotifications.value = true;
  try {
    const result = await api.saveSettings({ update_notifications: enabled });
    if (!result.success) throw new Error(result.error || t("updates.page.could_not_save_desktop_notifications"));
    desktopNotifications.value = enabled;
  } catch (error) {
    (event.target as HTMLInputElement).checked = desktopNotifications.value;
    notifyError(String(error));
  } finally {
    savingNotifications.value = false;
  }
};
const lastAutoCheck = ref("");
let statusPoller: Poller | null = null;
let statusRequest = 0;
// Set when the view unmounts: onWebviewReady may answer after that, and it must
// not leave a status poll running for a page that is gone.
let disposed = false;

// App Update State
const appUpdate = ref<AppUpdateState | null>(null);
const appUpdateLoading = ref(true);
const currentVersion = ref("");

const loadGames = () => gamesStore.refresh();

const loadAutoCheckSetting = async () => {
  try {
    const s = await api.getAutoCheckSetting();
    if (s && s.success === false) {
      console.error("Failed to load auto-check setting:", s.error);
    } else if (s) {
      autoCheckFreq.value = s.frequency || "weekly";
      lastAutoCheck.value = s.last_check || "";
      autoCheckCatalog.value = s.catalog_enabled;
    }
  } catch (e) {
    console.error("Failed to load auto-check setting", e);
  }
};

const setFrequency = async (freq: AutoCheckFrequency) => {
  // Restore the previous choice on failure so the selector matches what is saved.
  const previous = autoCheckFreq.value;
  autoCheckFreq.value = freq;
  try {
    const res = await api.setAutoCheckSetting(freq);
    if (res && res.success === false) {
      if (autoCheckFreq.value === freq) autoCheckFreq.value = previous;
      notifyError(t("updates.page.could_not_save_the_automatic", { reason: errorReason(res.error) }));
    }
  } catch (e) {
    console.error("Failed to set frequency", e);
    if (autoCheckFreq.value === freq) autoCheckFreq.value = previous;
    notifyError(t("updates.page.could_not_save_the_automatic", { reason: errorReason(e) }));
  }
};

const startingCheck = ref(false);
const statusError = ref("");

// The optimistic snapshot keeps the "Cancel" state honest while the first
// status read is in flight, so a failed read can't make the view look idle.
const applyRunningCheck = (started: BulkUpdateStartResponse) => {
  status.value = {
    ...status.value,
    running: true,
    outcome: "running",
    cancelling: false,
    total: Number(started.total) || status.value.total,
    checked: 0,
    current: "",
    results: [],
    delay_seconds: Number(started.delay_seconds) || status.value.delay_seconds,
  };
};

const startCheck = async (ids?: number[]) => {
  if (startingCheck.value || status.value.running || bulkDownloading.value) return;
  startingCheck.value = true;
  try {
    const result = await api.checkAllUpdates(ids);
    if (result && result.success === false) {
      notifyError(t("updates.page.could_not_start_the_update", { reason: errorReason(result.error) }));
    } else if (result && result.success) {
      statusError.value = "";
      lastCheckTime.value = formatTime(new Date());
      applyRunningCheck(result);
      startPolling();
    }
  } catch (e) {
    console.error("Failed to start update check", e);
    notifyError(t("updates.page.could_not_start_the_update", { reason: errorReason(e) }));
  } finally {
    startingCheck.value = false;
  }
};

const cancelCheck = async () => {
  if (status.value.cancelling) return;
  try {
    const result = await api.cancelUpdateCheck();
    if (result && result.success === false) {
      notifyError(t("updates.page.could_not_stop_the_update", { reason: errorReason(result.error) }));
    }
  } catch (e) {
    console.error("Failed to cancel", e);
    notifyError(t("updates.page.could_not_stop_the_update", { reason: errorReason(e) }));
  }
};

// Without a readable status the loop cannot see the check finish, so keeping it
// alive would poll every 2 s forever and never run the completion handlers.
const stopPolling = () => {
  if (statusPoller) {
    statusPoller.stop();
    statusPoller = null;
  }
};

const failPolling = (message: string) => {
  stopPolling();
  statusError.value = message;
};

const pollStatus = async () => {
  const request = ++statusRequest;
  try {
    const s = await api.getUpdateStatus();
    if (request !== statusRequest) return;
    if (s && s.success === false) {
      console.error("Poll status failed:", s.error);
      failPolling(
        t("updates.page.could_not_read_the_update_check", { reason: s.error || t("frame.unknown_error") }),
      );
    } else if (s) {
      statusError.value = "";
      status.value = s;
      if (!s.running) {
        stopPolling();
        await loadGames();
        await loadAutoCheckSetting();
        await loadDownloadOffers();
        await loadSourceHealth();
      }
    }
  } catch (e) {
    if (request !== statusRequest) return;
    console.error("Poll failed", e);
    failPolling(t("updates.page.could_not_read_the_update_check", { reason: String(e) }));
  }
};

const startPolling = () => {
  if (disposed) return;
  stopPolling();
  // Reads status only; slows to 30 s while the window is inactive and runs at
  // once when it becomes active again (utils/polling.ts).
  statusPoller = startPoller(pollStatus, () => 2000);
  statusPoller.runNow();
};

const retryStatus = () => {
  statusError.value = "";
  startPolling();
};

const openInBrowser = async (url?: string) => {
  if (!url) return;
  try {
    const result = await api.openInBrowser(url);
    if (result && result.success === false) notifyError(result.error || t("updates.page.could_not_open_the_link"));
  } catch (error) {
    notifyError(String(error));
  }
};

// Release notes are rendered as HTML. A plain link would navigate the whole
// WebView away from wLib, so http(s) links open in the system browser instead
// and anything else is swallowed.
const openNotesLink = (event: MouseEvent) => {
  const href = renderedLinkHref(event.target);
  if (href === null) return;
  event.preventDefault();
  const url = getSafeNotesLinkUrl(href);
  if (url) void openInBrowser(url);
};

const progress = computed(() => {
  if (!status.value.total) return 0;
  return Math.round((status.value.checked / status.value.total) * 100);
});


const statusDelaySeconds = computed(() => {
  const raw = Number(status.value.delay_seconds);
  if (!Number.isFinite(raw) || raw <= 0) return 5;
  return raw;
});

const gamesWithUpdates = computed(() => {
  return status.value.results.filter((r) => r.has_update);
});

const gamesWithErrors = computed(() => {
  return status.value.results.filter((r) => r.error);
});
// Each failed check in plain words; the raw text stays for a title and,
// when it is technical, as a muted detail for bug reports.
const failedChecks = computed(() => gamesWithErrors.value.map((result) => {
  const text = updateCheckErrorText(result);
  return { id: result.id, title: result.title, raw: result.error, ...text };
}));

const providerLines = computed(() =>
  sourceFailureLines(
    status.value.source_failures ?? [],
    sourceHealthRows.value,
    games.value,
    nowMs.value,
  ),
);

const foldedBySite = computed(() => {
  const byId = new Map(failedChecks.value.map((item) => [item.id, item]));
  const map = new Map<string, typeof failedChecks.value>();
  for (const line of providerLines.value) {
    const ids = foldedResultIds(line, status.value.results);
    const items = ids
      .map((id) => byId.get(id))
      .filter((item): item is (typeof failedChecks.value)[number] => !!item);
    map.set(line.site, items);
  }
  return map;
});

const foldedRows = (line: SourceFailureLine) => foldedBySite.value.get(line.site) ?? [];

const unfoldedFailedChecks = computed(() => {
  const folded = new Set<number>();
  for (const items of foldedBySite.value.values()) {
    for (const item of items) folded.add(item.id);
  }
  return failedChecks.value.filter((item) => !folded.has(item.id));
});

const lineRetryReason = (line: SourceFailureLine): string => {
  if (bulkDownloading.value) return BULK_DOWNLOAD_REASON;
  return retryDisabledReason(line, status.value.running || startingCheck.value, nowMs.value);
};

const recheckSourceLine = (event: MouseEvent, line: SourceFailureLine) => {
  if (lineRetryReason(line) || !line.retryGameIds.length) return;
  void startCheckFrom(event, line.retryGameIds);
};

const syncRetryClock = () => {
  const hasFutureRetry = providerLines.value.some((line) => {
    const ms = Date.parse(line.retryAt);
    return Number.isFinite(ms) && ms > nowMs.value;
  });
  if (hasFutureRetry && retryClock === null && !disposed) {
    retryClock = setInterval(() => {
      nowMs.value = Date.now();
      syncRetryClock();
    }, 1000);
  } else if (!hasFutureRetry && retryClock !== null) {
    clearInterval(retryClock);
    retryClock = null;
  }
};
watch(providerLines, syncRetryClock, { immediate: true });

const statusFailure = computed(() => {
  const { error, error_code, http_status, retry_after, error_reason } = status.value;
  return { error, error_code, http_status, retry_after, error_reason };
});
// The one statement of a finished check (see updateCheckSummary); the
// announcer starts with the same words.
const checkSummary = computed(() => (status.value.running ? null : updateCheckSummary({
  outcome: status.value.outcome,
  total: status.value.total,
  checked: status.value.checked,
  ...statusFailure.value,
  errors: gamesWithErrors.value.length,
})));
const TONE_COLOR: Record<UpdateCheckTone, string> = {
  success: "var(--success-text)",
  warning: "var(--warning-text)",
  danger: "var(--danger-text)",
  neutral: "var(--text-secondary)",
};

const gamesWithNotes = computed(() => status.value.results.filter((result) => result.note));
// Muted games are checked only when chosen; their update is not offered.
const mutedResults = computed(() => status.value.results.filter((result) => (result.archived || result.checks_off) && !result.error));

const persistedUpdates = computed(() => {
  return games.value.filter((game) => !isPendingRemoval(game.id) && hasAvailableUpdate(game));
});

let review = takeDownloadReview(router.currentRoute.value);
const cancelReview = () => { review = undefined; };
const downloadSelectedButton = useTemplateRef<HTMLButtonElement>("downloadSelectedButton");
const selectedUpdateIds = ref(new Set<number>());
const bulkBusy = ref(false);
watch(() => persistedUpdates.value.map((game) => game.id), (ids) => {
  const visible = new Set(ids);
  selectedUpdateIds.value = new Set([...selectedUpdateIds.value].filter((id) => visible.has(id)));
});
const applyDownloadReview = async () => {
  if (!review || disposed) return;
  const ids = downloadReviewIds(persistedUpdates.value, game => ({
    canDownload: hasDownloadSite(game),
    running: updateDownloads.runningGames.value.includes(game.id),
    downloadJob: updateDownloads.updateJobFor(game.id),
  }), review);
  review = undefined;
  if (!ids.size) {
    notify(t("updates.page.none_of_the_selected_updates"), "info");
    return;
  }
  selectedUpdateIds.value = ids;
  await nextTick();
  downloadSelectedButton.value?.focus({ preventScroll: true });
  downloadSelectedButton.value?.scrollIntoView({ block: "center" });
  announce(tCountPlain("updates.page.updates_selected_from_library", ids.size));
};
const toggleAllUpdates = (event: Event) => {
  selectedUpdateIds.value = (event.target as HTMLInputElement).checked ? new Set(persistedUpdates.value.map((game) => game.id)) : new Set();
};
// Download selected: one game at a time, with the build picker's own preselection.
// File hosts only (never RPDL). Games without a clear build get a row note.
const bulkDownloading = ref(false);
const bulkDownloadCancelled = ref(false);
const bulkDownloadProgress = ref({ index: 0, total: 0, title: "" });
const needsChoice = ref(new Map<number, string>());
const BULK_DOWNLOAD_REASON = t("updates.page.wait_for_download_selected");
const bulkDownload = async () => {
  if (status.value.running || startingCheck.value || bulkBusy.value || bulkDownloading.value) return;
  const selected = persistedUpdates.value.filter((game) => selectedUpdateIds.value.has(game.id));
  if (!selected.length) return;
  bulkDownloading.value = true;
  bulkDownloadCancelled.value = false;
  announce(tCountPlain("updates.page.preparing_downloads_for_games", selected.length));
  let queued = 0, choose = 0, skipped = 0;
  try {
    const capabilities = await loadPlatformCapabilities();
    const host: HostPlatform = capabilities.platform === "windows" ? "windows" : "linux";
    for (const [index, game] of selected.entries()) {
      if (bulkDownloadCancelled.value) break;
      bulkDownloadProgress.value = { index: index + 1, total: selected.length, title: game.title };
      if (downloadDisabledReason(game) || !hasDownloadSite(game)) { skipped++; continue; }
      let reason = "";
      try {
        const decision = bulkDownloadDecision(await api.getUpdateDownloadLinks(game.id, ""), host);
        if (decision.kind === "start") {
          const started = await api.startUpdateDownload(game.id, decision.mirror.link_id, null);
          if (!started.success) reason = t("updates.page.download_did_not_start", { reason: started.error || t("downloads.bulk.unknown_error") });
        } else reason = decision.reason;
      } catch (error) {
        reason = t("updates.page.links_did_not_load", { reason: error instanceof Error ? error.message : String(error) });
      } finally {
        try { await api.closeUpdateDownloadLinks(game.id); } catch (error) { console.warn("Could not close the download links", error); }
      }
      const next = new Map(needsChoice.value);
      if (reason) { next.set(game.id, reason.replace(/\.+$/, "")); choose++; }
      else { next.delete(game.id); queued++; }
      needsChoice.value = next;
    }
  } catch (error) {
    notifyError(t("updates.page.download_selected_stopped", { reason: error instanceof Error ? error.message : String(error) }));
  } finally {
    const stopped = bulkDownloadCancelled.value;
    bulkDownloading.value = false;
    bulkDownloadCancelled.value = false;
    selectedUpdateIds.value = new Set();
    updateDownloads.refresh();
    // Three counts, so three clauses with their own plural forms.
    const clauses = {
      queued: tCountPlain("updates.page.bulk_result.queued", queued),
      choice: tCountPlain("updates.page.bulk_result.choice", choose),
      skipped: tCountPlain("updates.page.bulk_result.skipped", skipped),
    };
    const message = stopped
      ? t("updates.page.bulk_result.stopped", clauses)
      : t("updates.page.bulk_result.done", clauses);
    notify(message, queued ? "success" : "info", "", { label: t("updates.page.open_downloads"), run: openDownloads });
    announce(message);
  }
};
const cancelBulkDownload = () => { bulkDownloadCancelled.value = true; };
// The note goes away when a download starts for the game or its row leaves.
watch([() => persistedUpdates.value.map((game) => game.id), () => updateDownloads.jobs.value], ([ids]) => {
  if (!needsChoice.value.size) return;
  const visible = new Set(ids);
  const next = new Map([...needsChoice.value].filter(([id]) => visible.has(id) && !hasUnfinishedDownload(id)));
  if (next.size !== needsChoice.value.size) needsChoice.value = next;
});

const bulkUpdate = async (action: "updated" | "skip" | "check") => {
  if (status.value.running || startingCheck.value || bulkBusy.value || bulkDownloading.value) return;
  const selected = persistedUpdates.value.filter((game) => selectedUpdateIds.value.has(game.id));
  if (action === "check") {
    const ids = selected.filter(canCheckGame).map((game) => game.id);
    // An empty list would check every game, not none.
    if (ids.length) await startCheck(ids);
    return;
  }
  bulkBusy.value = true;
  const result = await runBulk(selected, (game) => action === "updated" ? api.markGameUpdated(game) : api.updateGame(game.id, { skipped_version: game.latest_version || "" }), (game) => {
    if (action === "updated") return versionSnapshot(game, (id, fields) => api.updateGame(id, fields));
    const previous = game.skipped_version || "";
    return () => api.updateGame(game.id, { skipped_version: previous });
  });
  bulkBusy.value = false;
  const done = action === "updated"
    ? tCountPlain("updates.page.games_marked_updated", result.changed)
    : tCountPlain("updates.page.skipping_the_new_version", result.changed);
  const notDone = [result.skipped ? t("updates.page.skipped", { skipped: result.skipped }) : "", result.failed ? t("updates.page.failed", { failed: result.failed }) : ""].filter(Boolean).join(t("common.list_separator"));
  if (result.changed) notifyUndo(notDone
    ? t("updates.page.bulk_changed_not_all", { done, not_done: notDone })
    : t("updates.page.bulk_changed", { done }), result.undo);
  else notifyError(notDone
    ? t("updates.page.no_games_changed_not_done", { not_done: notDone })
    : t("updates.page.no_games_changed"));
};

// Each row has one split button. The main part is the most direct way to get
// the new version; the menu lists every other action that applies.
type UpdateMainAction = "install-offer" | "download" | "install-file";
const CHECK_RUNNING_REASON = t("updates.page.wait_for_the_update_check");

const updateMainAction = (game: GameRecord): UpdateMainAction => {
  if (downloadOffers.value.get(game.id)) return "install-offer";
  if (hasDownloadSite(game)) return "download";
  return "install-file";
};

const downloadDisabledReason = (game: GameRecord): string => {
  if (updateDownloads.runningGames.value.includes(game.id)) return t("updates.page.close_the_game_before");
  if (hasUnfinishedDownload(game.id)) return t("updates.page.download_for_this_game");
  return "";
};

const updateMainDisabled = (game: GameRecord): boolean =>
  bulkDownloading.value || (updateMainAction(game) === "download" ? !!downloadDisabledReason(game) : status.value.running);

const updateMainTitle = (game: GameRecord): string => {
  if (bulkDownloading.value) return BULK_DOWNLOAD_REASON;
  const action = updateMainAction(game);
  if (action === "download") return downloadDisabledReason(game) || t("updates.page.choose_a_build");
  if (status.value.running) return CHECK_RUNNING_REASON;
  if (action === "install-offer") return t("updates.page.install_from", { path: downloadOffers.value.get(game.id)?.archive_path ?? "" });
  return t("updates.page.install_the_new_version");
};

const updateMenuItems = (game: GameRecord): MenuButtonItem[] => {
  const main = updateMainAction(game);
  const running = status.value.running;
  const items: MenuButtonItem[] = [];
  if (hasDownloadSite(game) && main !== "download") {
    const reason = downloadDisabledReason(game);
    items.push({ id: "download", label: t("updates.page.download_update"), icon: IconDownload, disabled: !!reason, disabledReason: reason });
  }
  if (main !== "install-file") {
    items.push({ id: "install-file", label: t("updates.page.install_from_file"), icon: IconFileZip, disabled: running, disabledReason: CHECK_RUNNING_REASON });
  }
  const marking = markingUpdatedIds.value.has(game.id);
  items.push({
    id: "mark", label: t("updates.page.mark_updated"), icon: IconCheck, disabled: marking || running,
    disabledReason: running ? CHECK_RUNNING_REASON : t("updates.page.marking_this_game_updated"),
  });
  items.push({ id: "skip", label: game.latest_version ? t("updates.page.skip_this_version", { version: game.latest_version }) : t("updates.page.skip_version"), icon: IconPlayerSkipForward, disabled: running, disabledReason: CHECK_RUNNING_REASON });
  let recheckReason = "";
  if (!canCheckGame(game)) recheckReason = t("updates.page.this_game_has_no_update");
  else if (running) recheckReason = CHECK_RUNNING_REASON;
  else if (recheckingIds.value.has(game.id)) recheckReason = t("updates.page.checking_this_game_now");
  items.push({ id: "recheck", label: t("updates.page.re_check"), icon: IconReload, disabled: !!recheckReason, disabledReason: recheckReason });
  const page = gamePage(game, game.latest_site);
  if (page) {
    items.push({ id: "thread", label: openPageText(page), icon: IconExternalLink });
    items.push({ id: "copy-thread", label: copyPageLinkText(page), icon: IconCopy });
  }
  return items;
};

const runUpdateMain = (game: GameRecord) => {
  const action = updateMainAction(game);
  if (action === "download") updateDownloads.open(game);
  else installUpdate(game, action === "install-offer");
};

const chooseUpdateMenuItem = (game: GameRecord, id: string) => {
  if (id === "download") updateDownloads.open(game);
  else if (id === "install-file") installUpdate(game, false);
  else if (id === "mark") void markAsUpdated(game);
  else if (id === "skip") void skipVersion(game);
  else if (id === "recheck") void recheck(game);
  else if (id === "thread") void openInBrowser(gamePage(game, game.latest_site)?.url ?? "");
  else if (id === "copy-thread") void copyLink(gamePage(game, game.latest_site)?.url ?? "");
};

// When a row leaves while focus is in it (or focus was lost), move focus to
// the main part of the row now at the same place, else the previous row, else
// "Check all games" (in the header, or in the first-run card). Rows that animate out still hold the leave class.
const checkActions = useTemplateRef<HTMLElement>("checkActions");
const focusUpdateRow = (index: number) => {
  const rows = [...document.querySelectorAll<HTMLElement>("[data-update-row]")]
    .filter((row) => !row.classList.contains("list-leave-active") && !row.classList.contains("list-leave-from"));
  const target = rows[index] ?? rows[rows.length - 1];
  const main = target?.querySelector<HTMLElement>("[data-update-row-action] .menu-button-main");
  if (main && !main.matches(":disabled")) { main.focus(); return; }
  if (target) { target.querySelector<HTMLElement>("[data-update-row-action] .menu-button-toggle")?.focus(); return; }
  (checkActions.value?.querySelector<HTMLElement>("[data-check-action]")
    ?? document.querySelector<HTMLElement>("[data-first-check]"))?.focus();
};
watch(() => persistedUpdates.value.map((game) => game.id), async (ids, previous) => {
  if (!previous) return;
  const remaining = new Set(ids);
  const removed = previous.filter((id) => !remaining.has(id));
  if (!removed.length) return;
  const active = document.activeElement;
  const removedIndex = removed
    .filter((id) => {
      const row = document.querySelector(`[data-update-row="${id}"]`);
      return !active || active === document.body || !!row?.contains(active);
    })
    .map((id) => previous.indexOf(id))[0];
  if (removedIndex === undefined) return;
  await nextTick();
  focusUpdateRow(Math.max(0, removedIndex - previous.slice(0, removedIndex).filter((id) => !remaining.has(id)).length));
});

// The build picker returns focus to the control that opened it. When that was
// a row menu item, it is gone with its menu: focus the row's split button.
watch(() => updateDownloads.selectedGame.value?.id, async (now, previous) => {
  if (now !== undefined || previous === undefined) return;
  await nextTick();
  const active = document.activeElement;
  if (active && active !== document.body && active.isConnected) return;
  const action = document.querySelector(`[data-update-row="${previous}"] [data-update-row-action]`);
  const main = action?.querySelector<HTMLElement>(".menu-button-main");
  (main && !main.matches(":disabled") ? main : action?.querySelector<HTMLElement>(".menu-button-toggle"))?.focus();
});

const settingsOpen = ref(false);
// Settings search links to this dialog. Drop the hash, so Back does not open it again.
watch(() => route.hash, (hash) => {
  if (hash !== UPDATE_SETTINGS_HASH || route.path !== "/updates") return;
  settingsOpen.value = true;
  void router.replace({ path: "/updates" });
}, { immediate: true });
// The tray names a new wLib version and opens its card.
const appUpdateCard = useTemplateRef<HTMLElement>("appUpdateCard");
watch([() => route.hash, appUpdateCard], ([hash, card]) => {
  if (hash !== APP_UPDATE_HASH || route.path !== "/updates" || !card) return;
  card.scrollIntoView({ block: "nearest" });
  void router.replace({ path: "/updates" });
}, { immediate: true, flush: "post" });
const frequencyLabel = computed(() => autoCheckText(autoCheckFreq.value));
const hasStatusContent = computed(() =>
  bulkDownloading.value
  || !!statusError.value
  || status.value.running
  || status.value.checked > 0
  || (!!status.value.outcome && status.value.outcome !== "idle"),
);

// The bulk buttons stay focusable while blocked (aria-disabled) and point at
// one visible reason, so keyboard and screen reader users learn why.
const bulkDisabledReason = computed(() => {
  if (status.value.running || startingCheck.value) return CHECK_RUNNING_REASON;
  if (bulkDownloading.value) return BULK_DOWNLOAD_REASON;
  if (bulkBusy.value) return t("updates.page.wait_for_the_selected_games");
  return "";
});
const bulkRecheckReason = computed(() => bulkDisabledReason.value
  || (persistedUpdates.value.some((game) => selectedUpdateIds.value.has(game.id) && canCheckGame(game))
    ? "" : t("updates.page.no_selected_game")));
const checkDisabledReason = computed(() => (bulkDownloading.value ? BULK_DOWNLOAD_REASON : ""));
// "Re-check failed" checks only the failed games that have an update thread.
const recheckFailedIds = computed(() => {
  const failed = new Set(gamesWithErrors.value.map((result) => result.id));
  return games.value.filter((game) => failed.has(game.id) && canCheckGame(game)).map((game) => game.id);
});
const recheckFailedReason = computed(() => {
  if (status.value.running || startingCheck.value) return CHECK_RUNNING_REASON;
  return checkDisabledReason.value;
});
const checkBlocked = computed(() => startingCheck.value || bulkDownloading.value);

// One persistent live region. It speaks when a check starts or ends, when the
// status cannot be read, and when Download selected starts or ends; never the
// per-game "Checking: X" line, which changes every few seconds.
const announcement = ref("");
const announce = (message: string) => {
  if (!message) return;
  announcement.value = "";
  void nextTick(() => { announcement.value = message; });
};
watch(() => status.value.running, (running, wasRunning) => {
  announce(updateCheckAnnouncement(!!wasRunning, {
    running,
    total: status.value.total,
    checked: status.value.checked,
    outcome: status.value.outcome,
    ...statusFailure.value,
    updates: gamesWithUpdates.value.length,
    errors: gamesWithErrors.value.length,
  }));
});
watch(statusError, (message) => { if (message) announce(message); });

// "Check all games" and "Cancel" replace each other in the header. Keep focus
// on the header action when it was there, instead of dropping it on the page.
let refocusCheckAction = false;
watch(() => status.value.running, () => {
  const active = document.activeElement;
  refocusCheckAction = active instanceof HTMLElement && active.hasAttribute("data-check-action");
}, { flush: "pre" });
watch(() => status.value.running, async () => {
  if (!refocusCheckAction) return;
  refocusCheckAction = false;
  await nextTick();
  const active = document.activeElement;
  if (active && active !== document.body && active.isConnected) return;
  checkActions.value?.querySelector<HTMLElement>("[data-check-action]")?.focus();
}, { flush: "post" });

// Without update rows: "Not checked yet" before any check, the green
// "up to date" mark only after a real one (see updatesEmptyState).
const emptyState = computed(() => updatesEmptyState({
  running: status.value.running,
  outcome: status.value.outcome,
  lastCheck: lastAutoCheck.value,
  resultCount: status.value.results.length,
  errorCount: gamesWithErrors.value.length,
}));
const checkDescription = computed(() => updateCheckDescription(games.value, providers.value, catalogEnabled.value, sitesOff.value));
const checkPace = computed(() =>
  t("updates.page.wlib_spaces_out_f95zone_requests", { seconds: statusDelaySeconds.value }),
);
// The first-run card holds the only "Check all games" button, so the page has
// one primary action instead of two.
const firstRun = computed(() => persistedUpdates.value.length === 0 && emptyState.value === "not-checked");

// The first-run card's button and "Re-check failed" leave the page while a
// check runs, so move focus to the header's Cancel button instead of dropping
// it on the page.
const startCheckFrom = async (event: MouseEvent, ids?: number[]) => {
  const button = event.currentTarget as HTMLElement | null;
  await startCheck(ids);
  await nextTick();
  if (!document.activeElement || document.activeElement === document.body || !button?.isConnected) {
    checkActions.value?.querySelector<HTMLElement>("[data-check-action]")?.focus();
  }
};

const lastCheck = computed(() => lastCheckText(lastAutoCheck.value));
const recheckFailed = (event: MouseEvent) => {
  // An empty list would check every game, not only the failed ones.
  if (recheckFailedReason.value || !recheckFailedIds.value.length) return;
  void startCheckFrom(event, recheckFailedIds.value);
};

// Not awaited by onMounted: the GitHub call can take up to 10 s and must not
// delay showing a running update check.
const loadAppUpdate = async () => {
  try {
    appUpdateLoading.value = true;
    const versionInfo = await api.get_app_version();
    currentVersion.value = versionInfo?.version || "";

    const release = await api.check_app_updates();
    if (release && release.success && release.version) {
      if (isNewerVersion(release.version, currentVersion.value)) {
        appUpdate.value = {
          version: release.version,
          notesHtml: release.notes ? renderReleaseNotes(release.notes, 2) : "",
          url: release.url || "",
          method: release.update_method ?? "release-page",
          blockedReason: release.update_blocked_reason ?? "",
        };
        await appUpdater.refresh();
      }
    }
  } catch (e) {
    console.error("Failed to check app updates", e);
  } finally {
    appUpdateLoading.value = false;
  }
};

// The in-app update of wLib itself (Update now, progress, restart).
const appUpdater = useAppUpdate();
const commandCopied = ref(false);
let commandCopiedTimer: ReturnType<typeof setTimeout> | undefined;
const appUpdateView = computed(() =>
  appUpdateCardView({
    method: appUpdate.value?.method ?? "release-page",
    blockedReason: appUpdate.value?.blockedReason ?? "",
    status: appUpdater.status.value,
    later: appUpdater.later.value,
    actionError: appUpdater.actionError.value,
  }),
);

const copyUpdateCommand = async () => {
  const command = appUpdateView.value.manualCommand;
  if (!command) return;
  if (await copyText(command)) {
    commandCopied.value = true;
    clearTimeout(commandCopiedTimer);
    commandCopiedTimer = setTimeout(() => { commandCopied.value = false; }, 4000);
  } else {
    appUpdater.actionError.value = t("updates.page.command_could_not_be_copied");
  }
};

const runAppUpdateAction = (action: AppUpdateAction) => {
  switch (action) {
    case "update": return appUpdater.start();
    case "release-page": return openInBrowser(appUpdate.value?.url);
    case "cancel": return appUpdater.cancel();
    case "restart": return appUpdater.restartNow();
    case "later": return appUpdater.chooseLater();
    case "check-again": return appUpdater.recheck();
    case "open-installer": return appUpdater.openInstaller();
    case "reveal": return appUpdater.reveal();
    case "copy-command": return copyUpdateCommand();
  }
};

// Automatic checks and external imports can start a check after this page has
// mounted, in which case the mount-time status read saw nothing to poll. The
// global poll refreshes the library on progress; use that to pick the check up.
// It shares the poll's request counter so an older snapshot from an earlier
// refresh cannot replace a newer one that resolved first.
const adoptBackgroundCheck = async () => {
  if (status.value.running || statusPoller) return;
  const request = ++statusRequest;
  try {
    const s = await api.getUpdateStatus();
    if (request !== statusRequest) return;
    if (!s || s.success === false) return;
    if (!shouldAdoptBackgroundCheck(status.value.running, s)) return;
    statusError.value = "";
    status.value = s;
    if (s.running) startPolling();
  } catch (e) {
    console.error("Failed to read background update status", e);
  }
};

const handleLibraryRefresh = async (event: Event) => {
  const ids = refreshEventGameIds(event);
  await Promise.all([ids ? gamesStore.refreshGames(ids) : loadGames(), loadDownloadOffers()]);
  await adoptBackgroundCheck();
};

onMounted(() => {
  onWebviewReady(() => void refreshRunningGames(() => api.getRunningGames()));
  onWebviewReady(async () => {
    if (disposed) return;
    const settings = loadUpdateSettings();
    void loadAppUpdate();
    const loaded = await loadGames();
    if (review) {
      await settings;
      if (!loaded && !disposed) notifyError(t("updates.page.could_not_refresh_the_library"));
      else await applyDownloadReview();
    }
    await loadAutoCheckSetting();
    await loadDownloadOffers();
    await loadSourceHealth();
    let s: UpdateStatusResponse | null;
    const request = ++statusRequest;
    try {
      s = await api.getUpdateStatus();
      if (request !== statusRequest) return;
    } catch (e) {
      if (request !== statusRequest) return;
      console.error("Poll status failed:", e);
      failPolling(t("updates.page.could_not_read_the_update_check", { reason: String(e) }));
      return;
    }
    if (s && s.success === false) {
      console.error("Poll status failed:", s.error);
      failPolling(
        t("updates.page.could_not_read_the_update_check", { reason: s.error || t("frame.unknown_error") }),
      );
    } else if (s) {
      statusError.value = "";
      status.value = s;
      if (s.running) startPolling();
    }
  });
});
useEventListener(window, "wlib-refresh-library", handleLibraryRefresh);
useEventListener(window, "wlib-source-health", handleSourceHealthEvent);
useEventListener(window, APP_RELEASE_EVENT, () => void loadAppUpdate());

onUnmounted(() => {
  disposed = true;
  clearTimeout(commandCopiedTimer);
  if (retryClock !== null) {
    clearInterval(retryClock);
    retryClock = null;
  }
  offersRequest++;
  statusRequest++;
  stopPolling();
});

// A page in the tray may be unloaded (utils/pageResume.ts).
usePageResume("updates", () => {
  if (selectedUpdateIds.value.size || review) return "updates are selected";
  if (bulkBusy.value || bulkDownloading.value || startingCheck.value || markingUpdatedIds.value.size || recheckingIds.value.size) return "the Updates page works";
  if (needsChoice.value.size) return "downloads need a choice";
  return settingsOpen.value || changelogGame.value ? "a dialog is open" : "";
});
</script>

<template>
  <div class="ui-page-column">
    <p class="sr-only" role="status" aria-live="polite" aria-atomic="true" data-testid="update-check-announcer">{{ announcement }}</p>
    <header class="mb-6 flex flex-wrap items-start justify-between gap-x-6 gap-y-4">
      <div class="min-w-0">
        <h2
          class="ui-page-heading text-3xl font-bold mb-2 tracking-tight"
          style="color: var(--text-primary)"
        >
          <IconReload class="ui-page-heading-icon" aria-hidden="true" />
          <span>{{ t("updates.page.updates") }}</span>
        </h2>
        <p class="text-sm" style="color: var(--text-secondary)">
          {{ checkDescription }}
        </p>
        <p class="mt-2 text-xs" style="color: var(--text-secondary)" data-testid="updates-last-checked">
          <!-- Each part stays on one line; a narrow window breaks between them. -->
          <span class="whitespace-nowrap"><TText name="updates.page.last_check" :values="{ time: lastCheck.text }"><template #time="{ text }"><time v-if="lastCheck.full" :datetime="lastAutoCheck" :title="lastCheck.full">{{ text }}</time><template v-else>{{ text }}</template></template></TText></span>
          · <span class="whitespace-nowrap">{{ frequencyLabel }}</span>
        </p>
      </div>
      <div ref="checkActions" class="check-actions flex flex-wrap items-center gap-2">
        <button
          type="button"
          class="ui-card-btn page-btn"
          @click="settingsOpen = true"
        >
          <IconSettings class="ui-action-icon" aria-hidden="true" />
          {{ t("updates.page.update_settings") }}
        </button>
        <button
          v-if="!status.running && !firstRun"
          type="button"
          data-check-action
          @click="startCheck()"
          :aria-disabled="checkBlocked || undefined"
          :aria-describedby="checkDisabledReason ? 'check-disabled-reason' : undefined"
          :title="checkDisabledReason || undefined"
          class="ui-card-btn ui-card-btn--primary page-btn page-btn--primary"
        >
          <IconLoader2 v-if="startingCheck" class="ui-action-icon animate-spin" aria-hidden="true" />
          <IconReload v-else class="ui-action-icon" aria-hidden="true" />
          {{ t("updates.page.check_all_games") }}
        </button>
        <button
          v-else-if="status.running"
          type="button"
          data-check-action
          @click="cancelCheck"
          :aria-disabled="status.cancelling || undefined"
          class="ui-card-btn ui-card-btn--danger page-btn"
        >
          <IconX class="ui-action-icon" aria-hidden="true" />
          {{ status.cancelling ? t("updates.page.cancelling") : t("common.button.cancel") }}
        </button>
        <span v-if="checkDisabledReason" id="check-disabled-reason" class="sr-only">{{ checkDisabledReason }}</span>
      </div>
    </header>

    <UpdateSettingsDialog
      v-model="settingsOpen"
      :frequency="autoCheckFreq"
      :catalog-enabled="autoCheckCatalog"
      :desktop-notifications="desktopNotifications"
      :notifications-saving="savingNotifications"
      :notifications-loaded="notificationSettingLoaded"
      :notifications-error="notificationSettingError"
      @set-frequency="setFrequency"
      @set-notifications="setDesktopNotifications"
      @retry-notifications="loadUpdateSettings"
    />
    <ChangelogDialog
      :game="changelogGame"
      @close="changelogGame = null"
    />

    <!-- Check status: progress, outcome and errors. Not a live region: the
         announcer at the top of the page speaks the changes that matter. -->
    <div
      class="mb-6 empty:hidden"
      data-testid="update-check-status"
    >
      <div v-if="hasStatusContent" class="section-card rounded-xl px-5 py-4 space-y-2">
        <div v-if="bulkDownloading" class="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm" style="color: var(--text-secondary)" data-testid="bulk-download-progress">
          <IconLoader2 class="ui-action-icon animate-spin" aria-hidden="true" />
          <span
            role="progressbar"
            :aria-label="t('updates.page.download_selected_progress')"
            aria-valuemin="0"
            :aria-valuemax="bulkDownloadProgress.total"
            :aria-valuenow="bulkDownloadProgress.index"
            :aria-valuetext="t('updates.page.preparing_downloads', { index: bulkDownloadProgress.index, total: formatFixed(bulkDownloadProgress.total) })"
            class="font-semibold tabular-nums"
          >{{ t("updates.page.preparing_downloads_short", { index: bulkDownloadProgress.index, total: formatFixed(bulkDownloadProgress.total) }) }}</span>
          <span class="truncate min-w-0 flex-1">{{ bulkDownloadProgress.title }}</span>
          <button
            type="button"
            class="ui-card-btn"
            :disabled="bulkDownloadCancelled"
            @click="cancelBulkDownload"
          >{{ bulkDownloadCancelled ? t("updates.page.stopping_after_this_game") : t("common.button.cancel") }}</button>
        </div>
        <div v-if="status.running || status.checked > 0 || (checkSummary && !statusError)" class="space-y-2">
          <div
            v-if="status.running"
            class="flex items-center justify-between gap-3 text-xs"
            style="color: var(--text-secondary)"
          >
            <span class="flex min-w-0 items-center gap-2" data-testid="update-check-current">
              <IconLoader2 class="ui-action-icon shrink-0 animate-spin" style="color: var(--brand)" aria-hidden="true" />
              <span class="truncate">{{ status.current ? t("updates.page.checking", { current: status.current }) : t("updates.page.starting_the_check") }}</span>
            </span>
            <span class="shrink-0 tabular-nums">{{ status.checked }}/{{ status.total }}</span>
          </div>
          <!-- One statement of the outcome; the announcer says the same words. -->
          <div
            v-else-if="checkSummary && !statusError"
            class="flex items-start gap-2 text-sm"
            data-testid="update-check-summary"
          >
            <IconCheck v-if="checkSummary.tone === 'success'" class="ui-action-icon mt-0.5 shrink-0" :style="{ color: TONE_COLOR.success }" aria-hidden="true" />
            <IconAlertTriangle v-else-if="checkSummary.tone !== 'neutral'" class="ui-action-icon mt-0.5 shrink-0" :style="{ color: TONE_COLOR[checkSummary.tone] }" aria-hidden="true" />
            <div class="min-w-0">
              <p :style="{ color: checkSummary.tone === 'neutral' ? TONE_COLOR.neutral : TONE_COLOR[checkSummary.tone] }">{{ checkSummary.text }}</p>
              <p
                v-if="checkSummary.reason"
                class="mt-0.5 text-xs break-words"
                style="color: var(--text-secondary)"
                :title="checkSummary.rawError !== checkSummary.reason.message ? checkSummary.rawError : undefined"
                data-testid="update-check-failure-reason"
              >
                {{ checkSummary.reason.message }}
                <span v-if="checkSummary.reason.detail" class="font-mono" style="color: var(--text-muted)">({{ checkSummary.reason.detail }})</span>
              </p>
            </div>
          </div>
          <div
            v-if="status.running || status.checked > 0"
            role="progressbar"
            :aria-label="t('updates.page.update_check_progress')"
            aria-valuemin="0"
            :aria-valuemax="Math.max(status.total, status.checked)"
            :aria-valuenow="status.checked"
            :aria-valuetext="t('updates.page.of_games_checked', { checked: status.checked, total: formatFixed(status.total) })"
            data-testid="update-check-progress"
            class="h-2 rounded-(--radius-full) overflow-hidden"
            style="background: var(--bg-raised)"
          >
            <div
              class="check-progress-fill h-full rounded-(--radius-full)"
              :style="{ width: progress + '%' }"
            ></div>
          </div>
        </div>

        <p v-if="statusError" class="text-sm" style="color: var(--danger-text)">
          {{ statusError }}
          <button
            type="button"
            class="ml-2 underline font-semibold"
            @click="retryStatus"
          >
            {{ t("common.button.try_again") }}
          </button>
        </p>
        <p
          v-if="status.running && !statusError"
          class="text-xs"
          style="color: var(--text-secondary)"
          data-testid="update-check-pace"
        >
          {{ checkPace }}
        </p>
      </div>
    </div>

    <div class="space-y-6">
      <!-- App Update Available (GitHub) -->
      <section
        v-if="appUpdate"
        ref="appUpdateCard"
        class="rounded-xl p-6 shadow-lg relative overflow-hidden"
        style="
          background: linear-gradient(
            135deg,
            var(--bg-surface),
            var(--bg-inset)
          );
          border: 1px solid var(--brand-deep);
        "
      >
        <div
          class="absolute top-0 right-0 w-64 h-64 rounded-(--radius-full) blur-3xl -mr-20 -mt-20 pointer-events-none"
          style="background: var(--brand-glow)"
        ></div>

        <div class="flex flex-wrap items-start justify-between gap-3 mb-4 relative z-10">
          <div>
            <h3
              class="ui-section-heading ui-dialog-title ui-dialog-title--large mb-1"
              style="color: var(--text-primary)"
            >
              <IconArrowUp class="ui-section-icon" aria-hidden="true" />
              {{ t("updates.page.wlib_update_available") }}
            </h3>
            <div class="flex flex-wrap items-center gap-x-3 gap-y-1.5">
              <span
                class="max-w-full truncate whitespace-nowrap text-xs font-mono px-2 py-0.5 rounded-md"
                :title="t('updates.page.current', { current_version: currentVersion })"
                style="
                  background: var(--bg-raised);
                  color: var(--text-muted);
                  border: 1px solid var(--border);
                "
                >{{ t("updates.page.current", { current_version: currentVersion }) }}</span
              >
              <span class="text-xs" style="color: var(--text-muted)" aria-hidden="true">→</span>
              <span
                class="max-w-full truncate whitespace-nowrap text-xs font-mono px-2 py-0.5 rounded-md font-bold animate-pulse"
                :title="t('updates.page.new', { version: appUpdate.version })"
                style="
                  background: var(--brand-glow);
                  color: var(--brand);
                  border: 1px solid var(--brand-deep);
                "
                >{{ t("updates.page.new", { version: appUpdate.version }) }}</span
              >
            </div>
          </div>

          <div class="flex flex-wrap gap-2 shrink-0">
            <button
              type="button"
              class="ui-card-btn shrink-0"
              data-testid="app-update-whats-new"
              @click="router.push('/whats-new')"
            >
              <IconSparkles class="ui-action-icon" aria-hidden="true" />
              {{ t("updates.page.see_whats_new") }}
            </button>
            <button
              v-if="appUpdateView.primary"
              type="button"
              class="ui-card-btn ui-card-btn--primary shrink-0"
              data-testid="app-update-primary"
              :data-app-update-action="appUpdateView.primary.action"
              data-controller-primary
              :disabled="appUpdater.busy.value"
              @click="runAppUpdateAction(appUpdateView.primary.action)"
            >
              <IconExternalLink v-if="appUpdateView.primary.action === 'release-page'" class="ui-action-icon" aria-hidden="true" />
              <IconDownload v-else-if="appUpdateView.primary.action === 'update'" class="ui-action-icon" aria-hidden="true" />
              <IconReload v-else-if="appUpdateView.primary.action === 'restart' || appUpdateView.primary.action === 'check-again'" class="ui-action-icon" aria-hidden="true" />
              <IconX v-else-if="appUpdateView.primary.action === 'cancel'" class="ui-action-icon" aria-hidden="true" />
              <IconCopy v-else-if="appUpdateView.primary.action === 'copy-command'" class="ui-action-icon" aria-hidden="true" />
              <IconFolder v-else-if="appUpdateView.primary.action === 'reveal'" class="ui-action-icon" aria-hidden="true" />
              {{ appUpdateView.primary.label }}
            </button>
          </div>
        </div>

        <div
          v-if="appUpdateView.progressText || appUpdateView.message || appUpdateView.manualPath || appUpdateView.error || appUpdateView.secondary.length"
          class="app-update-status relative z-10 mb-4 flex flex-col gap-3"
          data-testid="app-update-status"
          aria-live="polite"
        >
          <div v-if="appUpdateView.progressText" class="flex flex-col gap-1.5">
            <p class="text-sm" style="color: var(--text-secondary)" data-testid="app-update-progress">
              <IconLoader2 class="inline w-4 h-4 animate-spin mr-1 align-[-2px]" aria-hidden="true" />{{ appUpdateView.progressText }}
            </p>
            <div
              v-if="appUpdateView.progressPercent !== null"
              class="app-update-bar h-2 rounded-(--radius-full) overflow-hidden"
              role="progressbar"
              :aria-label="t('updates.page.update_download')"
              :aria-valuenow="appUpdateView.progressPercent"
              aria-valuemin="0"
              aria-valuemax="100"
            >
              <div class="h-full rounded-(--radius-full)" :style="{ width: `${appUpdateView.progressPercent}%`, background: 'var(--brand)' }"></div>
            </div>
          </div>
          <p v-if="appUpdateView.message" class="text-sm" style="color: var(--text-secondary)" data-testid="app-update-message">
            {{ appUpdateView.message }}
          </p>
          <div v-if="appUpdateView.manualPath" class="flex flex-col gap-2 min-w-0">
            <p class="text-xs min-w-0" style="color: var(--text-muted)">
              <TText name="updates.page.downloaded_file" :values="{ path: appUpdateView.manualPath }"><template #path="{ text }"><span class="font-mono break-all" style="color: var(--text-secondary)" data-testid="app-update-path">{{ text }}</span></template></TText>
            </p>
            <div v-if="appUpdateView.manualCommand" class="flex flex-col gap-1 min-w-0">
              <code
                class="app-update-command block font-mono text-xs rounded-lg px-3 py-2 break-all select-all"
                data-testid="app-update-command"
              >{{ appUpdateView.manualCommand }}</code>
              <p v-if="commandCopied" class="text-xs" style="color: var(--success-text)" role="status" data-testid="app-update-copied">
                <IconCheck class="inline w-3.5 h-3.5 align-[-2px]" aria-hidden="true" /> {{ t("updates.page.command_copied") }}
              </p>
            </div>
          </div>
          <!-- Under the primary action (right), so controller moves reach them. -->
          <div v-if="appUpdateView.secondary.length" class="flex flex-wrap justify-end gap-2">
            <button
              v-for="item in appUpdateView.secondary"
              :key="item.action"
              type="button"
              class="ui-card-btn"
              :data-app-update-action="item.action"
              :disabled="appUpdater.busy.value"
              @click="runAppUpdateAction(item.action)"
            >
              {{ item.label }}
            </button>
          </div>
          <p
            v-if="appUpdateView.error"
            class="app-update-error text-sm rounded-lg px-3 py-2 break-words"
            role="alert"
            data-testid="app-update-error"
          >
            <IconAlertTriangle class="inline w-4 h-4 mr-1 align-[-3px]" aria-hidden="true" />{{ appUpdateView.error }}
          </p>
        </div>

        <div
          v-if="appUpdate.notesHtml"
          class="changelog-wrapper rounded-lg p-5 text-sm relative z-10 max-h-64 overflow-y-auto release-notes-md"
          style="color: var(--text-secondary)"
          data-testid="app-update-notes"
          @click="openNotesLink"
          v-html="appUpdate.notesHtml"
        ></div>
      </section>

      <!-- Updates available -->
      <section
        v-if="persistedUpdates.length > 0"
        class="section-card rounded-xl p-6"
      >
        <h3 class="ui-section-heading text-lg font-semibold mb-4">
          <IconArrowUp class="ui-section-icon" aria-hidden="true" />
          {{ t("updates.page.updates_available", { number: formatFixed(persistedUpdates.length) }) }}
        </h3>

        <!-- Select all, then the bulk actions for the selected rows. The actions
             wrap as one group; in a narrow window each row of them fills the width. -->
        <div class="bulk-bar mb-4" data-page-kept data-testid="updates-bulk-bar" @change="cancelReview">
          <label class="bulk-select">
            <input
              type="checkbox"
              :checked="selectedUpdateIds.size > 0 && selectedUpdateIds.size === persistedUpdates.length"
              :indeterminate="selectedUpdateIds.size > 0 && selectedUpdateIds.size < persistedUpdates.length"
              @change="toggleAllUpdates"
            />
            <span><TText name="updates.page.select_all" :values="{ selected: tCountPlain('updates.page.selected_count', selectedUpdateIds.size) }"><template #selected="{ text }"><span class="bulk-count">{{ text }}</span></template></TText></span>
          </label>
          <div v-if="selectedUpdateIds.size" class="bulk-actions">
            <button ref="downloadSelectedButton" type="button" class="ui-card-btn ui-card-btn--primary" :aria-disabled="!!bulkDisabledReason || undefined" :aria-describedby="bulkDisabledReason ? 'bulk-disabled-reason' : undefined" @click="bulkDownload">
              <IconDownload class="ui-action-icon" aria-hidden="true" />{{ t("updates.page.download_selected") }}
            </button>
            <button type="button" class="ui-card-btn" :aria-disabled="!!bulkDisabledReason || undefined" :aria-describedby="bulkDisabledReason ? 'bulk-disabled-reason' : undefined" @click="bulkUpdate('updated')">{{ t("updates.page.mark_updated") }}</button>
            <button type="button" class="ui-card-btn" :aria-disabled="!!bulkDisabledReason || undefined" :aria-describedby="bulkDisabledReason ? 'bulk-disabled-reason' : undefined" @click="bulkUpdate('skip')">{{ t("updates.page.skip_version") }}</button>
            <button type="button" class="ui-card-btn" :aria-disabled="!!bulkRecheckReason || undefined" :aria-describedby="bulkRecheckReason ? 'bulk-recheck-reason' : undefined" @click="bulkUpdate('check')">{{ t("updates.page.re_check") }}</button>
          </div>
          <p v-if="selectedUpdateIds.size && (bulkDisabledReason || bulkRecheckReason)" class="bulk-reason text-xs" style="color: var(--text-secondary)">
            <span v-if="bulkDisabledReason" id="bulk-disabled-reason" data-testid="bulk-disabled-reason">{{ bulkDisabledReason }}</span>
            <span v-if="bulkRecheckReason" id="bulk-recheck-reason" :class="bulkDisabledReason ? 'sr-only' : undefined">{{ bulkRecheckReason }}</span>
          </p>
        </div>
        <TransitionGroup name="list" tag="div" class="ui-flat-rows">
          <div
            v-for="game in persistedUpdates"
            :key="game.id"
            :data-update-row="game.id"
            class="update-row flex flex-wrap items-center gap-x-3 gap-y-2 py-3"
          >
            <label class="flex items-center" data-page-kept><input type="checkbox" :aria-label="t('updates.page.select', { title: game.title })" :checked="selectedUpdateIds.has(game.id)" @change="cancelReview(); ($event.target as HTMLInputElement).checked ? selectedUpdateIds.add(game.id) : selectedUpdateIds.delete(game.id)" /></label>
            <RowCover :game="game" :title="game.title" />
            <div class="min-w-[10rem] flex-1">
              <p class="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 text-base">
                <button
                  type="button"
                  @click="openGame(game)"
                  class="update-entry min-w-0 max-w-full truncate text-left font-semibold rounded-md"
                  :title="t('updates.page.open_hint', { title: game.title })"
                >
                  {{ game.title }}
                </button>
                <span class="update-version font-mono" data-testid="update-version-change">
                  <span class="whitespace-nowrap">
                    <span>{{ game.version }}</span>
                    <span class="mx-1" aria-hidden="true">→</span>
                    <span class="sr-only">{{ t("updates.page.to") }}</span>
                  </span>
                  <span class="update-version-new font-bold" style="color: var(--success-text)">{{ game.latest_version }}</span>
                  <span v-if="latestSiteLabel(game)" class="ml-1 whitespace-nowrap text-xs" style="color: var(--text-muted)">{{ latestSiteLabel(game) }}</span>
                </span>
              </p>
              <p v-if="updateTrackingNote(game)" class="text-xs" style="color: var(--text-muted)" data-testid="update-tracking-note">
                {{ updateTrackingNote(game) }}
              </p>
              <p class="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs" style="color: var(--text-secondary)">
                <span v-if="game.developer" class="truncate">{{ game.developer }}</span>
                <button
                  v-if="changelogTarget(game)"
                  type="button"
                  class="changelog-row-btn text-xs font-medium rounded-md px-1 py-0.5 shrink-0"
                  :aria-label="t('updates.page.changelog', { title: game.title })"
                  data-testid="update-changelog-btn"
                  @click="openChangelog(game)"
                >
                  {{ t("updates.page.changelog_button") }}
                </button>
                <button
                  v-if="downloadStatus(game.id)"
                  type="button"
                  class="download-status text-xs font-medium tabular-nums rounded-md px-1.5 py-0.5"
                  :title="t('updates.page.open_downloads_hint', { status: downloadStatus(game.id) })"
                  data-testid="game-download-status"
                  @click="openDownloads"
                >
                  {{ downloadStatus(game.id) }}
                </button>
                <span
                  v-if="needsChoice.get(game.id)"
                  class="font-medium"
                  style="color: var(--warning-text)"
                  data-testid="update-needs-choice"
                >{{ t("updates.page.open_download_update_to_choose", { reason: needsChoice.get(game.id) }) }}</span>
              </p>
            </div>
            <MenuButton
              split
              align="end"
              class="ml-auto"
              :data-update-row-action="game.id"
              :items="updateMenuItems(game)"
              :menu-label="t('updates.page.more_update_actions')"
              :button-label="t('updates.page.more_update_actions')"
              :disabled="bulkDownloading"
              :main-disabled="updateMainDisabled(game)"
              :main-disabled-reason="updateMainDisabled(game) ? updateMainTitle(game) : undefined"
              :main-title="updateMainTitle(game)"
              @main="runUpdateMain(game)"
              @select="(id: string) => chooseUpdateMenuItem(game, id)"
            >
              <template #main>
                <IconDownload v-if="updateMainAction(game) === 'download'" class="ui-action-icon" aria-hidden="true" />
                <IconFileZip v-else class="ui-action-icon" aria-hidden="true" />
                {{ updateMainAction(game) === "install-offer" ? t("updates.page.install_found_archive") : updateMainAction(game) === "download" ? t("updates.page.download_update") : t("updates.page.install_from_file") }}
              </template>
            </MenuButton>
          </div>
        </TransitionGroup>
      </section>
      <section
        v-else-if="firstRun"
        class="section-card rounded-xl p-6"
        aria-labelledby="updates-not-checked-heading"
        data-testid="updates-not-checked"
      >
        <h3 id="updates-not-checked-heading" class="ui-section-heading text-lg font-semibold mb-2">
          <IconClock class="ui-section-icon" aria-hidden="true" />
          {{ t("updates.page.not_checked_yet") }}
        </h3>
        <div class="max-w-prose space-y-2 text-sm" style="color: var(--text-secondary)">
          <p>
            {{ t("updates.page.games_with_a_newer_version") }}
          </p>
          <p>
            {{ t("updates.page.with_many_games_this_takes", { check_pace: checkPace }) }}
          </p>
          <p v-if="lcEnabled && lcPlus">
            {{ t("updates.page.lewdcorner_plus_games_need") }}
          </p>
        </div>
        <button
          type="button"
          class="ui-card-btn ui-card-btn--primary page-btn page-btn--primary mt-4"
          :aria-disabled="checkBlocked || undefined"
          :aria-describedby="checkDisabledReason ? 'check-disabled-reason' : undefined"
          :title="checkDisabledReason || undefined"
          data-first-check
          @click="startCheckFrom($event)"
        >
          <IconLoader2 v-if="startingCheck" class="ui-action-icon animate-spin" aria-hidden="true" />
          <IconReload v-else class="ui-action-icon" aria-hidden="true" />
          {{ t("updates.page.check_all_games") }}
        </button>
      </section>
      <section v-else class="section-card rounded-xl p-6" data-testid="updates-empty">
        <p v-if="emptyState === 'up-to-date'" class="flex items-center gap-2 text-sm" style="color: var(--text-secondary)">
          <IconCheck class="ui-action-icon" style="color: var(--success-text)" aria-hidden="true" />
          {{ t("updates.page.your_games_are_up") }}
        </p>
        <p v-else-if="emptyState === 'checking'" class="text-sm" style="color: var(--text-secondary)">
          {{ t("updates.page.no_updates_found_yet_games") }}
        </p>
        <p v-else class="text-sm" style="color: var(--text-secondary)">
          {{ t("updates.page.no_updates_found") }}
        </p>
      </section>
      <!-- Last check results and recorded source issues -->
      <section
        v-if="!status.running && (status.results.length > 0 || providerLines.length > 0)"
        class="section-card rounded-xl p-6"
      >
        <h3
          class="ui-section-heading text-lg font-semibold mb-4"
          style="color: var(--text-primary)"
        >
          <IconInfoCircle class="ui-section-icon" aria-hidden="true" />
          {{ status.results.length > 0 ? t("updates.page.last_check_results") : t("updates.page.source_check_issues") }}
        </h3>

        <div v-if="status.results.length > 0" class="grid grid-cols-3 gap-2 sm:gap-4 mb-4">
          <div
            class="min-w-0 rounded-lg px-1.5 py-3 text-center sm:px-3"
            style="
              background: var(--bg-raised);
              border: 1px solid var(--border);
            "
          >
            <p class="text-2xl font-bold tabular-nums" style="color: var(--text-primary)" data-testid="results-checked">
              {{ status.checked }}
            </p>
            <p class="text-xs" style="color: var(--text-muted)">{{ t("updates.page.games_checked") }}</p>
          </div>
          <div
            class="min-w-0 rounded-lg px-1.5 py-3 text-center sm:px-3"
            :style="{
              background: 'var(--bg-raised)',
              border: `1px solid ${gamesWithUpdates.length ? 'var(--success-border)' : 'var(--border)'}`,
            }"
          >
            <p class="text-2xl font-bold tabular-nums" :style="{ color: gamesWithUpdates.length ? 'var(--success-text)' : 'var(--text-muted)' }" data-testid="results-updates">
              {{ gamesWithUpdates.length }}
            </p>
            <p class="text-xs" style="color: var(--text-muted)">{{ t("updates.page.updates_found") }}</p>
          </div>
          <div
            class="min-w-0 rounded-lg px-1.5 py-3 text-center sm:px-3"
            :style="{
              background: 'var(--bg-raised)',
              border: `1px solid ${gamesWithErrors.length ? 'var(--danger-border)' : 'var(--border)'}`,
            }"
          >
            <p
              class="text-2xl font-bold tabular-nums"
              :style="{ color: gamesWithErrors.length ? 'var(--danger-text)' : 'var(--text-muted)' }"
              data-testid="results-failed"
            >
              {{ gamesWithErrors.length }}
            </p>
            <p class="text-xs" style="color: var(--text-muted)">{{ t("updates.page.checks_failed") }}</p>
          </div>
        </div>

        <ul v-if="mutedResults.length" class="mb-3 space-y-1 text-xs" style="color: var(--text-muted)">
          <li v-for="result in mutedResults" :key="`muted-${result.id}`">
            <span class="font-medium">{{ result.title }}</span> · {{ result.archived ? t("updates.page.archived_not_shown") : t("updates.page.checks_off_not_shown") }}<template v-if="result.latest_version">{{ " " }}{{ t("updates.page.latest_version_of", { version: result.latest_version }) }}</template>
          </li>
        </ul>
        <ul v-if="gamesWithNotes.length" class="mb-3 space-y-1 text-xs" style="color: var(--text-muted)">
          <li v-for="result in gamesWithNotes" :key="result.id">
            <span class="font-medium">{{ result.title }}</span> · {{ result.note }}
          </li>
        </ul>
        <div v-if="providerLines.length" class="mb-4 space-y-2" data-testid="source-failure-lines">
          <div
            v-for="line in providerLines"
            :key="line.site"
            class="source-failure-card rounded-lg px-3.5 py-2.5"
            :data-testid="`source-failure-${line.site}`"
            :data-source-failure="line.site"
          >
            <div class="flex flex-wrap items-start gap-x-3 gap-y-2">
              <button
                v-if="foldedRows(line).length > 0"
                type="button"
                class="source-failure-toggle flex-1 min-w-[12rem] flex items-start gap-2 text-left rounded-md"
                :aria-expanded="expandedSites.has(line.site)"
                :aria-controls="`source-failure-list-${line.site}`"
                data-controller-focusable
                :data-testid="`source-failure-toggle-${line.site}`"
                @click="toggleProviderLine(line.site)"
              >
                <IconChevronDown
                  v-if="expandedSites.has(line.site)"
                  class="w-4 h-4 mt-0.5 shrink-0"
                  style="color: var(--text-muted)"
                  aria-hidden="true"
                />
                <IconChevronRight
                  v-else
                  class="w-4 h-4 mt-0.5 shrink-0"
                  style="color: var(--text-muted)"
                  aria-hidden="true"
                />
                <IconAlertTriangle
                  class="w-4 h-4 mt-0.5 shrink-0"
                  :style="{ color: line.endedFailed ? 'var(--danger-text)' : 'var(--warning-text)' }"
                  aria-hidden="true"
                />
                <span class="min-w-0 flex-1 text-xs">
                  <span class="font-semibold" style="color: var(--text-primary)">{{ line.siteName }}</span>
                  <span class="ml-1.5 tabular-nums" style="color: var(--text-muted)">· {{ tCountPlain("common.count.games", line.affectedCount) }}</span>
                  <span class="block mt-0.5 break-words" style="color: var(--text-secondary)">{{ line.message }}</span>
                </span>
              </button>
              <div v-else class="flex-1 min-w-[12rem] flex items-start gap-2 text-left">
                <IconAlertTriangle
                  class="w-4 h-4 mt-0.5 shrink-0"
                  style="color: var(--warning-text)"
                  aria-hidden="true"
                />
                <div class="min-w-0 flex-1 text-xs">
                  <span class="font-semibold" style="color: var(--text-primary)">{{ line.siteName }}</span>
                  <span class="ml-1.5 tabular-nums" style="color: var(--text-muted)">· {{ tCountPlain("common.count.games", line.affectedCount) }}</span>
                  <p class="mt-0.5 break-words" style="color: var(--text-secondary)">
                    {{ line.message }}<template v-if="isSilentProviderLine(line, 0)"> {{ tCountPlain("updates.page.games_kept_their_stored_details", line.affectedCount) }}</template>
                  </p>
                </div>
              </div>
              <button
                type="button"
                class="ui-card-btn shrink-0"
                :aria-disabled="!!lineRetryReason(line) || undefined"
                :aria-describedby="lineRetryReason(line) ? `source-retry-reason-${line.site}` : undefined"
                :title="lineRetryReason(line) || undefined"
                data-controller-focusable
                :data-testid="`source-failure-retry-${line.site}`"
                @click="recheckSourceLine($event, line)"
              >
                <IconReload class="ui-action-icon" aria-hidden="true" />
                {{ t("updates.page.check_these_games_again") }}
              </button>
              <p
                v-if="lineRetryReason(line)"
                :id="`source-retry-reason-${line.site}`"
                class="w-full text-xs"
                style="color: var(--text-muted)"
                :data-testid="`source-failure-retry-reason-${line.site}`"
              >
                {{ lineRetryReason(line) }}
              </p>
            </div>
            <ul
              v-if="foldedRows(line).length > 0 && expandedSites.has(line.site)"
              :id="`source-failure-list-${line.site}`"
              class="mt-2.5 pt-2.5 space-y-1 text-xs border-t max-h-64 overflow-y-auto"
              style="border-color: var(--border)"
              :data-testid="`source-failure-games-${line.site}`"
            >
              <li
                v-for="failed in foldedRows(line)"
                :key="failed.id"
                class="break-words"
                data-testid="failed-check"
              >
                <span class="font-medium" style="color: var(--text-secondary)">{{ failed.title }}:</span>
                {{ " " }}<span style="color: var(--danger-text)" :title="failed.raw !== failed.message ? failed.raw : undefined">{{ failed.message }}</span>
                <template v-if="failed.detail">
                  {{ " " }}<span class="font-mono" style="color: var(--text-muted)">({{ failed.detail }})</span>
                </template>
              </li>
            </ul>
          </div>
        </div>
        <div v-if="unfoldedFailedChecks.length" data-testid="failed-checks">
          <div class="mb-2 flex flex-wrap items-center justify-between gap-2">
            <p id="failed-checks-label" class="text-xs" style="color: var(--text-muted)">
              {{ t("updates.page.failed_checks") }}
            </p>
            <button
              v-if="recheckFailedIds.length"
              type="button"
              class="ui-card-btn"
              :aria-disabled="!!recheckFailedReason || undefined"
              :aria-describedby="recheckFailedReason ? 'recheck-failed-reason' : undefined"
              :title="recheckFailedReason || undefined"
              data-testid="recheck-failed"
              @click="recheckFailed"
            >
              <IconReload class="ui-action-icon" aria-hidden="true" />
              {{ t("updates.page.re_check_failed", { number: formatFixed(recheckFailedIds.length) }) }}
            </button>
            <span v-if="recheckFailedReason" id="recheck-failed-reason" class="sr-only">{{ recheckFailedReason }}</span>
          </div>
          <ul class="space-y-1 text-xs" aria-labelledby="failed-checks-label">
            <li
              v-for="failed in unfoldedFailedChecks"
              :key="failed.id"
              class="break-words"
              data-testid="failed-check"
            >
              <span class="font-medium" style="color: var(--text-secondary)">{{ failed.title }}:</span>
              {{ " " }}<span style="color: var(--danger-text)" :title="failed.raw !== failed.message ? failed.raw : undefined">{{ failed.message }}</span>
              <template v-if="failed.detail">
                {{ " " }}<span class="font-mono" style="color: var(--text-muted)">({{ failed.detail }})</span>
              </template>
            </li>
          </ul>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.app-update-bar { background: var(--bg-raised); border: 1px solid var(--border); }
.app-update-command { background: var(--bg-inset); border: 1px solid var(--border); color: var(--text-primary); }
.app-update-error { background: var(--danger-bg); border: 1px solid var(--danger-border); color: var(--danger-text); }
.download-status { color: var(--brand); text-decoration: underline; text-underline-offset: 2px; }
.download-status:hover { background: var(--brand-glow); }
.section-card {
  background: var(--bg-surface);
  border: 1px solid var(--border);
}
.source-failure-card {
  background: var(--bg-raised);
  border: 1px solid var(--border);
}
.source-failure-toggle {
  cursor: pointer;
  padding: 0.125rem 0.25rem;
  margin: -0.125rem -0.25rem;
}
.source-failure-toggle:hover {
  background: var(--bg-inset);
}

/* The header and first-run buttons: the shared .ui-card-btn set one size up. */
.page-btn {
  min-height: 2.375rem;
  padding-inline: 1.125rem;
  font-size: 0.875rem;
}
.page-btn--primary { box-shadow: var(--shadow-brand); }
.check-progress-fill {
  background: var(--brand);
  transition: width 0.5s ease;
}

.bulk-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem 1rem;
}
.bulk-select {
  display: inline-flex;
  align-items: center;
  gap: 0.5rem;
  min-height: 2.125rem;
  font-size: 0.875rem;
  color: var(--text-secondary);
  cursor: pointer;
}
.bulk-count { color: var(--text-muted); font-variant-numeric: tabular-nums; }
.bulk-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}
.bulk-reason { flex-basis: 100%; }
/* The main part of every row's split button has one width, so the rows line up. */
:deep([data-update-row-action] .menu-button-main) { min-width: 10.5rem; }
@media (max-width: 639px) {
  /* Header buttons and bulk actions fill each wrapped row instead of leaving a ragged edge. */
  .check-actions { width: 100%; }
  .check-actions > button { flex: 1 1 auto; }
  .bulk-actions { width: 100%; }
  .bulk-actions > .ui-card-btn { flex: 1 1 auto; }
  /* The row's split button drops under the title: it takes the full row width. */
  :deep([data-update-row-action]) { width: 100%; }
  :deep([data-update-row-action] .menu-button-main) { flex: 1 1 auto; min-width: 0; }
}

.update-entry { color: var(--text-primary); }
.update-entry:hover { color: var(--brand); }
.update-entry:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.changelog-row-btn {
  color: var(--brand);
  background: transparent;
}
.changelog-row-btn:hover {
  text-decoration: underline;
  background: var(--bg-inset);
}
.changelog-row-btn:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
/* "old →" stays on one line; a long new version wraps under it inside the row. */
.update-version {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: baseline;
  min-width: 0;
  max-width: 100%;
  color: var(--text-secondary);
}
.update-version-new { min-width: 0; overflow-wrap: anywhere; }

.changelog-wrapper {
  background: var(--bg-inset);
  border: 1px solid var(--border);
}

.list-move,
.list-enter-active,
.list-leave-active {
  transition: all 0.4s ease;
}
.list-enter-from,
.list-leave-to {
  opacity: 0;
  transform: translateX(-20px);
}
.list-leave-active {
  position: absolute;
  width: 100%;
}
</style>
