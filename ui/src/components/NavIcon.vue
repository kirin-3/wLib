<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// The icon of a sidebar entry. New style: the drawing with this name. Classic: the line icon in the slot.
import { NAV_ICONS, type NavIconName } from "../utils/navIcons";
import { stylePreference } from "../utils/stylePreference";

defineProps<{ name: NavIconName }>();
</script>

<template>
  <svg v-if="stylePreference === 'ink'" class="nav-icon" viewBox="0 0 24 24" fill="none" aria-hidden="true" v-html="NAV_ICONS[name]"></svg>
  <slot v-else />
</template>

<style scoped>
/* The margin keeps an entry as high as with the smaller line icon. */
.nav-icon { flex: none; width: 1.375rem; height: 1.375rem; margin-block: -0.0625rem; overflow: visible; }
</style>
