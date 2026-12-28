<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed } from "vue";
import { IconArrowRight, IconFolderPlus, IconWorld } from "@tabler/icons-vue";
import AppLogo from "../AppLogo.vue";
import girl from "../../assets/girl.webp";
import { useOnboarding } from "../../composables/useOnboarding";
import { t } from "../../i18n";
import { stylePreference } from "../../utils/stylePreference";

const onboarding = useOnboarding();
// New style: the girl of wlib.app on a stage in the accent color, the text on a slab with a slanted edge.
const drawn = computed(() => stylePreference.value === "ink");
// The overlay runs Skip, so a failed save shows its retry there.
const emit = defineEmits<{ skip: [] }>();

const previewChips = [
  { id: "catalog", label: t("setup.welcome.information_sources"), icon: IconWorld },
  { id: "import", label: t("setup.welcome.build_your_library"), icon: IconFolderPlus },
];
</script>

<template>
  <div class="welcome-step" :class="{ 'welcome-step--drawn': drawn }">
    <div v-if="drawn" class="welcome-stage" aria-hidden="true">
      <AppLogo word class="welcome-word" />
      <img :src="girl" alt="" width="1200" height="676" class="welcome-girl" />
    </div>
    <div class="welcome-hero">
      <div v-if="!drawn" class="welcome-logo-wrap" aria-hidden="true">
        <AppLogo class="welcome-logo" />
      </div>

      <h2 id="onboarding-step-title" tabindex="-1" class="welcome-title">
        {{ t("setup.welcome.welcome_to_wlib") }}
      </h2>

      <p class="welcome-lead">
        {{ t("setup.welcome.choose_where_wlib_gets_game") }}
      </p>

      <ul class="welcome-chips" :aria-label="t('setup.welcome.what_setup_covers')">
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
          <span>{{ t("setup.welcome.get_started") }}</span>
          <IconArrowRight class="w-4 h-4 shrink-0" aria-hidden="true" />
        </button>

        <button
          type="button"
          class="ui-card-btn ui-card-btn--link welcome-skip-btn"
          :disabled="onboarding.busy.value"
          @click="emit('skip')"
        >
          {{ t("setup.welcome.skip_setup") }}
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

/* ---------- New style ---------- */
.welcome-step--drawn {
  flex-direction: column;
  align-items: stretch;
  /* To the edges of the panel, over the padding of the step body. */
  min-height: calc(100% + 2 * var(--onboarding-pad-y));
  margin: calc(-1 * var(--onboarding-pad-y)) calc(-1 * var(--onboarding-pad-x));
  padding: 0;
}
.welcome-stage {
  position: relative;
  flex: 1 1 0;
  min-height: 14rem;
  overflow: hidden;
  background: var(--brand);
  --logo-a: var(--on-brand);
}
.welcome-stage::before {
  content: "";
  position: absolute;
  inset: 0;
  background: color-mix(in oklab, var(--brand) 84%, #000);
  mask: url("../../assets/halftone.svg") right top / 100% auto no-repeat;
}
.welcome-word {
  position: absolute;
  top: 2rem;
  left: 2.5rem;
  height: 3.5rem;
  width: auto;
}
.welcome-girl {
  position: absolute;
  right: -3rem;
  bottom: -1rem;
  width: auto;
  max-width: none;
  height: min(100%, 27rem);
  animation: welcome-girl-in 300ms ease-out both;
}
.welcome-step--drawn .welcome-hero {
  position: relative;
  align-items: flex-start;
  max-width: none;
  margin-top: -1.75rem;
  padding: 3.5rem 2.5rem 2.25rem;
  background: var(--bg-surface);
  clip-path: polygon(0 1.75rem, 100% 0, 100% 100%, 0 100%);
  text-align: start;
}
.welcome-step--drawn .welcome-title {
  font-size: var(--page-heading-size);
  font-weight: var(--page-heading-weight);
  letter-spacing: var(--page-heading-tracking);
}
.welcome-step--drawn .welcome-chips { justify-content: flex-start; margin-top: 1.25rem; }
.welcome-step--drawn .welcome-actions { flex-flow: row wrap; gap: 0.75rem 1.25rem; margin-top: 1.5rem; }

/* Small windows and TV mode: side by side when there is room, else the stage above the text. */
.onboarding-panel--compact .welcome-step--drawn { flex-flow: row-reverse wrap; }
.onboarding-panel--compact .welcome-step--drawn .welcome-stage { flex: 1 1 14rem; min-height: 11rem; }
.onboarding-panel--compact .welcome-step--drawn .welcome-hero {
  flex: 1.4 1 22rem;
  justify-content: center;
  margin-top: 0;
  padding: 1.5rem;
  clip-path: none;
}
.onboarding-panel--compact .welcome-word { display: none; }
.onboarding-panel--compact .welcome-girl { right: auto; left: 50%; bottom: 0; height: calc(100% - 0.75rem); translate: -56% 0; }

@keyframes welcome-girl-in {
  from { opacity: 0; transform: translateX(1.5rem); }
}
.motion-off .welcome-girl { animation: none; }
@media (prefers-reduced-motion: reduce) {
  .welcome-girl { animation: none; }
}
</style>
