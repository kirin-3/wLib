<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, ref, useTemplateRef, watch } from "vue";
import { IconLoader2, IconX } from "@tabler/icons-vue";
import { t, tCountPlain } from "../../i18n";
import { api, type LibraryFolder, type ScannedGame } from "../../services/api";
import {
  buildImportRowMatchState,
  chunkArray,
  candidateIdentities,
  formatCandidateLabel,
  formatMatchReasons,
  removeImportRowMatch,
  selectImportRowCandidate,
  sharedMatchRows,
  toImportGameInputs,
  toggleImportRowIdentity,
  type ImportRowMatchState,
} from "../../utils/gameMatch";
import {
  COPY_PLAN_BATCH,
  copyItems,
  copyRowNote,
  copySpaceProblem,
  copySpaceText,
  copySummary,
  importedText,
  preselectCopyFolder,
  selectedAfterScan,
  type ImportCopyPlans,
  type ImportFileChoice,
} from "../../utils/importCopy";
import { DEFAULT_FOLDER_PATTERN, importPatternError, importPatternExample } from "../../utils/folderPattern";
import { formatBytes } from "../../utils/gameFiles";
import { matchNameInput, patternCountText, patternRowNote } from "../../utils/importPattern";
import { notify, notifyError } from "../../utils/toast";
import { useModalKeyboard } from "../../utils/modalKeyboard";
import PathStatus from "../PathStatus.vue";
import MatchIdentityPicker from "../MatchIdentityPicker.vue";
import TText from "../TText.vue";

const isOpen = defineModel<boolean>({ required: true });
const emit = defineEmits<{ (event: "copies-started"): void }>();

const folder = ref("");
// Empty at each opening: a pattern belongs to one folder. Empty means that names are guessed.
const pattern = ref("");
const patternProblem = computed(() => (pattern.value.trim() ? importPatternError(pattern.value) : ""));
// The scanned folder and what the backend said about it. Copies keep the folders below it.
const scannedRoot = ref("");
const limitReached = ref(false);
const games = ref<ScannedGame[]>([]);
const matchStates = ref<Record<string, ImportRowMatchState>>({});
// Selected rows that match the same game as an earlier selected row: added without links.
const sharedRows = computed(() => sharedMatchRows(selectedGames.value, matchStates.value));
const selected = ref(new Set<string>());
const scanned = ref(false);
const scanning = ref(false);
// The list shows, and the titles are still looked up: a game added now would have no links.
const matching = computed(() => scanned.value && scanning.value);
const importing = ref(false);
let scanToken = 0;
// What happens to the files. A copy can take hundreds of GB, so each import starts at "keep".
const fileChoice = ref<ImportFileChoice>("keep");
const libraryFolders = ref<LibraryFolder[]>([]);
const copyFolder = ref("");
const copyPlans = ref<ImportCopyPlans>({});
const copyFree = ref<number | null>(null);
let planToken = 0;

const newGames = computed(() => games.value.filter((game) => !game.in_library));
const selectedGames = computed(() =>
  games.value.filter((game) => selected.value.has(game.exe_path)),
);

const copying = computed(() => fileChoice.value === "copy");
const copyFolderReady = computed(() => libraryFolders.value.some((entry) => entry.available));
const copyCounts = computed(() => copySummary(selectedGames.value, copyPlans.value));
const copyProblem = computed(() => (copying.value ? copySpaceProblem(copyCounts.value, copyFree.value) : ""));

const clearCopyPlans = () => {
  planToken++;
  copyPlans.value = {};
  copyFree.value = null;
};

/** Asks for the sizes and the reasons batch by batch; a newer choice or scan drops the answers. */
const planCopies = async () => {
  clearCopyPlans();
  if (!copying.value || !copyFolder.value || !newGames.value.length) return;
  // Known from the folder list, so a slow count of the first batch does not hide it.
  copyFree.value = libraryFolders.value.find((entry) => entry.path === copyFolder.value)?.free_bytes ?? null;
  const token = planToken;
  for (const batch of chunkArray(newGames.value, COPY_PLAN_BATCH)) {
    try {
      const answer = await api.planImportCopy(batch.map((game) => game.folder), copyFolder.value, scannedRoot.value);
      if (token !== planToken) return;
      if (!answer?.success || !answer.folders) {
        notifyError(t("add.import.could_not_check_the_copies", { reason: answer?.error || t("frame.unknown_error") }));
        return;
      }
      const plans = { ...copyPlans.value };
      answer.folders.forEach((plan, index) => {
        const game = batch[index];
        if (game) plans[game.folder] = plan;
      });
      copyPlans.value = plans;
      copyFree.value = answer.free_bytes ?? null;
    } catch (e) {
      if (token === planToken) notifyError(t("add.import.could_not_check_the_copies", { reason: String(e) }));
      return;
    }
  }
};
watch([fileChoice, copyFolder], () => void planCopies());

const loadLibraryFolders = async () => {
  try {
    const folders = await api.listLibraryFolders();
    if (!isOpen.value) return;
    libraryFolders.value = folders ?? [];
    copyFolder.value = preselectCopyFolder(libraryFolders.value);
  } catch (e) {
    console.error("Failed to list library folders", e);
  }
};

const resetScan = () => {
  scanToken++;
  clearCopyPlans();
  scanning.value = false;
  games.value = [];
  scannedRoot.value = "";
  limitReached.value = false;
  matchStates.value = {};
  selected.value = new Set();
  scanned.value = false;
};

// Invalidate the old scan before Browse or Enter can start one for the new path or pattern.
watch([() => folder.value.trim(), () => pattern.value.trim()], resetScan, { flush: "sync" });

const resetState = () => {
  folder.value = "";
  pattern.value = "";
  fileChoice.value = "keep";
  copyFolder.value = "";
  libraryFolders.value = [];
  resetScan();
};

watch(
  () => isOpen.value,
  (isOpen) => {
    if (isOpen) void loadLibraryFolders();
    else resetState();
  },
  { immediate: true },
);

const close = () => {
  if (importing.value) return;
  resetState();
  isOpen.value = false;
};

const modalRef = useTemplateRef<HTMLElement>("modalRef");
useModalKeyboard(modalRef, () => isOpen.value, close);

// A dropped folder: only while the dialog waits for one, so typed input stays.
const acceptsDroppedFolder = () =>
  isOpen.value && !folder.value.trim() && !scanned.value && !scanning.value && !importing.value;
const useDroppedFolder = (path: string) => {
  if (!acceptsDroppedFolder()) return false;
  folder.value = path;
  void scan();
  return true;
};
defineExpose({ acceptsDroppedFolder, useDroppedFolder });

const scan = async () => {
  const path = folder.value.trim();
  if (!path || patternProblem.value) return;
  resetScan();
  const token = scanToken;
  const current = () => token === scanToken && isOpen.value;
  scanning.value = true;
  try {
    const result = await api.scanGamesFolder(path, pattern.value.trim());
    if (!current()) return;
    if (!result?.success) {
      notifyError(t("add.import.could_not_scan_folder", { reason: result?.error || t("frame.unknown_error") }));
      return;
    }
    games.value = result.games || [];
    scannedRoot.value = result.root || "";
    limitReached.value = !!result.limit_reached;
    selected.value = new Set(selectedAfterScan(games.value));
    scanned.value = true;
    void planCopies();
    const toMatch = newGames.value;
    if (toMatch.length) {
      const nextStates: Record<string, ImportRowMatchState> = {};
      for (const batch of chunkArray(toMatch)) {
        const matchResp = await api.matchGameNames(batch.map(matchNameInput));
        if (!current()) return;
        if (!matchResp?.success || !matchResp.results) break;
        batch.forEach((game, index) => {
          nextStates[game.exe_path] = buildImportRowMatchState(matchResp.results?.[index]);
        });
      }
      if (current()) {
        matchStates.value = nextStates;
      }
    }
  } catch (e) {
    if (!current()) return;
    notifyError(t("add.import.could_not_scan_folder", { reason: String(e) }));
  } finally {
    if (token === scanToken) scanning.value = false;
  }
};

/** Fills in the library folder pattern, without a scan. */
const useSettingsPattern = async () => {
  try {
    const settings = await api.getSettings();
    if (isOpen.value) pattern.value = settings.library_folder_pattern || DEFAULT_FOLDER_PATTERN;
  } catch (e) {
    notifyError(t("add.import.could_not_read_the_pattern", { reason: String(e) }));
  }
};

const browse = async () => {
  try {
    const path = await api.browseDirectory(folder.value);
    if (path && isOpen.value) {
      folder.value = path;
      void scan();
    }
  } catch (e) {
    console.error("Failed to browse directory", e);
  }
};

const toggle = (game: ScannedGame) => {
  const next = new Set(selected.value);
  if (!next.delete(game.exe_path)) next.add(game.exe_path);
  selected.value = next;
};

const toggleAll = () => {
  selected.value =
    selectedGames.value.length === newGames.value.length
      ? new Set()
      : new Set(newGames.value.map((game) => game.exe_path));
};

const removeMatch = (exePath: string) => {
  const current = matchStates.value[exePath];
  if (!current) return;
  matchStates.value = {
    ...matchStates.value,
    [exePath]: removeImportRowMatch(current),
  };
};

const pickCandidate = (exePath: string, key: string) => {
  const current = matchStates.value[exePath];
  if (!current) return;
  matchStates.value = {
    ...matchStates.value,
    [exePath]: selectImportRowCandidate(current, key),
  };
};

const toggleIdentity = (exePath: string, key: string) => {
  const current = matchStates.value[exePath];
  if (!current) return;
  matchStates.value = {
    ...matchStates.value,
    [exePath]: toggleImportRowIdentity(current, key),
  };
};

const importSelected = async () => {
  if (!selectedGames.value.length || matching.value || importing.value || copyProblem.value) return;
  importing.value = true;
  // The rows and the choice can still change while the games are added.
  const chosen = selectedGames.value;
  const copyTo = copying.value ? copyFolder.value : "";
  const plans = copyPlans.value;
  const root = scannedRoot.value;
  try {
    const payload = toImportGameInputs(chosen, matchStates.value);
    const { added, errors, games: addedGames } = await api.importGames(payload);
    if (errors.length) notifyError(`${t("add.import.some_not_added")}\n\n${errors.join("\n")}`);
    const copies = copyTo ? copyItems(addedGames ?? [], chosen, plans) : [];
    let queued = 0;
    if (copies.length) {
      // The games are in the library now, so a refused copy only leaves them where they are.
      const started = await api.startGameCopy(copies, copyTo, root).catch((e: unknown) => ({
        success: false, error: String(e), queued: [] as number[],
      }));
      queued = started.queued?.length ?? 0;
      if (!started.success) notifyError(t("add.import.copies_not_started", { reason: started.error || t("frame.unknown_error") }));
      if (queued) emit("copies-started");
    }
    if (added) notify(importedText(added, queued), "success");
  } catch (e) {
    console.error("Failed to import games", e);
    notifyError(t("add.import.failed_to_import_games", { reason: String(e) }));
    return;
  } finally {
    importing.value = false;
  }
  close();
};
</script>

<template>
  <div v-if="isOpen" class="fixed inset-0 z-50 flex items-center justify-center p-4">
    <div class="absolute inset-0 bg-black/85" @click="close"></div>

    <div
      ref="modalRef"
      role="dialog"
      aria-modal="true"
      aria-labelledby="import-folder-title"
      tabindex="-1"
      class="modal-content w-full max-w-2xl rounded-2xl relative overflow-hidden flex flex-col max-h-[calc(var(--app-vh)*0.9)] outline-none"
    >
      <div
        class="px-6 py-5 flex items-center justify-between"
        style="border-bottom: 1px solid var(--border)"
      >
        <div>
          <h3 id="import-folder-title" class="ui-dialog-title ui-dialog-title--large" style="color: var(--text-primary)">
            {{ t("add.import.import_folder") }}
          </h3>
          <p class="text-xs mt-1" style="color: var(--text-muted)">
            {{ t("add.import.each_subfolder_with_a_game") }}
          </p>
        </div>
        <button
          @click="close"
          :aria-label="t('common.button.close')"
          :title="t('add.import.close_esc')"
          class="close-btn shrink-0 ml-4 p-1 rounded-lg"
        >
          <IconX class="w-5 h-5" />
        </button>
      </div>

      <div class="p-6 space-y-4 overflow-y-auto flex-1 min-h-0">
        <div class="flex gap-2">
          <input
            v-model="folder"
            type="text"
            :placeholder="t('add.import.path_to_games')"
            :aria-label="t('add.import.games_folder')"
            class="modal-input flex-1 text-sm font-mono"
            @keydown.enter="scan"
          />
          <button @click="browse" class="modal-btn">{{ t("common.button.browse") }}</button>
          <button @click="scan" :disabled="!folder.trim() || !!patternProblem || scanning" class="modal-btn">
            <IconLoader2 v-if="scanning" class="w-4 h-4 animate-spin" />
            <span v-else>{{ t("add.import.scan") }}</span>
          </button>
        </div>
        <PathStatus :path="folder" kind="dir" />

        <div class="space-y-1.5" data-import-pattern>
          <div class="flex flex-wrap items-baseline justify-between gap-x-3">
            <label for="import-folder-pattern" class="text-sm font-medium" style="color: var(--text-secondary)">{{ t("add.import.folder_pattern_optional") }}</label>
            <button type="button" class="link-btn text-xs font-semibold" :disabled="importing" @click="useSettingsPattern">{{ t("add.import.use_the_pattern_from_settings") }}</button>
          </div>
          <input
            id="import-folder-pattern"
            v-model="pattern"
            type="text"
            autocomplete="off"
            spellcheck="false"
            class="modal-input w-full text-sm font-mono"
            :aria-invalid="patternProblem ? 'true' : undefined"
            aria-describedby="import-pattern-help"
            @keydown.enter="scan"
          />
          <p id="import-pattern-help" class="text-xs break-words" role="status" :style="{ color: patternProblem ? 'var(--danger-text)' : 'var(--text-muted)' }" data-pattern-help>
            <template v-if="patternProblem">{{ patternProblem }}</template>
            <template v-else-if="pattern.trim()"><TText name="add.import.fits_folders" :values="{ example: importPatternExample(pattern) }"><template #code="{ text }"><span class="font-mono">{{ text }}</span></template></TText></template>
            <template v-else><TText name="add.import.pattern_help" :values="{ example: DEFAULT_FOLDER_PATTERN }"><template #code="{ text }"><span class="font-mono">{{ text }}</span></template></TText></template>
          </p>
        </div>

        <p v-if="limitReached" class="text-sm" style="color: var(--warning, var(--text-muted))" role="status" data-scan-limit>
          {{ t("add.import.this_folder_is_too_large") }}
        </p>
        <p v-if="scanned && !games.length" class="text-sm" style="color: var(--text-muted)">
          {{ t("add.import.no_games_found") }}
        </p>

        <fieldset v-if="newGames.length" class="file-choice space-y-2 rounded-lg p-3" :disabled="importing">
          <legend class="text-sm font-medium px-1" style="color: var(--text-secondary)">{{ t("add.import.game_files") }}</legend>
          <label class="flex items-start gap-3 text-sm cursor-pointer">
            <input v-model="fileChoice" type="radio" name="import-files" value="keep" class="mt-0.5" />
            <span>
              <span class="block" style="color: var(--text-primary)">{{ t("add.import.keep_in_place") }}</span>
              <span class="block text-xs" style="color: var(--text-muted)">{{ t("add.import.games_start_from_this_folder") }}</span>
            </span>
          </label>
          <label class="flex items-start gap-3 text-sm" :class="copyFolderReady ? 'cursor-pointer' : 'ui-choice-disabled'">
            <input v-model="fileChoice" type="radio" name="import-files" value="copy" class="mt-0.5" :disabled="!copyFolderReady" aria-describedby="import-copy-help" />
            <span>
              <span class="block" style="color: var(--text-primary)">{{ t("add.import.copy_to_library_folder") }}</span>
              <span id="import-copy-help" class="block text-xs" style="color: var(--text-muted)">{{ t("add.import.copy_keeps_the_folders") }}</span>
            </span>
          </label>
          <p v-if="!copyFolderReady" class="pl-7 text-xs" style="color: var(--text-muted)" data-copy-no-folder>
            {{ libraryFolders.length ? t("add.import.no_library_folder_is_available") : t("add.import.add_a_library_folder_first") }}
            <router-link to="/settings#library" class="link-btn font-semibold">{{ t("add.import.open_library_settings") }}</router-link>
          </p>
          <div v-if="copying" class="pl-7 space-y-2">
            <label for="import-copy-folder" class="sr-only">{{ t("add.import.library_folder") }}</label>
            <select id="import-copy-folder" v-model="copyFolder" class="modal-input w-full text-sm">
              <option v-for="entry in libraryFolders" :key="entry.path" :value="entry.path" :disabled="!entry.available">
                {{ !entry.available ? t("add.import.folder_unavailable", { folder: entry.path }) : entry.free_bytes === null ? entry.path : t("add.import.folder_free", { folder: entry.path, size: formatBytes(entry.free_bytes) }) }}
              </option>
            </select>
            <p v-if="copyProblem" class="text-xs" style="color: var(--danger-text)" role="alert" data-copy-space>{{ copyProblem }}</p>
            <p v-else class="text-xs" style="color: var(--text-muted)" role="status" data-copy-space>{{ copySpaceText(copyCounts, copyFree) }}</p>
          </div>
        </fieldset>

        <div v-if="games.length" class="space-y-2">
          <div class="flex items-center justify-between text-xs" style="color: var(--text-muted)">
            <span>
              {{ tCountPlain("add.import.found", games.length) }}
              <template v-if="games.length !== newGames.length">
                {{ tCountPlain("add.import.already_there", games.length - newGames.length) }}
              </template>
              <template v-if="patternCountText(games)">{{ " " }}· {{ patternCountText(games) }}</template>
            </span>
            <button v-if="newGames.length" @click="toggleAll" class="link-btn">
              {{ selectedGames.length === newGames.length ? t("add.import.select_none") : t("add.import.select_all") }}
            </button>
          </div>
          <ul class="scan-list rounded-lg overflow-hidden">
            <li v-for="game in games" :key="game.exe_path" class="scan-item" :class="{ 'ui-choice-disabled': game.in_library }">
              <div class="scan-row px-3 py-2">
                <label class="flex items-center gap-3 cursor-pointer">
                  <input
                    type="checkbox"
                    :checked="selected.has(game.exe_path)"
                    :disabled="game.in_library"
                    @change="toggle(game)"
                  />
                  <span class="min-w-0 flex-1">
                    <span class="block text-sm font-medium truncate" style="color: var(--text-primary)">
                      {{ game.title }}
                      <span v-if="game.version" class="font-mono text-xs" style="color: var(--text-muted)">
                        {{ t("add.import.v", { version: game.version }) }}
                      </span>
                      <span v-if="game.developer" class="text-xs font-normal" style="color: var(--text-muted)" data-scan-developer>
                        {{ " " }}{{ t("add.import.by", { developer: game.developer }) }}
                      </span>
                    </span>
                    <span class="block text-xs font-mono truncate" style="color: var(--text-muted)" :title="game.exe_path">
                      {{ game.exe_path }}
                    </span>
                    <span v-if="!game.in_library && patternRowNote(game)" class="block text-xs" style="color: var(--text-secondary)" data-pattern-note>
                      {{ patternRowNote(game) }}
                    </span>
                  </span>
                  <span v-if="game.in_library" class="text-xs shrink-0" style="color: var(--text-muted)">{{ t("add.import.in_library") }}</span>
                  <span v-else-if="game.copy_in_library" class="text-xs shrink-0" style="color: var(--text-muted)" data-copy-in-library>{{ t("add.import.copy_is_in_your_library") }}</span>
                  <span v-else-if="game.engine" class="engine-tag text-xs shrink-0">{{ game.engine }}</span>
                </label>

                <div
                  v-if="!game.in_library && matchStates[game.exe_path]?.kind === 'linked' && matchStates[game.exe_path]?.chosen"
                  class="match-bar mt-1.5 pl-7 flex items-center justify-between gap-2 text-xs"
                  data-match-kind="linked"
                >
                  <span class="match-linked truncate">
                    {{ t("add.import.linked", { candidate: formatCandidateLabel(matchStates[game.exe_path]!.chosen!) }) }}
                  </span>
                  <button
                    type="button"
                    class="match-remove-btn shrink-0"
                    :aria-label="t('add.import.remove_match', { title: game.title })"
                    @click="removeMatch(game.exe_path)"
                  >
                    {{ t("common.button.remove") }}
                  </button>
                </div>
                <MatchIdentityPicker
                  v-if="!game.in_library && matchStates[game.exe_path]?.chosen && (matchStates[game.exe_path]?.kind === 'linked' || matchStates[game.exe_path]?.kind === 'unsure')"
                  class="mt-1 pl-7"
                  :identities="candidateIdentities(matchStates[game.exe_path]!.chosen!)"
                  :selected="matchStates[game.exe_path]!.selected"
                  @toggle="toggleIdentity(game.exe_path, $event)"
                />

                <div
                  v-if="!game.in_library && matchStates[game.exe_path]?.kind === 'conflict' && matchStates[game.exe_path]?.conflict"
                  class="match-bar mt-1.5 pl-7 text-xs match-conflict"
                  data-match-kind="conflict"
                >
                  {{ t("add.import.already_in_your_library", { title: matchStates[game.exe_path]!.conflict!.title }) }}
                </div>

                <div
                  v-else-if="!game.in_library && matchStates[game.exe_path]?.kind === 'unsure' && matchStates[game.exe_path]?.candidates.length"
                  class="match-bar mt-1.5 pl-7 flex items-center gap-2 text-xs"
                  data-match-kind="unsure"
                >
                  <label :for="`import-match-${game.exe_path}`" class="shrink-0" style="color: var(--text-muted)">
                    {{ t("add.import.match") }}
                  </label>
                  <select
                    :id="`import-match-${game.exe_path}`"
                    class="match-select flex-1 min-w-0 text-xs"
                    :value="matchStates[game.exe_path]?.chosen?.key ?? ''"
                    @change="pickCandidate(game.exe_path, ($event.target as HTMLSelectElement).value)"
                  >
                    <option value="">{{ t("add.import.none") }}</option>
                    <option
                      v-for="cand in matchStates[game.exe_path]!.candidates"
                      :key="cand.key"
                      :value="cand.key"
                      :disabled="!!cand.conflict"
                    >
                      {{ cand.conflict ? t("add.import.candidate_in_library", { candidate: formatCandidateLabel(cand), title: cand.conflict.title }) : formatCandidateLabel(cand) }}
                    </option>
                  </select>
                </div>
                <div
                  v-if="!game.in_library && matchStates[game.exe_path]?.kind === 'unsure' && matchStates[game.exe_path]?.reasons.length"
                  class="mt-0.5 pl-7 text-xs"
                  style="color: var(--text-muted)"
                  data-match-reasons
                >
                  {{ formatMatchReasons(matchStates[game.exe_path]!.reasons) }}
                </div>

                <div
                  v-if="!game.in_library && sharedRows.has(game.exe_path)"
                  class="match-bar mt-1 pl-7 text-xs match-conflict"
                  data-match-kind="shared"
                >
                  {{ t("add.import.another_folder_in_this_list") }}
                </div>
                <div
                  v-if="copying && !game.in_library && copyRowNote(copyPlans[game.folder])"
                  class="match-bar mt-1 pl-7 text-xs match-conflict"
                  data-copy-problem
                >
                  {{ copyRowNote(copyPlans[game.folder]) }}
                </div>
              </div>
            </li>
          </ul>
        </div>
      </div>

      <div
        class="px-6 py-4 flex justify-end gap-3"
        style="border-top: 1px solid var(--border); background: var(--bg-inset)"
      >
        <button
          @click="close"
          :disabled="importing"
          class="px-5 py-2.5 rounded-lg text-sm font-medium"
          style="color: var(--text-secondary)"
        >
          {{ t("common.button.cancel") }}
        </button>
        <button
          @click="importSelected"
          :disabled="!selectedGames.length || matching || importing || !!copyProblem"
          :title="copyProblem || undefined"
          class="ui-btn-solid px-6 py-2.5 rounded-lg text-sm font-bold disabled:cursor-not-allowed"
          style="background: var(--brand); color: var(--on-brand); box-shadow: var(--shadow-brand)"
        >
          {{
            importing
              ? t("add.import.adding")
              : matching && selectedGames.length
                ? t("add.import.looking_up_titles")
              : selectedGames.length
                ? tCountPlain("add.import.add_games", selectedGames.length)
                : t("add.import.add_games_button")
          }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.modal-content {
  background: var(--bg-surface);
  border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border));
  box-shadow: var(--shadow-modal);
}

.modal-input {
  background: var(--bg-raised);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 0.5rem 1rem;
  color: var(--text-primary);
}
.modal-input::placeholder {
  color: var(--text-muted);
}
.modal-input:focus {
  outline: none;
  border-color: var(--brand);
  box-shadow: 0 0 0 3px var(--focus-ring);
}

.modal-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 4.5rem;
  background: var(--button-bg);
  border: var(--button-border-width) solid var(--button-border);
  color: var(--button-text);
  padding: 0.5rem 1rem;
  border-radius: var(--radius-lg);
  font-size: 0.875rem;
  font-weight: var(--button-weight, 500);
}
.modal-btn:hover:not(:disabled) {
  background: var(--button-hover-bg);
  border-color: var(--button-hover-border, var(--button-border));
  color: var(--button-hover-text, var(--button-text));
}
.modal-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.close-btn {
  color: var(--text-muted);
}
.close-btn:hover {
  color: var(--text-primary);
}

.link-btn {
  color: var(--brand);
}
.link-btn:hover {
  text-decoration: underline;
}

.scan-list,
.file-choice {
  border: 1px solid var(--border);
}
.scan-list li + li {
  border-top: 1px solid var(--border);
}
.scan-row {
  background: var(--bg-raised);
}
.scan-row:hover {
  background: var(--bg-overlay);
}

.match-linked {
  color: var(--brand);
  font-weight: 500;
}

.match-conflict {
  color: var(--warning, var(--text-muted));
}

.match-remove-btn {
  padding: 0.1rem 0.45rem;
  border-radius: var(--radius-md);
  border: 1px solid var(--border-hover);
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: 0.75rem;
}
.match-remove-btn:hover {
  color: var(--text-primary);
  border-color: var(--text-muted);
}

.match-select {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 0.2rem 0.5rem;
  color: var(--text-primary);
}
.match-select:focus {
  outline: none;
  border-color: var(--brand);
}

.engine-tag {
  padding: 0.1rem 0.45rem;
  border-radius: var(--radius-md);
  background: var(--bg-overlay);
  color: var(--text-secondary);
  border: 1px solid var(--border);
}
</style>
