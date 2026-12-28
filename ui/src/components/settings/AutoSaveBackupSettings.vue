<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// Settings → Library: the automatic save backup after a play session, and how
// many of these backups each game keeps.
import { nextTick, ref, useTemplateRef } from "vue";
import SettingRow from "./SettingRow.vue";
import { useSaveStatus } from "../../composables/useSaveStatus";
import { useSettingsGroupLoad } from "../../composables/useSettingsGroupLoad";
import { formatFixed, searchWords, t } from "../../i18n";
import { api, type SaveBackupKeep, type SettingsPayload } from "../../services/api";
import { AUTO_KEEP_DEFAULT, KEEP_PRESETS, parseBackupLimit } from "../../utils/gameSaves";
import { repeatChange } from "../../utils/saveError";
import { useSettingsRowVisibility } from "../../utils/settingsVisibility";

const settingsRowVisible = useSettingsRowVisibility();

const save = async (payload: SettingsPayload) => {
  const result = await api.saveSettings(payload);
  if (!result?.success) throw new Error(result?.error || t("settings.save_failed"));
};

const enabled = ref(false);
const enabledStatus = useSaveStatus();
const saveEnabled = async (event: Event) => {
  const value = (event.target as HTMLInputElement).checked;
  const previous = enabled.value;
  enabled.value = value;
  if (!(await enabledStatus.run(() => save({ auto_backup_saves: value }), repeatChange(event, saveEnabled)))) enabled.value = previous;
};

// A preset, or "custom" with its own number.
const saved = ref<SaveBackupKeep>(AUTO_KEEP_DEFAULT);
const choice = ref(String(AUTO_KEEP_DEFAULT));
const custom = ref("");
const invalid = ref(false);
const saving = ref(false);
const status = useSaveStatus();
const select = useTemplateRef<HTMLSelectElement>("select");
const input = useTemplateRef<HTMLInputElement>("input");
const cancelButton = useTemplateRef<HTMLButtonElement>("cancelButton");

const reset = () => {
  const keep = saved.value;
  const isCustom = typeof keep === "number" && !KEEP_PRESETS.includes(keep);
  choice.value = isCustom ? "custom" : String(keep);
  custom.value = isCustom ? String(keep) : "";
  invalid.value = false;
};
const cancel = () => {
  reset();
  status.clear();
  select.value?.focus();
};
const persist = async (value: SaveBackupKeep) => {
  if (saving.value) return;
  if (value !== saved.value) {
    saving.value = true;
    const ok = await status.run(() => save({ auto_save_backup_keep: value }), () => {
      if (choice.value !== "custom") choice.value = String(value);
      return persist(value);
    });
    saving.value = false;
    if (ok) saved.value = value;
    else if (choice.value === "custom") return; // Leave the failed draft for a retry.
  }
  reset();
};
const onChoice = (event: Event) => {
  status.clear();
  invalid.value = false;
  choice.value = (event.target as HTMLSelectElement).value;
  if (choice.value === "custom") {
    custom.value = "";
    void nextTick(() => input.value?.focus());
    return;
  }
  void persist(choice.value === "all" ? "all" : Number(choice.value));
};
const onCustom = (event: Event) => {
  if (event instanceof FocusEvent && cancelButton.value && event.relatedTarget === cancelButton.value) return;
  if (saving.value || choice.value !== "custom") return;
  const value = parseBackupLimit(custom.value);
  invalid.value = value === null;
  if (value !== null) void persist(value);
};

const { loaded } = useSettingsGroupLoad("settings.save_backups.automatic_save_backups", async () => {
  const settings = await api.getSettings();
  if (!settings) throw new Error("Settings response was empty");
  enabled.value = settings.auto_backup_saves === true;
  saved.value = settings.auto_save_backup_keep ?? AUTO_KEEP_DEFAULT;
  reset();
});
</script>

<template>
  <SettingRow
    data-settings-row="general-auto-backup-saves" data-settings-bound
    :data-keywords="searchWords('settings.general_auto_backup_saves.keywords', 'settings.general_auto_backup_saves.label')"
    v-show="settingsRowVisible('general-auto-backup-saves')"
    :label="t('settings.general_auto_backup_saves.label')" control-id="auto-backup-saves"
    :help="t('settings.general_auto_backup_saves.help')"
    :save-state="enabledStatus.state.value" :save-error="enabledStatus.error.value" :save-retry="enabledStatus.retry.value"
  >
    <label class="relative inline-flex items-center cursor-pointer shrink-0">
      <input
        id="auto-backup-saves" type="checkbox" role="switch" class="sr-only peer"
        :checked="enabled" :disabled="!loaded" :aria-label="t('settings.general_auto_backup_saves.back_up_saves_after_playing')" @change="saveEnabled"
      />
      <div class="ui-toggle"></div>
    </label>
  </SettingRow>

  <SettingRow
    data-settings-row="general-auto-save-backup-keep" data-settings-bound
    :data-keywords="searchWords('settings.general_auto_save_backup_keep.keywords', 'settings.general_auto_save_backup_keep.label')"
    v-show="settingsRowVisible('general-auto-save-backup-keep')"
    :label="t('settings.general_auto_save_backup_keep.label')" control-id="auto-save-backup-keep"
    :help="t('settings.general_auto_save_backup_keep.help')"
    :save-state="status.state.value" :save-error="status.error.value" :save-retry="status.retry.value"
  >
    <select
      id="auto-save-backup-keep" ref="select" class="settings-input"
      :value="choice" :disabled="!loaded || saving" @change="onChoice"
    >
      <option value="all">{{ t("settings.general_auto_save_backup_keep.keep_all") }}</option>
      <option v-for="count in KEEP_PRESETS" :key="count" :value="String(count)">{{ t("settings.general_auto_save_backup_keep.newest", { number: formatFixed(count) }) }}</option>
      <option value="custom">{{ t("settings.general_auto_save_backup_keep.custom") }}</option>
    </select>
    <input
      v-if="choice === 'custom'" ref="input" v-model="custom" type="text" inputmode="numeric" placeholder="1–99"
      class="settings-input w-20" :aria-label="t('settings.general_auto_save_backup_keep.number_of_automatic_backups')" :disabled="saving"
      :aria-invalid="invalid" :aria-describedby="invalid ? 'auto-keep-error' : undefined"
      @input="invalid = false; status.clear()" @blur="onCustom" @keydown.enter.prevent="onCustom" @keydown.esc.stop.prevent="cancel"
    />
    <button
      v-if="invalid || (choice === 'custom' && status.state.value === 'error')" ref="cancelButton" type="button"
      class="ui-card-btn" :aria-label="t('settings.general_auto_save_backup_keep.cancel_automatic_backups_to_keep')" @click="cancel"
    >{{ t("common.button.cancel") }}</button>
    <template v-if="invalid" #after>
      <p id="auto-keep-error" data-save-error role="alert" class="save-status-error">
        {{ saved === "all" ? t("settings.general_auto_save_backup_keep.enter_a_whole_number") : t("settings.general_auto_save_backup_keep.enter_a_whole_number_from_1_to_99", { saved }) }}
      </p>
    </template>
  </SettingRow>
</template>
