<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// The name field of a saved search, for "Save search" and Rename. `submit`
// returns the error to show, or "" when there is none; the parent closes the
// field. Escape cancels (a controller's B: DiscoverView.vue).
import { nextTick, onMounted, ref, useId, useTemplateRef } from "vue";
import { usePageHold } from "../../composables/usePageResume";
import { t } from "../../i18n";
import { controllerFocusText } from "../../utils/controllerActions";

const props = defineProps<{
  label: string;
  /** The name that is there at first. */
  name?: string | undefined;
  submit: (name: string) => Promise<string>;
}>();
const emit = defineEmits<{ cancel: [] }>();

// The page must not be unloaded under an open field, also before typing.
usePageHold(() => "a saved search is being named");

const id = useId();
const input = useTemplateRef<HTMLInputElement>("input");
const text = ref(props.name ?? "");
const error = ref("");
let saving = false;

async function save(): Promise<void> {
  if (saving) return;
  saving = true;
  try {
    const problem = await props.submit(text.value);
    error.value = "";
    // Empty first, so the same error is read out again.
    await nextTick();
    error.value = problem;
    if (problem) input.value?.focus();
  } finally {
    saving = false;
  }
}

onMounted(() => {
  if (!input.value) return;
  controllerFocusText(input.value);
  input.value.select();
});
</script>

<template>
  <form class="search-name" @submit.prevent="save" @keydown.esc.stop.prevent="emit('cancel')">
    <input
      ref="input"
      v-model="text"
      type="text"
      autocomplete="off"
      class="search-name-input"
      :aria-label="label"
      :placeholder="label"
      :aria-invalid="!!error || undefined"
      :aria-describedby="error ? id : undefined"
    />
    <button type="submit" class="search-name-btn search-name-btn--primary">{{ t("common.button.save") }}</button>
    <button type="button" class="search-name-btn" @click="emit('cancel')">{{ t("common.button.cancel") }}</button>
    <span v-if="error" :id="id" role="alert" class="search-name-error">{{ error }}</span>
  </form>
</template>

<style scoped>
.search-name {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.375rem;
  flex-shrink: 0;
  max-width: 100%;
}
/* The same fill, edge and focus ring as .discover-input. */
.search-name-input {
  width: 12rem;
  min-width: 0;
  min-height: 2.25rem;
  padding: 0.25rem 0.75rem;
  border: 1px solid var(--border-control);
  border-radius: var(--radius-lg);
  background: var(--bg-raised);
  color: var(--text-primary);
  font-size: 0.8125rem;
}
.search-name-input::placeholder {
  color: var(--text-placeholder);
  opacity: 1;
}
.search-name-input:focus {
  outline: none;
  border-color: var(--brand);
  box-shadow: 0 0 0 1px var(--brand);
}
.search-name-input[aria-invalid="true"] {
  border-color: var(--danger-text);
}
.search-name-btn {
  min-height: 2.25rem;
  padding: 0.25rem 0.75rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 0.8125rem;
  font-weight: 600;
}
.search-name-btn:hover {
  background: var(--bg-overlay);
}
.search-name-btn--primary,
.search-name-btn--primary:hover {
  border-color: transparent;
  background: var(--brand);
  color: var(--on-brand);
}
.search-name-btn--primary:hover {
  filter: brightness(1.08);
}
.search-name-btn:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.search-name-error {
  flex-basis: 100%;
  color: var(--danger-text);
  font-size: 0.75rem;
  white-space: normal;
}
@media (pointer: coarse) {
  .search-name-input,
  .search-name-btn {
    min-height: 2.75rem;
  }
}
</style>
