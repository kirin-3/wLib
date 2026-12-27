<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { IconArrowRight, IconFolderPlus, IconWorld } from "@tabler/icons-vue";
import AppLogo from "../AppLogo.vue";
import { useOnboarding } from "../../composables/useOnboarding";

const onboarding = useOnboarding();
// The overlay runs Skip, so a failed save shows its retry there.
const emit = defineEmits<{ skip: [] }>();

const previewChips = [
  { id: "catalog", label: "Information sources", icon: IconWorld },
  { id: "import", label: "Build your library", icon: IconFolderPlus },
];
</script>

<template>
  <div class="welcome-step">
    <div class="welcome-hero">
      <div class="welcome-logo-wrap" aria-hidden="true">
        <AppLogo class="welcome-logo" />
      </div>

      <h2 id="onboarding-step-title" tabindex="-1" class="welcome-title">
        Welcome to wLib
      </h2>

      <p class="welcome-lead">
        Choose where wLib gets game information, then add your first games.
        It takes two short steps.
      </p>

      <ul class="welcome-chips" aria-label="What setup covers">
        <li v-for="chip in previewChips" :key="chip.id" class="welcome-chip">
          <component :is="chip.icon" class="welcome-chip-icon" aria-hidden="true" />
          <span>{{ chip.label }}</span>
        </li>
      </ul>

      <div class="welcome-actions">
        <button
          type="button"
          class="ui-card-btn ui-card-btn--primary welcome-start-btn"
          data-controller-primary
          :disabled="onboarding.busy.value"
          @click="onboarding.next()"
        >
          <span>Get started</span>
          <IconArrowRight class="w-4 h-4 shrink-0" aria-hidden="true" />
        </button>

        <button
          type="button"
          class="ui-card-btn ui-card-btn--link welcome-skip-btn"
          :disabled="onboarding.busy.value"
          @click="emit('skip')"
        >
          Skip setup
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.welcome-step {
  min-height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 1.5rem 0.5rem;
}

.welcome-hero {
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  max-width: 34rem;
  width: 100%;
}

.welcome-logo-wrap {
  width: 6.25rem;
  height: 6.25rem;
  border-radius: var(--radius-2xl);
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--bg-raised);
  border: 1px solid color-mix(in srgb, var(--brand) 34%, var(--border));
  box-shadow: var(--shadow-brand);
  margin-bottom: 1.5rem;
  animation: welcome-icon-in 300ms ease-out both;
}

.welcome-logo {
  width: 5rem;
  height: 5rem;
  display: block;
}

@keyframes welcome-icon-in {
  from {
    opacity: 0;
    transform: scale(0.92);
  }
  to {
    opacity: 1;
    transform: scale(1);
  }
}

.motion-off .welcome-logo-wrap {
  animation: none;
}

@media (prefers-reduced-motion: reduce) {
  .welcome-logo-wrap {
    animation: none;
  }
}

.welcome-title {
  font-size: 1.875rem;
  line-height: 1.2;
  font-weight: 750;
  letter-spacing: -0.02em;
  color: var(--text-primary);
  text-wrap: balance;
  outline: none;
}

.welcome-lead {
  margin-top: 0.75rem;
  font-size: 1rem;
  line-height: 1.55;
  color: var(--text-secondary);
  text-wrap: pretty;
  max-width: 32rem;
}

.welcome-chips {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 0.5rem;
  list-style: none;
  margin: 1.5rem 0 0;
  padding: 0;
}

.welcome-chip {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  padding: 0.375rem 0.75rem;
  border-radius: var(--radius-full);
  background: var(--bg-raised);
  border: 1px solid var(--border);
  font-size: 0.8125rem;
  font-weight: 500;
  color: var(--text-primary);
}

.welcome-chip-icon {
  width: 0.95rem;
  height: 0.95rem;
  color: var(--brand-text);
  flex: 0 0 auto;
}

.welcome-actions {
  margin-top: 2rem;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.75rem;
}

.welcome-start-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.5rem;
  min-width: 12rem;
  padding: 0.65rem 1.5rem;
  font-size: 1rem;
  font-weight: 650;
}

.welcome-skip-btn {
  font-size: 0.8125rem;
  color: var(--text-secondary);
}
</style>
