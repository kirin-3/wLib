<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- How to install a missing optional tool: the command, Copy and Check again.
     GameMode, MangoHud and gamescope use it (Settings > Running games). -->
<script setup lang="ts">
import { ref, watch } from "vue";
import { t } from "../../i18n";
import type { ToolInstallHint } from "../../services/api";
import { copyText } from "../../utils/copyText";
import { notify, notifyError } from "../../utils/toast";

const props = defineProps<{
  name: string;
  /** undefined, or no command: wLib knows no package manager on this computer. */
  hint: ToolInstallHint | undefined;
  checking: boolean;
  /** The last check gave no answer (a toast says why), so it says nothing about the tool. */
  failed?: boolean;
}>();
const emit = defineEmits<{ check: [] }>();

const asked = ref(false);
const stillMissing = ref(false);
const check = () => {
  if (props.checking) return;
  asked.value = true;
  stillMissing.value = false;
  emit("check");
};
// This block goes away when the tool is found, so it only has to say that it was not.
watch(() => props.checking, (checking) => {
  if (checking || !asked.value) return;
  asked.value = false;
  stillMissing.value = !props.failed;
});
const copy = async () => {
  if (await copyText(props.hint?.command || "")) notify(t("settings.tools.install_command_copied"), "success");
  else notifyError(t("settings.tools.could_not_copy_the_install"));
};
</script>

<template>
  <div class="rounded-lg p-3 space-y-2 text-xs" style="background: var(--bg-raised); border: 1px solid var(--border); color: var(--text-secondary)">
    <template v-if="hint?.command">
      <p>{{ hint.nixos ? t("settings.tools.to_install_add", { name }) : t("settings.tools.install_with_this_command", { name }) }}</p>
      <code class="block break-all rounded-sm px-2 py-1" style="background: var(--bg-inset); color: var(--text-primary)">{{ hint.command }}</code>
    </template>
    <p v-else>{{ t("settings.tools.install_from_your_distributions_packages", { name }) }}</p>
    <div class="flex flex-wrap items-center gap-2">
      <button v-if="hint?.command" type="button" class="ui-card-btn" :aria-label="t('settings.tools.copy_command', { name })" @click="copy">{{ t("settings.tools.copy_command_button") }}</button>
      <!-- Not disabled while it checks: the button keeps the focus. -->
      <button type="button" class="ui-card-btn" :aria-disabled="checking || undefined" :aria-label="checking ? t('settings.tools.checking_name', { name }) : t('settings.tools.check_again_name', { name })" @click="check">
        {{ checking ? t("settings.tools.checking") : t("settings.tools.check_again") }}
      </button>
      <span role="status">{{ stillMissing ? t("settings.tools.was_not_found", { name }) : "" }}</span>
    </div>
  </div>
</template>
