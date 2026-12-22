<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// The wLib logo for the active theme. Both files are on the page and CSS shows one, so a theme switch needs no reload.
withDefaults(defineProps<{ alt?: string }>(), { alt: "" });
</script>

<template>
  <span class="app-logo">
    <img src="/icon.svg" :alt="alt" class="app-logo-on-light" />
    <img src="/icon-dark.svg" :alt="alt" class="app-logo-on-dark" />
  </span>
</template>

<style scoped>
.app-logo { display: inline-block; flex-shrink: 0; }
.app-logo img { width: 100%; height: 100%; }
.app-logo-on-light { display: none; }
.light .app-logo-on-light { display: block; }
.light .app-logo-on-dark { display: none; }
</style>
