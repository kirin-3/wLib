<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// Settings → Library: where save backups are stored on this device. A change
// first asks, then moves the backups in the background (core/save_backup_move.py).
import { usePageHold } from "../../composables/usePageResume";
import { computed, nextTick, onUnmounted, ref, useTemplateRef } from "vue";
import { IconFolderOpen } from "@tabler/icons-vue";
import SettingRow from "./SettingRow.vue";
import { useSettingsGroupLoad } from "../../composables/useSettingsGroupLoad";
import { searchWords, t } from "../../i18n";
import { api, type SaveBackupMoveStatus } from "../../services/api";
import { confirmAction } from "../../utils/confirm";
import { backupMoveQuestion, backupMoveText, backupMoveView } from "../../utils/saveBackupFolder";
import { useSettingsRowVisibility } from "../../utils/settingsVisibility";
import { errorReason, notifyError } from "../../utils/toast";

const settingsRowVisible = useSettingsRowVisibility();
const POLL_MS = 400;

const status = ref<SaveBackupMoveStatus | null>(null);
const draft = ref("");
const error = ref("");
// The text in the field when the error came.
let refused = "";
// Between the user's change and the start of the move: the check and the question.
const asking = ref(false);
const cancelling = ref(false);
const field = useTemplateRef<HTMLInputElement>("field");
const cancelButton = useTemplateRef<HTMLButtonElement>("cancelButton");
let timer: ReturnType<typeof setTimeout> | null = null;
let disposed = false;

const folder = computed(() => status.value?.folder ?? "");
const running = computed(() => status.value?.running === true);
const missing = computed(() => status.value?.available === false && !running.value);
const progress = computed(() => (status.value ? backupMoveText(status.value) : null));

const read = async (): Promise<SaveBackupMoveStatus> => {
  const result = await api.getSaveBackupMoveStatus();
  if (!result || result.success === false || !("running" in result)) throw new Error(result?.error || t("settings.save_backups.could_not_read_the_save"));
  return result;
};

const { loaded } = useSettingsGroupLoad("settings.save_backup_folder.label", async () => {
  status.value = await read();
  draft.value = status.value.folder;
  if (status.value.running) {
    // Without a number it is the recovery at the start, not a change by the user.
    if (status.value.number) draft.value = status.value.wanted;
    poll();
  } else if (status.value.result === "failed" && status.value.number > backupMoveView.answered) {
    // It failed while the user was on another page.
    draft.value = status.value.wanted;
    showResult(status.value);
  }
});
// App.vue shows the end of a move as a message, and a failure only when this row cannot.
const rowVisible = () => field.value?.offsetParent != null;
backupMoveView.rowVisible = rowVisible;
onUnmounted(() => {
  disposed = true;
  if (backupMoveView.rowVisible === rowVisible) backupMoveView.rowVisible = () => false;
  if (timer) clearTimeout(timer);
});

const showResult = (current: SaveBackupMoveStatus) => {
  cancelling.value = false;
  if (current.result === "failed") {
    // The path stays in the field, so the user can correct it.
    refused = draft.value;
    error.value = current.error || t("settings.save_backups.save_backups_were_not_moved");
    return;
  }
  draft.value = current.folder;
};
// The user has read the last failure: do not show it on the next visit.
const answer = () => {
  backupMoveView.answered = status.value?.number ?? 0;
};

const poll = () => {
  timer = setTimeout(() => {
    void (async () => {
      try {
        const current = await read();
        if (disposed) return;
        status.value = current;
        if (current.running) return poll();
        showResult(current);
      } catch (cause) {
        if (disposed) return;
        console.error("Could not read the save backup move", cause);
        poll();
      }
    })();
  }, POLL_MS);
};

const reset = () => {
  answer();
  draft.value = folder.value;
  error.value = "";
};

const change = async (path: string) => {
  if (asking.value || running.value || !loaded.value) return;
  asking.value = true;
  error.value = "";
  refused = "";
  answer();
  try {
    const plan = await api.planSaveBackupMove(path);
    if (plan.success === false || !("count" in plan)) throw new Error(plan.error || t("settings.save_backups.wlib_cannot_use_this_folder"));
    if (plan.same) return reset();
    const question = backupMoveQuestion(plan);
    if (question && !(await confirmAction(question))) return reset();
    const started = await api.startSaveBackupMove(path, !plan.available);
    if (!started?.success) throw new Error(started?.error || t("settings.save_backups.could_not_change_the_folder"));
    status.value = await read();
    if (status.value.running) {
      poll();
      // The field and Browse are disabled now, so keyboard users go on at Cancel.
      await nextTick();
      const focused = document.activeElement;
      if (!focused || focused === document.body || focused.matches(":disabled")) cancelButton.value?.focus();
    } else showResult(status.value);
  } catch (cause) {
    error.value = errorReason(cause);
    refused = draft.value;
  } finally {
    asking.value = false;
  }
};

// A refused path is not checked again on each Tab; Enter does that.
const leave = () => {
  if (!error.value || draft.value !== refused) commit();
};
const commit = () => {
  const path = draft.value.trim();
  if (path === folder.value) {
    if (!error.value) draft.value = path;
    return;
  }
  void change(path);
};
const browse = async () => {
  clicking = false;
  try {
    const path = await api.browseDirectory(draft.value.trim());
    if (!path) return leave();
    draft.value = path;
    // The same folder again makes this device's folder there, when it is gone.
    if (path !== folder.value || missing.value) await change(path);
  } catch (cause) {
    notifyError(errorReason(cause), t("settings.save_backups.could_not_open_the_folder"));
  }
};
const undoEdit = () => {
  clicking = false;
  reset();
  void nextTick(() => field.value?.focus());
};
const cancelMove = async () => {
  cancelling.value = true;
  const result = await api.cancelSaveBackupMove().catch(() => null);
  if (!result?.success) cancelling.value = false;
};
// A click on Browse or Cancel replaces the typed path, so it is not checked first.
let clicking = false;
const onBlur = () => {
  if (clicking) clicking = false;
  else leave();
};

usePageHold(() => (status.value && draft.value !== folder.value ? "a backup folder is not saved" : ""));
</script>

<template>
  <SettingRow
    data-settings-row="save-backup-folder" data-settings-bound
    :data-keywords="searchWords('settings.save_backup_folder.keywords', 'settings.save_backup_folder.label')"
    v-show="settingsRowVisible('save-backup-folder')"
    layout="stacked" :label="t('settings.save_backup_folder.label')" control-id="settings-save-backup-folder"
    :help="t('settings.save_backup_folder.help')"
  >
    <div class="settings-field-line">
      <input
        id="settings-save-backup-folder" ref="field" data-page-kept v-model="draft" type="text" class="settings-input font-mono"
        :placeholder="t('settings.save_backup_folder.auto')" autocomplete="off" spellcheck="false"
        :disabled="!loaded || running" :readonly="asking" :aria-invalid="!!error"
        :aria-describedby="error ? 'save-backup-folder-error' : missing ? 'save-backup-folder-missing' : undefined"
        @blur="onBlur" @keydown.enter.prevent="commit" @keydown.esc.stop.prevent="undoEdit"
      />
      <button
        type="button" class="ui-card-btn" :aria-label="t('settings.save_backup_folder.browse_for_the_save_backup')" @mousedown="clicking = true"
        :disabled="!loaded || running" @click="browse"
      ><IconFolderOpen class="w-3.5 h-3.5" aria-hidden="true" />{{ t("common.button.browse") }}</button>
      <button v-if="error" type="button" class="ui-card-btn" :aria-label="t('settings.save_backup_folder.cancel_save_backup_folder')" @mousedown="clicking = true" @click="undoEdit">{{ t("common.button.cancel") }}</button>
    </div>

    <div v-if="running && progress" class="mt-3" data-testid="save-backup-move">
      <div class="flex flex-wrap items-center justify-between gap-2 text-xs" style="color: var(--text-secondary)">
        <span role="status">{{ cancelling ? t("settings.save_backup_folder.cancelling") : progress.text }}</span>
        <button v-if="status?.can_cancel" ref="cancelButton" type="button" class="ui-card-btn" :disabled="cancelling" @click="cancelMove">{{ t("settings.save_backup_folder.cancel_move") }}</button>
      </div>
      <div v-if="progress.percent !== null" class="backup-move-track mt-1.5" role="progressbar" :aria-label="t('settings.save_backup_folder.moving_save_backups')" aria-valuemin="0" aria-valuemax="100" :aria-valuenow="progress.percent">
        <div class="backup-move-bar" :style="{ width: `${progress.percent}%` }"></div>
      </div>
    </div>
    <p v-if="error" id="save-backup-folder-error" role="alert" class="save-status-error mt-2">
      {{ error }} {{ folder ? t("settings.save_backup_folder.wlib_still_uses", { folder }) : t("settings.save_backup_folder.wlib_still_uses_its_data") }}
    </p>
    <p v-if="missing" id="save-backup-folder-missing" role="status" class="text-xs mt-2" style="color: var(--warning-text)">
      {{ t("settings.save_backup_folder.save_backup_folder_not_available") }}
    </p>
  </SettingRow>
</template>

<style scoped>
.backup-move-track {
  height: 0.375rem;
  overflow: hidden;
  border-radius: var(--radius-full);
  background: var(--bg-inset);
}
.backup-move-bar {
  height: 100%;
  border-radius: var(--radius-full);
  background: var(--brand);
  transition: width 0.2s;
}
</style>
