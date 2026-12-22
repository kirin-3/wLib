<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- "Variables" under the launch command fields, in Settings and in Game Detail. -->
<script setup lang="ts">
import { LAUNCH_COMMAND_ENVIRONMENT, LAUNCH_COMMAND_PLACEHOLDERS } from "../utils/launchCommands";
</script>

<template>
  <details class="settings-disclosure" data-settings-disclosure data-testid="launch-command-variables">
    <summary>Variables</summary>
    <div class="settings-disclosure-body space-y-2">
      <p>wLib replaces these in a command:</p>
      <dl class="variables">
        <template v-for="item in LAUNCH_COMMAND_PLACEHOLDERS" :key="item.name"><dt><code>{{ item.name }}</code></dt><dd>{{ item.text }}</dd></template>
      </dl>
      <p>A script or program that you start gets these environment variables:</p>
      <dl class="variables">
        <template v-for="item in LAUNCH_COMMAND_ENVIRONMENT" :key="item.name"><dt><code>{{ item.name }}</code></dt><dd>{{ item.text }}</dd></template>
      </dl>
      <p>No shell runs the command, so <code>|</code>, <code>&amp;&amp;</code> and <code>*</code> do not work in it. Put such a line in a script and start the script.</p>
    </div>
  </details>
</template>

<style scoped>
.variables { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 0.125rem 1rem; }
.variables code { user-select: text; }
</style>
