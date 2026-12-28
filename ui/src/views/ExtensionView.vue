<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { usePageResume } from "../composables/usePageResume";
import { computed, nextTick, ref, onMounted, onUnmounted, useTemplateRef, watch, type Component } from "vue";
import { useRoute } from "vue-router";
import {
  IconActivityHeartbeat,
  IconBookmarkFilled,
  IconEyeOff,
  IconFolderOpen,
  IconHelpCircle,
  IconInfoCircle,
  IconPuzzle,
  IconRefresh,
  IconTag,
  IconTags,
} from "@tabler/icons-vue";
import {
  api,
  CONSERVATIVE_PLATFORM_CAPABILITIES,
  onWebviewReady,
  type ExtensionPairingEntry,
  type PlatformCapabilities,
} from "../services/api";
import { confirmAction } from "../utils/confirm";
import ExtensionInstallSteps from "../components/ExtensionInstallSteps.vue";
import TText from "../components/TText.vue";
import { formatTime, t } from "../i18n";
import {
  EXTENSION_HIDDEN_GROUND,
  EXTENSION_ICON_GUIDE,
  EXTENSION_MARK_GROUND,
  EXTENSION_SITE_SWITCHES,
  SITE_SETTINGS_HASH,
  SITE_SETTINGS_ID,
} from "../utils/extensionSiteSettings";
import { PLAY_STATUS_META } from "../utils/playStatus";
import { loadPlatformCapabilities } from "../utils/platformCapabilities";
import { notifyError } from "../utils/toast";
import { startPoller, type Poller } from "../utils/polling";

type ConnectionStatus = "checking" | "connected" | "disconnected";

// The app's icons for the extension's marks. The wLib logo has no Tabler icon and is drawn in the template.
const MARK_ICONS: Record<string, Component> = {
  wishlisted: IconBookmarkFilled,
  "plan-to-play": PLAY_STATUS_META["Plan to Play"]!.icon,
  playing: PLAY_STATUS_META.Playing!.icon,
  waiting: PLAY_STATUS_META["Waiting For Update"]!.icon,
  "on-hold": PLAY_STATUS_META["On Hold"]!.icon,
  completed: PLAY_STATUS_META.Completed!.icon,
  archived: PLAY_STATUS_META.Archived!.icon,
  custom: IconTag,
  hidden: IconEyeOff,
};

const connectionStatus = ref<ConnectionStatus>("checking");
const lastCheck = ref("");
const platformCapabilities = ref<PlatformCapabilities>({
  ...CONSERVATIVE_PLATFORM_CAPABILITIES,
});
const extensionDirectory = computed(
  () => platformCapabilities.value.extension_dir || t("extension.page.wlib_extension_data_folder"),
);
const extensionPath = (child: string) => {
  const root = platformCapabilities.value.extension_dir;
  if (!root) return child;
  const separator = platformCapabilities.value.platform === "windows" ? "\\" : "/";
  const normalizedChild = child.replace(/[\\/]/g, separator);
  return `${root.replace(/[\\/]$/, "")}${separator}${normalizedChild}`;
};
const chromeExtensionDirectory = computed(() => extensionPath("chrome"));
const firefoxExtensionFile = computed(() => extensionPath("firefox/wLib.xpi"));
let connectionPoller: Poller | null = null;

const checkConnection = async () => {
  try {
    const resp = await api.getExtensionServiceStatus();
    if (resp && resp.reachable) {
      connectionStatus.value = "connected";
    } else {
      connectionStatus.value = "disconnected";
    }
  } catch {
    connectionStatus.value = "disconnected";
  }
  lastCheck.value = formatTime(new Date());
  void loadPairedExtensions();
};

const pairedExtensions = ref<ExtensionPairingEntry[]>([]);
const route = useRoute();
const siteSettings = useTemplateRef<HTMLElement>("siteSettings");
let pairedListLoaded = false;
let pendingGuideScroll: { main: HTMLElement; top: number } | undefined;

const stopTrackingGuideScroll = () => {
  pendingGuideScroll?.main.removeEventListener("scroll", trackGuideScroll);
  pendingGuideScroll = undefined;
};
function trackGuideScroll() {
  if (pendingGuideScroll && Math.abs(pendingGuideScroll.main.scrollTop - pendingGuideScroll.top) > 1) {
    stopTrackingGuideScroll();
  }
}
const scrollToGuide = () => siteSettings.value?.scrollIntoView({ block: "start", behavior: "instant" });

const followSiteSettingsHash = async () => {
  stopTrackingGuideScroll();
  await nextTick();
  const main = siteSettings.value?.closest("main");
  if (!main || route.path !== "/extension") return;
  if (route.hash !== SITE_SETTINGS_HASH) {
    if (!route.hash) main.scrollTo({ top: 0, behavior: "instant" });
    return;
  }
  scrollToGuide();
  if (!pairedListLoaded) {
    pendingGuideScroll = { main, top: main.scrollTop };
    main.addEventListener("scroll", trackGuideScroll, { passive: true });
  }
};
watch(() => route.hash, followSiteSettingsHash);

const loadPairedExtensions = async () => {
  try {
    pairedExtensions.value = (await api.getExtensionPairing()).paired || [];
  } catch (error) {
    console.error("Could not load allowed extensions", error);
  }
  if (pairedListLoaded) return;
  pairedListLoaded = true;
  trackGuideScroll();
  const shouldRealign = !!pendingGuideScroll;
  stopTrackingGuideScroll();
  if (shouldRealign) {
    await nextTick();
    if (route.hash === SITE_SETTINGS_HASH) scrollToGuide();
  }
};

const removePairedExtension = async (entry: ExtensionPairingEntry) => {
  const confirmed = await confirmAction({
    title: t("extension.page.remove_paired_extension.title"),
    message: t("extension.page.remove_paired_extension.message", { browser: entry.browser, id: entry.id }),
    confirmLabel: t("common.button.remove"),
    danger: true,
  });
  if (!confirmed) return;
  try {
    const result = await api.revokeExtensionPairing(entry.id);
    if (result.success === false) notifyError(result.error || t("extension.page.could_not_remove_it"));
  } catch (error) {
    notifyError(t("extension.page.could_not_remove_the_extension", { reason: String(error) }));
  }
  await loadPairedExtensions();
};

const openExtensionFolder = async () => {
  try {
    const res = await api.openExtensionFolder();
    if (res && res.success === false) {
      notifyError(t("extension.page.failed_to_open_extension_folder", { reason: res.error || t("frame.unknown_error") }));
    }
  } catch (e) {
    console.error("Could not open extension folder via API", e);
    notifyError(t("extension.page.error_opening_extension_folder", { reason: String(e) }));
  }
};

// The bridge and capability load can finish after the view is left; the poll
// must not start then, because nothing would ever clear it.
let unmounted = false;

onMounted(() => {
  void followSiteSettingsHash();
  onWebviewReady(async () => {
    if (unmounted) return;
    platformCapabilities.value = await loadPlatformCapabilities();
    if (unmounted) return;
    // Reads status only: slows while the window is inactive (utils/polling.ts).
    connectionPoller = startPoller(checkConnection, () => 10000);
    connectionPoller.runNow();
  });
});

onUnmounted(() => {
  unmounted = true;
  stopTrackingGuideScroll();
  connectionPoller?.stop();
  connectionPoller = null;
});

// A page in the tray may be unloaded (utils/pageResume.ts).
usePageResume("extension");
</script>

<template>
  <div class="allow-text-selection ui-page-column">
    <header class="mb-8">
      <h2
        class="ui-page-heading text-3xl font-bold mb-2 tracking-tight"
        style="color: var(--text-primary)"
      >
        <IconPuzzle class="ui-page-heading-icon" />
        <span>{{ t("extension.page.browser_extension") }}</span>
      </h2>
      <p
        class="text-sm"
        style="color: var(--text-secondary)"
      >
        {{ t("extension.page.use_the_optional_extension") }}
      </p>
    </header>

    <div class="space-y-8 mb-8">
      <!-- Local Service Status -->
      <section class="ext-card rounded-xl p-6">
        <h3
          class="ui-section-heading text-lg font-semibold mb-4"
          style="color: var(--text-primary)"
        >
          <IconActivityHeartbeat class="ui-section-icon" />
          {{ t("extension.page.local_service_status") }}
        </h3>

        <div class="flex items-center gap-4">
          <div class="flex items-center gap-3">
            <div
              :class="[
                'w-3 h-3 rounded-(--radius-full)',
                connectionStatus === 'connected'
                  ? 'bg-green-500 shadow-lg shadow-green-500/40'
                  : connectionStatus === 'checking'
                    ? 'bg-yellow-500 animate-pulse'
                    : 'bg-red-500 shadow-lg shadow-red-500/40',
              ]"
            ></div>

            <div>
              <p
                :class="[
                  'text-sm font-semibold',
                  connectionStatus === 'connected'
                    ? 'text-green-400'
                    : connectionStatus === 'checking'
                      ? 'text-yellow-400'
                      : 'text-red-400',
                ]"
              >
                {{
                  connectionStatus === "connected"
                    ? t("extension.page.connected")
                    : connectionStatus === "checking"
                      ? t("extension.page.checking")
                      : t("extension.page.disconnected")
                }}
              </p>
              <p class="text-xs" style="color: var(--text-muted)">
                {{ t("extension.page.service_help", { time: lastCheck || "-" }) }}
              </p>
            </div>
          </div>

          <button @click="checkConnection" class="ext-btn ui-action-btn ml-auto">
            <IconRefresh class="ui-action-icon" />
            {{ t("common.button.refresh") }}
          </button>
        </div>
      </section>

      <!-- Extension Folder -->
      <section class="ext-card rounded-xl p-6">
        <h3
          class="ui-section-heading text-lg font-semibold mb-4"
          style="color: var(--text-primary)"
        >
          <IconFolderOpen class="ui-section-icon" />
          {{ t("extension.page.extension_files") }}
        </h3>

        <p class="text-sm mb-4" style="color: var(--text-secondary)">
          <TText name="extension.page.files_help" :values="{ folder: extensionDirectory }">
            <template #folder="{ text }"><code class="ext-code" style="color: var(--brand)">{{ text }}</code></template>
            <template #button="{ text }"><span style="color: var(--text-primary)">{{ text }}</span></template>
            <template #code="{ text }"><code class="ext-code">{{ text }}</code></template>
          </TText>
        </p>

        <button
          @click="openExtensionFolder"
          class="ui-action-btn px-5 py-2.5 rounded-lg text-sm font-medium transition-all"
          style="background: var(--brand); color: var(--on-brand); box-shadow: var(--shadow-brand)"
        >
          <IconFolderOpen class="ui-action-icon" />
          {{ t("extension.page.open_extension_folder") }}
        </button>
      </section>

      <!-- Allowed browser extensions -->
      <section class="ext-card rounded-xl p-6">
        <h3
          class="ui-section-heading text-lg font-semibold mb-2"
          style="color: var(--text-primary)"
        >
          <IconPuzzle class="ui-section-icon" />
          {{ t("extension.page.allowed_browser_extensions") }}
        </h3>
        <p class="text-sm mb-3" style="color: var(--text-secondary)">
          {{ t("extension.page.wlib_asks_you_once_before") }}
        </p>
        <p
          v-if="!pairedExtensions.length"
          class="text-sm"
          style="color: var(--text-muted)"
        >
          {{ t("extension.page.no_browser_extension_is_allowed") }}
        </p>
        <ul v-else class="space-y-2">
          <li
            v-for="entry in pairedExtensions"
            :key="entry.id"
            class="flex items-center gap-3 text-sm"
            style="color: var(--text-secondary)"
          >
            <span>{{ entry.browser }}</span>
            <code class="ext-code">{{ entry.id }}</code>
            <button
              class="ext-btn ui-action-btn ml-auto"
              @click="removePairedExtension(entry)"
            >
              {{ t("common.button.remove") }}
            </button>
          </li>
        </ul>
      </section>

      <!-- Installation Instructions -->
      <section class="ext-card rounded-xl p-6">
        <h3
          class="ui-section-heading text-lg font-semibold mb-4"
          style="color: var(--text-primary)"
        >
          <IconInfoCircle class="ui-section-icon" />
          {{ t("extension.page.how_to_install") }}
        </h3>

        <ExtensionInstallSteps
          :chrome-directory="chromeExtensionDirectory"
          :firefox-file="firefoxExtensionFile"
        />
      </section>

    </div>

    <!-- Leave enough room below the anchor to align it on tall windows. -->
    <div class="space-y-8 pb-12" :class="{ 'min-h-[var(--app-vh)]': route.hash === SITE_SETTINGS_HASH }">
      <section :id="SITE_SETTINGS_ID" ref="siteSettings" class="ext-card rounded-xl p-6">
        <h3
          class="ui-section-heading text-lg font-semibold mb-4"
          style="color: var(--text-primary)"
        >
          <IconPuzzle class="ui-section-icon" />
          {{ t("extension.page.turn_on_more_sites") }}
        </h3>
        <div class="space-y-4 text-sm" style="color: var(--text-secondary)">
          <p>
            {{ t("extension.page.f95zone_works_right_away") }}
          </p>
          <ol class="list-decimal pl-5 space-y-2">
            <li>
              <TText name="extension.page.click_the_wlib_icon"><template #code="{ text }"><code class="ext-code">{{ text }}</code></template><template #code2="{ text }"><code class="ext-code">{{ text }}</code></template><template #code3="{ text }"><code class="ext-code">{{ text }}</code></template></TText>
            </li>
            <li>{{ t("extension.page.turn_on_the_switches") }}</li>
            <li><TText name="extension.page.click_allow_when_your_browser"><template #code="{ text }"><code class="ext-code">{{ text }}</code></template></TText></li>
          </ol>
          <dl class="space-y-2">
            <div v-for="site in EXTENSION_SITE_SWITCHES" :key="site.name" class="grid gap-1 sm:grid-cols-[11rem_1fr] sm:gap-4">
              <dt><code class="ext-code">{{ site.name }}</code></dt>
              <dd>{{ site.description }}</dd>
            </div>
          </dl>
          <p>{{ t("extension.page.pairing_code") }}</p>
        </div>
      </section>

      <!-- Icons and tag colors -->
      <section class="ext-card rounded-xl p-6" aria-labelledby="extension-icons-label">
        <h3
          id="extension-icons-label"
          class="ui-section-heading text-lg font-semibold mb-4"
          style="color: var(--text-primary)"
        >
          <IconTags class="ui-section-icon" />
          {{ t("extension.page.icons_and_tag_colors") }}
        </h3>
        <div class="space-y-4 text-sm" style="color: var(--text-secondary)">
          <p>
            {{ t("extension.page.on_f95zone_and_lewdcorner") }}
          </p>
          <dl class="space-y-4">
            <div v-for="entry in EXTENSION_ICON_GUIDE" :key="entry.setting" class="grid gap-1 sm:grid-cols-[11rem_1fr] sm:gap-4">
              <dt style="color: var(--text-primary)">{{ entry.name }}</dt>
              <dd>
                <ul class="flex flex-wrap gap-x-4 gap-y-2 mb-1.5">
                  <li v-for="item in entry.marks" :key="item.mark" class="flex items-center gap-1.5">
                    <span
                      class="ext-mark"
                      :style="{ background: item.mark === 'hidden' ? EXTENSION_HIDDEN_GROUND : EXTENSION_MARK_GROUND, color: item.color }"
                      aria-hidden="true"
                    >
                      <component :is="MARK_ICONS[item.mark]" v-if="MARK_ICONS[item.mark]" />
                      <svg v-else viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
                        <path d="M2 5.5h3.5l3.5 13l3 -8l3 8l3.5 -13h3.5" />
                      </svg>
                    </span>
                    {{ item.label }}
                  </li>
                </ul>
                {{ entry.description }}
              </dd>
            </div>
          </dl>
          <p>
            {{ t("extension.page.tags_on_these_pages_show") }}
          </p>
          <p>
            {{ t("extension.page.you_can_turn_off_each") }}
          </p>
        </div>
      </section>

      <!-- How it works -->
      <section class="ext-card rounded-xl p-6">
        <h3
          class="ui-section-heading text-lg font-semibold mb-4"
          style="color: var(--text-primary)"
        >
          <IconHelpCircle class="ui-section-icon" />
          {{ t("extension.page.how_it_works") }}
        </h3>
        <div class="space-y-3 text-sm" style="color: var(--text-secondary)">
          <p>
            {{ t("extension.page.when_you_visit_an_f95zone") }}
          </p>
          <ul class="space-y-1.5 list-disc list-inside ml-2">
            <li>
              {{ t("extension.page.extracts_the_game_title_version") }}
            </li>
            <li>
              <TText name="extension.page.shows_add_button"><template #button="{ text }"><span class="text-green-400 font-medium">{{ text }}</span></template></TText>
            </li>
            <li>
              <TText name="extension.page.shows_open_button"><template #button="{ text }"><span class="font-medium" style="color: var(--brand)">{{ text }}</span></template></TText>
            </li>
          </ul>
          <p class="text-xs mt-2" style="color: var(--text-muted)">
            <TText name="extension.page.communication_happens_via_a_local"><template #code="{ text }"><code class="ext-code" style="color: var(--brand)"
              >{{ text }}</code></template></TText>
          </p>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.ext-card {
  background: var(--bg-surface);
  border: 1px solid var(--border);
}

.ext-btn {
  background: var(--button-bg);
  color: var(--button-text);
  padding: 0.375rem 0.75rem;
  border-radius: var(--radius-lg);
  font-size: 0.75rem;
  font-weight: var(--button-weight, 500);
  border: var(--button-border-width) solid var(--button-border);
  transition: all 0.15s ease;
}
.ext-btn:hover {
  background: var(--button-hover-bg);
  border-color: var(--button-hover-border, var(--button-border));
  color: var(--button-hover-text, var(--button-text));
}

/* The same round corners and ground as the icons on the sites, in both themes. */
.ext-mark {
  display: inline-grid;
  place-items: center;
  flex-shrink: 0;
  width: 1.5rem;
  height: 1.5rem;
  padding: 0.1875rem;
  border-radius: var(--radius-md);
}
.ext-mark > svg {
  width: 100%;
  height: 100%;
}

.ext-code {
  /* Accent text is tested against the surface color, not the raised one. */
  background: var(--bg-surface);
  border: 1px solid var(--border);
  padding: 0.125rem 0.375rem;
  border-radius: var(--radius-sm);
  font-size: 0.75rem;
}
</style>
