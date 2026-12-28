<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { nextTick, onMounted, ref } from "vue";
import { useEventListener } from "../composables/useEventListener";
import { t } from "../i18n";
import { CONTROLLER_HINTS_EVENT, currentHints, defaultHints, type ControllerHint } from "../utils/controllerActions";
import { buttonParts, buttonStyle } from "../utils/controllerButtons";
const lower = (symbol: "Cross" | "Circle" | "Square" | "Triangle" | "Options") => symbol.toLowerCase() as Lowercase<typeof symbol>;
const hints = ref<ControllerHint[]>(defaultHints);
const update = () => { hints.value = currentHints(); };
onMounted(update);
useEventListener(document, "focusin", update);
// An action can change what the hints say (a filter pill turns excluded) only
// once the page updates, so read them again after it.
const updateAfterAction = () => { update(); void nextTick(update); };
useEventListener(window, "wlib-controller-action", updateAfterAction);
useEventListener(window, CONTROLLER_HINTS_EVENT, update);
</script>
<template>
  <div class="controller-hints" :aria-label="t('frame.controller.controller_shortcuts')">
    <span v-for="hint in hints" :key="hint.button">
      <kbd>
        <template v-for="(part, i) in buttonParts(hint.button, buttonStyle)" :key="i">
          <template v-if="typeof part === 'string'">{{ part }}</template>
          <svg v-else role="img" :aria-label="t(`frame.controller.symbol.${lower(part.symbol)}`)" viewBox="0 0 16 16"
            fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round">
            <path v-if="part.symbol === 'Cross'" d="M2 2l12 12M14 2L2 14" />
            <circle v-else-if="part.symbol === 'Circle'" cx="8" cy="8" r="6.5" />
            <rect v-else-if="part.symbol === 'Square'" x="2" y="2" width="12" height="12" />
            <path v-else-if="part.symbol === 'Triangle'" d="M8 1.5L15 14H1Z" />
            <path v-else d="M1 3h14M1 8h14M1 13h14" />
          </svg>
        </template>
      </kbd> {{ hint.label }}
    </span>
  </div>
</template>
<style scoped>
.controller-hints { position: fixed; z-index: 10000; bottom: 0; left: 0; right: 0; display: flex; flex-wrap: wrap; gap: .35rem 1rem; padding: .4rem .8rem; background: var(--bg-surface); color: var(--text-primary); border-top: 1px solid var(--border); font-size: .75rem; }
kbd { display: inline-block; padding: .1rem .35rem; border-radius: var(--radius-sm); background: var(--bg-raised); border: 1px solid var(--border); font: inherit; font-weight: 700; }
svg { width: 1em; height: 1em; display: inline-block; vertical-align: -0.12em; }
</style>
