<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- "Synced" or "This device", right after the title it belongs to. It covers
     everything under that title, except what has its own marker. Settings search
     leaves the text out (data-settings-scope). See utils/settingsScope.ts. -->
<script setup lang="ts">
import { IconCloud, IconDeviceDesktop } from "@tabler/icons-vue";
import { SETTINGS_SCOPE_LABEL, type SettingsScope } from "../../utils/settingsScope";

defineProps<{ scope: SettingsScope }>();
</script>

<template>
  <span class="ui-status-chip ui-status-chip--idle settings-scope" :data-settings-scope="scope">
    <component :is="scope === 'synced' ? IconCloud : IconDeviceDesktop" class="ui-status-icon" aria-hidden="true" />{{ SETTINGS_SCOPE_LABEL[scope] }}
  </span>
</template>

<style scoped>
.settings-scope {
  flex-shrink: 0;
  padding: 0 0.4375rem;
  font-size: 0.75rem;
  font-weight: 500;
  line-height: 1.25rem;
  white-space: nowrap;
}
</style>
