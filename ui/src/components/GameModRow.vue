<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- One mod in the Mods tab: name, switch, move up and down and Remove in one row;
     a drag handle at the left; "Made for" (autosave), notes and shared files below. -->
<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { IconAlertCircle, IconArrowDown, IconArrowUp, IconChevronDown, IconGripVertical, IconTrash } from "@tabler/icons-vue";
import { api, type GameMod } from "../services/api";
import { useFieldAutosave } from "../composables/useFieldAutosave";
import { formatFixed, t } from "../i18n";
import { modNotes, modSizeText, shareSummaries, targetText } from "../utils/gameMods";
import FieldSaveFeedback from "./FieldSaveFeedback.vue";
import VersionText from "./VersionText.vue";

const props = defineProps<{
  gameId: number;
  targetId?: number | undefined;
  gameVersion: string;
  mod: GameMod;
  index: number;
  count: number;
  /** A mod job runs for this game: every control that changes files waits. */
  locked: boolean;
  /** This row's switch, move or remove is the running job. */
  pending: boolean;
  error: string;
}>();

const emit = defineEmits<{
  toggle: [enabled: boolean];
  move: [step: -1 | 1];
  remove: [];
  dragstart: [index: number];
  drop: [index: number];
  edited: [fields: { name: string; made_for: string }];
}>();

const name = ref(props.mod.name);
const madeFor = ref(props.mod.made_for);

const saveField = async (fields: { name?: string; made_for?: string }) => {
  const result = await api.updateGameMod(props.gameId, props.mod.id, fields, props.targetId);
  if (result.success === false) throw new Error(result.error || t("tools.mods.could_not_save_the_mod"));
  emit("edited", { name: result.name ?? name.value, made_for: result.made_for ?? madeFor.value });
  return result;
};

const nameSave = useFieldAutosave({
  value: name,
  validate: (value) => (value.trim() ? undefined : t("tools.mods.enter_a_name")),
  save: async (value) => (await saveField({ name: value })).name ?? value.trim(),
});
const madeForSave = useFieldAutosave({
  value: madeFor,
  save: async (value) => (await saveField({ made_for: value })).made_for ?? value.trim(),
});

watch(
  () => [props.mod.id, props.mod.name, props.mod.made_for] as const,
  ([, nextName, nextMadeFor]) => {
    if (nameSave.state.value !== "saving" && nameSave.state.value !== "error") {
      name.value = nextName;
      nameSave.resetSaved(nextName);
    }
    if (madeForSave.state.value !== "saving" && madeForSave.state.value !== "error") {
      madeFor.value = nextMadeFor;
      madeForSave.resetSaved(nextMadeFor);
    }
  },
);

const notes = computed(() => modNotes(props.mod, props.gameVersion));
const shares = computed(() => shareSummaries(props.mod));
const switchId = computed(() => `mod-switch-${props.mod.id}`);
const nameId = computed(() => `mod-name-${props.mod.id}`);
const madeForId = computed(() => `mod-made-for-${props.mod.id}`);
const dragOver = ref(false);

const onDrop = (event: DragEvent) => {
  event.preventDefault();
  dragOver.value = false;
  emit("drop", props.index);
};
</script>

<template>
  <li
    class="mod-row rounded-lg p-3"
    :class="{ 'mod-row--on': mod.enabled, 'mod-row--drag': dragOver }"
    :data-mod-id="mod.id"
    @dragover.prevent="dragOver = !locked"
    @dragleave="dragOver = false"
    @drop="onDrop"
  >
    <div class="flex items-start gap-2">
      <span
        class="mod-grip"
        :draggable="!locked"
        :aria-hidden="true"
        :title="t('tools.mods.drag_to_change_the_order')"
        @dragstart="(event: DragEvent) => { event.dataTransfer?.setData('text/plain', mod.id); emit('dragstart', index); }"
      >
        <IconGripVertical class="w-4 h-4" />
      </span>
      <div class="min-w-0 flex-1 space-y-2">
        <div class="flex items-center gap-3">
          <label :for="nameId" class="sr-only">{{ t("tools.mods.mod_name") }}</label>
          <input
            :id="nameId"
            v-model="name"
            class="settings-input mod-name-input mod-target flex-1 min-w-0 !py-1.5 text-sm font-medium"
            maxlength="200"
            @blur="nameSave.commit"
            @keydown.enter.prevent="nameSave.commit"
          />
          <label class="mod-target relative inline-flex items-center shrink-0" :class="locked ? 'cursor-not-allowed' : 'cursor-pointer'">
            <input
              :id="switchId"
              type="checkbox"
              role="switch"
              class="sr-only peer"
              :checked="mod.enabled"
              :disabled="locked"
              :aria-label="mod.enabled ? t('tools.mods.turn_off', { name: mod.name }) : t('tools.mods.turn_on', { name: mod.name })"
              :data-controller-primary="index === 0 && !locked ? '' : undefined"
              @change="emit('toggle', ($event.target as HTMLInputElement).checked)"
            />
            <span class="ui-toggle"></span>
          </label>
          <!-- Order and Remove sit in the same row as the name, so each button keeps a
               full-size target without making the row taller. -->
          <div class="mod-row-actions" role="group" :aria-label="t('tools.mods.order_and_remove', { mod: mod.name })">
            <button
              type="button"
              class="mod-icon-btn"
              :disabled="locked || index === 0"
              :aria-label="t('tools.mods.move_up', { mod: mod.name })"
              :title="t('common.button.move_up')"
              @click="emit('move', -1)"
            >
              <IconArrowUp class="w-4 h-4" />
            </button>
            <button
              type="button"
              class="mod-icon-btn"
              :disabled="locked || index === count - 1"
              :aria-label="t('tools.mods.move_down', { mod: mod.name })"
              :title="t('common.button.move_down')"
              @click="emit('move', 1)"
            >
              <IconArrowDown class="w-4 h-4" />
            </button>
            <button
              type="button"
              class="mod-icon-btn mod-icon-btn--danger"
              data-remove="mods"
              :disabled="locked"
              :aria-label="t('tools.mods.remove', { mod: mod.name })"
              :title="t('common.button.remove')"
              @click="emit('remove')"
            >
              <IconTrash class="w-4 h-4" />
            </button>
          </div>
        </div>
        <FieldSaveFeedback v-if="nameSave.state.value !== 'idle'" :state="nameSave.state.value" :error="nameSave.error.value" :retry="nameSave.retry.value" />
        <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs" style="color: var(--text-muted)">
          <span class="inline-flex items-center gap-2">
            <label :for="madeForId">{{ t("tools.mods.made") }}</label>
            <input
              :id="madeForId"
              v-model="madeFor"
              class="settings-input mod-target font-mono !w-24 !py-1 !text-xs"
              :placeholder="t('tools.mods.version')"
              maxlength="60"
              @blur="madeForSave.commit"
              @keydown.enter.prevent="madeForSave.commit"
            />
          </span>
          <span>{{ modSizeText(mod) }}</span>
          <span>{{ targetText(mod.target) }}</span>
          <span v-if="mod.recipe" data-testid="mod-recipe-name">{{ t("tools.mods.from_recipe", { recipe: mod.recipe.name }) }}</span>
        </div>
        <FieldSaveFeedback v-if="madeForSave.state.value !== 'idle'" :state="madeForSave.state.value" :error="madeForSave.error.value" :retry="madeForSave.retry.value" />
        <!-- Notes and shared files in one tight block: the 36px summaries already space the lines. -->
        <div v-if="notes.length || mod.shares.length" class="mod-extra">
          <ul v-if="notes.length">
            <li
              v-for="note in notes"
              :key="note.kind"
              class="mod-note text-xs"
              :class="`mod-note--${note.kind}`"
            >
              <details v-if="note.kind === 'changed' && mod.note?.changed.length">
                <summary class="mod-summary"><IconChevronDown class="mod-summary-chevron" aria-hidden="true" />{{ note.text }}</summary>
                <ul class="mt-1 ml-4 font-mono text-xs break-all">
                  <li v-for="path in mod.note.changed" :key="path">{{ path }}</li>
                </ul>
              </details>
              <VersionText v-else :text="note.text" :versions="[mod.made_for, gameVersion, mod.note?.from_version, mod.note?.to_version]" />
            </li>
          </ul>
          <details v-for="(share, shareIndex) in mod.shares" :key="share.id" class="mod-share text-xs">
            <summary class="mod-summary"><IconChevronDown class="mod-summary-chevron" aria-hidden="true" />{{ shares[shareIndex] }}</summary>
            <ul class="mt-1 ml-4 font-mono text-xs break-all" style="color: var(--text-muted)">
              <li v-for="path in share.paths" :key="path">{{ path }}</li>
              <li v-if="share.count > share.paths.length">{{ t("tools.mods.and_more", { number: formatFixed(share.count - share.paths.length) }) }}</li>
            </ul>
          </details>
        </div>
        <p v-if="error" class="save-status-error" role="alert">
          <IconAlertCircle class="w-3.5 h-3.5 shrink-0 mt-px" aria-hidden="true" />
          <span>{{ error }}</span>
        </p>
        <p v-else-if="pending" class="text-xs" style="color: var(--text-secondary)" role="status">{{ t("tools.mods.working") }}</p>
      </div>
    </div>
  </li>
</template>

<style scoped>
.mod-row {
  background: var(--bg-inset);
  border: 1px solid var(--border);
}
/* A quiet accent edge: the switch already says "on", and a full accent border
   on every row read as a focus ring. */
.mod-row--on { border-color: color-mix(in srgb, var(--brand) 45%, var(--border)); }
.mod-row--drag { box-shadow: 0 0 0 2px var(--focus-ring); }
.mod-grip {
  color: var(--text-muted);
  cursor: grab;
}
/* Locked order: the grip is decorative (aria-hidden), so it only steps down to the edge color. */
.mod-grip[draggable="false"] { cursor: not-allowed; color: var(--border-hover); }
.mod-note { color: var(--text-secondary); }
.mod-note--update,
.mod-note--changed { color: var(--warning-text, var(--text-primary)); }
.mod-share { color: var(--text-secondary); }
/* 36px targets, 44px on coarse pointers and in TV mode (from --detail-target). */
.mod-target { min-height: var(--detail-target, 2.25rem); }
.mod-grip {
  display: inline-flex;
  align-items: center;
  height: var(--detail-target, 2.25rem);
}
.mod-row-actions {
  display: inline-flex;
  flex-shrink: 0;
  gap: 0.25rem;
}
.mod-extra { display: flex; flex-direction: column; }
.mod-summary {
  display: flex;
  align-items: center;
  min-height: var(--detail-target, 2.25rem);
  cursor: pointer;
}
.mod-summary { gap: 0.375rem; list-style: none; border-radius: var(--radius-md); }
.mod-summary::-webkit-details-marker { display: none; }
.mod-summary:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
/* The same chevron as the Integrations and Advanced disclosures. */
.mod-summary-chevron {
  width: 0.875rem;
  height: 0.875rem;
  flex-shrink: 0;
  transform: rotate(-90deg);
  transition: transform 0.15s ease;
}
details[open] > .mod-summary .mod-summary-chevron { transform: none; }
@media (prefers-reduced-motion: reduce) { .mod-summary-chevron { transition: none; } }
.mod-icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: var(--detail-target, 2.25rem);
  height: var(--detail-target, 2.25rem);
  border-radius: var(--radius-md);
  border: 1px solid var(--border);
  background: var(--bg-overlay);
  color: var(--text-secondary);
}
.mod-icon-btn:hover:not(:disabled) { color: var(--text-primary); background: var(--border-hover); }
.mod-icon-btn:disabled { background: var(--bg-raised); color: var(--text-muted); outline: 1px dashed var(--border-hover); outline-offset: -1px; cursor: not-allowed; }
.mod-icon-btn--danger:hover:not(:disabled) { color: var(--danger-text); background: var(--danger-bg); }
.mod-icon-btn:focus-visible { outline: none; box-shadow: 0 0 0 3px var(--focus-ring); }
</style>
