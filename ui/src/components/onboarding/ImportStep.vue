<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Build your library: each choice ends setup and opens the ordinary
     workflow (the overlay stores completion first, then hands off once). -->
<script setup lang="ts">
import { computed, type Component } from "vue";
import {
  IconCompass,
  IconFileImport,
  IconFolderPlus,
  IconFolderSearch,
  IconLayoutGrid,
  IconPlus,
} from "@tabler/icons-vue";
import { useOnboarding, type LibraryAction } from "../../composables/useOnboarding";
import { libraryActions, type LibraryActionId } from "../../utils/onboarding";
import StepShell from "./StepShell.vue";

const onboarding = useOnboarding();
const emit = defineEmits<{ choose: [action: LibraryAction] }>();

const ICONS: Record<LibraryActionId, Component> = {
  scan: IconFolderSearch,
  add: IconPlus,
  external: IconFileImport,
  discover: IconCompass,
  empty: IconLayoutGrid,
};

const actions = computed(() => libraryActions({ catalogEnabled: onboarding.catalogEnabled.value }));
</script>

<template>
  <StepShell
    :icon="IconFolderPlus"
    title="Build your library"
    lead="Choose how to add your first games. Setup ends and the choice opens as usual, so you can cancel it there."
  >
    <ul class="library-actions" aria-label="Ways to add games">
      <li v-for="(action, index) in actions" :key="action.id">
        <button
          type="button"
          class="library-action"
          :class="{ 'library-action--primary': index === 0 }"
          :disabled="!action.available || onboarding.busy.value"
          :aria-describedby="`onboarding-action-${action.id}-detail`"
          :data-controller-primary="index === 0 ? '' : undefined"
          :data-testid="`onboarding-action-${action.id}`"
          @click="emit('choose', action)"
        >
          <component :is="ICONS[action.id]" class="library-action-icon" aria-hidden="true" />
          <span class="library-action-text">
            <span class="library-action-label">{{ action.label }}</span>
            <span :id="`onboarding-action-${action.id}-detail`" class="library-action-detail">
              {{ action.available ? action.detail : action.note }}
            </span>
          </span>
        </button>
      </li>
    </ul>
    <p class="library-later" data-testid="onboarding-extension-later">
      The browser extension is optional. You can pair it at any time on the Extension page.
    </p>
  </StepShell>
</template>

<style scoped>
.library-actions {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 0.625rem;
}

.library-action {
  display: flex;
  align-items: flex-start;
  gap: 0.875rem;
  width: 100%;
  text-align: left;
  padding: 0.875rem 1rem;
  border-radius: var(--radius-xl);
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-primary);
  cursor: pointer;
  transition: border-color 120ms ease, background-color 120ms ease;
}

.library-action:hover:not(:disabled),
.library-action:focus-visible {
  border-color: var(--brand);
  background: var(--bg-raised);
}

.library-action:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}

.library-action:disabled {
  cursor: not-allowed;
  opacity: 0.65;
}

.library-action--primary {
  border-color: color-mix(in srgb, var(--brand) 55%, var(--border));
}

.library-action-icon {
  width: 1.375rem;
  height: 1.375rem;
  flex-shrink: 0;
  margin-top: 0.0625rem;
  color: var(--brand-text);
}

.library-action-text {
  display: flex;
  flex-direction: column;
  gap: 0.125rem;
  min-width: 0;
}

.library-action-label {
  font-weight: 650;
  font-size: 0.875rem;
}

.library-action-detail {
  font-size: 0.8125rem;
  line-height: 1.45;
  color: var(--text-secondary);
}

.library-later {
  font-size: 0.8125rem;
  color: var(--text-secondary);
}

@media (prefers-reduced-motion: reduce) {
  .library-action {
    transition: none;
  }
}
</style>
