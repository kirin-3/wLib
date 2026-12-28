<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Settings > Running games > Game engine tools: the scripts of the RPG Maker
     Linux runner that load in MV and MZ games without their own choice. -->
<script setup lang="ts">
import { computed, ref, watch } from "vue";
import SettingRow from "./SettingRow.vue";
import { useSaveStatus } from "../../composables/useSaveStatus";
import { useSettingsGroupLoad } from "../../composables/useSettingsGroupLoad";
import { t } from "../../i18n";
import { api, type RunnerScriptId } from "../../services/api";
import { RUNNER_SCRIPTS, normalizeRunnerScripts, scriptIds, withScript } from "../../utils/runnerOptions";

const props = defineProps<{
  /** The runner is installed. It can change while the page is open. */
  available: boolean;
}>();

const stored = ref("");
let saved = "";
// Scripts that the installed runner does not have.
const missing = ref<RunnerScriptId[]>([]);
const status = useSaveStatus();

const readScripts = async () => {
  const options = await api.getRpgmakerRunnerOptions();
  if (!options.success) throw new Error(options.error || t("settings.runner_scripts.could_not_read_the_runner"));
  missing.value = options.runner_available ? options.scripts.filter((item) => !item.available).map((item) => item.id) : [];
};
const { loaded } = useSettingsGroupLoad("settings.runner_scripts.rpgmaker_scripts", async () => {
  const settings = await api.getSettings();
  if (!settings) throw new Error("Settings response was empty");
  stored.value = saved = normalizeRunnerScripts(settings.rpgmaker_runner_scripts);
  await readScripts();
});
watch(() => props.available, () => {
  if (loaded.value) void readScripts().catch((error) => console.error("Could not read the runner scripts", error));
});

const usable = computed(() => props.available && loaded.value);
const chosen = computed(() => scriptIds(stored.value));

const save = async (value: string): Promise<boolean> => {
  stored.value = value;
  const ok = await status.run(async () => {
    const result = await api.saveSettings({ rpgmaker_runner_scripts: value });
    if (!result?.success) throw new Error(result?.error || t("settings.save_failed"));
    saved = value;
  }, () => save(value));
  // A newer choice may be on its way: only a failed value goes back.
  if (!ok && stored.value === value) stored.value = saved;
  return ok;
};
</script>

<template>
  <SettingRow layout="stacked" :label="t('settings.runner_scripts.rpgmaker_scripts_at_start')"
    :help="t('settings.runner_scripts.load_in_every_rpgmaker_mv')"
    :save-state="status.state.value" :save-error="status.error.value" :save-retry="status.retry.value">
    <p v-if="loaded && !available" class="mb-2 text-xs" style="color: var(--text-secondary)" data-testid="runner-scripts-reason">{{ t("settings.runner_scripts.install_the_rpgmaker_linux_runner") }}</p>
    <div class="space-y-2">
      <label v-for="script in RUNNER_SCRIPTS" :key="script.id" class="runner-script" :class="{ 'runner-script--off': !usable || missing.includes(script.id) }">
        <input type="checkbox" class="mt-0.5 shrink-0" :checked="chosen.includes(script.id)" :data-testid="`runner-script-${script.id}`"
          :disabled="!usable || (missing.includes(script.id) && !chosen.includes(script.id))" :aria-describedby="`settings-runner-script-${script.id}`"
          @change="save(withScript(stored, script.id, ($event.target as HTMLInputElement).checked))" />
        <span class="min-w-0">
          <span class="block text-sm" style="color: var(--text-primary)">{{ script.label }}</span>
          <span :id="`settings-runner-script-${script.id}`" class="block text-xs" style="color: var(--text-secondary)">{{ missing.includes(script.id) ? t("settings.runner_scripts.not_in_the_installed_runner") : script.help }}</span>
        </span>
      </label>
    </div>
  </SettingRow>
</template>

<style scoped>
.runner-script { display: flex; align-items: flex-start; gap: 0.625rem; cursor: pointer; }
.runner-script--off { opacity: 0.6; cursor: default; }
</style>
