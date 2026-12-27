<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// The wLib logo. New style: the drawing of wlib.app, in the colors --logo-a and --logo-b; `word` adds the name.
// Classic: one file per theme. Both are on the page and CSS shows one, so a theme switch needs no reload.
import { stylePreference } from "../utils/stylePreference";

withDefaults(defineProps<{ alt?: string; word?: boolean }>(), { alt: "", word: false });
</script>

<template>
  <svg
    v-if="stylePreference === 'ink'"
    class="app-logo"
    :viewBox="word ? '0 40 625 176' : '0 40 256 176'"
    :role="alt ? 'img' : undefined"
    :aria-label="alt || undefined"
    :aria-hidden="alt ? undefined : true"
  >
    <path fill="var(--logo-a)" d="m3.17 44.38l49.32-0.01 28.68 91.7-25.71 56.31h-0.37z"/>
    <path fill="var(--logo-a)" d="m203.08 44.37l49.92 0.01-59.41 166.7-13.01-0.2c-20.37 0-29.62-13.05-34.66-28.99l-15.83-54.23 33.52-20.48 11.71 23.6z"/>
    <path fill="var(--logo-b)" stroke="var(--logo-a)" stroke-width="7" stroke-linejoin="round" d="m130.86 127.91l-2.43 0.89c-0.69-3.59-1.62-8.09-1.62-8.09-5.39 11.73-17.9 24.08-25.73 38.32-2.16 3.96-2.29 8.74 0.34 11.88 2.62 3.14 2.3 10.47 1.6 11.92-3.56 7.13-5.88 17.54-6.2 28.05h-4.46v-19.78c-5.15 1.53-9.75 10.71-14.22 17.03-1.96 2.05-4.02 2.75-7.53 2.61-5.5-0.22-12.14 0-19.44-0.25-4.46-0.14-6.06-2.77-5.78-5.76 0.32-4.64 2.9-6.7 9.53-8.01 5.79-1.19 7.7-1.91 9.09-6 2.44-7.34 13.27-26.81 15.8-34.15l28.5-80.47c3.88-9.61 10.9-14.39 18.88-13.91 7.48 0.48 12.53 4.72 16.13 11.22l20.4 33.77c-6.64 8.93-17.61 17.13-32.86 20.73z"/>
    <path fill="none" stroke="var(--logo-b)" stroke-width="4.5" stroke-linecap="round" stroke-linejoin="round" d="m13.88 51.56h32.95l26.08 86.35"/>
    <path fill="none" stroke="var(--logo-b)" stroke-width="4.5" stroke-linecap="round" stroke-linejoin="round" d="m209.11 51.81h32.81l-53.37 151.27"/>
    <path fill="none" stroke="var(--logo-a)" stroke-width="5" stroke-linecap="round" stroke-linejoin="round" d="m129.07 71.72c-7.34-2.26-11.39 0.34-12.39 6.02"/>
    <path fill="none" stroke="var(--logo-a)" stroke-width="5" stroke-linecap="round" stroke-linejoin="round" d="m129.07 96.22c1.11 9.89-0.86 18.82-0.86 18.82"/>
    <path fill="none" stroke="var(--logo-a)" stroke-width="5" stroke-linecap="round" stroke-linejoin="round" d="m155.79 105.62c-5.11 5.68-8.67 8.31-17.76 12.3"/>
    <path fill="none" stroke="var(--logo-a)" stroke-width="5" stroke-linecap="round" stroke-linejoin="round" d="m162.01 110.93c7.11 11.98 16.8 27.98 24.14 48.18"/>
    <path fill="none" stroke="var(--logo-a)" stroke-width="5" stroke-linecap="round" stroke-linejoin="round" d="m103.11 182.62c-11.78 1.14-19 5.45-27.92 21.32-1.71 2.25-4.08 2.58-6.36 2.58h-22.12"/>
    <path v-if="word" fill="var(--logo-a)" d="M286.2 213 268.9 69.4H298.3L307.7 146.6L316.1 69.4H348.9L358.8 146.6L366.7 69.4H396.2L378.7 213H342.6L332.2 131.5L323.2 213ZM408.2 213V44.5H441.9V184.3H476.6V213ZM485.4 60.6V32.1H519.7V60.6ZM485.4 213V69.4H519.7V213ZM590.6 214.5Q582.2 214.5 576.9 210.4Q571.7 206.2 568.5 197.7V213H533.6V44.5H568.5V84.7Q571.7 76.8 577.3 72.3Q582.9 67.9 593.3 67.9Q607.4 67.9 613.1 78.1Q618.9 88.4 618.9 104.9V175.6Q618.9 186.6 615.9 195.4Q612.9 204.3 606.6 209.4Q600.4 214.5 590.6 214.5ZM576.4 187.8Q581.9 187.8 583 182.5Q584.2 177.1 584.2 169.3V113.2Q584.2 105.2 583 99.9Q581.9 94.6 576.5 94.6Q571 94.6 569.7 100Q568.5 105.4 568.5 113.2V169.3Q568.5 177 569.7 182.4Q571 187.8 576.4 187.8Z" />
  </svg>
  <span v-else class="app-logo">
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
