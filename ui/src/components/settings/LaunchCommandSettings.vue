<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// Settings → Running games → Launch commands: the Before launch and After
// exit commands for every game. Each saves on blur. Commands that an import
// set wait for review: a banner offers Allow and Clear.
import { computed, onMounted, ref } from "vue";
import SettingRow from "./SettingRow.vue";
import SettingsGroup from "./SettingsGroup.vue";
import SettingsHelpLink from "./SettingsHelpLink.vue";
import { useFieldAutosave } from "../../composables/useFieldAutosave";
import { api } from "../../services/api";
import { LAUNCH_COMMAND_HELP, LAUNCH_COMMAND_MAX, launchCommandError } from "../../utils/launchCommands";
import { useSettingsRowVisibility } from "../../utils/settingsVisibility";
import { errorReason, notifyError } from "../../utils/toast";

const props = defineProps<{ windows: boolean }>();

type CommandKey = "pre_launch_command" | "post_exit_command";
const settingsRowVisible = useSettingsRowVisibility();
const loaded = ref(false);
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

const load = async () => {
  const settings = await api.getSettings();
  if (!settings) return;
  before.value = settings.pre_launch_command || "";
  after.value = settings.post_exit_command || "";
  beforeSave.resetSaved(before.value);
  afterSave.resetSaved(after.value);
  review.value = !!settings.launch_commands_review;
  loaded.value = true;
};
onMounted(() => { void load(); });

const underReview = computed(() => review.value && !!(before.value.trim() || after.value.trim()));

const summary = computed(() => {
  if (!loaded.value) return "Loading…";
  if (before.value.trim()) return after.value.trim() ? "Before and after" : "Before launch";
  return after.value.trim() ? "After exit" : "None set";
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
  } catch (error) {
    notifyError(errorReason(error), action === "allow" ? "Could not allow the commands" : "Could not clear the commands");
  } finally {
    reviewBusy.value = false;
  }
};

const rows = computed(() => [
  { key: "pre_launch_command" as const, row: "launch-commands-before", label: "Before launch", help: "Runs before each game starts. If it fails, the game does not start.", model: before, save: beforeSave, keywords: "pre launch script mount before start" },
  { key: "post_exit_command" as const, row: "launch-commands-after", label: "After exit", help: "Runs after each game closes, also after Stop.", model: after, save: afterSave, keywords: "post exit script backup after close" },
]);
</script>

<template>
  <SettingsGroup id="launch-commands" title="Launch commands" :summary="summary" data-keywords="launch commands script before after host">
    <template #description>{{ LAUNCH_COMMAND_HELP }} A game's own commands are on its Launch tab: Before runs after this one, After runs before this one.</template>
    <template #actions><SettingsHelpLink page="Launching-Games" anchor="launch-commands" /></template>
    <div v-if="underReview" data-settings-review data-settings-context data-settings-row="launch-commands-review" data-settings-bound v-show="settingsRowVisible('launch-commands-review')"
      class="launch-commands-review" role="alert" data-testid="settings-launch-commands-review">
      <p class="text-sm font-medium" style="color: var(--text-primary)">These commands came from a backup</p>
      <p class="text-xs" style="color: var(--text-secondary)">No game starts until you allow or clear them. Read them first: they run on this computer.</p>
      <div class="flex flex-wrap gap-2 pt-1">
        <button type="button" class="ui-card-btn" :disabled="reviewBusy" data-testid="settings-launch-commands-allow" @click="decide('allow')">Allow</button>
        <button type="button" class="ui-card-btn" :disabled="reviewBusy" data-testid="settings-launch-commands-clear" @click="decide('clear')">Clear</button>
      </div>
    </div>
    <SettingRow v-for="row in rows" :key="row.key" :data-settings-row="row.row" data-settings-bound :data-keywords="row.keywords"
      v-show="settingsRowVisible(row.row)" layout="stacked" :label="row.label" :control-id="`settings-${row.key}`"
      :help-id="`settings-${row.key}-help`" :help="row.help"
      :save-state="row.save.state.value" :save-error="row.save.error.value">
      <input
        :id="`settings-${row.key}`"
        v-model="row.model.value"
        type="text"
        class="settings-input w-full font-mono"
        :maxlength="LAUNCH_COMMAND_MAX + 100"
        autocomplete="off"
        spellcheck="false"
        :disabled="!loaded"
        :aria-describedby="`settings-${row.key}-help`"
        :aria-invalid="row.save.state.value === 'error' ? 'true' : undefined"
        :data-testid="`settings-${row.key}`"
        @blur="void row.save.commit()"
        @keydown.enter.prevent="void row.save.commit()"
      />
    </SettingRow>
  </SettingsGroup>
</template>

<style scoped>
.launch-commands-review {
  border: 1px solid var(--warning-border);
  background: var(--warning-bg);
  border-radius: 0.5rem;
  padding: 0.75rem;
}
</style>
