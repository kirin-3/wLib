<script setup lang="ts">
// SPDX-License-Identifier: GPL-3.0-or-later
// A soft, dimmed version of a cover behind the content of its positioned parent. The parent passes the image that
// it already loaded, so there is no second request. It is drawn once per cover into two tiny canvases (one per
// theme), which CSS stretches: the blur never runs again, also when the page scrolls or the theme changes. A canvas
// is never read, so a cover from another site works without CORS (do not add crossorigin to the image).
import { onBeforeUnmount, ref, useTemplateRef, watch } from "vue";

export interface LoadedCover {
  image: HTMLImageElement;
  src: string;
}

const props = defineProps<{ cover: LoadedCover | null }>();

const WIDTH = 64;
const HEIGHT = 36;
// The blur pulls clear pixels in from the edges, so the cover is drawn a little larger than the canvas.
const BLEED = 6;
// The brightest channel in the dark theme and the darkest in the light theme. With the surface layer in the CSS
// below, header text keeps 4.5:1 on any cover (tests/game_detail_backdrop_ui_check.js measures it).
const DARK_LIMIT = "rgb(104 104 104)";
const LIGHT_LIMIT = "rgb(148 148 148)";

const dark = useTemplateRef<HTMLCanvasElement>("dark");
const light = useTemplateRef<HTMLCanvasElement>("light");
const ready = ref(false);
let drawn = "";
let turn = 0;

function limit(context: CanvasRenderingContext2D, mode: "darken" | "lighten", color: string): void {
  context.globalCompositeOperation = mode;
  context.fillStyle = color;
  context.fillRect(0, 0, WIDTH, HEIGHT);
  context.globalCompositeOperation = "source-over";
}

function draw(cover: LoadedCover, onDark: CanvasRenderingContext2D, onLight: CanvasRenderingContext2D): void {
  // An opaque base, so a transparent cover does not leave holes.
  onDark.fillStyle = "rgb(60 60 70)";
  onDark.fillRect(0, 0, WIDTH, HEIGHT);
  onDark.filter = "blur(2.5px) saturate(1.3)";
  // drawImage takes one still frame of an animated cover.
  onDark.drawImage(cover.image, -BLEED, -BLEED, WIDTH + 2 * BLEED, HEIGHT + 2 * BLEED);
  onDark.filter = "none";
  onLight.drawImage(onDark.canvas, 0, 0);
  limit(onDark, "darken", DARK_LIMIT);
  limit(onLight, "lighten", LIGHT_LIMIT);
  ready.value = true;
}

watch(
  [dark, light, () => props.cover],
  ([darkCanvas, lightCanvas, cover]) => {
    if (cover && darkCanvas && lightCanvas && cover.src === drawn) return;
    const current = ++turn;
    ready.value = false;
    drawn = "";
    if (!cover || !darkCanvas || !lightCanvas) return;
    drawn = cover.src;
    const onDark = darkCanvas.getContext("2d");
    const onLight = lightCanvas.getContext("2d");
    if (!onDark || !onLight) return;
    // Drawing decodes the whole cover, about 45 ms for 1920 x 1080. The window opens first.
    const run = () => { if (current === turn) draw(cover, onDark, onLight); };
    requestAnimationFrame(() => requestAnimationFrame(() => requestIdleCallback(run, { timeout: 500 })));
  },
  { immediate: true, flush: "post" },
);

onBeforeUnmount(() => { turn++; });
</script>

<template>
  <div v-if="cover" class="cover-backdrop" aria-hidden="true" data-testid="cover-backdrop" :data-ready="ready || undefined">
    <canvas ref="dark" class="cover-backdrop-dark" :width="WIDTH" :height="HEIGHT"></canvas>
    <canvas ref="light" class="cover-backdrop-light" :width="WIDTH" :height="HEIGHT"></canvas>
  </div>
</template>

<style scoped>
.cover-backdrop {
  position: absolute;
  inset: 0;
  overflow: hidden;
  pointer-events: none;
}
/* Clear until the cover is drawn, so the last cover never shows for a new one. */
.cover-backdrop:not([data-ready]) canvas {
  visibility: hidden;
}
.cover-backdrop canvas {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}
/* The window color over the cover, solid at the bottom, so the picture has no edge there. */
.cover-backdrop::after {
  content: "";
  position: absolute;
  inset: 0;
  background: linear-gradient(
    to bottom,
    color-mix(in srgb, var(--bg-surface) 60%, transparent) 0%,
    color-mix(in srgb, var(--bg-surface) 66%, transparent) 50%,
    var(--bg-surface) 100%
  );
}
.cover-backdrop .cover-backdrop-light,
.light .cover-backdrop .cover-backdrop-dark {
  display: none;
}
.light .cover-backdrop .cover-backdrop-light {
  display: block;
}
</style>
