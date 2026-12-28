<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, ref, useId, watch } from "vue";
import { IconFolderOpenFilled, IconLoader2, IconRefresh } from "@tabler/icons-vue";
import { api, type GameSavesResponse } from "../services/api";
import VersionText from "./VersionText.vue";
import { autoBackupNote, backupReasonText, formatBackupLabel, getSaveActionState, keepText } from "../utils/gameSaves";
import { notify, notifyError } from "../utils/toast";
import { useEventListener } from "../composables/useEventListener";
import { t } from "../i18n";
import PathStatus from "./PathStatus.vue";

const props = defineProps<{
  gameId: number;
  // True while the Launch tab is showing; the section loads on first show.
  active: boolean;
}>();

type BusyAction = "" | "choose" | "backup" | "import" | "restore";

const saves = ref<GameSavesResponse | null>(null);
const loading = ref(false);
const loadError = ref("");
const busy = ref<BusyAction>("");
const restoring = ref("");

let loadedFor: number | null = null;
let requestId = 0;

const load = async (gameId: number, keepVisible = false) => {
  const request = ++requestId;
  loading.value = true;
  loadError.value = "";
  if (!keepVisible) saves.value = null;
  try {
    const result = await api.getGameSaves(gameId);
    if (request !== requestId || props.gameId !== gameId) return;
    if (result.success === false || !("detected" in result)) {
      saves.value = null;
      loadError.value = result.error || t("tools.saves.could_not_load_saves");
    } else {
      saves.value = result;
    }
  } catch (error) {
    if (request !== requestId || props.gameId !== gameId) return;
    saves.value = null;
    loadError.value = String(error);
  } finally {
    if (request === requestId) loading.value = false;
  }
};

watch(
  () => [props.gameId, props.active] as const,
  ([gameId, active]) => {
    if (loadedFor !== gameId) {
      // A different game: drop the old payload and any in-flight response.
      requestId++;
      saves.value = null;
      loadError.value = "";
      loading.value = false;
      busy.value = "";
      restoring.value = "";
      loadedFor = null;
    }
    if (active && loadedFor !== gameId) {
      loadedFor = gameId;
      void load(gameId);
    }
  },
  { immediate: true },
);

const eligibleDetected = computed(
  () => saves.value?.detected.filter((entry) => entry.eligible).length ?? 0,
);

const actions = computed(() =>
  getSaveActionState({
    effective: saves.value?.effective ?? "",
    effectiveExists: saves.value?.effective_exists ?? false,
    eligibleDetected: eligibleDetected.value,
    detected: saves.value?.detected.length ?? 0,
    busy: busy.value !== "",
  }),
);

// A blocked button names its reason: the visible message under the buttons.
const messageId = useId();
const blockedReason = computed(() => (!busyText.value && actions.value.message ? messageId : undefined));

const keepLabel = computed(() => {
  const current = saves.value;
  if (!current) return "";
  // The second limit matters once a game can have automatic backups.
  const automatic = current.auto_backup || current.backups.some((item) => item.kind === "session");
  return keepText(current.keep, current.auto_keep, automatic);
});
const autoNote = computed(() => autoBackupNote(saves.value?.auto_backup === true, saves.value?.effective ?? ""));

// The automatic backup of this game ended (core/api_mixins/launch.py).
useEventListener(window, "wlib-save-backup", (event: Event) => {
  const detail = (event as CustomEvent<{ gameId?: number | null }>).detail;
  if (detail?.gameId !== props.gameId || loadedFor !== props.gameId || busy.value) return;
  void load(props.gameId, true);
});

const open = async (path: string) => {
  try {
    const res = await api.openFolder(path);
    if (res && res.success === false) notifyError(t("tools.saves.failed_to_open_folder", { reason: res.error || t("frame.unknown_error") }));
  } catch (error) {
    notifyError(t("tools.saves.error_opening_folder", { reason: String(error) }));
  }
};

const openBackup = async (name: string) => {
  try {
    const res = await api.openGameSaveBackup(props.gameId, name);
    if (res && res.success === false) notifyError(t("tools.saves.failed_to_open_backup", { reason: res.error || t("frame.unknown_error") }));
  } catch (error) {
    notifyError(t("tools.saves.error_opening_backup", { reason: String(error) }));
  }
};

// Runs one save call; the section stays locked until it returns, and a
// response for a game that is no longer shown is dropped.
const run = async <T extends { success?: boolean; error?: string; message?: string }>(
  action: BusyAction,
  call: (gameId: number) => Promise<T>,
  successMessage?: (result: T) => string,
): Promise<T | null> => {
  if (busy.value) return null;
  const gameId = props.gameId;
  busy.value = action;
  try {
    const result = await call(gameId);
    if (props.gameId !== gameId) return null;
    if (result.success === false) {
      notifyError(result.error || t("tools.saves.save_operation_failed"));
      return null;
    }
    const text = successMessage ? successMessage(result) : result.message;
    if (text) notify(text, "success");
    return result;
  } catch (error) {
    if (props.gameId === gameId) notifyError(String(error));
    return null;
  } finally {
    if (props.gameId === gameId) {
      busy.value = "";
      restoring.value = "";
    }
  }
};

const refresh = (gameId: number) => load(gameId, true);

const setFolder = async (path: string) => {
  const result = await run("choose", (id) => api.setGameSaveFolder(id, path));
  if (result) await refresh(props.gameId);
};

const chooseFolder = async () => {
  if (busy.value) return;
  try {
    const picked = await api.browseDirectory(saves.value?.override || saves.value?.effective || "");
    if (picked) await setFolder(picked);
  } catch (error) {
    notifyError(t("tools.saves.error_browsing_folder", { reason: String(error) }));
  }
};

const backup = async () => {
  const result = await run("backup", (id) => api.backupGameSaves(id));
  if (result) await refresh(props.gameId);
};

const importFolder = async () => {
  if (busy.value) return;
  try {
    const picked = await api.browseDirectory("");
    if (!picked) return;
    const result = await run("import", (id) => api.importGameSaves(id, picked));
    if (result) await refresh(props.gameId);
  } catch (error) {
    notifyError(t("tools.saves.error_importing_saves", { reason: String(error) }));
  }
};

const restore = async (name: string) => {
  if (busy.value) return;
  restoring.value = name;
  const result = await run("restore", (id) => api.restoreGameSavesBackup(id, name));
  if (result) await refresh(props.gameId);
};

const busyText = computed(() => {
  switch (busy.value) {
    case "backup":
      return t("tools.saves.backing_up_saves");
    case "import":
      return t("tools.saves.importing_saves");
    case "restore":
      return t("tools.saves.restoring_backup");
    case "choose":
      return t("tools.saves.saving_folder");
    default:
      return "";
  }
});
</script>

<template>
  <div class="saves-section" :aria-busy="busy !== '' || loading">
    <div class="flex items-center justify-between mb-3">
      <h3 class="detail-group-heading">{{ t("tools.saves.saves") }}</h3>
      <button
        type="button"
        class="ui-card-btn"
        :disabled="loading || busy !== ''"
        @click="load(gameId, true)"
      >
        <IconRefresh class="ui-action-icon" />
        {{ t("tools.saves.search_again") }}
      </button>
    </div>

    <p v-if="loading && !saves" class="text-xs flex items-center gap-2" style="color: var(--text-secondary)" role="status">
      <IconLoader2 class="ui-action-icon animate-spin" />
      {{ t("tools.saves.looking_for_saves") }}
    </p>
    <p v-else-if="loadError" role="alert" class="text-xs" style="color: var(--danger-text)">{{ loadError }}</p>

    <div v-else-if="saves" class="space-y-3">
      <div
        v-if="saves.override"
        class="rounded-lg p-3"
        style="background: var(--bg-raised); border: 1px solid var(--border)"
      >
        <p class="text-xs mb-1" style="color: var(--text-muted)">{{ t("tools.saves.saves_folder_chosen") }}</p>
        <p class="text-xs font-mono break-all" style="color: var(--text-primary)">{{ saves.override }}</p>
        <PathStatus :path="saves.override" kind="dir" />
      </div>

      <template v-else>
        <p v-if="!saves.detected.length" class="text-xs" style="color: var(--text-muted)">
          {{ t("tools.saves.no_saves_folder_was_found") }}
        </p>
        <ul v-else class="space-y-2">
          <li
            v-for="entry in saves.detected"
            :key="entry.path"
            class="flex items-center gap-2 rounded-lg p-2"
            style="background: var(--bg-raised); border: 1px solid var(--border)"
            :style="entry.path === saves.effective ? 'border-color: var(--brand)' : ''"
          >
            <div class="flex-1 min-w-0">
              <p class="truncate text-xs font-medium" style="color: var(--text-primary)">
                {{ entry.description }}
                <span
                  v-if="entry.path === saves.effective"
                  class="saves-in-use ml-1 text-xs"
                  style="color: var(--brand-text)"
                  >{{ t("tools.saves.in_use") }}</span
                >
              </p>
              <p class="truncate text-xs font-mono" style="color: var(--text-muted)" :title="entry.path">
                {{ entry.path }}
              </p>
            </div>
            <span
              class="text-xs px-1.5 py-0.5 rounded-sm shrink-0"
              style="background: var(--bg-surface); color: var(--text-muted); border: 1px solid var(--border)"
              >{{ entry.type }}</span
            >
            <button
              type="button"
              class="ui-card-btn"
              :disabled="busy !== ''"
              :aria-label="t('tools.saves.open_folder', { description: entry.description })"
              @click="open(entry.path)"
            >
              {{ t("tools.saves.open_folder_button") }}
            </button>
            <button
              v-if="entry.path !== saves.effective"
              type="button"
              class="ui-card-btn"
              :disabled="busy !== ''"
              @click="setFolder(entry.path)"
            >
              {{ t("tools.saves.use") }}
            </button>
          </li>
        </ul>
        <p v-if="saves.detected.some((entry) => !entry.eligible)" class="text-xs italic" style="color: var(--text-muted)">
          {{ t("tools.saves.wlib_does_not_use") }}
        </p>
      </template>

      <div class="flex flex-wrap gap-2">
        <button
          type="button"
          class="ui-card-btn"
          :disabled="!actions.canOpen"
          :aria-describedby="actions.canOpen ? undefined : blockedReason"
          @click="open(saves.effective)"
        >
          <IconFolderOpenFilled class="ui-action-icon" />
          {{ t("tools.saves.open_folder_button") }}
        </button>
        <button
          type="button"
          class="ui-card-btn"
          :disabled="!actions.canBackup"
          :aria-describedby="actions.canBackup ? undefined : blockedReason"
          @click="backup"
        >
          {{ t("tools.saves.back_up") }}
        </button>
        <button
          type="button"
          class="ui-card-btn"
          :disabled="!actions.canImport"
          :aria-describedby="actions.canImport ? undefined : blockedReason"
          @click="importFolder"
        >
          {{ t("tools.saves.import") }}
        </button>
        <button
          type="button"
          class="ui-card-btn"
          :disabled="busy !== ''"
          @click="chooseFolder"
        >
          {{ t("tools.saves.choose_folder") }}
        </button>
        <button
          v-if="saves.override"
          type="button"
          class="ui-card-btn"
          :disabled="busy !== ''"
          @click="setFolder('')"
        >
          {{ t("tools.saves.use_detected_folder") }}
        </button>
      </div>

      <p v-if="busyText" role="status" class="text-xs flex items-center gap-2" style="color: var(--text-secondary)">
        <IconLoader2 class="ui-action-icon animate-spin" />
        {{ busyText }}
      </p>
      <p v-else-if="actions.message" :id="messageId" role="status" class="text-xs" style="color: var(--text-muted)">
        {{ actions.message }}
      </p>

      <p v-if="autoNote" role="status" class="text-xs" style="color: var(--warning-text)" data-testid="auto-backup-note">
        {{ autoNote }}
      </p>

      <div>
        <h4 class="saves-label">{{ t("tools.saves.backups") }}</h4>
        <p v-if="!saves.backups_available" role="status" class="text-xs" style="color: var(--warning-text)" data-testid="save-backups-unavailable">
          {{ t("tools.saves.save_backup_folder") }}
        </p>
        <p v-else-if="!saves.backups.length" class="text-xs" style="color: var(--text-muted)">{{ t("tools.saves.no_backups_yet") }}</p>
        <ul v-else class="space-y-2">
          <li
            v-for="item in saves.backups"
            :key="item.name"
            class="flex items-center gap-2 rounded-lg p-2"
            style="background: var(--bg-raised); border: 1px solid var(--border)"
          >
            <div class="flex-1 min-w-0" :title="item.name">
              <p class="truncate text-sm" style="color: var(--text-primary)">{{ formatBackupLabel(item.name) }}</p>
              <p v-if="backupReasonText(item)" class="text-xs" style="color: var(--text-secondary)" data-testid="save-backup-reason">
                <VersionText :text="backupReasonText(item)" :versions="[item.version, item.next_version]" />
              </p>
            </div>
            <button
              type="button"
              class="ui-card-btn"
              :disabled="busy !== ''"
              :aria-label="t('tools.saves.open_folder_backup', { backup: formatBackupLabel(item.name) })"
              @click="openBackup(item.name)"
            >
              {{ t("tools.saves.open_folder_button") }}
            </button>
            <button
              type="button"
              class="ui-card-btn"
              :disabled="!actions.canRestore"
              :aria-label="t('tools.saves.restore_the_backup', { backup: formatBackupLabel(item.name) })"
              :aria-describedby="actions.canRestore ? undefined : blockedReason"
              :title="actions.canRestore ? undefined : actions.message"
              @click="restore(item.name)"
            >
              {{ restoring === item.name ? t("tools.saves.restoring") : t("common.button.restore") }}
            </button>
          </li>
        </ul>
        <p class="text-xs mt-2" style="color: var(--text-muted)">
          {{ t("tools.saves.change_this_in_settings_restore", { keep_label: keepLabel }) }}
        </p>
      </div>
    </div>
  </div>
</template>

<style scoped>
.saves-label {
  display: block;
  font-size: 0.75rem;
  font-weight: 500;
  color: var(--text-secondary);
  margin-bottom: 0.25rem;
}
</style>
