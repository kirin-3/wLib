<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Settings → Appearance: the language of wLib, and "Try a translation file". The
     backend gives no languages while they are hidden (core/i18n.py); then neither row
     is in the page, so the search does not find them. -->
<script setup lang="ts">
import { computed, nextTick, ref, useTemplateRef, watch } from "vue";
import { useSaveStatus } from "../../composables/useSaveStatus";
import { useSettingsGroupLoad } from "../../composables/useSettingsGroupLoad";
import { useKeptValue, usePageHold } from "../../composables/usePageResume";
import { formatNumber, pageLanguage, searchWords, t, tCount } from "../../i18n";
import { readAddress } from "../../i18n/start";
import { api, type PageLanguage, type TranslationFile, type TranslationFileResponse } from "../../services/api";
import { changePageLanguage } from "../../utils/languageChange";
import { currentPageState, pageBlocker, resumeKnown } from "../../utils/pageResume";
import { focusIfLost } from "../../utils/removalFocus";
import { repeatChange } from "../../utils/saveError";
import { useSettingsRowVisibility } from "../../utils/settingsVisibility";
import { errorReason } from "../../utils/toast";
import PathText from "../PathText.vue";
import SettingRow from "./SettingRow.vue";

const settingsRowVisible = useSettingsRowVisibility();

const languages = ref<{ code: string; name: string }[]>([]);
const chosen = ref("");
const file = ref<TranslationFile | null>(null);

// --- a changed language -----------------------------------------------------

// This page never changes its own language, so what it showed at its start still holds.
const shown: PageLanguage = { language: pageLanguage(), from_file: readAddress(location.search).fromFile };
/** The control that had the focus when the page loaded again: the next page gives it back. */
const focused = ref("");
useKeptValue("settings.language.focus", focused);
const select = useTemplateRef<HTMLSelectElement>("select");
const chooseButton = useTemplateRef<HTMLButtonElement>("chooseButton");

const showNow = async (next: PageLanguage, newTexts: boolean, from: "language" | "file"): Promise<boolean> => {
  // The row must show that it is saved, or the page counts it as unsaved input.
  await nextTick();
  const change = await changePageLanguage(next, newTexts, {
    shown,
    blocker: pageBlocker,
    load: async () => {
      focused.value = from;
      const result = await api.loadPageAgain(currentPageState()).catch(() => null);
      return result?.success === true;
    },
    search: () => location.search,
    replaceSearch: (search) => history.replaceState(history.state, "", `${location.pathname}${search}${location.hash}`),
  });
  if (change === "later") focused.value = "";
  return change === "later";
};

// --- the language row -------------------------------------------------------

const languageStatus = useSaveStatus();
const languageWaits = ref(false);
const saveLanguage = async (event: Event) => {
  const value = (event.target as HTMLSelectElement).value;
  const previous = chosen.value;
  chosen.value = value;
  let next: PageLanguage | undefined;
  const saved = await languageStatus.run(async () => {
    const result = await api.saveSettings({ language: value });
    if (!result?.success) throw new Error(result?.error || t("settings.save_failed"));
    next = result.page_language;
  }, repeatChange(event, saveLanguage));
  if (!saved) chosen.value = previous;
  else if (next) languageWaits.value = await showNow(next, false, "language");
};

// --- the translation file ---------------------------------------------------

const working = ref(false);
const failure = ref("");
const fileWaits = ref(false);
usePageHold(() => (working.value ? "wLib reads a translation file" : "")); // i18n-ignore: only for the log

const changeFile = async (call: () => Promise<TranslationFileResponse>) => {
  if (working.value) return;
  working.value = true;
  failure.value = "";
  let next: PageLanguage | undefined;
  try {
    const result = await call();
    if (result.file !== undefined) file.value = result.file;
    if (result.success) next = result.page_language;
    // The answer of a failed "Load again" has the reason in its file too.
    else if (!result.cancelled && !result.file?.error) failure.value = errorReason(result.error);
  } catch (error) {
    failure.value = errorReason(error);
  } finally {
    working.value = false;
  }
  if (next) {
    languageWaits.value = false;
    fileWaits.value = await showNow(next, true, "file");
  }
};
const chooseFile = () => changeFile(() => api.chooseTranslationFile());
const loadAgain = () => changeFile(() => api.loadTranslationFileAgain());
const stop = async () => {
  await changeFile(() => api.stopTranslationFile());
  // The button that had the focus is gone.
  await focusIfLost(() => chooseButton.value);
};

const fileError = computed(() => {
  const { error, error_line: line } = file.value ?? { error: "", error_line: 0 };
  return error && line ? t("settings.translation_file.at_line", { line, problem: error }) : error;
});
const problems = computed(() => (file.value?.problems ?? []).map(({ line, name, message }) => (name
  ? t("settings.translation_file.at_line_of_text", { line, name, problem: message })
  : t("settings.translation_file.at_line", { line, problem: message }))));

const { loaded } = useSettingsGroupLoad("settings.language.label", async () => {
  const settings = await api.getSettings();
  if (!settings) throw new Error("Settings response was empty");
  const known = settings.languages ?? [];
  if (known.length) file.value = (await api.getTranslationFile()).file ?? null;
  languages.value = known;
  // A language that this wLib does not have counts as "Same as computer".
  chosen.value = known.some(({ code }) => code === settings.language) ? settings.language : "";
});
watch(loaded, async () => {
  await resumeKnown;
  const from = focused.value;
  focused.value = "";
  if (!from) return;
  const control = () => (from === "language" ? select.value : chooseButton.value);
  // The whole page is disabled until its own settings are there.
  for (let turn = 0; turn < 60 && control()?.matches(":disabled") !== false; turn++) await new Promise((resolve) => setTimeout(resolve, 50));
  await focusIfLost(control);
}, { flush: "post" });
</script>

<template>
  <template v-if="languages.length">
    <SettingRow
      data-settings-row="appearance-language" data-settings-bound
      :data-keywords="searchWords('settings.appearance_language.keywords', 'settings.language.label')"
      v-show="settingsRowVisible('appearance-language')"
      :label="t('settings.language.label')" control-id="settings-language" :help="t('settings.language.help')"
      :save-state="languageStatus.state.value" :save-error="languageStatus.error.value" :save-retry="languageStatus.retry.value"
    >
      <select
        id="settings-language" ref="select" class="settings-input w-full sm:w-auto" :value="chosen"
        :disabled="!loaded || working || !!file?.in_use || languageStatus.state.value === 'saving'" @change="saveLanguage"
      >
        <option value="">{{ t("settings.language.same_as_computer") }}</option>
        <option v-for="language in languages" :key="language.code" :value="language.code" :lang="language.code">{{ language.name }}</option>
      </select>
      <template v-if="languageWaits || file?.in_use" #after>
        <p class="language-note" role="status" data-testid="language-note">{{ file?.in_use ? t("settings.language.file_in_use") : t("settings.language.next_start") }}</p>
      </template>
    </SettingRow>

    <SettingRow
      data-settings-row="appearance-translation-file" data-settings-bound :data-keywords="searchWords('settings.appearance_translation_file.keywords', 'settings.translation_file.label')"
      v-show="settingsRowVisible('appearance-translation-file')" layout="stacked"
      :label="t('settings.translation_file.label')" :help="t('settings.translation_file.help')"
    >
      <template #actions>
        <div class="language-buttons">
          <button ref="chooseButton" type="button" class="ui-card-btn" :disabled="!loaded || working" data-testid="translation-choose" @click="chooseFile">{{ t("settings.translation_file.choose") }}</button>
          <template v-if="file">
            <button type="button" class="ui-card-btn" :disabled="working" data-testid="translation-load-again" @click="loadAgain">{{ t("settings.translation_file.load_again") }}</button>
            <button type="button" class="ui-card-btn" :disabled="working" data-testid="translation-stop" @click="stop">{{ t("settings.translation_file.stop") }}</button>
          </template>
        </div>
      </template>
      <div v-if="file || failure || fileWaits" class="language-file" data-testid="translation-file">
        <p v-if="failure" role="alert" class="language-error">{{ failure }}</p>
        <template v-if="file">
          <p class="language-path"><PathText :path="file.path" /></p>
          <p v-if="fileError" role="alert" class="language-error">{{ fileError }}</p>
          <p class="language-note" role="status">{{ file.in_use
            ? t("settings.translation_file.in_use", { language: file.language, translated: formatNumber(file.translated), total: formatNumber(file.total) })
            : t("settings.translation_file.not_in_use") }}</p>
        </template>
        <p v-if="fileWaits" class="language-note" role="status" data-testid="translation-waits">{{ file ? t("settings.translation_file.next_start") : t("settings.translation_file.next_start_without") }}</p>
        <template v-if="file && problems.length">
          <p class="language-note">{{ tCount("settings.translation_file.problems", file.problem_count) }}</p>
          <ul class="language-problems" data-testid="translation-problems">
            <li v-for="(problem, index) in problems" :key="index">{{ problem }}</li>
            <li v-if="file.problem_count > problems.length">{{ t("settings.translation_file.more_problems", { number: formatNumber(file.problem_count - problems.length) }) }}</li>
          </ul>
        </template>
      </div>
    </SettingRow>
  </template>
</template>

<style scoped>
.language-buttons { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 0.5rem; }
.language-file { display: grid; gap: 0.375rem; min-width: 0; font-size: 0.8125rem; line-height: 1.25rem; }
.language-path { color: var(--text-primary); }
.language-note { color: var(--text-secondary); font-size: 0.8125rem; line-height: 1.25rem; }
.language-error { color: var(--danger-text); }
.language-problems { display: grid; gap: 0.25rem; max-height: 16rem; margin: 0; padding-inline-start: 1.25rem; overflow-y: auto; list-style: disc; color: var(--text-secondary); overflow-wrap: anywhere; }
</style>
