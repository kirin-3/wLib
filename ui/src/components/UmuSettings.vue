<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { searchWords, t } from "../i18n";
import { useSettingsRowVisibility } from "../utils/settingsVisibility";
import { computed, onMounted, onUnmounted, ref } from 'vue';
import { IconAlertTriangle, IconCircleCheck, IconDownload, IconLoader2, IconRefresh } from '@tabler/icons-vue';
import { api, onWebviewReady } from '../services/api';
import type { UmuStatus, UmuJobStatus } from '../services/api';
import SettingsGroup from "./settings/SettingsGroup.vue";
import SettingsHelpLink from "./settings/SettingsHelpLink.vue";
import type { UmuReadiness } from "../utils/settingsReadiness";
import { loadingSummary, type GroupSummary } from "../utils/settingsSummary";
import { formatSize } from "../utils/torrentDownloads";

const props = defineProps<{
  /** true when the default runner is a Proton build (umu is then needed to launch); null while unknown. */
  required?: boolean | null;
}>();
const emit = defineEmits<{ status: [status: UmuReadiness] }>();

const settingsRowVisible = useSettingsRowVisibility();

const umu = ref<UmuStatus>({});
const download = ref<UmuJobStatus>({});
const runtime = ref<UmuJobStatus>({});
const error = ref('');
const loaded = ref(false);
let timer: ReturnType<typeof setTimeout> | undefined;
let disposed = false;
const refresh = async () => {
  if (timer) clearTimeout(timer);
  timer = undefined;
  try {
    const [u, d, r] = await Promise.all([api.getUmuStatus(), api.getUmuDownloadStatus(), api.getUmuRuntimeStatus()]);
    if (disposed) return;
    umu.value = u; download.value = d; runtime.value = r;
    loaded.value = true;
    error.value = '';
    emit('status', { installed: !!u.path, python3: u.python3 !== false, runtimeReady: !!r.ready, busy: !!(d.running || r.running) });
    if (d.running || r.running) timer = setTimeout(() => { void refresh(); }, 1000);
  } catch (e) { error.value = String(e); }
};
const start = async (action: () => Promise<{ success?: boolean; error?: string }>) => {
  error.value = '';
  try {
    const result = await action();
    if (!result.success) throw new Error(result.error || t("settings.umu.operation_could_not_start"));
    await refresh();
  } catch (e) { error.value = String(e); }
};
const percent = (job: UmuJobStatus) => job.total ? Math.min(100, Math.round((job.done || 0) / job.total * 100)) : null;
const bytes = (size: number | undefined) => formatSize(size || 0);
const prepareMessages: Record<string, string> = {
  disk: t("settings.umu.runtime_preparation_failed_not_enough"),
  network: t("settings.umu.runtime_preparation_failed_no_network"),
  python: t("settings.umu.runtime_preparation_failed_python"),
  other: t("settings.umu.runtime_preparation_failed"),
};
// The runtime job reports umu's raw output tail; keep it behind Details.
const runtimeMessage = computed(() => {
  if (!runtime.value.error) return '';
  return prepareMessages[runtime.value.error_class || ''] || prepareMessages.other;
});
// The runtime that umu needs follows the default runner: the page calls this after the runner is saved.
defineExpose({ refresh });
// umu is optional while the default runner is Wine; warn only when Proton needs it.
const summary = computed((): GroupSummary => {
  const loading = loadingSummary(loaded.value, !!error.value);
  if (loading) return loading;
  if (download.value.running || runtime.value.running) return { text: t("settings.umu.setting_up"), attention: false };
  if (error.value || download.value.error || runtime.value.error) return { text: t("settings.umu.setup_failed"), attention: true };
  if (umu.value.path && runtime.value.ready && umu.value.python3 !== false) return { text: t("settings.umu.ready"), attention: false };
  const text = umu.value.python3 === false ? t("settings.umu.needs_python")
    : umu.value.path ? t("settings.umu.runtime_not_prepared") : props.required ? t("settings.umu.setup_required") : t("settings.umu.optional_not_installed");
  return { text, attention: !!props.required };
});
const umuTone = computed(() => umu.value.path ? 'ok' : props.required && loaded.value ? 'warn' : '');
const umuText = computed(() => {
  if (umu.value.path) return [umu.value.source === 'system' ? t("settings.umu.from_system", { path: umu.value.path }) : t("settings.umu.from_wlib", { path: umu.value.path }), umu.value.version && `(${umu.value.version})`].filter(Boolean).join(' ');
  if (!loaded.value) return error.value ? t("settings.umu.could_not_check") : t("settings.umu.checking");
  return props.required ? t("settings.umu.not_installed_your_proton_runner") : t("settings.umu.optional_not_installed_only_needed");
});
onMounted(() => onWebviewReady(() => { void refresh(); }));
onUnmounted(() => { disposed = true; if (timer) clearTimeout(timer); });
</script>

<template>
  <SettingsGroup id="umu" :title="t('settings.umu.title')" :data-keywords="searchWords('', 'settings.umu.title')" :summary="summary.text" :attention="summary.attention">
    <template #description>{{ t("settings.umu.umu_launcher_runs_proton_outside") }}</template>
    <template #actions><SettingsHelpLink page="Launching-Games" anchor="proton-through-umu-launcher" /></template>

    <div data-settings-row="umu-static-0" data-settings-bound v-show="settingsRowVisible('umu-static-0')" class="settings-columns gap-3">
      <div class="flex items-start gap-3 min-w-0">
        <span class="ui-status-badge" :class="umuTone ? `ui-status-badge--${umuTone}` : ''" aria-hidden="true">
          <IconCircleCheck v-if="umu.path" class="w-4 h-4" /><IconAlertTriangle v-else-if="umuTone === 'warn'" class="w-4 h-4" /><IconDownload v-else class="w-4 h-4" />
        </span>
        <div class="min-w-0">
          <h5 class="text-sm font-medium" style="color:var(--text-primary)">{{ t("settings.umu.umu_launcher") }}</h5>
          <p class="text-xs mt-1 [overflow-wrap:anywhere]" style="color:var(--text-muted)">
            {{ umuText }}
          </p>
        </div>
      </div>
      <div class="flex items-start gap-3 min-w-0" role="status">
        <span class="ui-status-badge" :class="runtime.ready ? 'ui-status-badge--ok' : ''" aria-hidden="true">
          <IconLoader2 v-if="runtime.running" class="w-4 h-4 animate-spin" />
          <IconCircleCheck v-else-if="runtime.ready" class="w-4 h-4" />
          <IconDownload v-else class="w-4 h-4" />
        </span>
        <div class="min-w-0">
          <h5 class="text-sm font-medium" style="color:var(--text-primary)">Steam Linux Runtime<span v-if="runtime.runtime" class="font-normal" style="color:var(--text-muted)"> ({{ runtime.runtime }})</span></h5>
          <p class="text-xs mt-1" style="color:var(--text-muted)">{{ runtime.ready ? t("settings.umu.ready_valves_base_system") : t("settings.umu.not_prepared_valves_base_system") }}</p>
        </div>
      </div>
    </div>

    <p data-settings-row="umu-static-1" data-settings-bound v-show="settingsRowVisible('umu-static-1')" v-if="umu.python3 === false" class="ui-callout ui-callout--danger" role="alert">
      <IconAlertTriangle class="w-4 h-4 shrink-0" />{{ t("settings.umu.python_3_is_required") }}
    </p>
    <p data-settings-row="umu-static-3" data-settings-bound v-show="settingsRowVisible('umu-static-3')" class="text-xs" style="color:var(--text-muted)">{{ t("settings.umu.prepare_downloads_the_steam_linux") }}</p>

    <div data-settings-row="umu-static-4" data-settings-bound v-show="settingsRowVisible('umu-static-4')" v-if="download.running" class="ui-card-row" role="status">
      <p class="text-sm">{{ download.stage }} — {{ bytes(download.done) }}<span v-if="download.total"> / {{ bytes(download.total) }}</span></p>
      <div class="umu-bar mt-2"><div class="umu-bar-fill" :class="{ indeterminate: percent(download) === null }" :style="percent(download) !== null ? { width: percent(download) + '%' } : undefined"></div></div>
    </div>
    <div data-settings-row="umu-static-5" data-settings-bound v-show="settingsRowVisible('umu-static-5')" v-if="runtime.running" class="ui-card-row" role="status">
      <p class="text-sm">{{ t("settings.umu.downloaded_or_installed", { stage: runtime.stage, size: bytes(runtime.done) }) }}</p>
      <div class="umu-bar mt-2"><div class="umu-bar-fill indeterminate"></div></div>
    </div>
    <p data-settings-row="umu-static-6" data-settings-bound v-show="settingsRowVisible('umu-static-6')" v-if="error || download.error" class="ui-callout ui-callout--danger" role="alert">
      <IconAlertTriangle class="w-4 h-4 shrink-0" /><span class="break-words min-w-0">{{ error || download.error }}</span>
    </p>
    <div data-settings-row="umu-static-7" data-settings-bound v-show="settingsRowVisible('umu-static-7')" v-if="runtimeMessage" class="ui-callout ui-callout--danger" role="alert">
      <IconAlertTriangle class="w-4 h-4 shrink-0" />
      <div class="min-w-0 flex-1">
        <p>{{ runtimeMessage }}</p>
        <details class="text-xs mt-1">
          <summary class="cursor-pointer">{{ t("settings.umu.details") }}</summary>
          <pre class="umu-log">{{ runtime.error }}</pre>
        </details>
      </div>
    </div>

    <div data-settings-row="umu-static-8" data-settings-bound v-show="settingsRowVisible('umu-static-8')" class="settings-row-attached flex flex-wrap gap-2">
      <button v-if="umu.source !== 'system'" class="ui-card-btn" :class="{ 'ui-card-btn--primary': required && !umu.path }" data-readiness-target :disabled="download.running || runtime.running" @click="start(() => api.downloadUmu())">
        <IconLoader2 v-if="download.running" class="w-3.5 h-3.5 animate-spin" /><IconDownload v-else class="w-3.5 h-3.5" />{{ download.running ? t("settings.umu.downloading") : t("settings.umu.download_umu") }}
      </button>
      <button class="ui-card-btn" :class="{ 'ui-card-btn--primary': required && !!umu.path && !runtime.ready }" :data-readiness-target="umu.path ? '' : undefined" :disabled="!umu.path || runtime.running || download.running" @click="start(() => api.prepareUmuRuntime())">{{ runtime.ready ? t("settings.umu.update_runtime") : t("settings.umu.prepare_runtime") }}</button>
      <button v-if="runtime.running" class="ui-card-btn" :aria-label="t('settings.umu.cancel_prepare_runtime')" @click="start(() => api.cancelUmuRuntimePrepare())">{{ t("common.button.cancel") }}</button>
      <button class="ui-card-btn" :aria-label="t('settings.umu.check_again_umu_launcher')" @click="refresh"><IconRefresh class="w-3.5 h-3.5" />{{ t("settings.umu.check_again") }}</button>
    </div>
  </SettingsGroup>
</template>

<style scoped>
.umu-log { max-height: 12rem; overflow: auto; white-space: pre-wrap; word-break: break-word; margin-top: .25rem; padding: .5rem; border-radius: var(--radius-md); border: 1px solid var(--border); background: var(--bg-inset); color: var(--text-secondary); }
.umu-bar { position: relative; height: .35rem; border-radius: var(--radius-full); background: var(--bg-overlay); overflow: hidden; }
.umu-bar-fill { height: 100%; border-radius: inherit; background: var(--brand); transition: width var(--motion-base) ease; }
.umu-bar-fill.indeterminate { width: 35%; animation: umu-slide 1.2s ease-in-out infinite; }
@keyframes umu-slide { from { transform: translateX(-100%); } to { transform: translateX(290%); } }
@media (prefers-reduced-motion: reduce) { .umu-bar-fill.indeterminate { animation: none; width: 100%; opacity: .5; } }
</style>
