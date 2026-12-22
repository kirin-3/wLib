<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- A sentence with its versions in monospace (DESIGN.md). -->
<script setup lang="ts">
import { computed } from "vue";
import { versionSegments } from "../utils/versionText";

const props = defineProps<{ text: string; versions: readonly (string | null | undefined)[] }>();
const segments = computed(() => versionSegments(props.text, props.versions));
</script>

<template>
  <span><span v-for="(part, index) in segments" :key="index" :class="{ 'font-mono': part.version }">{{ part.text }}</span></span>
</template>
