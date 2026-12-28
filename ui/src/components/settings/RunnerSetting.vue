<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Settings > Running games > Wine and Proton: the default runner. A select with
     the runners that wLib found; "Custom path…" opens the path field. It shows and
     saves the same `proton_path` values as before: "", a runner name or a path. -->
<script setup lang="ts">
import { computed, nextTick, ref, useTemplateRef, watch } from "vue";
import { IconFolderOpen } from "@tabler/icons-vue";
import PathStatus from "../PathStatus.vue";
import SettingRow from "./SettingRow.vue";
import type { FieldSaveState } from "../../composables/useFieldAutosave";
import type { SaveRetry } from "../../composables/useSaveStatus";
import { t } from "../../i18n";
import { api, type RunnerInfo } from "../../services/api";
import { CUSTOM_RUNNER, isRunnerPath, runnerChoiceOf, runnerChoices } from "../../utils/settingsReadiness";
import { errorReason, notifyError } from "../../utils/toast";

const props = defineProps<{
  /** The chosen runner: saved, or still "Not saved". */
  value: string;
  /** null while the list loads. */
  runners: RunnerInfo[] | null;
  disabled: boolean;
  saveState: FieldSaveState;
  saveError: string;
  saveRetry: SaveRetry;
}>();
const emit = defineEmits<{ change: [value: string] }>();

const select = useTemplateRef<HTMLSelectElement>("select");
const pathField = useTemplateRef<HTMLInputElement>("pathField");
const browseButton = useTemplateRef<HTMLButtonElement>("browseButton");
// "Custom path…" was picked, but no path is chosen yet.
const customOpen = ref(false);
const draft = ref(props.value);
// A new value from outside (load, GE-Proton download) replaces what the field shows.
watch(() => props.value, (value) => { draft.value = value; customOpen.value = false; });

const choices = computed(() => runnerChoices(props.value, props.runners));
const choice = computed(() => (customOpen.value ? CUSTOM_RUNNER : runnerChoiceOf(props.value, props.runners)));

const choose = (event: Event) => {
  const value = (event.target as HTMLSelectElement).value;
  if (value !== CUSTOM_RUNNER) {
    customOpen.value = false;
    emit("change", value);
    return;
  }
  // Nothing is saved until a path is given. Start from the current build's path, if there is one.
  draft.value = isRunnerPath(props.value) ? props.value : "";
  customOpen.value = true;
  void nextTick(() => { pathField.value?.focus(); pathField.value?.select(); });
};
/** Save the typed path. A blank field gives the current choice back: "Automatic" is its own option. */
const commit = () => {
  if (choice.value !== CUSTOM_RUNNER) return;
  const path = draft.value.trim();
  if (path && path !== props.value) return emit("change", path);
  draft.value = props.value;
  if (!path || path === props.value) customOpen.value = false;
  // The same path again: a failed save runs once more, a saved one does nothing.
  if (path) emit("change", path);
};
const onBlur = (event: FocusEvent) => {
  // Browse and the select are the other ways to give a value: keep the open field for them.
  if (!draft.value.trim() && (event.relatedTarget === browseButton.value || event.relatedTarget === select.value)) return;
  commit();
};
const browse = async () => {
  try {
    const path = await api.browseRunnerFile(isRunnerPath(draft.value) ? draft.value : "");
    if (!path) return;
    draft.value = path;
    commit();
    await nextTick();
    // A detected build closes the path field, and the Browse button with it.
    if (!browseButton.value) select.value?.focus({ preventScroll: true });
  } catch (error) {
    notifyError(errorReason(error), t("settings.runner.could_not_open_the_file"));
  }
};
defineExpose({ commit });
</script>

<template>
  <SettingRow layout="stacked" :label="t('settings.runner.default_runner_wine_proton')" control-id="settings-proton-runner"
    :help="t('settings.runner.runs_windows_games_automatic_uses')"
    :save-state="saveState" :save-error="saveError" :save-retry="saveRetry">
    <select id="settings-proton-runner" ref="select" class="settings-input w-full" :value="choice" :disabled="disabled"
      data-settings-field="protonPath" @change="choose">
      <option v-for="option in choices" :key="option.value" :value="option.value">{{ option.label }}</option>
    </select>
    <div v-if="choice === CUSTOM_RUNNER" class="mt-3">
      <label for="settings-proton-path" class="settings-field-label">{{ t("settings.runner.path_to_the_wine") }}</label>
      <div class="settings-field-line">
        <input id="settings-proton-path" ref="pathField" v-model="draft" type="text" class="settings-input font-mono"
          data-settings-field="protonPath" :placeholder="t('settings.runner.usr_bin_wine')" autocomplete="off" spellcheck="false"
          :aria-describedby="customOpen && !draft.trim() ? 'settings-proton-path-note' : undefined"
          :disabled="disabled" @blur="onBlur" @keydown.enter.prevent="commit" />
        <button ref="browseButton" type="button" class="ui-card-btn" :aria-label="t('settings.runner.browse_for_the_wine')" :disabled="disabled" @click="browse">
          <IconFolderOpen class="w-3.5 h-3.5" aria-hidden="true" />{{ t("common.button.browse") }}
        </button>
      </div>
      <PathStatus :path="draft" kind="runner" />
      <p v-if="customOpen && !draft.trim()" id="settings-proton-path-note" class="text-xs mt-1" style="color: var(--text-secondary)">{{ t("settings.runner.enter_a_path_or_choose") }}</p>
    </div>
    <slot />
  </SettingRow>
</template>
