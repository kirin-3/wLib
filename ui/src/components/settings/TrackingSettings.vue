<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Settings → Sources → Update tracking: where the library takes each game's
     latest version and its development status from, chosen apart from the
     field sources. Each select saves at once (status next to it) and offers
     Undo. A change sends no request and is never an update: the library shows
     the result again from what the sources already reported. -->
<script setup lang="ts">
import { computed, ref } from "vue";
import { api, type TrackingPolicyResponse, type TrackingRole, type TrackingRolePolicy } from "../../services/api";
import { useSaveStatus } from "../../composables/useSaveStatus";
import { useSettingsGroupLoad } from "../../composables/useSettingsGroupLoad";
import { useEventListener } from "../../composables/useEventListener";
import { useSettingsRowVisibility } from "../../utils/settingsVisibility";
import {
  TRACKING_ROLES,
  TRACKING_ROLE_LABELS,
  trackingOptionValue,
  trackingOptions,
  trackingPolicySummary,
  trackingSourceName,
} from "../../utils/updateCheck";
import { focusIfLost } from "../../utils/removalFocus";
import { saveErrorText } from "../../utils/saveError";
import { loadingSummary } from "../../utils/settingsSummary";
import { notify, notifyUndo } from "../../utils/toast";
import SettingRow from "./SettingRow.vue";
import SettingsGroup from "./SettingsGroup.vue";
import SettingsHelpLink from "./SettingsHelpLink.vue";

const settingsRowVisible = useSettingsRowVisibility();
const AUTOMATIC: TrackingRolePolicy = { mode: "automatic", sources: [] };

const response = ref<TrackingPolicyResponse | null>(null);
const loadError = ref("");
const busy = ref(false);
const statuses: Record<TrackingRole, ReturnType<typeof useSaveStatus>> = {
  version: useSaveStatus(),
  status: useSaveStatus(),
};
const resetStatus = useSaveStatus();

const HELP: Record<TrackingRole, string> = {
  version: "Where a game's latest version comes from. Updates, skips and downloads use it.",
  status: "Where Completed, On hold and Abandoned come from.",
};

const policyOf = (role: TrackingRole): TrackingRolePolicy => response.value?.policy?.[role] ?? AUTOMATIC;
const anyCustom = computed(() => TRACKING_ROLES.some((role) => policyOf(role).mode !== "automatic"));
const offNames = (role: TrackingRole): string[] =>
  (response.value?.providers?.[role] ?? [])
    .filter((item) => !item.enabled && policyOf(role).sources.includes(item.site))
    .map((item) => trackingSourceName(item.site));

const load = async () => {
  try {
    const result = await api.getTrackingPolicy();
    if (!result.success) throw new Error(result.error || "Could not load update tracking");
    response.value = result;
    loadError.value = "";
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : String(error);
  }
};

const { loaded, failed } = useSettingsGroupLoad("Update tracking", async () => {
  await load();
  if (loadError.value) throw new Error(loadError.value);
});
const groupSummary = computed(() => loadingSummary(loaded.value, failed.value) ?? {
  text: anyCustom.value
    ? TRACKING_ROLES.map((role) => `${TRACKING_ROLE_LABELS[role]}: ${trackingPolicySummary(policyOf(role), role)}`).join(" · ")
    : "Automatic",
  attention: false,
});
// Sync and imports can change the policy: read it again.
useEventListener(window, "wlib-refresh-library", () => {
  if (!busy.value) void load();
});

const save = async (role: TrackingRole, policy: TrackingRolePolicy, again: () => unknown): Promise<TrackingRolePolicy | null> => {
  busy.value = true;
  let previous: TrackingRolePolicy | null = null;
  const saved = await statuses[role].run(async () => {
    const result = await api.setTrackingPolicy(role, policy);
    if (!result.success) throw new Error(result.error || "Could not save the choice");
    response.value = { ...response.value, ...result };
    const before = result.previous;
    previous = before && "mode" in before ? (before as TrackingRolePolicy) : null;
  }, again);
  busy.value = false;
  return saved ? previous : null;
};

const choose = async (role: TrackingRole, value: string) => {
  const option = trackingOptions(role, policyOf(role)).find((item) => item.value === value);
  if (!option?.policy) return;
  const previous = await save(role, option.policy, () => choose(role, value));
  if (!previous) return;
  const label = TRACKING_ROLE_LABELS[role];
  notifyUndo(`${label}: ${trackingPolicySummary(option.policy, role).toLowerCase()}.`, async () => {
    const result = await api.setTrackingPolicy(role, previous as TrackingRolePolicy);
    if (!result.success) throw new Error(result.error || "Could not undo the change");
    response.value = { ...response.value, ...result };
  });
};

const resetAll = async () => {
  busy.value = true;
  let previous: Record<TrackingRole, TrackingRolePolicy> | null = null;
  const saved = await resetStatus.run(async () => {
    const result = await api.resetTrackingPolicy();
    if (!result.success) throw new Error(result.error || "Could not reset update tracking");
    response.value = { ...response.value, ...result };
    previous = (result.previous ?? null) as Record<TrackingRole, TrackingRolePolicy> | null;
  });
  busy.value = false;
  if (!saved) {
    notify(saveErrorText(resetStatus.error.value), "error", "Could not reset update tracking", { label: "Try again", run: () => void resetAll() });
    return;
  }
  for (const role of TRACKING_ROLES) statuses[role].clear();
  // The button goes away when both are automatic.
  await focusIfLost(() => document.querySelector<HTMLElement>("#update-tracking .settings-group-toggle"));
  const before = previous as Record<TrackingRole, TrackingRolePolicy> | null;
  if (!before) return;
  notifyUndo("Update tracking is automatic again.", async () => {
    for (const role of TRACKING_ROLES) {
      const result = await api.setTrackingPolicy(role, before[role]);
      if (!result.success) throw new Error(result.error || "Could not undo the change");
      response.value = { ...response.value, ...result };
    }
  });
};
</script>

<template>
  <SettingsGroup id="update-tracking" title="Update tracking" :summary="groupSummary.text" :attention="groupSummary.attention"
    data-keywords="update tracking version status completed abandoned prefer source follow">
    <template #actions>
      <button v-if="anyCustom" type="button" class="ui-card-btn" data-testid="tracking-reset-all" aria-label="Reset to automatic: Update tracking"
        :disabled="busy" @click="resetAll">Reset to automatic</button>
      <SettingsHelpLink page="Updates-and-Downloads" anchor="choose-where-updates-and-status-come-from" />
    </template>
    <template #description>
      Choose which site gives each game's version and development status, apart from the field sources. A game's own choice
      comes first. A change sends no request and is never reported as an update.
    </template>
    <p v-if="loadError" data-settings-row="tracking-error" data-settings-bound
      v-show="settingsRowVisible('tracking-error')" class="text-xs" role="alert" style="color: var(--danger-text)">
      Could not load update tracking. {{ loadError }}
    </p>
    <SettingRow v-for="role in TRACKING_ROLES" :key="role"
      :data-settings-row="`tracking-${role}`" data-settings-bound
      :data-keywords="`update tracking ${TRACKING_ROLE_LABELS[role]} prefer source follow f95zone lewdcorner ryuugames vndb`"
      v-show="settingsRowVisible(`tracking-${role}`)" :data-testid="`tracking-${role}`"
      :label="TRACKING_ROLE_LABELS[role]" :control-id="`tracking-${role}-select`" :help="HELP[role]"
      :save-state="statuses[role].state.value" :save-error="statuses[role].error.value" :save-retry="statuses[role].retry.value">
      <select :id="`tracking-${role}-select`" class="settings-input"
        :data-testid="`tracking-${role}-select`" :disabled="!response || busy"
        :value="trackingOptionValue(role, policyOf(role))"
        @change="void choose(role, ($event.target as HTMLSelectElement).value)">
        <option v-for="option in trackingOptions(role, policyOf(role))" :key="option.value" :value="option.value">
          {{ option.label }}
        </option>
      </select>
      <template v-if="offNames(role).length" #after>
        <p class="text-xs" style="color: var(--text-muted)" :data-testid="`tracking-${role}-off`">
          Off on this device, so skipped here: {{ offNames(role).join(", ") }}.
        </p>
      </template>
    </SettingRow>
  </SettingsGroup>
</template>
