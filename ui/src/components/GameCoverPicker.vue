<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Game details → Info → Cover image → "Choose from sources…": each source's
     cover and the store artwork that can be a cover, with source, role, size
     and content class. Nothing loads until the user opens the list; images
     load lazily. "Use this cover" follows that listing (or artwork role) for
     this game and can be undone. A local cover file stays in front until the
     user removes it. Browsing a locked cover changes nothing. -->
<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { lowerInEnglish, t, tCountPlain } from "../i18n";
import { api, type GameCoverCandidate, type GameCoverCandidatesResponse } from "../services/api";
import { contentLabel } from "../utils/galleryChoice";
import { notifyError, notifyUndo } from "../utils/toast";

const props = defineProps<{
  gameId: number;
  busy?: boolean | undefined;
}>();
const emit = defineEmits<{
  (event: "changed"): void;
}>();

const open = ref(false);
const data = ref<GameCoverCandidatesResponse | null>(null);
const loadError = ref("");
const actionError = ref("");
const acting = ref(false);
let request = 0;

const load = async () => {
  const current = ++request;
  try {
    const result = await api.getGameCoverCandidates(props.gameId);
    if (current !== request) return;
    if (!result.success) throw new Error(result.error || t("game.cover.could_not_read_the_covers"));
    data.value = result;
    loadError.value = "";
  } catch (error) {
    if (current === request) loadError.value = error instanceof Error ? error.message : String(error);
  }
};

watch(
  () => [open.value, props.gameId] as const,
  ([isOpen]) => {
    if (isOpen) void load();
  },
);
watch(() => props.gameId, () => {
  data.value = null;
  actionError.value = "";
  open.value = false;
});

const candidates = computed<GameCoverCandidate[]>(() => data.value?.candidates ?? []);
const disabled = computed(() => acting.value || !!props.busy || !!data.value?.locked);
const failed = ref<Set<string>>(new Set());
const sizeText = (item: GameCoverCandidate): string =>
  item.width && item.height ? `${item.width} × ${item.height}` : t("game.cover.size_unknown");

const run = async (choice: string, message: string) => {
  if (disabled.value) return;
  const gameId = props.gameId;
  acting.value = true;
  actionError.value = "";
  try {
    const result = await api.setGameFieldChoice(gameId, "cover_image_path", choice);
    if (!result.success) {
      if (props.gameId === gameId) actionError.value = result.error || t("game.cover.could_not_change_the_cover");
      return;
    }
    if (props.gameId === gameId) {
      emit("changed");
      await load();
    }
    const previous = result.previous;
    if (result.changed && previous) {
      notifyUndo(message, async () => {
        const undone = await api.updateGame(gameId, previous);
        if (!undone.success) throw new Error(undone.error || t("frame.undo_change_failed"));
        if (props.gameId === gameId) {
          emit("changed");
          if (open.value) await load();
        }
      });
    }
  } catch (error) {
    notifyError(error instanceof Error ? error.message : String(error));
  } finally {
    acting.value = false;
  }
};

const use = (item: GameCoverCandidate) =>
  void run(item.choice, t("game.cover.cover_follows_for_this_game", { display_name: item.display_name, choice: lowerInEnglish(item.role_label) }));
const inherit = () => void run("", t("game.cover.cover_uses_the_source_order"));
</script>

<template>
  <div class="cover-picker" data-testid="cover-picker">
    <button type="button" class="ui-card-btn" :aria-expanded="open" aria-controls="cover-picker-body"
      data-testid="cover-picker-toggle" @click="open = !open">
      {{ open ? t("game.cover.hide_source_covers") : t("game.cover.choose_from_sources") }}
    </button>
    <div v-if="open" id="cover-picker-body" class="cover-picker-body space-y-2">
      <p v-if="loadError" class="text-xs" role="alert" style="color: var(--danger-text)">{{ loadError }}</p>
      <p v-if="!data && !loadError" class="text-xs" style="color: var(--text-muted)">{{ t("game.cover.loading") }}</p>
      <template v-if="data">
        <p v-if="data.locked" class="cover-picker-note" data-testid="cover-picker-locked">
          {{ t("game.cover.cover_is_locked") }}
        </p>
        <p v-if="data.local_cover" class="cover-picker-note" data-testid="cover-picker-local">
          {{ t("game.cover.your_local_cover_file_shows") }}
        </p>
        <p v-else-if="data.local_cover_missing" class="cover-picker-note" data-testid="cover-picker-local-missing">
          {{ t("game.cover.local_cover_file") }}
        </p>
        <p v-if="(data.hidden_count ?? 0) > 0" class="cover-picker-note" data-testid="cover-picker-hidden">
          {{ tCountPlain("game.cover.covers_are_hidden", data.hidden_count ?? 0) }}
        </p>
        <p v-if="!candidates.length" class="text-xs" style="color: var(--text-muted)" data-testid="cover-picker-empty">
          {{ t("game.cover.no_source_has_a_cover") }}
        </p>
        <ul v-else class="cover-picker-list" :aria-label="t('game.cover.source_covers')">
          <li v-for="item in candidates" :key="item.choice" class="cover-picker-item" :data-choice="item.choice"
            :data-chosen="item.chosen ? 'true' : undefined">
            <div class="cover-picker-frame">
              <img v-if="item.url && !failed.has(item.choice)" :src="item.url" alt="" loading="lazy" decoding="async"
                class="cover-picker-image" @error="failed = new Set([...failed, item.choice])" />
              <span v-else class="cover-picker-missing">{{ t("game.cover.no_preview") }}</span>
            </div>
            <div class="min-w-0 flex-1 space-y-0.5">
              <p class="cover-picker-name">{{ item.display_name }} · {{ item.role_label }}</p>
              <p class="cover-picker-detail">
                {{ sizeText(item) }}
                <span v-if="contentLabel(item.content)" class="cover-picker-badge" :data-content="item.content">
                  {{ contentLabel(item.content) }}
                </span>
              </p>
              <p v-if="item.current || item.chosen" class="cover-picker-detail">
                {{ item.chosen ? t("game.cover.your_choice") : "" }}{{ item.chosen && item.current ? " · " : "" }}{{ item.current ? t("game.cover.shown_now") : "" }}
              </p>
              <button type="button" class="ui-card-btn" :disabled="disabled || item.chosen"
                :aria-label="t('game.cover.use_the_as_the_cover', { display_name: item.display_name, choice: lowerInEnglish(item.role_label) })"
                :data-testid="`cover-use-${item.choice}`" @click="use(item)">
                {{ t("game.cover.use_this_cover") }}
              </button>
            </div>
          </li>
        </ul>
        <p v-if="actionError" class="text-xs" role="alert" style="color: var(--danger-text)" data-testid="cover-picker-error">
          {{ actionError }}
        </p>
        <button v-if="data.choice" type="button" class="ui-card-btn" :disabled="disabled" data-testid="cover-picker-inherit"
          @click="inherit">{{ t("game.cover.use_the_source_order") }}</button>
      </template>
    </div>
  </div>
</template>

<style scoped>
.cover-picker-body {
  margin-top: 0.5rem;
}
.cover-picker-note {
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-inset);
  color: var(--text-secondary);
  font-size: 0.75rem;
  padding: 0.5rem 0.75rem;
}
.cover-picker-list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 16rem), 1fr));
  gap: 0.5rem;
  list-style: none;
  margin: 0;
  padding: 0;
}
.cover-picker-item {
  display: flex;
  gap: 0.75rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 0.5rem;
}
.cover-picker-item[data-chosen="true"] {
  border-color: color-mix(in srgb, var(--brand) 60%, var(--border));
}
.cover-picker-frame {
  display: flex;
  flex: 0 0 5rem;
  align-items: center;
  justify-content: center;
  height: 7rem;
  overflow: hidden;
  border-radius: var(--radius-md);
  background: var(--bg-inset);
}
.cover-picker-image {
  width: 100%;
  height: 100%;
  object-fit: contain;
}
.cover-picker-missing {
  color: var(--text-muted);
  font-size: 0.75rem;
  text-align: center;
}
.cover-picker-name {
  color: var(--text-primary);
  font-size: 0.8125rem;
  overflow-wrap: anywhere;
}
.cover-picker-detail {
  color: var(--text-muted);
  font-size: 0.75rem;
}
.cover-picker-badge {
  display: inline-block;
  margin-inline-start: 0.375rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  padding: 0 0.375rem;
  color: var(--text-secondary);
  font-size: 0.75rem;
}
</style>
