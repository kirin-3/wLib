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
import { api, type NwjsDownloadStatus, type RunnerOptions, type RunnerOptionsRequest, type RunnerScriptId } from "../services/api";
import {
  RUNNER_SCRIPTS, RUNNER_WIKI_PAGE, downloadText, hasOwnNwjsVersion, hasOwnPackageFile, runnerOptionsState,
  scriptIds, scriptNames, storedScripts, versionChoices, withScript,
} from "../utils/runnerOptions";
import { errorReason, notify, notifyError } from "../utils/toast";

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
    if (current.state === "done") notify(`NW.js ${current.version} is installed.`, "success");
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
    if (!result.success) throw new Error(result.error || "Could not start the download.");
    job.value = { state: "running", version: wanted, stage: "Starting…", done: 0, total: 0, cancelling: false, error: "" };
    void readJob();
  } catch (error) {
    notifyError(errorReason(error), "Could not download NW.js");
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
      <h3 id="launch-group-runner" class="detail-group-heading">Runner options</h3>
      <SettingsHelpLink :page="RUNNER_WIKI_PAGE" :anchor="state.usable ? 'f10-menu' : 'install-the-runner'" topic="Runner options" />
    </div>

    <p v-if="state.reason === 'runner_missing'" class="text-sm" style="color: var(--text-secondary)" data-testid="runner-options-reason">
      These options need the RPG Maker Linux runner, which is not installed.
      <button type="button" class="underline" style="color: var(--brand-text)" @click="emit('settings')">Install it in Settings</button>
    </p>
    <p v-else-if="state.reason === 'not_used'" class="text-sm" style="color: var(--text-secondary)" data-testid="runner-options-reason">
      These options need the RPG Maker Linux runner, but this game starts without it. Choose another Runtime mode to use them.
    </p>
    <p v-else class="text-sm" style="color: var(--text-secondary)" data-testid="runner-options-f10">
      Press F10 in the game to open the runner's own menu with more scripts and tools.
    </p>

    <div>
      <div class="runner-label-row">
        <label for="detail-runner-scripts" class="settings-field-label">Scripts at start</label>
        <FieldSaveFeedback v-bind="status(scriptsFeedback)" />
      </div>
      <select id="detail-runner-scripts" class="settings-input w-full" :value="ownScripts ? 'own' : ''" :disabled="!state.usable" data-testid="runner-scripts-select" @change="chooseSource">
        <option value="">Default ({{ scriptNames(defaultScripts) }})</option>
        <option value="own">Own choice for this game</option>
      </select>
      <fieldset v-if="ownScripts" class="mt-3 space-y-2" :disabled="!state.usable" data-testid="runner-scripts-list">
        <legend class="sr-only">Scripts for this game</legend>
        <label v-for="script in shownScripts" :key="script.id" class="runner-script" :class="{ 'runner-script--off': !state.usable || !script.available }">
          <input type="checkbox" class="mt-0.5 shrink-0" :checked="chosenIds.includes(script.id)" :disabled="!script.available && !chosenIds.includes(script.id)"
            :aria-describedby="`runner-script-${script.id}`" @change="toggleScript(script.id, ($event.target as HTMLInputElement).checked)" />
          <span class="min-w-0">
            <span class="block text-sm" style="color: var(--text-primary)">{{ script.label }}</span>
            <span :id="`runner-script-${script.id}`" class="block text-xs" style="color: var(--text-secondary)">{{
              state.usable && !script.available ? "Not in the installed runner." : script.help }}</span>
          </span>
        </label>
      </fieldset>
      <p v-else class="mt-1 text-xs" style="color: var(--text-muted)">Set the default for all games in Settings, under Game engine tools.</p>
      <FieldSaveFeedback v-if="failed(scriptsFeedback)" v-bind="scriptsFeedback" class="mt-1" />
      <p v-if="ownPackageFile" class="mt-1 text-xs" style="color: var(--warning-text)" data-testid="runner-own-package">
        The launch arguments of this game choose a package file, so no scripts load.
      </p>
    </div>

    <div>
      <div class="runner-label-row">
        <label for="detail-nwjs-version" class="settings-field-label">NW.js version</label>
        <FieldSaveFeedback v-bind="status(versionFeedback)" />
      </div>
      <div class="flex flex-wrap gap-2">
        <select id="detail-nwjs-version" v-model="version" class="settings-input flex-1 min-w-48" :disabled="!state.usable" data-testid="nwjs-version-select" @change="emit('save-version')">
          <option v-for="choice in choices" :key="choice.value" :value="choice.value">{{ choice.label }}</option>
        </select>
        <button type="button" class="ui-card-btn" :disabled="!state.usable" data-testid="nwjs-manage" @click="dialogOpen = true">Get or remove versions…</button>
      </div>
      <FieldSaveFeedback v-if="failed(versionFeedback)" v-bind="versionFeedback" class="mt-1" />
      <p v-if="job?.state === 'running'" class="mt-1 text-xs" role="status" style="color: var(--text-secondary)">{{ downloadText(job) }}</p>
      <p v-else-if="state.usable && ownVersion" class="mt-1 text-xs" style="color: var(--warning-text)" data-testid="nwjs-own-version">
        The launch arguments of this game choose the NW.js version, so this choice has no effect.
      </p>
      <p v-else-if="state.usable && missingVersion" class="mt-1 text-xs" style="color: var(--warning-text)" data-testid="nwjs-missing-note">
        NW.js {{ missingVersion }} is not installed, so the game does not start. Download it again or choose the default.
      </p>
      <p v-else-if="state.usable && !versions.length" class="mt-1 text-xs" style="color: var(--warning-text)" data-testid="nwjs-none-note">
        The runner has no NW.js version. Download one to start this game.
      </p>
      <p v-else class="mt-1 text-xs" style="color: var(--text-muted)">Try an older version when the game has problems with the newest one.</p>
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
