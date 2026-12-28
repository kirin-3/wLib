<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { usePageResume } from "../composables/usePageResume";
import { formatDateTime, formatNumber, t, tCountPlain } from "../i18n";
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useTemplateRef } from "vue";
import { IconAlertTriangle, IconAppWindow, IconArrowLeft, IconClipboardText, IconCopy, IconCpu, IconDatabase, IconFolderOpen, IconLoader2, IconPuzzle, IconRefresh, IconStethoscope, IconTools, IconWorld } from "@tabler/icons-vue";
import { api, onWebviewReady, type DiagnosticsBasic, type DiagnosticsSourceStatus, type DiagnosticsTools } from "../services/api";
import { copyText } from "../utils/copyText";
import { renderingRows } from "../utils/renderingMode";
import { formatHealthTime, sourceStateText } from "../utils/sourceHealth";
import { notify, notifyError } from "../utils/toast";

const basic = ref<DiagnosticsBasic | null>(null);
const tools = ref<DiagnosticsTools | null>(null);
const basicLoading = ref(true);
const toolsLoading = ref(true);
const basicError = ref("");
const toolsError = ref("");
const copying = ref(false);
const opening = ref(false);
const manualReport = ref("");
const reportBox = useTemplateRef<HTMLTextAreaElement>("reportBox");
let request = 0;
const busy = computed(() => basicLoading.value || toolsLoading.value);
const unavailable = (value: unknown): string => value == null || value === "" ? t("diagnostics.page.not_available")
  : typeof value === "object" ? JSON.stringify(value) : String(value);
const rendererRows = computed(() => {
  const rows: [string, string][] = [
    ...renderingRows(basic.value?.rendering),
    ["Qt", unavailable(basic.value?.qt)],
    ["WebEngine", unavailable(basic.value?.webengine)],
  ];
  for (const stage of ["startup", "runtime"]) {
    const values = basic.value?.renderer_stages[stage];
    if (!values || !Object.keys(values).length) rows.push([(stage === "startup" ? t("diagnostics.page.startup_probe") : t("diagnostics.page.runtime_probe")), t("diagnostics.page.not_available")]);
    else for (const [key, value] of Object.entries(values)) rows.push([`${stage} / ${key}`, unavailable(value)]);
  }
  return rows;
});
const toolRows = computed(() => {
  const value = (name: "7zz" | "7z" | "7za" | "bsdtar" | "unrar" | "wine") => toolsLoading.value ? t("diagnostics.page.checking")
    : toolsError.value ? t("diagnostics.page.not_available") : tools.value?.[name] || t("diagnostics.page.not_found");
  const rows: [string, string][] = [["7-Zip (7zz)", value("7zz")], ["7-Zip (7z)", value("7z")], ["7-Zip (7za)", value("7za")], ["bsdtar", value("bsdtar")], ["unrar", value("unrar")]];
  if (basic.value?.platform.startsWith("linux") || tools.value?.runners !== undefined) {
    rows.push(["Wine", value("wine")]);
    if (toolsLoading.value) rows.push([t("diagnostics.page.wine_proton_runners"), t("diagnostics.page.checking")]);
    else if (!tools.value?.runners?.length) rows.push([t("diagnostics.page.wine_proton_runners"), toolsError.value ? t("diagnostics.page.not_available") : t("diagnostics.page.not_found")]);
    else for (const runner of tools.value.runners) rows.push([runner.name, runner.path]);
  }
  return rows;
});

const seconds = (value: number | null | undefined): string => value == null ? t("diagnostics.page.never") : t("diagnostics.page.seconds", { number: formatNumber(value) });
const sourceAccessLabel = (access: DiagnosticsSourceStatus["access"]): string =>
  access === "off" ? t("diagnostics.page.off") : access === "local_only" ? t("diagnostics.page.local_only") : t("diagnostics.page.on");
const formatDiagTimestamp = (iso: string): string => {
  if (!iso) return "—";
  const parsed = new Date(iso);
  return Number.isFinite(parsed.getTime()) ? formatDateTime(parsed) : iso;
};
const sourceStatusSummary = (row: DiagnosticsSourceStatus): string => {
  if (row.catalog_only) return t("diagnostics.page.read_only_from_the_catalog");
  if (!row.update_checked) return t("diagnostics.page.not_read_by_update_checks");
  if (row.state) {
    const base = sourceStateText(row.site, row.state, row.retry_at);
    const parts = [base];
    if (row.affected_games > 0) {
      parts.push(tCountPlain("common.count.games", row.affected_games));
    }
    if (row.failed_at) {
      parts.push(t("diagnostics.page.at", { time: formatHealthTime(row.failed_at) || row.failed_at }));
    }
    if (row.retry_at) {
      parts.push(t("diagnostics.page.retry", { time: formatHealthTime(row.retry_at) || row.retry_at }));
    }
    return parts.join(" · ");
  }
  if (row.checked || row.last_success_at) return "OK";
  return t("diagnostics.page.never_checked");
};
const bridgeRows = computed(() => {
  if (toolsLoading.value) return [[t("diagnostics.page.browser_extension"), t("diagnostics.page.checking")]] as [string, string][];
  const bridge = tools.value?.extension.bridge;
  if (toolsError.value || !bridge) return [[t("diagnostics.page.browser_extension"), t("diagnostics.page.not_available")]] as [string, string][];
  const rows: [string, string][] = [[
    t("diagnostics.page.browser_extension"),
    bridge.connected ? (bridge.extension_version ? t("diagnostics.page.connected_v", { extension_version: bridge.extension_version, seconds: seconds(bridge.connected_seconds) }) : t("diagnostics.page.connected", { seconds: seconds(bridge.connected_seconds) })) : t("diagnostics.page.not_connected"),
  ]];
  if (bridge.connected) rows.push([t("diagnostics.page.can_fetch_f95zone"), bridge.can_fetch ? t("diagnostics.page.yes") : t("diagnostics.page.no_f95zone_to_permission_missing")]);
  rows.push([t("diagnostics.page.disconnects_since_start"), formatNumber(bridge.disconnects)]);
  if (bridge.disconnects) rows.push([t("diagnostics.page.last_connection_lasted"), seconds(bridge.last_connection_seconds)]);
  const fetch = bridge.last_fetch;
  rows.push([t("diagnostics.page.last_f95zone_fetch"), !fetch ? t("diagnostics.page.none_yet")
    : fetch.error ? t("diagnostics.page.failed_ago", { seconds: seconds(fetch.seconds_ago), reason: fetch.error })
    : fetch.signed_in === true ? t("diagnostics.page.fetch_logged_in", { seconds: seconds(fetch.seconds_ago) })
    : fetch.signed_in === false ? t("diagnostics.page.fetch_not_logged_in", { seconds: seconds(fetch.seconds_ago) })
    : t("diagnostics.page.fetch_status", { status: fetch.status ?? "?", seconds: seconds(fetch.seconds_ago) })]);
  return rows;
});

async function refresh() {
  const id = ++request;
  basicLoading.value = toolsLoading.value = true;
  basicError.value = toolsError.value = "";
  manualReport.value = "";
  await Promise.allSettled([
    (async () => {
      try {
        const result = await api.getDiagnostics();
        if (!result.success || !result.basic) throw new Error(result.error || t("diagnostics.page.could_not_load_app_details"));
        if (id === request) basic.value = result.basic;
      } catch (error) { if (id === request) { basic.value = null; basicError.value = unavailable(error instanceof Error ? error.message : error); } }
      finally { if (id === request) basicLoading.value = false; }
    })(),
    (async () => {
      try {
        const result = await api.getDiagnosticsTools();
        if (!result.success || !result.tools) throw new Error(result.error || t("diagnostics.page.could_not_check_tools"));
        if (id === request) tools.value = result.tools;
      } catch (error) { if (id === request) { tools.value = null; toolsError.value = unavailable(error instanceof Error ? error.message : error); } }
      finally { if (id === request) toolsLoading.value = false; }
    })(),
  ]);
}
async function copyReport() {
  copying.value = true;
  try {
    const result = await api.getDiagnosticsReport();
    if (!result.success || !result.report) throw new Error(result.error || t("diagnostics.page.could_not_build_report"));
    if (await copyText(result.report)) {
      manualReport.value = "";
      notify(t("diagnostics.page.diagnostics_report_copied"), "success");
    } else {
      manualReport.value = result.report;
      await nextTick();
      reportBox.value?.focus();
      reportBox.value?.select();
    }
  } catch (error) { notifyError(error instanceof Error ? error.message : String(error), t("diagnostics.page.could_not_copy_report")); }
  finally { copying.value = false; }
}
async function openLogs() {
  opening.value = true;
  try {
    const result = await api.openLogFolder();
    if (!result.success) throw new Error(result.error || t("diagnostics.page.could_not_open_log_folder"));
  } catch (error) { notifyError(error instanceof Error ? error.message : String(error), t("diagnostics.page.could_not_open_log_folder")); }
  finally { opening.value = false; }
}
onMounted(() => onWebviewReady(() => { void refresh(); }));
onBeforeUnmount(() => { request++; });

// A page in the tray may be unloaded (utils/pageResume.ts).
usePageResume("diagnostics", () => (manualReport.value ? "a report waits to be copied" : ""));
</script>

<template>
  <div class="diagnostics-page ui-page-column allow-text-selection">
    <header class="mb-8">
      <h2 class="ui-page-heading text-3xl font-bold mb-2 tracking-tight" style="color: var(--text-primary)">
        <IconStethoscope class="ui-page-heading-icon" />
        <span>{{ t("diagnostics.page.diagnostics") }}</span>
      </h2>
      <p class="text-sm" style="color: var(--text-secondary)">
        {{ t("diagnostics.page.app_details_for_a_bug") }}
      </p>
      <!-- Under the heading, so the heading starts where it does on every page. -->
      <RouterLink to="/settings" class="back-link"><IconArrowLeft class="w-4 h-4" />{{ t("diagnostics.page.back_to_settings") }}</RouterLink>
      <div class="diagnostics-actions">
        <button type="button" class="diag-btn primary-action" :disabled="copying || busy || !!basicError" @click="copyReport">
          <IconLoader2 v-if="copying" class="w-4 h-4 animate-spin" /><IconCopy v-else class="w-4 h-4" />{{ copying ? t("diagnostics.page.copying") : t("diagnostics.page.copy_report") }}
        </button>
        <button type="button" class="diag-btn" :disabled="opening" @click="openLogs"><IconFolderOpen class="w-4 h-4" />{{ opening ? t("diagnostics.page.opening") : t("diagnostics.page.open_log_folder") }}</button>
        <button type="button" class="diag-btn" :disabled="busy" @click="refresh"><IconRefresh class="w-4 h-4" :class="{ 'animate-spin': busy }" />{{ busy ? t("diagnostics.page.refreshing") : t("common.button.refresh") }}</button>
      </div>
    </header>
    <p v-if="basicLoading" role="status" class="flex items-center gap-2 text-sm" style="color: var(--text-muted)"><IconLoader2 class="w-4 h-4 animate-spin" />{{ t("diagnostics.page.loading_app_details") }}</p>
    <p v-if="basicError" role="alert" class="ui-callout ui-callout--danger"><IconAlertTriangle class="w-4 h-4 shrink-0" />{{ t("diagnostics.page.use_refresh_to_try_again", { error: basicError }) }}</p>
    <div class="space-y-6">
      <template v-if="basic">
        <section class="diag-card rounded-xl p-6" aria-labelledby="diagnostics-app">
          <h3 id="diagnostics-app" class="ui-section-heading text-lg font-semibold"><IconAppWindow class="ui-section-icon" />{{ t("diagnostics.page.app") }}</h3>
          <dl>
            <div><dt>{{ t("diagnostics.page.wlib_version") }}</dt><dd>{{ unavailable(basic.app_version) }}</dd></div>
            <div><dt>{{ t("diagnostics.page.extension_version") }}</dt><dd>{{ unavailable(basic.extension_version) }}</dd></div>
            <div><dt>{{ t("diagnostics.page.packaging") }}</dt><dd>{{ unavailable(basic.packaging) }}</dd></div>
            <div><dt>{{ t("diagnostics.page.operating_system") }}</dt><dd>{{ unavailable(basic.os) }}</dd></div>
            <div><dt>{{ t("diagnostics.page.python") }}</dt><dd>{{ unavailable(basic.python) }}</dd></div>
          </dl>
        </section>
        <section class="diag-card rounded-xl p-6" aria-labelledby="diagnostics-renderer">
          <h3 id="diagnostics-renderer" class="ui-section-heading text-lg font-semibold"><IconCpu class="ui-section-icon" />{{ t("diagnostics.page.renderer") }}</h3>
          <dl><div v-for="[label, value] in rendererRows" :key="label"><dt>{{ label }}</dt><dd>{{ value }}</dd></div></dl>
        </section>
        <section class="diag-card rounded-xl p-6" aria-labelledby="diagnostics-storage">
          <h3 id="diagnostics-storage" class="ui-section-heading text-lg font-semibold"><IconDatabase class="ui-section-icon" />{{ t("diagnostics.page.storage_and_library") }}</h3>
          <dl>
            <div><dt>{{ t("diagnostics.page.data_folder") }}</dt><dd class="mono">{{ basic.data_path }}</dd></div>
            <div><dt>{{ t("diagnostics.page.database_file") }}</dt><dd class="mono">{{ basic.database_path }}</dd></div>
            <div><dt>{{ t("diagnostics.page.database_size_including_wal") }}</dt><dd>{{ t("diagnostics.page.bytes", { database_bytes: formatNumber(basic.database_bytes) }) }}</dd></div>
            <div><dt>{{ t("diagnostics.page.log_folder") }}</dt><dd class="mono">{{ basic.log_path }}</dd></div>
            <div><dt>{{ t("diagnostics.page.games_label") }}</dt><dd>{{ basic.game_count }}</dd></div>
          </dl>
        </section>
        <section v-if="basic.source_status?.length" class="diag-card rounded-xl p-6" aria-labelledby="diagnostics-sources" data-testid="diagnostics-sources">
          <h3 id="diagnostics-sources" class="ui-section-heading text-lg font-semibold"><IconWorld class="ui-section-icon" />{{ t("diagnostics.page.sources") }}</h3>
          <div class="source-table-wrap mt-4">
            <table class="source-table">
              <thead>
                <tr>
                  <th scope="col">{{ t("diagnostics.page.source") }}</th>
                  <th scope="col">{{ t("diagnostics.page.access") }}</th>
                  <th scope="col">{{ t("diagnostics.page.last_check") }}</th>
                  <th scope="col">{{ t("diagnostics.page.last_success") }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in basic.source_status" :key="row.site" :data-testid="`diagnostics-source-${row.site}`">
                  <td class="font-medium">{{ row.display_name }}</td>
                  <td>{{ sourceAccessLabel(row.access) }}</td>
                  <td :style="row.state ? { color: 'var(--danger-text)' } : undefined">{{ sourceStatusSummary(row) }}</td>
                  <td class="tabular-nums">{{ row.catalog_only || !row.update_checked ? "—" : (row.last_success_at ? formatDiagTimestamp(row.last_success_at) : t("diagnostics.page.never")) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </template>
      <section class="diag-card rounded-xl p-6" aria-labelledby="diagnostics-extension">
        <h3 id="diagnostics-extension" class="ui-section-heading text-lg font-semibold"><IconPuzzle class="ui-section-icon" />{{ t("diagnostics.page.extension") }}</h3>
        <dl><div><dt>{{ t("diagnostics.page.local_server_127") }}</dt><dd>{{ toolsLoading ? t("diagnostics.page.checking") : toolsError ? t("diagnostics.page.not_available") : tools?.extension.reachable ? t("diagnostics.page.reachable") : t("diagnostics.page.not_reachable") }}</dd></div>
          <div v-if="tools?.extension.error"><dt>{{ t("diagnostics.page.server_response") }}</dt><dd>{{ tools.extension.error }}</dd></div>
          <div v-for="[label, value] in bridgeRows" :key="label"><dt>{{ label }}</dt><dd>{{ value }}</dd></div>
        </dl>
      </section>
      <section class="diag-card rounded-xl p-6" aria-labelledby="diagnostics-tools" :aria-busy="toolsLoading">
        <h3 id="diagnostics-tools" class="ui-section-heading text-lg font-semibold"><IconTools class="ui-section-icon" />{{ t("diagnostics.page.tools") }}</h3>
        <p v-if="toolsError" role="alert" class="ui-callout ui-callout--danger mb-3"><IconAlertTriangle class="w-4 h-4 shrink-0" />{{ t("diagnostics.page.use_refresh_to_try_again", { error: toolsError }) }}</p>
        <dl><div v-for="[label, value] in toolRows" :key="label"><dt>{{ label }}</dt><dd>{{ value }}</dd></div></dl>
      </section>
      <section v-if="manualReport" class="diag-card rounded-xl p-6" aria-labelledby="diagnostics-manual">
        <h3 id="diagnostics-manual" class="ui-section-heading text-lg font-semibold"><IconClipboardText class="ui-section-icon" />{{ t("diagnostics.page.copy_report_manually") }}</h3>
        <p class="text-sm mt-2" style="color: var(--text-secondary)">{{ t("diagnostics.page.clipboard_access_was_unavailable") }}</p>
        <textarea ref="reportBox" :value="manualReport" readonly :aria-label="t('diagnostics.page.diagnostics_report')" rows="14" />
      </section>
    </div>
  </div>
</template>

<style scoped>
.diagnostics-page { color: var(--text-primary); min-width: 0; overflow-wrap: anywhere; }
.back-link { display: inline-flex; align-items: center; gap: 0.375rem; min-height: 2.25rem; margin-top: 0.5rem; font-size: 0.8125rem; color: var(--text-muted); }
.back-link:hover { color: var(--text-primary); }
.diagnostics-actions { display: flex; flex-wrap: wrap; gap: 0.75rem; margin-top: 0.75rem; }
.diag-btn { display: inline-flex; align-items: center; gap: 0.5rem; max-width: 100%; min-height: 2.5rem; padding: 0.5rem 1rem; border: var(--button-border-width) solid var(--button-border); border-radius: var(--radius-lg); background: var(--button-bg); color: var(--button-text); font-size: 0.875rem; font-weight: var(--button-weight, 600); transition: background-color var(--motion-fast) ease, filter var(--motion-fast) ease; }
.diag-btn:hover:enabled { background: var(--button-hover-bg); border-color: var(--button-hover-border, var(--button-border)); color: var(--button-hover-text, var(--button-text)); }
.diag-btn.primary-action { --button-hover-border: var(--brand); --button-hover-text: var(--on-brand); background: var(--brand); color: var(--on-brand); border-color: var(--brand); box-shadow: var(--shadow-brand); }
.diag-btn.primary-action:hover:enabled { filter: brightness(1.08); background: var(--brand); }
.diag-btn:disabled { cursor: wait; opacity: 0.6; }
.diag-btn:focus-visible, a:focus-visible, textarea:focus-visible { outline: none; box-shadow: 0 0 0 3px var(--focus-ring); }
.diag-card { background: var(--bg-surface); border: 1px solid var(--border); }
dl { margin-top: 1rem; border-radius: var(--radius-lg); border: 1px solid var(--border); background: var(--bg-raised); overflow: hidden; }
dl > div { display: grid; grid-template-columns: minmax(0, 1fr); gap: 0.25rem; padding: 0.65rem 1rem; font-size: 0.8125rem; }
dl > div + div { border-top: 1px solid var(--border); }
dt { color: var(--text-muted); }
dd { min-width: 0; overflow-wrap: anywhere; white-space: pre-wrap; color: var(--text-primary); }
dd.mono { font-family: var(--font-data); font-size: 0.75rem; }
textarea { width: 100%; margin-top: 1rem; padding: 0.75rem; border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--bg-inset); color: var(--text-primary); font-family: var(--font-data); font-size: 0.75rem; overflow-wrap: anywhere; }
.source-table-wrap { overflow-x: auto; border-radius: var(--radius-lg); border: 1px solid var(--border); background: var(--bg-raised); }
.source-table { width: 100%; border-collapse: collapse; font-size: 0.8125rem; text-align: left; }
.source-table th, .source-table td { padding: 0.6rem 0.85rem; vertical-align: top; }
.source-table th { color: var(--text-muted); font-weight: 600; border-bottom: 1px solid var(--border); white-space: nowrap; }
.source-table tbody tr + tr td { border-top: 1px solid var(--border); }
@media (min-width: 40rem) { dl > div { grid-template-columns: minmax(12rem, 35%) minmax(0, 1fr); gap: 1rem; } }
</style>
