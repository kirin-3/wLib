<script setup lang="ts">
// SPDX-License-Identifier: GPL-3.0-or-later
// The Screenshots section of the game details: the strip, Add, and an edit mode
// in which the user's own images (those with an `item`) can be moved and
// removed. The dialog keeps the gallery and the lightbox (useOwnScreenshots.ts).
import { computed, nextTick, ref, useTemplateRef, watch } from "vue";
import { IconArrowLeft, IconArrowRight, IconPhotoOff, IconTrash } from "@tabler/icons-vue";
import { lowerInEnglish, t } from "../i18n";
import type { GameScreenshot } from "../services/api";
import { contentLabel } from "../utils/galleryChoice";
import { focusAfterRemoval } from "../utils/removalFocus";

const props = defineProps<{
  /** The images to show, own ones first. */
  images: GameScreenshot[];
  /** False while the gallery of a game loads. */
  loaded: boolean;
  adding: boolean;
}>();
const emit = defineEmits<{
  /** Open the lightbox at an image. */
  open: [index: number];
  add: [];
  move: [item: string, to: number];
  remove: [item: string];
}>();

const root = useTemplateRef<HTMLElement>("root");
const own = computed(() => props.images.flatMap((image) => (image.item ? [image.item] : [])));
const editing = ref(false);
watch(() => own.value.length, (length) => { if (!length) editing.value = false; });

// A small copy that fails falls back to the full image; then the image is hidden.
const fullFallbacks = ref<Set<string>>(new Set());
const failed = ref<Set<string>>(new Set());
watch(() => props.loaded, (loaded) => {
  if (loaded) return;
  fullFallbacks.value = new Set();
  failed.value = new Set();
});
const markFailed = (image: GameScreenshot) => {
  if (image.thumb !== image.full && !fullFallbacks.value.has(image.full))
    fullFallbacks.value = new Set([...fullFallbacks.value, image.full]);
  else failed.value = new Set([...failed.value, image.full]);
};
const movable = (image: GameScreenshot) => editing.value && !!image.item;
// An own image that cannot be shown stays in edit mode, so it can be removed.
const visible = (image: GameScreenshot) => !failed.value.has(image.full) || movable(image);

const viewLabel = (image: GameScreenshot, index: number): string => {
  const label = contentLabel(image.content);
  return label ? t("game.screenshots.view_screenshot", { value: index + 1, choice: lowerInEnglish(label) }) : t("game.screenshots.view_unlabeled", { value: index + 1 });
};

// The moved image keeps the focus: on the same button, or on the other one at an end of the list.
const move = async (item: string, step: -1 | 1) => {
  emit("move", item, own.value.indexOf(item) + step);
  await nextTick();
  const tile = [...(root.value?.querySelectorAll<HTMLElement>("[data-own-item]") ?? [])].find((element) => element.dataset.ownItem === item);
  const wanted = tile?.querySelector<HTMLButtonElement>(`[data-move="${step}"]`);
  (wanted?.disabled ? tile?.querySelector<HTMLButtonElement>(`[data-move="${-step}"]:not(:disabled)`) : wanted)?.focus();
};
const remove = (item: string) => {
  const index = own.value.indexOf(item);
  emit("remove", item);
  void focusAfterRemoval(() => root.value, "[data-remove-shot]", index, "[data-add-shot]");
};

const dragged = ref("");
const over = ref("");
const onDragStart = (event: DragEvent, item: string) => {
  dragged.value = item;
  if (!event.dataTransfer) return;
  // Only a name: the image itself must not leave the page as a file.
  event.dataTransfer.setData("text/plain", "screenshot");
  event.dataTransfer.effectAllowed = "move";
};
const onDragOver = (event: DragEvent, image: GameScreenshot) => {
  if (!dragged.value || !movable(image)) return;
  event.preventDefault();
  over.value = image.item ?? "";
};
const onDrop = (event: DragEvent, image: GameScreenshot) => {
  if (!dragged.value || !image.item) return;
  event.preventDefault();
  emit("move", dragged.value, own.value.indexOf(image.item));
  endDrag();
};
const endDrag = () => {
  dragged.value = "";
  over.value = "";
};
</script>

<template>
  <div ref="root" data-testid="overview-screenshots">
    <div class="shots-heading">
      <h3 class="detail-group-heading">{{ t("game.screenshots.screenshots") }}</h3>
      <slot name="heading" />
      <span class="shots-heading-end">
        <slot name="link" />
        <button
          v-if="own.length"
          type="button"
          class="shots-btn"
          :aria-pressed="editing"
          data-testid="screenshots-edit"
          @click="editing = !editing"
        >{{ editing ? t("common.button.done") : t("common.button.edit") }}</button>
        <button
          type="button"
          class="shots-btn"
          data-add-shot
          data-testid="screenshots-add"
          :title="t('game.screenshots.add_your_own_image_files')"
          :aria-label="adding ? undefined : t('game.screenshots.add_screenshots')"
          :aria-disabled="adding"
          @click="adding || emit('add')"
        >{{ adding ? t("game.screenshots.adding") : t("common.button.add") }}</button>
      </span>
    </div>
    <div v-if="images.length" class="screenshot-strip" role="group" :aria-label="t('game.screenshots.game_screenshots')">
      <div
        v-for="(image, index) in images"
        v-show="visible(image)"
        :key="image.item ?? `${image.full}-${index}`"
        class="shot-tile"
        :class="{ 'shot-tile--own': movable(image), 'shot-tile--site': editing && !image.item, 'shot-tile--dragged': !!dragged && dragged === image.item, 'shot-tile--over': !!over && over === image.item && over !== dragged }"
        :data-own-item="image.item"
        :draggable="movable(image)"
        @dragstart="movable(image) && image.item && onDragStart($event, image.item)"
        @dragover="onDragOver($event, image)"
        @drop="onDrop($event, image)"
        @dragend="endDrag"
      >
        <component
          :is="editing ? 'div' : 'button'"
          :type="editing ? undefined : 'button'"
          class="screenshot-thumb-button"
          :aria-label="editing ? undefined : viewLabel(image, index)"
          :data-content="image.content || undefined"
          @click="editing || emit('open', index)"
        >
          <span v-if="failed.has(image.full)" class="shot-broken"><IconPhotoOff class="h-5 w-5" aria-hidden="true" />{{ t("game.screenshots.cannot_be_shown") }}</span>
          <!-- Not draggable: a drag of the image itself would offer it as a file. -->
          <img
            v-else
            :src="fullFallbacks.has(image.full) ? image.full : image.thumb"
            :alt="t('game.screenshots.screenshot', { value: index + 1 })"
            loading="lazy"
            draggable="false"
            class="screenshot-thumb"
            @error="markFailed(image)"
          />
          <span v-if="contentLabel(image.content)" class="screenshot-content-badge" aria-hidden="true">
            {{ contentLabel(image.content) }}
          </span>
        </component>
        <div v-if="movable(image) && image.item" class="shot-actions" role="group" :aria-label="t('game.screenshots.order_and_remove_screenshot', { value: index + 1 })">
          <button type="button" class="shot-action" data-move="-1" :disabled="index === 0" :aria-label="t('game.screenshots.move_screenshot_left', { value: index + 1 })" :title="t('game.screenshots.move_left')" @click="move(image.item, -1)">
            <IconArrowLeft class="h-4 w-4" aria-hidden="true" />
          </button>
          <button type="button" class="shot-action shot-action--remove" data-remove-shot :aria-label="t('game.screenshots.remove_screenshot', { value: index + 1 })" :title="t('common.button.remove')" @click="remove(image.item)">
            <IconTrash class="h-4 w-4" aria-hidden="true" />
          </button>
          <button type="button" class="shot-action" data-move="1" :disabled="index === own.length - 1" :aria-label="t('game.screenshots.move_screenshot_right', { value: index + 1 })" :title="t('game.screenshots.move_right')" @click="move(image.item, 1)">
            <IconArrowRight class="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </div>
    </div>
    <slot v-else name="empty" />
  </div>
</template>

<style scoped>
.shots-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.25rem 0.5rem;
  min-height: var(--detail-target);
  margin-bottom: 0.5rem;
}
.shots-heading-end {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
  margin-left: auto;
}
.shots-btn {
  display: inline-flex;
  align-items: center;
  min-height: var(--detail-target);
  padding: 0.25rem 0.75rem;
  border-radius: var(--radius-md);
  font-size: 0.75rem;
  font-weight: var(--button-weight, 500);
  color: var(--button-text);
  background: var(--button-bg);
  border: var(--button-border-width) solid var(--button-border);
  transition: background-color 0.15s ease, border-color 0.15s ease;
}
.shots-btn:hover:not([aria-disabled="true"]) { background: var(--button-hover-bg); border-color: var(--button-hover-border, var(--button-border)); color: var(--button-hover-text, var(--button-text)); }
.shots-btn[aria-disabled="true"] { cursor: progress; color: var(--text-secondary); }

.screenshot-strip {
  display: flex;
  gap: 0.5rem;
  height: 6rem;
  overflow-x: auto;
  overflow-y: hidden;
  padding-bottom: 0.25rem;
}
.shot-tile {
  position: relative;
  flex: 0 0 auto;
  height: 6rem;
}
.screenshot-thumb-button {
  position: relative;
  display: block;
  height: 6rem;
  border-radius: var(--radius-lg);
  overflow: hidden;
  border: 1px solid var(--border);
  background: var(--bg-inset);
  padding: 0;
}
button.screenshot-thumb-button { cursor: pointer; }
button.screenshot-thumb-button:hover { border-color: var(--brand); }
.screenshot-thumb {
  height: 6rem;
  width: auto;
  display: block;
  margin-inline: auto;
  object-fit: cover;
}
.screenshot-content-badge {
  position: absolute;
  inset-inline-start: 0.25rem;
  bottom: 0.25rem;
  border-radius: var(--radius-full);
  padding: 0 0.375rem;
  background: rgb(0 0 0 / 0.7);
  color: #fff;
  font-size: 0.75rem;
  line-height: 1.125rem;
  pointer-events: none;
}

/* Edit mode: three full-size targets fit on the narrowest image. */
.shot-tile--own { cursor: grab; }
.shot-tile--own .screenshot-thumb-button { min-width: calc(3 * var(--detail-target) + 0.5rem); }
.shot-tile--site .screenshot-thumb-button { opacity: 0.45; }
.shot-tile--dragged { opacity: 0.5; }
.shot-tile--over .screenshot-thumb-button { border-color: var(--brand); box-shadow: inset 0 0 0 2px var(--brand); }
.shot-actions {
  position: absolute;
  inset-inline: 0.125rem;
  /* Clear of the strip's scroll bar, which covers the lowest part of an image. */
  bottom: 0.875rem;
  display: flex;
  justify-content: center;
}
.shot-action {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: var(--detail-target);
  height: var(--detail-target);
  background: var(--bg-surface);
  color: var(--text-primary);
  border: 1px solid var(--border-hover);
}
.shot-action:first-child { border-radius: var(--radius-md) 0 0 var(--radius-md); }
.shot-action:last-child { border-radius: 0 var(--radius-md) var(--radius-md) 0; }
.shot-action:not(:first-child) { border-left: 0; }
.shot-action:hover:not(:disabled) { background: var(--border-hover); }
.shot-action--remove { color: var(--danger-text); }
.shot-action:disabled { color: var(--text-muted); cursor: not-allowed; }
.shot-broken {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.25rem;
  padding: 0.75rem 0.5rem;
  font-size: 0.75rem;
  color: var(--text-secondary);
}
/* One line, so the buttons below it leave the words readable. */
.shot-tile--own .shot-broken { flex-direction: row; padding-block: 0.25rem; white-space: nowrap; }
.shots-btn:focus-visible,
.shot-action:focus-visible,
.screenshot-thumb-button:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.shot-action:focus-visible { outline-offset: -2px; z-index: 1; }
</style>
