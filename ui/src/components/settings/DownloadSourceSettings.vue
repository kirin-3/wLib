<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Settings → Downloads → Download sources: which site the build picker and
     Download selected use first (configure-game-download-sources), apart from
     the field sources and update tracking. The order saves on Apply, the
     purchase switch at once; both offer Undo. A change never turns a site on
     and never changes queued downloads. -->
<script setup lang="ts">
import { usePageHold } from "../../composables/usePageResume";
import { computed, ref } from "vue";
import { api, type DownloadPolicy, type DownloadPolicyResponse, type DownloadSite } from "../../services/api";
import { useSaveStatus } from "../../composables/useSaveStatus";
import { useSettingsGroupLoad } from "../../composables/useSettingsGroupLoad";
import { useEventListener } from "../../composables/useEventListener";
import { useSettingsRowVisibility } from "../../utils/settingsVisibility";
import { DOWNLOAD_POLICY_SITE_NAMES, editableOrder, orderSummary, sameOrder } from "../../utils/downloadPolicy";
import { focusIfLost } from "../../utils/removalFocus";
import { repeatChange, saveErrorText } from "../../utils/saveError";
import { loadingSummary } from "../../utils/settingsSummary";
import { notify, notifyUndo } from "../../utils/toast";
import SourceOrderEditor from "../SourceOrderEditor.vue";
import SettingRow from "./SettingRow.vue";
import SettingsGroup from "./SettingsGroup.vue";
import SettingsHelpLink from "./SettingsHelpLink.vue";

const settingsRowVisible = useSettingsRowVisibility();
const response = ref<DownloadPolicyResponse | null>(null);
const loadError = ref("");
const busy = ref(false);
const open = ref(false);
const draft = ref<DownloadSite[]>([]);
const orderStatus = useSaveStatus();
const purchaseStatus = useSaveStatus();
const resetStatus = useSaveStatus();

const stored = computed<DownloadSite[]>(() => response.value?.policy?.order ?? []);
const prefer = computed(() => response.value?.policy?.prefer_purchases === true);
const custom = computed(() => stored.value.length > 0 || prefer.value);
const offSites = computed(() => (response.value?.sites ?? []).filter((item) => !item.enabled).map((item) => item.site));
const draftChanged = computed(() => !sameOrder(draft.value, editableOrder(stored.value)) || !stored.value.length);

const load = async () => {
  try {
    const result = await api.getDownloadPolicy();
    if (!result.success) throw new Error(result.error || "Could not load the download sources");
    response.value = result;
    loadError.value = "";
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : String(error);
  }
};
const { loaded, failed } = useSettingsGroupLoad("Download sources", async () => {
  await load();
  if (loadError.value) throw new Error(loadError.value);
});
const groupSummary = computed(() => {
  const loading = loadingSummary(loaded.value, failed.value);
  if (loading) return loading;
  if (!custom.value) return { text: "Automatic", attention: false };
  const parts = [stored.value.length ? orderSummary(stored.value) : "Automatic order"];
  if (prefer.value) parts.push("prefer purchases");
  return { text: parts.join(" · "), attention: false };
});
// Sync and imports can change the policy: read it again.
useEventListener(window, "wlib-refresh-library", () => {
  if (!busy.value) void load();
});

const toggle = () => {
  orderStatus.clear(); // Opening and closing both drop the draft, and an error about it.
  open.value = !open.value;
  if (open.value) draft.value = editableOrder(stored.value);
};

const save = async (status: ReturnType<typeof useSaveStatus>, policy: DownloadPolicy, again: () => unknown): Promise<Required<DownloadPolicy> | null> => {
  busy.value = true;
  let previous: Required<DownloadPolicy> | null = null;
  const saved = await status.run(async () => {
    const result = await api.setDownloadPolicy(policy);
    if (!result.success) throw new Error(result.error || "Could not save the choice");
    response.value = { ...response.value, ...result };
    previous = result.previous ?? null;
  }, again);
  busy.value = false;
  return saved ? previous : null;
};

const undo = (previous: DownloadPolicy) => async () => {
  const result = await api.setDownloadPolicy(previous);
  if (!result.success) throw new Error(result.error || "Could not undo the change");
  response.value = { ...response.value, ...result };
};

const applyOrder = async (order: DownloadSite[]) => {
  const previous = await save(orderStatus, { order }, () => applyOrder(order));
  if (!previous) return;
  open.value = false;
  // Apply went away with the list.
  await focusIfLost(() => document.querySelector<HTMLElement>('[data-testid="download-order-toggle"]'));
  notifyUndo(order.length ? `Download order: ${orderSummary(order)}.` : "The download order is automatic again.", undo({ order: previous.order }));
};

const setPrefer = async (event: Event) => {
  const input = event.target as HTMLInputElement;
  const value = input.checked;
  const previous = await save(purchaseStatus, { prefer_purchases: value }, repeatChange(event, setPrefer));
  if (!previous) {
    input.checked = prefer.value;
    return;
  }
  notifyUndo(value ? "Verified DLsite purchases come first." : "Purchases are not preferred.", undo({ prefer_purchases: previous.prefer_purchases }));
};

const resetAll = async () => {
  busy.value = true;
  let previous: Required<DownloadPolicy> | null = null;
  const saved = await resetStatus.run(async () => {
    const result = await api.resetDownloadPolicy();
    if (!result.success) throw new Error(result.error || "Could not reset the download sources");
    response.value = { ...response.value, ...result };
    previous = result.previous ?? null;
  });
  busy.value = false;
  if (!saved) {
    notify(saveErrorText(resetStatus.error.value), "error", "Could not reset the download sources", { label: "Try again", run: () => void resetAll() });
    return;
  }
  orderStatus.clear();
  purchaseStatus.clear();
  open.value = false;
  // The button goes away when everything is automatic.
  await focusIfLost(() => document.querySelector<HTMLElement>("#download-sources .settings-group-toggle"));
  if (previous) notifyUndo("Download sources are automatic again.", undo(previous));
};

usePageHold(() => (open.value && draftChanged.value ? "a download order is not saved" : ""));
</script>

<template>
  <SettingsGroup id="download-sources" title="Download sources" :summary="groupSummary.text" :attention="groupSummary.attention"
    data-keywords="download source order site prefer purchase dlsite lewdcorner f95zone ryuugames picker">
    <template #actions>
      <button v-if="custom" type="button" class="ui-card-btn" data-testid="download-sources-reset" aria-label="Reset to automatic: Download sources"
        :disabled="busy" @click="resetAll">Reset to automatic</button>
      <SettingsHelpLink page="Updates-and-Downloads" anchor="choose-where-downloads-come-from" />
    </template>
    <template #description>
      Choose which site the download list and Download selected use first. A game's own choice comes first. wLib still
      checks the version: a build that is not the tracked version waits for your choice, and no site is turned on for you.
    </template>
    <p v-if="loadError" data-settings-row="download-sources-error" data-settings-bound
      v-show="settingsRowVisible('download-sources-error')" class="text-xs" role="alert" style="color: var(--danger-text)">
      Could not load the download sources. {{ loadError }}
    </p>
    <SettingRow data-settings-row="download-order" data-settings-bound
      data-keywords="download order site first prefer lewdcorner f95zone dlsite ryuugames picker"
      v-show="settingsRowVisible('download-order')" data-testid="download-order"
      layout="stacked" label="Download order" label-id="download-order-label"
      :help="orderSummary(stored)" help-id="download-order-summary"
      :save-state="orderStatus.state.value" :save-error="orderStatus.error.value" :save-retry="orderStatus.retry.value">
      <template #actions>
        <button type="button" class="ui-card-btn" :aria-expanded="open" :aria-controls="open ? 'download-order-panel' : undefined"
          :aria-label="`${open ? 'Close' : 'Change order'}: Download order`" aria-describedby="download-order-summary" data-testid="download-order-toggle"
          :disabled="!response || busy" @click="toggle">{{ open ? "Close" : "Change order" }}</button>
      </template>
      <div v-if="open" id="download-order-panel" class="space-y-3">
        <SourceOrderEditor v-model:order="draft" :names="DOWNLOAD_POLICY_SITE_NAMES" :off="offSites" :disabled="busy"
          labelledby="download-order-label" testid="download-order-list" />
        <div class="flex flex-wrap gap-2">
          <button type="button" class="ui-card-btn ui-card-btn--primary" data-testid="download-order-apply" aria-label="Apply: Download order"
            :disabled="!draftChanged || busy" @click="applyOrder(draft)">Apply</button>
          <button type="button" class="ui-card-btn" data-testid="download-order-automatic" aria-label="Use automatic order: Download order"
            :disabled="busy || !stored.length" @click="applyOrder([])">Use automatic order</button>
        </div>
      </div>
    </SettingRow>
    <SettingRow data-settings-row="download-prefer-purchases" data-settings-bound
      data-keywords="prefer verified purchase dlsite owned bought account download first"
      v-show="settingsRowVisible('download-prefer-purchases')" data-testid="download-prefer-purchases"
      label="Prefer verified purchases" control-id="download-prefer-purchases-switch"
      help="Use your DLsite purchase first when it is this game's own DLsite listing, you are signed in, and no newer tracked version is waiting. Owning a game in the library alone is not enough."
      :save-state="purchaseStatus.state.value" :save-error="purchaseStatus.error.value" :save-retry="purchaseStatus.retry.value">
      <label class="relative inline-flex items-center cursor-pointer shrink-0">
        <input id="download-prefer-purchases-switch" type="checkbox" role="switch" class="sr-only peer"
          :checked="prefer" :disabled="!response || busy"
          @change="setPrefer" />
        <div class="ui-toggle"></div>
      </label>
    </SettingRow>
  </SettingsGroup>
</template>
