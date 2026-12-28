<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Game details → Info → "Where tags come from": which sources add tags to
     this game (all, one source first with fallback, or only selected ones),
     tags that no source may add, where each tag comes from, and the tags the
     user removed. Each change merges the tags at once (after unlock when the
     tags are locked) and can be undone. Local data only: no request is sent. -->
<script setup lang="ts">
import { IconChevronDown } from "@tabler/icons-vue";
import { computed, ref, useTemplateRef, watch } from "vue";
import { lowerInEnglish, t, tCountPlain } from "../i18n";
import { api, type GameTagPolicy, type GameTagSource, type GameTagSourcesResponse } from "../services/api";
import {
  SOURCE_STATUS_TEXT,
  TAG_MODE_HINTS,
  TAG_MODE_LABELS,
  TAG_POLICY_MODES,
  addExclusion,
  movePreferred,
  normalizePolicy,
  originText,
  preferredOrder,
  removeExclusion,
  sourceStatus,
  toggleSelected,
  type TagPolicy,
  type TagPolicyMode,
} from "../utils/tagPolicy";
import { focusAfterRemoval } from "../utils/removalFocus";
import { notifyError, notifyUndo } from "../utils/toast";

const props = defineProps<{
  gameId: number;
  /** Changes whenever the parent saved the tags; the section loads again. */
  revision: number;
  busy?: boolean | undefined;
}>();
const emit = defineEmits<{
  (event: "changed", tags: string): void;
}>();

const open = ref(false);
const data = ref<GameTagSourcesResponse | null>(null);
const loadError = ref("");
const actionError = ref("");
const acting = ref(false);
const newExclusion = ref("");
const root = useTemplateRef<HTMLElement>("root");
let request = 0;

const load = async () => {
  const current = ++request;
  try {
    const result = await api.getGameTagSources(props.gameId);
    if (current !== request) return;
    if (!result.success) throw new Error(result.error || t("game.tag_sources.could_not_read_where_tags"));
    data.value = result;
    loadError.value = "";
  } catch (error) {
    if (current === request) loadError.value = error instanceof Error ? error.message : String(error);
  }
};

watch(
  () => [open.value, props.gameId, props.revision] as const,
  ([isOpen]) => {
    if (isOpen) void load();
  },
  { immediate: true },
);
watch(() => props.gameId, () => {
  data.value = null;
  actionError.value = "";
  newExclusion.value = "";
});

const policy = computed<TagPolicy>(() => {
  const value = data.value?.policy;
  return value ? normalizePolicy(value) : { mode: "all", sources: [], exclude: [] };
});
const names = computed<Record<string, string>>(() =>
  Object.fromEntries((data.value?.sources ?? []).map((source) => [source.site, source.display_name])),
);
const sources = computed<GameTagSource[]>(() => {
  const all = data.value?.sources ?? [];
  if (policy.value.mode !== "preferred") return all;
  const order = preferredOrder(policy.value);
  return [...all].sort((a, b) => order.indexOf(a.site as never) - order.indexOf(b.site as never));
});
const disabled = computed(() => acting.value || !!props.busy);
const summaryText = computed(() => (data.value && !data.value.is_default ? t("game.tag_sources.custom_for_this_game") : ""));
const statusText = (source: GameTagSource): string => {
  const text = SOURCE_STATUS_TEXT[sourceStatus(source)];
  return source.tags.length ? `${text} · ${tCountPlain("common.count.tags", source.tags.length)}` : text;
};

const run = async (action: () => Promise<GameTagSourcesResponse>, message: string) => {
  if (disabled.value) return;
  const gameId = props.gameId;
  acting.value = true;
  actionError.value = "";
  try {
    const result = await action();
    if (!result.success) {
      if (props.gameId === gameId) actionError.value = result.error || t("game.tag_sources.could_not_change_the_tag");
      return;
    }
    if (props.gameId === gameId) {
      data.value = result;
      if (result.changed) emit("changed", result.tags_text ?? "");
    }
    const token = result.undo_token;
    if (result.changed && token) {
      notifyUndo(message, async () => {
        const undone = await api.undoGameTagChange(token);
        if (!undone.success) throw new Error(undone.error || t("frame.undo_change_failed"));
        if (props.gameId === gameId) {
          data.value = undone;
          emit("changed", undone.tags_text ?? "");
        }
      });
    }
  } catch (error) {
    notifyError(error instanceof Error ? error.message : String(error));
  } finally {
    acting.value = false;
  }
};

const save = (next: TagPolicy, message: string) => {
  const value: GameTagPolicy = normalizePolicy(next);
  return run(() => api.setGameTagPolicy(props.gameId, value), message);
};

const setMode = (mode: TagPolicyMode) => {
  if (mode === policy.value.mode) return;
  const sources =
    mode === "selected"
      ? (data.value?.sources ?? []).filter((source) => source.contributing).map((source) => source.site)
      : mode === "preferred"
        ? preferredOrder(policy.value)
        : [];
  save({ ...policy.value, mode, sources }, t("game.tag_sources.tags_now_use", { choice: lowerInEnglish(TAG_MODE_LABELS[mode]) }));
};
const toggleSource = (source: GameTagSource, on: boolean) =>
  save(
    toggleSelected(policy.value, source.site, on),
    on ? t("game.tag_sources.adds_tags_to_this_game", { display_name: source.display_name }) : t("game.tag_sources.no_longer_adds_tags", { display_name: source.display_name }),
  );
const move = (source: GameTagSource, delta: -1 | 1) =>
  save(movePreferred(policy.value, source.site, delta), t("game.tag_sources.moved_in_the_tag_order", { display_name: source.display_name }));
const exclusionError = ref("");
const addExcluded = () => {
  const next = addExclusion(policy.value, newExclusion.value);
  if (!next) {
    exclusionError.value = newExclusion.value.trim() ? t("game.tag_sources.tag_cannot_have_a_comma") : "";
    return;
  }
  exclusionError.value = "";
  const tag = newExclusion.value.trim();
  newExclusion.value = "";
  save(next, t("game.tag_sources.sources_no_longer_add", { tag }));
};
const removeExcluded = async (tag: string) => {
  const place = policy.value.exclude.indexOf(tag);
  await save(removeExclusion(policy.value, tag), t("game.tag_sources.sources_can_add_again", { tag }));
  if (!policy.value.exclude.includes(tag)) void focusAfterRemoval(() => root.value, '[data-remove="exclusions"]', place, "#tag-sources-exclude");
};
const restore = async (tag: string) => {
  const place = data.value?.removed?.indexOf(tag) ?? 0;
  await run(() => api.restoreGameTag(props.gameId, tag), t("game.tag_sources.comes_back_from_its_sources", { tag }));
  if (!data.value?.removed?.includes(tag)) void focusAfterRemoval(() => root.value, '[data-remove="removed-tags"]', place, "#tag-sources-exclude");
};
const reset = () =>
  void run(() => api.resetGameTagPolicy(props.gameId), t("game.tag_sources.tags_use_all_sources_again"));
</script>

<template>
  <section ref="root" class="tag-sources space-y-3" aria-labelledby="tag-sources-heading" data-testid="tag-sources">
    <h3 id="tag-sources-heading" class="detail-group-heading">
      <button type="button" class="tag-sources-toggle source-disclosure" :aria-expanded="open" aria-controls="tag-sources-body"
        data-testid="tag-sources-toggle" @click="open = !open">
        <span class="source-disclosure-text">
          <span class="source-disclosure-title">{{ t("game.tag_sources.where_tags_come") }}</span>
          <span class="source-disclosure-summary">{{ summaryText || t("game.tag_sources.same_as_the_library_setting") }}</span>
        </span>
        <IconChevronDown class="source-disclosure-chevron" aria-hidden="true" />
      </button>
    </h3>
    <div v-if="open" id="tag-sources-body" class="space-y-3">
      <p class="text-xs" style="color: var(--text-muted)">
        {{ t("game.tag_sources.choose_which_sources_add_tags") }}
      </p>
      <p v-if="loadError" class="text-xs" role="alert" style="color: var(--danger-text)">{{ loadError }}</p>
      <template v-if="data">
        <p v-if="data.locked" class="tag-sources-note" data-testid="tag-sources-locked">
          {{ t("game.tag_sources.tags_are_locked_your_choice") }}
        </p>
        <p v-if="!data.others_enabled" class="tag-sources-note" data-testid="tag-sources-gated">
          {{ t("game.tag_sources.add_tags_from_other_sources") }}
        </p>

        <fieldset class="tag-sources-modes">
          <legend class="tag-sources-label">{{ t("game.tag_sources.sources_that_add_tags") }}</legend>
          <label v-for="mode in TAG_POLICY_MODES" :key="mode" class="tag-sources-mode">
            <input type="radio" name="tag-sources-mode" :value="mode" :checked="policy.mode === mode" :disabled="disabled"
              :data-testid="`tag-mode-${mode}`" @change="setMode(mode)" />
            <span>
              <span class="tag-sources-mode-name">{{ TAG_MODE_LABELS[mode] }}</span>
              <span class="tag-sources-mode-hint detail-prose">{{ TAG_MODE_HINTS[mode] }}</span>
            </span>
          </label>
        </fieldset>

        <ul class="tag-sources-list" :aria-label="t('game.tag_sources.tag_sources')">
          <li v-for="(source, index) in sources" :key="source.site" class="tag-sources-row" :data-site="source.site"
            :data-status="sourceStatus(source)">
            <label v-if="policy.mode === 'selected'" class="tag-sources-check">
              <input type="checkbox" :checked="policy.sources.includes(source.site)" :disabled="disabled || source.gated"
                :aria-label="t('game.tag_sources.adds_tags', { display_name: source.display_name })" :data-testid="`tag-source-${source.site}`"
                @change="toggleSource(source, ($event.target as HTMLInputElement).checked)" />
            </label>
            <div class="min-w-0 flex-1">
              <p class="tag-sources-name">{{ source.display_name }}</p>
              <p class="tag-sources-detail" :title="source.tags.join(', ')">{{ statusText(source) }}</p>
            </div>
            <div v-if="policy.mode === 'preferred'" class="tag-sources-actions">
              <button type="button" class="ui-card-btn" :disabled="disabled || index === 0"
                :aria-label="t('game.tag_sources.move_up', { display_name: source.display_name })" :data-testid="`tag-source-up-${source.site}`"
                @click="move(source, -1)">{{ t("game.tag_sources.up") }}</button>
              <button type="button" class="ui-card-btn" :disabled="disabled || index === sources.length - 1"
                :aria-label="t('game.tag_sources.move_down', { display_name: source.display_name })" :data-testid="`tag-source-down-${source.site}`"
                @click="move(source, 1)">{{ t("game.tag_sources.down") }}</button>
            </div>
          </li>
        </ul>

        <div>
          <label for="tag-sources-exclude" class="tag-sources-label">{{ t("game.tag_sources.tags_no_source_adds") }}</label>
          <ul v-if="policy.exclude.length" class="tag-sources-chips" :aria-label="t('game.tag_sources.excluded_tags')">
            <li v-for="tag in policy.exclude" :key="tag" class="tag-sources-chip">
              <span>{{ tag }}</span>
              <button type="button" class="ts-chip-btn" :disabled="disabled" :aria-label="t('game.tag_sources.allow_again', { tag })"
                :data-testid="`tag-exclude-remove-${tag}`" data-remove="exclusions" @click="removeExcluded(tag)">×</button>
            </li>
          </ul>
          <div class="tag-sources-add">
            <input id="tag-sources-exclude" v-model="newExclusion" type="text" maxlength="100" class="settings-input"
              :placeholder="t('game.tag_sources.tag_name')" :disabled="disabled" :aria-invalid="exclusionError ? 'true' : undefined"
              aria-describedby="tag-sources-exclude-hint" data-testid="tag-exclude-input" @keydown.enter.prevent="addExcluded" />
            <button type="button" class="ui-card-btn" :disabled="disabled || !newExclusion.trim()"
              data-testid="tag-exclude-add" @click="addExcluded">{{ t("game.tag_sources.exclude") }}</button>
          </div>
          <p id="tag-sources-exclude-hint" class="tag-sources-mode-hint">
            {{ t("game.tag_sources.big_tits_and_big_tits") }}
          </p>
          <p v-if="exclusionError" class="text-xs" role="alert" style="color: var(--danger-text)">{{ exclusionError }}</p>
        </div>

        <div v-if="data.tags?.length">
          <p class="tag-sources-label">{{ t("game.tag_sources.tags_and_where_they_come") }}</p>
          <ul class="tag-sources-origins" :aria-label="t('game.tag_sources.tags_and_where_they_come')">
            <li v-for="item in data.tags" :key="item.tag" class="tag-sources-origin" :data-tag="item.tag">
              <span class="tag-sources-name">{{ item.tag }}</span>
              <span class="tag-sources-detail">{{ originText(item, names) }}</span>
            </li>
          </ul>
        </div>

        <div v-if="data.removed?.length">
          <p class="tag-sources-label">{{ t("game.tag_sources.tags_you_removed") }}</p>
          <ul class="tag-sources-chips" :aria-label="t('game.tag_sources.tags_you_removed')">
            <li v-for="tag in data.removed" :key="tag" class="tag-sources-chip">
              <span>{{ tag }}</span>
              <button type="button" class="ui-card-btn" :disabled="disabled || data.locked" :aria-label="t('game.tag_sources.restore', { tag })"
                :data-testid="`tag-restore-${tag}`" data-remove="removed-tags" @click="restore(tag)">{{ t("common.button.restore") }}</button>
            </li>
          </ul>
        </div>

        <p v-if="actionError" class="text-xs" role="alert" style="color: var(--danger-text)" data-testid="tag-sources-error">
          {{ actionError }}
        </p>
        <button v-if="!data.is_default" type="button" class="ui-card-btn" :disabled="disabled" data-testid="tag-sources-reset"
          @click="reset">{{ t("game.tag_sources.use_all_sources") }}</button>
      </template>
    </div>
  </section>
</template>

<style scoped>
.tag-sources-mode-hint,
.tag-sources-detail {
  color: var(--text-muted);
  font-size: 0.75rem;
  font-weight: 400;
  text-transform: none;
  letter-spacing: normal;
}
.tag-sources-mode-hint {
  display: block;
}
.tag-sources-note {
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-inset);
  color: var(--text-secondary);
  font-size: 0.75rem;
  padding: 0.5rem 0.75rem;
}
.tag-sources-modes {
  display: grid;
  gap: 0.375rem;
  border: 0;
  margin: 0;
  padding: 0;
}
.tag-sources-label {
  display: block;
  margin-bottom: 0.375rem;
  color: var(--text-primary);
  font-size: 0.8125rem;
  font-weight: 600;
}
.tag-sources-mode {
  display: flex;
  align-items: flex-start;
  gap: 0.5rem;
  min-height: var(--detail-target, 2.25rem);
  font-size: 0.8125rem;
  color: var(--text-secondary);
  cursor: pointer;
}
.tag-sources-mode input,
.tag-sources-check input {
  margin-top: 0.125rem;
}
.tag-sources-mode-name {
  display: block;
  color: var(--text-primary);
}
.tag-sources-list,
.tag-sources-origins,
.tag-sources-chips {
  list-style: none;
  margin: 0;
  padding: 0;
}
.tag-sources-list {
  display: grid;
  gap: 0.375rem;
}
.tag-sources-row {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 0.375rem 0.75rem;
}
.tag-sources-row[data-status="gated"],
.tag-sources-row[data-status="left-out"],
.tag-sources-row[data-status="no-list"] {
  border-style: dashed;
}
.tag-sources-check {
  display: inline-flex;
  align-items: center;
  min-height: var(--detail-target, 2.25rem);
}
.tag-sources-name {
  color: var(--text-primary);
  font-size: 0.8125rem;
  overflow-wrap: anywhere;
}
.tag-sources-actions,
.tag-sources-add {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 0.375rem;
}
.tag-sources-add {
  display: flex;
  margin-top: 0.375rem;
}
.tag-sources-add .settings-input {
  flex: 1 1 10rem;
  min-width: 0;
}
.tag-sources-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 0.375rem;
}
.tag-sources-chip {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg-inset);
  color: var(--text-secondary);
  font-size: 0.75rem;
  padding: 0.125rem 0.25rem 0.125rem 0.625rem;
}
.tag-sources-origins {
  display: grid;
  gap: 0.25rem;
  max-height: 14rem;
  overflow-y: auto;
}
.tag-sources-origin {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 0.5rem;
  border-bottom: 1px solid var(--border);
  padding: 0.25rem 0;
}
.ts-chip-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: var(--detail-target, 2.25rem);
  padding: 0.25rem 0.625rem;
  border-radius: var(--radius-md);
  font-size: 0.75rem;
  font-weight: 500;
  color: var(--text-secondary);
  background: var(--bg-raised);
  border: 1px solid var(--border);
  transition: color 0.15s ease, background-color 0.15s ease, border-color 0.15s ease;
}
.ts-chip-btn {
  min-width: var(--detail-target, 2.25rem);
  border-radius: var(--radius-full);
  font-size: 0.875rem;
}
.ts-chip-btn:hover:not(:disabled) {
  color: var(--brand-text);
  border-color: color-mix(in srgb, var(--brand) 50%, var(--border));
  background: var(--bg-overlay);
}
.ts-chip-btn:focus-visible,
.tag-sources-mode input:focus-visible,
.tag-sources-check input:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.ts-chip-btn:disabled {
  color: var(--text-muted);
  border-style: dashed;
  cursor: not-allowed;
}
@media (prefers-reduced-motion: reduce) {
  .ts-chip-btn {
    transition: none;
  }
}
/* The reset of the fieldset and list also takes the space the column gives them. */
.tag-sources-modes + .tag-sources-list {
  margin-block: 0.75rem;
}
</style>
