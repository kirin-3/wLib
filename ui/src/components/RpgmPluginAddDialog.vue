<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, onBeforeUnmount, ref, useTemplateRef, watch } from "vue";
import { IconAlertTriangle, IconFileCode, IconLoader2, IconPuzzle, IconTrash } from "@tabler/icons-vue";
import { t } from "../i18n";
import {
  api,
  type RpgmPluginInspectResponse,
  type RpgmPluginSource,
  type RpgmPluginsShelf,
  type RpgmPluginsState,
  type RpgmShelfPlugin,
} from "../services/api";
import { confirmAction } from "../utils/confirm";
import { useModalKeyboard } from "../utils/modalKeyboard";
import {
  PLUGIN_CODE_NOTICE,
  PLUGIN_SAVE_WARNING,
  previewBlockerText,
  previewSettingsText,
  previewTargetLabel,
  previewWarningText,
  shelfReplaceMessage,
} from "../utils/rpgmPlugins";
import { notify, notifyError } from "../utils/toast";
import TText from "./TText.vue";

const props = defineProps<{
  open: boolean;
  gameId: number;
  revision: string;
  shelf: RpgmPluginsShelf;
}>();

const emit = defineEmits<{
  close: [];
  added: [state: RpgmPluginsState];
  "shelf-changed": [shelf: RpgmPluginsShelf];
  stale: [];
}>();

const dialog = useTemplateRef<HTMLElement>("dialog");
const chooseFileBtn = useTemplateRef<HTMLButtonElement>("chooseFileBtn");

const source = ref<RpgmPluginSource | null>(null);
const preview = ref<RpgmPluginInspectResponse | null>(null);
const nameInput = ref("");
const inspecting = ref(false);
const inspectError = ref("");
const adding = ref(false);
const deletingName = ref("");
let inspectRequestId = 0;
let nameTimer: ReturnType<typeof setTimeout> | null = null;

const clearTimer = (): void => {
  if (nameTimer !== null) {
    clearTimeout(nameTimer);
    nameTimer = null;
  }
};

const resetState = (): void => {
  clearTimer();
  inspectRequestId++;
  source.value = null;
  preview.value = null;
  nameInput.value = "";
  inspecting.value = false;
  inspectError.value = "";
  adding.value = false;
  deletingName.value = "";
};

const close = (): void => {
  if (adding.value) return;
  emit("close");
};

useModalKeyboard(dialog, () => props.open, close, () => chooseFileBtn.value);

watch(
  () => [props.open, props.gameId] as const,
  ([open]) => {
    if (!open) resetState();
  },
);

onBeforeUnmount(() => {
  clearTimer();
  inspectRequestId++;
});

const selectedShelfName = computed(() => (source.value && "shelf" in source.value ? source.value.shelf : ""));
const selectedPath = computed(() => (source.value && "path" in source.value ? source.value.path : ""));

const runInspect = async (
  targetSource: RpgmPluginSource,
  explicitName: string | null,
): Promise<RpgmPluginInspectResponse | null> => {
  const req = ++inspectRequestId;
  inspecting.value = true;
  inspectError.value = "";
  try {
    const result = await api.inspectRpgmPlugin(props.gameId, targetSource, explicitName);
    if (req !== inspectRequestId || !props.open) return null;
    if (result.success === false) {
      preview.value = null;
      inspectError.value = result.error || t("tools.plugins.could_not_read_this_plugin");
      return null;
    }
    preview.value = result;
    if (explicitName === null) {
      nameInput.value = result.name ?? "";
    }
    return result;
  } catch (error) {
    if (req !== inspectRequestId || !props.open) return null;
    preview.value = null;
    inspectError.value = error instanceof Error ? error.message : String(error);
    return null;
  } finally {
    if (req === inspectRequestId) inspecting.value = false;
  }
};

const pickFile = async (): Promise<void> => {
  if (adding.value) return;
  try {
    const picked = await api.browseRpgmPluginFile();
    if (!picked || !props.open) return;
    clearTimer();
    const nextSource: RpgmPluginSource = { path: picked };
    source.value = nextSource;
    await runInspect(nextSource, null);
  } catch (error) {
    notifyError(error instanceof Error ? error.message : String(error));
  }
};

const pickShelf = async (plugin: RpgmShelfPlugin): Promise<void> => {
  if (adding.value) return;
  clearTimer();
  const nextSource: RpgmPluginSource = { shelf: plugin.name };
  source.value = nextSource;
  await runInspect(nextSource, null);
};

const onNameInput = (): void => {
  if (!source.value) return;
  clearTimer();
  const currentSource = source.value;
  const typed = nameInput.value;
  nameTimer = setTimeout(() => {
    void runInspect(currentSource, typed);
  }, 120);
};

const deleteShelfItem = async (plugin: RpgmShelfPlugin): Promise<void> => {
  if (adding.value || deletingName.value) return;
  const confirmed = await confirmAction({
    title: t("tools.plugins.delete_shelf_item.title", { plugin: plugin.name }),
    message: t("tools.plugins.delete_shelf_item.message", { plugin: plugin.name }),
    confirmLabel: t("common.button.delete"),
    danger: true,
  });
  if (!confirmed || !props.open) return;
  deletingName.value = plugin.name;
  try {
    const res = await api.deleteShelfRpgmPlugin(plugin.name);
    if (!props.open) return;
    if (res.success === false) {
      notifyError(res.error || t("tools.plugins.could_not_delete_plugin"));
      return;
    }
    if (res.shelf) emit("shelf-changed", res.shelf);
    if (selectedShelfName.value.toLowerCase() === plugin.name.toLowerCase()) {
      clearTimer();
      source.value = null;
      preview.value = null;
      nameInput.value = "";
      inspectError.value = "";
    }
    notify(t("tools.plugins.deleted_from_the_plugin_shelf", { plugin: plugin.name }), "success");
  } catch (error) {
    notifyError(error instanceof Error ? error.message : String(error));
  } finally {
    deletingName.value = "";
  }
};

const canSubmit = computed(() => {
  if (adding.value || inspecting.value || !source.value || !preview.value) return false;
  if (!preview.value.can_add) return false;
  return nameInput.value === (preview.value.name ?? "");
});

const submit = async (): Promise<void> => {
  if (adding.value || !source.value) return;
  clearTimer();
  let currentPreview = preview.value;
  if (!currentPreview || nameInput.value !== (currentPreview.name ?? "")) {
    currentPreview = await runInspect(source.value, nameInput.value);
  }
  if (!currentPreview || !currentPreview.can_add || !source.value) return;

  let replaceShelf = false;
  if (currentPreview.shelf_conflict) {
    const ok = await confirmAction({
      title: t("tools.plugins.submit.title", { shelf_conflict: currentPreview.shelf_conflict.name }),
      message: shelfReplaceMessage(currentPreview.shelf_conflict),
      confirmLabel: t("tools.plugins.submit.confirm_button"),
    });
    if (!ok || !props.open) return;
    replaceShelf = true;
  }

  adding.value = true;
  try {
    // The card's revision: a list that changed since the card loaded is refused.
    const revision = props.revision;
    let res = await api.addRpgmPlugin(props.gameId, source.value, {
      name: currentPreview.name ?? nameInput.value,
      sha256: currentPreview.sha256 ?? "",
      revision,
      replace_shelf: replaceShelf,
    });
    if (!props.open) return;
    if (res.success === false && res.code === "shelf_conflict" && !replaceShelf) {
      adding.value = false;
      const ok = await confirmAction({
        title: t("tools.plugins.submit.replace_on_shelf", { name_input: currentPreview.name ?? nameInput.value }),
        message: shelfReplaceMessage({
          name: currentPreview.name ?? nameInput.value,
          sha256: "",
          size: 0,
        }),
        confirmLabel: t("tools.plugins.submit.confirm_button"),
      });
      if (!ok || !props.open || !source.value) return;
      adding.value = true;
      res = await api.addRpgmPlugin(props.gameId, source.value, {
        name: currentPreview.name ?? nameInput.value,
        sha256: currentPreview.sha256 ?? "",
        revision,
        replace_shelf: true,
      });
      if (!props.open) return;
    }
    if (res.success === false) {
      notifyError(res.error || t("tools.plugins.could_not_add_the_plugin"));
      if (res.code === "stale") {
        emit("stale");
        emit("close");
      } else if (res.code === "file_changed" && source.value) {
        await runInspect(source.value, nameInput.value);
      }
      return;
    }
    notify(t("tools.plugins.added", { name_input: currentPreview.name ?? nameInput.value }), "success");
    emit("added", res);
    emit("close");
  } catch (error) {
    if (props.open) notifyError(error instanceof Error ? error.message : String(error));
  } finally {
    adding.value = false;
  }
};
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="fixed inset-0 z-[150] flex items-center justify-center p-4">
      <div class="absolute inset-0 bg-black/85" @click="close"></div>
      <section
        ref="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="rpgm-plugin-add-title"
        tabindex="-1"
        class="plugin-add-dialog w-full max-w-lg rounded-2xl relative overflow-hidden flex flex-col max-h-[calc(var(--app-vh)*0.9)] outline-none"
        data-controller-scroll
      >
        <div class="px-6 pt-6 pb-5 overflow-y-auto min-h-0 space-y-4">
          <h3 id="rpgm-plugin-add-title" class="ui-dialog-title flex items-center gap-2" style="color: var(--text-primary)">
            <IconPuzzle class="w-5 h-5 shrink-0" aria-hidden="true" />
            {{ t("tools.plugins.add_plugin") }}
          </h3>

          <div class="space-y-3">
            <div class="flex items-center gap-3 flex-wrap">
              <button
                ref="chooseFileBtn"
                type="button"
                class="ui-card-btn inline-flex items-center gap-1.5"
                :disabled="adding"
                @click="pickFile"
              >
                <IconFileCode class="ui-action-icon" aria-hidden="true" />
                {{ t("tools.plugins.choose_a_js_file") }}
              </button>
              <span v-if="selectedPath" class="text-xs font-mono truncate max-w-full" style="color: var(--text-secondary)" :title="selectedPath">
                {{ selectedPath.split(/[/\\]/).pop() }}
              </span>
            </div>

            <div class="space-y-1.5">
              <p class="text-xs font-medium" style="color: var(--text-secondary)">{{ t("tools.plugins.plugin_shelf") }}</p>
              <p v-if="!shelf.available" role="alert" class="text-xs plugin-box plugin-box--warn">
                {{ t("tools.plugins.shelf_unavailable_because", { reason: shelf.reason || t("tools.plugins.shelf_not_readable") }) }}
              </p>
              <p v-else-if="!shelf.plugins.length" class="text-xs" style="color: var(--text-muted)">
                {{ t("tools.plugins.no_plugins_on_your_shelf") }}
              </p>
              <ul v-else class="shelf-list" :aria-label="t('tools.plugins.plugin_shelf')">
                <li
                  v-for="item in shelf.plugins"
                  :key="item.name"
                  class="shelf-row"
                  :class="{ 'shelf-row--active': selectedShelfName.toLowerCase() === item.name.toLowerCase() }"
                >
                  <button
                    type="button"
                    class="shelf-pick text-left flex-1 min-w-0"
                    :aria-label="t('tools.plugins.use_from_shelf', { item: item.name })"
                    :aria-pressed="selectedShelfName.toLowerCase() === item.name.toLowerCase()"
                    :disabled="adding"
                    @click="pickShelf(item)"
                  >
                    <span class="flex items-center gap-2 flex-wrap">
                      <span class="text-sm font-mono truncate" style="color: var(--text-primary)">{{ item.name }}</span>
                      <span
                        v-if="item.targets.length"
                        class="text-xs px-1.5 py-0.5 rounded-sm"
                        style="background: var(--bg-overlay); color: var(--text-secondary)"
                      >
                        {{ item.targets.join(" / ") }}
                      </span>
                    </span>
                    <span v-if="item.description" class="block text-xs truncate mt-0.5" style="color: var(--text-muted)">
                      {{ item.description }}
                    </span>
                  </button>
                  <button
                    type="button"
                    class="ui-card-btn shrink-0 inline-flex items-center justify-center"
                    :aria-label="t('tools.plugins.delete_from_shelf', { item: item.name })"
                    :disabled="adding || deletingName === item.name"
                    @click="deleteShelfItem(item)"
                  >
                    <IconTrash class="ui-action-icon" aria-hidden="true" />
                  </button>
                </li>
              </ul>
            </div>
          </div>

          <p v-if="inspecting && !preview" role="status" class="text-xs flex items-center gap-2" style="color: var(--text-secondary)">
            <IconLoader2 class="ui-action-icon animate-spin" aria-hidden="true" />
            {{ t("tools.plugins.reading_plugin") }}
          </p>
          <p v-else-if="inspectError" role="alert" class="text-xs plugin-box plugin-box--danger">
            {{ inspectError }}
          </p>

          <div v-if="preview" class="space-y-3 pt-2" style="border-top: 1px solid var(--border)" data-testid="plugin-preview">
            <div class="space-y-1">
              <label for="rpgm-plugin-name" class="block text-xs font-medium" style="color: var(--text-secondary)">
                {{ t("tools.plugins.plugin_name") }}
              </label>
              <input
                id="rpgm-plugin-name"
                v-model="nameInput"
                type="text"
                class="settings-input w-full font-mono"
                :disabled="adding"
                @input="onNameInput"
              />
              <p
                v-if="preview.suggested_from_fixed && nameInput === preview.suggested_name"
                class="text-xs"
                style="color: var(--text-secondary)"
              >
                <TText name="tools.plugins.this_plugin_reads_its_settings" :values="{ suggested_name: preview.suggested_name, file_stem: preview.file_stem }"><template #code="{ text }"><code>{{ text }}</code></template><template #code2="{ text }"><code>{{ text }}</code></template></TText>
              </p>
            </div>

            <dl class="plugin-meta text-xs space-y-1">
              <div v-if="preview.description" class="flex gap-2">
                <dt class="shrink-0" style="color: var(--text-muted)">{{ t("tools.plugins.description") }}</dt>
                <dd class="min-w-0 break-words" style="color: var(--text-primary)">{{ preview.description }}</dd>
              </div>
              <div class="flex gap-2">
                <dt class="shrink-0" style="color: var(--text-muted)">{{ t("tools.plugins.declared_engine") }}</dt>
                <dd style="color: var(--text-primary)">{{ previewTargetLabel(preview.targets ?? []) }}</dd>
              </div>
              <div class="flex gap-2">
                <dt class="shrink-0" style="color: var(--text-muted)">{{ t("tools.plugins.settings_heading") }}</dt>
                <dd style="color: var(--text-primary)">{{ previewSettingsText(preview.param_count ?? 0) }}</dd>
              </div>
            </dl>

            <p v-if="preview.existing_identical" class="text-xs" style="color: var(--text-secondary)">
              <TText name="tools.plugins.identical_file_is_already"><template #code="{ text }"><code>{{ text }}</code></template></TText>
            </p>

            <div v-if="preview.blockers?.length" role="alert" class="plugin-box plugin-box--danger space-y-1 text-xs">
              <p v-for="(blocker, idx) in preview.blockers" :key="idx" class="break-words">
                {{ previewBlockerText(blocker) }}
              </p>
            </div>

            <div v-if="preview.warnings?.length" class="plugin-box plugin-box--warn space-y-1 text-xs">
              <p v-for="(warning, idx) in preview.warnings" :key="idx" class="flex items-start gap-1.5 break-words">
                <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
                <span>{{ previewWarningText(warning) }}</span>
              </p>
            </div>

            <p v-if="preview.shelf_conflict" class="plugin-box plugin-box--warn text-xs break-words">
              {{ shelfReplaceMessage(preview.shelf_conflict) }}
            </p>

            <p class="plugin-box plugin-box--info text-xs break-words">
              {{ PLUGIN_CODE_NOTICE }}
            </p>

            <p v-if="!preview.has_backup" class="plugin-box plugin-box--warn text-xs break-words">
              {{ PLUGIN_SAVE_WARNING }}
            </p>
          </div>
        </div>

        <div
          data-toast-floor
          class="px-6 py-4 flex justify-end gap-3 flex-wrap"
          style="border-top: 1px solid var(--border); background: var(--bg-inset)"
        >
          <button type="button" class="ui-card-btn" :disabled="adding" @click="close">{{ t("common.button.cancel") }}</button>
          <button
            type="button"
            class="ui-card-btn ui-card-btn--primary inline-flex items-center gap-1.5"
            :disabled="!canSubmit"
            data-controller-primary
            @click="submit"
          >
            <IconLoader2 v-if="adding" class="ui-action-icon animate-spin" aria-hidden="true" />
            {{ adding ? t("tools.plugins.adding") : t("tools.plugins.add_plugin") }}
          </button>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.plugin-add-dialog {
  background: var(--bg-surface);
  border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border));
  box-shadow: var(--shadow-modal);
}

.shelf-list {
  max-height: 11rem;
  overflow-y: auto;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
}

.shelf-row {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  padding: 0.4rem 0.5rem;
}

.shelf-row + .shelf-row {
  border-top: 1px solid var(--border);
}

.shelf-row--active {
  background: var(--bg-overlay);
}

.shelf-pick {
  padding: 0.2rem 0.35rem;
  border-radius: var(--radius-md);
}

.shelf-pick:hover {
  background: var(--bg-overlay);
}

.plugin-meta {
  background: var(--bg-raised);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 0.6rem 0.75rem;
}

.plugin-box {
  border-radius: var(--radius-lg);
  padding: 0.55rem 0.75rem;
  border: 1px solid var(--border);
}

.plugin-box--info {
  background: var(--bg-raised);
  color: var(--text-secondary);
}

.plugin-box--warn {
  background: var(--bg-raised);
  border-color: var(--warning-border, var(--border));
  color: var(--warning-text);
}

.plugin-box--danger {
  background: var(--danger-bg);
  border-color: var(--danger-border);
  color: var(--danger-text);
}

code {
  font-family: var(--font-data);
  font-size: 0.75rem;
}
</style>
