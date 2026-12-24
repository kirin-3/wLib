<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- The Mods tab of Game Detail: the game's mods in their order, adding a mod
     from a file or a folder with a preview, and the state after an update. -->
<script setup lang="ts">
import { defaultTargetLabel, isPartLaunchTarget, launchTargetDisplayLabel } from "../utils/libraryGames";
import type { LaunchTarget } from "../services/api";
import { computed, onBeforeUnmount, ref, useTemplateRef, watch } from "vue";
import { IconFileZip, IconFolderPlus, IconLoader2, IconPlayerPlay, IconWorldDownload } from "@tabler/icons-vue";
import {
  api,
  type ApiBasicResponse,
  type GameMod,
  type GameModInspectResult,
  type GameModJobResult,
  type GameModStatus,
} from "../services/api";
import { useEventListener } from "../composables/useEventListener";
import { confirmAction } from "../utils/confirm";
import { dropInOrder, modProgressText, moveInOrder, restoreConfirmMessage, restoreMods, restoreWarnings } from "../utils/gameMods";
import { focusAfterRemoval } from "../utils/removalFocus";
import { errorReason } from "../utils/toast";
import GameModRow from "./GameModRow.vue";
import GameRecipes, { type RecipeJobRunner } from "./GameRecipes.vue";
import { startPoller, type Poller } from "../utils/polling";
import ModPreviewDialog from "./ModPreviewDialog.vue";

export interface ModSeed {
  /** An archive to open in the preview. */
  path: string;
  /** "Made for" from the download; "" uses the game's version. */
  madeFor: string;
  /** The download queue job the archive came from, if any. */
  jobId: string;
}

const props = defineProps<{
  gameId: number;
  /** The other parts and versions, each with a folder and mods of its own. */
  versions: LaunchTarget[];
  /** The version of the default target. */
  gameVersion: string;
  /** The name of the default target, "" when it has none. */
  defaultLabel?: string;
  /** Game Detail is open: the list loads for the tab label and badge. */
  open: boolean;
  /** The Mods tab shows: it drops the badge. */
  active: boolean;
  isRunning: boolean;
  /** The game has a thread the build picker supports. */
  threadSupported?: boolean | undefined;
  /** Open the preview for this archive when the tab shows. */
  seed?: ModSeed | null | undefined;
}>();

const emit = defineEmits<{
  /** Number of mods and whether the tab shows the after-update badge. */
  summary: [count: number, badge: boolean];
  /** Mods that are on in the default version: an update turns them off. */
  "enabled-count": [count: number];
  "get-from-thread": [];
  "seed-used": [];
}>();

type JobContext =
  | { kind: "inspect"; path: string; sourceKind: "file" | "folder"; seed: ModSeed | null }
  | { kind: "add" }
  | { kind: "row"; modId: string; removedFrom?: number }
  | { kind: "list" }
  | { kind: "recipe"; onDone: (result: GameModJobResult) => void; onFail: (message: string) => void };

const root = useTemplateRef<HTMLElement>("root");
const targetId = ref<number>();
const selectedVersion = computed(() => props.versions.find(t => t.id === targetId.value));
const folderVersion = ref("");
const mods = ref<GameMod[]>([]);
const badge = ref(false);
const restoreSet = ref<string[]>([]);
const loading = ref(false);
const loadError = ref("");
const status = ref<GameModStatus | null>(null);
const rowErrors = ref<Record<string, string>>({});
const listError = ref("");
const listMessage = ref("");
const inspectResult = ref<GameModInspectResult | null>(null);
const inspectSeed = ref<ModSeed | null>(null);
const addError = ref("");
const passwordFor = ref<{ path: string; seed: ModSeed | null; wrong: boolean } | null>(null);
const password = ref("");
const dragFrom = ref<number | null>(null);

let context: JobContext | null = null;
let loadedFor: number | null = null;
let requestId = 0;
let poller: Poller | null = null;

// Another version's list says nothing about the default version.
watch(
  () => (targetId.value === undefined ? mods.value.filter((mod) => mod.enabled).length : null),
  (count) => { if (count !== null) emit("enabled-count", count); },
  { immediate: true },
);

const running = computed(() => Boolean(status.value?.running));
const locked = computed(() => running.value || props.isRunning);
const progressText = computed(() => (status.value ? modProgressText(status.value) : ""));
const pendingRow = computed(() => (running.value && context?.kind === "row" ? context.modId : ""));
const restoreList = computed(() => restoreMods(mods.value, restoreSet.value));

const stopPolling = () => {
  poller?.stop();
  poller = null;
};
onBeforeUnmount(stopPolling);

const load = async (gameId: number, keepVisible = false) => {
  const request = ++requestId;
  loading.value = !keepVisible;
  loadError.value = "";
  try {
    const result = await api.getGameMods(gameId, targetId.value);
    if (request !== requestId || props.gameId !== gameId) return;
    if (result.success === false) {
      loadError.value = result.error || "Could not load the mods.";
      mods.value = [];
      emit("summary", 0, false);
      return;
    }
    mods.value = result.mods ?? [];
    folderVersion.value = result.folder_version ?? "";
    badge.value = Boolean(result.badge);
    restoreSet.value = result.restore_set ?? [];
    emit("summary", mods.value.length, badge.value);
    if (result.status?.running && poller === null) {
      status.value = result.status;
      startPolling(gameId);
    }
    if (props.active && badge.value) void markSeen(gameId);
  } catch (error) {
    if (request === requestId && props.gameId === gameId) loadError.value = errorReason(error);
  } finally {
    if (request === requestId) loading.value = false;
  }
};

const markSeen = async (gameId: number) => {
  const result = await api.markGameModsSeen(gameId, targetId.value).catch(() => null);
  if (result?.success && props.gameId === gameId) {
    badge.value = false;
    emit("summary", mods.value.length, false);
  }
};

const finishJob = async (gameId: number, finished: GameModStatus) => {
  const done = context;
  context = null;
  const result: GameModJobResult = finished.result ?? { success: false, error: "The mod job ended without a result." };
  if (result.mods) mods.value = result.mods;
  if (done?.kind === "inspect") {
    if (result.success === false) {
      const code = result.error_code ?? "";
      if (code === "archive_password_required" || code === "archive_password_wrong") {
        passwordFor.value = { path: done.path, seed: done.seed, wrong: code === "archive_password_wrong" };
      } else {
        listError.value = result.error || "Could not read the mod.";
      }
    } else {
      passwordFor.value = null;
      password.value = "";
      inspectSeed.value = done.seed;
      inspectResult.value = result;
      addError.value = "";
    }
  } else if (done?.kind === "add") {
    if (result.success === false && !result.added) {
      addError.value = result.error || "Could not add the mod.";
    } else {
      const seed = inspectSeed.value;
      inspectResult.value = null;
      inspectSeed.value = null;
      if (result.added) listError.value = `The mod was added but not turned on. ${result.error ?? ""}`.trim();
      if (seed) emit("seed-used");
    }
  } else if (done?.kind === "row") {
    if (result.success === false) rowErrors.value = { ...rowErrors.value, [done.modId]: result.error || "The mod change failed." };
  } else if (done?.kind === "list" && result.success === false) {
    listError.value = result.error || "The mod change failed.";
  } else if (done?.kind === "recipe") {
    done.onDone(result);
  }
  await load(gameId, true);
  if (done?.kind === "row" && done.removedFrom !== undefined && result.success !== false) {
    void focusAfterRemoval(() => root.value, '[data-remove="mods"]', done.removedFrom, "[data-add-mod]");
  }
};

const startPolling = (gameId: number) => {
  stopPolling();
  // Reads status only; the finished-job handlers only update this tab.
  // Slows while the window is inactive (utils/polling.ts).
  poller = startPoller(async () => {
    try {
      const next = await api.getGameModStatus(gameId, targetId.value);
      if (props.gameId !== gameId || poller === null) return;
      status.value = next;
      if (!next.running) {
        stopPolling();
        if (next.finished) await finishJob(gameId, next);
      }
    } catch {
      // The next poll tries again.
    }
  }, () => 400);
};

const startJob = async (job: JobContext, call: () => Promise<ApiBasicResponse>): Promise<boolean> => {
  if (running.value) return false;
  const gameId = props.gameId;
  listError.value = "";
  listMessage.value = "";
  if (job.kind === "row") {
    const next = { ...rowErrors.value };
    delete next[job.modId];
    rowErrors.value = next;
  }
  try {
    const started = await call();
    if (props.gameId !== gameId) return false;
    if (started.success === false) {
      const message = started.error || "The mod change failed.";
      if (job.kind === "row") rowErrors.value = { ...rowErrors.value, [job.modId]: message };
      else if (job.kind === "recipe") job.onFail(message);
      else if (job.kind === "add") addError.value = message;
      else listError.value = message;
      return false;
    }
    context = job;
    status.value = { success: true, running: true, finished: false, action: "", done: 0, total: 0, result: null };
    startPolling(gameId);
    return true;
  } catch (error) {
    if (job.kind === "recipe") job.onFail(errorReason(error));
    else listError.value = errorReason(error);
    return false;
  }
};

const runRecipeJob: RecipeJobRunner = async (call, onDone) => {
  let failed = "";
  const started = await startJob({ kind: "recipe", onDone, onFail: (message) => (failed = message) }, call);
  return started ? "" : failed || "Wait for the running mod change to finish.";
};

watch(() => [props.gameId, props.open], () => { targetId.value = undefined; });
watch(selectedVersion, (version) => {
  if (!version) targetId.value = undefined;
  loadedFor = null;
});
watch(
  () => [props.gameId, props.open, props.active, targetId.value] as const,
  ([gameId, open, active]) => {
    if (loadedFor !== gameId) {
      requestId++;
      stopPolling();
      context = null;
      mods.value = [];
      folderVersion.value = "";
      badge.value = false;
      restoreSet.value = [];
      status.value = null;
      rowErrors.value = {};
      listError.value = "";
      listMessage.value = "";
      inspectResult.value = null;
      passwordFor.value = null;
      loadedFor = null;
    }
    if (!open) {
      loadedFor = null;
      return;
    }
    if (loadedFor !== gameId) {
      loadedFor = gameId;
      void load(gameId);
    } else if (active && badge.value) {
      void markSeen(gameId);
    }
  },
  { immediate: true },
);

watch(
  () => props.gameVersion,
  () => {
    if (props.open && loadedFor === props.gameId && targetId.value === undefined) {
      void load(props.gameId, true);
    }
  },
);

useEventListener(window, "wlib-mods-changed", (event: Event) => {
  const detail = (event as CustomEvent<{ game_id?: number }>).detail;
  if (detail?.game_id === props.gameId && loadedFor === props.gameId && poller === null) void load(props.gameId, true);
});

const inspect = (kind: "file" | "folder", path: string, seed: ModSeed | null = null, archivePassword = "") =>
  startJob({ kind: "inspect", path, sourceKind: kind, seed }, () =>
    api.inspectModSource(props.gameId, {
      kind,
      path,
      ...(archivePassword ? { password: archivePassword } : {}),
      ...(seed?.jobId ? { job_id: seed.jobId } : {}),
    }, targetId.value),
  );

const addFromFile = async () => {
  if (locked.value && running.value) return;
  try {
    const path = await api.browseArchiveFile("");
    if (path) await inspect("file", path);
  } catch (error) {
    listError.value = errorReason(error);
  }
};

const addFromFolder = async () => {
  if (running.value) return;
  try {
    const path = await api.browseDirectory("");
    if (path) await inspect("folder", path);
  } catch (error) {
    listError.value = errorReason(error);
  }
};

const retryWithPassword = () => {
  const pending = passwordFor.value;
  if (!pending || !password.value) return;
  void inspect("file", pending.path, pending.seed, password.value);
};

watch(
  () => [props.seed, props.active, props.gameId] as const,
  ([seed, active]) => {
    if (seed && active && !running.value && !inspectResult.value) {
      void inspect("file", seed.path, seed);
    }
  },
  { immediate: true },
);

const cancelPreview = () => {
  const result = inspectResult.value;
  inspectResult.value = null;
  addError.value = "";
  if (inspectSeed.value) emit("seed-used");
  inspectSeed.value = null;
  if (result?.staged_id) void api.discardModSource(props.gameId, result.staged_id, targetId.value).catch(() => null);
};

const addMod = (options: { root: string; target: string; name: string; made_for: string; enable: boolean }) => {
  const stagedId = inspectResult.value?.staged_id;
  if (!stagedId) return;
  addError.value = "";
  void startJob({ kind: "add" }, () => api.addGameMod(props.gameId, stagedId, options, targetId.value));
};

const toggle = (mod: GameMod, enabled: boolean) => {
  void startJob({ kind: "row", modId: mod.id }, () => api.setGameModEnabled(props.gameId, mod.id, enabled, targetId.value));
};

const setOrder = (order: string[] | null, modId: string) => {
  if (!order) return;
  void startJob({ kind: "row", modId }, () => api.setGameModOrder(props.gameId, order, targetId.value));
};

const move = (mod: GameMod, step: -1 | 1) => setOrder(moveInOrder(mods.value.map((m) => m.id), mod.id, step), mod.id);

const dropAt = (to: number) => {
  const from = dragFrom.value;
  dragFrom.value = null;
  if (from === null || locked.value) return;
  const moved = mods.value[from];
  if (moved) setOrder(dropInOrder(mods.value.map((m) => m.id), from, to), moved.id);
};

const remove = async (mod: GameMod) => {
  const confirmed = await confirmAction({
    title: "Remove mod?",
    message: `${mod.name} is turned off and its files are deleted from the game folder. The game's own files are put back.`,
    confirmLabel: "Remove",
    danger: true,
  });
  const removedFrom = mods.value.findIndex((item) => item.id === mod.id);
  if (confirmed) void startJob({ kind: "row", modId: mod.id, removedFrom }, () => api.removeGameMod(props.gameId, mod.id, targetId.value));
};

const edited = (mod: GameMod, fields: { name: string; made_for: string }) => {
  mods.value = mods.value.map((item) => (item.id === mod.id ? { ...item, ...fields } : item));
};

const restore = async () => {
  const warnings = restoreWarnings(mods.value, restoreSet.value, folderVersion.value);
  if (warnings.length) {
    const confirmed = await confirmAction({
      title: "Turn the same mods on?",
      message: restoreConfirmMessage(warnings),
      confirmLabel: "Turn on",
      danger: true,
    });
    if (!confirmed) return;
  }
  void startJob({ kind: "list" }, async () => {
    const result = await api.restoreModsAfterUpdate(props.gameId, true, targetId.value);
    return result;
  });
};

const cancelJob = () => {
  void api.cancelGameModJob(props.gameId, targetId.value).catch(() => null);
};
</script>

<template>
  <div ref="root" class="mods-tab space-y-4" :aria-busy="running || loading">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h3 class="detail-group-heading !mb-0">Mods</h3>
      <label v-if="versions.length" class="flex items-center gap-2 text-sm">
        {{ versions.some(isPartLaunchTarget) ? "Part" : "Version" }}
        <select v-model="targetId" class="settings-input" :aria-label="versions.some(isPartLaunchTarget) ? 'Part with the mods' : 'Mod version'" @keydown.down.stop @keydown.up.stop :disabled="running || !!inspectResult">
          <option :value="undefined">{{ defaultTargetLabel({default_target_label: defaultLabel ?? "", version: gameVersion, launch_targets: versions}) }}</option>
          <option v-for="version in versions" :key="version.id" :value="version.id">{{ launchTargetDisplayLabel(version) }}</option>
        </select>
      </label>
      <div class="flex flex-wrap gap-2">
        <button
          type="button"
          class="ui-card-btn !text-xs"
          :disabled="running"
          :data-controller-primary="!mods.length && !running ? '' : undefined"
          data-add-mod
          @click="addFromFile"
        >
          <IconFileZip class="ui-action-icon" />
          Add mod from file
        </button>
        <button type="button" class="ui-card-btn !text-xs" :disabled="running" @click="addFromFolder">
          <IconFolderPlus class="ui-action-icon" />
          Add mod from folder
        </button>
        <button
          v-if="threadSupported"
          type="button"
          class="ui-card-btn !text-xs"
          :disabled="running"
          @click="emit('get-from-thread')"
        >
          <IconWorldDownload class="ui-action-icon" />
          Get mod from thread
        </button>
      </div>
    </div>
    <p class="text-xs" style="color: var(--text-muted)">
      When two mods give the same file, the lower mod in the list wins. Turning a mod off puts the game's own files back.
    </p>

    <p v-if="isRunning" class="text-xs" style="color: var(--text-secondary)" role="status">Close the game to change its mods.</p>

    <div v-if="running && progressText" class="flex items-center gap-2 text-xs" style="color: var(--text-secondary)" role="status">
      <IconLoader2 class="ui-action-icon animate-spin" aria-hidden="true" />
      <span>{{ progressText }}</span>
      <button v-if="status?.action === 'inspect'" type="button" class="ui-card-btn ui-card-btn--link !text-xs" @click="cancelJob">Cancel</button>
    </div>

    <div v-if="passwordFor" class="mods-password rounded-lg p-3 space-y-2">
      <label for="mod-archive-password" class="text-sm block" style="color: var(--text-primary)">
        {{ passwordFor.wrong ? "The archive password is wrong. Enter it again." : "This archive needs a password. Enter it to read the mod." }}
      </label>
      <div class="flex gap-2">
        <input
          id="mod-archive-password"
          v-model="password"
          type="password"
          class="settings-input flex-1"
          autocomplete="off"
          @keydown.enter.prevent="retryWithPassword"
        />
        <button type="button" class="ui-card-btn ui-card-btn--primary !text-xs" :disabled="!password || running" @click="retryWithPassword">Try again</button>
        <button type="button" class="ui-card-btn !text-xs" @click="passwordFor = null; password = ''">Cancel</button>
      </div>
    </div>

    <p v-if="listError" class="save-status-error" role="alert">{{ listError }}</p>
    <p v-if="listMessage" class="text-xs" role="status" style="color: var(--text-secondary)">{{ listMessage }}</p>

    <div v-if="restoreList.length" class="mods-restore rounded-lg p-3 space-y-2" data-mods-restore>
      <p class="text-sm" style="color: var(--text-primary)">
        The game update turned off {{ restoreList.length === 1 ? "1 mod" : `${restoreList.length} mods` }}:
        {{ restoreList.map((mod) => mod.name).join(", ") }}.
      </p>
      <button type="button" class="ui-card-btn ui-card-btn--primary !text-xs" :disabled="locked" @click="restore">
        <IconPlayerPlay class="ui-action-icon" />
        Turn the same mods on
      </button>
    </div>

    <p v-if="loading" class="text-xs flex items-center gap-2" style="color: var(--text-secondary)" role="status">
      <IconLoader2 class="ui-action-icon animate-spin" />
      Loading mods…
    </p>
    <p v-else-if="loadError" class="save-status-error" role="alert">{{ loadError }}</p>
    <p v-else-if="!mods.length" class="text-sm" style="color: var(--text-muted)" data-mods-empty>This game has no mods.</p>
    <ol v-else class="space-y-2" aria-label="Mods, in order">
      <GameModRow
        v-for="(mod, index) in mods"
        :key="mod.id"
        :target-id="targetId" :game-id="gameId"
        :game-version="folderVersion"
        :mod="mod"
        :index="index"
        :count="mods.length"
        :locked="locked"
        :pending="pendingRow === mod.id"
        :error="rowErrors[mod.id] ?? ''"
        @toggle="toggle(mod, $event)"
        @move="move(mod, $event)"
        @remove="remove(mod)"
        @dragstart="dragFrom = $event"
        @drop="dropAt"
        @edited="edited(mod, $event)"
      />
    </ol>

    <GameRecipes :key="targetId ?? 0"
      :target-id="targetId" :game-id="gameId"
      :mods="mods"
      :restore-set="restoreSet"
      :running="running"
      :run-job="runRecipeJob"
      @restore="restore"
    />

    <ModPreviewDialog
      v-if="inspectResult"
      :target-id="targetId" :game-id="gameId"
      :result="inspectResult"
      :made-for="inspectSeed?.madeFor || undefined"
      :adding="running && status?.action !== 'inspect'"
      :error="addError"
      @cancel="cancelPreview"
      @add="addMod"
    />
  </div>
</template>

<style scoped>
/* 36px targets in the detail dialog (44px on coarse pointers and in TV mode, from --detail-target). */
.ui-card-btn {
  min-height: var(--detail-target, 2.25rem);
}
.mods-password,
.mods-restore {
  background: var(--warning-bg);
  border: 1px solid var(--warning-border);
}
</style>
