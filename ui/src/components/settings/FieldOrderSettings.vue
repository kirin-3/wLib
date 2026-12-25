<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Settings → Sources → Field sources: the global source order of each field.
     Each field is one searchable row, collapsed to a summary. "Change order"
     opens an ordered list (SourceOrderEditor); a change shows a preview of what
     it does to the library before Apply. "Use this order for all fields" saves
     every field at once. Both offer Undo.
     Errors show in the row, not in a toast. -->
<script setup lang="ts">
import { usePageHold } from "../../composables/usePageResume";
import { computed, onUnmounted, ref } from "vue";
import { api, type FieldOrderPreviewResponse, type FieldOrderRow } from "../../services/api";
import { useSaveStatus } from "../../composables/useSaveStatus";
import { useSettingsGroupLoad } from "../../composables/useSettingsGroupLoad";
import { useEventListener } from "../../composables/useEventListener";
import { useSettingsRowVisibility } from "../../utils/settingsVisibility";
import {
  FIELD_ORDER_GROUPS,
  FIELD_ORDER_LABELS,
  ORDERABLE_FIELDS,
  PROVIDER_NAMES,
  effectiveOrder,
  orderError,
  orderForAllFields,
  orderSummary,
  storedOrder,
  type OrderField,
} from "../../utils/fieldOrder";
import { focusIfLost } from "../../utils/removalFocus";
import { saveErrorText } from "../../utils/saveError";
import { loadingSummary } from "../../utils/settingsSummary";
import { errorReason, notify, notifyUndo } from "../../utils/toast";
import SourceOrderEditor from "../SourceOrderEditor.vue";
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
const offSites = (field: OrderField): string[] =>
  (rowFor(field)?.providers ?? []).filter((item) => !item.enabled).map((item) => item.site);
const anyCustom = computed(() => rows.value.some((row) => !row.automatic));
const draftChanged = computed(() => {
  if (!open.value) return false;
  return JSON.stringify(storedOrder(open.value, draft.value)) !== JSON.stringify(stored(open.value));
});

// What "Use this order for all fields" would store, and whether that changes anything.
const forAll = computed(() => (open.value ? orderForAllFields(draft.value, stored) : null));
const forAllChanges = computed(() => {
  const all = forAll.value;
  return !!all && ORDERABLE_FIELDS.some((field) => JSON.stringify(all[field]) !== JSON.stringify(stored(field)));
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

const { loaded, failed } = useSettingsGroupLoad("Field sources", async () => {
  await load();
  if (loadError.value) throw new Error(loadError.value);
});
const groupSummary = computed(() => {
  const custom = rows.value.filter((row) => !row.automatic).length;
  return loadingSummary(loaded.value, failed.value)
    ?? { text: custom ? `${custom} of ${rows.value.length} fields use your order` : "Automatic", attention: false };
});
// Sync and imports can change the orders: read them again.
useEventListener(window, "wlib-field-orders-changed", () => void load());
useEventListener(window, "wlib-refresh-library", () => {
  if (!open.value) void load();
});

let previewGeneration = 0;
// A preview reads the whole library, so fast presses share one: it runs when they stop.
const PREVIEW_DELAY_MS = 400;
let previewTimer: ReturnType<typeof setTimeout> | undefined;
onUnmounted(() => clearTimeout(previewTimer));
const dropPreview = () => {
  ++previewGeneration;
  clearTimeout(previewTimer);
  previewing.value = false;
  preview.value = null;
};
const toggle = (field: OrderField) => {
  dropPreview();
  // Opening and closing both drop the draft, and an error about it. "Try again" would save the draft of another field.
  statuses[field].clear();
  if (open.value) statuses[open.value].clear();
  if (open.value === field) {
    open.value = "";
    return;
  }
  open.value = field;
  draft.value = effectiveOrder(field, stored(field));
};

const runPreview = async (field: OrderField) => {
  const generation = ++previewGeneration;
  previewing.value = true;
  try {
    const result = await api.previewMetadataFieldOrder(field, storedOrder(field, draft.value));
    if (generation !== previewGeneration) return;
    if (!result.success) throw new Error(result.error || "Could not preview the order");
    preview.value = result;
  } catch (error) {
    if (generation !== previewGeneration) return;
    statuses[field].fail(errorReason(error), () => editDraft(field, draft.value, 0));
  } finally {
    if (generation === previewGeneration) previewing.value = false;
  }
};

const editDraft = (field: OrderField, order: string[], delay = PREVIEW_DELAY_MS) => {
  draft.value = order;
  dropPreview();
  statuses[field].clear();
  if (!draftChanged.value) return;
  previewing.value = true; // Also while it waits, so Apply stays off until the numbers are in.
  previewTimer = setTimeout(() => void runPreview(field), delay);
};

/** Close the order after a save. Its buttons go away, so the row's button gets the focus. */
const closeSaved = (field: OrderField) => {
  open.value = "";
  dropPreview();
  return focusIfLost(() => document.querySelector<HTMLElement>(`[data-testid="field-order-${field}-toggle"]`));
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
    statuses[field].fail(problem);
    return;
  }
  busy.value = true;
  let token: string | undefined;
  const saved = await statuses[field].run(async () => {
    const result = await api.setMetadataFieldOrder(field, order);
    if (!result.success) throw new Error(result.error || "Could not save the order");
    rows.value = result.fields ?? rows.value;
    token = result.undo_token;
  }, () => apply(field));
  busy.value = false;
  if (!saved) return;
  await closeSaved(field);
  const label = FIELD_ORDER_LABELS[field];
  offerUndo(order.length ? `${label} order saved.` : `${label} uses the automatic order again.`, token);
};

const applyToAll = async (field: OrderField) => {
  const orders = forAll.value;
  if (!orders) return;
  busy.value = true;
  let token: string | undefined;
  const saved = await statuses[field].run(async () => {
    const result = await api.setMetadataFieldOrders(orders);
    if (!result.success) throw new Error(result.error || "Could not save the orders");
    rows.value = result.fields ?? rows.value;
    token = result.undo_token;
  }, () => applyToAll(field));
  busy.value = false;
  if (!saved) return;
  await closeSaved(field);
  offerUndo(`All ${ORDERABLE_FIELDS.length} fields use this order now.`, token);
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
    notify(saveErrorText(resetAllStatus.error.value), "error", "Could not reset the field orders", { label: "Try again", run: () => void resetAll() });
    return;
  }
  if (open.value) statuses[open.value].clear();
  open.value = "";
  dropPreview();
  // The button goes away when every field is automatic.
  await focusIfLost(() => document.querySelector<HTMLElement>("#field-sources .settings-group-toggle"));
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

usePageHold(() => (open.value && draftChanged.value ? "a site order is not saved" : ""));
</script>

<template>
  <SettingsGroup id="field-sources" title="Field sources" :summary="groupSummary.text" :attention="groupSummary.attention"
    data-keywords="field order priority prefer">
    <template #actions>
      <button v-if="anyCustom" type="button" class="ui-card-btn" data-testid="field-orders-reset-all" aria-label="Reset all to automatic: Field sources"
        :disabled="busy" @click="resetAll">Reset all to automatic</button>
      <SettingsHelpLink page="Sources-and-Metadata" anchor="field-sources" />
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
        :save-state="statuses[field].state.value" :save-error="statuses[field].error.value" :save-retry="statuses[field].retry.value">
        <template #actions>
          <button type="button" class="ui-card-btn" :aria-expanded="open === field"
            :aria-controls="open === field ? `field-order-${field}-panel` : undefined"
            :aria-label="`${open === field ? 'Close' : 'Change order'}: ${group.label}: ${FIELD_ORDER_LABELS[field]}`" :aria-describedby="`field-order-${field}-summary`"
            :data-testid="`field-order-${field}-toggle`" :disabled="!rows.length || busy" @click="toggle(field)">
            {{ open === field ? "Close" : "Change order" }}
          </button>
        </template>
        <div v-if="open === field" :id="`field-order-${field}-panel`" class="field-order-panel space-y-3">
          <SourceOrderEditor :order="draft" :names="PROVIDER_NAMES" :off="offSites(field)" :disabled="busy"
            :labelledby="`field-order-${field}-label`" @update:order="editDraft(field, $event)" />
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
            <button type="button" class="ui-card-btn ui-card-btn--primary" :data-testid="`field-order-${field}-apply`" :aria-label="`Apply: ${group.label}: ${FIELD_ORDER_LABELS[field]}`"
              :disabled="!draftChanged || busy || previewing || !preview" @click="apply(field)">Apply</button>
            <button type="button" class="ui-card-btn" :aria-label="`Use automatic order: ${group.label}: ${FIELD_ORDER_LABELS[field]}`" :disabled="busy" @click="editDraft(field, effectiveOrder(field, []))">Use automatic order</button>
            <button type="button" class="ui-card-btn" :data-testid="`field-order-${field}-apply-all`"
              :disabled="!forAllChanges || busy" @click="applyToAll(field)">Use this order for all fields</button>
          </div>
        </div>
      </SettingRow>
    </template>
  </SettingsGroup>
</template>

<style scoped>
.field-order-samples {
  color: var(--text-secondary);
  list-style: disc;
  padding-inline-start: 1.25rem;
}
</style>
