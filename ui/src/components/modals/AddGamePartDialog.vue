<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Names an executable that becomes a part (season, episode) of a library game. -->
<script setup lang="ts">
import { computed, nextTick, ref, useTemplateRef, watch } from "vue";
import { api } from "../../services/api";
import { gamesStore } from "../../composables/useGamesStore";
import { t } from "../../i18n";
import { closeGamePartOffer, gamePartOffer } from "../../utils/gamePartOffer";
import { isInstalled } from "../../utils/libraryGames";
import { useModalKeyboard } from "../../utils/modalKeyboard";

const offer = gamePartOffer;
const dialog = useTemplateRef<HTMLElement>("dialog");
const nameInput = useTemplateRef<HTMLInputElement>("nameInput");
const installedInput = useTemplateRef<HTMLInputElement>("installedInput");
const name = ref("");
const installedName = ref("");
const version = ref("");
const error = ref("");
const saving = ref(false);
/** The game's default target has no name yet. */
const asksInstalledName = ref(false);

const game = computed(() => gamesStore.games.value.find((entry) => entry.id === offer.value?.gameId));
const becomesDefault = computed(() => !!game.value && !isInstalled(game.value));
const ready = computed(() => !!name.value.trim() && (!asksInstalledName.value || !!installedName.value.trim()) && !saving.value);

const cancel = () => { if (!saving.value) closeGamePartOffer(null); };
useModalKeyboard(dialog, () => offer.value !== null, cancel);

watch(offer, async (next) => {
  if (!next) return;
  name.value = installedName.value = error.value = "";
  version.value = next.version ?? "";
  saving.value = false;
  asksInstalledName.value = !!game.value && isInstalled(game.value) && !game.value.default_target_label?.trim();
  await nextTick();
  nameInput.value?.focus();
});

const save = async () => {
  const current = offer.value;
  if (!current || !ready.value) return;
  saving.value = true;
  error.value = "";
  try {
    const partName = name.value.trim();
    const result = await api.addGamePart(current.gameId, {
      name: partName,
      exe_path: current.exePath,
      version: version.value.trim(),
      ...(asksInstalledName.value ? { installed_name: installedName.value.trim() } : {}),
    });
    if (offer.value !== current) return;
    if (result?.success) {
      closeGamePartOffer(partName);
      return;
    }
    error.value = result?.error || t("add.part.could_not_add_the_part");
    if (result?.error_code === "installed_name_required") {
      asksInstalledName.value = true;
      installedName.value ||= result.installed_name ?? "";
      await nextTick();
      installedInput.value?.focus();
    }
  } catch (cause) {
    console.error("Could not add a part", cause);
    error.value = t("add.part.could_not_add_the_part_try");
  } finally {
    saving.value = false;
  }
};
</script>

<template>
  <Teleport to="body">
    <div v-if="offer" class="fixed inset-0 z-[150] flex items-center justify-center p-4">
      <div class="absolute inset-0 bg-black/85" @click="cancel"></div>
      <form
        ref="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="add-part-title"
        aria-describedby="add-part-text"
        tabindex="-1"
        class="part-dialog w-full max-w-lg rounded-2xl relative overflow-hidden flex flex-col max-h-[calc(var(--app-vh)*0.9)] outline-none"
        @submit.prevent="save"
      >
        <div class="px-6 pt-6 pb-5 space-y-4 overflow-y-auto min-h-0">
          <div>
            <h3 id="add-part-title" class="ui-dialog-title" style="color: var(--text-primary)">{{ t("add.part.add_as_a_part", { title: offer.title }) }}</h3>
            <p id="add-part-text" class="mt-2 text-sm" style="color: var(--text-secondary)">
              {{ becomesDefault ? t("add.part.this_game_has_no_file") : t("add.part.launch_menu_of_the_game") }}
            </p>
            <p class="mt-2 text-xs font-mono break-all" style="color: var(--text-muted)">{{ offer.exePath }}</p>
          </div>
          <label class="block">
            <span class="settings-field-label">{{ t("add.part.name_of_this_part") }}</span>
            <input id="add-part-name" ref="nameInput" v-model="name" type="text" class="settings-input w-full" :placeholder="t('add.part.season')" required :disabled="saving" aria-describedby="add-part-error" />
          </label>
          <label v-if="asksInstalledName" class="block">
            <span class="settings-field-label">{{ t("add.part.name_of_the_installed_part") }}</span>
            <input id="add-part-installed-name" ref="installedInput" v-model="installedName" type="text" class="settings-input w-full" :placeholder="t('add.part.season_placeholder')" required :disabled="saving" aria-describedby="add-part-error" />
          </label>
          <label class="block">
            <span class="settings-field-label">{{ t("add.part.version_optional") }}</span>
            <input id="add-part-version" v-model="version" type="text" class="settings-input w-full font-mono" :disabled="saving" />
          </label>
          <p id="add-part-error" class="text-sm" :class="{ 'sr-only': !error }" style="color: var(--error-text)" role="alert">{{ error }}</p>
        </div>
        <div data-toast-floor class="px-6 py-4 flex justify-end gap-3" style="border-top: 1px solid var(--border); background: var(--bg-inset)">
          <button type="button" class="ui-cancel-btn px-5 py-2.5 rounded-lg text-sm" :disabled="saving" @click="cancel">{{ t("common.button.cancel") }}</button>
          <button type="submit" class="ui-btn-solid px-6 py-2.5 rounded-lg text-sm font-bold disabled:cursor-not-allowed" style="background: var(--brand); color: var(--on-brand); box-shadow: var(--shadow-brand)" :disabled="!ready">
            {{ saving ? t("add.part.adding") : t("add.part.add_part") }}
          </button>
        </div>
      </form>
    </div>
  </Teleport>
</template>

<style scoped>
.part-dialog {
  background: var(--bg-surface);
  border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border));
  box-shadow: var(--shadow-modal);
}
</style>
