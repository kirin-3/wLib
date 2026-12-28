<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- "Variables" under the launch command fields, in Settings and in Game Detail. -->
<script setup lang="ts">
import { t } from "../i18n";
import { LAUNCH_COMMAND_ENVIRONMENT, LAUNCH_COMMAND_PLACEHOLDERS } from "../utils/launchCommands";
import TText from "./TText.vue";
</script>

<template>
  <details class="settings-disclosure" data-settings-disclosure data-testid="launch-command-variables">
    <summary>{{ t("settings.launch_commands.variables") }}</summary>
    <div class="settings-disclosure-body space-y-2">
      <p>{{ t("settings.launch_commands.wlib_replaces_these") }}</p>
      <dl class="variables">
        <template v-for="item in LAUNCH_COMMAND_PLACEHOLDERS" :key="item.name"><dt><code>{{ item.name }}</code></dt><dd>{{ item.text }}</dd></template>
      </dl>
      <p>{{ t("settings.launch_commands.script_or_program") }}</p>
      <dl class="variables">
        <template v-for="item in LAUNCH_COMMAND_ENVIRONMENT" :key="item.name"><dt><code>{{ item.name }}</code></dt><dd>{{ item.text }}</dd></template>
      </dl>
      <p>
        <TText name="settings.launch_commands.no_shell"><template #pipe="{ text }"><code>{{ text }}</code></template><template #both="{ text }"><code>{{ text }}</code></template><template #any="{ text }"><code>{{ text }}</code></template></TText>
      </p>
    </div>
  </details>
</template>

<style scoped>
.variables { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 0.125rem 1rem; }
.variables code { user-select: text; }
</style>
