<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- The setup summary at the top of Settings > Running games: whether games are
     blocked now and, on Linux, what Windows games need and how many optional
     tools are installed. The next action jumps to the group that does it. The statuses come from the
     page and its groups; nothing here calls the backend. -->
<script setup lang="ts">
import { IconAlertTriangle, IconCircleCheck, IconCircleDashed, IconLoader2 } from "@tabler/icons-vue";
import { t } from "../../i18n";
import type { OptionalToolsSummary, ReadinessTarget, WindowsReadiness } from "../../utils/settingsReadiness";
import TText from "../TText.vue";

defineProps<{
  /** Launch commands from a backup wait for review: no game starts. */
  blocked: boolean;
  /** Linux only; null elsewhere. */
  windows: WindowsReadiness | null;
  optional: OptionalToolsSummary | null;
}>();
const emit = defineEmits<{ go: [target: ReadinessTarget] }>();
</script>

<template>
  <div class="readiness" data-testid="settings-readiness">
    <h4 id="settings-readiness-heading" class="readiness-title">{{ t("settings.readiness.setup") }}</h4>
    <div role="status" aria-labelledby="settings-readiness-heading">
    <ul class="readiness-list">
      <li v-if="blocked" class="readiness-item" data-readiness-blocked>
        <IconAlertTriangle class="readiness-icon readiness-icon--warn" aria-hidden="true" />
        <span class="min-w-0">
          <TText name="settings.readiness.games_are_blocked_launch_commands"><template #strong="{ text }"><strong class="readiness-strong">{{ text }}</strong></template><template #button="{ text }"><button type="button" class="ui-card-btn ui-card-btn--link ui-card-btn--inline readiness-action" data-readiness-review
            @click="emit('go', 'launch-commands')">{{ text }}</button></template></TText>
        </span>
      </li>
      <li v-if="windows" class="readiness-item">
        <!-- No green check while nothing can start. -->
        <IconCircleDashed v-if="blocked" class="readiness-icon" aria-hidden="true" />
        <IconCircleCheck v-else class="readiness-icon readiness-icon--ok" aria-hidden="true" />
        <span>{{ t("settings.readiness.linux_ren_py_and_html") }}</span>
      </li>
      <li v-if="windows" class="readiness-item" :data-readiness-windows="windows.tone">
        <IconLoader2 v-if="windows.tone === 'checking'" class="readiness-icon animate-spin" aria-hidden="true" />
        <IconCircleDashed v-else-if="windows.tone === 'ready' && blocked" class="readiness-icon" aria-hidden="true" />
        <IconCircleCheck v-else-if="windows.tone === 'ready'" class="readiness-icon readiness-icon--ok" aria-hidden="true" />
        <IconAlertTriangle v-else class="readiness-icon readiness-icon--warn" aria-hidden="true" />
        <span class="min-w-0">
          {{ windows.text }}
          <button v-if="windows.action" type="button" class="ui-card-btn ui-card-btn--link ui-card-btn--inline readiness-action" data-readiness-action
            @click="emit('go', windows.action.target)">{{ windows.action.label }}</button>
        </span>
      </li>
      <li v-if="optional" class="readiness-item" data-readiness-optional>
        <IconLoader2 v-if="optional.tone === 'checking'" class="readiness-icon animate-spin" aria-hidden="true" />
        <IconCircleDashed v-else class="readiness-icon" aria-hidden="true" />
        <span class="min-w-0">
          {{ optional.text }}
          <span v-if="optional.missing.length" class="readiness-muted">{{ t("settings.readiness.missing_tools", { tools: optional.missing.join(t("common.list_separator")) }) }}</span>
        </span>
      </li>
    </ul>
    </div>
  </div>
</template>

<style scoped>
.readiness-title {
  font-size: 0.875rem;
  line-height: 1.25rem;
  font-weight: 500;
  color: var(--text-primary);
}
.readiness-list { margin-top: 0.5rem; display: grid; gap: 0.375rem; }
.readiness-item {
  display: flex;
  align-items: flex-start;
  gap: 0.5rem;
  font-size: 0.8125rem;
  line-height: 1.25rem;
  color: var(--text-secondary);
}
.readiness-item > span { max-width: var(--help-measure); }
.readiness-icon { width: 1rem; height: 1rem; margin-top: 0.125rem; flex-shrink: 0; color: var(--text-muted); }
.readiness-icon--ok { color: var(--success-text); }
.readiness-icon--warn { color: var(--warning-text); }
.readiness-strong { font-weight: 600; color: var(--text-primary); }
.readiness-muted { color: var(--text-muted); }
.readiness-action { margin-left: 0.375rem; }
</style>
