<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, ref, useTemplateRef, watch } from "vue";
import {
  IconAlertTriangle,
  IconExternalLink,
  IconLoader2,
  IconRefresh,
  IconX,
} from "@tabler/icons-vue";
import { t } from "../i18n";
import {
  api,
  type GameChangelogView,
  type GameRecord,
} from "../services/api";
import { useModalKeyboard } from "../utils/modalKeyboard";
import { isInstalled } from "../utils/libraryGames";
import { notifyError } from "../utils/toast";
import {
  changelogFailureMessage,
  changelogTarget,
} from "../utils/gameChangelog";
import GameChangelogText from "./GameChangelogText.vue";
import TText from "./TText.vue";

const props = defineProps<{
  game: GameRecord | null;
}>();

const emit = defineEmits<{
  close: [];
}>();

const dialog = useTemplateRef<HTMLElement>("dialog");
const loading = ref(false);
const loaded = ref(false);
const changelog = ref<GameChangelogView | null>(null);
const errorMessage = ref("");
const installedVersion = ref("");
const latestVersion = ref("");
const liveAnnouncement = ref("");

let requestCounter = 0;

const target = computed(() => (props.game ? changelogTarget(props.game) : null));

const openPageLabel = computed(() =>
  target.value ? t("updates.changelog.open", { page_label: target.value.pageLabel }) : "",
);

const close = () => {
  requestCounter++;
  loading.value = false;
  emit("close");
};

useModalKeyboard(dialog, () => !!props.game, close);

async function load() {
  const currentGame = props.game;
  const currentTarget = target.value;
  const currentRequest = ++requestCounter;

  loading.value = true;
  loaded.value = false;
  changelog.value = null;
  errorMessage.value = "";

  if (!currentGame || !currentTarget) {
    loading.value = false;
    loaded.value = true;
    errorMessage.value = t("updates.changelog.no_changelog_source_is_available");
    liveAnnouncement.value = errorMessage.value;
    return;
  }

  installedVersion.value = isInstalled(currentGame) ? (currentGame.version || "") : "";
  latestVersion.value = currentGame.latest_version || "";
  liveAnnouncement.value = t("updates.changelog.loading_changelog");

  try {
    const response = await api.getGameChangelog(currentGame.id, currentTarget.site);
    if (currentRequest !== requestCounter) return;
    if (typeof response.installed === "string") installedVersion.value = response.installed;
    if (typeof response.latest === "string") latestVersion.value = response.latest;
    if (!response.success) {
      const code = response.code || response.error_code || null;
      errorMessage.value = changelogFailureMessage(
        currentTarget.site,
        code,
        response.error,
      );
      liveAnnouncement.value = t("updates.changelog.could_not_load_changelog", { error_message: errorMessage.value });
      return;
    }
    changelog.value = response.changelog ?? null;
    loaded.value = true;
    liveAnnouncement.value = changelog.value
      ? t("updates.changelog.changelog_loaded")
      : t("updates.changelog.this_thread_has_no_changelog");
  } catch (err) {
    if (currentRequest !== requestCounter) return;
    const message = err instanceof Error ? err.message : String(err);
    errorMessage.value = changelogFailureMessage(currentTarget.site, null, message);
    liveAnnouncement.value = t("updates.changelog.could_not_load_changelog", { error_message: errorMessage.value });
  } finally {
    if (currentRequest === requestCounter) {
      loading.value = false;
    }
  }
}

watch(
  () => props.game?.id ?? null,
  (gameId) => {
    if (gameId !== null) {
      void load();
    } else {
      requestCounter++;
      loading.value = false;
      loaded.value = false;
      changelog.value = null;
      errorMessage.value = "";
          liveAnnouncement.value = "";
    }
  },
  { immediate: true },
);

// The button goes away while the text loads, so the dialog keeps the focus.
const retry = () => {
  dialog.value?.focus();
  void load();
};

const openThread = async () => {
  const url = target.value?.url;
  if (!url) return;
  try {
    const res = await api.openInBrowser(url);
    if (res && res.success === false) {
      notifyError(res.error || t("updates.changelog.could_not_open_page"));
    }
  } catch {
    notifyError(t("updates.changelog.could_not_open_page"));
  }
};
</script>

<template>
  <Teleport to="body">
    <div v-if="game" class="fixed inset-0 z-[150] flex items-center justify-center p-4">
      <div class="absolute inset-0 bg-black/85" @click="close"></div>
      <section
        ref="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="game-changelog-title"
        tabindex="-1"
        data-testid="changelog-dialog"
        class="changelog-dialog w-full max-w-2xl rounded-2xl relative overflow-hidden flex flex-col max-h-[calc(var(--app-vh)*0.88)] outline-none"
      >
        <div class="sr-only" role="status" aria-live="polite" data-testid="changelog-live">
          {{ liveAnnouncement }}
        </div>

        <header class="px-6 pt-5 pb-4 flex items-start justify-between gap-3 shrink-0" style="border-bottom: 1px solid var(--border)">
          <div class="min-w-0">
            <h3 id="game-changelog-title" class="ui-dialog-title" style="color: var(--text-primary)">{{ t("updates.changelog.changelog") }}</h3>
            <p class="mt-0.5 text-sm font-medium truncate" style="color: var(--text-primary)" data-testid="changelog-game-title">
              {{ game.title }}
            </p>
            <p class="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs" style="color: var(--text-secondary)" data-testid="changelog-meta">
              <span v-if="installedVersion && latestVersion" class="font-mono">
                {{ installedVersion }}
                <span aria-hidden="true">→</span>
                <span class="sr-only">{{ t("updates.changelog.to") }}</span>{{ " " }}
                <span class="font-semibold" style="color: var(--success-text)">{{ latestVersion }}</span>
              </span>
              <span v-else-if="latestVersion" class="font-mono">
                <TText name="updates.changelog.latest" :values="{ version: latestVersion }"><template #version="{ text }"><span class="font-semibold" style="color: var(--success-text)">{{ text }}</span></template></TText>
              </span>
              <span v-if="target" class="changelog-source-badge" data-testid="changelog-source">{{ target.siteName }}</span>
            </p>
          </div>
          <button
            type="button"
            class="dialog-close ui-icon-btn p-1.5 rounded-lg shrink-0"
            :aria-label="t('common.button.close')"
            :title="t('common.button.close')"
            @click="close"
          >
            <IconX class="w-5 h-5" aria-hidden="true" />
          </button>
        </header>

        <div
          class="changelog-body px-6 py-5 overflow-y-auto min-h-0 flex-1"
          tabindex="0"
          role="region"
          :aria-label="t('updates.changelog.changelog_text')"
          data-controller-scroll
          data-testid="changelog-body"
        >
          <div
            v-if="loading"
            class="flex items-center justify-center gap-3 py-10 text-sm"
            style="color: var(--text-muted)"
            data-testid="changelog-loading"
          >
            <IconLoader2 class="w-5 h-5 animate-spin" aria-hidden="true" />
            <span>{{ t("updates.changelog.loading_changelog") }}</span>
          </div>

          <div
            v-else-if="errorMessage"
            class="changelog-error"
            role="alert"
            data-testid="changelog-error"
          >
            <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
            <div class="flex-1 min-w-0 space-y-3">
              <p>{{ errorMessage }}</p>
              <div class="flex flex-wrap gap-2">
                <button type="button" class="ui-card-btn modal-btn" data-testid="changelog-retry" @click="retry">
                  <IconRefresh class="w-4 h-4" aria-hidden="true" />
                  {{ t("common.button.try_again") }}
                </button>
                <button
                  v-if="target?.url"
                  type="button"
                  class="ui-card-btn modal-btn"
                  data-testid="changelog-error-open-page"
                  @click="openThread"
                >
                  <IconExternalLink class="w-4 h-4" aria-hidden="true" />
                  {{ openPageLabel }}
                </button>
              </div>
            </div>
          </div>

          <div
            v-else-if="loaded && changelog === null"
            class="py-8 text-center space-y-3"
            data-testid="changelog-empty"
          >
            <p class="text-sm" style="color: var(--text-secondary)">{{ t("updates.changelog.this_thread_has_no_changelog") }}</p>
            <button
              v-if="target?.url"
              type="button"
              class="ui-card-btn modal-btn"
              data-testid="changelog-empty-open-page"
              @click="openThread"
            >
              <IconExternalLink class="w-4 h-4" aria-hidden="true" />
              {{ openPageLabel }}
            </button>
          </div>

          <GameChangelogText
            v-else-if="changelog"
            :changelog="changelog"
            :installed="installedVersion"
            :latest="latestVersion"
          />
        </div>

        <footer class="px-6 py-3 flex items-center gap-2 shrink-0" style="border-top: 1px solid var(--border); background: var(--bg-inset)">
          <!-- An error and an empty answer offer the page next to their text. -->
          <button
            v-if="target?.url && changelog"
            type="button"
            class="ui-card-btn modal-btn"
            data-testid="changelog-open-page"
            @click="openThread"
          >
            <IconExternalLink class="w-4 h-4" aria-hidden="true" />
            {{ openPageLabel }}
          </button>
          <button
            type="button"
            class="dialog-done ml-auto px-5 py-2 rounded-lg text-sm font-semibold"
            data-testid="changelog-close"
            @click="close"
          >
            {{ t("common.button.close") }}
          </button>
        </footer>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.changelog-dialog {
  background: var(--bg-surface);
  border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border));
  box-shadow: var(--shadow-modal);
}
.changelog-source-badge {
  color: var(--text-muted);
}
.changelog-body:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: -2px;
}
.changelog-error {
  display: flex;
  align-items: flex-start;
  gap: 0.625rem;
  padding: 0.875rem 1rem;
  border-radius: var(--radius-xl);
  font-size: 0.875rem;
  line-height: 1.5;
  background: var(--danger-bg);
  border: 1px solid var(--danger-border);
  color: var(--danger-text);
}
.modal-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  padding: 0.4375rem 0.75rem;
  font-size: 0.8125rem;
  font-weight: 500;
}
.dialog-done {
  color: var(--text-primary);
  background: var(--quiet-button-bg, var(--bg-raised));
  border: var(--button-border-width) solid var(--quiet-button-border, var(--border));
}
.dialog-done:hover {
  background: var(--quiet-button-hover-bg, var(--bg-overlay));
  border-color: var(--button-hover-border, var(--border-hover));
  color: var(--button-hover-text, var(--text-primary));
}
.dialog-close {
  color: var(--text-secondary);
}
.dialog-close:focus-visible,
.dialog-done:focus-visible,
.modal-btn:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
</style>
