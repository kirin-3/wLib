<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Game Detail → Compatibility: scripts at start and the NW.js version of an
     RPG Maker MV or MZ game that starts through the RPG Maker Linux runner.
     The modal owns and saves both fields; this shows what works now. -->
<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import FieldSaveFeedback from "./FieldSaveFeedback.vue";
import NwjsVersionsDialog from "./NwjsVersionsDialog.vue";
import SettingsHelpLink from "./settings/SettingsHelpLink.vue";
import type { FieldSaveState } from "../composables/useFieldAutosave";
import type { SaveRetry } from "../composables/useSaveStatus";
import { t } from "../i18n";
import { api, type NwjsDownloadStatus, type RunnerOptions, type RunnerOptionsRequest, type RunnerScriptId } from "../services/api";
import {
  RUNNER_SCRIPTS, RUNNER_WIKI_PAGE, downloadText, hasOwnNwjsVersion, hasOwnPackageFile, runnerOptionsState,
  scriptIds, scriptNames, storedScripts, versionChoices, withScript,
} from "../utils/runnerOptions";
import { errorReason, notify, notifyError } from "../utils/toast";
import TText from "./TText.vue";

type Feedback = { state: FieldSaveState; error: string; retry?: SaveRetry };
const props = defineProps<{
  gameId: number;
  request: RunnerOptionsRequest;
  launchArguments: string;
  scriptsFeedback: Feedback;
  versionFeedback: Feedback;
}>();
/** "" follows the default, "none", or ids with commas. */
const scripts = defineModel<string>("scripts", { required: true });
/** "" is the default: the newest installed version. */
const version = defineModel<string>("version", { required: true });
const emit = defineEmits<{ "save-scripts": []; "save-version": []; settings: [] }>();

const options = ref<RunnerOptions | null>(null);
const dialogOpen = ref(false);
let optionsRequest = 0;
let timer: ReturnType<typeof setTimeout> | undefined;
const load = async () => {
  const current = ++optionsRequest;
  try {
    const result = await api.getRpgmakerRunnerOptions(props.request);
    if (current === optionsRequest) options.value = result;
  } catch (error) {
    console.error("Could not read the runner options", error);
  }
};
const reload = () => {
  clearTimeout(timer);
  timer = setTimeout(() => void load(), 150);
};
watch(() => JSON.stringify(props.request), reload);

const state = computed(() => runnerOptionsState(true, options.value));
const failed = (feedback: Feedback) => feedback.state === "error" || (feedback.state === "saving" && !!feedback.error);
const status = (feedback: Feedback): Feedback => (failed(feedback) ? { state: "idle", error: "" } : feedback);

// --- scripts ---
const ownScripts = computed(() => scripts.value !== "");
const defaultScripts = computed(() => options.value?.default_scripts ?? []);
const chosenIds = computed(() => scriptIds(scripts.value));
const shownScripts = computed(() => RUNNER_SCRIPTS.flatMap((script) => {
  const found = options.value?.scripts.find((item) => item.id === script.id);
  return found ? [{ ...script, available: found.available }] : [];
}));
const chooseSource = (event: Event) => {
  // An own choice starts with what the game loads now.
  scripts.value = (event.target as HTMLSelectElement).value === "own" ? storedScripts(defaultScripts.value) : "";
  emit("save-scripts");
};
const toggleScript = (id: RunnerScriptId, on: boolean) => {
  scripts.value = withScript(scripts.value, id, on);
  emit("save-scripts");
};
const ownPackageFile = computed(() => hasOwnPackageFile(props.launchArguments));

// --- NW.js version ---
const versions = computed(() => options.value?.versions ?? []);
const choices = computed(() => versionChoices(versions.value, version.value));
const missingVersion = computed(() => (version.value && !versions.value.includes(version.value) ? version.value : ""));
const ownVersion = computed(() => hasOwnNwjsVersion(props.launchArguments));

// --- the download: one at a time, and it goes on when the window closes ---
const job = ref<NwjsDownloadStatus | null>(null);
let poll: ReturnType<typeof setTimeout> | undefined;
let disposed = false;
const readJob = async () => {
  clearTimeout(poll);
  const before = job.value?.state;
  const current = await api.getNwjsDownloadStatus().catch(() => null);
  if (disposed || !current) return;
  // A result from before this window opened is old news.
  job.value = current.state === "running" || before === "running" ? current : null;
  if (current.state === "running") {
    poll = setTimeout(() => void readJob(), 400);
  } else if (before === "running") {
    if (current.state === "done") notify(t("game.runner.nwjs_is_installed", { version: current.version }), "success");
    void load();
  }
};
onMounted(() => { void load(); void readJob(); });
onBeforeUnmount(() => {
  disposed = true;
  optionsRequest++;
  clearTimeout(timer);
  clearTimeout(poll);
});
const download = async (wanted: string) => {
  try {
    const result = await api.downloadNwjsVersion(wanted, props.gameId);
    if (!result.success) throw new Error(result.error || t("game.runner.could_not_start_the_download"));
    job.value = { state: "running", version: wanted, stage: t("game.runner.starting"), done: 0, total: 0, cancelling: false, error: "" };
    void readJob();
  } catch (error) {
    notifyError(errorReason(error), t("game.runner.could_not_download_nwjs"));
  }
};
const cancel = async () => {
  if (job.value) job.value = { ...job.value, cancelling: true };
  await api.cancelNwjsDownload().catch(() => null);
};
</script>

<template>
  <section v-if="state.visible" class="space-y-4" aria-labelledby="launch-group-runner" data-testid="runner-options">
    <div class="runner-heading-row">
      <h3 id="launch-group-runner" class="detail-group-heading">{{ t("game.runner.runner_options") }}</h3>
      <SettingsHelpLink :page="RUNNER_WIKI_PAGE" :anchor="state.usable ? 'f10-menu' : 'install-the-runner'" :topic="t('game.runner.runner_options')" />
    </div>

    <p v-if="state.reason === 'runner_missing'" class="text-sm" style="color: var(--text-secondary)" data-testid="runner-options-reason">
      <TText name="game.runner.these_options_need_the_rpgmaker"><template #button="{ text }"><button type="button" class="underline" style="color: var(--brand-text)" @click="emit('settings')">{{ text }}</button></template></TText>
    </p>
    <p v-else-if="state.reason === 'not_used'" class="text-sm" style="color: var(--text-secondary)" data-testid="runner-options-reason">
      {{ t("game.runner.these_options_need_the_rpgmaker_linux") }}
    </p>
    <p v-else class="text-sm" style="color: var(--text-secondary)" data-testid="runner-options-f10">
      {{ t("game.runner.press_f10_in_the_game") }}
    </p>

    <div>
      <div class="runner-label-row">
        <label for="detail-runner-scripts" class="settings-field-label">{{ t("game.runner.scripts_at_start") }}</label>
        <FieldSaveFeedback v-bind="status(scriptsFeedback)" />
      </div>
      <select id="detail-runner-scripts" class="settings-input w-full" :value="ownScripts ? 'own' : ''" :disabled="!state.usable" data-testid="runner-scripts-select" @change="chooseSource">
        <option value="">{{ t("game.runner.default", { script_names: scriptNames(defaultScripts) }) }}</option>
        <option value="own">{{ t("game.runner.own_choice_for_this_game") }}</option>
      </select>
      <fieldset v-if="ownScripts" class="mt-3 space-y-2" :disabled="!state.usable" data-testid="runner-scripts-list">
        <legend class="sr-only">{{ t("game.runner.scripts_for_this_game") }}</legend>
        <label v-for="script in shownScripts" :key="script.id" class="runner-script" :class="{ 'runner-script--off': !state.usable || !script.available }">
          <input type="checkbox" class="mt-0.5 shrink-0" :checked="chosenIds.includes(script.id)" :disabled="!script.available && !chosenIds.includes(script.id)"
            :aria-describedby="`runner-script-${script.id}`" @change="toggleScript(script.id, ($event.target as HTMLInputElement).checked)" />
          <span class="min-w-0">
            <span class="block text-sm" style="color: var(--text-primary)">{{ script.label }}</span>
            <span :id="`runner-script-${script.id}`" class="block text-xs" style="color: var(--text-secondary)">{{
              state.usable && !script.available ? t("game.runner.not_in_the_installed_runner") : script.help }}</span>
          </span>
        </label>
      </fieldset>
      <p v-else class="mt-1 text-xs" style="color: var(--text-muted)">{{ t("game.runner.set_the_default_for_all") }}</p>
      <FieldSaveFeedback v-if="failed(scriptsFeedback)" v-bind="scriptsFeedback" class="mt-1" />
      <p v-if="ownPackageFile" class="mt-1 text-xs" style="color: var(--warning-text)" data-testid="runner-own-package">
        {{ t("game.runner.launch_arguments_of_this_game") }}
      </p>
    </div>

    <div>
      <div class="runner-label-row">
        <label for="detail-nwjs-version" class="settings-field-label">{{ t("game.runner.nwjs_version") }}</label>
        <FieldSaveFeedback v-bind="status(versionFeedback)" />
      </div>
      <div class="flex flex-wrap gap-2">
        <select id="detail-nwjs-version" v-model="version" class="settings-input flex-1 min-w-48" :disabled="!state.usable" data-testid="nwjs-version-select" @change="emit('save-version')">
          <option v-for="choice in choices" :key="choice.value" :value="choice.value">{{ choice.label }}</option>
        </select>
        <button type="button" class="ui-card-btn" :disabled="!state.usable" data-testid="nwjs-manage" @click="dialogOpen = true">{{ t("game.runner.get_or_remove_versions") }}</button>
      </div>
      <FieldSaveFeedback v-if="failed(versionFeedback)" v-bind="versionFeedback" class="mt-1" />
      <p v-if="job?.state === 'running'" class="mt-1 text-xs" role="status" style="color: var(--text-secondary)">{{ downloadText(job) }}</p>
      <p v-else-if="state.usable && ownVersion" class="mt-1 text-xs" style="color: var(--warning-text)" data-testid="nwjs-own-version">
        {{ t("game.runner.launch_arguments_of_this_game_choose") }}
      </p>
      <p v-else-if="state.usable && missingVersion" class="mt-1 text-xs" style="color: var(--warning-text)" data-testid="nwjs-missing-note">
        {{ t("game.runner.nwjs_is_not_installed", { missing_version: missingVersion }) }}
      </p>
      <p v-else-if="state.usable && !versions.length" class="mt-1 text-xs" style="color: var(--warning-text)" data-testid="nwjs-none-note">
        {{ t("game.runner.runner_has_no_nwjs_version") }}
      </p>
      <p v-else class="mt-1 text-xs" style="color: var(--text-muted)">{{ t("game.runner.try_an_older_version") }}</p>
    </div>

    <NwjsVersionsDialog :open="dialogOpen" :chosen="version" :job="job" :download-error="options?.download_error ?? ''"
      @close="dialogOpen = false" @download="download" @cancel="cancel" @removed="load" />
  </section>
</template>

<style scoped>
.runner-heading-row, .runner-label-row { display: flex; align-items: center; justify-content: space-between; gap: 0.75rem; }
.runner-label-row { margin-bottom: 0.25rem; }
.runner-script { display: flex; align-items: flex-start; gap: 0.625rem; cursor: pointer; }
.runner-script--off { opacity: 0.6; cursor: default; }
</style>
