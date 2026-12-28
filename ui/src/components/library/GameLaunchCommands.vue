<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// Game Detail → Launch: the game's Before launch and After exit commands.
// Each saves on blur and shows its save state next to it. Commands that an
// import set wait for review: a banner offers Allow and Clear.
import { computed, ref, useId, watch } from "vue";
import FieldSaveFeedback from "../FieldSaveFeedback.vue";
import LaunchCommandVariables from "../LaunchCommandVariables.vue";
import { useFieldAutosave } from "../../composables/useFieldAutosave";
import { gamesStore } from "../../composables/useGamesStore";
import { t } from "../../i18n";
import { api, type GameRecord } from "../../services/api";
import { LAUNCH_COMMAND_HELP, LAUNCH_COMMAND_MAX, launchCommandError, launchCommandExample } from "../../utils/launchCommands";
import { errorReason, notifyError } from "../../utils/toast";
import TText from "../TText.vue";

const props = defineProps<{
  game: GameRecord;
  windows: boolean;
}>();
const emit = defineEmits<{ settings: [] }>();

type CommandField = "pre_launch_command" | "post_exit_command";
const id = useId();
const before = ref(props.game.pre_launch_command || "");
const after = ref(props.game.post_exit_command || "");
const reviewBusy = ref(false);

const saveField = async (field: CommandField, value: string): Promise<string> => {
  const line = value.trim();
  const result = await api.updateGame(props.game.id, { [field]: line });
  if (!result.success) throw new Error(result.error || t("game.commands.could_not_save"));
  gamesStore.patch(props.game.id, { [field]: line, launch_commands_review: 0 });
  return line;
};
const beforeSave = useFieldAutosave({
  value: before,
  validate: (value) => launchCommandError(value, props.windows) || undefined,
  save: (value) => saveField("pre_launch_command", value),
});
const afterSave = useFieldAutosave({
  value: after,
  validate: (value) => launchCommandError(value, props.windows) || undefined,
  save: (value) => saveField("post_exit_command", value),
});

const focused = ref<"" | CommandField>("");
watch(
  () => [props.game.id, props.game.pre_launch_command || "", props.game.post_exit_command || ""] as const,
  ([, nextBefore, nextAfter], previous) => {
    const otherGame = previous?.[0] !== props.game.id;
    if (otherGame || focused.value !== "pre_launch_command") {
      before.value = nextBefore;
      beforeSave.resetSaved(nextBefore);
    }
    if (otherGame || focused.value !== "post_exit_command") {
      after.value = nextAfter;
      afterSave.resetSaved(nextAfter);
    }
  },
);

const underReview = computed(() =>
  !!props.game.launch_commands_review && !!((props.game.pre_launch_command || "").trim() || (props.game.post_exit_command || "").trim()),
);

const review = async (action: "allow" | "clear") => {
  if (reviewBusy.value) return;
  reviewBusy.value = true;
  try {
    const result = action === "allow"
      ? await api.allowLaunchCommands(props.game.id)
      : await api.clearLaunchCommands(props.game.id);
    if (!result.success) throw new Error(result.error || t("game.commands.could_not_save"));
    gamesStore.patch(props.game.id, action === "allow"
      ? { launch_commands_review: 0 }
      : { launch_commands_review: 0, pre_launch_command: "", post_exit_command: "" });
  } catch (error) {
    notifyError(errorReason(error), action === "allow" ? t("game.commands.could_not_allow_the_commands") : t("game.commands.could_not_clear_the_commands"));
  } finally {
    reviewBusy.value = false;
  }
};

const fields = computed(() => [
  { key: "pre_launch_command" as const, label: t("game.commands.before_launch"), model: before, save: beforeSave },
  { key: "post_exit_command" as const, label: t("game.commands.after_exit"), model: after, save: afterSave },
]);
</script>

<template>
  <div class="space-y-3" data-testid="game-launch-commands">
    <div v-if="underReview" class="launch-commands-review" role="alert" data-testid="launch-commands-review">
      <p class="text-sm font-medium" style="color: var(--text-primary)">{{ t("game.commands.these_commands_came") }}</p>
      <p class="text-xs" style="color: var(--text-secondary)">{{ t("game.commands.they_do_not_run") }}</p>
      <div class="flex flex-wrap gap-2 pt-1">
        <button type="button" class="ui-card-btn" :disabled="reviewBusy" data-testid="launch-commands-allow" @click="review('allow')">{{ t("game.commands.allow") }}</button>
        <button type="button" class="ui-card-btn" :disabled="reviewBusy" data-testid="launch-commands-clear" @click="review('clear')">{{ t("common.button.clear") }}</button>
      </div>
    </div>
    <div v-for="field in fields" :key="field.key">
      <label :for="`${id}-${field.key}`" class="settings-field-label mb-1">{{ field.label }}</label>
      <input
        :id="`${id}-${field.key}`"
        v-model="field.model.value"
        type="text"
        class="settings-input w-full font-mono"
        :maxlength="LAUNCH_COMMAND_MAX + 100"
        :placeholder="launchCommandExample(field.key, windows)"
        autocomplete="off"
        spellcheck="false"
        :aria-describedby="`${id}-help`"
        :aria-invalid="field.save.state.value === 'error' ? 'true' : undefined"
        :data-testid="`launch-command-${field.key}`"
        @focus="focused = field.key"
        @blur="focused = ''; void field.save.commit()"
        @keydown.enter.prevent="void field.save.commit()"
      />
      <FieldSaveFeedback :state="field.save.state.value" :error="field.save.error.value" :retry="field.save.retry.value" />
    </div>
    <p :id="`${id}-help`" class="text-xs" style="color: var(--text-secondary)">
      <TText name="game.commands.commands_for_every_game" :values="{ one_game: LAUNCH_COMMAND_HELP.oneGame }"><template #button="{ text }"><button type="button" class="underline" style="color: var(--brand-text)" @click="emit('settings')">{{ text }}</button></template></TText>
    </p>
    <LaunchCommandVariables />
  </div>
</template>

<style scoped>
.launch-commands-review {
  border: 1px solid var(--warning-border);
  background: var(--warning-bg);
  border-radius: var(--radius-lg);
  padding: 0.75rem;
}
</style>
