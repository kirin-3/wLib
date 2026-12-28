<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed } from "vue";
import { IconFolderShare } from "@tabler/icons-vue";
import { formatFixed, t } from "../../i18n";
import type { MoveStatus } from "../../services/api";
import { isCopying, moveProgressText } from "../../utils/gameFiles";

const props = defineProps<{ status: MoveStatus | null }>();
const emit = defineEmits<{ cancel: [all: boolean] }>();

const current = computed(() => props.status?.current ?? null);
const percent = computed(() => {
  const item = current.value;
  return item && item.bytes_total > 0 ? Math.min(100, Math.floor((item.bytes_done / item.bytes_total) * 100)) : 0;
});
const copying = computed(() => isCopying(props.status));
const progressText = computed(() => moveProgressText(props.status));
const waitingCount = computed(() => props.status?.waiting.length ?? 0);
</script>

<template>
  <div v-if="status?.running" class="move-panel flex flex-wrap items-center gap-3 p-3 rounded-xl" role="region" :aria-label="t('library.move_queue.game_moves')" aria-live="polite">
    <IconFolderShare class="ui-action-icon shrink-0" style="color: var(--brand)" aria-hidden="true" />
    <div class="min-w-0 flex-1">
      <div class="flex flex-wrap items-baseline gap-x-2 text-sm">
        <strong style="color: var(--text-primary)">{{ copying
          ? t("library.move_queue.copying_of", { number: status.position || 1, total: status.total || 1 })
          : t("library.move_queue.moving_of", { number: status.position || 1, total: status.total || 1 }) }}</strong>
        <span v-if="current" class="truncate" style="color: var(--text-secondary)">{{ current.title }}</span>
      </div>
      <div class="move-track mt-1.5" role="progressbar" :aria-valuenow="percent" aria-valuemin="0" aria-valuemax="100" :aria-label="current ? (copying ? t('library.move_queue.copying_game', { title: current.title }) : t('library.move_queue.moving_game', { title: current.title })) : t('library.move_queue.moving_games')">
        <div class="move-fill" :style="{ width: `${percent}%` }"></div>
      </div>
      <div class="mt-1 text-xs" style="color: var(--text-muted)">
        {{ progressText }}<span v-if="waitingCount">{{ " " }}{{ t("library.move_queue.waiting", { waiting_count: formatFixed(waitingCount) }) }}</span>
      </div>
    </div>
    <button class="ui-action-btn move-btn px-3 py-1.5 rounded-lg text-sm font-medium ui-hover-surface" :disabled="!current" @click="emit('cancel', false)">{{ t("common.button.cancel") }}</button>
    <button v-if="waitingCount" class="ui-action-btn move-btn move-danger px-3 py-1.5 rounded-lg text-sm font-medium ui-hover-surface" @click="emit('cancel', true)">{{ t("library.move_queue.cancel_all") }}</button>
  </div>
</template>

<style scoped>
.move-panel { background: var(--bg-surface); border: 1px solid var(--border-hover); box-shadow: var(--shadow-card); }
.move-track { height: 0.375rem; border-radius: var(--radius-full); background: var(--bg-inset); overflow: hidden; }
.move-fill { height: 100%; background: var(--brand); transition: width 0.4s ease; }
.move-btn { color: var(--text-primary); border: var(--button-border-width) solid var(--quiet-button-border, var(--border)); }
/* Disabled: flat, muted text and a dashed edge (DESIGN.md), never faded. */
.move-btn:disabled { background: var(--bg-raised); color: var(--text-muted); border-color: transparent; outline: 1px dashed var(--border-hover); outline-offset: -1px; cursor: not-allowed; }
.move-danger { color: var(--danger-text); border-color: var(--danger-border); }
.move-btn:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
</style>
