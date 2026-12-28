<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, useTemplateRef, watch, type Component } from "vue";
import { useRouter } from "vue-router";
import { IconAlertCircle, IconArrowLeft, IconArrowRight } from "@tabler/icons-vue";
import type { OnboardingStepId } from "../../services/api";
import { useOnboarding, type LibraryAction } from "../../composables/useOnboarding";
import { openModalCount } from "../../composables/useNativeDrop";
import { t } from "../../i18n";
import { stepAnnouncement, compactRailFor } from "../../utils/onboarding";
import { waitForRelease, type HandoffEnv } from "../../utils/setupHandoff";
import { notify } from "../../utils/toast";
import { motionEnabled } from "../../utils/motionPreference";
import { useModalKeyboard } from "../../utils/modalKeyboard";
import { refreshControllerHints, useControllerActions, type ControllerHint } from "../../utils/controllerActions";
import { NO_SCROLL_EDGES, sameScrollEdges, scrollEdges, type ScrollEdges } from "../../utils/scrollEdges";
import { useWindowCssWidth } from "../../utils/windowWidth";
import { inputModality } from "../../utils/inputModality";
import { tvModeActive } from "../../utils/tvMode";
import OnboardingStepRail from "./OnboardingStepRail.vue";
import WelcomeStep from "./WelcomeStep.vue";
import SourcesStep from "./SourcesStep.vue";
import ImportStep from "./ImportStep.vue";

const onboarding = useOnboarding();
const router = useRouter();
const panelRef = useTemplateRef<HTMLElement>("panelRef");
const bodyRef = useTemplateRef<HTMLElement>("bodyRef");
const windowCssWidth = useWindowCssWidth();

// Measure against CSS width so text size, interface scale and TV mode
// collapse cleanly to the compact top bar (utils/onboarding.ts).
const compactRail = computed(() => {
  const rootSize =
    typeof document !== "undefined"
      ? parseFloat(getComputedStyle(document.documentElement).fontSize) || 16
      : 16;
  return compactRailFor(windowCssWidth.value, rootSize, tvModeActive.value);
});

const hintsBarVisible = computed(
  () => tvModeActive.value || inputModality.value === "controller",
);

const stepComponents: Record<OnboardingStepId, Component> = {
  welcome: WelcomeStep,
  catalog: SourcesStep,
  import: ImportStep,
};

const currentComponent = computed(() => stepComponents[onboarding.step.value]);
const isWelcome = computed(() => onboarding.step.value === "welcome");
// Build your library ends setup with one of its actions: no Next there.
const isLast = computed(() => onboarding.step.value === "import");
const showFooter = computed(() => !isWelcome.value);

const transitionName = computed(() => {
  if (!motionEnabled.value) return "";
  return onboarding.direction.value === "backward"
    ? "onboarding-slide-back"
    : "onboarding-slide-forward";
});

const liveAnnouncement = ref("");

// Scroll cue: a soft fade shows at an edge of the body while more content is
// past it. It updates on scroll, on body or step resize, and on step change.
const bodyEdges = shallowRef<ScrollEdges>(NO_SCROLL_EDGES);
let edgesFrame = 0;
const readBodyEdges = () => {
  edgesFrame = 0;
  const el = bodyRef.value;
  const next = el ? scrollEdges(el) : NO_SCROLL_EDGES;
  if (sameScrollEdges(next, bodyEdges.value)) return;
  const scrollableChanged = next.scrollable !== bodyEdges.value.scrollable;
  bodyEdges.value = next;
  // The RS Scroll hint shows only while the body can scroll.
  if (scrollableChanged) refreshControllerHints();
};
const updateBodyEdges = () => {
  if (edgesFrame || typeof requestAnimationFrame === "undefined") return;
  edgesFrame = requestAnimationFrame(readBodyEdges);
};

let bodyObserver: ResizeObserver | null = null;
let observedStep: Element | null = null;
const observeStepContent = () => {
  const child = bodyRef.value?.firstElementChild ?? null;
  if (bodyObserver && child !== observedStep) {
    if (observedStep) bodyObserver.unobserve(observedStep);
    if (child) bodyObserver.observe(child);
    observedStep = child;
  }
  updateBodyEdges();
};

watch(
  bodyRef,
  (el) => {
    bodyObserver?.disconnect();
    bodyObserver = null;
    observedStep = null;
    if (!el) {
      bodyEdges.value = NO_SCROLL_EDGES;
      return;
    }
    if (typeof ResizeObserver !== "undefined") {
      bodyObserver = new ResizeObserver(updateBodyEdges);
      bodyObserver.observe(el);
    }
    observeStepContent();
  },
  { flush: "post" },
);

onBeforeUnmount(() => {
  bodyObserver?.disconnect();
  bodyObserver = null;
  if (edgesFrame) cancelAnimationFrame(edgesFrame);
  edgesFrame = 0;
});

const handleStepEnter = () => {
  observeStepContent();
  void focusStepHeading();
};

const focusStepHeading = async () => {
  await nextTick();
  bodyRef.value?.scrollTo({ top: 0, behavior: "instant" });
  const heading = panelRef.value?.querySelector<HTMLElement>("#onboarding-step-title");
  heading?.focus();
};

const handleBack = () => {
  if (onboarding.busy.value) return;
  void onboarding.back();
};

const handleNext = async () => {
  if (onboarding.busy.value) return;
  await onboarding.next();
};

// Focus goes back to where it was when setup opened (Settings → Show setup
// again), else to the page; the opened workflow then takes it.
let returnFocus: HTMLElement | null = null;

const restoreFocus = () => {
  const target = returnFocus;
  returnFocus = null;
  if (target?.isConnected) {
    target.focus();
    return;
  }
  document.querySelector<HTMLElement>("main, [role='main']")?.focus?.();
};

// Setup is closed and stored. Open the chosen workflow once, then run the
// browser extension requests that waited, after that workflow lets go.
const handOff = async (action: LibraryAction | null, firstRun: boolean) => {
  restoreFocus();
  if (action) {
    await router.push(action.target).catch((error: unknown) => console.error("Router error:", error));
  } else if (firstRun && router.currentRoute.value.path !== "/") {
    await router.push("/").catch((error: unknown) => console.error("Router error:", error));
  }
  const env: HandoffEnv = {
    modalCount: openModalCount,
    currentPath: () => router.currentRoute.value.path,
    subscribe: (listener) => {
      const observer = new MutationObserver(listener);
      observer.observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ["aria-modal", "style", "class"] });
      const stopRoute = router.afterEach(() => listener());
      return () => {
        observer.disconnect();
        stopRoute();
      };
    },
    setTimer: (run, ms) => {
      const id = window.setTimeout(run, ms);
      return () => window.clearTimeout(id);
    },
  };
  if (action) await waitForRelease(action.release, action.target.path, env);
  await onboarding.drainExtensionRequests((request) => {
    notify(t("setup.window.from_the_browser_extension_did", { title: request.title }), "info");
  }, () => waitForRelease("dialog", "/", env));
};

const handleSkip = async () => {
  if (onboarding.busy.value) return;
  const firstRun = onboarding.mode.value === "first-run";
  if (await onboarding.skip()) await handOff(null, firstRun);
};

const handleChoose = async (action: LibraryAction) => {
  if (onboarding.busy.value) return;
  const firstRun = onboarding.mode.value === "first-run";
  const chosen = await onboarding.chooseLibraryAction(action);
  if (chosen) await handOff(chosen, firstRun);
};

const handleRetry = async () => {
  const firstRun = onboarding.mode.value === "first-run";
  const closed = await onboarding.retry();
  if (closed) await handOff(closed.action, firstRun);
};

const selectOpen = (): boolean =>
  typeof document !== "undefined" && !!document.querySelector("[data-controller-select]");

useModalKeyboard(
  panelRef,
  () => onboarding.open.value,
  () => {
    if (!onboarding.busy.value) void onboarding.back();
  },
);

useControllerActions(panelRef, {
  back: () => {
    if (!onboarding.busy.value) void onboarding.back();
    return true;
  },
  prevTab: () => {
    if (!onboarding.busy.value && !selectOpen()) void onboarding.back();
  },
  nextTab: () => {
    // RB matches Next. The last step has no Next: one of its actions ends setup.
    if (!onboarding.busy.value && !selectOpen() && !isLast.value) void onboarding.next();
  },
  hints: (): ControllerHint[] => {
    const scroll: ControllerHint[] = bodyEdges.value.scrollable ? [{ button: "RS", label: t("frame.controller.scroll") }] : [];
    if (isWelcome.value) {
      return [
        { button: "A", label: t("frame.controller.select") },
        { button: "RB", label: t("frame.controller.next") },
        ...scroll,
      ];
    }
    if (isLast.value) {
      return [
        { button: "A", label: t("frame.controller.select") },
        { button: "B", label: t("frame.controller.back") },
        { button: "LB", label: t("frame.controller.previous") },
        ...scroll,
      ];
    }
    return [
      { button: "A", label: t("frame.controller.select") },
      { button: "B", label: t("frame.controller.back") },
      { button: t("setup.window.lb_rb"), label: t("frame.controller.step") },
      ...scroll,
    ];
  },
});

watch(
  () => onboarding.open.value,
  (isOpen) => {
    if (isOpen && typeof document !== "undefined") {
      const active = document.activeElement;
      returnFocus = active instanceof HTMLElement && active !== document.body ? active : null;
    }
  },
  { immediate: true, flush: "sync" },
);

watch(
  () => [onboarding.open.value, onboarding.step.value] as const,
  ([isOpen, step]) => {
    if (!isOpen) return;
    liveAnnouncement.value = stepAnnouncement(step);
    // Focus now; when motion is on, @after-enter focuses the new heading
    // again after the swap completes.
    void focusStepHeading();
    // Without motion the new step mounts at once and @after-enter may not run.
    void nextTick(observeStepContent);
  },
  { immediate: true },
);
</script>

<template>
  <div
    v-if="onboarding.open.value"
    class="onboarding-backdrop fixed inset-0 z-[160] flex items-center justify-center p-4"
    :class="{ 'onboarding-backdrop--hints': hintsBarVisible }"
    data-testid="onboarding-overlay"
  >
    <div
      ref="panelRef"
      role="dialog"
      aria-modal="true"
      aria-labelledby="onboarding-step-title"
      tabindex="-1"
      class="onboarding-panel"
      :class="{ 'onboarding-panel--compact': compactRail }"
    >
      <div
        class="sr-only"
        role="status"
        aria-live="polite"
        aria-atomic="true"
        data-testid="onboarding-announcer"
      >
        {{ liveAnnouncement }}
      </div>

      <OnboardingStepRail :step="onboarding.step.value" :compact="compactRail" />

      <div class="onboarding-main">
        <div class="onboarding-body-frame">
          <div
            ref="bodyRef"
            class="onboarding-body"
            data-controller-scroll
            data-testid="onboarding-body"
            @scroll.passive="updateBodyEdges"
          >
            <Transition
              :name="transitionName"
              mode="out-in"
              @after-enter="handleStepEnter"
            >
              <component
                :is="currentComponent"
                :key="onboarding.step.value"
                @skip="handleSkip"
                @choose="handleChoose"
              />
            </Transition>
          </div>
          <div
            class="onboarding-scroll-fade onboarding-scroll-fade--top"
            :class="{ 'is-visible': bodyEdges.top }"
            aria-hidden="true"
            data-testid="onboarding-scroll-fade-top"
          />
          <div
            class="onboarding-scroll-fade onboarding-scroll-fade--bottom"
            :class="{ 'is-visible': bodyEdges.bottom }"
            aria-hidden="true"
            data-testid="onboarding-scroll-fade-bottom"
          />
        </div>

        <!-- A failed save, Next, Skip or library action: setup stays open
             here with a retry, on every step (Skip also exists on Welcome). -->
        <div
          v-if="onboarding.actionError.value"
          class="onboarding-error"
          role="alert"
          data-testid="onboarding-error"
        >
          <IconAlertCircle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
          <span class="flex-1 min-w-0">{{ onboarding.actionError.value }}</span>
          <button
            type="button"
            class="ui-card-btn shrink-0"
            data-testid="onboarding-retry"
            :disabled="onboarding.busy.value"
            @click="handleRetry"
          >
            {{ t("common.button.retry") }}
          </button>
        </div>

        <footer v-if="showFooter" class="onboarding-footer">
          <!-- Back and Next come first in Tab order. Skip setup comes last,
               so a fast Tab then Enter toward Next cannot end setup. CSS
               order keeps Skip setup at the left edge. -->
          <div class="onboarding-footer-actions">
            <button
              type="button"
              class="ui-card-btn onboarding-back-btn"
              :disabled="onboarding.busy.value"
              @click="handleBack"
            >
              <IconArrowLeft class="w-4 h-4 shrink-0" aria-hidden="true" />
              <span>{{ t("common.button.back") }}</span>
            </button>

            <button
              v-if="!isLast"
              type="button"
              class="ui-card-btn ui-card-btn--primary onboarding-primary-btn"
              :disabled="onboarding.busy.value"
              data-testid="onboarding-next"
              @click="handleNext"
            >
              <span>{{ t("common.button.next") }}</span>
              <IconArrowRight class="w-4 h-4 shrink-0" aria-hidden="true" />
            </button>
          </div>

          <button
            type="button"
            class="ui-card-btn ui-card-btn--link onboarding-skip-btn"
            :disabled="onboarding.busy.value"
            data-testid="onboarding-skip"
            @click="handleSkip"
          >
            {{ t("setup.window.skip_setup") }}
          </button>
        </footer>
      </div>
    </div>
  </div>
</template>

<style scoped>
.onboarding-backdrop {
  width: var(--app-vw);
  height: var(--app-vh);
  background:
    radial-gradient(ellipse 65% 55% at 10% 8%, var(--brand-glow-strong), transparent 70%),
    radial-gradient(ellipse 60% 55% at 92% 92%, color-mix(in srgb, var(--brand-deep) 35%, transparent), transparent 72%),
    var(--bg-base);
}

.onboarding-backdrop--hints {
  padding-bottom: 3.5rem;
}

.onboarding-panel {
  display: flex;
  flex-direction: row;
  width: min(calc(var(--app-vw) - 2rem), 60rem);
  height: min(calc(var(--app-vh) * 0.9), 44rem);
  max-width: 100%;
  max-height: 100%;
  background: var(--bg-surface);
  border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border));
  border-radius: var(--radius-2xl);
  box-shadow: var(--shadow-modal);
  overflow: hidden;
  outline: none;
}

.onboarding-backdrop--hints .onboarding-panel {
  height: min(calc(var(--app-vh) - 4.75rem), 44rem);
}

.onboarding-panel--compact {
  flex-direction: column;
}

.onboarding-error {
  display: flex;
  align-items: flex-start;
  gap: 0.625rem;
  margin: 0 1.5rem 0.75rem;
  padding: 0.625rem 0.875rem;
  border-radius: var(--radius-chip);
  border: 1px solid var(--danger-border, var(--border-hover));
  background: var(--danger-bg, var(--bg-raised));
  color: var(--danger-text);
  font-size: 0.8125rem;
  line-height: 1.45;
}

.onboarding-main {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.onboarding-body-frame {
  position: relative;
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.onboarding-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  /* Named, because Welcome draws over this padding. */
  --onboarding-pad-y: 1.75rem;
  --onboarding-pad-x: 2rem;
  padding: var(--onboarding-pad-y) var(--onboarding-pad-x);
  /* Focus moves (scrollIntoView "nearest") stop clear of the edge fades. */
  scroll-padding-block: 2rem;
}

.onboarding-panel--compact .onboarding-body {
  --onboarding-pad-y: 1rem;
  --onboarding-pad-x: 1.25rem;
}

/* Compact and TV layouts: a smaller step icon tile gives the content more height. */
.onboarding-panel--compact .onboarding-body :deep(.step-header) {
  gap: 0.75rem;
}

.onboarding-panel--compact .onboarding-body :deep(.step-icon-tile) {
  width: 2.25rem;
  height: 2.25rem;
  border-radius: var(--radius-chip);
}

.onboarding-panel--compact .onboarding-body :deep(.step-icon-tile svg) {
  width: 1.25rem;
  height: 1.25rem;
}

.onboarding-panel--compact .onboarding-body :deep(.step-shell) {
  gap: 1rem;
}

/* Compact and TV layouts: a smaller Welcome hero, so Get started and Skip
   setup fit without scrolling at 1280x800 in Gaming Mode. */
.onboarding-panel--compact .onboarding-body :deep(.welcome-step:not(.welcome-step--drawn)) {
  padding-block: 0.5rem;
}

.onboarding-panel--compact .onboarding-body :deep(.welcome-logo-wrap) {
  width: 4.5rem;
  height: 4.5rem;
  border-radius: var(--radius-2xl);
  margin-bottom: 1rem;
}

.onboarding-panel--compact .onboarding-body :deep(.welcome-logo) {
  width: 3.5rem;
  height: 3.5rem;
}

.onboarding-panel--compact .onboarding-body :deep(.welcome-chips) {
  margin-top: 1.25rem;
}

.onboarding-panel--compact .onboarding-body :deep(.welcome-actions) {
  margin-top: 1.5rem;
}

/* Scroll cue: overlays above the body edges, so no layout shift. */
.onboarding-scroll-fade {
  position: absolute;
  left: 0;
  /* Keep the 6px scrollbar uncovered. */
  right: 6px;
  pointer-events: none;
  opacity: 0;
  transition: opacity 160ms ease-out;
}

.onboarding-scroll-fade--top {
  top: 0;
  height: 1.25rem;
  background: linear-gradient(to bottom, var(--bg-surface), transparent);
}

.onboarding-scroll-fade--bottom {
  bottom: 0;
  height: 2.75rem;
  background: linear-gradient(
    to top,
    var(--bg-surface),
    color-mix(in srgb, var(--bg-surface) 70%, transparent) 45%,
    transparent
  );
}

.onboarding-scroll-fade.is-visible {
  opacity: 1;
}

.motion-off .onboarding-scroll-fade {
  transition: none;
}

@media (prefers-reduced-motion: reduce) {
  .onboarding-scroll-fade {
    transition: none;
  }
}

.onboarding-footer {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  flex-wrap: wrap;
  padding: 0.875rem 2rem;
  background: var(--bg-inset);
  border-top: 1px solid var(--border);
}

.onboarding-panel--compact .onboarding-footer {
  padding: 0.75rem 1.25rem;
}

.onboarding-footer-actions {
  display: flex;
  align-items: center;
  gap: 0.625rem;
  margin-left: auto;
}

.onboarding-skip-btn {
  order: -1;
  color: var(--text-secondary);
}

.onboarding-back-btn,
.onboarding-primary-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.4rem;
}

.onboarding-primary-btn {
  min-width: 9.25rem;
}

/* Directional step transitions (transform + opacity only, 220 ms ease-out) */
.onboarding-slide-forward-enter-active,
.onboarding-slide-forward-leave-active,
.onboarding-slide-back-enter-active,
.onboarding-slide-back-leave-active {
  transition: opacity 220ms ease-out, transform 220ms ease-out;
}

.onboarding-slide-forward-enter-from {
  opacity: 0;
  transform: translateX(1.25rem);
}

.onboarding-slide-forward-leave-to {
  opacity: 0;
  transform: translateX(-1.25rem);
}

.onboarding-slide-back-enter-from {
  opacity: 0;
  transform: translateX(-1.25rem);
}

.onboarding-slide-back-leave-to {
  opacity: 0;
  transform: translateX(1.25rem);
}

.motion-off .onboarding-slide-forward-enter-active,
.motion-off .onboarding-slide-forward-leave-active,
.motion-off .onboarding-slide-back-enter-active,
.motion-off .onboarding-slide-back-leave-active {
  transition: none !important;
}

@media (prefers-reduced-motion: reduce) {
  .onboarding-slide-forward-enter-active,
  .onboarding-slide-forward-leave-active,
  .onboarding-slide-back-enter-active,
  .onboarding-slide-back-leave-active {
    transition: none !important;
  }
}
</style>
