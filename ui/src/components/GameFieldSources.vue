<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Game details → Info → "Where fields come from": one row per field with
     the reason its value won. "Compare" opens every listing's value, its
     site and how fresh it is, with Follow (this game uses that listing for
     the field) and Copy (keep that text as your own value). "Stop following" goes back
     to the global order. Reset runs in the parent, so the Info form stays in
     step. A locked field shows a lock that leads to the lock list. Compare on the cover shows each
     listing's cover as a small image, from the cover picker's addresses (they
     follow site switches, Local only and the artwork content settings). Local
     data only: no request is sent to a site until an image loads. -->
<script setup lang="ts">
import { IconChevronDown } from "@tabler/icons-vue";
import { computed, ref, watch } from "vue";
import { formatFixed, t, tCountPlain } from "../i18n";
import { api, type FieldCandidate, type FieldExplanation, type SourceActionResponse } from "../services/api";
import {
  COPYABLE_FIELDS,
  FIELD_ORDER_LABELS,
  choiceMatches,
  isOrderField,
  reasonText,
  type OrderField,
} from "../utils/fieldOrder";
import { isRemoteMediaAllowed } from "../utils/networkPolicy";
import { fieldLockState, isLockableField, type LockableField } from "../utils/metadataLocks";
import { dayText } from "../utils/dateText";
import { notifyError, notifyUndo } from "../utils/toast";
import FieldLockMark from "./FieldLockMark.vue";

const props = defineProps<{
  gameId: number;
  /** Changes whenever the parent reloaded the game's sources; the rows load again. */
  revision: number;
  busy?: boolean | undefined;
}>();
const emit = defineEmits<{
  (event: "changed"): void;
  (event: "show-lock", field: LockableField, source: Event): void;
  (event: "reset", field: OrderField): void;
}>();

const open = ref(false);
const rows = ref<FieldExplanation[]>([]);
const comparing = ref<OrderField | "">("");
const loadError = ref("");
const acting = ref(false);
const rowError = ref<{ field: string; message: string } | null>(null);
/** Loadable cover address per listing ("site:external_id"), for the cover's Compare list. */
const coverImages = ref<ReadonlyMap<string, string>>(new Map());
const failedCovers = ref<ReadonlySet<string>>(new Set());
let request = 0;
let coverRequest = 0;

const load = async () => {
  const current = ++request;
  try {
    const result = await api.getGameFieldExplanations(props.gameId);
    if (current !== request) return;
    if (!result.success) throw new Error(result.error || t("game.field_sources.could_not_read_where_fields"));
    rows.value = (result.fields ?? []).filter((row) => isOrderField(row.field));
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
  rows.value = [];
  comparing.value = "";
  rowError.value = null;
  coverImages.value = new Map();
  failedCovers.value = new Set();
});

const coverKey = (site: string, externalId: string) => `${site}:${externalId}`;
const loadCovers = async () => {
  const current = ++coverRequest;
  try {
    const result = await api.getGameCoverCandidates(props.gameId);
    if (current !== coverRequest || !result.success) return;
    const next = new Map<string, string>();
    for (const item of result.candidates ?? []) {
      if (item.role === "cover" && item.url) next.set(coverKey(item.site, item.external_id), item.url);
    }
    coverImages.value = next;
    failedCovers.value = new Set();
  } catch {
    // The list still shows each cover's address without the image.
  }
};
watch(
  () => [comparing.value, props.gameId, props.revision] as const,
  ([field]) => {
    if (field === "cover_image_path") void loadCovers();
  },
);
const coverImageOf = (item: FieldCandidate): string => {
  const key = coverKey(item.site, item.external_id);
  const url = failedCovers.value.has(key) ? "" : (coverImages.value.get(key) ?? "");
  return url && isRemoteMediaAllowed(url) ? url : "";
};
const coverFailed = (item: FieldCandidate) => {
  failedCovers.value = new Set([...failedCovers.value, coverKey(item.site, item.external_id)]);
};

const fieldOf = (row: FieldExplanation): OrderField => row.field as OrderField;
const label = (row: FieldExplanation) => FIELD_ORDER_LABELS[fieldOf(row)];
const explanation = (row: FieldExplanation): string => {
  if (row.personal) return t("game.field_sources.your_copied_value_sources_do");
  if (row.locked) return t("game.field_sources.locked_sources_do_not_change");
  return reasonText(row.reason, row.display_name || row.site, fieldOf(row), row.dormant ?? "", !!row.dormant_policy);
};
const shortValue = (value: string): string => (value.length > 80 ? `${value.slice(0, 79)}…` : value);
const freshness = (item: FieldCandidate): string => {
  const how = item.path && item.path !== "unknown" ? item.path : "";
  const when = item.observed_at ? new Date(item.observed_at) : null;
  const date = when && !Number.isNaN(when.getTime()) ? dayText(item.observed_at) : "";
  const seen = date ? t("game.field_sources.seen", { date }) : "";
  return how && seen ? `${how}, ${seen}` : how || seen;
};
const isFollowed = (row: FieldExplanation, item: FieldCandidate) =>
  !!row.choice && choiceMatches(row.choice, item.site, item.external_id);
const canCopy = (row: FieldExplanation) => (COPYABLE_FIELDS as readonly string[]).includes(row.field);
const summaryText = computed(() => {
  const custom = rows.value.filter((row) => row.choice || row.dormant_policy || row.personal).length;
  return custom ? tCountPlain("game.field_sources.fields_have_a_choice", custom) : "";
});

const showError = (field: string, message: string) => {
  rowError.value = { field, message };
};

const runAction = async (
  field: OrderField,
  action: () => Promise<SourceActionResponse>,
  message: string,
) => {
  if (acting.value || props.busy) return;
  const gameId = props.gameId;
  acting.value = true;
  rowError.value = null;
  try {
    const result = await action();
    if (!result.success) {
      if (props.gameId === gameId) showError(field, result.error || t("game.field_sources.could_not_change_the_field"));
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
          await load();
        }
      });
    }
  } catch (error) {
    notifyError(error instanceof Error ? error.message : String(error));
  } finally {
    acting.value = false;
  }
};

const follow = (row: FieldExplanation, item: FieldCandidate) => {
  const field = fieldOf(row);
  void runAction(
    field,
    () => api.setGameFieldChoice(props.gameId, field, item.choice),
    t("game.field_sources.follows_for_this_game", { label: label(row), display_name: item.display_name }),
  );
};
const inherit = (row: FieldExplanation) => {
  const field = fieldOf(row);
  void runAction(
    field,
    () => api.setGameFieldChoice(props.gameId, field, ""),
    t("game.field_sources.uses_the_source_order_again", { label: label(row) }),
  );
};
const copy = (row: FieldExplanation, item: FieldCandidate) => {
  const field = fieldOf(row);
  void runAction(
    field,
    () => api.copyGameFieldValue(props.gameId, field, item.site, item.external_id),
    t("game.field_sources.copied_from_as_your_value", { label: label(row), display_name: item.display_name }),
  );
};
const toggleCompare = (row: FieldExplanation) => {
  comparing.value = comparing.value === row.field ? "" : fieldOf(row);
};
</script>

<template>
  <section class="field-sources space-y-3" aria-labelledby="field-sources-heading" data-testid="field-sources">
    <h3 id="field-sources-heading" class="detail-group-heading">
      <button type="button" class="field-sources-toggle source-disclosure" :aria-expanded="open" aria-controls="field-sources-body"
        data-testid="field-sources-toggle" @click="open = !open">
        <span class="source-disclosure-text">
          <span class="source-disclosure-title">{{ t("game.field_sources.where_fields_come") }}</span>
          <span class="source-disclosure-summary">{{ summaryText || t("game.field_sources.same_as_the_library_setting") }}</span>
        </span>
        <IconChevronDown class="source-disclosure-chevron" aria-hidden="true" />
      </button>
    </h3>
    <div v-if="open" id="field-sources-body" class="space-y-2">
      <p class="text-xs" style="color: var(--text-muted)">
        {{ t("game.field_sources.follow_makes_one_field_use") }}
      </p>
      <p v-if="loadError" class="text-xs" role="alert" style="color: var(--danger-text)">{{ loadError }}</p>
      <ul class="field-sources-list">
        <li v-for="row in rows" :key="row.field" class="field-sources-row" :data-field="row.field">
          <div class="field-sources-head">
            <div class="min-w-0 flex-1">
              <p class="field-sources-label">
                {{ label(row) }}
                <FieldLockMark v-if="row.locked && isLockableField(row.field)" :field="row.field" :state="fieldLockState(false, [row.field], row.field)"
                  :data-testid="`field-lock-${row.field}`" @show="(field, source) => emit('show-lock', field, source)" />
              </p>
              <p class="field-sources-reason" :id="`field-sources-reason-${row.field}`" :data-testid="`field-reason-${row.field}`">
                {{ explanation(row) }}
              </p>
            </div>
            <div class="field-sources-actions">
              <button v-if="row.candidates?.length" type="button" class="ui-card-btn" :aria-expanded="comparing === row.field"
                :aria-controls="`field-sources-compare-${row.field}`" :data-testid="`field-compare-${row.field}`"
                :aria-describedby="`field-sources-reason-${row.field}`" @click="toggleCompare(row)">
                {{ comparing === row.field ? t("common.button.hide") : t("game.field_sources.compare", { number: formatFixed(row.candidates.length) }) }}
              </button>
              <button v-if="row.choice || row.dormant_policy" type="button" class="ui-card-btn" :disabled="acting || busy"
                :data-testid="`field-inherit-${row.field}`" @click="inherit(row)">{{ t("game.field_sources.stop_following") }}</button>
              <button v-if="row.user_set && !row.locked" type="button" class="ui-card-btn" :disabled="acting || busy"
                :data-testid="`field-reset-${row.field}`" @click="emit('reset', fieldOf(row))">{{ t("common.button.reset") }}</button>
            </div>
          </div>
          <p v-if="rowError?.field === row.field" class="text-xs" role="alert" style="color: var(--danger-text)"
            :data-testid="`field-error-${row.field}`">{{ rowError.message }}</p>
          <ul v-if="comparing === row.field" :id="`field-sources-compare-${row.field}`" class="field-sources-candidates"
            :aria-label="t('game.field_sources.from_each_listing', { label: label(row) })">
            <li v-for="item in row.candidates" :key="`${item.site}:${item.external_id}`" class="field-sources-candidate"
              :data-site="item.site">
              <div v-if="row.field === 'cover_image_path'" class="field-sources-thumb" :data-testid="`field-cover-thumb-${item.site}`">
                <img v-if="coverImageOf(item)" :src="coverImageOf(item)" :alt="t('game.field_sources.cover', { display_name: item.display_name })" loading="lazy"
                  decoding="async" @error="coverFailed(item)" />
                <span v-else>{{ t("game.field_sources.no_preview") }}</span>
              </div>
              <div class="min-w-0 flex-1">
                <p class="text-xs font-semibold" style="color: var(--text-primary)">
                  {{ item.display_name }}
                  <span v-if="isFollowed(row, item)" class="field-sources-badge">{{ t("game.field_sources.followed") }}</span>
                  <span v-else-if="item.site === row.site && item.external_id === row.external_id && !row.personal && !row.user_set && !row.locked" class="field-sources-badge">{{ t("game.field_sources.shown") }}</span>
                </p>
                <p class="field-sources-value" :title="item.value">{{ shortValue(item.value) }}<template v-if="item.rating_count">{{ " " }}{{ t("game.field_sources.votes", { rating_count: formatFixed(item.rating_count) }) }}</template></p>
                <p v-if="freshness(item)" class="text-xs" style="color: var(--text-muted)">{{ freshness(item) }}</p>
              </div>
              <div class="field-sources-actions">
                <button type="button" class="ui-card-btn" :disabled="acting || busy || row.locked || isFollowed(row, item)"
                  :title="row.locked ? t('game.field_sources.unlock_this_field_first') : undefined"
                  :aria-label="t('game.field_sources.follow', { display_name: item.display_name, label: label(row) })"
                  :data-testid="`field-follow-${row.field}-${item.site}`" @click="follow(row, item)">{{ t("game.field_sources.follow_button") }}</button>
                <button v-if="canCopy(row)" type="button" class="ui-card-btn" :disabled="acting || busy"
                  :aria-label="t(`game.field_sources.copy_field.${row.field as 'title'}`, { site: item.display_name })"
                  :data-testid="`field-copy-${row.field}-${item.site}`" @click="copy(row, item)">{{ t("common.button.copy") }}</button>
              </div>
            </li>
          </ul>
        </li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
.field-sources-list,
.field-sources-candidates {
  display: grid;
  gap: 0.5rem;
  list-style: none;
  margin: 0;
  padding: 0;
}
.field-sources-row {
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 0.5rem 0.75rem;
}
.field-sources-head,
.field-sources-candidate {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 0.5rem;
}
.field-sources-candidates {
  margin-top: 0.5rem;
}
.field-sources-candidate {
  background: var(--bg-inset);
  border-radius: var(--radius-md);
  padding: 0.5rem;
}
.field-sources-label {
  display: flex;
  align-items: center;
  gap: 0.25rem;
  color: var(--text-primary);
  font-size: 0.875rem;
  font-weight: 600;
}
.field-sources-thumb {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  width: 4rem;
  height: 5.5rem;
  overflow: hidden;
  border-radius: var(--radius-sm);
  background: var(--bg-raised);
  color: var(--text-muted);
  font-size: 0.75rem;
  text-align: center;
}
.field-sources-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.field-sources-reason,
.field-sources-value {
  color: var(--text-secondary);
  font-size: 0.75rem;
  overflow-wrap: anywhere;
}
.field-sources-actions {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 0.375rem;
}
.field-sources-badge {
  margin-inline-start: 0.375rem;
  color: var(--text-muted);
  font-weight: 400;
}
</style>
