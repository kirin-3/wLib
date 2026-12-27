<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Game details → Info → Cover image → "Choose from sources…": each source's
     cover and the store artwork that can be a cover, with source, role, size
     and content class. Nothing loads until the user opens the list; images
     load lazily. "Use this cover" follows that listing (or artwork role) for
     this game and can be undone. A local cover file stays in front until the
     user removes it. Browsing a locked cover changes nothing. -->
<script setup lang="ts">
import { computed, ref, watch } from "vue";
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
    if (!result.success) throw new Error(result.error || "Could not read the covers");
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
  item.width && item.height ? `${item.width} × ${item.height}` : "Size unknown";

const run = async (choice: string, message: string) => {
  if (disabled.value) return;
  const gameId = props.gameId;
  acting.value = true;
  actionError.value = "";
  try {
    const result = await api.setGameFieldChoice(gameId, "cover_image_path", choice);
    if (!result.success) {
      if (props.gameId === gameId) actionError.value = result.error || "Could not change the cover.";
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
        if (!undone.success) throw new Error(undone.error || "Could not undo the change");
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
  void run(item.choice, `The cover follows ${item.display_name} (${item.role_label.toLowerCase()}) for this game.`);
const inherit = () => void run("", "The cover uses the source order again.");
</script>

<template>
  <div class="cover-picker" data-testid="cover-picker">
    <button type="button" class="ui-card-btn" :aria-expanded="open" aria-controls="cover-picker-body"
      data-testid="cover-picker-toggle" @click="open = !open">
      {{ open ? "Hide source covers" : "Choose from sources…" }}
    </button>
    <div v-if="open" id="cover-picker-body" class="cover-picker-body space-y-2">
      <p v-if="loadError" class="text-xs" role="alert" style="color: var(--danger-text)">{{ loadError }}</p>
      <p v-if="!data && !loadError" class="text-xs" style="color: var(--text-muted)">Loading…</p>
      <template v-if="data">
        <p v-if="data.locked" class="cover-picker-note" data-testid="cover-picker-locked">
          The cover is locked. You can look at the covers here; unlock the cover to change it.
        </p>
        <p v-if="data.local_cover" class="cover-picker-note" data-testid="cover-picker-local">
          Your local cover file shows in front of these covers on this device. Remove the local cover to show the cover you choose here.
        </p>
        <p v-else-if="data.local_cover_missing" class="cover-picker-note" data-testid="cover-picker-local-missing">
          The local cover file of this game is gone. The source cover shows.
        </p>
        <p v-if="(data.hidden_count ?? 0) > 0" class="cover-picker-note" data-testid="cover-picker-hidden">
          {{ data.hidden_count }} {{ data.hidden_count === 1 ? "cover is" : "covers are" }} hidden by the artwork
          content settings of this device (Settings → Sources).
        </p>
        <p v-if="!candidates.length" class="text-xs" style="color: var(--text-muted)" data-testid="cover-picker-empty">
          No source has a cover for this game now.
        </p>
        <ul v-else class="cover-picker-list" aria-label="Source covers">
          <li v-for="item in candidates" :key="item.choice" class="cover-picker-item" :data-choice="item.choice"
            :data-chosen="item.chosen ? 'true' : undefined">
            <div class="cover-picker-frame">
              <img v-if="item.url && !failed.has(item.choice)" :src="item.url" alt="" loading="lazy" decoding="async"
                class="cover-picker-image" @error="failed = new Set([...failed, item.choice])" />
              <span v-else class="cover-picker-missing">No preview</span>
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
                {{ item.chosen ? "Your choice" : "" }}{{ item.chosen && item.current ? " · " : "" }}{{ item.current ? "Shown now" : "" }}
              </p>
              <button type="button" class="ui-card-btn" :disabled="disabled || item.chosen"
                :aria-label="`Use the ${item.display_name} ${item.role_label.toLowerCase()} as the cover`"
                :data-testid="`cover-use-${item.choice}`" @click="use(item)">
                Use this cover
              </button>
            </div>
          </li>
        </ul>
        <p v-if="actionError" class="text-xs" role="alert" style="color: var(--danger-text)" data-testid="cover-picker-error">
          {{ actionError }}
        </p>
        <button v-if="data.choice" type="button" class="ui-card-btn" :disabled="disabled" data-testid="cover-picker-inherit"
          @click="inherit">Use the source order</button>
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
