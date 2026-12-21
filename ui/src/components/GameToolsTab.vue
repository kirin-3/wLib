<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { confirmAction } from "../utils/confirm";
import { computed, onBeforeUnmount, ref, useId, watch } from "vue";
import { useEventListener } from "../composables/useEventListener";
import { IconLoader2 } from "@tabler/icons-vue";
import {
  api,
  type BepInExBuild,
  type DecensorPackId,
  type GameToolEngine,
  type GameToolStatus,
  type GameToolsResponse,
  type RenpyExtractMode,
  type RpgmSaveSlot,
  type UnityDecensorState,
} from "../services/api";
import {
  consoleHint,
  formatToolBytes,
  formatToolProgress,
  getDecryptState,
  getExtractState,
  getResumableToolAction,
  getRgssExtractState,
  getRgssUseExtractedState,
  getUrmToggleState,
  getUseDecryptedState,
  keySourceLabel,
  shouldSyncDeveloperOption,
  toolProgressPercent,
} from "../utils/gameTools";
import { unityActions, unityBackendLabel, unityWarnings, switchWarning } from "../utils/unityTools";
import {
  decensorButtons,
  decensorProgress,
  isDecensorAction,
  logText,
  optionLabel,
  packRowState,
  reasonLines,
  scanNotes,
  scanSummary,
  takeAutoScan,
  type DecensorAction,
} from "../utils/unityDecensor";
import { formatLabel } from "../utils/rpgmSaveEditor";
import { notify, notifyError } from "../utils/toast";
import RpgmSaveEditor from "./modals/RpgmSaveEditor.vue";
import RpgmPluginsCard from "./RpgmPluginsCard.vue";
import { startPoller, type Poller } from "../utils/polling";

const props = defineProps<{
  gameId: number;
  engine: GameToolEngine;
  // True while the Tools tab is showing; the tab loads on first show.
  active: boolean;
}>();

type BusyAction = "" | "console" | "extract" | "decrypt" | "switch" | "urm" | "bepinex_install" | "bepinex_uninstall" | "bepinex_restore" | "plugins" | DecensorAction;

const POLL_MS = 500;

const tools = ref<GameToolsResponse | null>(null);
const loading = ref(false);
const loadError = ref("");
const busy = ref<BusyAction>("");
const urmError = ref("");
const lastResult = ref("");
const developerOption = ref(false);
const extractMode = ref<RenpyExtractMode>("folder");
const outputFolder = ref("");
const progress = ref<GameToolStatus | null>(null);
const cancelling = ref(false);
const builds = ref<BepInExBuild[]>([]);
const buildId = ref("");
const major = ref(5);
const versionsLoaded = ref(false);
const versionLoading = ref(false);
const versionWarnings = ref<string[]>([]);
const removeUserData = ref(false);
const saveSlots = ref<RpgmSaveSlot[]>([]);
const saveSlotsLoaded = ref(false);
const saveSlotsError = ref("");
const editorFile = ref("");
const editorOpen = ref(false);
let saveSlotsToken = 0;
const decensor = ref<UnityDecensorState | null>(null);
const decensorLoading = ref(false);
// Failed decensor actions show in the card, next to the buttons.
const decensorError = ref("");
const decensorNotice = ref("");
// Set when "Didn't work" answered that no option is left.
const decensorNoneLeft = ref(false);
let decensorRequest = 0;

// True when polling belongs to a run that was already going before the tab loaded.
const resumedRun = ref(false);

let loadedFor: number | null = null;
let requestId = 0;
let poller: Poller | null = null;

const stopPolling = () => {
  poller?.stop();
  poller = null;
};

const startPolling = (gameId: number, watchCompletion = false) => {
  stopPolling();
  progress.value = null;
  cancelling.value = false;
  resumedRun.value = watchCompletion;
  // Reads status only: slows while the window is inactive (utils/polling.ts).
  poller = startPoller(async () => {
    try {
      const status = await api.getGameToolStatus(gameId);
      if (props.gameId !== gameId || poller === null) return;
      if (status.running) {
        progress.value = status;
        return;
      }
      if (!resumedRun.value) return;
      // A run started before this tab was shown ended: unlock the tab and reload.
      resumedRun.value = false;
      stopPolling();
      progress.value = null;
      busy.value = "";
      lastResult.value = "The tool run finished.";
      await load(gameId, true);
      if (decensor.value) await loadDecensor(gameId);
    } catch {
      // the run's own response reports failures
    }
  }, () => POLL_MS);
};

onBeforeUnmount(() => {
  // Drop in-flight loads too, so a late status response cannot start polling
  // for a tab that is already gone.
  requestId++;
  stopPolling();
});

const load = async (gameId: number, keepVisible = false) => {
  const request = ++requestId;
  loading.value = true;
  loadError.value = "";
  const previousConsole = tools.value?.renpy?.console;
  if (!keepVisible) tools.value = null;
  try {
    const result = await api.getGameTools(gameId);
    if (request !== requestId || props.gameId !== gameId) return;
    if (result.success === false) {
      tools.value = null;
      loadError.value = result.error || "Could not load the tools";
      return;
    }
    tools.value = result;
    const nextConsole = result.renpy?.console;
    if (shouldSyncDeveloperOption(previousConsole, nextConsole)) {
      developerOption.value = nextConsole === "developer";
    }
    // Re-attach a long run that started before this tab was (re)opened, so its
    // progress and Cancel are still reachable and no action is offered twice.
    try {
      const status = await api.getGameToolStatus(gameId);
      if (request !== requestId || props.gameId !== gameId || busy.value) return;
      const action = getResumableToolAction(status);
      if (action) {
        busy.value = action;
        startPolling(gameId, true);
        progress.value = status;
      }
    } catch {
      // The status is optional; the tab still works without it.
    }
  } catch (error) {
    if (request !== requestId || props.gameId !== gameId) return;
    tools.value = null;
    loadError.value = String(error);
  } finally {
    if (request === requestId) loading.value = false;
  }
};

watch(
  () => [props.gameId, props.active] as const,
  ([gameId, active]) => {
    if (loadedFor !== gameId) {
      // A different game: drop the old payload, any in-flight response and any polling.
      requestId++;
      stopPolling();
      resumedRun.value = false;
      tools.value = null;
      loadError.value = "";
      loading.value = false;
      busy.value = "";
      urmError.value = "";
      lastResult.value = "";
      progress.value = null;
      extractMode.value = "folder";
      outputFolder.value = "";
      developerOption.value = false;
      builds.value = [];
      buildId.value = "";
      major.value = 5;
      versionsLoaded.value = false;
      versionLoading.value = false;
      versionWarnings.value = [];
      removeUserData.value = false;
      saveSlots.value = [];
      saveSlotsLoaded.value = false;
      saveSlotsError.value = "";
      editorOpen.value = false;
      editorFile.value = "";
      decensorRequest++;
      decensor.value = null;
      decensorLoading.value = false;
      decensorError.value = "";
      decensorNotice.value = "";
      decensorNoneLeft.value = false;
      loadedFor = null;
    }
    if (active && loadedFor !== gameId) {
      loadedFor = gameId;
      void load(gameId);
    }
  },
  { immediate: true },
);

const isBusy = computed(() => busy.value !== "");
// The Plugins card shares this lock: its writes lock the other tools, and
// their runs lock its switches.
const pluginsLocked = computed(() => isBusy.value && busy.value !== "plugins");
const setPluginsBusy = (pluginsBusy: boolean) => {
  if (pluginsBusy) busy.value = "plugins";
  else if (busy.value === "plugins") busy.value = "";
};
const renpy = computed(() => tools.value?.renpy ?? null);
const rpgm = computed(() => tools.value?.rpgm ?? null);
const rgss = computed(() => tools.value?.rgss ?? null);

const loadSaveSlots = async (): Promise<void> => {
  const token = ++saveSlotsToken;
  saveSlotsError.value = "";
  try {
    const result = await api.listRpgmSaves(props.gameId);
    if (token !== saveSlotsToken) return;
    if (result.success === false || !("slots" in result)) {
      saveSlotsError.value = ("error" in result && result.error) || "Could not list the save files";
      saveSlots.value = [];
    } else {
      saveSlots.value = result.slots;
    }
  } catch (error) {
    if (token === saveSlotsToken) saveSlotsError.value = error instanceof Error ? error.message : "Could not list the save files";
  } finally {
    if (token === saveSlotsToken) saveSlotsLoaded.value = true;
  }
};

const hasSaveEditor = computed(() => Boolean(tools.value && ((props.engine === "rpgm" && rpgm.value) || (props.engine === "rgss" && rgss.value))));

watch(
  () => [props.gameId, props.active, hasSaveEditor.value] as const,
  ([, active, supported]) => {
    if (active && supported) void loadSaveSlots();
  },
  { immediate: true },
);

const openEditor = (file: string): void => {
  editorFile.value = file;
  editorOpen.value = true;
};

const formatSlotTime = (iso: string): string => {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
};
const unity = computed(() => tools.value?.unity ?? null);
const selectedBuild = computed(() => builds.value.find((build) => build.id === buildId.value) ?? null);
const filteredBuilds = computed(() => builds.value.filter((build) => build.major === major.value));
const unityState = computed(() => unity.value ? unityActions(unity.value, selectedBuild.value, isBusy.value) : null);
const unityBlockedReasonId = useId();
const unityBlockedReasons = computed(() => [unityState.value?.uninstall.message ?? "", unityState.value?.restore.message ?? ""].filter(Boolean));
const unityBlockedId = (message: string | undefined) => (message && !isBusy.value ? unityBlockedReasonId : undefined);
const pickBuild = () => {
  const options = filteredBuilds.value;
  const preferred = options.find((b) => b.channel === (major.value === 5 ? "stable" : "be")) ?? options[0];
  buildId.value = preferred?.id ?? "";
};
watch(major, pickBuild);
const loadVersions = async () => {
  const id = props.gameId;
  versionLoading.value = true;
  try {
    const result = await api.listBepinexVersions(id);
    if (props.gameId !== id) return;
    if (result.success === false) { notifyError(result.error || "Could not load versions"); return; }
    builds.value = result.builds ?? [];
    versionWarnings.value = result.warnings ?? [];
    major.value = result.recommended?.major ?? (unity.value?.build.backend === "il2cpp" ? 6 : 5);
    buildId.value = result.recommended?.id ?? "";
    if (!buildId.value) pickBuild();
    versionsLoaded.value = true;
  } catch (error) { notifyError(String(error)); }
  finally { if (props.gameId === id) versionLoading.value = false; }
};
// Load the version list once a Windows Unity game with a known build is shown,
// so the best-fitting build is preselected without an extra click.
watch(unity, (state) => {
  if (!state || versionsLoaded.value || versionLoading.value) return;
  if (state.platform === "windows" && state.build.backend && state.build.arch) void loadVersions();
});
const installBepinex = async () => {
  if (!unity.value || !selectedBuild.value) return;
  const warning = switchWarning(unity.value, selectedBuild.value);
  if (warning && !(await confirmAction({ title: "Install BepInEx", message: warning, confirmLabel: "Install" }))) return;
  const result = await run("bepinex_install", (id) => api.installBepinex(id, buildId.value));
  if (result) { if (result.warning) lastResult.value = result.warning; await load(props.gameId, true); }
};
const uninstallBepinex = async () => {
  const result = await run("bepinex_uninstall", (id) => api.uninstallBepinex(id, removeUserData.value));
  if (result) await load(props.gameId, true);
};
const restoreBepinex = async () => {
  const result = await run("bepinex_restore", (id) => api.restoreBepinex(id));
  if (result) await load(props.gameId, true);
};

const loadDecensor = async (gameId: number): Promise<UnityDecensorState | null> => {
  const request = ++decensorRequest;
  decensorLoading.value = true;
  try {
    const result = await api.getUnityDecensorState(gameId);
    if (request !== decensorRequest || props.gameId !== gameId) return null;
    if (result.success === false) {
      decensorError.value = result.error || "Could not load the decensor state";
      return null;
    }
    decensor.value = result;
    return result;
  } catch (error) {
    if (request === decensorRequest && props.gameId === gameId) decensorError.value = String(error);
    return null;
  } finally {
    if (request === decensorRequest) decensorLoading.value = false;
  }
};

// Runs one decensor action. It locks the whole tab like the other tools, but
// shows its progress and errors in the Decensor card.
const runDecensor = async <T extends { success?: boolean; error?: string; error_code?: string; message?: string }>(
  action: DecensorAction,
  call: (gameId: number) => Promise<T>,
): Promise<T | null> => {
  if (busy.value) return null;
  const gameId = props.gameId;
  resumedRun.value = false;
  busy.value = action;
  decensorError.value = "";
  decensorNotice.value = "";
  decensorNoneLeft.value = false;
  if (action !== "decensor_remove") startPolling(gameId);
  let result: T | null = null;
  try {
    result = await call(gameId);
    if (props.gameId !== gameId) return null;
    if (result.success === false) decensorError.value = result.error || "The decensor action failed";
    else if (result.message) decensorNotice.value = result.message;
  } catch (error) {
    if (props.gameId === gameId) decensorError.value = String(error);
  } finally {
    if (props.gameId === gameId) {
      stopPolling();
      progress.value = null;
      cancelling.value = false;
      busy.value = "";
    }
  }
  if (props.gameId !== gameId) return null;
  await loadDecensor(gameId);
  return result;
};

const scanDecensor = async () => {
  const result = await runDecensor("decensor_scan", (id) => api.scanUnityDecensor(id));
  if (result?.success !== false && result?.cancelled) decensorNotice.value = "The scan was cancelled.";
};

const installDecensor = async (pack: DecensorPackId) => {
  const result = await runDecensor("decensor_install", (id) => api.installUnityDecensor(id, pack));
  // BepInEx may have been installed first.
  if (result?.success) await load(props.gameId, true);
};

const nextDecensorOption = async () => {
  const result = await runDecensor("decensor_next", (id) => api.nextUnityDecensorOption(id));
  if (result?.error_code === "decensor_exhausted") {
    decensorError.value = "";
    decensorNoneLeft.value = true;
  }
  else if (result?.success) await load(props.gameId, true);
};

const removeDecensor = async () => {
  const confirmed = await confirmAction({
    title: "Remove decensor",
    message: "Remove the decensor files that wLib installed? BepInEx, other plugins and their settings stay.",
    confirmLabel: "Remove",
  });
  if (!confirmed) return;
  await runDecensor("decensor_remove", (id) => api.removeUnityDecensor(id));
};

const openPackPage = async (url: string) => {
  try {
    const result = await api.openInBrowser(url);
    if (result.success === false) notifyError(result.error || "Could not open link in your browser.");
  } catch (error) {
    notifyError(error instanceof Error ? error.message : "Could not open link in your browser.");
  }
};

const decensorRunning = computed(() => isDecensorAction(busy.value));
const decensorState = computed(() => decensorButtons(decensor.value, isBusy.value, decensorNoneLeft.value));
const decensorInstalled = computed(() => decensor.value?.installed ?? null);
const decensorLog = computed(() => (decensorInstalled.value ? logText(decensorInstalled.value) : null));
const decensorProgressText = computed(() =>
  decensorProgress(busy.value, progress.value?.done ?? 0, progress.value?.total ?? 0, progress.value?.current ?? ""),
);
const decensorPercent = computed(() =>
  busy.value === "decensor_scan" || (progress.value?.current ?? "").startsWith("Downloading") ? toolProgressPercent(progressInput.value) : 0,
);
const repoLabel = (url: string): string => url.replace(/^https:\/\/github\.com\//, "");

// The log summary changes after the game runs: read it again when the game
// exits and when the tab shows again.
useEventListener(window, "wlib-playtime-tick", (event: Event) => {
  const detail = (event as CustomEvent<{ gameId?: number; isFinal?: boolean }>).detail;
  if (detail?.isFinal && detail.gameId === props.gameId && decensor.value && !isBusy.value) void loadDecensor(props.gameId);
});
watch(
  () => props.active,
  (active, wasActive) => {
    if (active && !wasActive && decensor.value && loadedFor === props.gameId && !isBusy.value) void loadDecensor(props.gameId);
  },
);

// Load the card once a Windows Unity game is shown, and scan on its own the
// first time in this app session.
watch(unity, async (state) => {
  if (!state || state.platform !== "windows") return;
  const gameId = props.gameId;
  const result = await loadDecensor(gameId);
  if (!result?.supported || result.scan || busy.value || props.gameId !== gameId) return;
  if (takeAutoScan(gameId)) await scanDecensor();
});
const consoleOn = computed(() => (renpy.value?.console ?? "off") !== "off");
const longRun = computed(() => busy.value === "extract" || busy.value === "decrypt" || busy.value === "bepinex_install");

const extractState = computed(() =>
  getExtractState(renpy.value?.archives ?? [], extractMode.value, outputFolder.value, isBusy.value),
);
const decryptState = computed(() => (rpgm.value ? getDecryptState(rpgm.value, isBusy.value) : null));
const switchState = computed(() => (rpgm.value ? getUseDecryptedState(rpgm.value, isBusy.value) : null));
const rgssExtractState = computed(() =>
  rgss.value ? getRgssExtractState(rgss.value, extractMode.value, outputFolder.value, isBusy.value) : null,
);
const rgssSwitchState = computed(() =>
  rgss.value ? getRgssUseExtractedState(rgss.value, isBusy.value) : null,
);
const urmState = computed(() => (renpy.value ? getUrmToggleState(renpy.value.urm, isBusy.value) : null));

const progressInput = computed(() => ({
  running: true,
  done: progress.value?.done ?? 0,
  total: progress.value?.total ?? 0,
  current: progress.value?.current ?? "",
}));

// Runs one tool call; the tab stays locked until it returns, and a response for a game
// that is no longer shown is dropped.
const run = async <T extends { success?: boolean; error?: string; message?: string }>(
  action: BusyAction,
  call: (gameId: number) => Promise<T>,
): Promise<T | null> => {
  if (busy.value) return null;
  const gameId = props.gameId;
  resumedRun.value = false;
  busy.value = action;
  lastResult.value = "";
  if (action === "extract" || action === "decrypt" || action === "bepinex_install") startPolling(gameId);
  try {
    const result = await call(gameId);
    if (props.gameId !== gameId) return null;
    if (result.success === false) {
      notifyError(result.error || "The tool failed");
      return null;
    }
    if (result.message) {
      lastResult.value = result.message;
      notify(result.message, "success");
    }
    return result;
  } catch (error) {
    if (props.gameId === gameId) notifyError(String(error));
    return null;
  } finally {
    if (props.gameId === gameId) {
      stopPolling();
      progress.value = null;
      cancelling.value = false;
      busy.value = "";
    }
  }
};

const setConsole = async (enabled: boolean, developer: boolean): Promise<boolean> => {
  const result = await run("console", (id) => api.setRenpyConsole(id, enabled, developer));
  if (result) await load(props.gameId, true);
  return result !== null;
};

const toggleConsole = () => void setConsole(!consoleOn.value, developerOption.value);

const toggleDeveloper = async () => {
  const gameId = props.gameId;
  const next = !developerOption.value;
  developerOption.value = next;
  // Rewrites the script only when the console is already on; a failed rewrite
  // leaves the file as it was, so the checkbox goes back too.
  if (consoleOn.value && !(await setConsole(true, next)) && props.gameId === gameId) {
    developerOption.value = !next;
  }
};

const chooseOutput = async () => {
  if (isBusy.value) return;
  try {
    const picked = await api.browseDirectory(outputFolder.value);
    if (picked) outputFolder.value = picked;
  } catch (error) {
    notifyError("Error browsing folder: " + String(error));
  }
};

const extract = async () => {
  const mode = extractMode.value;
  const output = outputFolder.value;
  const result = await run("extract", (id) =>
    api.extractRenpyArchives(id, mode === "folder" ? { mode, output } : { mode }),
  );
  if (result) await load(props.gameId, true);
};

const decrypt = async () => {
  const result = await run("decrypt", (id) => api.decryptRpgmAssets(id));
  if (result) await load(props.gameId, true);
};

const toggleUseDecrypted = async () => {
  const enabled = !(rpgm.value?.use_decrypted ?? false);
  const result = await run("switch", (id) => api.setRpgmUseDecrypted(id, enabled));
  if (result) await load(props.gameId, true);
};

const extractRgss = async () => {
  const mode = extractMode.value;
  const output = outputFolder.value;
  const result = await run("extract", (id) =>
    api.extractRgssArchives(id, mode === "folder" ? { mode, output } : { mode }),
  );
  if (result) await load(props.gameId, true);
};

const toggleUseExtracted = async () => {
  const enabled = !(rgss.value?.use_extracted ?? false);
  const result = await run("switch", (id) => api.setRgssUseExtracted(id, enabled));
  if (result) await load(props.gameId, true);
};

const cancel = async () => {
  if (cancelling.value) return;
  cancelling.value = true;
  try {
    await api.cancelGameTool(props.gameId);
  } catch (error) {
    notifyError(String(error));
  }
};

const toggleUrm = async () => {
  const urm = renpy.value?.urm;
  if (!urm || isBusy.value) return;
  const gameId = props.gameId;
  busy.value = "urm";
  urmError.value = "";
  try {
    const result = await api.setUrmInstalled(gameId, !urm.installed);
    if (props.gameId !== gameId) return;
    if (result.success === false) urmError.value = result.error || "Could not update URM";
    else if (tools.value?.renpy) tools.value = { ...tools.value, renpy: { ...tools.value.renpy, urm: result } };
  } catch (error) {
    if (props.gameId === gameId) urmError.value = String(error);
  } finally {
    if (props.gameId === gameId) busy.value = "";
  }
};

// v-model re-syncs the checkbox from the state on re-render, so a failed toggle snaps back.
const urmInstalled = computed({
  get: () => !!renpy.value?.urm.installed,
  set: () => void toggleUrm(),
});
const consoleChecked = computed({
  get: () => consoleOn.value,
  set: () => toggleConsole(),
});
const useDecryptedChecked = computed({
  get: () => !!rpgm.value?.use_decrypted,
  set: () => void toggleUseDecrypted(),
});
const useExtractedChecked = computed({
  get: () => !!rgss.value?.use_extracted,
  set: () => void toggleUseExtracted(),
});
</script>

<template>
  <div class="tools-tab space-y-4" :aria-busy="isBusy || loading">
    <!-- The save editor sits first, right under the Saves section of the same tab. -->
    <template v-if="hasSaveEditor">
      <section class="tools-card space-y-3" aria-labelledby="tools-saveeditor-title">
        <span id="tools-saveeditor-title" class="text-sm font-medium block" style="color: var(--text-primary)">Save editor</span>
        <p v-if="saveSlotsError" role="alert" class="text-xs" style="color: var(--danger-text)">{{ saveSlotsError }}</p>
        <p v-else-if="saveSlotsLoaded && saveSlots.length === 0" class="text-xs" style="color: var(--text-muted)">No save files were found. Save in the game first.</p>
        <ul v-else class="space-y-1">
          <li v-for="slot in saveSlots" :key="slot.file" class="flex items-center gap-3">
            <div class="flex-1 min-w-0">
              <p class="text-sm" style="color: var(--text-primary)">
                Slot {{ slot.slot }}<span v-if="slot.format" class="text-xs" style="color: var(--text-muted)"> · {{ formatLabel(slot.format) }}</span><span v-if="slot.title" class="text-xs" style="color: var(--text-muted)"> · {{ slot.title }}</span>
              </p>
              <p class="text-xs" style="color: var(--text-muted)">
                {{ formatSlotTime(slot.modified) }}<span v-if="slot.playtime"> · {{ slot.playtime }}</span>
              </p>
            </div>
            <button type="button" class="tools-btn ui-action-btn" :disabled="isBusy" @click="openEditor(slot.file)">Open</button>
          </li>
        </ul>
        <p class="text-xs" style="color: var(--text-muted)">
          Edit gold, items, actors, switches and variables. Saving needs the game closed, and the saves are backed up first.
        </p>
      </section>
      <RpgmSaveEditor v-model="editorOpen" :game-id="gameId" :file="editorFile" @saved="loadSaveSlots" />
    </template>

    <h3 class="detail-group-heading tools-group-heading">Game tools</h3>
    <div v-if="longRun" class="tools-card space-y-2" role="status">
      <div class="flex items-center justify-between gap-3">
        <p class="text-xs flex items-center gap-2 min-w-0" style="color: var(--text-secondary)">
          <IconLoader2 class="ui-action-icon animate-spin shrink-0" />
          <span class="truncate">{{ formatToolProgress(progressInput) }}</span>
        </p>
        <button type="button" class="tools-btn" :disabled="cancelling" @click="cancel">
          {{ cancelling ? "Cancelling…" : "Cancel" }}
        </button>
      </div>
      <div
        class="tools-bar"
        role="progressbar"
        aria-label="Tool progress"
        aria-valuemin="0"
        aria-valuemax="100"
        :aria-valuenow="toolProgressPercent(progressInput)"
      >
        <div class="tools-bar-fill" :style="{ width: toolProgressPercent(progressInput) + '%' }"></div>
      </div>
    </div>
    <p v-if="loading && !tools" class="text-xs flex items-center gap-2" style="color: var(--text-secondary)" role="status">
      <IconLoader2 class="ui-action-icon animate-spin" />
      Looking at the game files…
    </p>
    <p v-else-if="loadError" role="alert" class="text-xs" style="color: var(--danger-text)">{{ loadError }}</p>

    <template v-else-if="tools && engine === 'renpy' && renpy">
      <section class="tools-card space-y-2" aria-labelledby="tools-console-title">
        <div class="flex items-center justify-between gap-3">
          <span id="tools-console-title" class="text-sm font-medium" style="color: var(--text-primary)">Developer console</span>
          <label class="relative inline-flex items-center" :class="isBusy ? 'cursor-not-allowed' : 'cursor-pointer'">
            <input
              v-model="consoleChecked"
              type="checkbox"
              class="sr-only peer"
              aria-label="Developer console"
              :disabled="isBusy"
            />
            <div class="ui-toggle"></div>
          </label>
        </div>
        <label class="flex items-center gap-2 text-xs" style="color: var(--text-secondary)">
          <input type="checkbox" :checked="developerOption" :disabled="isBusy" @change="toggleDeveloper" />
          Also enable developer mode
        </label>
        <p class="text-xs" style="color: var(--text-muted)">
          <template v-if="consoleHint(renpy.console)">{{ consoleHint(renpy.console) }}</template>
          <template v-else>Adds one small script to the game's <code>game</code> folder. Developer mode changes how some games behave.</template>
        </p>
      </section>

      <section class="tools-card space-y-3" aria-labelledby="tools-archives-title">
        <span id="tools-archives-title" class="text-sm font-medium block" style="color: var(--text-primary)">Archives</span>
        <p v-if="!renpy.archives.length" class="text-xs" style="color: var(--text-muted)">There are no archives to extract.</p>
        <template v-else>
          <ul class="space-y-1">
            <li
              v-for="archive in renpy.archives"
              :key="archive.name"
              class="flex items-center gap-2 text-xs"
              style="color: var(--text-secondary)"
            >
              <span class="flex-1 min-w-0 truncate font-mono" :title="archive.name">{{ archive.name }}</span>
              <span style="color: var(--text-muted)">{{ archive.format || "Unsupported" }}</span>
              <span style="color: var(--text-muted)">{{ formatToolBytes(archive.size) }}</span>
            </li>
          </ul>

          <!-- Relative keeps the absolute sr-only legend inside the dialog's scroll body. -->
          <fieldset class="relative space-y-2" :disabled="isBusy">
            <legend class="sr-only">Where to extract</legend>
            <label class="flex items-center gap-2 text-xs" style="color: var(--text-secondary)">
              <input v-model="extractMode" type="radio" value="folder" name="extract-mode" />
              Extract to a folder (the game is not changed)
            </label>
            <div v-if="extractMode === 'folder'" class="flex items-center gap-2 pl-5">
              <button type="button" class="tools-btn" :disabled="isBusy" @click="chooseOutput">
                Choose output folder…
              </button>
              <span
                class="flex-1 min-w-0 truncate text-xs font-mono"
                style="color: var(--text-muted)"
                :title="outputFolder"
              >{{ outputFolder || "No folder chosen" }}</span>
            </div>
            <label class="flex items-center gap-2 text-xs" style="color: var(--text-secondary)">
              <input v-model="extractMode" type="radio" value="in_place" name="extract-mode" />
              Extract into the game folder
            </label>
            <p v-if="extractMode === 'in_place'" class="text-xs pl-5" style="color: var(--text-muted)">
              Script files are left out and existing files are kept. Edited assets then override the archive.
            </p>
          </fieldset>

          <div class="flex items-center gap-3">
            <button
              type="button"
              class="tools-btn ui-action-btn"
              :disabled="!extractState.enabled"
              @click="extract"
            >
              Extract
            </button>
            <p v-if="extractState.message && !isBusy" role="status" class="text-xs" style="color: var(--text-muted)">
              {{ extractState.message }}
            </p>
          </div>
        </template>
      </section>

      <section v-if="renpy.urm.renpy" class="tools-card space-y-2" aria-labelledby="tools-urm-title">
        <div class="flex items-center justify-between gap-3">
          <span id="tools-urm-title" class="text-sm font-medium" style="color: var(--text-primary)">Universal Ren'Py Mod (URM)</span>
          <label
            class="relative inline-flex items-center"
            :class="urmState?.enabled ? 'cursor-pointer' : 'cursor-not-allowed'"
          >
            <input
              v-model="urmInstalled"
              type="checkbox"
              class="sr-only peer"
              aria-label="Universal Ren'Py Mod (URM)"
              :disabled="!urmState?.enabled"
            />
            <div class="ui-toggle"></div>
          </label>
        </div>
        <p v-if="urmState?.message && !isBusy" class="text-xs" style="color: var(--text-muted)">
          {{ urmState.message }}
        </p>
        <p v-if="urmError" role="alert" class="text-xs" style="color: var(--danger-text)">{{ urmError }}</p>
      </section>
    </template>

    <template v-else-if="tools && engine === 'rpgm' && rpgm">
      <section class="tools-card space-y-3" aria-labelledby="tools-decrypt-title">
        <span id="tools-decrypt-title" class="text-sm font-medium block" style="color: var(--text-primary)">Decrypt assets</span>
        <p v-if="rpgm.encrypted === 0" class="text-xs" style="color: var(--text-muted)">This game's assets are not encrypted.</p>
        <template v-else>
          <p class="text-xs" style="color: var(--text-secondary)">
            {{ rpgm.encrypted }} encrypted files ({{ rpgm.images }} images, {{ rpgm.audio }} audio).
            {{ rpgm.missing === 0 ? "All have a decrypted copy." : `${rpgm.missing} still need a decrypted copy.` }}
          </p>
          <p class="text-xs" style="color: var(--text-muted)">
            {{ keySourceLabel(rpgm.key_source) }}. Decrypted copies are written next to the originals, which are kept.
          </p>
          <div class="flex items-center gap-3">
            <button
              type="button"
              class="tools-btn ui-action-btn"
              :disabled="!decryptState?.enabled"
              @click="decrypt"
            >
              Decrypt
            </button>
            <p v-if="decryptState?.message && !isBusy" role="status" class="text-xs" style="color: var(--text-muted)">
              {{ decryptState.message }}
            </p>
          </div>
        </template>
      </section>

      <section class="tools-card space-y-2" aria-labelledby="tools-switch-title">
        <div class="flex items-center justify-between gap-3">
          <span id="tools-switch-title" class="text-sm font-medium" style="color: var(--text-primary)">Use decrypted files in-game</span>
          <label class="relative inline-flex items-center" :class="switchState?.enabled ? 'cursor-pointer' : 'cursor-not-allowed'">
            <input
              v-model="useDecryptedChecked"
              type="checkbox"
              class="sr-only peer"
              aria-label="Use decrypted files in-game"
              :disabled="!switchState?.enabled"
            />
            <div class="ui-toggle"></div>
          </label>
        </div>
        <p class="text-xs" style="color: var(--text-muted)">
          Sets the game's encryption flags in <code>System.json</code> so it loads the decrypted copies.
          A backup, <code>System.json.wlib-backup</code>, is made the first time.
        </p>
        <p v-if="switchState?.message && !isBusy" role="status" class="text-xs" style="color: var(--text-muted)">
          {{ switchState.message }}
        </p>
      </section>
    </template>

    <template v-else-if="tools && engine === 'rgss' && rgss">
      <section class="tools-card space-y-3" aria-labelledby="tools-rgss-title">
        <span id="tools-rgss-title" class="text-sm font-medium block" style="color: var(--text-primary)">RPG Maker XP / VX / VX Ace</span>
        <p v-if="!rgss.archives.length" class="text-xs" style="color: var(--text-muted)">This game has no archive to extract.</p>
        <template v-else>
          <ul class="space-y-1">
            <li
              v-for="(archive, index) in rgss.archives"
              :key="`${archive.name}-${index}`"
              class="flex items-center gap-2 text-xs"
              style="color: var(--text-secondary)"
            >
              <span class="flex-1 min-w-0 truncate font-mono" :title="archive.name">{{ archive.name }}</span>
              <span :style="{ color: archive.supported ? 'var(--text-muted)' : 'var(--warning-text)' }">
                {{ archive.supported ? archive.format : "Unsupported" }}
              </span>
              <span style="color: var(--text-muted)">{{ formatToolBytes(archive.size) }}</span>
            </li>
          </ul>

          <!-- Relative keeps the absolute sr-only legend inside the dialog's scroll body. -->
          <fieldset class="relative space-y-2" :disabled="isBusy">
            <legend class="sr-only">Where to extract</legend>
            <label class="flex items-center gap-2 text-xs" style="color: var(--text-secondary)">
              <input v-model="extractMode" type="radio" value="folder" name="rgss-extract-mode" />
              Extract to a folder (the game is not changed)
            </label>
            <div v-if="extractMode === 'folder'" class="flex items-center gap-2 pl-5">
              <button type="button" class="tools-btn" :disabled="isBusy" @click="chooseOutput">
                Choose output folder…
              </button>
              <span
                class="flex-1 min-w-0 truncate text-xs font-mono"
                style="color: var(--text-muted)"
                :title="outputFolder"
              >{{ outputFolder || "No folder chosen" }}</span>
            </div>
            <label class="flex items-center gap-2 text-xs" style="color: var(--text-secondary)">
              <input v-model="extractMode" type="radio" value="in_place" name="rgss-extract-mode" />
              Extract into the game folder
            </label>
            <p v-if="extractMode === 'in_place'" class="text-xs pl-5" style="color: var(--text-muted)">
              Writes every file (including scripts and data) into the game folder without overwriting existing loose files. Archives are kept.
            </p>
          </fieldset>

          <div class="flex items-center gap-3">
            <button
              type="button"
              class="tools-btn ui-action-btn"
              :disabled="!rgssExtractState?.enabled"
              @click="extractRgss"
            >
              Extract
            </button>
            <p v-if="rgssExtractState?.message && !isBusy" role="status" class="text-xs" style="color: var(--text-muted)">
              {{ rgssExtractState.message }}
            </p>
          </div>
        </template>
      </section>

      <section v-if="rgss.archives.length" class="tools-card space-y-2" aria-labelledby="tools-rgss-switch-title">
        <div class="flex items-center justify-between gap-3">
          <span id="tools-rgss-switch-title" class="text-sm font-medium" style="color: var(--text-primary)">Use extracted files in-game</span>
          <label class="relative inline-flex items-center" :class="rgssSwitchState?.enabled ? 'cursor-pointer' : 'cursor-not-allowed'">
            <input
              v-model="useExtractedChecked"
              type="checkbox"
              class="sr-only peer"
              aria-label="Use extracted files in-game"
              :disabled="!rgssSwitchState?.enabled"
            />
            <div class="ui-toggle"></div>
          </label>
        </div>
        <p v-if="rgss.archives.some((archive) => archive.supported)" class="text-xs" style="color: var(--text-secondary)">
          {{ rgss.missing === 0 ? "All archived files have loose copies in the game folder." : `${rgss.missing} archived ${rgss.missing === 1 ? "file has" : "files have"} no loose copy yet.` }}
        </p>
        <p v-if="rgss.differs > 0" class="text-xs" style="color: var(--warning-text)">
          {{ rgss.differs }} loose {{ rgss.differs === 1 ? "file differs" : "files differ" }} from the archive. The game will load {{ rgss.differs === 1 ? "it" : "them" }} in place of the archive {{ rgss.differs === 1 ? "copy" : "copies" }} while the switch is on.
        </p>
        <p class="text-xs" style="color: var(--text-muted)">
          Renames each archive to <code>&lt;name&gt;.wlib-backup</code> so the game loads the loose files instead. Turning it off renames them back.
        </p>
        <p v-if="rgssSwitchState?.message && !isBusy" role="status" class="text-xs" style="color: var(--text-muted)">
          {{ rgssSwitchState.message }}
        </p>
      </section>
    </template>

    <template v-else-if="tools && engine === 'unity' && unity">
      <section class="tools-card space-y-3" aria-labelledby="tools-unity-title">
        <h3 id="tools-unity-title" class="text-sm font-medium" style="color: var(--text-primary)">BepInEx</h3>
        <p class="text-xs" style="color: var(--text-secondary)">Backend: {{ unityBackendLabel(unity.build.backend) }} · Architecture: {{ unity.build.arch || "Unknown" }} · Unity: {{ unity.build.version || "Unknown" }}</p>
        <p class="text-xs" style="color: var(--text-secondary)">{{ unity.installed ? `BepInEx ${unity.installed.version || "Unknown"} (${unity.installed.backend}) ${unity.installed.complete ? "installed" : "incomplete"}` : "BepInEx is not installed." }}</p>
        <p v-for="warning in unityWarnings(unity)" :key="warning" class="text-xs" style="color: var(--text-muted)">{{ warning }}</p>
        <p v-if="unity.platform === 'linux'" class="text-xs" style="color: var(--text-muted)">{{ unityState?.install.message }}</p>
        <template v-else>
          <button v-if="!versionsLoaded" type="button" class="tools-btn" :disabled="versionLoading || isBusy" @click="loadVersions">{{ versionLoading ? "Loading versions…" : "Load versions" }}</button>
          <template v-else>
            <div class="flex flex-wrap gap-3 items-center text-xs" style="color: var(--text-secondary)">
              <label v-if="unity.build.backend !== 'il2cpp'"><input v-model="major" type="radio" :value="5" :disabled="isBusy" /> BepInEx 5</label>
              <label><input v-model="major" type="radio" :value="6" :disabled="isBusy" /> BepInEx 6</label>
              <select v-model="buildId" class="tools-btn" :disabled="isBusy" aria-label="BepInEx version">
                <option v-for="build in filteredBuilds" :key="build.id" :value="build.id">{{ build.id }}{{ build.channel === 'be' ? ' (development build)' : '' }}</option>
              </select>
            </div>
            <button type="button" class="tools-btn" :disabled="!unityState?.install.enabled" @click="installBepinex">{{ unity.installed ? "Update / Reinstall" : "Install" }}</button>
          </template>
          <p v-if="unityState?.install.message && !isBusy" class="text-xs" style="color: var(--text-muted)">{{ unityState.install.message }}</p>
          <p v-for="warning in versionWarnings" :key="warning" class="text-xs" style="color: var(--text-muted)">{{ warning }}</p>
          <label class="flex items-center gap-2 text-xs" style="color: var(--text-secondary)"><input v-model="removeUserData" type="checkbox" :disabled="isBusy" /> Also remove plugins and config</label>
          <div class="flex gap-2">
            <button type="button" class="tools-btn" :disabled="!unityState?.uninstall.enabled" :aria-describedby="unityBlockedId(unityState?.uninstall.message)" @click="uninstallBepinex">Uninstall</button>
            <button type="button" class="tools-btn" :disabled="!unityState?.restore.enabled" :aria-describedby="unityBlockedId(unityState?.restore.message)" @click="restoreBepinex">Restore</button>
          </div>
          <!-- Why Uninstall or Restore cannot run, in words (a title is not read with a keyboard or controller). -->
          <p v-if="unityBlockedReasons.length && !isBusy" :id="unityBlockedReasonId" class="text-xs" style="color: var(--text-muted)" data-unity-blocked-reason>{{ unityBlockedReasons.join(" ") }}</p>
        </template>
      </section>

      <section v-if="unity.platform === 'windows'" class="tools-card space-y-3" aria-labelledby="tools-decensor-title" data-decensor-card>
        <h3 id="tools-decensor-title" class="text-sm font-medium" style="color: var(--text-primary)">Decensor (best effort)</h3>
        <p class="text-xs" style="color: var(--text-muted)">
          Removes a mosaic that the game makes with shaders, materials or objects while it runs. A mosaic drawn into the images cannot be removed. The game files are not changed.
        </p>

        <div v-if="decensorRunning" class="space-y-2" role="status" data-decensor-progress>
          <div class="flex items-center justify-between gap-3">
            <p class="text-xs flex items-center gap-2 min-w-0" style="color: var(--text-secondary)">
              <IconLoader2 class="ui-action-icon animate-spin shrink-0" />
              <span class="truncate">{{ decensorProgressText }}</span>
            </p>
            <button v-if="busy !== 'decensor_remove'" type="button" class="tools-btn" :disabled="cancelling" @click="cancel">
              {{ cancelling ? "Cancelling…" : "Cancel" }}
            </button>
          </div>
          <div class="tools-bar" role="progressbar" aria-label="Decensor progress" aria-valuemin="0" aria-valuemax="100" :aria-valuenow="decensorPercent">
            <div class="tools-bar-fill" :style="{ width: decensorPercent + '%' }"></div>
          </div>
        </div>
        <p v-else-if="decensorLoading && !decensor" class="text-xs flex items-center gap-2" style="color: var(--text-secondary)" role="status">
          <IconLoader2 class="ui-action-icon animate-spin" />
          Loading the decensor packs…
        </p>

        <template v-if="decensor?.supported">
          <div class="flex items-center gap-3 flex-wrap">
            <p class="text-xs flex-1 min-w-0" style="color: var(--text-secondary)" data-decensor-scan>
              {{ decensor.scan ? scanSummary(decensor.scan) : decensorRunning ? "" : "The game files are not scanned yet." }}
            </p>
            <button type="button" class="tools-btn" :disabled="!decensorState.scan" @click="scanDecensor">
              {{ decensor.scan ? "Scan again" : "Scan" }}
            </button>
          </div>
          <p v-for="note in scanNotes(decensor.scan, decensor.low_chance ?? false)" :key="note" class="text-xs" style="color: var(--warning-text)" data-decensor-note>{{ note }}</p>

          <ul class="space-y-2" aria-label="Decensor packs">
            <li
              v-for="pack in decensor.packs ?? []"
              :key="pack.id"
              class="decensor-pack space-y-1"
              :data-decensor-pack="pack.id"
            >
              <div class="flex items-center gap-2 flex-wrap">
                <span class="text-sm font-medium" style="color: var(--text-primary)">{{ pack.name }}</span>
                <span v-if="pack.version" class="text-xs" style="color: var(--text-muted)">v{{ pack.version }}</span>
                <span v-if="pack.most_likely" class="decensor-badge" data-decensor-badge>Most likely</span>
                <span v-if="packRowState(pack, decensorInstalled, isBusy).installed" class="decensor-badge decensor-badge-installed">Installed</span>
              </div>
              <p class="text-xs" style="color: var(--text-muted)">
                By {{ pack.author }}<template v-if="pack.license"> · {{ pack.license }}</template> ·
                <button type="button" class="decensor-link" :aria-label="`${pack.name} on GitHub. Opens in your browser.`" @click="openPackPage(pack.repo_url)">{{ repoLabel(pack.repo_url) }}</button>
              </p>
              <ul v-if="reasonLines(decensor, pack.id).length" class="decensor-reasons text-xs" style="color: var(--text-secondary)" aria-label="Why this pack">
                <li v-for="(line, index) in reasonLines(decensor, pack.id)" :key="index">
                  {{ line.name ? `${line.text} ` : line.text }}<code v-if="line.name">{{ line.name }}</code>
                </li>
              </ul>
              <button
                v-if="pack.available"
                type="button"
                class="tools-btn"
                :disabled="!packRowState(pack, decensorInstalled, isBusy).canInstall"
                :data-controller-primary="pack.most_likely && !decensorInstalled && !isBusy ? '' : undefined"
                @click="installDecensor(pack.id)"
              >
                {{ packRowState(pack, decensorInstalled, isBusy).installLabel }}
              </button>
              <p v-else class="text-xs" style="color: var(--warning-text)" data-decensor-unavailable>{{ packRowState(pack, decensorInstalled, isBusy).unavailable }}</p>
            </li>
          </ul>

          <div v-if="decensorInstalled" class="space-y-2" data-decensor-installed>
            <p class="text-xs" style="color: var(--text-secondary)">
              {{ decensorInstalled.name }} is installed. {{ optionLabel(decensorInstalled) }}.
            </p>
            <p v-if="!decensorInstalled.target_matches" class="text-xs" style="color: var(--warning-text)">
              The pack was installed for another BepInEx build. Install it again.
            </p>
            <p
              v-for="line in decensorLog?.lines ?? []"
              :key="line"
              class="text-xs"
              :style="{ color: decensorLog?.tone === 'warning' ? 'var(--warning-text)' : decensorLog?.tone === 'success' ? 'var(--success-text)' : 'var(--text-muted)' }"
              data-decensor-log
            >{{ line }}</p>
            <p v-if="decensorNoneLeft" class="text-xs" style="color: var(--warning-text)" data-decensor-exhausted>
              No options are left. Every option of both packs was tried. You can remove the decensor.
            </p>
            <p v-else-if="decensorInstalled.exhausted" class="text-xs" style="color: var(--text-muted)" data-decensor-last>
              This is the last option of both packs.
            </p>
            <div class="flex gap-2 flex-wrap">
              <button
                v-if="!decensorNoneLeft"
                type="button"
                class="tools-btn"
                :disabled="!decensorState.next"
                :data-controller-primary="decensorState.next ? '' : undefined"
                @click="nextDecensorOption"
              >
                Didn't work
              </button>
              <button type="button" class="tools-btn" :disabled="!decensorState.remove" @click="removeDecensor">Remove decensor</button>
            </div>
          </div>
        </template>
        <p v-if="decensorNotice && !decensorRunning" role="status" class="text-xs" style="color: var(--text-secondary)">{{ decensorNotice }}</p>
        <p v-if="decensorError" role="alert" class="text-xs" style="color: var(--danger-text)" data-decensor-error>{{ decensorError }}</p>
      </section>
    </template>

    <p v-else-if="tools" class="text-xs" style="color: var(--text-muted)">No tools are available for this game.</p>

    <RpgmPluginsCard
      v-if="engine === 'rpgm'"
      :game-id="gameId"
      :active="active"
      :locked="pluginsLocked"
      @busy="setPluginsBusy"
    />


    <p v-if="lastResult && !longRun" role="status" class="text-xs" style="color: var(--text-secondary)">{{ lastResult }}</p>
  </div>
</template>

<style scoped>
/* Splits the engine tools from the saves above them in the same tab. */
.tools-group-heading {
  border-top: 1px solid var(--border);
  padding-top: 1.25rem;
}

.tools-card {
  background: var(--bg-raised);
  border: 1px solid var(--border);
  border-radius: 0.5rem;
  padding: 1rem;
}

/* 36px targets (44px on coarse pointers and in TV mode, from --detail-target). */
.tools-btn {
  min-height: var(--detail-target, 2.25rem);
  background: var(--bg-overlay);
  border: 1px solid var(--border-hover);
  color: var(--text-primary);
  padding: 0.5rem 0.75rem;
  border-radius: 0.5rem;
  font-size: 0.75rem;
  font-weight: 500;
  transition: all 0.15s ease;
}

.tools-btn:hover:not(:disabled) {
  background: var(--border-hover);
}

.tools-btn:disabled {
  cursor: not-allowed;
}

/* A radio or checkbox row: the whole label is the target. */
label:has(> input[type="radio"]),
label:has(> input[type="checkbox"]:not(.sr-only)) {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  min-height: var(--detail-target, 2.25rem);
  cursor: pointer;
}
/* A disabled choice: muted label text, never faded (DESIGN.md). */
label:has(> input[type="radio"]:disabled),
label:has(> input[type="checkbox"]:not(.sr-only):disabled) {
  /* Wins over a label's own inline text color. */
  color: var(--text-muted) !important;
  cursor: not-allowed;
}
/* A disabled version list: no fill, dashed edge, muted text, like a disabled field. */
select.tools-btn:disabled {
  background: transparent;
  border-style: dashed;
  color: var(--text-muted);
}
label:has(> input[type="radio"]) > input,
label:has(> input[type="checkbox"]:not(.sr-only)) > input {
  width: 1rem;
  height: 1rem;
  flex-shrink: 0;
  accent-color: var(--brand);
}

.tools-bar {
  height: 0.375rem;
  border-radius: 9999px;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  overflow: hidden;
}

.tools-bar-fill {
  height: 100%;
  background: var(--brand);
  transition: width 0.2s ease;
}

.decensor-pack {
  border-top: 1px solid var(--border);
  padding-top: 0.75rem;
}

.decensor-badge {
  font-size: 0.6875rem;
  font-weight: 600;
  padding: 0.0625rem 0.5rem;
  border-radius: 9999px;
  background: var(--brand);
  color: var(--on-brand);
}

.decensor-badge-installed {
  background: var(--bg-overlay);
  color: var(--text-secondary);
  border: 1px solid var(--border-hover);
}

.decensor-link {
  color: var(--brand-text);
  text-decoration: underline;
  text-underline-offset: 2px;
}

.decensor-reasons {
  list-style: disc;
  padding-left: 1.25rem;
}

code {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.6875rem;
  color: var(--text-secondary);
}
</style>
