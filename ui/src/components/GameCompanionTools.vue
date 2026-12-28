<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { ref, watch } from "vue";
import { t } from "../i18n";
import { api, type GameCompanionTool } from "../services/api";
import TText from "./TText.vue";
const props = defineProps<{ gameId: number }>();
// summary: the number of tools shown for this game, for the Integrations summary line.
const emit = defineEmits<{ settings: []; summary: [shown: number] }>();
const tools = ref<GameCompanionTool[]>([]);
const error = ref("");
const loading = ref(true);
const saving = ref(false);
let requestId = 0;
const load = async () => {
  const request = ++requestId;
  loading.value = true;
  error.value = "";
  try {
    const result = await api.getGameCompanionTools(props.gameId);
    if (request !== requestId) return;
    if (!result.success) throw new Error(result.error || t("tools.custom.could_not_load_custom_tools"));
    tools.value = result.tools || [];
    emit("summary", tools.value.filter((tool) => tool.visible).length);
  } catch (cause) { if (request === requestId) error.value = String(cause instanceof Error ? cause.message : cause); }
  finally { if (request === requestId) loading.value = false; }
};
const setOverride = async (tool: GameCompanionTool, visible: boolean | null, input?: HTMLInputElement) => {
  saving.value = true;
  error.value = "";
  try {
    const result = await api.setGameCompanionToolOverride(props.gameId, tool.id, visible);
    if (!result.success) throw new Error(result.error || t("tools.custom.could_not_save_tool_visibility"));
    await load();
  } catch (cause) {
    // tool.visible did not change, so Vue will not reset the checkbox itself.
    if (input) input.checked = tool.visible;
    error.value = String(cause instanceof Error ? cause.message : cause);
  }
  finally { saving.value = false; }
};
watch(() => props.gameId, () => { tools.value = []; void load(); }, { immediate: true });
</script>
<template>
  <!-- The parent draws the "Custom tools" heading (id game-custom-tools-heading). -->
  <div class="space-y-2" role="group" aria-labelledby="game-custom-tools-heading">
    <p v-if="loading" class="help text-xs">{{ t("tools.custom.loading_tools") }}</p>
    <p v-else-if="!tools.length && !error" class="help text-sm"><TText name="tools.custom.no_custom_tools_yet_open"><template #button="{ text }"><button type="button" class="underline" @click="emit('settings')">{{ text }}</button></template></TText></p>
    <fieldset :disabled="saving || loading" class="space-y-2">
      <div v-for="tool in tools" :key="tool.id" class="flex items-center gap-3 text-sm">
        <label class="flex flex-1 items-center gap-2"><input type="checkbox" :checked="tool.visible" @change="setOverride(tool, ($event.target as HTMLInputElement).checked, $event.target as HTMLInputElement)" />{{ tool.name }}</label>
        <span v-if="!tool.overridden" class="help text-xs">{{ t("tools.custom.default") }}</span>
        <button v-else type="button" class="underline text-xs" :aria-label="t('tools.custom.reset_to_default', { tool: tool.name })" @click="setOverride(tool, null)">{{ t("common.button.reset") }}</button>
      </div>
    </fieldset>
    <p v-if="error" role="alert" class="text-sm" style="color: var(--danger-text)">{{ error }}</p>
  </div>
</template>
<style scoped>
.help { color: var(--text-muted); }
</style>
