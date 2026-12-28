<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { usePageResume } from "../composables/usePageResume";
import { IconCloud } from "@tabler/icons-vue";
import LibrarySyncPanel from "../components/LibrarySyncPanel.vue";
import { t } from "../i18n";

// A page in the tray may be unloaded (utils/pageResume.ts). The panel says when not.
usePageResume("sync");
</script>

<template>
  <div class="allow-text-selection sync-page ui-page-column">
    <header class="mb-8">
      <h2
        class="ui-page-heading text-3xl font-bold mb-2 tracking-tight"
        style="color: var(--text-primary)"
      >
        <IconCloud class="ui-page-heading-icon" />
        <span>{{ t("sync.page.sync") }}</span>
      </h2>
      <p
        class="text-sm"
        style="color: var(--text-secondary)"
      >
        {{ t("sync.page.keep_your_library_in_step") }}
      </p>
    </header>

    <LibrarySyncPanel />
  </div>
</template>

<style scoped>
.sync-page { color: var(--text-primary); min-width: 0; }
</style>
