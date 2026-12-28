<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { usePageResume } from "../composables/usePageResume";
import { useSitesOff } from "../composables/useSitesOff";
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch, type Component, type Ref } from "vue";
import {
  IconAlertTriangle,
  IconBookmark,
  IconDatabaseExport,
  IconEye,
  IconFileExport,
  IconFileImport,
  IconFolder,
  IconFolderCog,
  IconFolderOpen,
  IconInfoCircle,
  IconListDetails,
  IconLoader2,
  IconLock,
  IconSettings,
  IconTerminal2,
  IconUserCheck,
  IconWorldDownload,
  IconShoppingBag,
  IconX,
} from "@tabler/icons-vue";
import { api } from "../services/api";
import ExternalImportPanel from "../components/ExternalImportPanel.vue";
import DlsitePurchasesPanel from "../components/DlsitePurchasesPanel.vue";
import PathStatus from "../components/PathStatus.vue";
import { formatFixed, t, tCountPlain } from "../i18n";
import {
  F95AccountImport, createF95AccountPolling, f95AccountPreviewNote, f95AccountProgressText, f95AccountResultText,
} from "../utils/f95AccountImport";
import type {
  LibraryBackupInspectResponse,
  LibraryBackupSection,
  LibraryBackupWarning,
} from "../services/api";
import { useRoute, useRouter } from "vue-router";

type BackupTab = "export" | "import" | "external" | "f95" | "dlsite";

interface SectionOption {
  id: LibraryBackupSection;
  label: string;
  description: string;
  icon: Component;
}

const sectionOptions: SectionOption[] = [
  {
    id: "user_state",
    label: t("backup.page.statuses_ratings_notes_and_playtime"),
    description: t("backup.page.includes_play_status_favorites_ratings"),
    icon: IconUserCheck,
  },
  {
    id: "launch_config",
    label: t("backup.page.launch_options"),
    description: t("backup.page.includes_launch_mode_arguments_locale"),
    icon: IconTerminal2,
  },
  {
    id: "executable_paths",
    label: t("backup.page.game_executable_paths"),
    description: t("backup.page.useful_for_migration_when_games"),
    icon: IconFolder,
  },
  {
    id: "launch_targets",
    label: t("backup.page.extra_launch_targets"),
    description: t("backup.page.includes_named_additional_executables"),
    icon: IconListDetails,
  },
  {
    id: "settings_general",
    label: t("backup.page.general_wlib_settings"),
    description: t("backup.page.includes_portable_app_preferences_such"),
    icon: IconSettings,
  },
  {
    id: "settings_paths",
    label: t("backup.page.machine_specific_settings_paths"),
    description: t("backup.page.includes_proton_wine_prefix"),
    icon: IconFolderCog,
  },
];
const metadataSectionOption: SectionOption = {
  id: "metadata",
  label: t("backup.page.game_metadata"),
  description:
    t("backup.page.updates_title_developer_engine_tags"),
  icon: IconDatabaseExport,
};
const coversSectionOption: SectionOption = {
  id: "covers", label: t("backup.page.covers"), description: t("backup.page.copies_local_cover_images_onto"), icon: IconFolder,
};
const importSectionOptions: SectionOption[] = [metadataSectionOption, ...sectionOptions, coversSectionOption];

const defaultExportSections: LibraryBackupSection[] = [
  "user_state",
  "launch_config",
  "executable_paths",
  "launch_targets",
  "settings_general",
];

const activeTab = ref<BackupTab>("export");
const exportPath = ref("");
const importPath = ref("");
const exportSections = ref<LibraryBackupSection[]>([...defaultExportSections]);
const importSections = ref<LibraryBackupSection[]>([]);
const inspectResult = ref<LibraryBackupInspectResponse | null>(null);
const exportMessage = ref("");
const exportError = ref("");
const importMessage = ref("");
const importError = ref("");
const exporting = ref(false);
const inspecting = ref(false);
const importing = ref(false);
const encryptExport = ref(false);
const exportPassphrase = ref("");
const exportConfirmation = ref("");
const importPassphrase = ref("");
const importNeedsPassphrase = ref(false);
// Bumped when the path changes so a late answer for the previous
// file cannot populate the new preview.
let importInspectRequest = 0;
watch(importPath, () => {
  importInspectRequest++;
  inspecting.value = false;
  importPassphrase.value = "";
  importNeedsPassphrase.value = false;
  inspectResult.value = null;
  importSections.value = [];
  importMessage.value = "";
  importError.value = "";
});
watch(encryptExport, () => { exportPassphrase.value = ""; exportConfirmation.value = ""; });

const importCounts = computed(() => inspectResult.value?.counts || null);
const availableImportSections = computed<LibraryBackupSection[]>(
  () => inspectResult.value?.available_sections || [],
);
const importWarnings = computed<LibraryBackupWarning[]>(
  () => inspectResult.value?.warnings || [],
);
const availableImportOptions = computed(() => {
  return importSectionOptions.filter((item) =>
    availableImportSections.value.includes(item.id),
  );
});
const canImportSelected = computed(() => {
  return Boolean(inspectResult.value) && importSections.value.length > 0;
});

const isSelected = (sections: LibraryBackupSection[], id: LibraryBackupSection) => {
  return sections.includes(id);
};

const toggleSectionValue = (
  target: Ref<LibraryBackupSection[]>,
  id: LibraryBackupSection,
) => {
  if (target.value.includes(id)) {
    target.value = target.value.filter((section) => section !== id);
  } else {
    target.value = [...target.value, id];
  }
};

const toggleExportSection = (id: LibraryBackupSection) => {
  toggleSectionValue(exportSections, id);
};

const toggleImportSection = (id: LibraryBackupSection) => {
  toggleSectionValue(importSections, id);
};

const browsing = ref(false);

const browseExportDestination = async () => {
  if (browsing.value) return;
  browsing.value = true;
  try {
    const selected = await api.browseDirectory(exportPath.value || "");
    if (selected) exportPath.value = selected;
  } catch (error) {
    exportError.value = t("backup.page.could_not_open_destination_picker", { reason: String(error) });
  } finally {
    browsing.value = false;
  }
};

const browseImportFile = async () => {
  if (browsing.value) return;
  browsing.value = true;
  try {
    const selected = await api.browseBackupFile(importPath.value || "");
    if (selected) {
      importPath.value = selected;
      inspectResult.value = null;
      importSections.value = [];
      importMessage.value = "";
      importError.value = "";
    }
  } catch (error) {
    importError.value = t("backup.page.could_not_open_backup_picker", { reason: String(error) });
  } finally {
    browsing.value = false;
  }
};

const runExport = async () => {
  if (exporting.value) return;
  exportMessage.value = "";
  exportError.value = "";
  if (encryptExport.value && (!exportPassphrase.value || exportPassphrase.value !== exportConfirmation.value)) {
    exportError.value = t("backup.page.enter_a_passphrase");
    return;
  }
  exporting.value = true;

  try {
    const result = await api.exportLibraryBackup(
      { sections: exportSections.value },
      exportPath.value,
      encryptExport.value ? exportPassphrase.value : null,
    );
    if (!result || result.success === false) {
      exportError.value = result?.error || t("backup.page.export_failed");
      return;
    }
    exportMessage.value = result.path
      ? tCountPlain("backup.page.exported_to", result.game_count ?? 0, { path: result.path })
      : tCountPlain("backup.page.exported", result.game_count ?? 0);
    exportPassphrase.value = exportConfirmation.value = "";
  } catch (error) {
    exportError.value = t("backup.page.export_failed_reason", { reason: String(error) });
  } finally {
    exporting.value = false;
  }
};

const inspectImport = async () => {
  if (inspecting.value) return;
  const path = importPath.value;
  const requestId = ++importInspectRequest;
  importMessage.value = "";
  importError.value = "";
  inspectResult.value = null;
  inspecting.value = true;

  try {
    const result = await api.inspectLibraryBackup(path, importPassphrase.value || null);
    if (requestId !== importInspectRequest || importPath.value !== path) return;
    if (!result || result.success === false) {
      importError.value = result?.error || t("backup.page.could_not_inspect_backup");
      if (result?.error_code === "passphrase_required") importNeedsPassphrase.value = true;
      return;
    }
    inspectResult.value = result;
    importNeedsPassphrase.value = false;
    importSections.value = (result.available_sections || []).filter(
      (section) => section !== "settings_paths",
    );
  } catch (error) {
    if (requestId !== importInspectRequest || importPath.value !== path) return;
    importError.value = t("backup.page.could_not_inspect_backup_reason", { reason: String(error) });
  } finally {
    if (requestId === importInspectRequest) inspecting.value = false;
  }
};

const openExternalTab = () => {
  activeTab.value = "external";
};

// A link such as /import-export#external opens that tab (the Library's
// first-run state links here).
const route = useRoute();
const router = useRouter();
// Opened from the end of setup: a way back to the Library without importing.
const fromSetup = computed(() => route.query.from === "setup");
const followTabHash = () => {
  const tab = route.hash.slice(1);
  if (tab === "external") openExternalTab();
  else if (tab === "export" || tab === "import" || tab === "f95" || tab === "dlsite") activeTab.value = tab;
};
watch(() => route.hash, followTabHash, { immediate: true });

const f95Account = reactive(new F95AccountImport(api));
const F95_POLL_MS = 500;
const f95Polling = createF95AccountPolling(f95Account, F95_POLL_MS);
const readF95Lists = () => f95Polling.read();
// A read keeps running in the backend while the user is on another page; show it again.
onMounted(() => { void f95Polling.attach(); });
const importF95Lists = async () => {
  if (await f95Account.importLists()) window.dispatchEvent(new Event("wlib-refresh-library"));
};
const f95ProgressText = computed(() => f95AccountProgressText(f95Account.progress));
const f95PreviewNote = computed(() => f95AccountPreviewNote(f95Account.preview));
const f95ResultText = computed(() => (f95Account.result ? f95AccountResultText(f95Account.result) : ""));
onBeforeUnmount(f95Polling.dispose);

const runImport = async () => {
  if (importing.value || !inspectResult.value) return;
  importMessage.value = "";
  importError.value = "";
  if (importSections.value.length === 0) {
    importError.value = t("backup.page.select_at_least_one_section");
    return;
  }
  importing.value = true;

  try {
    const result = await api.importLibraryBackup(importPath.value, {
      sections: importSections.value,
    }, importPassphrase.value || null);
    if (!result || result.success === false) {
      importError.value = result?.error || t("backup.page.import_failed");
      return;
    }
    importMessage.value = t("backup.page.imported", { created: result.created ?? 0, updated: result.updated ?? 0, skipped: result.skipped ?? 0, tools_imported: result.companion_tools_updated ?? 0, tools_skipped: result.companion_tools_skipped ?? 0 });
    window.dispatchEvent(new Event("wlib-refresh-library"));
    importPassphrase.value = "";
    importNeedsPassphrase.value = false;
    inspectResult.value = null;
  } catch (error) {
    importError.value = t("backup.page.import_failed_reason", { reason: String(error) });
  } finally {
    importing.value = false;
  }
};
// The F95 and DLsite account tabs are hidden while their site is turned off in Settings.
const sitesOff = useSitesOff();
watch(sitesOff, (off) => {
  if (off.includes("f95") && activeTab.value === "f95") activeTab.value = "export";
  if (off.includes("dlsite") && activeTab.value === "dlsite") activeTab.value = "export";
});

// A page in the tray may be unloaded (utils/pageResume.ts), but only while
// nothing is filled in or shown here.
usePageResume("import-export", () => {
  if (activeTab.value !== "export") return "an import page is open";
  const untouched = !exportPath.value && !importPath.value && !importSections.value.length && !inspectResult.value
    && !exportMessage.value && !exportError.value && !importMessage.value && !importError.value
    && !exporting.value && !inspecting.value && !importing.value && !browsing.value && !encryptExport.value
    && !exportPassphrase.value && !exportConfirmation.value && !importPassphrase.value
    && !f95Account.busy && !f95Account.preview
    && exportSections.value.length === defaultExportSections.length
    && defaultExportSections.every((section) => exportSections.value.includes(section));
  return untouched ? "" : "a backup is being prepared";
});
</script>

<template>
  <div class="allow-text-selection backup-page ui-page-column">
    <header class="mb-8">
      <h2
        class="ui-page-heading text-3xl font-bold mb-2 tracking-tight"
        style="color: var(--text-primary)"
      >
        <IconDatabaseExport class="ui-page-heading-icon" />
        <span>{{ t("backup.page.import_export") }}</span>
      </h2>
      <p
        class="text-sm"
        style="color: var(--text-secondary)"
      >
        {{ t("backup.page.move_your_library_and_selected") }}
      </p>
    </header>

    <div class="backup-panel">
      <div class="backup-tabs" role="group" :aria-label="t('backup.page.import_and_export_options')">
        <button
          type="button"
          :class="['ui-tab backup-tab', activeTab === 'export' ? 'backup-tab-active' : '']"
          @click="activeTab = 'export'"
        >
          <IconFileExport />
          {{ t("common.button.export") }}
        </button>
        <button
          type="button"
          :class="['ui-tab backup-tab', activeTab === 'import' ? 'backup-tab-active' : '']"
          @click="activeTab = 'import'"
        >
          <IconFileImport />
          {{ t("common.button.import") }}
        </button>
        <button
          type="button"
          :class="['ui-tab backup-tab', activeTab === 'external' ? 'backup-tab-active' : '']"
          @click="openExternalTab"
        >
          <IconFileImport />
          {{ t("backup.page.from_another_app") }}
        </button>
        <button
          v-if="!sitesOff.includes('f95')"
          type="button"
          :class="['ui-tab backup-tab', activeTab === 'f95' ? 'backup-tab-active' : '']"
          @click="activeTab = 'f95'"
        >
          <IconWorldDownload />
          {{ t("backup.page.f95_account") }}
        </button>
        <button
          v-if="!sitesOff.includes('dlsite')"
          type="button"
          :class="['ui-tab backup-tab', activeTab === 'dlsite' ? 'backup-tab-active' : '']"
          data-testid="backup-tab-dlsite"
          @click="activeTab = 'dlsite'"
        >
          <IconShoppingBag />
          {{ t("backup.page.dlsite_account") }}
        </button>
      </div>

      <section v-if="activeTab === 'export'" class="backup-body">
        <div class="backup-note">
          <IconInfoCircle />
          <span>
            {{ t("backup.page.game_metadata_is_always_included") }}
          </span>
        </div>

        <div class="backup-field">
          <label>{{ t("backup.page.destination_folder_or_json_file") }}</label>
          <div class="backup-path-row">
            <input
              v-model="exportPath"
              type="text"
              :placeholder="t('backup.page.choose_a_folder_or_enter')"
              class="backup-input"
            />
            <button type="button" class="backup-secondary" @click="browseExportDestination">
              <IconFolderOpen />
              {{ t("common.button.browse") }}
            </button>
          </div>
          <PathStatus :path="exportPath" kind="parent" accept-directory />
        </div>

        <div class="backup-section-list">
          <label
            v-for="option in sectionOptions"
            :key="option.id"
            class="backup-check-row"
          >
            <component :is="option.icon" class="backup-option-icon" />
            <span class="backup-option-copy">
              <strong>{{ option.label }}</strong>
              <em>{{ option.description }}</em>
            </span>
            <input
              type="checkbox"
              :checked="isSelected(exportSections, option.id)"
              @change="toggleExportSection(option.id)"
            />
          </label>
        </div>

        <label class="backup-check-row">
          <IconLock class="backup-option-icon" aria-hidden="true" />
          <span class="backup-option-copy">
            <strong id="encrypt-export-title">{{ t("backup.page.encrypt_with_passphrase") }}</strong>
            <em id="encrypt-export-desc">{{ t("backup.page.protects_the_file_youll_need") }}</em>
          </span>
          <input
            v-model="encryptExport"
            type="checkbox"
            aria-labelledby="encrypt-export-title"
            aria-describedby="encrypt-export-desc"
          />
        </label>
        <div v-if="encryptExport" class="backup-field backup-passphrase-fields">
          <p>{{ t("backup.page.forgotten_passphrase_cannot_be_recovered") }}</p>
          <label for="export-passphrase">{{ t("backup.page.export_passphrase") }}</label><input id="export-passphrase" v-model="exportPassphrase" class="backup-input" type="password" autocomplete="new-password" />
          <label for="export-confirmation">{{ t("backup.page.confirm_export_passphrase") }}</label><input id="export-confirmation" v-model="exportConfirmation" class="backup-input" type="password" autocomplete="new-password" />
        </div>

        <p class="backup-disclaimer">
          <IconInfoCircle />
          <span>
            {{ t("backup.page.browser_sessions_cookies_downloaded") }}
          </span>
        </p>
      </section>

      <section v-else-if="activeTab === 'import'" class="backup-body">
        <div class="backup-field">
          <label>{{ t("backup.page.backup_json_file") }}</label>
          <div class="backup-path-row">
            <input
              v-model="importPath"
              type="text"
              :placeholder="t('backup.page.path_to_wlib_export_json')"
              class="backup-input"
            />
            <button type="button" class="backup-secondary" @click="browseImportFile">
              <IconFolderOpen />
              {{ t("common.button.browse") }}
            </button>
          </div>
          <PathStatus :path="importPath" kind="file" />
        </div>

        <button
          type="button"
          class="backup-secondary backup-inspect"
          :disabled="inspecting || !importPath"
          @click="inspectImport"
        >
          <IconLoader2 v-if="inspecting" class="backup-spinner" />
          <IconFileImport v-else />
          {{ inspecting ? t("backup.page.inspecting") : t("backup.page.inspect_backup") }}
        </button>

        <div v-if="importNeedsPassphrase" class="backup-field backup-passphrase-fields">
          <label for="import-passphrase">{{ t("backup.page.backup_passphrase") }}</label><input id="import-passphrase" v-model="importPassphrase" class="backup-input" type="password" autocomplete="current-password" @keydown.enter="inspectImport" />
          <p>{{ t("backup.page.enter_the_passphrase_then_inspect") }}</p>
        </div>

        <div v-if="inspectResult" class="backup-preview">
          <div class="backup-counts">
            <span>{{ t("backup.page.total", { total: importCounts?.total_games ?? 0 }) }}</span>
            <span>{{ t("backup.page.matched", { matched: importCounts?.matched_games ?? 0 }) }}</span>
            <span>{{ t("backup.page.new", { new: importCounts?.new_games ?? 0 }) }}</span>
            <span>{{ t("backup.page.ambiguous", { ambiguous: importCounts?.ambiguous_games ?? 0 }) }}</span>
            <span v-if="importCounts?.companion_tools">{{ t("backup.page.custom_tools", { companion_tools: importCounts.companion_tools }) }}</span>
          </div>

          <div v-if="importCounts?.removed_games" class="backup-note" data-testid="backup-removed-games">
            <IconInfoCircle />
            <span>{{ tCountPlain("backup.page.holds_the_play_history", importCounts.removed_games) }}</span>
          </div>

          <div class="backup-note">
            <IconInfoCircle />
            <span>
              {{ t("backup.page.selected_fields_use_backup_wins") }}
            </span>
          </div>

          <div class="backup-section-list compact">
            <label
              v-for="option in availableImportOptions"
              :key="option.id"
              class="backup-check-row"
            >
              <component :is="option.icon" class="backup-option-icon" />
              <span class="backup-option-copy">
                <strong>{{ option.label }}</strong>
                <em>{{ option.description }}</em>
              </span>
              <input
                type="checkbox"
                :checked="isSelected(importSections, option.id)"
                @change="toggleImportSection(option.id)"
              />
            </label>
          </div>

          <div class="backup-disclaimer">
            <IconInfoCircle />
            <span>
              {{ t("backup.page.cover_references_are_imported") }}
            </span>
          </div>

          <div v-if="importWarnings.length" class="backup-warnings">
            <strong>
              <IconAlertTriangle />
              {{ tCountPlain("backup.page.warnings", importWarnings.length) }}
            </strong>
            <ul>
              <li v-for="(warning, index) in importWarnings" :key="index">
                {{ warning.message }}
              </li>
            </ul>
          </div>
        </div>
      </section>

      <template v-else-if="activeTab === 'external'">
        <div v-if="fromSetup" class="flex justify-end mb-3">
          <button
            type="button"
            class="ui-card-btn"
            data-testid="external-import-back-to-library"
            @click="void router.push('/')"
          >
            {{ t("backup.page.back_to_library") }}
          </button>
        </div>
        <ExternalImportPanel variant="page" />
      </template>

      <DlsitePurchasesPanel v-else-if="activeTab === 'dlsite'" />

      <section v-else-if="activeTab === 'f95'" class="backup-body f95-account">
        <div class="backup-note">
          <IconInfoCircle />
          <span>
            {{ t("backup.page.wlib_reads_the_watched_games") }}
          </span>
        </div>

        <div class="f95-account-actions">
          <button
            type="button"
            class="backup-secondary"
            :disabled="f95Account.busy"
            @click="readF95Lists"
          >
            <IconLoader2 v-if="f95Account.phase === 'starting' || f95Account.phase === 'reading'" class="backup-spinner" />
            <IconWorldDownload v-else />
            {{ t("backup.page.read_my_f95_lists") }}
          </button>
          <button
            v-if="f95Account.phase === 'reading'"
            type="button"
            class="backup-secondary"
            :disabled="f95Account.cancelling"
            @click="f95Account.cancel()"
          >
            <IconX />
            {{ f95Account.cancelling ? t("backup.page.cancelling") : t("common.button.cancel") }}
          </button>
        </div>

        <div v-if="f95Account.phase === 'reading'" class="backup-note" role="status" aria-live="polite">
          <IconLoader2 class="backup-spinner" />
          <span>{{ f95ProgressText }}</span>
        </div>

        <div v-if="f95Account.phase === 'preview' && f95Account.preview" class="backup-preview">
          <p v-if="f95Account.emptyLists" class="f95-account-empty">
            {{ t("backup.page.no_watched_or_bookmarked_games") }}
          </p>
          <template v-else>
            <div class="f95-account-lists">
              <div class="f95-account-list">
                <strong><IconEye /> {{ t("backup.page.watched_games") }}</strong>
                <span>{{ t("backup.page.found", { found: f95Account.preview.lists.watched.found }) }}</span>
                <span>{{ t("backup.page.new_count", { new: f95Account.preview.lists.watched.new }) }}</span>
                <span>{{ t("backup.page.already_in_library", { existing: f95Account.preview.lists.watched.existing }) }}</span>
              </div>
              <div class="f95-account-list">
                <strong><IconBookmark /> {{ t("backup.page.bookmarked_games") }}</strong>
                <span>{{ t("backup.page.found", { found: f95Account.preview.lists.bookmarks.found }) }}</span>
                <span>{{ t("backup.page.new_count", { new: f95Account.preview.lists.bookmarks.new }) }}</span>
                <span>{{ t("backup.page.already_in_library", { existing: f95Account.preview.lists.bookmarks.existing }) }}</span>
              </div>
            </div>
            <div class="backup-counts">
              <span>{{ t("backup.page.total", { total: formatFixed(f95Account.preview.total) }) }}</span>
              <span>{{ t("backup.page.new", { new: f95Account.preview.new }) }}</span>
              <span>{{ t("backup.page.already_in_library_total", { existing: f95Account.preview.existing }) }}</span>
            </div>
            <p v-if="f95PreviewNote" class="f95-account-note">{{ f95PreviewNote }}</p>
          </template>
        </div>
      </section>

      <footer v-if="activeTab !== 'external' && activeTab !== 'dlsite'" class="backup-footer">
        <div class="backup-feedback">
          <p v-if="activeTab === 'export' && exportError" class="backup-error">
            {{ exportError }}
          </p>
          <p v-else-if="activeTab === 'export' && exportMessage" class="backup-success">
            {{ exportMessage }}
          </p>
          <p v-else-if="activeTab === 'import' && importError" class="backup-error">
            {{ importError }}
          </p>
          <p v-else-if="activeTab === 'import' && importMessage" class="backup-success">
            {{ importMessage }}
          </p>
          <p v-else-if="activeTab === 'f95' && f95Account.error" class="backup-error">
            {{ f95Account.error }}
          </p>
          <div v-else-if="activeTab === 'f95' && f95Account.result" class="backup-success">
            <p>{{ t("backup.page.imported_from_f95", { result: f95ResultText }) }}</p>
            <router-link v-if="f95Account.result.metadata_check === 'started'" to="/updates">
              {{ t("backup.page.view_progress") }}
            </router-link>
            <p v-else-if="f95Account.result.metadata_check === 'busy'">
              {{ t("backup.page.update_check_is_already_running") }}
            </p>
          </div>
        </div>

        <div class="backup-actions">
          <button
            v-if="activeTab === 'export'"
            type="button"
            class="backup-primary"
            :disabled="exporting || !exportPath"
            @click="runExport"
          >
            <IconLoader2 v-if="exporting" class="backup-spinner" />
            <IconFileExport v-else />
            {{ exporting ? t("backup.page.exporting") : t("backup.page.create_export") }}
          </button>
          <button
            v-else-if="activeTab === 'import'"
            type="button"
            class="backup-primary"
            :disabled="importing || !canImportSelected"
            @click="runImport"
          >
            <IconLoader2 v-if="importing" class="backup-spinner" />
            <IconFileImport v-else />
            {{ importing ? t("backup.page.importing") : t("backup.page.import_selected") }}
          </button>
          <button
            v-else-if="activeTab === 'f95' && (f95Account.canImport || f95Account.phase === 'importing')"
            type="button"
            class="backup-primary"
            :disabled="!f95Account.canImport"
            @click="importF95Lists"
          >
            <IconLoader2 v-if="f95Account.phase === 'importing'" class="backup-spinner" />
            <IconFileImport v-else />
            {{ f95Account.phase === "importing" ? t("backup.page.importing") : t("common.button.import") }}
          </button>
        </div>
      </footer>
    </div>
  </div>
</template>

<style scoped>
.f95-account-actions { display: flex; flex-wrap: wrap; gap: 0.5rem; }
.f95-account-lists { display: grid; grid-template-columns: repeat(auto-fit, minmax(14rem, 1fr)); gap: 0.75rem; }
.f95-account-list {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 0.75rem;
  color: var(--text-secondary);
  font-size: 0.875rem;
}
.f95-account-list strong { display: inline-flex; align-items: center; gap: 0.4rem; color: var(--text-primary); }
.f95-account-list svg { width: 1rem; height: 1rem; }
.f95-account-empty,
.f95-account-note { color: var(--text-secondary); font-size: 0.875rem; }
.backup-passphrase-fields { display: grid; gap: .5rem; }
.backup-passphrase-fields p { font-size: .875rem; color: var(--text-secondary); }
.backup-page button:focus-visible, .backup-page input[type="checkbox"]:focus-visible { outline: 2px solid var(--brand); outline-offset: 3px; }
.backup-page {
  color: var(--text-primary);
  min-width: 0;
}

@media (max-width: 640px) {
  .backup-path-row { flex-wrap: wrap; }
  .backup-path-row input { flex-basis: 100%; }
}

.backup-panel {
  display: flex;
  flex-direction: column;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-xl);
  box-shadow: var(--shadow-card);
  color: var(--text-primary);
}

.backup-footer {
  padding: 1rem 1.25rem;
  border-bottom: 1px solid var(--border);
}

.backup-tabs {
  display: flex;
  /* In a phone-width window the tabs take two lines instead of running past the edge. */
  flex-wrap: wrap;
  gap: 0.5rem;
  padding: 0.75rem 1.25rem 0;
}

.backup-tab {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  padding: 0.5rem 0.75rem;
  border-bottom: 2px solid transparent;
  color: var(--text-secondary);
  font-size: 0.875rem;
  font-weight: var(--tab-weight, 600);
}

.backup-tab svg,
.backup-primary svg,
.backup-secondary svg {
  width: 1rem;
  height: 1rem;
}

.backup-tab-active {
  color: var(--tab-active-text, var(--brand-text));
  border-color: var(--tab-active-line, var(--brand-mark));
}

.backup-body {
  padding: 1.25rem;
  display: flex;
  flex-direction: column;
  gap: 1rem;
}

.backup-field label {
  display: block;
  margin-bottom: 0.4rem;
  color: var(--text-secondary);
  font-size: 0.8125rem;
  font-weight: 600;
}

.backup-path-row {
  display: flex;
  gap: 0.75rem;
}

.backup-input {
  flex: 1;
  min-width: 0;
  background: var(--bg-raised);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 0.625rem 0.75rem;
  color: var(--text-primary);
  font-size: 0.875rem;
}

.backup-input:focus {
  outline: none;
  border-color: var(--brand);
  box-shadow: 0 0 0 3px var(--focus-ring);
}

.backup-note,
.backup-disclaimer,
.backup-warnings {
  display: flex;
  align-items: flex-start;
  gap: 0.55rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-chip);
  background: var(--bg-raised);
  padding: 0.75rem;
  color: var(--text-secondary);
  font-size: 0.8125rem;
}

.backup-note > span,
.backup-disclaimer > span {
  min-width: 0;
  overflow-wrap: anywhere;
}
.backup-note svg,
.backup-disclaimer svg {
  width: 1rem;
  height: 1rem;
  margin-top: 0.05rem;
  color: var(--brand);
  flex: 0 0 auto;
}

.backup-section-list {
  display: grid;
  gap: 0.625rem;
}

.backup-section-list.compact {
  gap: 0.5rem;
}

.backup-check-row {
  display: flex;
  gap: 0.75rem;
  align-items: center;
  padding: 0.75rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-chip);
  background: var(--bg-inset);
}

.backup-check-row input {
  margin-left: auto;
  flex: 0 0 auto;
}

.backup-option-icon {
  width: 1.125rem;
  height: 1.125rem;
  color: var(--text-secondary);
  flex: 0 0 auto;
}

.backup-option-copy {
  min-width: 0;
}

.backup-option-copy strong,
.backup-option-copy em {
  display: block;
}

.backup-option-copy strong {
  font-size: 0.875rem;
  font-weight: 650;
}

.backup-option-copy em {
  margin-top: 0.2rem;
  color: var(--text-muted);
  font-size: 0.75rem;
  font-style: normal;
}

.backup-inspect {
  width: fit-content;
}

.backup-segmented {
  display: flex;
  gap: 0.5rem;
  flex-wrap: wrap;
}

.backup-segmented .backup-check-row {
  flex: 1 1 12rem;
}

.backup-preview {
  display: grid;
  gap: 0.875rem;
}

.backup-counts {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}

.backup-counts span {
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 0.35rem 0.55rem;
  color: var(--text-secondary);
  font-size: 0.75rem;
}

.backup-warnings ul {
  margin: 0.5rem 0 0;
  padding: 0 0.5rem 0 1.25rem;
  max-height: 16rem;
  overflow-y: auto;
  list-style: disc;
}

.backup-warnings li {
  padding: 0.3rem 0;
  line-height: 1.4;
  overflow-wrap: anywhere;
  border-bottom: 1px solid var(--border);
}

.backup-warnings li:last-child {
  border-bottom: 0;
}

.backup-warnings {
  display: block;
}

.backup-warnings strong {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  color: var(--text-primary);
}

.backup-warnings strong svg {
  width: 1rem;
  height: 1rem;
  color: var(--status-on-hold-text);
}

.backup-footer {
  border-top: 1px solid var(--border);
  border-bottom: 0;
  background: var(--bg-inset);
  display: flex;
  gap: 1rem;
  align-items: center;
  justify-content: space-between;
}

.backup-feedback {
  min-height: 1.25rem;
  font-size: 0.8125rem;
}

.backup-error {
  color: var(--danger-text);
}

.backup-success {
  color: var(--success-text);
}

.backup-actions {
  display: flex;
  gap: 0.75rem;
  align-items: center;
}

.backup-primary,
.backup-secondary {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  border-radius: var(--radius-lg);
  padding: 0.55rem 0.85rem;
  font-size: 0.8125rem;
  font-weight: var(--button-weight, 650);
}

.backup-primary {
  background: var(--brand-deep);
  color: white;
}

.backup-secondary {
  background: var(--bg-overlay);
  border: 1px solid var(--border-hover);
  color: var(--text-primary);
}

.backup-primary:disabled,
.backup-secondary:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.backup-spinner {
  width: 1rem;
  height: 1rem;
  animation: backup-spin 1s linear infinite;
}

@keyframes backup-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
