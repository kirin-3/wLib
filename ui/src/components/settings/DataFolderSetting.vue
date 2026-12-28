<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// Settings → Advanced: where wLib keeps its data on this device. A change first
// asks, then wLib restarts and moves the data in between (core/data_folder_start.py).
import { usePageHold } from "../../composables/usePageResume";
import { computed, nextTick, ref, useTemplateRef } from "vue";
import { useRouter } from "vue-router";
import { IconFolderOpen } from "@tabler/icons-vue";
import SettingRow from "./SettingRow.vue";
import { useSettingsGroupLoad } from "../../composables/useSettingsGroupLoad";
import { searchWords, t } from "../../i18n";
import { api, type DataFolderInfo } from "../../services/api";
import { confirmAction } from "../../utils/confirm";
import { dataFolderFailure, dataFolderLeftText, dataFolderQuestion, forgetDataFolderFailure, rememberDataFolderFailure, suggestSyncFolder } from "../../utils/dataFolder";
import { useSettingsRowVisibility } from "../../utils/settingsVisibility";
import { errorReason, notifyError } from "../../utils/toast";

const settingsRowVisible = useSettingsRowVisibility();
const router = useRouter();
const info = ref<DataFolderInfo | null>(null);
const draft = ref("");
const error = ref("");
// The text in the field when the error came.
let refused = "";
// The refused network folder, for the offer to set up Sync there.
const networkFolder = ref("");
const asking = ref(false);
const restarting = ref(false);
const field = useTemplateRef<HTMLInputElement>("field");

const { loaded } = useSettingsGroupLoad("settings.advanced_data_folder.label", async () => {
  const result = await api.getDataFolder();
  if (!result || result.success === false || !("path" in result)) throw new Error(result?.error || t("settings.data_folder.could_not_read_the_data"));
  info.value = result;
  draft.value = result.path;
  rememberDataFolderFailure(result);
  const failed = dataFolderFailure();
  if (failed && !result.override) {
    error.value = failed.error;
    draft.value = failed.wanted || result.path;
    refused = draft.value;
  }
});
const path = computed(() => info.value?.path ?? "");
const override = computed(() => info.value?.override === true);
const locked = computed(() => !loaded.value || override.value || restarting.value);
const left = computed(() => (info.value ? dataFolderLeftText(info.value) : ""));

const reset = () => {
  draft.value = path.value;
  error.value = "";
  networkFolder.value = "";
  forgetDataFolderFailure();
};

/** `folder` "" is the default folder. */
const change = async (folder: string) => {
  if (asking.value || locked.value) return;
  asking.value = true;
  error.value = "";
  networkFolder.value = "";
  refused = "";
  forgetDataFolderFailure();
  try {
    const plan = await api.planDataFolderChange(folder);
    if (plan.success === false || !("target" in plan)) {
      if ("error_code" in plan && plan.error_code === "network_folder") networkFolder.value = folder;
      throw new Error(plan.error || t("settings.data_folder.wlib_cannot_use_this_folder"));
    }
    if (plan.action === "same") return reset();
    // The final path can be a new folder in the chosen one.
    if (!(await confirmAction(dataFolderQuestion(plan)))) return reset();
    const started = await api.startDataFolderChange(folder, plan.action, plan.target);
    if (!started?.success) throw new Error(started?.error || t("settings.data_folder.could_not_change_the_data"));
    draft.value = plan.target;
    restarting.value = true;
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
  const folder = draft.value.trim();
  // An empty field is a slip, not the wish to move the data: a button does that.
  if (!folder || folder === path.value) {
    if (!error.value || !folder) reset();
    return;
  }
  void change(folder);
};
const browse = async () => {
  clicking = false;
  try {
    const folder = await api.browseDirectory(draft.value.trim());
    if (!folder) return leave();
    draft.value = folder;
    await change(folder);
  } catch (cause) {
    notifyError(errorReason(cause), t("settings.data_folder.could_not_open_the_folder"));
  }
};
const useDefault = () => {
  clicking = false;
  draft.value = info.value?.default_path ?? "";
  void change("");
};
const undoEdit = () => {
  clicking = false;
  reset();
  void nextTick(() => field.value?.focus());
};
const setUpSync = () => {
  suggestSyncFolder(networkFolder.value);
  void router.push("/sync");
};
// A click on a button replaces the typed path, so it is not checked first.
let clicking = false;
const onBlur = () => {
  if (clicking) clicking = false;
  else leave();
};

usePageHold(() => (info.value && draft.value !== path.value ? "a data folder is not saved" : ""));
</script>

<template>
  <SettingRow
    data-settings-row="advanced-data-folder" data-settings-bound
    :data-keywords="searchWords('settings.advanced_data_folder.keywords', 'settings.advanced_data_folder.label')"
    v-show="settingsRowVisible('advanced-data-folder')"
    layout="stacked" :label="t('settings.advanced_data_folder.label')" control-id="settings-data-folder"
    :help="t('settings.advanced_data_folder.help')"
  >
    <div class="settings-field-line">
      <input
        id="settings-data-folder" ref="field" data-page-kept v-model="draft" type="text" class="settings-input font-mono"
        autocomplete="off" spellcheck="false"
        :disabled="!loaded || restarting" :readonly="asking || override" :aria-invalid="!!error"
        :aria-describedby="error ? 'data-folder-error' : override ? 'data-folder-override' : undefined"
        @blur="onBlur" @keydown.enter.prevent="commit" @keydown.esc.stop.prevent="undoEdit"
      />
      <template v-if="!override">
        <button
          type="button" class="ui-card-btn" :aria-label="t('settings.advanced_data_folder.browse_for_the_data_folder')" @mousedown="clicking = true"
          :disabled="locked" @click="browse"
        ><IconFolderOpen class="w-3.5 h-3.5" aria-hidden="true" />{{ t("common.button.browse") }}</button>
        <button v-if="error" type="button" class="ui-card-btn" :aria-label="t('settings.advanced_data_folder.cancel_data_folder')" @mousedown="clicking = true" @click="undoEdit">{{ t("common.button.cancel") }}</button>
        <button
          v-else-if="info && !info.is_default" type="button" class="ui-card-btn" @mousedown="clicking = true"
          :disabled="locked" @click="useDefault"
        >{{ t("settings.advanced_data_folder.use_default_folder") }}</button>
      </template>
    </div>

    <p v-if="error" id="data-folder-error" role="alert" class="save-status-error mt-2">{{ t("settings.advanced_data_folder.wlib_still_uses", { reason: error, path }) }}</p>
    <button v-if="error && networkFolder" type="button" class="ui-card-btn mt-2" @mousedown="clicking = true" @click="setUpSync">{{ t("settings.advanced_data_folder.set_up_sync_there") }}</button>
    <p v-if="restarting" role="status" class="text-xs mt-2" style="color: var(--text-secondary)">{{ t("settings.advanced_data_folder.wlib_closes_now_and_starts") }}</p>
    <p v-if="override" id="data-folder-override" class="text-xs mt-2" style="color: var(--text-secondary)">
      {{ t("settings.advanced_data_folder.environment_variable_wlib_data_dir") }}
    </p>
    <p v-if="left" role="status" class="text-xs mt-2" style="color: var(--warning-text)" data-testid="data-folder-left">{{ left }}</p>
  </SettingRow>
</template>
