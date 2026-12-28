<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Game details → Info → "Where downloads come from": this game's download
     order and purchase preference (configure-game-download-sources). Each
     choice follows the library setting or the game's own; a change saves at
     once (the custom order on Apply) and can be undone. Queued downloads keep
     their site and build. -->
<script setup lang="ts">
import { IconChevronDown } from "@tabler/icons-vue";
import { computed, ref, watch } from "vue";
import { api, type DownloadSite, type GameDownloadPolicyResponse } from "../services/api";
import { useEventListener } from "../composables/useEventListener";
import { t } from "../i18n";
import {
  DOWNLOAD_POLICY_SITE_NAMES,
  editableOrder,
  gameOrderChoice,
  gamePolicySummary,
  gamePurchaseChoice,
  inheritOrderLabel,
  inheritPurchaseLabel,
  orderSummary,
  sameOrder,
  type GameOrderChoice,
  type GamePurchaseChoice,
} from "../utils/downloadPolicy";
import { notifyError, notifyUndo } from "../utils/toast";
import SourceOrderEditor from "./SourceOrderEditor.vue";

const props = defineProps<{
  gameId: number;
  busy?: boolean | undefined;
}>();

const open = ref(false);
const acting = ref(false);
const actionError = ref("");
const response = ref<GameDownloadPolicyResponse | null>(null);
// The custom order the user is editing (shown while "Custom order" is chosen).
const draft = ref<DownloadSite[]>([]);
const editing = ref(false);

const own = computed(() => response.value?.game_policy ?? {});
const orderChoice = computed<GameOrderChoice>(() => (editing.value ? "custom" : gameOrderChoice(own.value)));
const purchaseChoice = computed<GamePurchaseChoice>(() => gamePurchaseChoice(own.value));
const disabled = computed(() => acting.value || !!props.busy || !response.value?.success);
const offSites = computed(() => (response.value?.sites ?? []).filter((item) => !item.enabled).map((item) => item.site));
const draftChanged = computed(() => !sameOrder(draft.value, editableOrder(own.value.order)));
const summaryText = computed(() => gamePolicySummary(response.value?.game_policy));
const resultText = computed(() => {
  const effective = response.value?.effective;
  if (!effective) return "";
  const order = effective.order.length ? orderSummary(effective.order) : t("game.download_sources.tracked_first");
  const now = effective.order_from === "game" ? t("game.download_sources.now_game", { order })
    : effective.order_from === "global" ? t("game.download_sources.now_library", { order })
      : t("game.download_sources.now_automatic", { order });
  return effective.prefer_purchases ? `${now} ${t("game.download_sources.purchases_first")}` : now;
});

const load = async () => {
  const gameId = props.gameId;
  try {
    const result = await api.getGameDownloadPolicy(gameId);
    if (props.gameId !== gameId) return;
    response.value = result;
    if (!editing.value) draft.value = editableOrder(result.game_policy?.order ?? result.global_policy?.order);
  } catch (error) {
    if (props.gameId === gameId) response.value = { success: false, error: error instanceof Error ? error.message : String(error) };
  }
};

watch(() => props.gameId, () => {
  response.value = null;
  actionError.value = "";
  editing.value = false;
  if (open.value) void load();
});
watch(open, (now) => {
  if (now && !response.value) void load();
});
useEventListener(window, "wlib-refresh-library", () => {
  if (open.value && !acting.value) void load();
});

const change = async (policy: { order?: DownloadSite[] | null; prefer_purchases?: boolean | null }, done: string) => {
  if (disabled.value) return;
  const gameId = props.gameId;
  acting.value = true;
  actionError.value = "";
  try {
    const result = await api.setGameDownloadPolicy(gameId, policy);
    if (!result.success) {
      if (props.gameId === gameId) actionError.value = result.error || t("game.download_sources.could_not_save_the_choice");
      return;
    }
    editing.value = false;
    await load();
    if (result.changed) {
      const previous = result.previous ?? null;
      notifyUndo(done, async () => {
        const restore = "order" in policy
          ? { order: previous?.order ?? null }
          : { prefer_purchases: previous?.prefer_purchases ?? null };
        const undone = await api.setGameDownloadPolicy(gameId, restore);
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

const chooseOrder = (value: string) => {
  if (value === "custom") {
    // Start from what applies now; Apply saves it.
    editing.value = true;
    draft.value = editableOrder(own.value.order ?? response.value?.global_policy?.order);
    return;
  }
  editing.value = false;
  if (value === "inherit") void change({ order: null }, t("game.download_sources.downloads_follow_the_library_order"));
  else if (value === "automatic") void change({ order: [] }, t("game.download_sources.this_games_downloads_use"));
};

const applyOrder = () => void change({ order: draft.value }, t("game.download_sources.download_order_for_this_game", { order_summary: orderSummary(draft.value) }));

const choosePurchase = (value: string) => {
  if (value === "inherit") void change({ prefer_purchases: null }, t("game.download_sources.purchases_follow_the_library_setting"));
  else void change({ prefer_purchases: value === "on" }, value === "on" ? t("game.download_sources.verified_purchases_come_first") : t("game.download_sources.purchases_are_not_preferred"));
};
</script>

<template>
  <section class="download-sources space-y-3" aria-labelledby="download-sources-heading" data-testid="download-sources">
    <h3 id="download-sources-heading" class="detail-group-heading">
      <button type="button" class="download-sources-toggle source-disclosure" :aria-expanded="open" aria-controls="download-sources-body"
        data-testid="download-sources-toggle" @click="open = !open">
        <span class="source-disclosure-text">
          <span class="source-disclosure-title">{{ t("game.download_sources.where_downloads_come") }}</span>
          <span class="source-disclosure-summary">{{ summaryText || t("game.download_sources.same_as_the_library_setting") }}</span>
        </span>
        <IconChevronDown class="source-disclosure-chevron" aria-hidden="true" />
      </button>
    </h3>
    <div v-if="open" id="download-sources-body" class="space-y-4">
      <p class="text-xs" style="color: var(--text-muted)">
        {{ t("game.download_sources.choose_which_site_this_games") }}
      </p>
      <p v-if="!response" class="text-xs" style="color: var(--text-muted)">{{ t("game.download_sources.loading") }}</p>
      <p v-else-if="!response.success" class="text-xs" role="alert" style="color: var(--danger-text)">
        {{ response.error || t("game.download_sources.could_not_load_the_download") }}
      </p>
      <template v-else>
        <div class="space-y-2">
          <label for="game-download-order" class="download-label" id="game-download-order-label">{{ t("game.download_sources.download_order") }}</label>
          <select id="game-download-order" class="settings-input w-full" :disabled="disabled" data-testid="game-download-order-select"
            aria-describedby="game-download-result" :value="orderChoice"
            @change="chooseOrder(($event.target as HTMLSelectElement).value)">
            <option value="inherit">{{ inheritOrderLabel(response.global_policy?.order) }}</option>
            <option value="automatic">{{ t("game.download_sources.automatic_for_this_game") }}</option>
            <option value="custom">{{ t("game.download_sources.custom_order_for_this_game") }}</option>
          </select>
          <div v-if="orderChoice === 'custom'" class="space-y-2">
            <SourceOrderEditor v-model:order="draft" :names="DOWNLOAD_POLICY_SITE_NAMES" :off="offSites" :disabled="disabled"
              labelledby="game-download-order-label" testid="game-download-order-list" />
            <div class="flex flex-wrap gap-2">
              <button type="button" class="ui-card-btn ui-card-btn--primary" data-testid="game-download-order-apply"
                :disabled="disabled || (!editing && !draftChanged)" @click="applyOrder">{{ t("common.button.apply") }}</button>
            </div>
          </div>
        </div>
        <div class="space-y-2">
          <label for="game-download-purchases" class="download-label">{{ t("game.download_sources.verified_purchases") }}</label>
          <select id="game-download-purchases" class="settings-input w-full" :disabled="disabled" data-testid="game-download-purchases-select"
            :value="purchaseChoice" @change="choosePurchase(($event.target as HTMLSelectElement).value)">
            <option value="inherit">{{ inheritPurchaseLabel(response.global_policy?.prefer_purchases) }}</option>
            <option value="on">{{ t("game.download_sources.prefer_verified_purchases") }}</option>
            <option value="off">{{ t("game.download_sources.do_not_prefer_purchases") }}</option>
          </select>
        </div>
        <p id="game-download-result" class="download-result" data-testid="game-download-result">{{ resultText }}</p>
        <p v-if="actionError" class="text-xs" role="alert" style="color: var(--danger-text)" data-testid="game-download-error">
          {{ actionError }}
        </p>
      </template>
    </div>
  </section>
</template>

<style scoped>
.download-label {
  display: block;
  color: var(--text-primary);
  font-size: 0.8125rem;
  font-weight: 600;
}
.download-result {
  color: var(--text-secondary);
  font-size: 0.75rem;
}
</style>
