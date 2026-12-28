<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, ref, useTemplateRef, watch } from "vue";
import { IconAlertTriangle } from "@tabler/icons-vue";
import { formatFixed, t } from "../i18n";
import { api, type GameFilePlanEntry, type GameRecord, type UninstallOptions } from "../services/api";
import { actionableEntries, backupDefault, canCheckAgain, confirmLabel, confirmReason, footerReason, hasInUseWarning, planProblem, showBackupOption } from "../utils/gameFiles";
import { hiddenSelectionNote } from "../utils/librarySelectionSummary";
import PathText from "./PathText.vue";
import { useModalKeyboard } from "../utils/modalKeyboard";

const isOpen = defineModel<boolean>({ required: true });
const props = defineProps<{ games: GameRecord[]; targetId?: number | undefined; hiddenIds?: ReadonlySet<number> | undefined }>();
const emit = defineEmits<{
  (event: "confirm", games: GameRecord[], options: UninstallOptions): void;
}>();

const dialog = useTemplateRef<HTMLElement>("dialog");
const entries = ref<GameFilePlanEntry[]>([]);
const overrides = ref<Record<string, string>>({});
const loading = ref(false);
const loadError = ref("");
const backup = ref(false);
const removeFromLibrary = ref(false);
let request = 0;

const close = () => { isOpen.value = false; };
useModalKeyboard(dialog, () => isOpen.value, close);

const backupVisible = computed(() => showBackupOption(entries.value));
const reason = computed(() => loadError.value || confirmReason(entries.value, loading.value, "uninstall"));
const footerNote = computed(() => footerReason(entries.value, reason.value));
const goingCount = computed(() => actionableEntries(entries.value).length);
const single = computed(() => entries.value.length === 1);
const isHidden = (gameId: number) => !!props.hiddenIds?.has(gameId);
const hiddenNote = computed(() => {
  const total = entries.value.length || props.games.length;
  const hiddenCount = entries.value.length
    ? entries.value.filter((entry) => isHidden(entry.game_id)).length
    : props.games.filter((game) => isHidden(game.id)).length;
  return hiddenSelectionNote(hiddenCount, total);
});

const plan = async () => {
  const current = ++request;
  loadError.value = "";
  loading.value = true;
  try {
    const res = await api.planGameUninstall(props.games.map((game) => game.id), overrides.value, props.targetId);
    if (current !== request || !isOpen.value) return;
    if (!res.success) loadError.value = res.error || t("game.uninstall.could_not_check_the_game");
    const hadBackupOption = backupVisible.value;
    entries.value = res.games ?? [];
    if (!hadBackupOption) backup.value = backupDefault(entries.value);
  } catch (error) {
    if (current === request) loadError.value = String(error);
  } finally {
    if (current === request) loading.value = false;
  }
};

watch(() => isOpen.value, (open) => {
  if (!open) { request++; return; }
  entries.value = [];
  overrides.value = {};
  removeFromLibrary.value = false;
  void plan();
});

const changeRoot = async (entry: GameFilePlanEntry) => {
  const current = request;
  let picked = "";
  try { picked = await api.browseDirectory(entry.root); }
  catch (error) { console.error("Failed to browse directory", error); }
  if (!picked || !isOpen.value || current !== request) return;
  const key = String(entry.game_id);
  overrides.value = { ...overrides.value, [key]: picked };
  void plan();
};

const confirm = () => {
  if (reason.value) return;
  const going = new Set(actionableEntries(entries.value).map((entry) => entry.game_id));
  const rootOverrides = Object.fromEntries(Object.entries(overrides.value).filter(([id]) => going.has(Number(id))));
  emit("confirm", props.games.filter((game) => going.has(game.id)), {
    ...(props.targetId ? { target_id: props.targetId } : {}),
    backup_saves: backupVisible.value && backup.value,
    remove_from_library: removeFromLibrary.value,
    root_overrides: rootOverrides,
  });
  close();
};
</script>

<template>
  <Teleport to="body">
    <div v-if="isOpen" class="fixed inset-0 z-[150] flex items-center justify-center p-4">
      <div class="absolute inset-0 bg-black/85" @click="close"></div>
      <section ref="dialog" role="dialog" aria-modal="true" aria-labelledby="uninstall-title" tabindex="-1" class="files-dialog w-full max-w-xl rounded-2xl relative overflow-hidden flex flex-col max-h-[calc(var(--app-vh)*0.9)] outline-none">
        <div class="px-6 pt-6 pb-4 overflow-y-auto min-h-0 space-y-4">
          <div class="flex gap-4">
            <span class="files-icon" aria-hidden="true"><IconAlertTriangle class="w-5 h-5" /></span>
            <div class="min-w-0 pt-1">
              <h3 id="uninstall-title" class="ui-dialog-title" style="color: var(--text-primary)">{{ single ? t("game.uninstall.title_game", { title: entries[0]?.title || games[0]?.title }) : !loading && goingCount && goingCount < entries.length ? t("game.uninstall.uninstall_of_games", { going_count: formatFixed(goingCount), number: formatFixed(entries.length) }) : t("game.uninstall.uninstall_games", { number: formatFixed(games.length) }) }}</h3>
              <p class="mt-1 text-sm" style="color: var(--text-secondary)">{{ t("game.uninstall.wlib_deletes_the_folders_shown") }}</p>
              <p v-if="hiddenNote" class="mt-1 text-xs font-medium" style="color: var(--text-secondary)">{{ hiddenNote }}</p>
            </div>
          </div>

          <p v-if="loading" class="text-sm" style="color: var(--text-muted)">{{ t("game.uninstall.checking_the_game_folders") }}</p>
          <ul v-else class="space-y-2" :aria-label="t('game.uninstall.games_to_uninstall')">
            <li v-for="entry in entries" :key="entry.game_id" class="files-row rounded-lg p-3" :class="{ 'files-row--skipped': planProblem(entry) }">
              <div class="flex items-start gap-2">
                <div class="min-w-0 flex-1">
                  <div v-if="!single || isHidden(entry.game_id) || planProblem(entry)" class="flex items-center gap-2 min-w-0">
                    <span v-if="!single || isHidden(entry.game_id)" class="files-title text-sm font-semibold truncate">{{ entry.title }}</span>
                    <span v-if="isHidden(entry.game_id)" class="files-hidden-badge shrink-0">{{ t("game.uninstall.hidden_by_filters") }}</span>
                    <span v-if="planProblem(entry)" class="files-skip-badge shrink-0">{{ t("game.uninstall.skipped") }}</span>
                  </div>
                  <div v-if="entry.root" class="files-path font-mono text-xs"><PathText :path="entry.root" /></div>
                  <div v-for="version in entry.versions" :key="version.target_id ?? version.root" class="files-path mt-1 text-xs">
                    {{ version.label }} · <PathText :path="version.root" />
                    <span v-if="version.saves_inside_root">{{ t("game.uninstall.saves_are_inside_this_folder") }}</span>
                  </div>
                  <div v-if="entry.in_use_warning" class="mt-1 text-xs" style="color: var(--warning-text)" role="note">{{ entry.in_use_warning }}</div>
                  <div v-if="entry.root && !planProblem(entry)" class="mt-1 text-xs" style="color: var(--text-muted)">
                    <template v-if="entry.saves_inside_root">{{ t("game.uninstall.saves_are_inside_this_folder") }}</template>
                    <template v-else-if="entry.saves_folder">{{ t("game.uninstall.saves_stay", { saves_folder: entry.saves_folder }) }}</template>
                    <template v-else>{{ t("game.uninstall.no_save_folder_found") }}</template>
                  </div>
                  <div v-if="planProblem(entry)" class="files-reason mt-1 text-xs" role="note">{{ planProblem(entry) }}</div>
                </div>
                <button v-if="entry.root && !entry.blocked_reason" type="button" class="ui-action-btn files-btn px-3 py-1.5 rounded-lg text-sm font-medium ui-hover-surface shrink-0" :aria-label="t('game.uninstall.change_the_folder', { title: entry.title })" @click="changeRoot(entry)">{{ t("game.uninstall.change") }}</button>
              </div>
            </li>
          </ul>

          <div class="space-y-2">
            <label v-if="backupVisible" class="flex items-center gap-2 text-sm" style="color: var(--text-primary)">
              <input v-model="backup" type="checkbox" />
              {{ t("game.uninstall.back_up_saves_first") }}
            </label>
            <label v-if="!targetId" class="flex items-center gap-2 text-sm" style="color: var(--text-primary)">
              <input v-model="removeFromLibrary" type="checkbox" />
              {{ t("game.uninstall.also_remove_from_library") }}
            </label>
            <p v-if="targetId" class="text-xs">{{ t("game.uninstall.default_version_stays_installed") }}</p>
            <p v-else class="text-xs" style="color: var(--text-muted)">{{ removeFromLibrary ? t("game.uninstall.game_leaves_the_library_save") : t("game.uninstall.game_stays_in_the_library") }}</p>
          </div>
        </div>
        <div data-toast-floor class="px-6 py-4 flex flex-wrap items-center justify-end gap-3" style="border-top: 1px solid var(--border); background: var(--bg-inset)">
          <span v-if="footerNote && !loading" class="mr-auto text-xs" style="color: var(--text-muted)">{{ footerNote }}</span>
          <span v-else-if="!single && goingCount < entries.length" class="mr-auto text-xs" style="color: var(--text-muted)">{{ t("game.uninstall.some_skipped", { going_count: formatFixed(entries.length - goingCount) }) }}</span>
          <button v-if="canCheckAgain(entries)" type="button" class="ui-action-btn files-btn px-3 py-1.5 rounded-lg text-sm font-medium ui-hover-surface" :disabled="loading" @click="plan()">{{ t("game.uninstall.check_again") }}</button>
          <button class="ui-cancel-btn files-cancel px-5 py-2.5 rounded-lg text-sm" @click="close">{{ t("common.button.cancel") }}</button>
          <button class="ui-danger-btn ui-btn-solid px-6 py-2.5 rounded-lg text-sm font-bold" :disabled="!!reason" :title="footerNote" @click="confirm">{{ confirmLabel("uninstall", goingCount, hasInUseWarning(entries)) }}</button>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.files-dialog { background: var(--bg-surface); border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border)); box-shadow: var(--shadow-modal); }
.files-icon { display: inline-flex; align-items: center; justify-content: center; width: 2.5rem; height: 2.5rem; flex-shrink: 0; border-radius: var(--radius-full); background: var(--danger-bg); color: var(--danger-text); border: 1px solid var(--danger-border); }
.files-row { background: var(--bg-inset); border: 1px solid var(--border); }
.files-path { color: var(--text-secondary); }
.files-title { color: var(--text-primary); }
.files-row--skipped { background: transparent; border-style: dashed; }
.files-row--skipped .files-title, .files-row--skipped .files-path { color: var(--text-muted); }
.files-skip-badge, .files-hidden-badge { padding: 0.05rem 0.4rem; border-radius: var(--radius-sm); font-size: 0.75rem; font-weight: 600; color: var(--text-secondary); background: var(--bg-overlay); }
.files-reason { color: var(--danger-text); }
.files-btn { color: var(--text-primary); border: var(--button-border-width) solid var(--quiet-button-border, var(--border)); }
</style>
