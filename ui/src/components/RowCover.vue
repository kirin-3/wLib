<script setup lang="ts">
// SPDX-License-Identifier: GPL-3.0-or-later
// The wide cover of a row on the Updates and Downloads pages, or the initials when the game has no cover or is gone
// from the library. Hidden from assistive technology, because the row names the game.
import { computed } from "vue";
import CoverImage from "./CoverImage.vue";
import CoverPlaceholder from "./CoverPlaceholder.vue";
import { gameCoverSrc } from "../utils/gameCover";

type Cover = NonNullable<Parameters<typeof gameCoverSrc>[0]>;

const props = defineProps<{ game: Cover | undefined; title: string }>();
const cover = computed(() => (props.game && gameCoverSrc(props.game) ? props.game : null));
</script>

<template>
  <span class="row-cover" data-testid="row-cover" aria-hidden="true">
    <span v-if="cover" class="cover-thumb row-cover-fill"><CoverImage :game="cover" img-class="row-cover-image" /></span>
    <CoverPlaceholder v-else :title="title" class="row-cover-fill" />
  </span>
</template>

<style scoped>
.row-cover {
  display: block;
  flex-shrink: 0;
  width: 7rem;
  aspect-ratio: 16 / 9;
  overflow: hidden;
  border-radius: var(--radius-md);
  background: var(--bg-overlay);
}
.row-cover-fill { display: flex; width: 100%; height: 100%; }
.row-cover :deep(.row-cover-image) { width: 100%; height: 100%; object-fit: cover; }
@media (max-width: 639px) {
  .row-cover { width: 5rem; }
}
</style>
