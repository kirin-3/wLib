<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Settings > Running games > Game engine tools: the scripts of the RPG Maker
     Linux runner that load in MV and MZ games without their own choice. -->
<script setup lang="ts">
import { computed, ref, watch } from "vue";
import SettingRow from "./SettingRow.vue";
import { useSaveStatus } from "../../composables/useSaveStatus";
import { useSettingsGroupLoad } from "../../composables/useSettingsGroupLoad";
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
  if (!options.success) throw new Error(options.error || "Could not read the runner.");
  missing.value = options.runner_available ? options.scripts.filter((item) => !item.available).map((item) => item.id) : [];
};
const { loaded } = useSettingsGroupLoad("RPG Maker scripts", async () => {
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
    if (!result?.success) throw new Error(result?.error || "Could not save setting.");
    saved = value;
  }, () => save(value));
  // A newer choice may be on its way: only a failed value goes back.
  if (!ok && stored.value === value) stored.value = saved;
  return ok;
};
</script>

<template>
  <SettingRow layout="stacked" label="RPG Maker scripts at start"
    help="Load in every RPG Maker MV and MZ game that starts with the RPG Maker Linux runner. A game can have its own choice on its Compatibility tab. No game files change."
    :save-state="status.state.value" :save-error="status.error.value" :save-retry="status.retry.value">
    <p v-if="loaded && !available" class="mb-2 text-xs" style="color: var(--text-secondary)" data-testid="runner-scripts-reason">Install the RPG Maker Linux runner above to use these.</p>
    <div class="space-y-2">
      <label v-for="script in RUNNER_SCRIPTS" :key="script.id" class="runner-script" :class="{ 'runner-script--off': !usable || missing.includes(script.id) }">
        <input type="checkbox" class="mt-0.5 shrink-0" :checked="chosen.includes(script.id)" :data-testid="`runner-script-${script.id}`"
          :disabled="!usable || (missing.includes(script.id) && !chosen.includes(script.id))" :aria-describedby="`settings-runner-script-${script.id}`"
          @change="save(withScript(stored, script.id, ($event.target as HTMLInputElement).checked))" />
        <span class="min-w-0">
          <span class="block text-sm" style="color: var(--text-primary)">{{ script.label }}</span>
          <span :id="`settings-runner-script-${script.id}`" class="block text-xs" style="color: var(--text-secondary)">{{ missing.includes(script.id) ? "Not in the installed runner." : script.help }}</span>
        </span>
      </label>
    </div>
  </SettingRow>
</template>

<style scoped>
.runner-script { display: flex; align-items: flex-start; gap: 0.625rem; cursor: pointer; }
.runner-script--off { opacity: 0.6; cursor: default; }
</style>
