<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Game details → Info → "Where downloads come from": this game's download
     order and purchase preference (configure-game-download-sources). Each
     choice follows the library setting or the game's own; a change saves at
     once (the custom order on Apply) and can be undone. Queued downloads keep
     their site and build. -->
<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { api, type DownloadSite, type GameDownloadPolicyResponse } from "../services/api";
import { useEventListener } from "../composables/useEventListener";
import {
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
import DownloadOrderEditor from "./DownloadOrderEditor.vue";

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
  const from = effective.order_from === "game" ? "this game" : effective.order_from === "global" ? "the library" : "automatic";
  const order = effective.order.length ? orderSummary(effective.order) : "the site with the tracked version first";
  const purchases = effective.prefer_purchases ? " Verified DLsite purchases come first." : "";
  return `Now: ${order} (${from}).${purchases}`;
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
      if (props.gameId === gameId) actionError.value = result.error || "Could not save the choice.";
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
        if (!undone.success) throw new Error(undone.error || "Could not undo the change");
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
  if (value === "inherit") void change({ order: null }, "Downloads follow the library order.");
  else if (value === "automatic") void change({ order: [] }, "This game's downloads use the automatic order.");
};

const applyOrder = () => void change({ order: draft.value }, `Download order for this game: ${orderSummary(draft.value)}.`);

const choosePurchase = (value: string) => {
  if (value === "inherit") void change({ prefer_purchases: null }, "Purchases follow the library setting.");
  else void change({ prefer_purchases: value === "on" }, value === "on" ? "Verified purchases come first for this game." : "Purchases are not preferred for this game.");
};
</script>

<template>
  <section class="download-sources space-y-3" aria-labelledby="download-sources-heading" data-testid="download-sources">
    <h3 id="download-sources-heading" class="detail-group-heading">
      <button type="button" class="download-sources-toggle" :aria-expanded="open" aria-controls="download-sources-body"
        data-testid="download-sources-toggle" @click="open = !open">
        Where downloads come from
        <span v-if="!open && summaryText" class="download-sources-summary">{{ summaryText }}</span>
      </button>
    </h3>
    <div v-if="open" id="download-sources-body" class="space-y-4">
      <p class="text-xs" style="color: var(--text-muted)">
        Choose which site this game's downloads use first. wLib still checks the version: a build that is not the tracked
        version waits for your choice. Queued downloads keep their site.
      </p>
      <p v-if="!response" class="text-xs" style="color: var(--text-muted)">Loading…</p>
      <p v-else-if="!response.success" class="text-xs" role="alert" style="color: var(--danger-text)">
        {{ response.error || "Could not load the download sources." }}
      </p>
      <template v-else>
        <div class="space-y-2">
          <label for="game-download-order" class="download-label" id="game-download-order-label">Download order</label>
          <select id="game-download-order" class="modal-input w-full" :disabled="disabled" data-testid="game-download-order-select"
            aria-describedby="game-download-result" :value="orderChoice"
            @change="chooseOrder(($event.target as HTMLSelectElement).value)">
            <option value="inherit">{{ inheritOrderLabel(response.global_policy?.order) }}</option>
            <option value="automatic">Automatic for this game</option>
            <option value="custom">Custom order for this game</option>
          </select>
          <div v-if="orderChoice === 'custom'" class="space-y-2">
            <DownloadOrderEditor v-model:order="draft" :off="offSites" :disabled="disabled"
              labelledby="game-download-order-label" testid="game-download-order-list" />
            <div class="flex flex-wrap gap-2">
              <button type="button" class="ui-card-btn ui-card-btn--primary" data-testid="game-download-order-apply"
                :disabled="disabled || (!editing && !draftChanged)" @click="applyOrder">Apply</button>
            </div>
          </div>
        </div>
        <div class="space-y-2">
          <label for="game-download-purchases" class="download-label">Verified purchases</label>
          <select id="game-download-purchases" class="modal-input w-full" :disabled="disabled" data-testid="game-download-purchases-select"
            :value="purchaseChoice" @change="choosePurchase(($event.target as HTMLSelectElement).value)">
            <option value="inherit">{{ inheritPurchaseLabel(response.global_policy?.prefer_purchases) }}</option>
            <option value="on">Prefer verified purchases</option>
            <option value="off">Do not prefer purchases</option>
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
.download-sources-toggle {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 0.5rem;
  min-height: var(--detail-target, 2.25rem);
  color: inherit;
  font: inherit;
  text-align: start;
}
.download-sources-summary {
  color: var(--text-muted);
  font-size: 0.75rem;
  font-weight: 400;
  text-transform: none;
  letter-spacing: normal;
}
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
