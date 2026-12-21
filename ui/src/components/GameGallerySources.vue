<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Game details → Info → "Where screenshots come from": follow the automatic
     order, show one source, or combine sources in an order. The parent passes
     the gallery answer it already has, so opening this section sends no
     bridge request. Each source row previews its first images (up to 4, from
     the same answer); they load only while the section is open, follow Local
     only and the site and content switches, and LewdCorner has none. A click
     opens the image large; "Show only these" picks that one source. Each
     change saves at once and can be undone; a locked gallery keeps its saved
     images until unlock. Your screenshot links always stay. -->
<script setup lang="ts">
import { IconChevronDown } from "@tabler/icons-vue";
import { computed, nextTick, ref, watch } from "vue";
import {
  api,
  type GameGalleryChoiceResponse,
  type GameGalleryPreview,
  type GameGallerySource,
  type GameScreenshotsResponse,
} from "../services/api";
import ScreenshotLightbox from "./ScreenshotLightbox.vue";
import {
  GALLERY_MODES,
  GALLERY_MODE_HINTS,
  GALLERY_MODE_LABELS,
  moveCombined,
  normalizeChoice,
  orderedRows,
  toggleCombined,
  withMode,
  withSource,
  type GalleryChoice,
  type GalleryMode,
} from "../utils/galleryChoice";
import { displayScreenshots } from "../utils/screenshots";
import { notifyError, notifyUndo } from "../utils/toast";

const props = defineProps<{
  gameId: number;
  /** The last gallery answer of the game details, or null while it loads. */
  gallery: GameScreenshotsResponse | null;
  busy?: boolean | undefined;
}>();
const emit = defineEmits<{
  (event: "changed", gallery: GameScreenshotsResponse): void;
}>();

const open = ref(false);
const acting = ref(false);
const actionError = ref("");
const failedPreviews = ref<ReadonlySet<string>>(new Set());
const lightbox = ref<{ images: string[]; index: number } | null>(null);

const choice = computed<GalleryChoice>(() => normalizeChoice(props.gallery?.gallery_choice));
const rows = computed<GameGallerySource[]>(() => orderedRows(props.gallery?.gallery_sources ?? [], choice.value));
const available = computed(() => rows.value.filter((row) => row.count > 0).map((row) => row.id));
const disabled = computed(() => acting.value || !!props.busy || !props.gallery);
const summaryText = computed(() =>
  props.gallery && props.gallery.gallery_choice_default === false ? GALLERY_MODE_LABELS[choice.value.mode] : "",
);
watch(() => props.gameId, () => {
  lightbox.value = null;
  failedPreviews.value = new Set();
});
const previewOf = (row: GameGallerySource): GameGalleryPreview[] =>
  displayScreenshots(row.preview ?? []).filter((image) => !failedPreviews.value.has(image.thumb));
const previewFailed = (image: GameGalleryPreview) => {
  failedPreviews.value = new Set([...failedPreviews.value, image.thumb]);
};
let previewOpener: HTMLElement | null = null;
const openPreview = (row: GameGallerySource, index: number, event: Event) => {
  previewOpener = event.currentTarget instanceof HTMLElement ? event.currentTarget : null;
  lightbox.value = { images: previewOf(row).map((image) => image.full), index };
};
const closePreview = () => {
  lightbox.value = null;
  const opener = previewOpener;
  previewOpener = null;
  // Back to the image that opened the viewer, not the top of the dialog.
  void nextTick(() => opener?.isConnected && opener.focus());
};
/** True when the shown screenshots already come only from this source. */
const showsOnly = (row: GameGallerySource) =>
  (choice.value.mode === "provider" && choice.value.sources[0] === row.id) ||
  (row.shown && !rows.value.some((other) => other.id !== row.id && other.shown));
const countText = (row: GameGallerySource): string => {
  const count = `${row.count} ${row.count === 1 ? "image" : "images"}`;
  if (!row.count) return row.id === "stored" ? "No saved screenshots" : "No images now";
  return row.shown ? `${count} · shown` : count;
};

const save = async (next: GalleryChoice | null, message: string) => {
  if (!next || disabled.value) return;
  const gameId = props.gameId;
  acting.value = true;
  actionError.value = "";
  try {
    const result: GameGalleryChoiceResponse = await api.setGameGalleryChoice(gameId, next);
    if (!result.success) {
      if (props.gameId === gameId) actionError.value = result.error || "Could not change the gallery.";
      return;
    }
    if (props.gameId === gameId && result.changed) emit("changed", result);
    const token = result.undo_token;
    if (result.changed && token) {
      notifyUndo(message, async () => {
        const undone = await api.undoGameGalleryChoice(token);
        if (!undone.success) throw new Error(undone.error || "Could not undo the change");
        if (props.gameId === gameId) emit("changed", undone);
      });
    }
  } catch (error) {
    notifyError(error instanceof Error ? error.message : String(error));
  } finally {
    acting.value = false;
  }
};

const setMode = (mode: GalleryMode) => {
  if (mode === choice.value.mode) return;
  void save(withMode(choice.value, mode, available.value), `Screenshots now use: ${GALLERY_MODE_LABELS[mode].toLowerCase()}.`);
};
const pick = (row: GameGallerySource) =>
  void save(withSource(choice.value, row.id), `Screenshots now come from ${row.display_name}.`);
const toggle = (row: GameGallerySource, on: boolean) =>
  void save(
    toggleCombined(choice.value, row.id, on),
    on ? `${row.display_name} adds screenshots.` : `${row.display_name} no longer adds screenshots.`,
  );
const move = (row: GameGallerySource, delta: -1 | 1) =>
  void save(moveCombined(choice.value, row.id, delta), `${row.display_name} moved in the screenshot order.`);
const reset = () => void save({ mode: "auto", sources: [] }, "Screenshots follow the automatic order again.");
const showOnly = (row: GameGallerySource) =>
  void save({ mode: "provider", sources: [row.id] }, `Screenshots now come only from ${row.display_name}.`);
</script>

<template>
  <section class="gallery-sources space-y-3" aria-labelledby="gallery-sources-heading" data-testid="gallery-sources">
    <h3 id="gallery-sources-heading" class="detail-group-heading">
      <button type="button" class="gallery-sources-toggle source-disclosure" :aria-expanded="open" aria-controls="gallery-sources-body"
        data-testid="gallery-sources-toggle" @click="open = !open">
        <span class="source-disclosure-text">
          <span class="source-disclosure-title">Where screenshots come from</span>
          <span class="source-disclosure-summary">{{ summaryText || "Same as the library setting" }}</span>
        </span>
        <IconChevronDown class="source-disclosure-chevron" aria-hidden="true" />
      </button>
    </h3>
    <div v-if="open" id="gallery-sources-body" class="space-y-3">
      <p class="text-xs" style="color: var(--text-muted)">
        Choose which sources make this game's screenshots. Your screenshot links always show first.
      </p>
      <p v-if="!gallery" class="text-xs" style="color: var(--text-muted)">Loading…</p>
      <template v-else>
        <p v-if="gallery.locked" class="gallery-sources-note" data-testid="gallery-sources-locked">
          The screenshots are locked. Your choice is saved now and changes the screenshots after you unlock them.
        </p>
        <p v-if="(gallery.hidden_count ?? 0) > 0" class="gallery-sources-note" data-testid="gallery-sources-hidden">
          {{ gallery.hidden_count }} {{ gallery.hidden_count === 1 ? "image is" : "images are" }} hidden by the artwork
          content settings of this device (Settings → Sources).
        </p>

        <fieldset class="gallery-sources-modes">
          <legend class="gallery-sources-label">Screenshot sources</legend>
          <label v-for="mode in GALLERY_MODES" :key="mode" class="gallery-sources-mode">
            <input type="radio" name="gallery-sources-mode" :value="mode" :checked="choice.mode === mode"
              :disabled="disabled || (mode !== 'auto' && !available.length)" :data-testid="`gallery-mode-${mode}`"
              @change="setMode(mode)" />
            <span>
              <span class="gallery-sources-mode-name">{{ GALLERY_MODE_LABELS[mode] }}</span>
              <span class="gallery-sources-mode-hint">{{ GALLERY_MODE_HINTS[mode] }}</span>
            </span>
          </label>
        </fieldset>

        <ul class="gallery-sources-list" aria-label="Screenshot sources">
          <li v-for="(row, index) in rows" :key="row.id" class="gallery-sources-row" :data-site="row.id"
            :data-empty="row.count ? undefined : 'true'">
            <label v-if="choice.mode === 'provider'" class="gallery-sources-check">
              <input type="radio" name="gallery-sources-provider" :checked="choice.sources[0] === row.id"
                :disabled="disabled || !row.count" :aria-label="`Show screenshots from ${row.display_name}`"
                :data-testid="`gallery-pick-${row.id}`" @change="pick(row)" />
            </label>
            <label v-else-if="choice.mode === 'combine'" class="gallery-sources-check">
              <input type="checkbox" :checked="choice.sources.includes(row.id)"
                :disabled="disabled || (!row.count && !choice.sources.includes(row.id))"
                :aria-label="`${row.display_name} adds screenshots`" :data-testid="`gallery-source-${row.id}`"
                @change="toggle(row, ($event.target as HTMLInputElement).checked)" />
            </label>
            <div class="min-w-0 flex-1 space-y-2">
              <div>
                <p class="gallery-sources-name">{{ row.display_name }}</p>
                <p class="gallery-sources-detail">{{ countText(row) }}</p>
              </div>
              <div v-if="previewOf(row).length" class="gallery-sources-previews" role="group"
                :aria-label="`${row.display_name} screenshots`" :data-testid="`gallery-preview-${row.id}`">
                <button v-for="(image, i) in previewOf(row)" :key="image.thumb" type="button" class="gallery-sources-thumb"
                  :data-content="image.content || undefined"
                  :aria-label="`Open ${row.display_name} screenshot ${i + 1} of ${previewOf(row).length}`"
                  @click="openPreview(row, i, $event)">
                  <img :src="image.thumb" alt="" loading="lazy" decoding="async" @error="previewFailed(image)" />
                </button>
              </div>
              <button v-if="row.count && !showsOnly(row)" type="button" class="gs-btn" :disabled="disabled"
                :aria-label="`Show only the ${row.display_name} screenshots`" :data-testid="`gallery-only-${row.id}`"
                @click="showOnly(row)">Show only these</button>
            </div>
            <div v-if="choice.mode === 'combine' && choice.sources.includes(row.id)" class="gallery-sources-actions">
              <button type="button" class="gs-btn" :disabled="disabled || index === 0"
                :aria-label="`Move ${row.display_name} up`" :data-testid="`gallery-source-up-${row.id}`"
                @click="move(row, -1)">Up</button>
              <button type="button" class="gs-btn" :disabled="disabled || index >= choice.sources.length - 1"
                :aria-label="`Move ${row.display_name} down`" :data-testid="`gallery-source-down-${row.id}`"
                @click="move(row, 1)">Down</button>
            </div>
          </li>
        </ul>

        <p v-if="actionError" class="text-xs" role="alert" style="color: var(--danger-text)" data-testid="gallery-sources-error">
          {{ actionError }}
        </p>
        <button v-if="gallery.gallery_choice_default === false" type="button" class="gs-btn" :disabled="disabled"
          data-testid="gallery-sources-reset" @click="reset">Use the automatic order</button>
      </template>
      <ScreenshotLightbox :images="lightbox?.images ?? []" :start-index="lightbox ? lightbox.index : null"
        @close="closePreview" />
    </div>
  </section>
</template>

<style scoped>
.gallery-sources-mode-hint,
.gallery-sources-detail {
  color: var(--text-muted);
  font-size: 0.75rem;
  font-weight: 400;
  text-transform: none;
  letter-spacing: normal;
}
.gallery-sources-previews {
  display: flex;
  flex-wrap: wrap;
  gap: 0.375rem;
}
.gallery-sources-thumb {
  width: 6rem;
  height: 3.375rem;
  overflow: hidden;
  border: 1px solid var(--border);
  border-radius: 0.25rem;
  background: var(--bg-raised);
}
.gallery-sources-thumb:hover {
  border-color: color-mix(in srgb, var(--brand) 50%, var(--border));
}
.gallery-sources-thumb:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.gallery-sources-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.gallery-sources-mode-hint {
  display: block;
}
.gallery-sources-note {
  border: 1px solid var(--border);
  border-radius: 0.375rem;
  background: var(--bg-inset);
  color: var(--text-secondary);
  font-size: 0.75rem;
  padding: 0.5rem 0.75rem;
}
.gallery-sources-modes {
  display: grid;
  gap: 0.375rem;
  border: 0;
  margin: 0;
  padding: 0;
}
.gallery-sources-label {
  display: block;
  margin-bottom: 0.375rem;
  color: var(--text-primary);
  font-size: 0.8125rem;
  font-weight: 600;
}
.gallery-sources-mode {
  display: flex;
  align-items: flex-start;
  gap: 0.5rem;
  min-height: var(--detail-target, 2.25rem);
  font-size: 0.8125rem;
  color: var(--text-secondary);
  cursor: pointer;
}
.gallery-sources-mode input,
.gallery-sources-check input {
  margin-top: 0.2rem;
  accent-color: var(--brand);
}
.gallery-sources-mode-name {
  display: block;
  color: var(--text-primary);
}
.gallery-sources-list {
  display: grid;
  gap: 0.375rem;
  list-style: none;
  margin: 0;
  padding: 0;
}
.gallery-sources-row {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  border: 1px solid var(--border);
  border-radius: 0.5rem;
  padding: 0.375rem 0.75rem;
}
.gallery-sources-row[data-empty="true"] {
  border-style: dashed;
}
.gallery-sources-check {
  display: inline-flex;
  align-items: center;
  min-height: var(--detail-target, 2.25rem);
}
.gallery-sources-name {
  color: var(--text-primary);
  font-size: 0.8125rem;
  overflow-wrap: anywhere;
}
.gallery-sources-actions {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 0.375rem;
}
.gs-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: var(--detail-target, 2.25rem);
  padding: 0.25rem 0.625rem;
  border-radius: 0.375rem;
  font-size: 0.75rem;
  font-weight: 500;
  color: var(--text-secondary);
  background: var(--bg-raised);
  border: 1px solid var(--border);
  transition: color 0.15s ease, background-color 0.15s ease, border-color 0.15s ease;
}
.gs-btn:hover:not(:disabled) {
  color: var(--brand-text);
  border-color: color-mix(in srgb, var(--brand) 50%, var(--border));
  background: var(--bg-overlay);
}
.gs-btn:focus-visible,
.gallery-sources-mode input:focus-visible,
.gallery-sources-check input:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.gs-btn:disabled {
  color: var(--text-muted);
  border-style: dashed;
  cursor: not-allowed;
}
</style>
