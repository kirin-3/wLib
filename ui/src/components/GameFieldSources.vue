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
    if (!result.success) throw new Error(result.error || "Could not read where fields come from");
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
  if (row.personal) return "Your copied value. Sources do not change it.";
  if (row.locked) return "Locked. Sources do not change it.";
  return reasonText(row.reason, row.display_name || row.site, fieldOf(row), row.dormant ?? "", !!row.dormant_policy);
};
const shortValue = (value: string): string => (value.length > 80 ? `${value.slice(0, 79)}…` : value);
const freshness = (item: FieldCandidate): string => {
  const how = item.path && item.path !== "unknown" ? item.path : "";
  const when = item.observed_at ? new Date(item.observed_at) : null;
  const date = when && !Number.isNaN(when.getTime()) ? dayText(item.observed_at) : "";
  if (how && date) return `${how}, seen ${date}`;
  return how || (date ? `seen ${date}` : "");
};
const isFollowed = (row: FieldExplanation, item: FieldCandidate) =>
  !!row.choice && choiceMatches(row.choice, item.site, item.external_id);
const canCopy = (row: FieldExplanation) => (COPYABLE_FIELDS as readonly string[]).includes(row.field);
const summaryText = computed(() => {
  const custom = rows.value.filter((row) => row.choice || row.dormant_policy || row.personal).length;
  return custom ? `${custom} ${custom === 1 ? "field has" : "fields have"} a choice for this game` : "";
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
      if (props.gameId === gameId) showError(field, result.error || "Could not change the field.");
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
    `${label(row)} follows ${item.display_name} for this game.`,
  );
};
const inherit = (row: FieldExplanation) => {
  const field = fieldOf(row);
  void runAction(
    field,
    () => api.setGameFieldChoice(props.gameId, field, ""),
    `${label(row)} uses the source order again.`,
  );
};
const copy = (row: FieldExplanation, item: FieldCandidate) => {
  const field = fieldOf(row);
  void runAction(
    field,
    () => api.copyGameFieldValue(props.gameId, field, item.site, item.external_id),
    `${label(row)} copied from ${item.display_name} as your value.`,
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
          <span class="source-disclosure-title">Where fields come from</span>
          <span class="source-disclosure-summary">{{ summaryText || "Same as the library setting" }}</span>
        </span>
        <IconChevronDown class="source-disclosure-chevron" aria-hidden="true" />
      </button>
    </h3>
    <div v-if="open" id="field-sources-body" class="space-y-2">
      <p class="text-xs" style="color: var(--text-muted)">
        Follow makes one field use a listing for this game. Copy keeps that text as your own value. Settings → Sources → Field sources sets the order for every game.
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
              <button v-if="row.candidates?.length" type="button" class="fs-btn" :aria-expanded="comparing === row.field"
                :aria-controls="`field-sources-compare-${row.field}`" :data-testid="`field-compare-${row.field}`"
                :aria-describedby="`field-sources-reason-${row.field}`" @click="toggleCompare(row)">
                {{ comparing === row.field ? "Hide" : `Compare (${row.candidates.length})` }}
              </button>
              <button v-if="row.choice || row.dormant_policy" type="button" class="fs-btn" :disabled="acting || busy"
                :data-testid="`field-inherit-${row.field}`" @click="inherit(row)">Stop following</button>
              <button v-if="row.user_set && !row.locked" type="button" class="fs-btn" :disabled="acting || busy"
                :data-testid="`field-reset-${row.field}`" @click="emit('reset', fieldOf(row))">Reset</button>
            </div>
          </div>
          <p v-if="rowError?.field === row.field" class="text-xs" role="alert" style="color: var(--danger-text)"
            :data-testid="`field-error-${row.field}`">{{ rowError.message }}</p>
          <ul v-if="comparing === row.field" :id="`field-sources-compare-${row.field}`" class="field-sources-candidates"
            :aria-label="`${label(row)} from each listing`">
            <li v-for="item in row.candidates" :key="`${item.site}:${item.external_id}`" class="field-sources-candidate"
              :data-site="item.site">
              <div v-if="row.field === 'cover_image_path'" class="field-sources-thumb" :data-testid="`field-cover-thumb-${item.site}`">
                <img v-if="coverImageOf(item)" :src="coverImageOf(item)" :alt="`${item.display_name} cover`" loading="lazy"
                  decoding="async" @error="coverFailed(item)" />
                <span v-else>No preview</span>
              </div>
              <div class="min-w-0 flex-1">
                <p class="text-xs font-semibold" style="color: var(--text-primary)">
                  {{ item.display_name }}
                  <span v-if="isFollowed(row, item)" class="field-sources-badge">Followed</span>
                  <span v-else-if="item.site === row.site && item.external_id === row.external_id && !row.personal && !row.user_set && !row.locked" class="field-sources-badge">Shown</span>
                </p>
                <p class="field-sources-value" :title="item.value">{{ shortValue(item.value) }}<template v-if="item.rating_count"> ({{ item.rating_count }} votes)</template></p>
                <p v-if="freshness(item)" class="text-xs" style="color: var(--text-muted)">{{ freshness(item) }}</p>
              </div>
              <div class="field-sources-actions">
                <button type="button" class="fs-btn" :disabled="acting || busy || row.locked || isFollowed(row, item)"
                  :title="row.locked ? 'Unlock this field first.' : undefined"
                  :aria-label="`Follow ${item.display_name} for ${label(row)}`"
                  :data-testid="`field-follow-${row.field}-${item.site}`" @click="follow(row, item)">Follow</button>
                <button v-if="canCopy(row)" type="button" class="fs-btn" :disabled="acting || busy"
                  :aria-label="`Copy the ${item.display_name} ${label(row).toLowerCase()} as your value`"
                  :data-testid="`field-copy-${row.field}-${item.site}`" @click="copy(row, item)">Copy</button>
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
  border-radius: 0.5rem;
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
  border-radius: 0.375rem;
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
  border-radius: 0.25rem;
  background: var(--bg-raised);
  color: var(--text-muted);
  font-size: 0.625rem;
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
.fs-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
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
.fs-btn:hover:not(:disabled) {
  color: var(--brand-text);
  border-color: color-mix(in srgb, var(--brand) 50%, var(--border));
  background: var(--bg-overlay);
}
.fs-btn:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.fs-btn:disabled {
  color: var(--text-muted);
  border-style: dashed;
  cursor: not-allowed;
}
@media (prefers-reduced-motion: reduce) {
  .fs-btn {
    transition: none;
  }
}
.field-sources-badge {
  margin-inline-start: 0.375rem;
  color: var(--text-muted);
  font-weight: 400;
}
</style>
