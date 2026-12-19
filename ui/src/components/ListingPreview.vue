<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { ref, watch } from "vue";
import { loadListingPreview } from "../utils/listingObservations";

const props = defineProps<{ url: string }>();
const image = ref("");

watch(
  () => props.url,
  async (url, _, onCleanup) => {
    const controller = new AbortController();
    onCleanup(() => {
      controller.abort();
      if (image.value) URL.revokeObjectURL(image.value);
      image.value = "";
    });
    const blob = await loadListingPreview(url, controller.signal);
    if (blob && !controller.signal.aborted) image.value = URL.createObjectURL(blob);
  },
  { immediate: true },
);
</script>

<template>
  <img v-if="image" :src="image" alt="" data-listing-preview />
</template>
