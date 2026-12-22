<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// Settings → Running games → Launch commands: the Before launch and After
// exit commands for every game. Each saves on blur. Commands that an import
// set wait for review: a banner offers Allow and Clear.
import { computed, nextTick, ref, watch } from "vue";
import LaunchCommandVariables from "../LaunchCommandVariables.vue";
import SettingRow from "./SettingRow.vue";
import SettingsGroup from "./SettingsGroup.vue";
import SettingsHelpLink from "./SettingsHelpLink.vue";
import { useFieldAutosave } from "../../composables/useFieldAutosave";
import { useSettingsGroupLoad } from "../../composables/useSettingsGroupLoad";
import { api } from "../../services/api";
import { LAUNCH_COMMAND_HELP, LAUNCH_COMMAND_MAX, LAUNCH_COMMAND_VARIABLE_KEYWORDS, launchCommandError, launchCommandExample } from "../../utils/launchCommands";
import { loadingSummary } from "../../utils/settingsSummary";
import { useSettingsRowVisibility } from "../../utils/settingsVisibility";
import { errorReason, notifyError } from "../../utils/toast";

const props = defineProps<{ windows: boolean }>();
/** true while commands from a backup wait for review: no game starts then. */
const emit = defineEmits<{ blocked: [blocked: boolean] }>();

type CommandKey = "pre_launch_command" | "post_exit_command";
const settingsRowVisible = useSettingsRowVisibility();
const before = ref("");
const after = ref("");
const review = ref(false);
const reviewBusy = ref(false);

const save = async (key: CommandKey, value: string): Promise<string> => {
  const line = value.trim();
  const result = await api.saveSettings({ [key]: line });
  if (!result?.success) throw new Error(result?.error || "Could not save setting.");
  review.value = false;
  return line;
};
const beforeSave = useFieldAutosave({
  value: before,
  enabled: () => loaded.value,
  validate: (value) => launchCommandError(value, props.windows) || undefined,
  save: (value) => save("pre_launch_command", value),
});
const afterSave = useFieldAutosave({
  value: after,
  enabled: () => loaded.value,
  validate: (value) => launchCommandError(value, props.windows) || undefined,
  save: (value) => save("post_exit_command", value),
});

const { loaded, failed } = useSettingsGroupLoad("Launch commands", async () => {
  const settings = await api.getSettings();
  if (!settings) throw new Error("Settings response was empty");
  before.value = settings.pre_launch_command || "";
  after.value = settings.post_exit_command || "";
  beforeSave.resetSaved(before.value);
  afterSave.resetSaved(after.value);
  review.value = !!settings.launch_commands_review;
});

const underReview = computed(() => review.value && !!(before.value.trim() || after.value.trim()));
watch(underReview, (value) => emit("blocked", value));

const summary = computed(() => {
  const loading = loadingSummary(loaded.value, failed.value);
  if (loading) return loading;
  // Commands that wait for review keep the group open, so this summary is for commands that run.
  const text = before.value.trim() ? (after.value.trim() ? "Before and after" : "Before launch") : after.value.trim() ? "After exit" : "None set";
  return { text, attention: false };
});

const decide = async (action: "allow" | "clear") => {
  if (reviewBusy.value) return;
  reviewBusy.value = true;
  try {
    const result = action === "allow" ? await api.allowLaunchCommands(null) : await api.clearLaunchCommands(null);
    if (!result.success) throw new Error(result.error || "Could not save");
    review.value = false;
    if (action === "clear") {
      before.value = after.value = "";
      beforeSave.resetSaved("");
      afterSave.resetSaved("");
    }
    // The two buttons are gone: keep the focus in the group.
    await nextTick();
    document.getElementById("settings-pre_launch_command")?.focus({ preventScroll: true });
  } catch (error) {
    notifyError(errorReason(error), action === "allow" ? "Could not allow the commands" : "Could not clear the commands");
  } finally {
    reviewBusy.value = false;
  }
};

// "Review commands" in the Setup summary goes to the first command, not to Allow: read it first.
const reviewTarget = computed(() => (before.value.trim() || !after.value.trim() ? "pre_launch_command" : "post_exit_command"));
const rows = computed(() => [
  { key: "pre_launch_command" as const, row: "launch-commands-before", label: "Before launch", help: "If it fails, the game does not start. A game's own command runs after this one.", model: before, save: beforeSave, keywords: `pre launch script mount before start ${LAUNCH_COMMAND_VARIABLE_KEYWORDS}` },
  { key: "post_exit_command" as const, row: "launch-commands-after", label: "After exit", help: "Also runs after Stop. A game's own command runs before this one.", model: after, save: afterSave, keywords: `post exit script backup after close ${LAUNCH_COMMAND_VARIABLE_KEYWORDS}` },
]);
</script>

<template>
  <SettingsGroup id="launch-commands" title="Launch commands" :summary="summary.text" :attention="summary.attention" data-keywords="launch commands script before after host">
    <template #description>{{ LAUNCH_COMMAND_HELP.everyGame }}</template>
    <template #actions><SettingsHelpLink page="Launching-Games" anchor="launch-commands" /></template>
    <div v-if="underReview" data-settings-review data-settings-context data-settings-row="launch-commands-review" data-settings-bound v-show="settingsRowVisible('launch-commands-review')"
      class="ui-callout launch-commands-review" role="alert" data-testid="settings-launch-commands-review">
      <p class="text-sm font-medium" style="color: var(--text-primary)">These commands came from a backup</p>
      <p class="text-xs" style="color: var(--text-secondary)">No game starts until you allow or clear them. Read them first: they run on this computer.</p>
      <div class="flex flex-wrap gap-2 pt-1">
        <button type="button" class="ui-card-btn" :disabled="reviewBusy" data-testid="settings-launch-commands-allow" aria-label="Allow the launch commands" @click="decide('allow')">Allow</button>
        <button type="button" class="ui-card-btn" :disabled="reviewBusy" data-testid="settings-launch-commands-clear" aria-label="Clear the launch commands" @click="decide('clear')">Clear</button>
      </div>
    </div>
    <SettingRow v-for="row in rows" :key="row.key" :data-settings-row="row.row" data-settings-bound :data-keywords="row.keywords"
      v-show="settingsRowVisible(row.row)" layout="stacked" :label="row.label" :control-id="`settings-${row.key}`"
      :help="row.help"
      :save-state="row.save.state.value" :save-error="row.save.error.value" :save-retry="row.save.retry.value">
      <input
        :id="`settings-${row.key}`"
        v-model="row.model.value"
        type="text"
        class="settings-input w-full font-mono"
        :maxlength="LAUNCH_COMMAND_MAX + 100"
        :placeholder="launchCommandExample(row.key, windows)"
        autocomplete="off"
        spellcheck="false"
        :disabled="!loaded"
        :aria-invalid="row.save.state.value === 'error' ? 'true' : undefined"
        :data-testid="`settings-${row.key}`"
        :data-readiness-target="row.key === reviewTarget ? '' : undefined"
        @blur="void row.save.commit()"
        @keydown.enter.prevent="void row.save.commit()"
      />
    </SettingRow>
    <div data-settings-row="launch-commands-variables" data-settings-bound data-keywords="variables environment placeholders"
      v-show="settingsRowVisible('launch-commands-variables')" class="settings-row-attached">
      <LaunchCommandVariables />
    </div>
  </SettingsGroup>
</template>

<style scoped>
.launch-commands-review { display: block; border-color: var(--warning-border); background: var(--warning-bg); }
</style>
