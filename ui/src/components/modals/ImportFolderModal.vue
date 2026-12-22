<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, ref, useTemplateRef, watch } from "vue";
import { IconLoader2, IconX } from "@tabler/icons-vue";
import { api, type ScannedGame } from "../../services/api";
import {
  buildImportRowMatchState,
  chunkArray,
  folderNameFromExePath,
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
import { notify, notifyError } from "../../utils/toast";
import { useModalKeyboard } from "../../utils/modalKeyboard";
import PathStatus from "../PathStatus.vue";
import MatchIdentityPicker from "../MatchIdentityPicker.vue";

const isOpen = defineModel<boolean>({ required: true });

const folder = ref("");
const games = ref<ScannedGame[]>([]);
const matchStates = ref<Record<string, ImportRowMatchState>>({});
// Selected rows that match the same game as an earlier selected row: added without links.
const sharedRows = computed(() => sharedMatchRows(selectedGames.value, matchStates.value));
const selected = ref(new Set<string>());
const scanned = ref(false);
const scanning = ref(false);
const importing = ref(false);
let scanToken = 0;

const newGames = computed(() => games.value.filter((game) => !game.in_library));
const selectedGames = computed(() =>
  games.value.filter((game) => selected.value.has(game.exe_path)),
);

const resetScan = () => {
  scanToken++;
  scanning.value = false;
  games.value = [];
  matchStates.value = {};
  selected.value = new Set();
  scanned.value = false;
};

// Invalidate the old scan before Browse or Enter can start one for the new path.
watch(() => folder.value.trim(), resetScan, { flush: "sync" });

const resetState = () => {
  folder.value = "";
  resetScan();
};

watch(
  () => isOpen.value,
  (isOpen) => {
    if (!isOpen) {
      resetState();
    }
  },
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
  if (!path) return;
  resetScan();
  const token = scanToken;
  const current = () => token === scanToken && isOpen.value;
  scanning.value = true;
  try {
    const result = await api.scanGamesFolder(path);
    if (!current()) return;
    if (!result?.success) {
      notifyError(`Could not scan folder: ${result?.error || "Unknown error"}`);
      return;
    }
    games.value = result.games || [];
    selected.value = new Set(newGames.value.map((game) => game.exe_path));
    scanned.value = true;
    const toMatch = newGames.value;
    if (toMatch.length) {
      const nextStates: Record<string, ImportRowMatchState> = {};
      for (const batch of chunkArray(toMatch)) {
        const matchResp = await api.matchGameNames(
          batch.map((game) => ({
            name: game.title,
            folder: folderNameFromExePath(game.exe_path),
          })),
        );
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
    notifyError(`Could not scan folder: ${String(e)}`);
  } finally {
    if (token === scanToken) scanning.value = false;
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
  if (!selectedGames.value.length || importing.value) return;
  importing.value = true;
  try {
    const payload = toImportGameInputs(selectedGames.value, matchStates.value);
    const { added, errors } = await api.importGames(payload);
    if (errors.length) notifyError(`Some games could not be added:\n\n${errors.join("\n")}`);
    if (added) notify(`Added ${added} game${added === 1 ? "" : "s"} to your library.`, "success");
  } catch (e) {
    console.error("Failed to import games", e);
    notifyError(`Failed to import games: ${String(e)}`);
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
          <h3 id="import-folder-title" class="text-xl font-bold" style="color: var(--text-primary)">
            Import folder
          </h3>
          <p class="text-xs mt-1" style="color: var(--text-muted)">
            Each subfolder with a game executable becomes one game. Titles, versions and engines are
            guessed from folder names and files, so check them after importing.
          </p>
        </div>
        <button
          @click="close"
          aria-label="Close"
          title="Close (Esc)"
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
            placeholder="/path/to/games"
            aria-label="Games folder"
            class="modal-input flex-1 text-sm font-mono"
            @keydown.enter="scan"
          />
          <button @click="browse" class="modal-btn">Browse</button>
          <button @click="scan" :disabled="!folder.trim() || scanning" class="modal-btn">
            <IconLoader2 v-if="scanning" class="w-4 h-4 animate-spin" />
            <span v-else>Scan</span>
          </button>
        </div>
        <PathStatus :path="folder" kind="dir" />

        <p v-if="scanned && !games.length" class="text-sm" style="color: var(--text-muted)">
          No games found in this folder's subfolders.
        </p>

        <div v-if="games.length" class="space-y-2">
          <div class="flex items-center justify-between text-xs" style="color: var(--text-muted)">
            <span>
              Found {{ games.length }}
              <template v-if="games.length !== newGames.length">
                · {{ games.length - newGames.length }} already in library
              </template>
            </span>
            <button v-if="newGames.length" @click="toggleAll" class="link-btn">
              {{ selectedGames.length === newGames.length ? "Select none" : "Select all" }}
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
                        v{{ game.version }}
                      </span>
                    </span>
                    <span class="block text-xs font-mono truncate" style="color: var(--text-muted)" :title="game.exe_path">
                      {{ game.exe_path }}
                    </span>
                  </span>
                  <span v-if="game.in_library" class="text-xs shrink-0" style="color: var(--text-muted)">In library</span>
                  <span v-else-if="game.engine" class="engine-tag text-xs shrink-0">{{ game.engine }}</span>
                </label>

                <div
                  v-if="!game.in_library && matchStates[game.exe_path]?.kind === 'linked' && matchStates[game.exe_path]?.chosen"
                  class="match-bar mt-1.5 pl-7 flex items-center justify-between gap-2 text-xs"
                  data-match-kind="linked"
                >
                  <span class="match-linked truncate">
                    Linked: {{ formatCandidateLabel(matchStates[game.exe_path]!.chosen!) }}
                  </span>
                  <button
                    type="button"
                    class="match-remove-btn shrink-0"
                    :aria-label="`Remove match for ${game.title}`"
                    @click="removeMatch(game.exe_path)"
                  >
                    Remove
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
                  Already in your library as {{ matchStates[game.exe_path]!.conflict!.title }}
                </div>

                <div
                  v-else-if="!game.in_library && matchStates[game.exe_path]?.kind === 'unsure' && matchStates[game.exe_path]?.candidates.length"
                  class="match-bar mt-1.5 pl-7 flex items-center gap-2 text-xs"
                  data-match-kind="unsure"
                >
                  <label :for="`import-match-${game.exe_path}`" class="shrink-0" style="color: var(--text-muted)">
                    Match:
                  </label>
                  <select
                    :id="`import-match-${game.exe_path}`"
                    class="match-select flex-1 min-w-0 text-xs"
                    :value="matchStates[game.exe_path]?.chosen?.key ?? ''"
                    @change="pickCandidate(game.exe_path, ($event.target as HTMLSelectElement).value)"
                  >
                    <option value="">None</option>
                    <option
                      v-for="cand in matchStates[game.exe_path]!.candidates"
                      :key="cand.key"
                      :value="cand.key"
                      :disabled="!!cand.conflict"
                    >
                      {{ formatCandidateLabel(cand) }}{{ cand.conflict ? ` — Already in your library as ${cand.conflict.title}` : "" }}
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
                  Another folder in this list has the same game. This one is added without links.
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
          Cancel
        </button>
        <button
          @click="importSelected"
          :disabled="!selectedGames.length || importing"
          class="ui-btn-solid px-6 py-2.5 rounded-lg text-sm font-bold disabled:cursor-not-allowed"
          style="background: var(--brand); color: var(--on-brand); box-shadow: var(--shadow-brand)"
        >
          {{
            importing
              ? "Adding…"
              : selectedGames.length
                ? `Add ${selectedGames.length} game${selectedGames.length === 1 ? "" : "s"}`
                : "Add games"
          }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.modal-content {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  box-shadow: var(--shadow-modal);
}

.modal-input {
  background: var(--bg-raised);
  border: 1px solid var(--border);
  border-radius: 0.5rem;
  padding: 0.5rem 1rem;
  color: var(--text-primary);
}
.modal-input::placeholder {
  color: var(--text-muted);
}
.modal-input:focus {
  outline: none;
  border-color: var(--brand);
  box-shadow: 0 0 0 3px var(--brand-glow);
}

.modal-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 4.5rem;
  background: var(--bg-overlay);
  border: 1px solid var(--border-hover);
  color: var(--text-primary);
  padding: 0.5rem 1rem;
  border-radius: 0.5rem;
  font-size: 0.875rem;
  font-weight: 500;
}
.modal-btn:hover:not(:disabled) {
  background: var(--border-hover);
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

.scan-list {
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
  border-radius: 0.375rem;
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
  border-radius: 0.375rem;
  padding: 0.2rem 0.5rem;
  color: var(--text-primary);
}
.match-select:focus {
  outline: none;
  border-color: var(--brand);
}

.engine-tag {
  padding: 0.1rem 0.45rem;
  border-radius: 0.375rem;
  background: var(--bg-overlay);
  color: var(--text-secondary);
  border: 1px solid var(--border);
}
</style>
