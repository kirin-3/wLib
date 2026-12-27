<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, nextTick, ref, useTemplateRef, watch } from "vue";
import { IconFolderShare } from "@tabler/icons-vue";
import { api, type GameFilePlanEntry, type GameRecord, type LibraryFolder } from "../services/api";
import { actionableEntries, canCheckAgain, confirmLabel, confirmReason, footerReason, formatBytes, hasInUseWarning, planProblem } from "../utils/gameFiles";
import { hiddenSelectionNote } from "../utils/librarySelectionSummary";
import PathText from "./PathText.vue";
import { useModalKeyboard } from "../utils/modalKeyboard";
import { notifyError } from "../utils/toast";

const isOpen = defineModel<boolean>({ required: true });
const props = defineProps<{ games: GameRecord[]; hiddenIds?: ReadonlySet<number> | undefined }>();
const emit = defineEmits<{
  (event: "started", queued: number): void;
}>();

const OTHER = "__other__";
const dialog = useTemplateRef<HTMLElement>("dialog");
const folders = ref<LibraryFolder[]>([]);
const choice = ref("");
const otherFolder = ref("");
const entries = ref<GameFilePlanEntry[]>([]);
const overrides = ref<Record<string, string>>({});
const loading = ref(false);
const starting = ref(false);
let request = 0;

const close = () => { isOpen.value = false; };
useModalKeyboard(dialog, () => isOpen.value, close);

const destination = computed(() => (choice.value === OTHER ? otherFolder.value : choice.value));
const single = computed(() => props.games.length === 1);
const goingCount = computed(() => actionableEntries(entries.value).length);
const isHidden = (gameId: number) => !!props.hiddenIds?.has(gameId);
const hiddenNote = computed(() => {
  const total = entries.value.length || props.games.length;
  const hiddenCount = entries.value.length
    ? entries.value.filter((entry) => isHidden(entry.game_id)).length
    : props.games.filter((game) => isHidden(game.id)).length;
  return hiddenSelectionNote(hiddenCount, total);
});
// Before a folder is chosen there is no plan yet, so the button counts the selected games.
const buttonCount = computed(() => (entries.value.length ? goingCount.value : props.games.length));
const reason = computed(() => {
  if (!destination.value) return "Choose a destination folder.";
  return confirmReason(entries.value, loading.value, "move");
});
const footerNote = computed(() => footerReason(entries.value, reason.value));

const plan = async () => {
  const current = ++request;
  if (!destination.value) {
    entries.value = [];
    loading.value = false;
    return;
  }
  loading.value = true;
  try {
    const res = await api.planGameMove(props.games.map((game) => game.id), destination.value, overrides.value);
    if (current !== request) return;
    if (!res.success) notifyError(res.error || "Could not check the move.");
    entries.value = res.games ?? [];
  } catch (error) {
    if (current === request) {
      entries.value = [];
      notifyError(String(error));
    }
  } finally {
    if (current === request) loading.value = false;
  }
};

watch(() => isOpen.value, async (open) => {
  request++;
  if (!open) return;
  entries.value = [];
  overrides.value = {};
  choice.value = "";
  otherFolder.value = "";
  loading.value = false;
  starting.value = false;
  await nextTick();
  dialog.value?.focus();
  try { folders.value = (await api.listLibraryFolders()).filter((folder) => folder.available); }
  catch (error) { console.error("Failed to list library folders", error); }
});

const pickOther = async () => {
  let picked = "";
  try { picked = await api.browseDirectory(otherFolder.value); }
  catch (error) { console.error("Failed to browse directory", error); }
  if (picked) otherFolder.value = picked;
  else if (!otherFolder.value) choice.value = "";
  void plan();
};

const onChoice = () => {
  if (choice.value === OTHER) void pickOther();
  else void plan();
};

const changeRoot = async (entry: GameFilePlanEntry) => {
  const current = request;
  let picked = "";
  try { picked = await api.browseDirectory(entry.root); }
  catch (error) { console.error("Failed to browse directory", error); }
  if (!picked || !isOpen.value || current !== request) return;
  overrides.value = { ...overrides.value, [String(entry.game_id)]: picked };
  void plan();
};

const start = async () => {
  if (reason.value || starting.value) return;
  starting.value = true;
  const ids = actionableEntries(entries.value).map((entry) => entry.game_id);
  const rootOverrides = Object.fromEntries(Object.entries(overrides.value).filter(([id]) => ids.includes(Number(id))));
  try {
    const res = await api.startGameMove(ids, destination.value, rootOverrides);
    if (!res.success) { notifyError(res.error || "Could not start the move."); return; }
    emit("started", res.queued?.length ?? 0);
    close();
  } catch (error) {
    notifyError(String(error));
  } finally {
    starting.value = false;
  }
};
</script>

<template>
  <Teleport to="body">
    <div v-if="isOpen" class="fixed inset-0 z-[150] flex items-center justify-center p-4">
      <div class="absolute inset-0 bg-black/85" @click="close"></div>
      <section ref="dialog" role="dialog" aria-modal="true" aria-labelledby="move-title" tabindex="-1" class="files-dialog w-full max-w-xl rounded-2xl relative overflow-hidden flex flex-col max-h-[calc(var(--app-vh)*0.9)] outline-none">
        <div class="px-6 pt-6 pb-4 overflow-y-auto min-h-0 space-y-4">
          <div class="flex gap-4">
            <span class="files-icon" aria-hidden="true"><IconFolderShare class="w-5 h-5" /></span>
            <div class="min-w-0 pt-1">
              <h3 id="move-title" class="text-lg font-bold" style="color: var(--text-primary)">{{ single ? `Move ${games[0]?.title ?? ""}` : `Move ${games.length} games` }}</h3>
              <p class="mt-1 text-sm" style="color: var(--text-secondary)">Each game folder keeps its name under the new folder. Moves run in the background, one game at a time.</p>
              <p v-if="hiddenNote" class="mt-1 text-xs font-medium" style="color: var(--text-secondary)">{{ hiddenNote }}</p>
            </div>
          </div>

          <div>
            <label for="move-destination" class="files-label">Move to</label>
            <select id="move-destination" v-model="choice" class="files-input w-full text-sm" @change="onChoice">
              <option value="">Choose a folder</option>
              <option v-for="folder in folders" :key="folder.path" :value="folder.path">{{ folder.path }}{{ folder.free_bytes !== null ? ` (${formatBytes(folder.free_bytes)} free)` : "" }}</option>
              <option :value="OTHER">{{ otherFolder ? `Other folder: ${otherFolder}` : "Other folder…" }}</option>
            </select>
            <button v-if="choice === OTHER" type="button" class="ui-action-btn files-btn mt-2 px-3 py-1.5 rounded-lg text-sm font-medium ui-hover-surface" @click="pickOther">Browse…</button>
          </div>

          <p v-if="loading" class="text-sm" style="color: var(--text-muted)">Checking the game folders…</p>
          <ul v-else-if="entries.length" class="space-y-2" aria-label="Games to move">
            <li v-for="entry in entries" :key="entry.game_id" class="files-row rounded-lg p-3" :class="{ 'files-row--skipped': planProblem(entry) }">
              <div class="flex items-start gap-2">
                <div class="min-w-0 flex-1">
                  <div class="flex items-baseline gap-2">
                    <span class="files-title text-sm font-semibold truncate">{{ entry.title }}</span>
                    <span v-if="isHidden(entry.game_id)" class="files-hidden-badge shrink-0">Hidden by filters</span>
                    <span v-if="planProblem(entry)" class="files-skip-badge shrink-0">Skipped</span>
                    <span v-if="entry.size_bytes !== null && entry.size_bytes !== undefined" class="text-xs shrink-0" style="color: var(--text-muted)">{{ formatBytes(entry.size_bytes) }}</span>
                  </div>
                  <div v-if="entry.root" class="files-path font-mono text-xs"><PathText :path="entry.root" /></div>
                  <div v-for="version in entry.versions" :key="version.target_id ?? version.root" class="files-path mt-1 text-xs">
                    {{ version.label }} · <PathText :path="version.root" />
                    <span v-if="version.saves_inside_root">Saves are inside this folder.</span>
                  </div>
                  <div v-if="entry.in_use_warning" class="mt-1 text-xs" style="color: var(--warning-text)" role="note">{{ entry.in_use_warning }}</div>
                  <div v-if="entry.target && !planProblem(entry)" class="mt-1 text-xs" style="color: var(--text-muted)">To <PathText :path="entry.target" />{{ entry.same_device ? " (same drive)" : " (copied to another drive)" }}</div>
                  <div v-if="planProblem(entry)" class="files-reason mt-1 text-xs" role="note">{{ planProblem(entry) }}</div>
                </div>
                <button v-if="entry.root && !entry.blocked_reason" type="button" class="ui-action-btn files-btn px-3 py-1.5 rounded-lg text-sm font-medium ui-hover-surface shrink-0" :aria-label="`Change the folder of ${entry.title}`" @click="changeRoot(entry)">Change…</button>
              </div>
            </li>
          </ul>
        </div>
        <div data-toast-floor class="px-6 py-4 flex flex-wrap items-center justify-end gap-3" style="border-top: 1px solid var(--border); background: var(--bg-inset)">
          <span v-if="footerNote && !loading" class="mr-auto text-xs" style="color: var(--text-muted)">{{ footerNote }}</span>
          <span v-else-if="!single && goingCount < entries.length" class="mr-auto text-xs" style="color: var(--text-muted)">{{ entries.length - goingCount }} skipped</span>
          <button v-if="canCheckAgain(entries)" type="button" class="ui-action-btn files-btn px-3 py-1.5 rounded-lg text-sm font-medium ui-hover-surface" :disabled="loading || starting" @click="plan()">Check again</button>
          <button class="files-cancel px-5 py-2.5 rounded-lg text-sm font-medium" @click="close">Cancel</button>
          <button class="files-primary ui-btn-solid px-6 py-2.5 rounded-lg text-sm font-bold" :disabled="!!reason || starting" :title="footerNote" @click="start">{{ confirmLabel("move", buttonCount, hasInUseWarning(entries)) }}</button>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.files-dialog { background: var(--bg-surface); border: 1px solid var(--border); box-shadow: var(--shadow-modal); }
.files-icon { display: inline-flex; align-items: center; justify-content: center; width: 2.5rem; height: 2.5rem; flex-shrink: 0; border-radius: var(--radius-full); background: var(--brand-glow); color: var(--brand); }
.files-label { display: block; margin-bottom: 0.375rem; font-size: 0.875rem; font-weight: 500; color: var(--text-secondary); }
.files-input { background: var(--bg-raised); border: 1px solid var(--border); border-radius: var(--radius-lg); padding: 0.5rem 0.75rem; color: var(--text-primary); }
.files-row { background: var(--bg-inset); border: 1px solid var(--border); }
.files-path { color: var(--text-secondary); }
.files-title { color: var(--text-primary); }
.files-row--skipped { background: transparent; border-style: dashed; }
.files-row--skipped .files-title, .files-row--skipped .files-path { color: var(--text-muted); }
.files-skip-badge, .files-hidden-badge { padding: 0.05rem 0.4rem; border-radius: var(--radius-sm); font-size: 0.75rem; font-weight: 600; color: var(--text-secondary); background: var(--bg-overlay); }
.files-reason { color: var(--danger-text); }
.files-btn { color: var(--text-primary); border: 1px solid var(--border); }
.files-cancel { color: var(--text-secondary); }
.files-cancel:hover { color: var(--text-primary); background: var(--bg-overlay); }
.files-primary { background: var(--brand); color: var(--on-brand); box-shadow: var(--shadow-brand); }
.files-primary:hover:not(:disabled) { filter: brightness(1.08); }
.files-primary:disabled { opacity: 0.5; cursor: not-allowed; }
.files-input:focus-visible, .files-btn:focus-visible, .files-cancel:focus-visible, .files-primary:focus-visible { outline: none; box-shadow: 0 0 0 3px var(--focus-ring); }
</style>
