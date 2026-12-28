<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { usePageHold } from "../composables/usePageResume";
import { useSettingsRowVisibility } from "../utils/settingsVisibility";
import { confirmAction } from "../utils/confirm";
import { computed, ref } from "vue";
import { api, type CompanionTool, type CompanionToolInput } from "../services/api";
import { useSettingsGroupLoad } from "../composables/useSettingsGroupLoad";
import { searchWords, t, tCountPlain } from "../i18n";
import { loadingSummary } from "../utils/settingsSummary";
import PathText from "./PathText.vue";
import SettingsGroup from "./settings/SettingsGroup.vue";
import SettingsHelpLink from "./settings/SettingsHelpLink.vue";

const settingsRowVisible = useSettingsRowVisibility();

const tools = ref<CompanionTool[]>([]);
const draft = ref<CompanionToolInput | null>(null);
const error = ref("");
const busy = ref(false);
const edit = (tool?: CompanionTool) => {
  error.value = "";
  draft.value = tool ? { ...tool } : { name: "", kind: "wine", path: "", arguments: "", show_on_all_games: true, sort_order: tools.value.length };
};
const load = async () => {
  const result = await api.listCompanionTools();
  if (!result.success) throw new Error(result.error || t("settings.custom_tools.could_not_load_custom_tools"));
  tools.value = result.tools || [];
};
const save = async () => {
  if (!draft.value || busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    const result = await api.saveCompanionTool({ ...draft.value });
    if (!result.success) throw new Error(result.error || t("settings.custom_tools.could_not_save_tool"));
    draft.value = null;
    await load();
  } catch (cause) { error.value = String(cause instanceof Error ? cause.message : cause); }
  finally { busy.value = false; }
};
const remove = async (tool: CompanionTool) => {
  if (!(await confirmAction({ title: t("settings.custom_tools.remove.title"), message: t("settings.custom_tools.remove.message", { tool: tool.name }), confirmLabel: t("common.button.delete"), danger: true }))) return;
  busy.value = true;
  error.value = "";
  try {
    const result = await api.deleteCompanionTool(tool.id);
    if (!result.success) throw new Error(result.error || t("settings.custom_tools.could_not_delete_tool"));
    if (draft.value?.id === tool.id) draft.value = null;
    await load();
  } catch (cause) { error.value = String(cause instanceof Error ? cause.message : cause); }
  finally { busy.value = false; }
};
const browse = async () => {
  if (!draft.value) return;
  try {
    const path = await api.browseRunnerFile(draft.value.path);
    if (path && draft.value) draft.value.path = path;
  } catch (cause) { error.value = String(cause instanceof Error ? cause.message : cause); }
};
const { loaded, failed } = useSettingsGroupLoad("settings.custom_tools.title", load);
const summary = computed(() => loadingSummary(loaded.value, failed.value)
  ?? { text: draft.value ? t("settings.custom_tools.editing_tool") : !tools.value.length ? t("settings.custom_tools.no_tools") : tCountPlain("settings.custom_tools.tools", tools.value.length), attention: false });

usePageHold(() => (draft.value || busy.value ? "a tool is being edited" : ""));
</script>

<template>
  <SettingsGroup id="custom-tools" :title="t('settings.custom_tools.title')" :data-keywords="searchWords('', 'settings.custom_tools.title')" :summary="summary.text" :attention="summary.attention" class="companion-settings"
    :description="t('settings.custom_tools.description')">
    <template #actions>
      <span class="flex items-center gap-3 shrink-0">
        <SettingsHelpLink page="Launching-Games" anchor="custom-tools" />
        <button type="button" class="ui-card-btn shrink-0" :disabled="busy" @click="edit()">{{ t("settings.custom_tools.add_tool") }}</button>
      </span>
    </template>
    <p data-settings-row="custom-tools-static-0" data-settings-bound v-show="settingsRowVisible('custom-tools-static-0')" v-if="!tools.length" class="help text-xs">{{ loaded ? t("settings.custom_tools.no_custom_tools_yet") : failed ? t("settings.custom_tools.could_not_load_your_tools") : t("settings.custom_tools.checking") }}</p>
    <ul data-settings-row="custom-tools-static-1" data-settings-bound v-show="settingsRowVisible('custom-tools-static-1')" v-if="tools.length" class="space-y-2">
      <li v-for="tool in tools" :key="tool.id" class="ui-card-row settings-list-item">
        <div class="settings-list-name">
          <p class="font-medium">{{ tool.name }} <span class="help text-xs capitalize">{{ tool.kind }}</span></p>
          <p class="help text-xs font-mono"><template v-if="tool.kind === 'command'">{{ tool.arguments }}</template><PathText v-else :path="tool.path" /></p>
          <p class="help text-xs">{{ tool.show_on_all_games ? t("settings.custom_tools.shown_on_all_games") : t("settings.custom_tools.opt_in_per_game") }}</p>
        </div>
        <div class="settings-list-actions">
          <button type="button" class="ui-card-btn" :aria-label="t('settings.custom_tools.edit', { tool: tool.name })" :disabled="busy" @click="edit(tool)">{{ t("common.button.edit") }}</button>
          <button type="button" class="ui-card-btn ui-card-btn--danger" :aria-label="t('settings.custom_tools.delete', { tool: tool.name })" :disabled="busy" @click="remove(tool)">{{ t("common.button.delete") }}</button>
        </div>
      </li>
    </ul>
    <form data-settings-row="custom-tools-static-2" data-settings-bound v-show="settingsRowVisible('custom-tools-static-2')" v-if="draft" class="ui-card-row space-y-3" @submit.prevent="save">
      <h5 class="text-sm font-medium">{{ draft.id ? t("settings.custom_tools.edit_tool") : t("settings.custom_tools.add_tool") }}</h5>
      <fieldset :disabled="busy" class="space-y-3">
        <label class="settings-field-label">{{ t("settings.custom_tools.name") }}<input v-model="draft.name" class="settings-input mt-1 w-full" required /></label>
        <label class="settings-field-label">{{ t("settings.custom_tools.kind") }}
          <select v-model="draft.kind" class="settings-input mt-1 w-full"><option value="wine">Wine</option><option value="native">{{ t("settings.custom_tools.native") }}</option><option value="command">{{ t("settings.custom_tools.command") }}</option></select>
        </label>
        <div v-if="draft.kind !== 'command'">
          <label for="companion-tool-path" class="settings-field-label mb-1">{{ t("settings.custom_tools.executable_path") }}</label>
          <div class="settings-field-line"><input id="companion-tool-path" v-model="draft.path" class="settings-input" required /><button type="button" class="ui-card-btn" :aria-label="t('settings.custom_tools.browse_for_the_tool_program')" @click="browse">{{ t("common.button.browse") }}</button></div>
        </div>
        <label class="settings-field-label">{{ draft.kind === 'command' ? t("settings.custom_tools.command_line") : t("settings.custom_tools.arguments_optional") }}
          <input v-model="draft.arguments" class="settings-input mt-1 w-full font-mono" :required="draft.kind === 'command'" aria-describedby="companion-arguments-help" />
        </label>
        <p id="companion-arguments-help" class="help text-xs">{{ t("settings.custom_tools.use_game_dir_and_game") }}</p>
        <label class="settings-switch-line text-sm"><span>{{ t("settings.custom_tools.show_on_all_games") }}</span><span class="relative inline-flex shrink-0"><input v-model="draft.show_on_all_games" type="checkbox" role="switch" class="sr-only peer" /><span class="ui-toggle"></span></span></label>
        <div class="flex gap-2"><button type="submit" class="ui-card-btn ui-card-btn--primary">{{ busy ? t("settings.custom_tools.saving") : t("settings.custom_tools.save_tool") }}</button><button type="button" class="ui-card-btn" :aria-label="t('settings.custom_tools.cancel_custom_tool')" @click="draft = null; error = ''">{{ t("common.button.cancel") }}</button></div>
      </fieldset>
    </form>
    <p data-settings-row="custom-tools-static-3" data-settings-bound v-show="settingsRowVisible('custom-tools-static-3')" v-if="error" role="alert" class="text-sm" style="color: var(--danger-text)">{{ error }}</p>
  </SettingsGroup>
</template>

<style scoped>
.companion-settings { color: var(--text-primary); }
.help { color: var(--text-muted); }
</style>
