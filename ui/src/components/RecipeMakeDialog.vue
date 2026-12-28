<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- "Make a recipe": pick mods of this game, a name and notes, and whether
     the game files the mods replace become required files. -->
<script setup lang="ts">
import { computed, nextTick, onMounted, ref, useTemplateRef } from "vue";
import { IconListCheck } from "@tabler/icons-vue";
import { t } from "../i18n";
import type { GameMod } from "../services/api";
import { useModalKeyboard } from "../utils/modalKeyboard";

const props = defineProps<{
  mods: GameMod[];
  saving: boolean;
  error: string;
}>();

const emit = defineEmits<{
  cancel: [];
  make: [options: { mod_ids: string[]; name: string; notes: string; require_replaced: boolean }];
}>();

const dialog = useTemplateRef<HTMLElement>("dialog");
const nameInput = useTemplateRef<HTMLInputElement>("nameInput");
const chosen = ref<string[]>(props.mods.filter((mod) => mod.enabled).map((mod) => mod.id));
const name = ref("");
const notes = ref("");
const requireReplaced = ref(false);
const MAX_PIECES = 20;
const canMake = computed(
  () => !props.saving && chosen.value.length > 0 && chosen.value.length <= MAX_PIECES && name.value.trim() !== "",
);

const cancel = () => {
  if (!props.saving) emit("cancel");
};
useModalKeyboard(dialog, () => true, cancel);
onMounted(async () => {
  await nextTick();
  nameInput.value?.focus();
});

const make = () => {
  if (!canMake.value) return;
  const order = props.mods.map((mod) => mod.id).filter((id) => chosen.value.includes(id));
  emit("make", { mod_ids: order, name: name.value.trim(), notes: notes.value.trim(), require_replaced: requireReplaced.value });
};
</script>

<template>
  <Teleport to="body">
    <div class="fixed inset-0 z-[150] flex items-center justify-center p-4">
      <div class="absolute inset-0 bg-black/85" @click="cancel"></div>
      <section
        ref="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="recipe-make-title"
        tabindex="-1"
        class="recipe-dialog w-full max-w-lg rounded-2xl relative overflow-hidden flex flex-col max-h-[calc(var(--app-vh)*0.9)] outline-none"
        data-testid="recipe-make-dialog"
        data-controller-scroll
      >
        <div class="px-6 pt-6 pb-5 overflow-y-auto min-h-0 space-y-4">
          <h3 id="recipe-make-title" class="ui-dialog-title flex items-center gap-2" style="color: var(--text-primary)">
            <IconListCheck class="w-5 h-5" aria-hidden="true" />
            {{ t("tools.recipes.make_a_recipe") }}
          </h3>
          <p class="text-xs" style="color: var(--text-muted)">
            {{ t("tools.recipes.recipe_names_the_mod_files") }}
          </p>
          <div class="space-y-1">
            <label for="recipe-make-name" class="block text-xs font-medium" style="color: var(--text-secondary)">{{ t("tools.recipes.name") }}</label>
            <input id="recipe-make-name" ref="nameInput" v-model="name" class="settings-input w-full" maxlength="200" data-testid="recipe-make-name" />
          </div>
          <div class="space-y-1">
            <label for="recipe-make-notes" class="block text-xs font-medium" style="color: var(--text-secondary)">{{ t("tools.recipes.notes") }}</label>
            <textarea id="recipe-make-notes" v-model="notes" class="settings-input w-full" rows="3" maxlength="4000"></textarea>
          </div>
          <fieldset class="space-y-1.5">
            <legend class="text-xs font-medium mb-1" style="color: var(--text-secondary)">{{ t("tools.recipes.mods_in_list_order") }}</legend>
            <label v-for="mod in mods" :key="mod.id" class="flex items-center gap-2 text-sm cursor-pointer" style="color: var(--text-primary)">
              <input v-model="chosen" type="checkbox" :value="mod.id" :data-testid="`recipe-make-mod-${mod.id}`" />
              <span class="truncate">{{ mod.name }}</span>
              <span v-if="mod.has_source_hash === false" class="text-xs shrink-0" style="color: var(--text-muted)">{{ t("tools.recipes.no_checksum") }}</span>
            </label>
          </fieldset>
          <p v-if="chosen.length > MAX_PIECES" class="save-status-error" role="alert">{{ t("tools.recipes.recipe_holds_at_most_mods", { max_pieces: MAX_PIECES }) }}</p>
          <label class="flex items-start gap-2 text-sm cursor-pointer" style="color: var(--text-primary)">
            <input v-model="requireReplaced" type="checkbox" class="mt-1" data-testid="recipe-make-require" />
            <span>
              {{ t("tools.recipes.require_replaced") }}
              <span class="block text-xs" style="color: var(--text-muted)">{{ t("tools.recipes.recipe_then_refuses_a_game") }}</span>
            </span>
          </label>
          <p v-if="error" class="save-status-error" role="alert">{{ error }}</p>
        </div>
        <div class="px-6 py-4 flex flex-wrap justify-end gap-3" style="border-top: 1px solid var(--border); background: var(--bg-inset)">
          <button type="button" class="ui-card-btn" :disabled="saving" @click="cancel">{{ t("common.button.cancel") }}</button>
          <button type="button" class="ui-card-btn ui-card-btn--primary" :disabled="!canMake" data-controller-primary data-testid="recipe-make-save" @click="make">
            {{ saving ? t("tools.recipes.saving") : t("tools.recipes.make_recipe") }}
          </button>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.recipe-dialog {
  background: var(--bg-surface);
  border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border));
  box-shadow: var(--shadow-modal);
}
</style>
