<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { refreshEventGameIds } from "./utils/libraryRefresh";
import { computed, nextTick, ref, useTemplateRef, watch, onMounted, onUnmounted, type ComponentPublicInstance } from "vue";
import { useEventListener } from "./composables/useEventListener";
import { modalStack } from "./utils/modalKeyboard";
import { interfaceScale } from "./utils/interfaceScalePreference";
import { useToastPlacement } from "./composables/useToastPlacement";
import { inputModality, listenForPointer, setInputModality } from "./utils/inputModality";
import { gamingMode, tvModeActive } from "./utils/tvMode";
import NavIcon from "./components/NavIcon.vue";
import SidebarBrand from "./components/SidebarBrand.vue";
import SidebarGirl from "./components/SidebarGirl.vue";
import { sidebarGirl } from "./utils/sidebarGirl";
import { stylePreference } from "./utils/stylePreference";
import ControllerHints from "./components/ControllerHints.vue";
import ControllerSelect from "./components/ControllerSelect.vue";
import { noteController } from "./utils/controllerButtons";
import { startControllerInput } from "./utils/controllerInput";
import { onWindowActivated, startPoller, type Poller } from "./utils/polling";
import { collectPageState, commitTypedField, describePage, forgetViewState, registeredFacts, resumePage, startPageReports, watchFields, type PageFacts } from "./utils/pageResume";
import { useKeptScroll } from "./composables/usePageResume";
import { keepAppState } from "./utils/pageAppState";
import { isUiBusy, onUiBusyChange } from "./utils/uiBusy";
import { refreshRunningGames, runningGameIds } from "./composables/useRunningGames";
import { updateCheckRunning } from "./composables/useUpdateCheckState";
import { dispatchController } from "./utils/controllerActions";
import { useRoute, useRouter } from "vue-router";
import {
  IconBrandDiscord,
  IconBrandGithub,
  IconCloud,
  IconChartBar,
  IconChartPie,
  IconDatabaseExport,
  IconCompass,
  IconLayout2,
  IconMoon,
  IconDeviceDesktop,
  IconLayoutSidebarLeftCollapse,
  IconLayoutSidebarLeftExpand,
  IconPuzzle,
  IconReload,
  IconDownload,
  IconSettings,
  IconSun,
  IconX,
} from "@tabler/icons-vue";
import { api, onWebviewReady, type ApiErrorResult, type CloseWorkItem, type DataFolderInfo, type DownloadOffer, type GameRecord } from "./services/api";
import { APP_RELEASE_EVENT, isNewerVersion } from "./utils/appVersion";
import { showStyleNotice, STYLE_NOTICE } from "./utils/styleNotice";
import { decideLanguageNotice, showLanguageNotice } from "./utils/languageNotice";
import { LANGUAGE_NOTICE, textsFromFile } from "./utils/showLanguage";
import { styleWasChosen } from "./utils/stylePreference";
import { decideStyleNotice, decideWhatsNew } from "./utils/whatsNew";
import { loadSitesOff, policyLoaded } from "./composables/useSitesOff";
import { loadStatsEnabled, statsEnabled } from "./composables/useStatsEnabled";
import { providerForMediaUrl, setNetworkPolicyState } from "./utils/networkPolicy";
import { bundledNoteVersions } from "./utils/bundledReleaseNotes";
import type { OnboardingStateResponse } from "./services/api";
import { motionEnabled } from "./utils/motionPreference";
import {
  nextThemePreference,
  setThemePreference,
  themeCycleLabel,
  themePreference,
} from "./utils/themePreference";
import { isNavAutoCollapsed, libraryFiltersPaneOpen, navAutoOverride, wantsNavAutoCollapse } from "./utils/navLayout";
import { useWindowCssWidth } from "./utils/windowWidth";
import { confirmAction, confirmChoiceFirst, confirmQueue } from "./utils/confirm";
import { CLOSE_BEHAVIOR_EVENT, CLOSE_REQUEST_EVENT, OPEN_PAGE_EVENT, createCloseRequestHandler, openPagePath } from "./utils/closeRequest";
import { trackSyncProblem } from "./utils/syncProblem";
import { gamesStore } from "./composables/useGamesStore";
import { useOpenGameMods } from "./composables/useOpenGameMods";
import { answerPairingRequests, EXTENSION_PAIRING_EVENT } from "./utils/extensionPairing";
import { dismissToast, followPageVisibility, notify, notifyError, notifyUndo, runNewestUndo, runUndo, setToastHeld, toastComesBack, toasts } from "./utils/toast";
import { dataFolderToast, rememberDataFolderFailure } from "./utils/dataFolder";
import { backupMoveToast, backupMoveView, type SaveBackupMoveEnd } from "./utils/saveBackupFolder";
import { isPendingRemoval, pendingRemovalIds } from "./utils/pendingRemovals";
import { pendingUninstallCount } from "./utils/pendingUninstalls";
import { hasAvailableUpdate } from "./utils/libraryGames";
import { changedInfoOfFinishedRefresh, libraryRefreshAfterPoll, shouldScanDownloadsAfterCheck } from "./utils/updateCheck";
import { waitForStartupGate } from "./utils/startupGate";
import {
  INSTALL_ARCHIVE_EVENT,
  endAddGameHandoff,
  type InstallArchiveRequest,
  type InstallArchiveSeed,
} from "./utils/installArchive";
import InstallArchiveModal from "./components/modals/InstallArchiveModal.vue";
import ConfirmDialog from "./components/ConfirmDialog.vue";
import AddGamePartDialog from "./components/modals/AddGamePartDialog.vue";
import OnboardingOverlay from "./components/onboarding/OnboardingOverlay.vue";
import UpdateDownloadModal from "./components/modals/UpdateDownloadModal.vue";
import { useOnboarding } from "./composables/useOnboarding";
import { openModalCount, takeDropFor, useNativeDropListener } from "./composables/useNativeDrop";
import {useUpdateDownloads} from "./composables/useUpdateDownloads";
import { pageLanguage, t, tCountPlain } from "./i18n";
const updateDownloads = useUpdateDownloads();
const onboarding = useOnboarding();
// Keep remote media out of the renderer until both startup reads finish.
void loadSitesOff();
void loadStatsEnabled();
watch([onboarding.setupHeld, policyLoaded], ([held, loaded]) => {
  setNetworkPolicyState({ setupHold: held || !loaded });
}, { immediate: true });

import { extensionAddQuery, extensionOpenQuery, type ExtensionGameDetail } from "./utils/storeLinks";
import { convertSteamCovers } from "./utils/steamCovers";
import { COVER_COPIES_EVENT, createCoverCopier, shrinkCover, visibleGameIds, whenIdle } from "./utils/coverCopies";
import { createSmoothScrollingKeeper } from "./utils/smoothScrolling";
import { updateTrialToastText } from "./utils/updateTrial";

const router = useRouter();
const route = useRoute();
const openGameMods = useOpenGameMods();

// Turned off on the page, in Settings or by a sync.
watch(statsEnabled, (on) => {
  if (!on && route.name === "stats") void router.replace("/");
});

const openFooterLink = async (url: string) => {
  try {
    const result = await api.openInBrowser(url);
    if (!result.success) {
      notifyError(result.error || t("frame.notice.could_not_open_link"));
    }
  } catch (error) {
    notifyError(error instanceof Error ? error.message : t("frame.notice.could_not_open_link"));
  }
};

// Mod changes that a crash stopped were undone at start (core/game_mods.py).
const showModRepairNotices = async () => {
  const notices = await api.takeModNotices().catch(() => []);
  for (const notice of notices) {
    const message = notice.complete
      ? t("frame.notice.unfinished_mod_change_was_undone")
      : t("frame.notice.unfinished_mod_change_could");
    notify(message, notice.complete ? "info" : "error", notice.title, {
      label: t("frame.notice.review_mods"),
      run: () => void openGameMods(notice.game_id),
    });
  }
};
let controllerInput: ReturnType<typeof startControllerInput> | undefined;
let stopPointer: (() => void) | undefined;
const openControllerKeyboard = () => { if (gamingMode.value) void api.openSteamKeyboard(); };
useEventListener(window, "wlib-controller-text", openControllerKeyboard);
let controllerPresenceEvents = 0;
const handleControllerPresence = (event: Event) => {
  const present = (event as CustomEvent<{ present: boolean | null }>).detail?.present;
  if (present === null || typeof present === "boolean") {
    controllerPresenceEvents++;
    controllerInput?.setPresence(present);
  }
};
onMounted(() => {
  stopPointer = listenForPointer();
  controllerInput = startControllerInput(action => {
    setInputModality("controller");
    dispatchController(action, () => router.back());
    window.dispatchEvent(new Event("wlib-controller-action"));
  }, noteController);
  window.addEventListener("wlib-controller-presence", handleControllerPresence);
});
onUnmounted(() => {
  window.removeEventListener("wlib-controller-presence", handleControllerPresence);
  controllerInput?.stop();
  controllerInput = undefined;
  stopPointer?.();
});
const mainRef = useTemplateRef<HTMLElement>("mainRef");
// Views with a scroller of their own keep that one too.
useKeptScroll("main", () => mainRef.value);
// Give controller users the full Undo window without requiring them to cross
// the whole page first. Focusing the button holds the timer until focus leaves.
// When that toast goes away, focus goes back to where the user was.
let undoFocusReturn: { id: number; element: HTMLElement } | null = null;
watch(() => [...toasts].reverse().find((toast) => toast.undo)?.id, (id, previous) => {
  if (id === undefined || (previous !== undefined && id <= previous) || inputModality.value !== "controller" || modalStack.length) return;
  if (toasts.find((toast) => toast.id === id)?.keepFocus) return;
  const button = mainRef.value?.querySelector<HTMLButtonElement>(`[data-undo-id="${id}"]`);
  if (!button) return;
  const before = document.activeElement;
  if (before instanceof HTMLElement && before !== document.body) undoFocusReturn = { id, element: before };
  // The new toast replaced the focused one: keep the place focus came from.
  else if (undoFocusReturn) undoFocusReturn = { id, element: undoFocusReturn.element };
  button.focus();
}, { flush: "post" });
watch(() => toasts.map((toast) => toast.id), (ids) => {
  if (!undoFocusReturn || ids.includes(undoFocusReturn.id)) return;
  const { element } = undoFocusReturn;
  undoFocusReturn = null;
  const active = document.activeElement;
  if ((!active || active === document.body) && element.isConnected) element.focus();
}, { flush: "post" });

const toastStack = useTemplateRef<ComponentPublicInstance>("toastStack");
const toastStyle = useToastPlacement(
  computed(() => (toastStack.value?.$el as HTMLElement | undefined) ?? null),
  () => toasts.length > 0,
  [() => toasts.map((toast) => toast.id).join(), inputModality, tvModeActive, interfaceScale],
);

const hasAppUpdate = ref(false);
const currentVersion = ref("");
const latestVersion = ref("");
const navCollapsedStorageKey = "wlib-nav-collapsed";
const getInitialNavCollapsed = (): boolean => {
  try {
    return localStorage.getItem(navCollapsedStorageKey) === "true";
  } catch (error) {
    console.warn("Could not read nav state", error);
    return false;
  }
};
const isNavCollapsed = ref(getInitialNavCollapsed());
// The Library filters pane (beside the games) and narrow windows collapse the
// sidebar; this state is never saved.
const windowCssWidth = useWindowCssWidth();
const navAutoCollapsed = computed(() =>
  isNavAutoCollapsed(route.name, libraryFiltersPaneOpen.value, navAutoOverride.value, windowCssWidth.value),
);
const navCollapsed = computed(
  () => tvModeActive.value || isNavCollapsed.value || navAutoCollapsed.value,
);
// The override lasts until nothing wants the sidebar collapsed: the pane
// closes, the user leaves the Library, or the window gets wide again.
watch(
  () => wantsNavAutoCollapse(route.name, libraryFiltersPaneOpen.value, windowCssWidth.value),
  (wanted) => {
    if (!wanted) navAutoOverride.value = false;
  },
);
const fadeTransitionName = computed(() => (motionEnabled.value ? "fade" : ""));
const updateCountGames = gamesStore.games;
const availableUpdateCount = computed(() => updateCountGames.value.filter((game) => !isPendingRemoval(game.id) && hasAvailableUpdate(game)).length);
let updatePoller: Poller | null = null;
let lastUpdateProgress = "";
let firstUpdatePollDone = false;
let pollingUpdates = false;
let wasUpdateRunning = false;
let lastInfoRefreshToast = "";
const notifiedFinishedIds = new Set<number>();
// One abandoned toast per game and check run.
const notifiedAbandonedIds = new Set<number>();

// Sync problems are shown on the Sync nav item and once as a toast, so they
// are not missed while another view is open.
const syncAttention = ref(false);
const syncState = ref("off");
const downloadsNavTitle = computed(() => {
  const {count, warning} = updateDownloads.badge.value;
  const parts = [t("frame.nav.downloads")];
  if (count) parts.push(tCountPlain("frame.nav.downloads_unfinished", count));
  if (warning) parts.push(t("frame.nav.downloads_need_you"));
  return parts.join(t("common.list_separator"));
});
const sourceHealthPending = ref(false);
const updatesNavTitle = computed(() => {
  const parts = [t("frame.nav.updates")];
  if (availableUpdateCount.value > 0) parts.push(tCountPlain("frame.nav.updates_available", availableUpdateCount.value));
  if (sourceHealthPending.value) parts.push(t("frame.nav.source_check_failed"));
  return parts.join(t("common.list_separator"));
});
const markUpdatesHealthSeenIfOpen = async () => {
  if (route.path !== "/updates") return;
  sourceHealthPending.value = false;
  try {
    await api.markSourceHealthSeen();
  } catch (error) {
    console.error("Failed to mark source health seen", error);
  }
};
const syncSourceHealth = async () => {
  try {
    const res = await api.getSourceHealth();
    if (!res || res.success === false) return;
    if (route.path === "/updates") {
      if (res.pending) await markUpdatesHealthSeenIfOpen();
      else sourceHealthPending.value = false;
      return;
    }
    sourceHealthPending.value = !!res.pending;
  } catch (error) {
    console.error("Failed to read source health", error);
  }
};
const handleSourceHealthEvent = (event: Event) => {
  const detail = (event as CustomEvent<{ pending?: boolean }>).detail;
  const pending = !!detail?.pending;
  if (route.path === "/updates") {
    sourceHealthPending.value = false;
    if (pending) void markUpdatesHealthSeenIfOpen();
    return;
  }
  sourceHealthPending.value = pending;
};
watch(
  () => route.path,
  (path) => {
    if (path === "/updates") {
      if (sourceHealthPending.value) void markUpdatesHealthSeenIfOpen();
      else void syncSourceHealth();
    }
  },
);
const syncNavTitle = computed(() => {
  if (navCollapsed.value) return t("frame.nav.sync");
  if (syncAttention.value) return t("frame.nav.sync_needs_attention");
  if (syncState.value === "offline") return t("frame.nav.sync_location_is_offline");
  if (syncState.value === "paused") return t("frame.nav.sync_is_paused");
  return "";
});
let syncPoller: Poller | null = null;
let lastSyncProblem = "";
let syncToastId: number | null = null;
const closeSyncToast = () => {
  if (syncToastId !== null) dismissToast(syncToastId);
  syncToastId = null;
};
const pollSyncStatus = async () => {
  try {
    const status = await api.getSyncStatus();
    const update = trackSyncProblem(lastSyncProblem, status);
    syncState.value = status.state || "off";
    syncAttention.value = update.attention;
    if (update.close) closeSyncToast();
    // On the Sync page the problem is already in view; record it so leaving
    // the page does not show it again.
    // A new problem replaces the toast of the previous one, also on that page.
    if (update.show) closeSyncToast();
    if (update.show && router.currentRoute.value.path !== "/sync") {
      syncToastId = notify(update.show, "error", t("frame.notice.library_sync"), { label: t("frame.notice.open_sync"), run: () => void router.push("/sync") });
    }
    lastSyncProblem = update.key;
  } catch (error) {
    console.error("Failed to read sync status", error);
  }
};

// Install-from-archive dialog (global so any view or toast can open it).
const showInstallModal = ref(false);
// The open install came from the Add Game dialog, which waits for its draft back.
let installReturnsToAddGame = false;
const finishAddGameHandoff = (installed: boolean) => {
  if (!installReturnsToAddGame) return;
  installReturnsToAddGame = false;
  endAddGameHandoff(installed);
};
watch(showInstallModal, value => {
  updateDownloads.setInstallDialogOpen(value);
  if (!value) {
    installArchivePassword.value = "";
    installVersion.value = "";
    // Closed without an install: the Add Game dialog opens again with its edits.
    finishAddGameHandoff(false);
  }
});
const onArchiveInstalled = (archivePath: string) => {
  finishAddGameHandoff(true);
  updateDownloads.markInstalled(archivePath);
};
const installGame = ref<GameRecord | null>(null);
const installArchivePath = ref("");
const installArchivePassword = ref("");
const installVersion = ref("");
const installAnotherVersion = ref(false);
const installPart = ref("");
const installPartCurrent = ref(false);
const installSeed = ref<InstallArchiveSeed | undefined>();

let installRequestId = 0;

const runInstallArchiveRequest = async (detail: InstallArchiveRequest) => {
  const requestId = ++installRequestId;
  let game: GameRecord | null = null;
  if (detail.gameId != null) {
    try {
      await gamesStore.refresh();
      game = gamesStore.games.value.find((entry) => entry.id === detail.gameId) || null;
    } catch (error) {
      console.error("Failed to resolve game for install dialog", error);
    }
  }
  // A newer request superseded this one while the game was resolving.
  if (requestId !== installRequestId) return;
  // Another request replaces an Add Game hand-off: that dialog gets its draft back.
  finishAddGameHandoff(false);
  installReturnsToAddGame = detail.returnToAddGame === true;
  // Set game and archive together so an open dialog re-seeds once per request.
  installGame.value = game;
  installArchivePath.value = detail.archivePath || "";
  installArchivePassword.value = detail.archivePassword || "";
  installAnotherVersion.value = detail.anotherVersion === true;
  installVersion.value = detail.version || "";
  installPart.value = detail.part || "";
  installPartCurrent.value = detail.partCurrent === true;
  installSeed.value = detail.seed;
  showInstallModal.value = true;
};

// Desktop drops: the open install dialog takes an archive; Library takes the rest.
const installModal = useTemplateRef<InstanceType<typeof InstallArchiveModal>>("installModal");
useNativeDropListener({
  surface: () => {
    if (onboarding.open.value) return { kind: "busy" };
    if (!showInstallModal.value) return null;
    if (openModalCount() > 1) return { kind: "busy" };
    return { kind: "install_archive", idle: installModal.value?.acceptsDroppedArchive() === true };
  },
  handle: async (route, detail) => {
    const request = installRequestId;
    const result = await takeDropFor(detail, route);
    if (result?.path && (request !== installRequestId || !installModal.value?.useDroppedArchive(result.path))) {
      notify(t("frame.notice.installer_changed_drop_the_archive"), "error");
    }
  },
});

const handleInstallArchiveRequest = async (event: Event) => {
  const detail = (event as CustomEvent<InstallArchiveRequest>).detail || {};
  if (onboarding.open.value || (onboarding.handoffPending.value && !detail.returnToAddGame)) {
    const label =
      detail.seed?.title?.trim() ||
      detail.archivePath?.split(/[\\/]/).pop()?.trim() ||
      t("frame.notice.archive");
    notify(t("frame.notice.from_extension_after_setup", { title: label }), "info");
    const seed = detail.seed;
    const sites = requestSites([seed?.f95Url, seed?.lcUrl, ...(seed?.links ?? []).map((link) => typeof link === "string" ? link : link.url)]);
    onboarding.enqueueExtensionRequest({ title: label, sites, run: () => runInstallArchiveRequest(detail) });
    return;
  }
  await runInstallArchiveRequest(detail);
};

// Downloads-folder scan (throttled, no background watcher).
const shownOfferKeys = new Set<string>();
const offerToastByKey = new Map<string, number>();

// Drop tracked offer toast ids when a toast closes on its own (timeout); only
// the explicit close button calls api.dismissDownloadOffer().
watch(() => toasts.map((toast) => toast.id), (ids) => {
  const active = new Set(ids);
  for (const [key, id] of offerToastByKey) {
    if (!active.has(id)) offerToastByKey.delete(key);
  }
});

const dismissOfferToast = (toastId: number) => {
  for (const [key, id] of offerToastByKey) {
    if (id === toastId) {
      offerToastByKey.delete(key);
      void api.dismissDownloadOffer(key);
      break;
    }
  }
  dismissToast(toastId);
};

const scanDownloadOffers = async () => {
  let offers: DownloadOffer[] = [];
  try {
    const result = await api.findDownloadOffers();
    if (!result?.success) return;
    offers = result.offers || [];
  } catch (error) {
    console.error("Failed to scan Downloads folder", error);
    return;
  }
  const availableKeys = new Set(offers.map(offer => offer.key));
  for (const [key, id] of offerToastByKey) {
    if (!availableKeys.has(key)) {
      offerToastByKey.delete(key);
      dismissToast(id);
    }
  }
  for (const offer of offers) {
    if (shownOfferKeys.has(offer.key)) continue;
    shownOfferKeys.add(offer.key);
    notify(
      t("frame.notice.version_is_waiting", { game_title: offer.game_title, latest_version: offer.archive_version || offer.latest_version }),
      "info",
      t("frame.notice.update_downloaded"),
      {
        label: t("frame.notice.install_update"),
        run: () => {
          offerToastByKey.delete(offer.key);
          window.dispatchEvent(
            new CustomEvent<InstallArchiveRequest>(INSTALL_ARCHIVE_EVENT, {
              detail: { gameId: offer.game_id, archivePath: offer.archive_path },
            }),
          );
        },
      },
    );
    const toast = toasts[toasts.length - 1];
    if (toast) offerToastByKey.set(offer.key, toast.id);
  }
};

// Closing the window while work runs. Without `closeRequestShown()` wLib quits
// after a few seconds, so tell it only once the question is on screen.
const askBeforeClosing = createCloseRequestHandler({
  ask: confirmChoiceFirst,
  shown: async () => {
    await nextTick();
    await api.closeRequestShown();
  },
  answer: async (answer, remember) => {
    const result = await api.answerCloseRequest(answer, remember);
    if (remember && result.success && answer !== "cancel") window.dispatchEvent(new CustomEvent(CLOSE_BEHAVIOR_EVENT, { detail: answer === "keep" ? "finish" : "quit" }));
  },
});
const handleCloseRequest = (event: Event) => {
  const work = (event as CustomEvent<{ work?: CloseWorkItem[] }>).detail?.work ?? [];
  askBeforeClosing(work).catch((error: unknown) => {
    console.error("Failed to answer the close request", error);
  });
};
const handleOpenPage = (event: Event) => {
  const path = openPagePath((event as CustomEvent<unknown>).detail);
  if (path && !onboarding.open.value) void router.push(path);
};

let startupGateOpen = false;
let unmounted = false;

// A page in the tray may be unloaded (utils/pageResume.ts).
let startDone = false;
let stopPageReports: (() => void) | null = null;
const pageFacts = (): PageFacts => ({
  started: startDone,
  setup: onboarding.open.value || onboarding.handoffPending.value,
  dialogs: modalStack.length,
  questions: confirmQueue.length,
  toasts: toasts.filter((toast) => !toastComesBack(toast)).length,
  pendingUndo: pendingRemovalIds.size + pendingUninstallCount(),
  busy: isUiBusy(),
  calls: api.pendingCalls,
  ...registeredFacts(document),
});
/** Whether this page continues one that was unloaded. Then it is no start of wLib. */
const continueUnloadedPage = async (): Promise<boolean> => {
  const answer = await api.takePageResume().catch(() => null);
  await router.isReady();
  const resumed = resumePage(answer, route.fullPath);
  const { path } = route;
  const stop = router.afterEach((to) => {
    if (to.path === path) return;
    stop();
    forgetViewState();
  });
  return resumed;
};
/** "wLib updated to v2.2.0", with a button for what is new. */
const UPDATED_NOTICE = "updated";
const showUpdatedNotice = (version: string) => {
  notify(t("frame.notice.wlib_updated_to_v", { version }), "info", "", {
    label: t("frame.notice.see_whats_new"),
    run: () => void router.push("/whats-new"),
  }, { again: { name: UPDATED_NOTICE, value: version } });
};
/** The browser extension was updated with wLib. `version` can be "". */
const EXTENSION_NOTICE = "extension-updated";
const showExtensionNotice = (version: string) => {
  const text = version ? t("frame.notice.browser_extension_updated_to_v", { version }) : t("frame.notice.browser_extension_updated_chromium");
  notify(text, "info", t("frame.notice.extension_updated"), undefined, { again: { name: EXTENSION_NOTICE, value: version } });
};
keepAppState({
  notifiedFinishedIds,
  notifiedAbandonedIds,
  shownOfferKeys,
  poll: {
    read: () => ({ lastUpdateProgress, firstUpdatePollDone, wasUpdateRunning, lastInfoRefreshToast, lastSyncProblem }),
    write: (kept) => ({ lastUpdateProgress, firstUpdatePollDone, wasUpdateRunning, lastInfoRefreshToast, lastSyncProblem } = kept),
  },
  notices: { [UPDATED_NOTICE]: showUpdatedNotice, [EXTENSION_NOTICE]: showExtensionNotice, [STYLE_NOTICE]: showStyleNotice, [LANGUAGE_NOTICE]: showLanguageNotice },
  downloads: updateDownloads,
});

const handleWindowFocus = () => {
  void reportWindowFocus();
  if (startupGateOpen) void scanDownloadOffers();
};

// Polls slow down and events may wait while the window is inactive; catch up
// at once when it becomes active again (design D7). The pollers made with
// startPoller run on their own.
const handleWindowActivated = () => {
  void gamesStore.refresh();
  void refreshRunningGames(() => api.getRunningGames());
  updateDownloads.refresh();
};
let stopActivationRefresh: (() => void) | null = null;
let stopBusyReport: (() => void) | null = null;

// During reload Qt can deliver the outgoing document's focus callback
// after its bridge has gone away. A normal minimize still reports visibility.
let pageHidden = false;
useEventListener(window, "pagehide", () => { pageHidden = true; });
useEventListener(document, "visibilitychange", () => {
  followPageVisibility();
  if (document.visibilityState === "hidden") commitTypedField(document);
});
useEventListener(window, "pageshow", () => {
  if (!pageHidden) return;
  pageHidden = false;
  void reportWindowFocus();
});
const reportWindowFocus = async () => {
  if (pageHidden) return;
  try {
    await api.setWindowFocused(document.visibilityState === "visible" && document.hasFocus(), isUiBusy());
  } catch (error) {
    console.error("Failed to report window focus", error);
  }
};

// The Library and Updates views refresh the same store, so one library
// change costs one load, not one per listener.
const refreshUpdateCount = (event: Event) => {
  const ids = refreshEventGameIds(event);
  return ids ? gamesStore.refreshGames(ids) : gamesStore.refresh();
};

// One toast per finished "Refresh F95 info" run. It lives here, not in the
// Library, so it still appears when the user leaves the Library during the check.
const announceInfoRefresh = (status: Awaited<ReturnType<typeof api.getUpdateStatus>>) => {
  // A new run must toast even when it changes the same games as the last one.
  if (status.running && status.refresh_info) lastInfoRefreshToast = "";
  const changed = changedInfoOfFinishedRefresh(status);
  if (!changed.length) return;
  const signature = JSON.stringify(changed);
  if (signature === lastInfoRefreshToast) return;
  lastInfoRefreshToast = signature;
  notifyUndo(tCountPlain("frame.notice.f95_info_changed_for_games", changed.length), () =>
    api.withLibraryBatch(async () => {
      let failures = 0;
      for (const { id, previous } of changed) {
        try { if (!(await api.updateGame(id, { ...previous })).success) failures++; }
        catch { failures++; }
      }
      window.dispatchEvent(new Event("wlib-refresh-library"));
      if (failures) throw new Error(tCountPlain("library.bulk.not_restored", failures));
    }));
};

const pollLibraryUpdates = async () => {
  if (pollingUpdates) return;
  pollingUpdates = true;
  try {
    const status = await api.getUpdateStatus();
    if (status.success === false) return;
    if (status.running && !wasUpdateRunning) {
      notifiedFinishedIds.clear();
      notifiedAbandonedIds.clear();
    }
    for (const result of status.results) {
      if (result.newly_finished && !notifiedFinishedIds.has(result.id)) {
        notifiedFinishedIds.add(result.id);
        notify(t("frame.notice.was_completed_by_its_developer", { title: result.title }), "success");
      }
      if (result.newly_abandoned && !notifiedAbandonedIds.has(result.id)) {
        notifiedAbandonedIds.add(result.id);
        notify(t("frame.notice.was_abandoned_by_its_developer", { title: result.title }), "info");
      }
    }
    // A catalog update can find an abandoned thread before any check does.
    if (status.abandoned_notices) {
      for (const notice of await api.takeAbandonedNotices().catch(() => [])) {
        notify(t("frame.notice.was_abandoned_by_its_developer", { title: notice.title }), "info");
      }
    }
    const { signature, changed, refresh } = libraryRefreshAfterPoll(
      lastUpdateProgress,
      status,
      !firstUpdatePollDone,
    );
    firstUpdatePollDone = true;
    lastUpdateProgress = signature;
    if (refresh) {
      window.dispatchEvent(new Event("wlib-refresh-library"));
    }
    // A short check can start and finish between two polls; don't require
    // having observed `running` before offering a matching downloaded archive.
    // Before the startup gate opens, the gate's own scan covers this one.
    if (startupGateOpen && shouldScanDownloadsAfterCheck(status, wasUpdateRunning, changed)) {
      void scanDownloadOffers();
    }
    wasUpdateRunning = !!status.running;
    updateCheckRunning.value = wasUpdateRunning;
    announceInfoRefresh(status);
  } catch (error) {
    console.error("Failed to refresh update progress", error);
  } finally {
    pollingUpdates = false;
  }
};

const releaseToastPointer = (id: number, event: MouseEvent) => {
  const element = event.currentTarget as HTMLElement;
  setToastHeld(id, element.contains(document.activeElement));
};

// Ctrl+N opens Add Game from any view; LibraryView handles ?action=add.
// Ctrl+Z runs the newest Undo toast (outside text inputs), even from a modal
// that created the toast (e.g. GameDetailModal source actions, Discover wishlist).
const handleGlobalShortcut = (event: KeyboardEvent) => {
  if (!(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey) return;
  const target = event.target instanceof Element ? event.target : null;
  if (event.key.toLowerCase() === "z") {
    if (target?.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"])')) return;
    if (!toasts.some((item) => item.undo)) return;
    event.preventDefault();
    void runNewestUndo();
    return;
  }
  if (document.querySelector('[aria-modal="true"]')) return;
  if (event.key.toLowerCase() !== "n") return;
  event.preventDefault();
  void router.push({ path: "/", query: { action: "add" } });
};

const toggleTheme = () => setThemePreference(nextThemePreference(themePreference.value));
const themeControlLabel = computed(() => themeCycleLabel(themePreference.value));

const toggleNavCollapse = () => {
  // While the filters pane collapses the sidebar, expanding and collapsing
  // again only change the override, so the saved choice stays as it is.
  if (navAutoCollapsed.value && !isNavCollapsed.value) {
    navAutoOverride.value = true;
    return;
  }
  if (navAutoOverride.value && !isNavCollapsed.value) {
    navAutoOverride.value = false;
    return;
  }
  // The user's own collapsed choice under the open pane: expand it for real.
  if (navAutoCollapsed.value) navAutoOverride.value = true;
  isNavCollapsed.value = !isNavCollapsed.value;
  try {
    localStorage.setItem(
      navCollapsedStorageKey,
      isNavCollapsed.value ? "true" : "false",
    );
  } catch (error) {
    console.warn("Could not save nav state", error);
  }
};

// The sites an extension add comes from. After setup, a queued add whose
// sites were all turned off meanwhile does not open.
const requestSites = (urls: (string | undefined)[]): string[] =>
  [...new Set(urls.map((url) => providerForMediaUrl(url || "")).filter(Boolean))];

const extensionAddSites = (data: ExtensionGameDetail): string[] =>
  requestSites([data.url, data.lc_url, ...(data.links ?? []).map((link) => link.url)]);

const runExtensionAdd = async (data: ExtensionGameDetail | undefined) => {
  if (data && (data.url || data.lc_url || data.links?.length)) {
    await router.push({ path: "/", query: extensionAddQuery(data) }).catch((err) => console.error("Router error:", err));
  }
};

const handleExtensionAdd = (event: Event) => {
  const data = (event as CustomEvent<ExtensionGameDetail>).detail;
  if (!data || !(data.url || data.lc_url || data.links?.length)) return;
  if (onboarding.open.value || onboarding.handoffPending.value) {
    const title = data.title?.trim() || t("frame.notice.game");
    notify(t("frame.notice.from_extension_after_setup", { title }), "info");
    onboarding.enqueueExtensionRequest({ title, sites: extensionAddSites(data), run: () => runExtensionAdd(data) });
    return;
  }
  void runExtensionAdd(data);
};

const runExtensionOpen = async (data: ExtensionGameDetail | undefined) => {
  if (data && (data.url || data.gameId)) {
    await router.push({ path: "/", query: extensionOpenQuery(data) }).catch((err) => console.error("Router error:", err));
  }
};

const handleExtensionOpen = (event: Event) => {
  const data = (event as CustomEvent<ExtensionGameDetail>).detail;
  if (!data || !(data.url || data.gameId)) return;
  if (onboarding.open.value || onboarding.handoffPending.value) {
    const title = data.title?.trim() || t("frame.notice.game");
    notify(t("frame.notice.from_extension_after_setup", { title }), "info");
    // Opening a game already in the library needs no site.
    onboarding.enqueueExtensionRequest({ title, sites: [], run: () => runExtensionOpen(data) });
    return;
  }
  void runExtensionOpen(data);
};

const handleSteamCovers = () => { void convertSteamCovers(api); };

// Small copies of the covers that only the page can read. Only after the first
// library load: the event can come earlier, but must not slow the start.
const copyCovers = createCoverCopier(api, {
  paused: () => !startupGateOpen || unmounted || document.hidden || runningGameIds.value.size > 0,
  idle: whenIdle,
  visibleGameIds,
  shrink: shrinkCover,
});
watch(() => runningGameIds.value.size, (running) => { if (!running) void copyCovers(); });

// Scrolling glides unless Animations are off. Python also asks the system.
const keepSmoothScrolling = createSmoothScrollingKeeper({
  load: async () => (await api.getSettings()).smooth_scrolling !== false,
  save: async (on) => (await api.saveSettings({ smooth_scrolling: on })).success === true,
  wanted: () => motionEnabled.value,
});
const saveSmoothScrolling = () => { if (startupGateOpen && !unmounted) void keepSmoothScrolling(); };
watch(motionEnabled, saveSmoothScrolling);

// A browser extension that is not allowed yet asked to connect.
const handleExtensionPairing = () => {
  answerPairingRequests(api, confirmAction).catch((error) => console.error("Extension pairing failed", error));
};

const handleLaunchError = (event: Event) => {
  const message = (event as CustomEvent<{ error: string }>).detail?.error;
  if (message) notify(message, "error", t("frame.notice.game_launch_failed"));
};
// An After exit command failed; the play time is saved.
const handleLaunchCommandWarning = (event: Event) => {
  const detail = (event as CustomEvent<{ gameId?: number | null; error?: string }>).detail;
  if (!detail?.error) return;
  const title = gamesStore.games.value.find((game) => game.id === detail.gameId)?.title;
  notify(detail.error, "error", title ? t("frame.notice.game_after_exit_command", { title }) : t("frame.notice.after_exit_command"));
};

// The automatic save backup after a session, or before a launch, failed.
const handleSaveBackup = (event: Event) => {
  const detail = (event as CustomEvent<{ gameId?: number | null; success?: boolean; error?: string }>).detail;
  if (!detail || detail.success !== false || !detail.error) return;
  const title = gamesStore.games.value.find((game) => game.id === detail.gameId)?.title;
  notify(detail.error, "error", title ? t("frame.notice.game_saves_not_backed_up", { title }) : t("frame.notice.saves_not_backed_up"));
};

// A move of the save backups ended; it goes on when the user leaves Settings.
const handleSaveBackupMove = (event: Event) => {
  const end = (event as CustomEvent<SaveBackupMoveEnd>).detail;
  const toast = end && backupMoveToast(end, backupMoveView.rowVisible());
  if (toast) notify(toast.message, toast.type, toast.title);
};

// wLib started again after a change of its data folder. The deletion of the old
// copy can end later than the first question and comes as an event.
let dataFolderResultShown = false;
const showDataFolderResult = (info: DataFolderInfo | ApiErrorResult | null | undefined) => {
  if (!info || info.success === false || !("path" in info)) return;
  // Files that are left from an earlier start show only in Settings.
  if (!info.result && !dataFolderResultShown) return;
  const toast = dataFolderToast(info);
  if (!toast) return;
  dataFolderResultShown = true;
  rememberDataFolderFailure(info);
  notify(toast.message, toast.type, toast.title, undefined, { key: "data-folder" });
  if (info.result) void api.acknowledgeDataFolderResult().catch(() => {});
};
const handleDataFolder = (event: Event) => {
  const info = (event as CustomEvent<DataFolderInfo>).detail;
  if (info?.result || (info?.left_count ?? 0) > 0) showDataFolderResult(info);
};

const handleUpdateTrialPlaytimeTick = (event: Event) => {
  const detail = (
    event as CustomEvent<{
      gameId?: number | null;
      isFinal?: boolean;
      updateTrial?: {
        targetId?: number;
        version?: string;
        oldVersion?: string;
        oldLabel?: string;
      } | null;
    }>
  ).detail;
  if (!detail?.isFinal || !detail.updateTrial || typeof detail.gameId !== "number") return;
  const gameId = detail.gameId;
  const game = gamesStore.games.value.find((item) => item.id === gameId);
  const text = updateTrialToastText({
    title: game?.title,
    version: detail.updateTrial.version,
    oldVersion: detail.updateTrial.oldVersion,
    oldLabel: detail.updateTrial.oldLabel,
  });
  notify(
    text.message,
    "info",
    text.title,
    {
      label: text.actionLabel,
      run: () => {
        void router
          .push({ path: "/", query: { action: "open", gameId: String(gameId) } })
          .catch((err) => console.error("Router error:", err));
      },
    },
    { key: `update-trial:${gameId}` },
  );
};

// One toast after an update to a version with release notes, one after the update
// that brought the New style, and one when wLib took the language of the computer.
// A fresh install only records the version, and the toasts wait until onboarding closes.
const showWhatsNewNotice = async (
  onboardingState: Promise<OnboardingStateResponse | null>,
  onboardingStarted: Promise<boolean>,
) => {
  try {
    const [state, versionInfo, settings] = await Promise.all([
      onboardingState,
      api.get_app_version(),
      api.getSettings(),
    ]);
    if (!state || state.success === false) return;
    const start = {
      running: versionInfo?.version || "",
      seen: settings?.whats_new_seen_version || "",
      // An existing install without setup status is not a new install.
      onboardingFinishedAtStart:
        state.status === "done" || state.status === "skipped" || state.profile === "existing" || state.profile === "finished",
    };
    const decision = decideWhatsNew({ ...start, notedVersions: bundledNoteVersions() });
    const styleNotice = decideStyleNotice({ ...start, styleChosen: styleWasChosen() });
    const languageNotice = decideLanguageNotice({
      shown: pageLanguage(), fromFile: textsFromFile, chosen: settings?.language || "", seen: settings?.language_notice_seen !== false,
    });
    if (decision.show || styleNotice || languageNotice) {
      await onboardingStarted;
      if (onboarding.open.value) {
        await new Promise<void>((resolve) => {
          const stop = watch(onboarding.open, (isOpen) => {
            if (isOpen) return;
            stop();
            resolve();
          });
        });
      }
    }
    if (decision.record) {
      await api.saveSettings({ whats_new_seen_version: decision.record });
    }
    if (decision.show) {
      showUpdatedNotice(decision.version);
    }
    if (styleNotice) showStyleNotice();
    if (languageNotice) {
      await api.saveSettings({ language_notice_seen: true });
      showLanguageNotice();
    }
  } catch (error) {
    console.error("Could not check the update notice", error);
  }
};

const showAppRelease = (version: string | undefined) => {
  if (!version || !currentVersion.value) return;
  latestVersion.value = version;
  hasAppUpdate.value = isNewerVersion(version, currentVersion.value);
};
const handleAppRelease = (event: Event) =>
  showAppRelease((event as CustomEvent<{ version?: string }>).detail?.version);

onMounted(() => {
  watchFields(document);
  onWebviewReady(async () => {
    const firstLibraryLoad = gamesStore.refresh();
    const resumed = await continueUnloadedPage();
    if (unmounted) return;
    const presenceEventsAtRequest = controllerPresenceEvents;
    void api.getControllerPresence().then(({ success, present }) => {
      if (success && presenceEventsAtRequest === controllerPresenceEvents) {
        controllerInput?.setPresence(present);
      }
    }).catch((error) => console.error("Controller presence check failed", error));
    // Read the onboarding state once: the update notice needs to know whether
    // onboarding was finished when this run started.
    const onboardingState = api.getOnboardingState().catch((error: unknown) => {
      console.error("Could not read onboarding state", error);
      return null;
    });
    const onboardingStarted = onboardingState.then((state) => onboarding.start(state ?? undefined));
    if (!resumed) void showWhatsNewNotice(onboardingState, onboardingStarted);
    handleSteamCovers();
    // Requests that arrived before the window could show a question.
    handleExtensionPairing();
    void api.getStartupLaunchError().then(({ error }) => { if (error) notify(error, "error", t("frame.notice.game_launch_failed")); });
    void api.getDataFolder().then(showDataFolderResult).catch(() => {});
    void showModRepairNotices();
    // Listen only once the backend is injected: a focus event at startup would
    // otherwise scan the mocks and the 60 s throttle would skip this real scan.
    window.addEventListener("focus", handleWindowFocus);
    stopActivationRefresh = onWindowActivated(handleWindowActivated);
    stopBusyReport = onUiBusyChange(() => void reportWindowFocus());
    window.addEventListener("blur", reportWindowFocus);
    document.addEventListener("visibilitychange", reportWindowFocus);
    void reportWindowFocus();
    updatePoller = startPoller(pollLibraryUpdates, () => 5000);
    updatePoller.runNow();

    // Let the first game list load and initial Library render go ahead of
    // costly non-critical startup work (design D4).
    await waitForStartupGate(firstLibraryLoad);
    if (unmounted) return;
    startupGateOpen = true;
    if (!resumed) void api.reportFirstLibraryLoad().catch(() => {});
    void copyCovers();
    saveSmoothScrolling();
    void syncSourceHealth();
    updateDownloads.startPolling();
    void scanDownloadOffers();
    syncPoller = startPoller(pollSyncStatus, () => 15000);
    syncPoller.runNow();
    try {
      const extensionSync = resumed ? null : await api.getStartupExtensionSyncStatus();
      if (extensionSync?.success && extensionSync?.updated) {
        showExtensionNotice(extensionSync.installed_version || extensionSync.bundled_version || "");
      }

      const versionInfo = await api.get_app_version();
      currentVersion.value = versionInfo?.version || "";

      // The backend looks for a new release by itself (core/background_schedule.py)
      // and sends wlib-app-release.
      showAppRelease((await api.getKnownAppRelease())?.version);
    } catch (e) {
      console.error("Failed to read the app version", e);
    }
    await onboardingStarted;
    startDone = true;
    describePage(pageFacts, () => collectPageState(route.fullPath));
    stopPageReports = startPageReports(document, pageFacts, () => collectPageState(route.fullPath),
      (mayUnload, reason, state) => api.reportPageState(mayUnload, reason, state));
  });
});
useEventListener(window, "wlib-launch-error", handleLaunchError);
useEventListener(window, APP_RELEASE_EVENT, handleAppRelease);
useEventListener(window, CLOSE_REQUEST_EVENT, handleCloseRequest);
useEventListener(window, OPEN_PAGE_EVENT, handleOpenPage);
useEventListener(window, "wlib-launch-command-warning", handleLaunchCommandWarning);
useEventListener(window, "wlib-save-backup", handleSaveBackup);
useEventListener(window, "wlib-save-backup-move", handleSaveBackupMove);
useEventListener(window, "wlib-data-folder", handleDataFolder);
useEventListener(window, "wlib-playtime-tick", handleUpdateTrialPlaytimeTick);
useEventListener(window, "wlib-steam-covers", handleSteamCovers);
useEventListener(window, COVER_COPIES_EVENT, copyCovers);
useEventListener(document, "visibilitychange", copyCovers);
useEventListener(window, "keydown", handleGlobalShortcut);
useEventListener(window, "wlib-extension-add", handleExtensionAdd);
useEventListener(window, "wlib-extension-open", handleExtensionOpen);
useEventListener(window, EXTENSION_PAIRING_EVENT, handleExtensionPairing);
useEventListener(window, "wlib-refresh-library", refreshUpdateCount);
useEventListener(window, "wlib-source-health", handleSourceHealthEvent);
useEventListener(window, INSTALL_ARCHIVE_EVENT, handleInstallArchiveRequest);

onUnmounted(() => {
  unmounted = true;
  updateDownloads.stopPolling();
  window.removeEventListener("focus", handleWindowFocus);
  window.removeEventListener("blur", reportWindowFocus);
  document.removeEventListener("visibilitychange", reportWindowFocus);
  updatePoller?.stop();
  syncPoller?.stop();
  stopActivationRefresh?.();
  stopBusyReport?.();
  stopPageReports?.();
});
</script>

<template>
  <ControllerSelect />
  <ControllerHints v-if="inputModality === 'controller' || tvModeActive" />
  <div class="app-shell flex h-[var(--app-vh)] w-[var(--app-vw)] overflow-hidden">
    <!-- Sidebar -->
    <aside
      :inert="onboarding.open.value"
      :class="[
        navCollapsed ? 'w-16' : 'w-64',
        'flex flex-col shrink-0 overflow-y-auto overflow-x-hidden collapse-width-transition',
      ]"
      style="
        background: var(--bg-surface);
        border-right: 1px solid var(--border);
      "
    >
      <!-- Takes the free height, so the gap between the page groups can grow. -->
      <div class="flex flex-1 flex-col">
        <SidebarBrand :collapsed="navCollapsed" />

        <nav class="sidebar-nav mt-2" :class="navCollapsed ? 'px-2' : 'sidebar-nav--wide'">
          <router-link
            to="/"
            :title="navCollapsed ? t('frame.nav.library') : ''"
            :class="[
              'nav-entry flex items-center px-4 py-2.5 rounded-lg text-sm font-medium',
              navCollapsed ? 'justify-center' : 'gap-3',
            ]"
            active-class="nav-active"
            exact-active-class="nav-active"
          >
            <NavIcon name="library"><IconLayout2 class="shrink-0" :size="18" /></NavIcon>
            <span
              class="whitespace-nowrap transition-opacity duration-150"
              :class="navCollapsed ? 'opacity-0 w-0 overflow-hidden' : 'opacity-100'"
              >{{ t("frame.nav.library") }}</span
            >
          </router-link>

          <router-link
            to="/discover"
            :title="navCollapsed ? t('frame.nav.discover') : ''"
            :aria-label="t('frame.nav.discover')"
            :class="[
              'nav-entry flex items-center px-4 py-2.5 rounded-lg text-sm font-medium',
              navCollapsed ? 'justify-center' : 'gap-3',
            ]"
            active-class="nav-active"
            exact-active-class="nav-active"
          >
            <NavIcon name="discover"><IconCompass class="shrink-0" :size="18" /></NavIcon>
            <span
              class="whitespace-nowrap transition-opacity duration-150"
              :class="navCollapsed ? 'opacity-0 w-0 overflow-hidden' : 'opacity-100'"
              >{{ t("frame.nav.discover") }}</span
            >
          </router-link>

          <router-link
            to="/updates"
            :title="updatesNavTitle"
            :aria-label="updatesNavTitle"
            :class="[
              'nav-entry flex items-center px-4 py-2.5 rounded-lg text-sm font-medium',
              navCollapsed ? 'justify-center' : 'gap-3',
            ]"
            active-class="nav-active"
            exact-active-class="nav-active"
          >
            <NavIcon name="updates"><IconReload class="shrink-0" :size="18" /></NavIcon>
            <span
              class="whitespace-nowrap transition-opacity duration-150"
              :class="navCollapsed ? 'opacity-0 w-0 overflow-hidden' : 'opacity-100'"
              >{{ t("frame.nav.updates") }}</span
            >
            <span
              v-if="availableUpdateCount"
              class="nav-count rounded-(--radius-full) px-1.5 min-w-5 text-center font-bold"
              :class="navCollapsed ? 'absolute -top-1 -right-1' : 'ml-auto'"
              style="background: var(--brand); color: var(--on-brand)"
              aria-hidden="true"
              >{{ availableUpdateCount }}</span
            >
            <span
              v-if="sourceHealthPending"
              class="rounded-(--radius-full) w-2 h-2"
              :class="navCollapsed ? 'absolute top-1 left-1' : availableUpdateCount ? '' : 'ml-auto'"
              style="background: #ef4444"
              aria-hidden="true"
              data-testid="updates-source-warning"
            ></span>
          </router-link>

          <router-link
            to="/downloads"
            :title="downloadsNavTitle"
            :aria-label="downloadsNavTitle"
            :class="[
              'nav-entry flex items-center px-4 py-2.5 rounded-lg text-sm font-medium',
              navCollapsed ? 'justify-center' : 'gap-3',
            ]"
            active-class="nav-active"
            exact-active-class="nav-active"
          >
            <NavIcon name="downloads"><IconDownload class="shrink-0" :size="18" /></NavIcon>
            <span
              class="whitespace-nowrap transition-opacity duration-150"
              :class="navCollapsed ? 'opacity-0 w-0 overflow-hidden' : 'opacity-100'"
              >{{ t("frame.nav.downloads") }}</span
            >
            <span
              v-if="updateDownloads.badge.value.count"
              class="nav-count rounded-(--radius-full) px-1.5 min-w-5 text-center font-bold"
              :class="navCollapsed ? 'absolute -top-1 -right-1' : 'ml-auto'"
              style="background: var(--brand); color: var(--on-brand)"
              aria-hidden="true"
              data-testid="downloads-count"
              >{{ updateDownloads.badge.value.count }}</span
            >
            <span
              v-if="updateDownloads.badge.value.warning"
              class="rounded-(--radius-full) w-2 h-2"
              :class="navCollapsed ? 'absolute top-1 left-1' : updateDownloads.badge.value.count ? '' : 'ml-auto'"
              style="background: #ef4444"
              aria-hidden="true"
              data-testid="downloads-warning"
            ></span>
          </router-link>

          <router-link
            v-if="statsEnabled"
            to="/stats"
            :title="navCollapsed ? t('frame.nav.stats') : ''"
            :aria-label="t('frame.nav.stats')"
            :class="[
              'nav-entry flex items-center px-4 py-2.5 rounded-lg text-sm font-medium',
              navCollapsed ? 'justify-center' : 'gap-3',
            ]"
            active-class="nav-active"
            exact-active-class="nav-active"
          >
            <NavIcon name="stats"><IconChartBar class="shrink-0" :size="18" /></NavIcon>
            <span
              class="whitespace-nowrap transition-opacity duration-150"
              :class="navCollapsed ? 'opacity-0 w-0 overflow-hidden' : 'opacity-100'"
              >{{ t("frame.nav.stats") }}</span
            >
          </router-link>

          <!-- Daily pages above, utility pages below. -->
          <div class="nav-group-gap" aria-hidden="true"></div>

          <router-link
            to="/storage"
            :title="navCollapsed ? t('frame.nav.storage') : ''"
            :aria-label="navCollapsed ? t('frame.nav.storage') : undefined"
            :class="[
              'nav-entry flex items-center px-4 py-2.5 rounded-lg text-sm font-medium w-full text-left',
              navCollapsed ? 'justify-center' : 'gap-3',
            ]"
            active-class="nav-active"
            exact-active-class="nav-active"
          >
            <NavIcon name="storage"><IconChartPie class="shrink-0" :size="18" /></NavIcon>
            <span
              class="whitespace-nowrap transition-opacity duration-150"
              :class="navCollapsed ? 'opacity-0 w-0 overflow-hidden' : 'opacity-100'"
              >{{ t("frame.nav.storage") }}</span
            >
          </router-link>

          <router-link
            to="/import-export"
            :title="navCollapsed ? t('frame.nav.import_export') : ''"
            :aria-label="navCollapsed ? t('frame.nav.import_export') : undefined"
            :class="[
              'nav-entry flex items-center px-4 py-2.5 rounded-lg text-sm font-medium w-full text-left',
              navCollapsed ? 'justify-center' : 'gap-3',
            ]"
            active-class="nav-active"
            exact-active-class="nav-active"
          >
            <NavIcon name="importExport"><IconDatabaseExport class="shrink-0" :size="18" /></NavIcon>
            <span
              class="whitespace-nowrap transition-opacity duration-150"
              :class="navCollapsed ? 'opacity-0 w-0 overflow-hidden' : 'opacity-100'"
              >{{ t("frame.nav.import_export") }}</span
            >
          </router-link>

          <router-link
            to="/sync"
            :title="syncNavTitle"
            :class="[
              'nav-entry flex items-center px-4 py-2.5 rounded-lg text-sm font-medium',
              navCollapsed ? 'justify-center' : 'gap-3',
            ]"
            active-class="nav-active"
            exact-active-class="nav-active"
          >
            <NavIcon name="sync"><IconCloud class="shrink-0" :size="18" /></NavIcon>
            <span
              class="whitespace-nowrap transition-opacity duration-150"
              :class="navCollapsed ? 'opacity-0 w-0 overflow-hidden' : 'opacity-100'"
              >{{ t("frame.nav.sync") }}</span
            >
            <span
              v-if="syncAttention"
              class="rounded-(--radius-full) w-2 h-2"
              :class="navCollapsed ? 'absolute top-1 right-1' : 'ml-auto'"
              style="background: #ef4444"
              :aria-label="t('frame.nav.sync_needs_attention')"
              role="img"
            ></span>
          </router-link>

          <router-link
            to="/extension"
            :title="navCollapsed ? t('frame.nav.extension') : ''"
            :class="[
              'nav-entry flex items-center px-4 py-2.5 rounded-lg text-sm font-medium',
              navCollapsed ? 'justify-center' : 'gap-3',
            ]"
            active-class="nav-active"
            exact-active-class="nav-active"
          >
            <NavIcon name="extension"><IconPuzzle class="shrink-0" :size="18" /></NavIcon>
            <span
              class="whitespace-nowrap transition-opacity duration-150"
              :class="navCollapsed ? 'opacity-0 w-0 overflow-hidden' : 'opacity-100'"
              >{{ t("frame.nav.extension") }}</span
            >
          </router-link>

          <router-link
            to="/settings"
            :title="navCollapsed ? t('frame.nav.settings') : ''"
            :class="[
              'nav-entry flex items-center px-4 py-2.5 rounded-lg text-sm font-medium',
              navCollapsed ? 'justify-center' : 'gap-3',
            ]"
            active-class="nav-active"
            exact-active-class="nav-active"
          >
            <NavIcon name="settings"><IconSettings class="shrink-0" :size="18" /></NavIcon>
            <span
              class="whitespace-nowrap transition-opacity duration-150"
              :class="navCollapsed ? 'opacity-0 w-0 overflow-hidden' : 'opacity-100'"
              >{{ t("frame.nav.settings") }}</span
            >
          </router-link>
          <SidebarGirl v-if="sidebarGirl && stylePreference === 'ink' && !navCollapsed" />
        </nav>
      </div>

      <!-- Footer: one icon strip (theme, links, collapse) and the app version line under it -->
      <div
        class="footer-block flex flex-col"
        :class="navCollapsed ? 'items-center gap-1 px-2 py-3' : 'footer-block--wide gap-1 py-3'"
        style="border-top: 1px solid var(--border)"
      >
        <div
          class="flex items-center"
          :class="navCollapsed ? 'flex-col gap-1' : 'gap-1'"
          data-testid="sidebar-footer-strip"
        >
          <button
            type="button"
            @click="toggleTheme"
            class="nav-link footer-icon flex items-center justify-center rounded-lg p-2"
            :title="themeControlLabel"
            :aria-label="themeControlLabel"
          >
            <NavIcon :name="themePreference === 'system' ? 'themeSystem' : themePreference === 'light' ? 'themeLight' : 'themeDark'">
              <IconDeviceDesktop v-if="themePreference === 'system'" :size="18" aria-hidden="true" />
              <IconSun v-else-if="themePreference === 'light'" :size="18" aria-hidden="true" />
              <IconMoon v-else :size="18" aria-hidden="true" />
            </NavIcon>
          </button>

          <a
            v-if="!navCollapsed"
            href="https://github.com/kirin-3/wLib"
            rel="noopener noreferrer"
            class="nav-link footer-icon flex items-center justify-center rounded-lg p-2"
            :title="t('frame.nav.view_source_on_github')"
            :aria-label="t('frame.nav.view_source_on_github')"
            @click.prevent="openFooterLink('https://github.com/kirin-3/wLib')"
          >
            <NavIcon name="github"><IconBrandGithub :size="18" aria-hidden="true" /></NavIcon>
          </a>

          <a
            v-if="!navCollapsed"
            href="https://thekirin.net/discord"
            rel="noopener noreferrer"
            class="nav-link footer-icon flex items-center justify-center rounded-lg p-2"
            :title="t('frame.nav.join_the_discord')"
            :aria-label="t('frame.nav.join_the_discord')"
            @click.prevent="openFooterLink('https://thekirin.net/discord')"
          >
            <NavIcon name="discord"><IconBrandDiscord :size="18" aria-hidden="true" /></NavIcon>
          </a>

          <a
            v-if="!navCollapsed"
            href="https://buymeacoffee.com/thekirin"
            rel="noopener noreferrer"
            class="nav-link footer-icon flex items-center justify-center rounded-lg p-2"
            :title="t('frame.nav.buy_me_a_coffee')"
            :aria-label="t('frame.nav.buy_me_a_coffee')"
            @click.prevent="openFooterLink('https://buymeacoffee.com/thekirin')"
          >
            <NavIcon name="coffee">
              <!-- Buy Me a Coffee logo from Simple Icons (CC0) -->
              <svg class="w-[18px] h-[18px]" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                  <path d="M20.216 6.415l-.132-.666c-.119-.598-.388-1.163-1.001-1.379-.197-.069-.42-.098-.57-.241-.152-.143-.196-.366-.231-.572-.065-.378-.125-.756-.192-1.133-.057-.325-.102-.69-.25-.987-.195-.4-.597-.634-.996-.788a5.723 5.723 0 00-.626-.194c-1-.263-2.05-.36-3.077-.416a25.834 25.834 0 00-3.7.062c-.915.083-1.88.184-2.75.5-.318.116-.646.256-.888.501-.297.302-.393.77-.177 1.146.154.267.415.456.692.58.36.162.737.284 1.123.366 1.075.238 2.189.331 3.287.37 1.218.05 2.437.01 3.65-.118.299-.033.598-.073.896-.119.352-.054.578-.513.474-.834-.124-.383-.457-.531-.834-.473-.466.074-.96.108-1.382.146-1.177.08-2.358.082-3.536.006a22.228 22.228 0 01-1.157-.107c-.086-.01-.18-.025-.258-.036-.243-.036-.484-.08-.724-.13-.111-.027-.111-.185 0-.212h.005c.277-.06.557-.108.838-.147h.002c.131-.009.263-.032.394-.048a25.076 25.076 0 013.426-.12c.674.019 1.347.067 2.017.144l.228.031c.267.04.533.088.798.145.392.085.895.113 1.07.542.055.137.08.288.111.431l.319 1.484a.237.237 0 01-.199.284h-.003c-.037.006-.075.01-.112.015a36.704 36.704 0 01-4.743.295 37.059 37.059 0 01-4.699-.304c-.14-.017-.293-.042-.417-.06-.326-.048-.649-.108-.973-.161-.393-.065-.768-.032-1.123.161-.29.16-.527.404-.675.701-.154.316-.199.66-.267 1-.069.34-.176.707-.135 1.056.087.753.613 1.365 1.37 1.502a39.69 39.69 0 0011.343.376.483.483 0 01.535.53l-.071.697-1.018 9.907c-.041.41-.047.832-.125 1.237-.122.637-.553 1.028-1.182 1.171-.577.131-1.165.2-1.756.205-.656.004-1.31-.025-1.966-.022-.699.004-1.556-.06-2.095-.58-.475-.458-.54-1.174-.605-1.793l-.731-7.013-.322-3.094c-.037-.351-.286-.695-.678-.678-.336.015-.718.3-.678.679l.228 2.185.949 9.112c.147 1.344 1.174 2.068 2.446 2.272.742.12 1.503.144 2.257.156.966.016 1.942.053 2.892-.122 1.408-.258 2.465-1.198 2.616-2.657.34-3.332.683-6.663 1.024-9.995l.215-2.087a.484.484 0 01.39-.426c.402-.078.787-.212 1.074-.518.455-.488.546-1.124.385-1.766zm-1.478.772c-.145.137-.363.201-.578.233-2.416.359-4.866.54-7.308.46-1.748-.06-3.477-.254-5.207-.498-.17-.024-.353-.055-.47-.18-.22-.236-.111-.71-.054-.995.052-.26.152-.609.463-.646.484-.057 1.046.148 1.526.22.577.088 1.156.159 1.737.212 2.48.226 5.002.19 7.472-.14.45-.06.899-.13 1.345-.21.399-.072.84-.206 1.08.206.166.281.188.657.162.974a.544.544 0 01-.169.364zm-6.159 3.9c-.862.37-1.84.788-3.109.788a5.884 5.884 0 01-1.569-.217l.877 9.004c.065.78.717 1.38 1.5 1.38 0 0 1.243.065 1.658.065.447 0 1.786-.065 1.786-.065.783 0 1.434-.6 1.499-1.38l.94-9.95a3.996 3.996 0 00-1.322-.238c-.826 0-1.491.284-2.26.613z" />
              </svg>
            </NavIcon>
          </a>

          <button
            v-if="!tvModeActive"
            type="button"
            @click="toggleNavCollapse"
            class="nav-link footer-icon flex items-center justify-center rounded-lg p-2"
            :class="navCollapsed ? '' : 'ml-auto'"
            :title="navCollapsed ? t('frame.nav.expand_navigation') : t('frame.nav.collapse_navigation')"
            :aria-label="navCollapsed ? t('frame.nav.expand_navigation') : t('frame.nav.collapse_navigation')"
          >
            <NavIcon :name="navCollapsed ? 'expand' : 'collapse'">
              <IconLayoutSidebarLeftExpand v-if="navCollapsed" :size="18" aria-hidden="true" />
              <IconLayoutSidebarLeftCollapse v-else :size="18" aria-hidden="true" />
            </NavIcon>
          </button>
        </div>

        <router-link
          v-if="hasAppUpdate"
          to="/updates"
          class="app-version-update font-mono font-bold rounded-md"
          :class="navCollapsed ? '-mx-1.5 py-0.5 text-xs text-center' : 'self-start px-2 py-0.5 text-xs'"
          :title="t('frame.nav.available_open_updates', { version: latestVersion })"
          :aria-label="t('frame.nav.available_open_updates', { version: latestVersion })"
          data-testid="sidebar-app-version"
        >{{ navCollapsed ? latestVersion : t("frame.nav.version_available", { version: latestVersion }) }}</router-link>
        <router-link
          v-else-if="currentVersion"
          to="/whats-new"
          class="app-version app-version-link font-mono font-semibold rounded-md"
          :class="navCollapsed ? '-mx-1.5 text-xs text-center' : 'self-start px-2 text-xs'"
          :title="t('frame.nav.wlib_see_whats_new', { version: currentVersion })"
          :aria-label="t('frame.nav.wlib_see_whats_new', { version: currentVersion })"
          data-testid="sidebar-app-version"
        >{{ currentVersion }}</router-link>
      </div>
    </aside>

    <!-- Main Content Area -->
    <main ref="mainRef" class="flex-1 overflow-y-auto relative">
      <!-- Above every modal layer (z-50 to z-[200]) so a modal's backdrop never hides a toast. -->
      <transition-group
        ref="toastStack"
        :name="fadeTransitionName"
        tag="div"
        :style="toastStyle"
        data-testid="toast-stack"
        class="allow-text-selection fixed bottom-5 right-5 z-[300] flex w-full max-w-sm flex-col gap-2"
      >
        <div
          v-for="toast in toasts"
          :key="toast.id"
          :role="toast.type === 'error' ? 'alert' : 'status'"
          class="toast flex shrink-0 items-start gap-3 rounded-xl px-4 py-3 shadow-2xl"
          :class="`toast--${toast.type}`"
          @mouseenter="setToastHeld(toast.id, true)"
          @mouseleave="releaseToastPointer(toast.id, $event)"
          @focusin="setToastHeld(toast.id, true)"
          @focusout="setToastHeld(toast.id, ($event.currentTarget as HTMLElement).matches(':hover') || ($event.currentTarget as HTMLElement).contains(($event as FocusEvent).relatedTarget as Node | null))"
        >
          <div class="min-w-0 flex-1">
            <p v-if="toast.title" class="text-sm font-semibold">{{ toast.title }}</p>
            <p class="copyable-feedback max-h-60 overflow-y-auto pr-1 text-xs leading-5" :class="toast.title ? 'mt-1' : ''">
              {{ toast.message }}
            </p>
            <div v-if="toast.undo || toast.action" class="mt-2 flex flex-wrap gap-2">
              <button v-if="toast.undo" :data-undo-id="toast.id" class="toast-action px-3 py-1.5 rounded-lg text-xs font-bold" @click="runUndo(toast.id)">{{ toast.undoLabel || t("common.button.undo") }}</button>
              <button
                v-if="toast.action"
                @click="dismissToast(toast.id); toast.action.run()"
                class="toast-action px-3 py-1.5 rounded-lg text-xs font-bold"
              >
                {{ toast.action.label }}
              </button>
            </div>
          </div>
          <button
            @click="dismissOfferToast(toast.id)"
            class="theme-toggle -mr-1 rounded-md p-1 shrink-0"
            :title="t('frame.notice.dismiss')"
            :aria-label="t('frame.notice.dismiss_notification')"
          >
            <IconX class="w-4 h-4" />
          </button>
        </div>
      </transition-group>

      <!-- display: contents keeps the views laid out as direct children of <main>; only inert is added. -->
      <div class="contents" :inert="onboarding.open.value">
        <router-view v-slot="{ Component }">
          <transition
            :name="fadeTransitionName"
            mode="out-in"
            @before-enter="mainRef?.scrollTo(0, 0)"
          >
            <component :is="Component" />
          </transition>
        </router-view>
      </div>

      <UpdateDownloadModal />
      <OnboardingOverlay />
      <ConfirmDialog />
      <AddGamePartDialog />
      <InstallArchiveModal
        ref="installModal"
        v-model="showInstallModal"
        :game="installGame"
        @installed="onArchiveInstalled"
        :preselected-archive="installArchivePath"
        :archive-password="installArchivePassword"
        :another-version="installAnotherVersion"
        :download-version="installVersion"
        :download-part="installPart"
        :download-part-current="installPartCurrent"
        :seed="installSeed"
      />
    </main>

  </div>
</template>

<style scoped>
/* The smallest text in the app, only for counts. */
.nav-count { font-size: 0.6875rem; line-height: 1rem; }
.fade-enter-active,
.fade-leave-active {
  transition: opacity 0.15s ease;
}
.fade-enter-from,
.fade-leave-to {
  opacity: 0;
}

.toast {
  background: var(--toast-bg, color-mix(in srgb, var(--bg-surface) 88%, var(--brand) 12%));
  border: var(--popup-border-width, 1px) solid var(--toast-border, var(--brand-deep));
  color: var(--text-primary);
}
.toast--success {
  background: var(--toast-bg, color-mix(in srgb, var(--bg-surface) 85%, var(--success-text) 15%));
  border-color: var(--toast-success-border, var(--success-border));
}
.toast--error {
  background: var(--toast-bg, color-mix(in srgb, var(--bg-surface) 85%, var(--danger-text) 15%));
  border-color: var(--toast-error-border, var(--danger-border));
  color: var(--danger-text);
}

.toast-action {
  background: var(--brand);
  color: var(--on-brand);
  box-shadow: var(--shadow-brand);
}
.toast-action:hover {
  filter: brightness(1.1);
}

.app-shell {
  background: var(--bg-base);
  color: var(--text-primary);
}

/* The gap between the two page groups. It grows from nothing up to 1.5rem with the free height, so in a short window
   it is gone before any entry is cut off. The negative margin takes back the row gap that the spacer adds. */
.sidebar-nav {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 0.25rem;
}
.sidebar-nav--wide { padding-inline: var(--nav-margin); }
/* The line height is fixed: ten entries just fit a 1280 x 800 screen in TV mode. */
.sidebar-nav > .nav-entry { flex-shrink: 0; font-size: var(--nav-text-size); line-height: 1.25rem; font-weight: var(--nav-weight); }
.sidebar-nav > .nav-active { font-weight: var(--nav-active-weight); }
.sidebar-nav--wide > .nav-entry { padding-inline-start: var(--nav-indent); }
.nav-group-gap {
  flex: 1000 1 0;
  max-height: 1.5rem;
  margin-top: -0.25rem;
}

/* The row at the bottom. Its first icon stands under the icons of the entries. */
.footer-block--wide { padding-inline: var(--nav-footer-margin); }
.nav-link {
  color: var(--text-secondary);
  transition: background-color 0.15s ease, color 0.15s ease;
  --nav-icon-accent: var(--brand-mark);
  --nav-icon-ground: var(--bg-surface);
}
.nav-link:hover {
  background: var(--nav-hover-bg);
  color: var(--text-primary);
  --nav-icon-ground: var(--nav-hover-bg);
}
/* A little smaller than in the menu; the margin keeps the button as large as with the line icon. */
.footer-icon :deep(.nav-icon) { width: 1.25rem; height: 1.25rem; margin: -0.0625rem; }

.app-version { color: var(--text-secondary); word-break: break-all; }
.app-version-link { transition: color 0.15s ease; }
.app-version-link:hover { color: var(--text-primary); text-decoration: underline; }
.app-version-link:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.app-version-update {
  background: var(--brand-glow-strong);
  color: var(--brand);
  border: 1px solid var(--brand-deep);
  word-break: break-all;
}
.app-version-update:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.theme-toggle {
  color: var(--text-muted);
  transition: background-color 0.15s ease, color 0.15s ease;
}
.theme-toggle:hover {
  color: var(--brand);
  background: var(--bg-raised);
}
</style>
