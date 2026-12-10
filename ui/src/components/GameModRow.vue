<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- One mod in the Mods tab: switch, name and "Made for" (autosave), notes,
     shared files, move up and down, drag handle and Remove. -->
<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { IconAlertCircle, IconArrowDown, IconArrowUp, IconGripVertical, IconTrash } from "@tabler/icons-vue";
import { api, type GameMod } from "../services/api";
import { useFieldAutosave } from "../composables/useFieldAutosave";
import { modNotes, modSizeText, shareSummaries, targetText } from "../utils/gameMods";
import FieldSaveFeedback from "./FieldSaveFeedback.vue";

const props = defineProps<{
  gameId: number;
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
  const result = await api.updateGameMod(props.gameId, props.mod.id, fields);
  if (result.success === false) throw new Error(result.error || "Could not save the mod.");
  emit("edited", { name: result.name ?? name.value, made_for: result.made_for ?? madeFor.value });
  return result;
};

const nameSave = useFieldAutosave({
  value: name,
  validate: (value) => (value.trim() ? undefined : "Enter a name."),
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
        class="mod-grip mt-1.5"
        :draggable="!locked"
        :aria-hidden="true"
        title="Drag to change the order"
        @dragstart="(event: DragEvent) => { event.dataTransfer?.setData('text/plain', mod.id); emit('dragstart', index); }"
      >
        <IconGripVertical class="w-4 h-4" />
      </span>
      <div class="min-w-0 flex-1 space-y-2">
        <div class="flex items-center gap-3">
          <label :for="nameId" class="sr-only">Mod name</label>
          <input
            :id="nameId"
            v-model="name"
            class="settings-input mod-name-input flex-1 min-w-0 !py-1.5 text-sm font-medium"
            maxlength="200"
            @blur="nameSave.commit"
            @keydown.enter.prevent="nameSave.commit"
          />
          <label class="relative inline-flex items-center shrink-0" :class="locked ? 'cursor-not-allowed' : 'cursor-pointer'">
            <input
              :id="switchId"
              type="checkbox"
              role="switch"
              class="sr-only peer"
              :checked="mod.enabled"
              :disabled="locked"
              :aria-label="`${mod.enabled ? 'Turn off' : 'Turn on'} ${mod.name}`"
              :data-controller-primary="index === 0 && !locked ? '' : undefined"
              @change="emit('toggle', ($event.target as HTMLInputElement).checked)"
            />
            <span class="ui-toggle"></span>
          </label>
        </div>
        <FieldSaveFeedback v-if="nameSave.state.value !== 'idle'" :state="nameSave.state.value" :error="nameSave.error.value" />
        <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs" style="color: var(--text-muted)">
          <span class="inline-flex items-center gap-2">
            <label :for="madeForId">Made for</label>
            <input
              :id="madeForId"
              v-model="madeFor"
              class="settings-input !w-24 !py-1 !text-xs"
              placeholder="Version"
              maxlength="60"
              @blur="madeForSave.commit"
              @keydown.enter.prevent="madeForSave.commit"
            />
          </span>
          <span>{{ modSizeText(mod) }}</span>
          <span>{{ targetText(mod.target) }}</span>
          <span v-if="mod.recipe" data-testid="mod-recipe-name">From recipe: {{ mod.recipe.name }}</span>
        </div>
        <FieldSaveFeedback v-if="madeForSave.state.value !== 'idle'" :state="madeForSave.state.value" :error="madeForSave.error.value" />
        <ul v-if="notes.length" class="space-y-0.5">
          <li
            v-for="note in notes"
            :key="note.kind"
            class="mod-note text-xs"
            :class="`mod-note--${note.kind}`"
          >
            <details v-if="note.kind === 'changed' && mod.note?.changed.length">
              <summary class="cursor-pointer">{{ note.text }}</summary>
              <ul class="mt-1 ml-4 font-mono text-[0.6875rem] break-all">
                <li v-for="path in mod.note.changed" :key="path">{{ path }}</li>
              </ul>
            </details>
            <span v-else>{{ note.text }}</span>
          </li>
        </ul>
        <details v-for="(share, shareIndex) in mod.shares" :key="share.id" class="mod-share text-xs">
          <summary class="cursor-pointer">{{ shares[shareIndex] }}</summary>
          <ul class="mt-1 ml-4 font-mono text-[0.6875rem] break-all" style="color: var(--text-muted)">
            <li v-for="path in share.paths" :key="path">{{ path }}</li>
            <li v-if="share.count > share.paths.length">…and {{ share.count - share.paths.length }} more</li>
          </ul>
        </details>
        <p v-if="error" class="save-status-error" role="alert">
          <IconAlertCircle class="w-3.5 h-3.5 shrink-0 mt-px" aria-hidden="true" />
          <span>{{ error }}</span>
        </p>
        <p v-else-if="pending" class="text-xs" style="color: var(--text-secondary)" role="status">Working…</p>
      </div>
      <div class="flex flex-col gap-1 shrink-0">
        <button
          type="button"
          class="mod-icon-btn"
          :disabled="locked || index === 0"
          :aria-label="`Move ${mod.name} up`"
          title="Move up"
          @click="emit('move', -1)"
        >
          <IconArrowUp class="w-4 h-4" />
        </button>
        <button
          type="button"
          class="mod-icon-btn"
          :disabled="locked || index === count - 1"
          :aria-label="`Move ${mod.name} down`"
          title="Move down"
          @click="emit('move', 1)"
        >
          <IconArrowDown class="w-4 h-4" />
        </button>
        <button
          type="button"
          class="mod-icon-btn mod-icon-btn--danger"
          :disabled="locked"
          :aria-label="`Remove ${mod.name}`"
          title="Remove"
          @click="emit('remove')"
        >
          <IconTrash class="w-4 h-4" />
        </button>
      </div>
    </div>
  </li>
</template>

<style scoped>
.mod-row {
  background: var(--bg-inset);
  border: 1px solid var(--border);
}
.mod-row--on { border-color: var(--brand); }
.mod-row--drag { box-shadow: 0 0 0 2px var(--brand-glow); }
.mod-grip {
  color: var(--text-muted);
  cursor: grab;
}
.mod-grip[draggable="false"] { cursor: not-allowed; opacity: 0.5; }
.mod-note { color: var(--text-secondary); }
.mod-note--update,
.mod-note--changed { color: var(--warning-text, var(--text-primary)); }
.mod-share { color: var(--text-secondary); }
.mod-icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 1.75rem;
  height: 1.75rem;
  border-radius: 0.375rem;
  border: 1px solid var(--border);
  background: var(--bg-overlay);
  color: var(--text-secondary);
}
.mod-icon-btn:hover:not(:disabled) { color: var(--text-primary); background: var(--border-hover); }
.mod-icon-btn:disabled { opacity: 0.4; cursor: not-allowed; }
.mod-icon-btn--danger:hover:not(:disabled) { color: var(--danger-text); background: var(--danger-bg); }
.mod-icon-btn:focus-visible { outline: none; box-shadow: 0 0 0 3px var(--brand-glow); }
</style>
