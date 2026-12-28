<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { IconFolderOpen } from "@tabler/icons-vue";
import { t } from "../i18n";
import TText from "./TText.vue";

const props = withDefaults(
  defineProps<{
    chromeDirectory: string;
    firefoxFile: string;
    compact?: boolean;
    showOpenButton?: boolean;
  }>(),
  {
    compact: false,
    showOpenButton: false,
  },
);

const emit = defineEmits<{
  openFolder: [];
}>();
</script>

<template>
  <div v-if="props.compact" class="ext-install-compact">
    <div class="ext-install-grid">
      <div class="ext-install-card">
        <div class="ext-install-head">
          <span class="ext-badge ext-badge--chromium">{{ t("extension.install.chrome_chromium_edge") }}</span>
        </div>
        <ol class="ext-install-list">
          <li>
            <TText name="extension.install.open_chrome_extensions_and_turn"><template #code="{ text }"><code class="ext-code">{{ text }}</code></template><template #strong="{ text }"><strong class="ext-strong">{{ text }}</strong></template></TText>
          </li>
          <li>
            <TText name="extension.install.click_load_unpacked_and_pick" :values="{ chrome_directory: props.chromeDirectory }"><template #strong="{ text }"><strong class="ext-strong">{{ text }}</strong></template><template #code="{ text }"><code class="ext-code ext-code--path">{{ text }}</code></template></TText>
          </li>
          <li>
            {{ t("extension.install.open_an_f95zone_page") }}
          </li>
        </ol>
      </div>

      <div class="ext-install-card">
        <div class="ext-install-head">
          <span class="ext-badge ext-badge--firefox">{{ t("extension.install.firefox") }}</span>
        </div>
        <ol class="ext-install-list">
          <li>
            <TText name="extension.install.open_add_ons_and_themes"><template #strong="{ text }"><strong class="ext-strong">{{ text }}</strong></template></TText>
          </li>
          <li>
            <TText name="extension.install.choose_install_add" :values="{ firefox_file: props.firefoxFile }"><template #strong="{ text }"><strong class="ext-strong">{{ text }}</strong></template><template #code="{ text }"><code class="ext-code ext-code--path">{{ text }}</code></template></TText>
          </li>
          <li>
            {{ t("extension.install.confirm_the_install_and_allow") }}
          </li>
        </ol>
      </div>
    </div>

    <!-- One folder holds both browsers' files, so one button serves both cards. -->
    <div v-if="props.showOpenButton" class="ext-folder-row">
      <button
        type="button"
        class="ui-card-btn ext-folder-btn"
        @click="emit('openFolder')"
      >
        <IconFolderOpen class="w-4 h-4 shrink-0" aria-hidden="true" />
        {{ t("extension.install.open_extension_folder") }}
      </button>
      <span class="ext-folder-hint">{{ t("extension.install.it_has_the_files") }}</span>
    </div>
  </div>

  <div v-else>
    <!-- Chrome / Chromium -->
    <div class="mb-6">
      <h4
        class="text-sm font-bold mb-3 flex items-center gap-2"
        style="color: var(--text-primary)"
      >
        <span
          class="bg-blue-600/20 text-blue-400 px-2 py-0.5 rounded-sm text-xs font-bold"
          >{{ t("extension.install.chrome_chromium_edge") }}</span
        >
      </h4>
      <ol
        class="space-y-2 text-sm list-decimal list-inside"
        style="color: var(--text-secondary)"
      >
        <li>
          <TText name="extension.install.open_chrome_extensions"><template #code="{ text }"><code class="ext-code text-blue-400">{{ text }}</code></template></TText>
        </li>
        <li>
          <TText name="extension.install.enable_developer_mode"><template #strong="{ text }"><span class="font-medium" style="color: var(--text-primary)">{{ text }}</span></template></TText>
        </li>
        <li>
          <TText name="extension.install.click_load_unpacked"><template #strong="{ text }"><span class="font-medium" style="color: var(--text-primary)">{{ text }}</span></template></TText>
        </li>
        <li>
          <TText name="extension.install.select_the_folder" :values="{ chrome_directory: props.chromeDirectory }"><template #code="{ text }"><code class="ext-code text-blue-400">{{ text }}</code></template></TText>
        </li>
        <li>{{ t("extension.install.wlib_extension_icon_should_appear") }}</li>
      </ol>
      <p class="text-xs mt-3 italic" style="color: var(--text-muted)">
        {{ t("extension.install.note_the_extension_reloads_itself") }}
      </p>
    </div>

    <!-- Firefox -->
    <div>
      <h4
        class="text-sm font-bold mb-3 flex items-center gap-2"
        style="color: var(--text-primary)"
      >
        <span
          class="bg-orange-600/20 text-orange-400 px-2 py-0.5 rounded-sm text-xs font-bold"
          >{{ t("extension.install.firefox") }}</span
        >
      </h4>
      <ol
        class="space-y-2 text-sm list-decimal list-inside"
        style="color: var(--text-secondary)"
      >
        <li>
          <TText name="extension.install.open_firefox_add_ons"><template #strong="{ text }"><span class="font-medium" style="color: var(--text-primary)">{{ text }}</span></template></TText>
        </li>
        <li>
          <TText name="extension.install.choose_install_from_file"><template #strong="{ text }"><span class="font-medium" style="color: var(--text-primary)">{{ text }}</span></template></TText>
        </li>
        <li>
          <TText name="extension.install.select_directly" :values="{ firefox_file: props.firefoxFile }"><template #code="{ text }"><code class="ext-code text-orange-400">{{ text }}</code></template></TText>
        </li>
        <li>{{ t("extension.install.confirm_the_installation_when_firefox") }}</li>
      </ol>
      <p class="text-xs mt-3 italic" style="color: var(--text-muted)">
        {{ t("extension.install.note_firefox_updates_the_add") }}
      </p>
    </div>
  </div>
</template>

<style scoped>
.ext-install-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.875rem;
}

@media (max-width: 44rem) {
  .ext-install-grid {
    grid-template-columns: 1fr;
  }
}

.ext-install-card {
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-xl);
  padding: 1rem;
}

.ext-install-head {
  display: flex;
  align-items: center;
  gap: 0.5rem;
}

.ext-badge {
  display: inline-flex;
  align-items: center;
  padding: 0.2rem 0.55rem;
  border-radius: var(--radius-md);
  font-size: 0.75rem;
  font-weight: 700;
  border: 1px solid transparent;
}

.ext-badge--chromium {
  background: var(--tag-blue-bg);
  color: var(--tag-blue-text);
  border-color: var(--tag-blue-border);
}

.ext-badge--firefox {
  background: var(--tag-orange-bg);
  color: var(--tag-orange-text);
  border-color: var(--tag-orange-border);
}

.ext-install-list {
  margin: 0;
  padding-left: 1.15rem;
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  font-size: 0.8125rem;
  line-height: 1.45;
  color: var(--text-secondary);
  list-style: decimal;
}

.ext-strong {
  color: var(--text-primary);
  font-weight: 600;
}

.ext-code {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  padding: 0.125rem 0.375rem;
  border-radius: var(--radius-sm);
  font-size: 0.75rem;
  color: var(--text-primary);
}

.ext-code--path {
  overflow-wrap: anywhere;
  word-break: break-word;
}

.ext-install-compact {
  display: flex;
  flex-direction: column;
  gap: 0.875rem;
}

.ext-folder-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.5rem 0.75rem;
}

.ext-folder-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
}

.ext-folder-hint {
  font-size: 0.8125rem;
  line-height: 1.45;
  color: var(--text-secondary);
}
</style>
