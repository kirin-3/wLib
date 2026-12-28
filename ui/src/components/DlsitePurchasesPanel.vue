<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { IconFileImport, IconInfoCircle, IconLoader2, IconShoppingBag, IconX } from "@tabler/icons-vue";
import { t } from "../i18n";
import {
  api,
  type DlsitePurchaseItem,
  type DlsitePurchasePreview,
  type DlsitePurchaseReadStatus,
  type DownloadAccounts,
} from "../services/api";
import {
  defaultSelection,
  importResultText,
  otherWorksText,
  readProgressText,
  selectableWorknos,
  selectionSummary,
  toggleWorkno,
} from "../utils/dlsitePurchases";
import { notify } from "../utils/toast";

const router = useRouter();
const account = ref<DownloadAccounts["dlsite"] | null>(null);
const readId = ref("");
const phase = ref<"idle" | "starting" | "reading" | "preview" | "importing">("idle");
const progress = ref<DlsitePurchaseReadStatus["progress"]>({});
const preview = ref<DlsitePurchasePreview | null>(null);
const selected = ref<string[]>([]);
const error = ref("");
const result = ref("");
const cancelling = ref(false);
let pollTimer: ReturnType<typeof setTimeout> | null = null;

const selectable = computed(() => (preview.value ? selectableWorknos(preview.value) : new Set<string>()));
const groups = computed(() => {
  const value = preview.value;
  if (!value) return [];
  return [
    { key: "new", title: t("add.dlsite.new_to_your_library"), items: value.groups.new, note: t("add.dlsite.added_as_owned") },
    { key: "link", title: t("add.dlsite.in_your_library_link"), items: value.groups.link, note: t("add.dlsite.found_through_the_game_catalog") },
    { key: "linked", title: t("add.dlsite.already_linked"), items: value.groups.linked, note: "" },
    { key: "ambiguous", title: t("add.dlsite.matches_more_than_one_game"), items: value.groups.ambiguous, note: t("add.dlsite.link_it_by_hand") },
  ].filter((group) => group.items.length > 0);
});
const canImport = computed(() => phase.value === "preview" && selected.value.length > 0);

const loadAccount = async () => {
  try {
    account.value = (await api.getDownloadAccounts()).dlsite ?? null;
  } catch {
    account.value = null;
  }
};

const stopPolling = () => {
  if (pollTimer !== null) clearTimeout(pollTimer);
  pollTimer = null;
};

const poll = async () => {
  pollTimer = null;
  let status: DlsitePurchaseReadStatus;
  try {
    status = await api.getDlsitePurchaseReadStatus();
  } catch {
    pollTimer = setTimeout(() => void poll(), 1000);
    return;
  }
  if (status.read_id !== readId.value) return;
  progress.value = status.progress || {};
  if (status.state === "running") {
    pollTimer = setTimeout(() => void poll(), 500);
    return;
  }
  cancelling.value = false;
  if (status.state === "done" && status.preview) {
    preview.value = status.preview;
    selected.value = defaultSelection(status.preview);
    phase.value = "preview";
    void loadAccount();
    return;
  }
  phase.value = "idle";
  if (status.state !== "cancelled") error.value = status.error || t("add.dlsite.dlsite_read_failed");
  void loadAccount();
};

const read = async () => {
  error.value = "";
  result.value = "";
  preview.value = null;
  phase.value = "starting";
  const started = await api.startDlsitePurchaseRead().catch(() => ({ success: false, error: t("add.dlsite.dlsite_read_could_not_start"), read_id: "" }));
  if (!started.success || !started.read_id) {
    phase.value = "idle";
    error.value = started.error || t("add.dlsite.dlsite_read_could_not_start");
    void loadAccount();
    return;
  }
  readId.value = started.read_id;
  phase.value = "reading";
  void poll();
};

const cancel = async () => {
  cancelling.value = true;
  await api.cancelDlsitePurchaseRead().catch(() => undefined);
};

const toggle = (entry: DlsitePurchaseItem, event: Event) => {
  selected.value = toggleWorkno(selected.value, entry.workno, (event.target as HTMLInputElement).checked);
};

const runImport = async () => {
  if (!canImport.value) return;
  phase.value = "importing";
  error.value = "";
  const response = await api.importDlsitePurchases(readId.value, selected.value)
    .catch(() => ({ success: false, error: t("add.dlsite.import_failed_the_library") }));
  if (!response.success) {
    phase.value = "preview";
    error.value = response.error || t("add.dlsite.import_failed_the_library");
    return;
  }
  const added = "added" in response ? response.added ?? 0 : 0;
  const linked = "linked" in response ? response.linked ?? 0 : 0;
  result.value = importResultText(added, linked);
  notify(t("add.dlsite.dlsite", { result: result.value }), "success", "", added ? { label: t("add.dlsite.show_in_library"), run: () => void router.push("/") } : undefined);
  // The backend keeps the read: show what is left to import.
  const status = await api.getDlsitePurchaseReadStatus().catch(() => null);
  if (status?.preview) {
    preview.value = status.preview;
    selected.value = defaultSelection(status.preview);
  }
  phase.value = "preview";
};

onMounted(async () => {
  await loadAccount();
  // A read that runs or finished while the tab was closed shows again.
  const status = await api.getDlsitePurchaseReadStatus().catch(() => null);
  if (!status?.read_id) return;
  readId.value = status.read_id;
  if (status.state === "running") {
    phase.value = "reading";
    void poll();
  } else if (status.state === "done" && status.preview) {
    preview.value = status.preview;
    selected.value = defaultSelection(status.preview);
    phase.value = "preview";
  }
});
onBeforeUnmount(stopPolling);
</script>

<template>
  <section class="dlsite-panel" data-testid="dlsite-purchases-panel">
    <div class="dlsite-note">
      <IconInfoCircle aria-hidden="true" />
      <span>
        {{ t("add.dlsite.wlib_reads_the_games_bought") }}
      </span>
    </div>

    <p v-if="account && !account.connected" class="dlsite-signin" data-testid="dlsite-signin-hint">
      {{ account.expired ? t("add.dlsite.your_dlsite_sign_in_expired") : t("add.dlsite.no_dlsite_account_is_connected") }}
      <router-link to="/settings#file-hosts-dlsite">{{ account.expired ? t("add.dlsite.sign_in_again_in_settings") : t("add.dlsite.sign_in_to_dlsite") }}</router-link>.
    </p>

    <div v-else-if="account" class="dlsite-actions">
      <button type="button" class="ui-card-btn" :disabled="phase === 'starting' || phase === 'reading' || phase === 'importing'" @click="read">
        <IconLoader2 v-if="phase === 'starting' || phase === 'reading'" class="dlsite-spinner" aria-hidden="true" />
        <IconShoppingBag v-else aria-hidden="true" />
        {{ t("add.dlsite.read_my_purchases") }}
      </button>
      <button v-if="phase === 'reading'" type="button" class="ui-card-btn" :disabled="cancelling" @click="cancel">
        <IconX aria-hidden="true" />{{ cancelling ? t("add.dlsite.cancelling") : t("common.button.cancel") }}
      </button>
    </div>

    <p v-if="phase === 'reading'" class="dlsite-status" role="status" aria-live="polite">
      <IconLoader2 class="dlsite-spinner" aria-hidden="true" />{{ readProgressText(progress) }}
    </p>

    <div v-if="preview && (phase === 'preview' || phase === 'importing')" class="dlsite-preview" data-testid="dlsite-preview">
      <p v-if="!preview.total" class="dlsite-muted">{{ t("add.dlsite.no_purchased_games_were_found") }}</p>
      <section v-for="group in groups" :key="group.key" class="dlsite-group" :data-dlsite-group="group.key">
        <h4 class="dlsite-group-title">{{ group.title }} <span class="dlsite-count">{{ group.items.length }}</span></h4>
        <p v-if="group.note" class="dlsite-muted">{{ group.note }}</p>
        <ul class="dlsite-list">
          <li v-for="entry in group.items" :key="entry.workno" class="dlsite-row">
            <label class="dlsite-row-label">
              <input
                type="checkbox"
                :checked="selected.includes(entry.workno)"
                :disabled="!selectable.has(entry.workno) || phase === 'importing'"
                :aria-label="t('add.dlsite.import', { workno: entry.title || entry.workno })"
                @change="toggle(entry, $event)"
              />
              <span class="dlsite-row-text">
                <span class="dlsite-row-title">{{ entry.title || entry.workno }}</span>
                <span class="dlsite-muted">
                  {{ entry.workno }}<template v-if="entry.developer"> · {{ entry.developer }}</template><template v-if="entry.game_title"> · {{ entry.game_title }}</template>
                </span>
              </span>
            </label>
          </li>
        </ul>
      </section>
      <p v-if="otherWorksText(preview.other_works)" class="dlsite-muted">{{ otherWorksText(preview.other_works) }}</p>
    </div>

    <footer class="dlsite-footer">
      <p v-if="error" class="dlsite-error" role="alert">{{ error }}</p>
      <p v-else-if="result" class="dlsite-success" role="status">{{ result }}</p>
      <p v-else-if="preview && phase === 'preview'" class="dlsite-muted">{{ selectionSummary(preview, selected) }}</p>
      <button
        v-if="preview && (phase === 'preview' || phase === 'importing')"
        type="button"
        class="ui-card-btn ui-card-btn--primary"
        :disabled="!canImport"
        @click="runImport"
      >
        <IconLoader2 v-if="phase === 'importing'" class="dlsite-spinner" aria-hidden="true" />
        <IconFileImport v-else aria-hidden="true" />
        {{ phase === "importing" ? t("add.dlsite.importing") : t("common.button.import") }}
      </button>
    </footer>
  </section>
</template>

<style scoped>
.dlsite-panel { display: flex; flex-direction: column; gap: 1rem; padding: 1.25rem; }
.dlsite-note {
  display: flex; gap: 0.6rem; align-items: flex-start;
  padding: 0.75rem 0.9rem; border-radius: var(--radius-chip);
  background: var(--bg-inset); border: 1px solid var(--border);
  font-size: 0.875rem; line-height: 1.5; color: var(--text-secondary);
}
.dlsite-note svg { width: 1rem; height: 1rem; flex-shrink: 0; margin-top: 0.15rem; color: var(--brand-text); }
.dlsite-signin, .dlsite-status { font-size: 0.875rem; color: var(--text-secondary); display: flex; align-items: center; gap: 0.4rem; flex-wrap: wrap; }
.dlsite-signin a { color: var(--brand-text); text-decoration: underline; }
.dlsite-actions { display: flex; flex-wrap: wrap; gap: 0.5rem; }
.dlsite-actions svg, .dlsite-footer svg { width: 1rem; height: 1rem; }
.dlsite-spinner { width: 1rem; height: 1rem; animation: spin 1s linear infinite; }
.dlsite-preview { display: flex; flex-direction: column; gap: 1rem; }
.dlsite-group { display: flex; flex-direction: column; gap: 0.35rem; }
.dlsite-group-title { font-size: 0.875rem; font-weight: 600; color: var(--text-primary); display: flex; gap: 0.4rem; align-items: center; }
.dlsite-count { font-size: 0.75rem; color: var(--text-muted); font-weight: 500; }
.dlsite-list { list-style: none; margin: 0; padding: 0; border: 1px solid var(--border); border-radius: var(--radius-lg); max-height: 18rem; overflow-y: auto; }
.dlsite-row + .dlsite-row { border-top: 1px solid var(--border); }
.dlsite-row-label { display: flex; gap: 0.6rem; align-items: flex-start; padding: 0.5rem 0.75rem; cursor: pointer; }
.dlsite-row-label input:disabled { cursor: not-allowed; }
.dlsite-row-text { display: flex; flex-direction: column; min-width: 0; }
.dlsite-row-title { font-size: 0.875rem; color: var(--text-primary); overflow-wrap: anywhere; }
.dlsite-muted { font-size: 0.8125rem; color: var(--text-muted); }
.dlsite-footer { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 0.75rem; border-top: 1px solid var(--border); padding-top: 0.9rem; }
.dlsite-error { color: var(--danger-text, var(--text-primary)); font-size: 0.875rem; }
.dlsite-success { color: var(--success-text, var(--text-primary)); font-size: 0.875rem; }
@keyframes spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .dlsite-spinner { animation: none; } }
</style>
