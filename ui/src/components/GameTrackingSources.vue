<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Game details → Info → "Where updates and status come from": this game's
     version and development-status tracking. Each role follows the library
     setting or its own choice, shows which source gave the result (fallback
     or stale when so) and what every source last reported. A change saves at
     once, sends no request and can be undone; it never changes the installed,
     skipped or finished version and is never reported as an update. -->
<script setup lang="ts">
import { IconChevronDown } from "@tabler/icons-vue";
import { computed, ref, watch } from "vue";
import { api, type GameTrackingResponse, type GameTrackingRole, type TrackingRole } from "../services/api";
import { useEventListener } from "../composables/useEventListener";
import { lowerInEnglish, t } from "../i18n";
import {
  TRACKING_ROLES,
  TRACKING_ROLE_LABELS,
  trackingAttribution,
  trackingChoiceText,
  trackingConflictText,
  trackingOptionValue,
  trackingOptions,
  trackingPolicySummary,
  trackingSourceName,
  trackingStatusLabel,
} from "../utils/updateCheck";
import { notifyError, notifyUndo } from "../utils/toast";

const props = defineProps<{
  gameId: number;
  busy?: boolean | undefined;
}>();

const open = ref(false);
const acting = ref(false);
const actionError = ref<Partial<Record<TrackingRole, string>>>({});
const response = ref<GameTrackingResponse | null>(null);

const roleOf = (role: TrackingRole): GameTrackingRole | undefined => response.value?.roles?.[role];
const disabled = computed(() => acting.value || !!props.busy || !response.value?.success);
const summaryText = computed(() => {
  const own = TRACKING_ROLES.filter((role) => roleOf(role)?.game_policy);
  return own.length ? own.map((role) => `${TRACKING_ROLE_LABELS[role]}: ${trackingPolicySummary(roleOf(role)?.game_policy, role)}`).join(" · ") : "";
});

const load = async () => {
  const gameId = props.gameId;
  try {
    const result = await api.getGameTracking(gameId);
    if (props.gameId === gameId) response.value = result;
  } catch (error) {
    if (props.gameId === gameId) response.value = { success: false, error: error instanceof Error ? error.message : String(error) };
  }
};

watch(() => props.gameId, () => {
  response.value = null;
  actionError.value = {};
  if (open.value) void load();
});
watch(open, (now) => {
  if (now && !response.value) void load();
});
useEventListener(window, "wlib-refresh-library", () => {
  if (open.value && !acting.value) void load();
});

const valueText = (role: TrackingRole, value: string): string =>
  role === "status" ? trackingStatusLabel(value) : value || t("game.tracking.no_version_yet");

const choose = async (role: TrackingRole, value: string) => {
  const row = roleOf(role);
  if (!row || disabled.value) return;
  const option = trackingOptions(role, row.game_policy, row.global_policy).find((item) => item.value === value);
  if (!option) return;
  const gameId = props.gameId;
  acting.value = true;
  actionError.value = { ...actionError.value, [role]: "" };
  try {
    const result = await api.setGameTrackingPolicy(gameId, role, option.policy);
    if (!result.success) {
      if (props.gameId === gameId) actionError.value = { ...actionError.value, [role]: result.error || t("game.tracking.could_not_save_the_choice") };
      return;
    }
    await load();
    const previous = result.previous;
    if (result.changed && previous) {
      const follows = TRACKING_ROLE_LABELS[role];
      const message = option.policy
        ? t("game.tracking.follows", { follows, choice: lowerInEnglish(trackingPolicySummary(option.policy, role)) })
        : t("game.tracking.follows_library", { follows });
      notifyUndo(message, async () => {
        const undone = await api.setGameTrackingPolicy(gameId, role, previous.tracking_policy?.[role] ?? null);
        if (!undone.success) throw new Error(undone.error || t("frame.undo_change_failed"));
        if (props.gameId === gameId) await load();
      });
    }
  } catch (error) {
    notifyError(error instanceof Error ? error.message : String(error));
  } finally {
    acting.value = false;
  }
};
</script>

<template>
  <section class="tracking-sources space-y-3" aria-labelledby="tracking-sources-heading" data-testid="tracking-sources">
    <h3 id="tracking-sources-heading" class="detail-group-heading">
      <button type="button" class="tracking-sources-toggle source-disclosure" :aria-expanded="open" aria-controls="tracking-sources-body"
        data-testid="tracking-sources-toggle" @click="open = !open">
        <span class="source-disclosure-text">
          <span class="source-disclosure-title">{{ t("game.tracking.where_updates_and_status_come") }}</span>
          <span class="source-disclosure-summary">{{ summaryText || t("game.tracking.same_as_the_library_setting") }}</span>
        </span>
        <IconChevronDown class="source-disclosure-chevron" aria-hidden="true" />
      </button>
    </h3>
    <div v-if="open" id="tracking-sources-body" class="space-y-4">
      <p class="text-xs" style="color: var(--text-muted)">
        {{ t("game.tracking.choose_which_site_gives") }}
      </p>
      <p v-if="!response" class="text-xs" style="color: var(--text-muted)">{{ t("game.tracking.loading") }}</p>
      <p v-else-if="!response.success" class="text-xs" role="alert" style="color: var(--danger-text)">
        {{ response.error || t("game.tracking.could_not_load_the_tracking") }}
      </p>
      <template v-else>
        <div v-for="role in TRACKING_ROLES" :key="role" class="tracking-role space-y-2" :data-testid="`tracking-role-${role}`">
          <template v-if="roleOf(role)">
            <label :for="`game-tracking-${role}`" class="tracking-label">{{ TRACKING_ROLE_LABELS[role] }}</label>
            <select :id="`game-tracking-${role}`" class="settings-input w-full" :disabled="disabled"
              :aria-describedby="`game-tracking-${role}-result`" :data-testid="`game-tracking-${role}-select`"
              :value="trackingOptionValue(role, roleOf(role)?.game_policy, roleOf(role)?.global_policy)"
              @change="void choose(role, ($event.target as HTMLSelectElement).value)">
              <option v-for="option in trackingOptions(role, roleOf(role)?.game_policy, roleOf(role)?.global_policy)"
                :key="option.value" :value="option.value">{{ option.label }}</option>
            </select>
            <p :id="`game-tracking-${role}-result`" class="tracking-result" :data-testid="`game-tracking-${role}-result`">
              <span class="tracking-value">{{ valueText(role, roleOf(role)?.value ?? "") }}</span>
              <span v-if="trackingAttribution(roleOf(role))"> · {{ trackingAttribution(roleOf(role)) }}</span>
              <span v-else-if="roleOf(role)?.site"> · {{ t("game.tracking.from_automatic", { site: trackingSourceName(roleOf(role)?.site ?? "") }) }}</span>
              <span class="block">{{ trackingChoiceText(roleOf(role)?.game_policy, roleOf(role)?.global_policy, role) }}</span>
              <span v-if="trackingConflictText(role, roleOf(role))" class="block" :data-testid="`game-tracking-${role}-conflicts`">
                {{ trackingConflictText(role, roleOf(role)) }}.
                {{ role === "version" ? t("game.tracking.they_are_not_compared") : t("game.tracking.first_source_in_your_choice") }}
              </span>
            </p>
            <ul v-if="roleOf(role)?.observations?.length" class="tracking-list" :aria-label="t('game.tracking.by_source', { role: TRACKING_ROLE_LABELS[role] })">
              <li v-for="item in roleOf(role)?.observations ?? []" :key="item.site" class="tracking-row" :data-site="item.site"
                :data-available="item.available ? 'true' : 'false'">
                <span class="tracking-name">{{ trackingSourceName(item.site) }}</span>
                <span class="tracking-detail">
                  {{ valueText(role, item.value) }}<template v-if="!item.available">{{ " " }}{{ t("game.tracking.not_in_use_now") }}</template>
                </span>
              </li>
            </ul>
            <p v-if="actionError[role]" class="text-xs" role="alert" style="color: var(--danger-text)" :data-testid="`game-tracking-${role}-error`">
              {{ actionError[role] }}
            </p>
          </template>
        </div>
      </template>
    </div>
  </section>
</template>

<style scoped>
.tracking-detail {
  color: var(--text-muted);
  font-size: 0.75rem;
  font-weight: 400;
  text-transform: none;
  letter-spacing: normal;
}
.tracking-label {
  display: block;
  color: var(--text-primary);
  font-size: 0.8125rem;
  font-weight: 600;
}
.tracking-result {
  color: var(--text-secondary);
  font-size: 0.75rem;
}
.tracking-value {
  color: var(--text-primary);
  font-weight: 600;
}
.tracking-list {
  display: grid;
  gap: 0.375rem;
  list-style: none;
  margin: 0;
  padding: 0;
}
.tracking-row {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.5rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 0.375rem 0.75rem;
}
.tracking-row[data-available="false"] {
  border-style: dashed;
}
.tracking-name {
  color: var(--text-primary);
  font-size: 0.8125rem;
}
</style>
