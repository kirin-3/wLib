<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, nextTick, ref, useTemplateRef, watch } from "vue";
import { IconMovie } from "@tabler/icons-vue";
import type { GameRecord, WebMediaInfo } from "../services/api";
import { useWebMediaConversion } from "../composables/useWebMediaConversion";
import { t, tCountPlain } from "../i18n";
import { useModalKeyboard } from "../utils/modalKeyboard";
import {
  canConvert,
  ffmpegInstallHint,
  ffmpegProblem,
  initialStep,
  progressPercent,
  progressText,
  unsupportedText,
  type WebMediaStep,
} from "../utils/webMedia";

const isOpen = defineModel<boolean>({ required: true });
const props = defineProps<{
  game: GameRecord | null;
  media: WebMediaInfo | null;
  /** The launch result code that opened the dialog. */
  code: string;
}>();
const emit = defineEmits<{
  (event: "convert"): void;
  (event: "use-browser"): void;
  (event: "play-anyway"): void;
}>();

const dialog = useTemplateRef<HTMLElement>("dialog");
const step = ref<WebMediaStep>("choices");
const busy = ref(false);
const { webMediaStatus, cancel } = useWebMediaConversion();

const close = () => { isOpen.value = false; };
useModalKeyboard(dialog, () => isOpen.value, close);

watch(() => isOpen.value, async (open) => {
  if (!open) return;
  step.value = initialStep(props.code);
  busy.value = false;
  await nextTick();
  dialog.value?.focus();
});

const ffmpeg = computed(() => props.media?.ffmpeg ?? null);
const convertible = computed(() => canConvert(ffmpeg.value));
const problem = computed(() => ffmpegProblem(ffmpeg.value));
const hint = computed(() => ffmpegInstallHint(ffmpeg.value));
const status = computed(() => (props.game ? webMediaStatus.value[props.game.id] : undefined));
const running = computed(() => Boolean(status.value?.running));
const title = computed(() => {
  if (step.value === "progress") return running.value ? t("tools.videos.converting_videos") : t("tools.videos.video_conversion");
  return t("tools.videos.videos_cannot_play");
});

/** The parent starts the job, then sets `step` to progress through `showProgress`. */
const showProgress = () => { step.value = "progress"; };
defineExpose({ showProgress });

const confirmConvert = () => {
  if (busy.value) return;
  busy.value = true;
  emit("convert");
};

const choose = (event: "use-browser" | "play-anyway") => {
  if (busy.value) return;
  busy.value = true;
  if (event === "use-browser") emit("use-browser");
  else emit("play-anyway");
};

const stop = async () => {
  if (props.game) await cancel(props.game.id);
};
</script>

<template>
  <Teleport to="body">
    <div v-if="isOpen" class="fixed inset-0 z-[150] flex items-center justify-center p-4">
      <div class="absolute inset-0 bg-black/85" @click="close"></div>
      <section ref="dialog" role="dialog" aria-modal="true" aria-labelledby="web-media-title" tabindex="-1" class="media-dialog w-full max-w-lg rounded-2xl relative overflow-hidden flex flex-col max-h-[calc(var(--app-vh)*0.9)] outline-none">
        <div class="px-6 pt-6 pb-4 overflow-y-auto min-h-0 space-y-4">
          <div class="flex gap-4">
            <span class="media-icon" aria-hidden="true"><IconMovie class="w-5 h-5" /></span>
            <div class="min-w-0 pt-1">
              <h3 id="web-media-title" class="ui-dialog-title" style="color: var(--text-primary)">{{ title }}</h3>
              <p v-if="game" class="mt-1 text-sm truncate" style="color: var(--text-secondary)">{{ game.title }}</p>
            </div>
          </div>

          <template v-if="step === 'choices'">
            <p class="text-sm" style="color: var(--text-secondary)">{{ t("tools.videos.game_may_show_no_video", { unsupported: unsupportedText(media?.count ?? 0) }) }}</p>
            <div class="media-options" role="group" :aria-label="t('tools.videos.what_to_do')">
              <button v-if="convertible" type="button" class="media-option" :disabled="busy" @click="step = 'confirm'">
                <strong>{{ t("tools.videos.convert_videos") }}</strong>
                <span>{{ t("tools.videos.replaces_the_games_video_files") }}</span>
              </button>
              <button type="button" class="media-option" :disabled="busy" @click="choose('use-browser')">
                <strong>{{ t("tools.videos.use_system_browser") }}</strong>
                <span>{{ t("tools.videos.opens_this_game") }}</span>
              </button>
              <button type="button" class="media-option" :disabled="busy" @click="choose('play-anyway')">
                <strong>{{ t("tools.videos.play_anyway") }}</strong>
                <span>{{ t("tools.videos.starts_the_built_in_player") }}</span>
              </button>
            </div>
            <div v-if="!convertible" class="media-note rounded-lg p-3 text-sm" role="note">
              <p class="font-semibold" style="color: var(--text-primary)">{{ problem }}</p>
              <p class="mt-1" style="color: var(--text-secondary)">{{ hint.note }}</p>
              <code v-if="hint.command" class="media-code mt-2 block font-mono text-xs break-all select-all">{{ hint.command }}</code>
            </div>
          </template>

          <template v-else-if="step === 'confirm'">
            <p class="text-sm" style="color: var(--text-secondary)">{{ tCountPlain("tools.videos.wlib_converts", media?.count ?? 0) }}</p>
            <p class="media-warning rounded-lg p-3 text-sm font-semibold" role="alert">{{ t("tools.videos.original_video_files_are_replaced") }}</p>
          </template>

          <template v-else>
            <p class="text-sm" style="color: var(--text-secondary)">{{ status?.failed ? t("tools.videos.progress_failed", { progress: progressText(status), failed: status.failed }) : progressText(status) }}</p>
            <div class="media-bar h-2 rounded-(--radius-full) overflow-hidden" role="progressbar" :aria-valuenow="progressPercent(status)" aria-valuemin="0" aria-valuemax="100">
              <div class="media-bar-fill h-full" :style="{ width: `${progressPercent(status)}%` }"></div>
            </div>
            <p v-if="running && status?.current" class="font-mono text-xs break-all" style="color: var(--text-muted)">{{ status.current }}</p>
            <p v-if="running" class="text-xs" style="color: var(--text-muted)">{{ t("tools.videos.you_can_close_this_dialog") }}</p>
            <p v-if="status?.cancelled && running" class="text-xs" style="color: var(--text-muted)">{{ t("tools.videos.stopping_after_the_current_video") }}</p>
            <p v-if="status?.error" class="media-reason text-sm" role="alert">{{ status.error }}</p>
          </template>
        </div>

        <div class="px-6 py-4 flex flex-wrap items-center justify-end gap-3" style="border-top: 1px solid var(--border); background: var(--bg-inset)">
          <template v-if="step === 'choices'">
            <button class="ui-cancel-btn media-cancel px-5 py-2.5 rounded-lg text-sm" @click="close">{{ t("common.button.cancel") }}</button>
          </template>
          <template v-else-if="step === 'confirm'">
            <button class="ui-cancel-btn media-cancel px-5 py-2.5 rounded-lg text-sm" @click="step = 'choices'">{{ t("common.button.back") }}</button>
            <button class="ui-danger-btn ui-btn-solid px-5 py-2.5 rounded-lg text-sm font-bold" :disabled="busy" @click="confirmConvert">{{ t("tools.videos.replace_and_convert") }}</button>
          </template>
          <template v-else>
            <button v-if="running" class="media-secondary px-5 py-2.5 rounded-lg text-sm font-medium" :disabled="status?.cancelled" @click="stop">{{ t("tools.videos.cancel_conversion") }}</button>
            <button class="media-primary ui-btn-solid px-5 py-2.5 rounded-lg text-sm font-bold" @click="close">{{ t("common.button.close") }}</button>
          </template>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.media-dialog { background: var(--bg-surface); border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border)); box-shadow: var(--shadow-modal); }
.media-icon { display: inline-flex; align-items: center; justify-content: center; width: 2.5rem; height: 2.5rem; flex-shrink: 0; border-radius: var(--radius-full); background: var(--brand-glow); color: var(--brand); }
.media-note { background: var(--bg-inset); border: 1px solid var(--border); }
.media-code { background: var(--bg-overlay); color: var(--text-primary); border-radius: var(--radius-md); padding: 0.375rem 0.5rem; }
.media-warning { background: var(--danger-bg); border: 1px solid var(--danger-border); color: var(--danger-text); }
.media-reason { color: var(--danger-text); }
.media-bar { background: var(--bg-inset); border: 1px solid var(--border); }
.media-bar-fill { background: var(--brand); transition: width 0.3s ease; }
.media-options { display: grid; gap: 0.5rem; }
.media-option { display: block; width: 100%; text-align: left; padding: 0.75rem 1rem; border-radius: var(--radius-lg); border: 1px solid var(--border); background: var(--bg-inset); color: var(--text-primary); font-size: 0.875rem; }
.media-option:hover:not(:disabled) { border-color: var(--border-hover); background: var(--bg-raised); }
.media-option:disabled { opacity: 0.5; cursor: not-allowed; }
.media-option:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.media-option span { display: block; margin-top: 0.25rem; color: var(--text-secondary); font-size: 0.8125rem; }
.media-secondary { color: var(--text-primary); border: var(--button-border-width) solid var(--quiet-button-border, var(--border)); }
.media-secondary:hover:not(:disabled) { background: var(--bg-overlay); }
.media-primary { background: var(--brand); color: var(--on-brand); box-shadow: var(--shadow-brand); }
.media-primary:hover:not(:disabled) { filter: brightness(1.08); }
.media-secondary:disabled, .media-primary:disabled { opacity: 0.5; cursor: not-allowed; }
.media-cancel:focus-visible, .media-secondary:focus-visible, .media-primary:focus-visible { outline: none; box-shadow: 0 0 0 3px var(--focus-ring); }
</style>
