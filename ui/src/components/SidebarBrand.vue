<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// The logo at the top of the sidebar. Its middle has the same height in both states, so it does not jump on collapse.
import { computed } from "vue";
import { t } from "../i18n";
import AppLogo from "./AppLogo.vue";
import { stylePreference } from "../utils/stylePreference";

defineProps<{ collapsed: boolean }>();
const drawn = computed(() => stylePreference.value === "ink");
</script>

<template>
  <div class="sidebar-brand" :class="collapsed ? (drawn ? 'px-2 pt-9 pb-5' : 'px-2 pt-8 pb-6') : 'pl-6 pr-4 pt-8 pb-8'">
    <template v-if="drawn">
      <AppLogo :alt="t('frame.brand.wlib_logo')" :word="!collapsed" class="brand-drawing" :class="{ 'brand-drawing--mark': collapsed }" />
      <h1 class="sr-only">wLib</h1>
    </template>
    <template v-else>
      <div class="flex items-center" :class="collapsed ? 'justify-center' : 'gap-3'">
        <AppLogo :alt="t('frame.brand.wlib_logo')" class="w-8 h-8 drop-shadow-lg" />
        <h1
          class="brand-gradient-text text-2xl font-extrabold bg-clip-text text-transparent whitespace-nowrap transition-opacity duration-150"
          :class="collapsed ? 'opacity-0 w-0 overflow-hidden' : 'opacity-100'"
        >
          wLib
        </h1>
      </div>
      <p
        class="text-xs uppercase tracking-widest font-semibold whitespace-nowrap transition-opacity duration-150"
        :class="collapsed ? 'opacity-0 h-0 mt-0 overflow-hidden' : 'opacity-100 mt-1.5'"
        style="color: var(--text-muted)"
      >
        {{ t("frame.brand.subtitle") }}
      </p>
    </template>
  </div>
</template>

<style scoped>
.sidebar-brand { position: relative; isolation: isolate; }
/* Dots that grow toward the corner, as on wlib.app. The file is only the shape; the color is a variable. */
.sidebar-brand::before {
  content: "";
  position: absolute;
  inset: 0;
  z-index: -1;
  background: var(--sidebar-dots);
  mask: url("../assets/halftone.svg") right top / 16rem auto no-repeat;
  pointer-events: none;
}
.brand-drawing { display: block; height: 2.5rem; width: auto; }
.brand-drawing--mark { height: 2rem; margin-inline: auto; }
.brand-gradient-text {
  background-image: linear-gradient(to right, var(--brand), var(--brand-deep));
}
</style>
