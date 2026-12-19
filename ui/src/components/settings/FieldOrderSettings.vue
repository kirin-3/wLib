<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Settings → Sources → Field sources: the global source order of each field.
     Each field is one searchable row, collapsed to a summary. "Change order"
     opens an ordered list with Move up / Move down buttons; a change shows a
     preview of what it does to the library before Apply. Apply offers Undo.
     Errors show in the row, not in a toast. -->
<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from "vue";
import { api, onWebviewReady, type FieldOrderPreviewResponse, type FieldOrderRow } from "../../services/api";
import { useSaveStatus } from "../../composables/useSaveStatus";
import { useEventListener } from "../../composables/useEventListener";
import { useSettingsRowVisibility } from "../../utils/settingsVisibility";
import {
  FIELD_ORDER_GROUPS,
  FIELD_ORDER_LABELS,
  PROVIDER_NAMES,
  effectiveOrder,
  moveProvider,
  orderError,
  orderSummary,
  storedOrder,
  type OrderField,
} from "../../utils/fieldOrder";
import { notifyError, notifyUndo } from "../../utils/toast";
import SettingRow from "./SettingRow.vue";
import SettingsGroup from "./SettingsGroup.vue";
import SettingsHelpLink from "./SettingsHelpLink.vue";

const settingsRowVisible = useSettingsRowVisibility();

const rows = ref<FieldOrderRow[]>([]);
const loadError = ref("");
const open = ref<OrderField | "">("");
// The order being edited (the full order) and its preview.
const draft = ref<string[]>([]);
const preview = ref<FieldOrderPreviewResponse | null>(null);
const previewing = ref(false);
const busy = ref(false);
const statuses = Object.fromEntries(
  (Object.keys(FIELD_ORDER_LABELS) as OrderField[]).map((field) => [field, useSaveStatus()]),
) as Record<OrderField, ReturnType<typeof useSaveStatus>>;
const resetAllStatus = useSaveStatus();

const rowFor = (field: OrderField): FieldOrderRow | undefined => rows.value.find((row) => row.field === field);
const stored = (field: OrderField): string[] => rowFor(field)?.order ?? [];
const offSites = (field: OrderField): Set<string> =>
  new Set((rowFor(field)?.providers ?? []).filter((item) => !item.enabled).map((item) => item.site));
const anyCustom = computed(() => rows.value.some((row) => !row.automatic));
const groupSummary = computed(() => {
  const custom = rows.value.filter((row) => !row.automatic).length;
  return custom ? `${custom} of ${rows.value.length} fields use your order` : "Automatic";
});
const draftChanged = computed(() => {
  if (!open.value) return false;
  return JSON.stringify(storedOrder(open.value, draft.value)) !== JSON.stringify(stored(open.value));
});

const load = async () => {
  try {
    const result = await api.getMetadataFieldOrders();
    if (!result.success) throw new Error(result.error || "Could not load field orders");
    rows.value = result.fields ?? [];
    loadError.value = "";
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : String(error);
  }
};

onMounted(() => onWebviewReady(() => void load()));
// Sync and imports can change the orders: read them again.
useEventListener(window, "wlib-field-orders-changed", () => void load());
useEventListener(window, "wlib-refresh-library", () => {
  if (!open.value) void load();
});

let previewGeneration = 0;
const toggle = (field: OrderField) => {
  ++previewGeneration;
  previewing.value = false;
  if (open.value === field) {
    open.value = "";
    preview.value = null;
    return;
  }
  open.value = field;
  draft.value = effectiveOrder(field, stored(field));
  preview.value = null;
  statuses[field].clear();
};

const runPreview = async (field: OrderField) => {
  const generation = ++previewGeneration;
  previewing.value = false;
  preview.value = null;
  statuses[field].clear();
  const order = storedOrder(field, draft.value);
  if (JSON.stringify(order) === JSON.stringify(stored(field))) {
    preview.value = null;
    return;
  }
  previewing.value = true;
  try {
    const result = await api.previewMetadataFieldOrder(field, order);
    if (generation !== previewGeneration) return;
    if (!result.success) throw new Error(result.error || "Could not preview the order");
    preview.value = result;
  } catch (error) {
    if (generation !== previewGeneration) return;
    statuses[field].error.value = error instanceof Error ? error.message : String(error);
    statuses[field].state.value = "error";
  } finally {
    if (generation === previewGeneration) previewing.value = false;
  }
};

const move = async (field: OrderField, site: string, delta: -1 | 1, event: Event) => {
  const list = (event.currentTarget as HTMLElement | null)?.closest("ol");
  draft.value = moveProvider(field, draft.value, site, delta);
  void runPreview(field);
  // Keep focus on the moved provider: its row moved, and at the top or the
  // bottom the pressed button is now disabled.
  await nextTick();
  const label = delta < 0 ? "up" : "down";
  const again = list?.querySelector<HTMLButtonElement>(`[data-move="${site}-${label}"]:not(:disabled)`)
    ?? list?.querySelector<HTMLButtonElement>(`[data-move^="${site}-"]:not(:disabled)`);
  again?.focus();
};

const useAutomatic = (field: OrderField) => {
  draft.value = effectiveOrder(field, []);
  void runPreview(field);
};

const offerUndo = (message: string, token: string | undefined) => {
  if (!token) return;
  notifyUndo(message, async () => {
    const result = await api.undoMetadataFieldOrder(token);
    if (!result.success) throw new Error(result.error || "Could not undo the change");
    rows.value = result.fields ?? rows.value;
  });
};

const apply = async (field: OrderField) => {
  const order = storedOrder(field, draft.value);
  const problem = orderError(field, order);
  if (problem) {
    statuses[field].error.value = problem;
    statuses[field].state.value = "error";
    return;
  }
  busy.value = true;
  let token: string | undefined;
  const saved = await statuses[field].run(async () => {
    const result = await api.setMetadataFieldOrder(field, order);
    if (!result.success) throw new Error(result.error || "Could not save the order");
    rows.value = result.fields ?? rows.value;
    token = result.undo_token;
  });
  busy.value = false;
  if (!saved) return;
  open.value = "";
  preview.value = null;
  const label = FIELD_ORDER_LABELS[field];
  offerUndo(order.length ? `${label} order saved.` : `${label} uses the automatic order again.`, token);
};

const resetAll = async () => {
  busy.value = true;
  let token: string | undefined;
  const saved = await resetAllStatus.run(async () => {
    const result = await api.resetMetadataFieldOrders();
    if (!result.success) throw new Error(result.error || "Could not reset the orders");
    rows.value = result.fields ?? rows.value;
    token = result.undo_token;
  });
  busy.value = false;
  if (!saved) {
    notifyError("Could not reset the field orders.");
    return;
  }
  open.value = "";
  preview.value = null;
  offerUndo("Every field uses the automatic order again.", token);
};

const previewText = (result: FieldOrderPreviewResponse | null): string => {
  if (!result) return "";
  const changed = result.changed ?? 0;
  const kept = result.kept ?? 0;
  const games = (count: number) => `${count} ${count === 1 ? "game" : "games"}`;
  const head = changed ? `Changes this field in ${games(changed)}.` : "No game shows a different value.";
  return kept ? `${head} ${games(kept)} ${kept === 1 ? "keeps" : "keep"} your own value.` : head;
};
</script>

<template>
  <SettingsGroup id="field-sources" title="Field sources (synced with library)" :summary="groupSummary"
    data-keywords="field order priority prefer">
    <template #actions>
      <button v-if="anyCustom" type="button" class="ui-card-btn" data-testid="field-orders-reset-all"
        :disabled="busy" @click="resetAll">Reset all to automatic</button>
      <SettingsHelpLink page="Getting-Started" anchor="field-sources" />
    </template>
    <template #description>
      Pick which site each field comes from first. A game's own choice and its primary source still come first. Values you typed, copied or locked never change.
    </template>
    <p v-if="loadError" data-settings-row="field-order-error" data-settings-bound
      v-show="settingsRowVisible('field-order-error')" class="text-xs" role="alert" style="color: var(--danger-text)">
      Could not load the field orders. {{ loadError }}
    </p>
    <template v-for="group in FIELD_ORDER_GROUPS" :key="group.label">
      <SettingRow v-for="field in group.fields" :key="field"
        :data-settings-row="`field-order-${field}`" data-settings-bound
        :data-keywords="`field order priority source prefer ${group.label} ${FIELD_ORDER_LABELS[field]} ${field}`"
        v-show="settingsRowVisible(`field-order-${field}`)" :data-testid="`field-order-${field}`"
        layout="stacked" :label="`${group.label}: ${FIELD_ORDER_LABELS[field]}`" :label-id="`field-order-${field}-label`"
        :help="orderSummary(field, stored(field))" :help-id="`field-order-${field}-summary`"
        :save-state="statuses[field].state.value" :save-error="statuses[field].error.value">
        <template #actions>
          <button type="button" class="ui-card-btn" :aria-expanded="open === field"
            :aria-controls="`field-order-${field}-panel`" :aria-describedby="`field-order-${field}-label field-order-${field}-summary`"
            :data-testid="`field-order-${field}-toggle`" :disabled="!rows.length || busy" @click="toggle(field)">
            {{ open === field ? "Close" : "Change order" }}
          </button>
        </template>
        <div v-if="open === field" :id="`field-order-${field}-panel`" class="field-order-panel space-y-3">
          <ol class="field-order-list" :aria-labelledby="`field-order-${field}-label`">
            <li v-for="(site, index) in draft" :key="site" class="field-order-item" :data-site="site">
              <span class="field-order-rank" aria-hidden="true">{{ index + 1 }}</span>
              <span class="field-order-name">
                {{ PROVIDER_NAMES[site] ?? site }}
                <span v-if="offSites(field).has(site)" class="field-order-off">Off on this device: skipped</span>
              </span>
              <span class="field-order-moves">
                <button type="button" class="ui-card-btn field-order-move" :data-move="`${site}-up`"
                  :aria-label="`Move ${PROVIDER_NAMES[site] ?? site} up`" :disabled="index === 0 || busy"
                  @click="void move(field, site, -1, $event)">Up</button>
                <button type="button" class="ui-card-btn field-order-move" :data-move="`${site}-down`"
                  :aria-label="`Move ${PROVIDER_NAMES[site] ?? site} down`" :disabled="index === draft.length - 1 || busy"
                  @click="void move(field, site, 1, $event)">Down</button>
              </span>
            </li>
          </ol>
          <p class="text-xs" role="status" :data-testid="`field-order-${field}-preview`" style="color: var(--text-secondary)">
            <template v-if="previewing">Checking your library…</template>
            <template v-else-if="draftChanged">{{ previewText(preview) }}</template>
          </p>
          <ul v-if="draftChanged && preview?.samples?.length" class="field-order-samples text-xs">
            <li v-for="sample in preview.samples.slice(0, 3)" :key="sample.game_id">
              <span class="font-medium">{{ sample.title }}</span>: {{ sample.after }}
            </li>
          </ul>
          <div class="flex flex-wrap gap-2">
            <button type="button" class="ui-card-btn ui-card-btn--primary" :data-testid="`field-order-${field}-apply`"
              :disabled="!draftChanged || busy || previewing || !preview" @click="apply(field)">Apply</button>
            <button type="button" class="ui-card-btn" :disabled="busy" @click="useAutomatic(field)">Use automatic order</button>
          </div>
        </div>
      </SettingRow>
    </template>
  </SettingsGroup>
</template>

<style scoped>
.field-order-list {
  display: grid;
  gap: 0.375rem;
  list-style: none;
  margin: 0;
  padding: 0;
}
.field-order-item {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  padding: 0.375rem 0.5rem;
  border: 1px solid var(--border);
  border-radius: 0.5rem;
  background: var(--bg-inset);
}
.field-order-rank {
  min-width: 1.5rem;
  color: var(--text-muted);
  font-variant-numeric: tabular-nums;
  font-size: 0.75rem;
}
.field-order-name {
  flex: 1;
  min-width: 0;
  color: var(--text-primary);
  font-size: 0.875rem;
}
.field-order-off {
  display: block;
  color: var(--text-muted);
  font-size: 0.75rem;
}
.field-order-moves {
  display: inline-flex;
  gap: 0.375rem;
}
.field-order-move {
  min-height: 2.25rem;
}
.field-order-samples {
  color: var(--text-secondary);
  list-style: disc;
  padding-inline-start: 1.25rem;
}
</style>
