<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, nextTick, onMounted, ref, useTemplateRef, watch, type Component } from "vue";
import {
  IconAlertTriangle,
  IconFileImport,
  IconFolder,
  IconFolderOpen,
  IconInfoCircle,
  IconListDetails,
  IconLoader2,
  IconUserCheck,
} from "@tabler/icons-vue";
import { t, tCountPlain } from "../i18n";
import { api } from "../services/api";
import PathStatus from "./PathStatus.vue";
import type {
  ExternalLibraryImportResponse,
  ExternalLibraryInspectResponse,
  ExternalLibraryMergeMode,
  ExternalLibrarySource,
  LibraryBackupSection,
  LibraryBackupWarning,
} from "../services/api";

const props = withDefaults(
  defineProps<{
    variant?: "page" | "embedded";
  }>(),
  {
    variant: "page",
  },
);

// Embedded mode hides the panel's own Import button. The host gets a
// "pending-import" request instead and shows its own primary action.
interface ExternalImportRequest {
  count: number;
  run: () => Promise<boolean>;
}

const emit = defineEmits<{
  busy: [value: boolean];
  imported: [result: ExternalLibraryImportResponse];
  "pending-import": [request: ExternalImportRequest | null];
}>();

const embedded = computed(() => props.variant === "embedded");
const feedbackRef = useTemplateRef<HTMLElement>("feedbackRef");

interface ExternalSectionOption {
  id: LibraryBackupSection;
  label: string;
  description: string;
  icon: Component;
}

const externalSources: { id: ExternalLibrarySource; label: string }[] = [
  { id: "f95checker", label: "F95Checker" },
  { id: "atlas", label: "Atlas" },
  { id: "xlibrary", label: "XLibrary" },
  { id: "f69", label: "f69" /* i18n-ignore: the name of an app */ },
  { id: "playnite", label: "Playnite" },
  { id: "gamelist", label: "Game-List" },
  { id: "f95zone_library", label: t("add.external.f95zone_library") },
  { id: "lewdcorner_launcher", label: t("add.external.lewdcorner_launcher") },
];

const sourceHasWishlistOption = (source: ExternalLibrarySource): boolean =>
  source === "f95zone_library" || source === "lewdcorner_launcher";

const externalImportSectionIds: LibraryBackupSection[] = [
  "covers",
  "user_state",
  "executable_paths",
  "launch_targets",
];

const externalSectionOptions: ExternalSectionOption[] = [
  {
    id: "user_state",
    label: t("add.external.statuses_ratings_notes_and_playtime"),
    description: t("add.external.includes_play_status_favorites_ratings"),
    icon: IconUserCheck,
  },
  {
    id: "executable_paths",
    label: t("add.external.game_executable_paths"),
    description: t("add.external.useful_for_migration_when_games"),
    icon: IconFolder,
  },
  {
    id: "launch_targets",
    label: t("add.external.extra_launch_targets"),
    description: t("add.external.includes_named_additional_executables"),
    icon: IconListDetails,
  },
  {
    id: "covers",
    label: t("add.external.covers"),
    description: t("add.external.copies_local_cover_images_onto"),
    icon: IconFolder,
  },
];

const externalSource = ref<ExternalLibrarySource>("f95checker");
const externalPath = ref("");
const externalDetectedPath = ref("");
const externalCheckedPaths = ref<string[]>([]);
const externalDetecting = ref(false);
const externalDetectedSources = new Set<ExternalLibrarySource>();
const externalPreview = ref<ExternalLibraryInspectResponse | null>(null);
const externalSections = ref<LibraryBackupSection[]>([]);
const externalMergeMode = ref<ExternalLibraryMergeMode>("fill_missing");
const includeNotInstalled = ref(true);
const externalMessage = ref("");
const externalError = ref("");
const externalInspecting = ref(false);
const externalImporting = ref(false);
const externalResult = ref<ExternalLibraryImportResponse | null>(null);
const browsing = ref(false);

// Bumped when the path or source changes so a late answer for the previous
// file/source cannot populate the new preview.
let externalDetectRequest = 0;
let externalInspectRequest = 0;

const externalCounts = computed(() => externalPreview.value?.counts || null);
const externalCoversToCopy = computed(() => {
  const counts = externalCounts.value;
  if (externalMergeMode.value === "fill_missing") {
    return counts?.covers_to_fill ?? counts?.covers_to_copy ?? 0;
  }
  return counts?.covers_to_copy ?? 0;
});
const externalAvailableSections = computed<LibraryBackupSection[]>(
  () => externalPreview.value?.available_sections || [],
);
const externalWarnings = computed<LibraryBackupWarning[]>(
  () => externalPreview.value?.warnings || [],
);
const externalAvailableOptions = computed(() => {
  return externalSectionOptions.filter(
    (item) =>
      externalImportSectionIds.includes(item.id) &&
      externalAvailableSections.value.includes(item.id),
  );
});
const canImportExternal = computed(() => {
  // Identity and versions always import, so an empty section list is valid.
  return Boolean(externalPreview.value);
});
const externalPathPlaceholder = computed(() => {
  if (externalSource.value === "gamelist") return t("add.external.path_to_games_fic");
  if (externalSource.value === "f95zone_library") return t("add.external.path_to_f95zone_library_json");
  if (externalSource.value === "lewdcorner_launcher") return t("add.external.path_to_library_json");
  return t("add.external.path_to_the_source_library");
});
// Games the import adds or updates. Ambiguous and skipped games stay out.
const externalImportCount = computed(() => {
  const counts = externalCounts.value;
  if (!externalPreview.value || !counts) return 0;
  const newGames =
    sourceHasWishlistOption(externalSource.value) && !includeNotInstalled.value
      ? Math.max(0, (counts.new_games ?? 0) - (counts.wishlist_games ?? 0))
      : (counts.new_games ?? 0);
  return Math.max(0, newGames + (counts.matched_games ?? 0));
});

const isSelected = (id: LibraryBackupSection) => externalSections.value.includes(id);

const toggleExternalSection = (id: LibraryBackupSection) => {
  if (externalSections.value.includes(id)) {
    externalSections.value = externalSections.value.filter((section) => section !== id);
  } else {
    externalSections.value = [...externalSections.value, id];
  }
};

const detectExternal = async () => {
  if (externalDetecting.value) return;
  const source = externalSource.value;
  const requestId = ++externalDetectRequest;
  const initialPath = externalPath.value;
  externalError.value = "";
  externalDetecting.value = true;
  try {
    const result = await api.detectExternalLibrary(source);
    if (requestId !== externalDetectRequest || externalSource.value !== source) return;
    if (!result || result.success === false) {
      externalError.value = result?.error || t("add.external.could_not_locate_the_source");
      return;
    }
    externalDetectedPath.value = result.path || "";
    externalCheckedPaths.value = result.checked || [];
    externalDetectedSources.add(source);
    // Never overwrite a path the user typed while detection was running.
    if (result.path && externalPath.value === initialPath) externalPath.value = result.path;
  } catch (error) {
    if (requestId !== externalDetectRequest || externalSource.value !== source) return;
    externalError.value = t("add.external.could_not_locate_the_source_library", { reason: String(error) });
  } finally {
    if (requestId === externalDetectRequest) externalDetecting.value = false;
  }
};

const browseExternalFile = async () => {
  if (browsing.value) return;
  const source = externalSource.value;
  browsing.value = true;
  try {
    const selected = await api.browseExternalLibraryFile(
      source,
      externalPath.value || "",
    );
    if (selected && externalSource.value === source) {
      externalPath.value = selected;
      externalPreview.value = null;
      externalResult.value = null;
      externalMessage.value = "";
      externalError.value = "";
    }
  } catch (error) {
    externalError.value = t("add.external.could_not_open_library_picker", { reason: String(error) });
  } finally {
    browsing.value = false;
  }
};

const inspectExternal = async () => {
  if (externalInspecting.value) return;
  const source = externalSource.value;
  const path = externalPath.value;
  const requestId = ++externalInspectRequest;
  externalMessage.value = "";
  externalError.value = "";
  externalPreview.value = null;
  externalResult.value = null;
  externalInspecting.value = true;

  try {
    const result = await api.inspectExternalLibrary(source, path);
    if (
      requestId !== externalInspectRequest ||
      externalSource.value !== source ||
      externalPath.value !== path
    ) {
      return;
    }
    if (!result || result.success === false) {
      externalError.value = result?.error_code === "source_locked"
        ? t("add.external.close_playnite_and_try_again")
        : result?.error || t("add.external.could_not_inspect_library");
      return;
    }
    externalPreview.value = result;
    externalSections.value = (result.available_sections || []).filter(
      (section): section is LibraryBackupSection =>
        externalImportSectionIds.includes(section),
    );
  } catch (error) {
    if (
      requestId !== externalInspectRequest ||
      externalSource.value !== source ||
      externalPath.value !== path
    ) {
      return;
    }
    externalError.value = t("add.external.not_inspected_reason", { reason: String(error) });
  } finally {
    if (requestId === externalInspectRequest) externalInspecting.value = false;
  }
};

const runExternalImport = async (): Promise<boolean> => {
  if (externalImporting.value || !externalPreview.value) return false;
  externalMessage.value = "";
  externalError.value = "";
  externalResult.value = null;
  externalImporting.value = true;
  emit("busy", true);

  try {
    const result = await api.importExternalLibrary(externalSource.value, externalPath.value, {
      sections: externalSections.value,
      merge_mode: externalMergeMode.value,
      ...(sourceHasWishlistOption(externalSource.value)
        ? { include_not_installed: includeNotInstalled.value }
        : {}),
    });
    if (!result || result.success === false) {
      externalError.value = result?.error || t("add.external.import_failed");
      return false;
    }
    externalResult.value = result;
    externalMessage.value =
      t("add.external.imported", { created: result.created ?? 0, updated: result.updated ?? 0, skipped: result.skipped ?? 0 });
    window.dispatchEvent(new Event("wlib-refresh-library"));
    externalPreview.value = null;
    emit("imported", result);
    return true;
  } catch (error) {
    externalError.value = t("add.external.import_failed_reason", { reason: String(error) });
    return false;
  } finally {
    externalImporting.value = false;
    emit("busy", false);
  }
};

watch(
  externalImportCount,
  (count) => {
    emit("pending-import", count > 0 ? { count, run: runExternalImport } : null);
  },
  { immediate: true },
);

// In embedded mode the result or error sits at the end of a scrolling step.
// Bring it into view so the user sees what happened.
watch([externalError, externalResult], async ([error, result]) => {
  if (!embedded.value || (!error && !result)) return;
  await nextTick();
  const el = feedbackRef.value;
  if (el && typeof el.scrollIntoView === "function") el.scrollIntoView({ block: "nearest" });
});

watch(externalSource, () => {
  externalDetectRequest++;
  externalDetecting.value = false;
  externalInspectRequest++;
  externalInspecting.value = false;
  externalPath.value = "";
  externalDetectedPath.value = "";
  externalCheckedPaths.value = [];
  externalPreview.value = null;
  externalResult.value = null;
  externalSections.value = [];
  includeNotInstalled.value = true;
  externalMessage.value = "";
  externalError.value = "";
  void detectExternal();
});

watch(externalPath, () => {
  externalInspectRequest++;
  externalInspecting.value = false;
  externalPreview.value = null;
  externalResult.value = null;
  externalMessage.value = "";
  externalError.value = "";
});

onMounted(() => {
  if (!externalDetectedSources.has(externalSource.value)) {
    void detectExternal();
  }
});
</script>

<template>
  <div
    class="external-import-panel"
    :class="{ 'external-import-panel--embedded': props.variant === 'embedded' }"
  >
    <section class="backup-body">
      <h3 v-if="props.variant !== 'embedded'" class="sr-only">{{ t("add.external.from_another_app") }}</h3>

      <div class="backup-segmented" role="group" :aria-label="t('add.external.source_app')">
        <button
          v-for="item in externalSources"
          :key="item.id"
          type="button"
          :class="['ui-tab backup-tab', externalSource === item.id ? 'backup-tab-active' : '']"
          :disabled="externalImporting"
          @click="externalSource = item.id"
        >
          {{ item.label }}
        </button>
      </div>

      <div v-if="externalDetecting" class="backup-note">
        <IconLoader2 class="backup-spinner" />
        <span>{{ t("add.external.looking_for_the_source_library") }}</span>
      </div>
      <div v-else-if="externalDetectedPath" class="backup-note">
        <IconInfoCircle />
        <span>{{ t("add.external.found_library", { external_detected_path: externalDetectedPath }) }}</span>
      </div>
      <div v-else-if="externalCheckedPaths.length" class="backup-note">
        <IconInfoCircle />
        <span>
          {{ t("add.external.no_library_found", { paths: externalCheckedPaths.join(t("common.list_separator")) }) }}
        </span>
      </div>

      <div class="backup-field">
        <label>{{ t("add.external.source_library_file") }}</label>
        <div class="backup-path-row">
          <input
            v-model="externalPath"
            type="text"
            :placeholder="externalPathPlaceholder"
            class="backup-input"
            :disabled="externalImporting"
          />
          <button
            type="button"
            class="backup-secondary"
            :disabled="externalImporting"
            @click="browseExternalFile"
          >
            <IconFolderOpen />
            {{ t("common.button.browse") }}
          </button>
        </div>
        <PathStatus :path="externalPath" kind="file" />
      </div>

      <label
        v-if="sourceHasWishlistOption(externalSource)"
        class="backup-check-row backup-switch-row"
        data-testid="external-include-not-installed-row"
      >
        <span class="backup-option-copy">
          <strong>{{ t("add.external.also_add_games") }}</strong>
          <em>
            {{ t("add.external.includes_watched_threads_and_games") }}
          </em>
        </span>
        <input
          type="checkbox"
          role="switch"
          class="sandbox-switch"
          data-controller-focusable
          data-testid="external-include-not-installed"
          :checked="includeNotInstalled"
          :disabled="externalImporting"
          @change="includeNotInstalled = !includeNotInstalled"
        />
      </label>

      <button
        type="button"
        class="backup-secondary backup-inspect"
        :data-controller-primary="embedded && !externalImportCount && !externalResult ? '' : undefined"
        :disabled="externalInspecting || externalImporting || !externalPath"
        @click="inspectExternal"
      >
        <IconLoader2 v-if="externalInspecting" class="backup-spinner" />
        <IconFileImport v-else />
        {{ externalInspecting ? t("add.external.inspecting") : t("add.external.inspect_library") }}
      </button>

      <div v-if="externalPreview" class="backup-preview">
        <div class="backup-counts">
          <span>{{ t("add.external.new", { value: externalCounts?.new_games ?? 0 }) }}</span>
          <span v-if="(externalCounts?.wishlist_games ?? 0) > 0">
            {{
              sourceHasWishlistOption(externalSource) && !includeNotInstalled
                ? tCountPlain("add.external.not_here", externalCounts?.wishlist_games ?? 0)
                : tCountPlain("add.external.as_wishlist", externalCounts?.wishlist_games ?? 0)
            }}
          </span>
          <span>{{ t("add.external.matched", { value: externalCounts?.matched_games ?? 0 }) }}</span>
          <span>{{ t("add.external.ambiguous", { value: externalCounts?.ambiguous_games ?? 0 }) }}</span>
          <span>{{ t("add.external.skipped", { value: externalCounts?.skipped_no_identity ?? 0 }) }}</span>
          <span v-if="(externalCounts?.skipped_unreadable ?? 0) > 0">{{ t("add.external.unreadable", { skipped_unreadable: externalCounts?.skipped_unreadable }) }}</span>
          <span v-if="(externalCounts?.unusable_folders ?? 0) > 0">
            {{ tCountPlain("add.external.unusable_folders", externalCounts?.unusable_folders ?? 0) }}
          </span>
          <span>{{ t("add.external.paths_dropped", { value: externalCounts?.dropped_paths ?? 0 }) }}</span>
          <span v-if="externalAvailableSections.includes('covers')">{{ t("add.external.covers_to_copy", { external_covers_to_copy: externalCoversToCopy }) }}</span>
        </div>

        <div
          v-if="embedded && externalImportCount === 0"
          class="backup-note"
          data-testid="external-import-nothing"
        >
          <IconInfoCircle />
          <span>{{ t("add.external.this_file_has_no_games") }}</span>
        </div>

        <div class="backup-field">
          <label>{{ t("add.external.for_games_already_in_wlib") }}</label>
          <div class="backup-segmented" role="radiogroup" :aria-label="t('add.external.merge_mode')">
            <label class="backup-check-row">
              <input
                v-model="externalMergeMode"
                type="radio"
                value="fill_missing"
                :disabled="externalImporting"
              />
              <span class="backup-option-copy">
                <strong>{{ t("add.external.only_fill_missing") }}</strong>
                <em>{{ t("add.external.keeps_your_values_and_fills") }}</em>
              </span>
            </label>
            <label class="backup-check-row">
              <input
                v-model="externalMergeMode"
                type="radio"
                value="overwrite"
                :disabled="externalImporting"
              />
              <span class="backup-option-copy">
                <strong>{{ t("add.external.overwrite") }}</strong>
                <em>{{ t("add.external.replaces_your_values") }}</em>
                <em class="backup-option-warning">
                  {{ t("add.external.wlib_makes_no_backup_first") }}
                </em>
              </span>
            </label>
          </div>
        </div>

        <div class="backup-section-list compact">
          <label
            v-for="option in externalAvailableOptions"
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
              :checked="isSelected(option.id)"
              :disabled="externalImporting"
              @change="toggleExternalSection(option.id)"
            />
          </label>
        </div>

        <div class="backup-disclaimer">
          <IconInfoCircle />
          <span>
            {{ t("add.external.titles_f95_links_and_versions") }}
          </span>
        </div>

        <div v-if="externalWarnings.length" class="backup-warnings">
          <strong>
            <IconAlertTriangle />
            {{ tCountPlain("add.external.warnings", externalWarnings.length) }}
          </strong>
          <ul>
            <li v-for="(warning, index) in externalWarnings" :key="index">
              {{ warning.message }}
            </li>
          </ul>
        </div>
      </div>
    </section>

    <footer v-if="!embedded || externalError || externalResult" class="backup-footer">
      <div ref="feedbackRef" class="backup-feedback">
        <p v-if="externalError" class="backup-error" role="alert">
          {{ externalError }}
        </p>
        <div v-else-if="externalResult" class="backup-success" role="status">
          <p>{{ externalMessage }}</p>
          <p v-if="(externalResult.wishlist_games ?? 0) > 0">
            {{ t("add.external.added_as_wishlist", { wishlist_games: externalResult.wishlist_games }) }}
          </p>
          <p v-if="(externalResult.skipped_not_installed ?? 0) > 0">
            {{ t("add.external.skipped_not_on_this_pc", { skipped_not_installed: externalResult.skipped_not_installed }) }}
          </p>
          <p v-if="(externalResult.unusable_folders ?? 0) > 0">
            {{ tCountPlain("add.external.unusable_folders", externalResult.unusable_folders ?? 0) }}
          </p>
          <p v-if="(externalResult.skipped_unreadable ?? 0) > 0">
            {{ t("add.external.unreadable", { skipped_unreadable: externalResult.skipped_unreadable }) }}
          </p>
          <router-link
            v-if="props.variant !== 'embedded' && externalResult.metadata_check === 'started'"
            to="/updates"
          >
            {{ t("add.external.view_progress") }}
          </router-link>
          <p v-else-if="externalResult.metadata_check === 'busy'">
            {{ t("add.external.update_check_is_already_running") }}
          </p>
        </div>
      </div>

      <div v-if="!embedded" class="backup-actions">
        <button
          type="button"
          class="backup-primary"
          :disabled="externalImporting || !canImportExternal"
          @click="runExternalImport"
        >
          <IconLoader2 v-if="externalImporting" class="backup-spinner" />
          <IconFileImport v-else />
          {{ externalImporting ? t("add.external.importing") : t("add.external.import_selected") }}
        </button>
      </div>
    </footer>
  </div>
</template>

<style scoped>
.external-import-panel {
  display: flex;
  flex-direction: column;
  color: var(--text-primary);
}

.external-import-panel button:focus-visible,
.external-import-panel input[type="checkbox"]:focus-visible,
.external-import-panel input[type="radio"]:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 3px;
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

.external-import-panel--embedded .backup-body {
  padding: 1rem;
  gap: 0.875rem;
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

@media (max-width: 640px) {
  .backup-path-row {
    flex-wrap: wrap;
  }
  .backup-path-row input {
    flex-basis: 100%;
  }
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

.backup-switch-row {
  cursor: pointer;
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

.backup-option-copy .backup-option-warning {
  color: var(--text-secondary);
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

.backup-warnings {
  display: block;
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
  padding: 1rem 1.25rem;
  border-top: 1px solid var(--border);
  background: var(--bg-inset);
  display: flex;
  gap: 1rem;
  align-items: center;
  justify-content: space-between;
  border-radius: 0 0 var(--radius-xl) var(--radius-xl);
}

.external-import-panel--embedded .backup-footer {
  padding: 0.75rem 1rem;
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
