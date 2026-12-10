<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, ref, useTemplateRef, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import {
  api,
  CONSERVATIVE_PLATFORM_CAPABILITIES,
  type PlatformCapabilities,
  type StoreLink,
} from "../../services/api";
import { getLaunchModeOptions } from "../../utils/launchMode";
import type { LaunchMode } from "../../utils/launchMode";
import { loadPlatformCapabilities } from "../../utils/platformCapabilities";
import { useModalKeyboard } from "../../utils/modalKeyboard";
import { openInstallArchive } from "../../utils/installArchive";
import PathStatus from "../PathStatus.vue";

import { normalizeLcThreadUrl } from "../../utils/lewdcorner";
import { queryText, readQueryScreenshots, readStoreLinks, storeLabel } from "../../utils/storeLinks";
import { applyCatalogEntry, versionToSave } from "../../utils/addGamePrefill";

interface AddGamePayload {
  links: (StoreLink | string)[];
  title: string;
  original_title: string;
  exe_path: string;
  f95_url: string;
  lc_url: string;
  lc_dismissed: string;
  thread_completed?: boolean;
  thread_onhold?: boolean;
  thread_abandoned?: boolean;
  thread_states_seen_at?: string;
  version: string;
  cover_image: string;
  tags: string;
  rating: string;
  developer: string;
  engine: string;
  launch_mode: LaunchMode;
  command_line_args: string;
  screenshots: string[];
}

// saving: the parent is still adding (it fetches F95 metadata, which can take minutes).
const isOpen = defineModel<boolean>({ required: true });
const props = defineProps<{ saving?: boolean; siteLinkError?: string }>();
const emit = defineEmits<{
  save: [payload: AddGamePayload];
}>();

const route = useRoute();
const router = useRouter();

const links = ref<StoreLink[]>([]);
const otherSitePages = ref("");
const submittedSiteLinks = computed(() => otherSitePages.value.split(/\r?\n/).map(url => url.trim()).filter(Boolean));
const title = ref("");
const originalTitle = ref("");
const exePath = ref("");
const f95Url = ref("");
const lcUrl = ref("");
const lcEnabled = ref(false);
const showLc = computed(() => lcEnabled.value || !!lcUrl.value || !!readQueryValue(route.query.lcurl));
const lcError = computed(() =>
  lcUrl.value.trim() && !normalizeLcThreadUrl(lcUrl.value) ? "Enter a LewdCorner thread URL." : "",
);
const lcSuggested = ref("");
const lcSuggestedFor = ref("");
const threadCompleted = ref<boolean>();
// The thread's On Hold and Abandoned prefixes, when the page or catalog gave them.
const threadOnhold = ref<boolean>();
const threadAbandoned = ref<boolean>();
// The catalog's read time of the two states; empty for an LC page read.
const threadStatesSeenAt = ref("");
const findingPartner = ref(false);
let partnerRequest = 0;
const version = ref("");
// Catalog version from the last URL lookup, kept only while that URL stays unchanged.
const catalogVersion = ref("");
const catalogVersionSource = ref<"f95" | "lc" | "">("");
const catalogVersionFor = ref("");
const activeCatalogVersion = computed(() => {
  if (!catalogVersion.value) return "";
  if (catalogVersionSource.value === "f95") {
    return f95Url.value.trim() === catalogVersionFor.value ? catalogVersion.value : "";
  }
  if (catalogVersionSource.value === "lc") {
    return normalizeLcThreadUrl(lcUrl.value) === catalogVersionFor.value ? catalogVersion.value : "";
  }
  return "";
});
const showCatalogFields = ref(false);

const clearCatalogVersion = () => {
  catalogVersion.value = "";
  catalogVersionSource.value = "";
  catalogVersionFor.value = "";
};

watch(f95Url, (value) => {
  if (catalogVersionSource.value === "f95" && value.trim() !== catalogVersionFor.value) {
    clearCatalogVersion();
  }
});
watch(lcUrl, (value) => {
  if (catalogVersionSource.value === "lc" && normalizeLcThreadUrl(value) !== catalogVersionFor.value) {
    clearCatalogVersion();
  }
});
const coverImage = ref("");
// Screenshots sent by an LC page add, kept only for that LC thread.
const screenshots = ref<string[]>([]);
const screenshotsFor = ref("");
const selectedScreenshots = computed(() =>
  screenshotsFor.value && normalizeLcThreadUrl(lcUrl.value) === screenshotsFor.value ? screenshots.value : [],
);
const tags = ref("");
const rating = ref("");
const developer = ref("");
const engine = ref("");
const launchMode = ref<LaunchMode>("auto");
const commandLineArgs = ref("");
const rpgmakerLinuxRunnerAvailable = ref(false);
const platformCapabilities = ref<PlatformCapabilities>({
  ...CONSERVATIVE_PLATFORM_CAPABILITIES,
});
const isSubmitting = ref(false);

// A fast add (the browser mock) can set and clear `saving` before a deferred
// watcher runs, so it would never see the change; watch synchronously.
watch(
  () => props.saving,
  (saving) => {
    if (!saving) {
      isSubmitting.value = false;
    }
  },
  { flush: "sync" },
);
const launchModeOptions = computed(() =>
  getLaunchModeOptions(
    platformCapabilities.value,
    rpgmakerLinuxRunnerAvailable.value,
    launchMode.value,
  ),
);

const loadRpgmakerLinuxRunnerStatus = async () => {
  platformCapabilities.value = await loadPlatformCapabilities();
  if (!platformCapabilities.value.rpgmaker_linux) {
    rpgmakerLinuxRunnerAvailable.value = false;
    return;
  }
  try {
    const settings = await api.getSettings();
    rpgmakerLinuxRunnerAvailable.value =
      !!settings?.rpgmaker_linux_runner_status?.available;
  } catch (e) {
    console.error("Failed to load RPGMaker Linux runner status", e);
    rpgmakerLinuxRunnerAvailable.value = false;
  }
};

const readQueryValue = (value: unknown): string => {
  if (Array.isArray(value)) {
    return typeof value[0] === "string" ? value[0] : "";
  }
  return typeof value === "string" ? value : "";
};

const lookupPartner = async (source: "f95" | "lc") => {
  const pastedLc = normalizeLcThreadUrl(f95Url.value);
  if (source === "f95" && pastedLc && !lcUrl.value) {
    f95Url.value = "";
    lcUrl.value = pastedLc;
    source = "lc";
  }
  const request = ++partnerRequest;
  const f95 = f95Url.value.trim();
  const lc = lcUrl.value.trim();
  const url = source === "f95" ? f95 : normalizeLcThreadUrl(lc);
  findingPartner.value = false;
  if (catalogVersionSource.value === source && url !== catalogVersionFor.value) {
    clearCatalogVersion();
  }
  if (!url) return;
  findingPartner.value = true;
  try {
    const result = await api.lookupLcPartner(url);
    if (request !== partnerRequest || !isOpen.value || f95 !== f95Url.value.trim() || lc !== lcUrl.value.trim()) return;
    if (source === "lc" && !f95) f95Url.value = result.f95_url || "";
    if (source === "f95" && !lc && result.lc_url) {
      lcUrl.value = result.lc_url;
      lcSuggested.value = result.lc_url;
      lcSuggestedFor.value = f95;
    }
    const entry = result.catalog_entry;
    if (!entry) return;
    const applied = applyCatalogEntry(
      {
        title: title.value,
        developer: developer.value,
        coverImage: coverImage.value,
        tags: tags.value,
        rating: rating.value,
        engine: engine.value,
        links: links.value,
        threadCompleted: threadCompleted.value,
        threadOnhold: threadOnhold.value,
        threadAbandoned: threadAbandoned.value,
        threadStatesSeenAt: threadStatesSeenAt.value,
      },
      entry,
      guessed.value.title,
    );
    title.value = applied.title;
    developer.value = applied.developer;
    coverImage.value = applied.coverImage;
    tags.value = applied.tags;
    rating.value = applied.rating;
    engine.value = applied.engine;
    links.value = applied.links;
    threadCompleted.value = applied.threadCompleted;
    threadOnhold.value = applied.threadOnhold;
    threadAbandoned.value = applied.threadAbandoned;
    threadStatesSeenAt.value = applied.threadStatesSeenAt;
    if (applied.catalogVersion) {
      catalogVersion.value = applied.catalogVersion;
      catalogVersionSource.value = source;
      catalogVersionFor.value = url;
    }
    if (applied.coverImage || applied.tags || applied.catalogVersion || applied.links.length) {
      showCatalogFields.value = true;
    }
  } catch (error) {
    console.error("Could not look up the catalog thread", error);
  } finally {
    if (request === partnerRequest) findingPartner.value = false;
  }
};

const parseImportedTags = (rawTags: string): string => {
  if (!rawTags) return "";
  try {
    const parsed = JSON.parse(rawTags) as unknown;
    if (Array.isArray(parsed)) {
      return parsed
        .map((tag) => String(tag).trim())
        .filter(Boolean)
        .join(", ");
    }
    if (typeof parsed === "string") {
      return parsed;
    }
  } catch (_error) {
    // Fall through and return raw value.
  }
  return rawTags;
};

// Auto-fill from query params when opened
watch(
  () => [isOpen.value, route.query] as const,
  ([isOpen, query]) => {
    if (!isOpen) {
      return;
    }

    if (readQueryValue(query.action) === "import") {
      links.value = readStoreLinks(queryText(query.links));
      title.value = readQueryValue(query.title);
      originalTitle.value = readQueryValue(query.originalTitle);
      partnerRequest++;
      findingPartner.value = false;
      f95Url.value = readQueryValue(query.f95url);
      lcUrl.value = readQueryValue(query.lcurl);
      lcSuggested.value = readQueryValue(query.lcSuggested);
      lcSuggestedFor.value = f95Url.value;
      const completed = readQueryValue(query.threadCompleted);
      threadCompleted.value = completed ? completed === "true" : undefined;
      const onhold = readQueryValue(query.threadOnhold);
      threadOnhold.value = onhold ? onhold === "true" : undefined;
      const abandoned = readQueryValue(query.threadAbandoned);
      threadAbandoned.value = abandoned ? abandoned === "true" : undefined;
      threadStatesSeenAt.value = readQueryValue(query.threadStatesSeenAt);
      version.value = readQueryValue(query.version);
      clearCatalogVersion();
      showCatalogFields.value = false;
      coverImage.value = readQueryValue(query.coverImage);
      screenshots.value = readQueryScreenshots(query.screenshots);
      screenshotsFor.value = normalizeLcThreadUrl(lcUrl.value);
      tags.value = parseImportedTags(readQueryValue(query.tags));
      rating.value = readQueryValue(query.rating);
      developer.value = readQueryValue(query.developer);
      engine.value = readQueryValue(query.engine);
    }
  },
  { immediate: true },
);

watch(
  () => isOpen.value,
  (isOpen) => {
    if (isOpen) {
      void api.getSettings().then(settings => { lcEnabled.value = !!settings.lc_enabled; }).catch(console.error);
      void loadRpgmakerLinuxRunnerStatus();
      return;
    }
    // Reset on every close, including when the parent closes the modal after saving.
    isSubmitting.value = false;
    links.value = [];
    title.value = "";
    originalTitle.value = "";
    exePath.value = "";
    f95Url.value = "";
    lcUrl.value = "";
    lcSuggested.value = "";
    lcSuggestedFor.value = "";
    threadCompleted.value = undefined;
    threadOnhold.value = undefined;
    threadAbandoned.value = undefined;
    threadStatesSeenAt.value = "";
    findingPartner.value = false;
    partnerRequest++;
    version.value = "";
    clearCatalogVersion();
    showCatalogFields.value = false;
    coverImage.value = "";
    screenshots.value = [];
    screenshotsFor.value = "";
    tags.value = "";
    rating.value = "";
    developer.value = "";
    engine.value = "";
    otherSitePages.value = "";
    launchMode.value = "auto";
    commandLineArgs.value = "";
    guessed.value = { title: "", version: "", engine: "" };
    inspectRequest++;
  },
);

const close = () => {
  if (readQueryValue(route.query.action) === "import") {
    router.replace({ query: {} });
  }
  isOpen.value = false;
};

const installFromArchive = async () => {
  if (props.saving || isSubmitting.value || lcError.value || findingPartner.value) return;
  const seed = {
    links: [...links.value, ...submittedSiteLinks.value],
    title: title.value, version: version.value, creator: developer.value,
    engine: engine.value, f95Url: f95Url.value, coverImage: coverImage.value,
    tags: tags.value, rating: rating.value,
    lcUrl: normalizeLcThreadUrl(lcUrl.value), lcDismissed: dismissedLc.value,
    screenshots: selectedScreenshots.value,
    ...(threadCompleted.value !== undefined ? { threadCompleted: threadCompleted.value } : {}),
    ...(threadOnhold.value !== undefined ? { threadOnhold: threadOnhold.value } : {}),
    ...(threadAbandoned.value !== undefined ? { threadAbandoned: threadAbandoned.value } : {}),
    ...(threadStatesSeenAt.value ? { threadStatesSeenAt: threadStatesSeenAt.value } : {}),
  };
  isOpen.value = false;
  await router.replace({ query: {} });
  openInstallArchive({ seed });
};

const modalRef = useTemplateRef<HTMLElement>("modalRef");
useModalKeyboard(modalRef, () => isOpen.value, close);

// Values filled from the exe path; replaced again when the path changes, unless edited.
const guessed = ref({ title: "", version: "", engine: "" });
let inspectRequest = 0;
const inspectExePath = async () => {
  const path = exePath.value.trim();
  const request = ++inspectRequest;
  if (!path) return;
  try {
    const guess = await api.inspectGamePath(path);
    if (request !== inspectRequest || !isOpen.value || !guess?.success) return;
    if (!title.value || title.value === guessed.value.title) title.value = guess.title || "";
    if (!version.value || version.value === guessed.value.version) version.value = guess.version || "";
    if (!engine.value || engine.value === guessed.value.engine) engine.value = guess.engine || "";
    guessed.value = { title: guess.title || "", version: guess.version || "", engine: guess.engine || "" };
  } catch (e) {
    console.error("Failed to inspect game path", e);
  }
};

const browseExe = async () => {
  try {
    const p = await api.browseFile(exePath.value || "");
    if (!isOpen.value) return;
    if (p) {
      exePath.value = p;
      void inspectExePath();
    }
  } catch (e) {
    console.error("Failed to browse file", e);
  }
};

const canWishlist = computed(() => !!links.value.length || !!submittedSiteLinks.value.length || !!normalizeLcThreadUrl(lcUrl.value));
const canSave = computed(() => !!title.value.trim()
  && (!!exePath.value.trim() || canWishlist.value)
  && !lcError.value && !findingPartner.value && !props.saving && !isSubmitting.value);

const dismissedLc = computed(() => {
  const suggested = lcSuggested.value;
  if (!suggested || lcSuggestedFor.value !== f95Url.value.trim() || normalizeLcThreadUrl(lcUrl.value) === suggested) return "";
  return suggested.match(/[0-9]+(?=\/$)/)?.[0] || "";
});

const save = () => {
  if (!canSave.value) return;
  isSubmitting.value = true;
  emit("save", {
    links: [...links.value, ...submittedSiteLinks.value],
    title: title.value.trim(),
    original_title: originalTitle.value.trim(),
    exe_path: exePath.value.trim(),
    f95_url: f95Url.value.trim(),
    lc_url: normalizeLcThreadUrl(lcUrl.value),
    lc_dismissed: dismissedLc.value,
    ...(threadCompleted.value !== undefined ? { thread_completed: threadCompleted.value } : {}),
    ...(threadOnhold.value !== undefined ? { thread_onhold: threadOnhold.value } : {}),
    ...(threadAbandoned.value !== undefined ? { thread_abandoned: threadAbandoned.value } : {}),
    ...(threadStatesSeenAt.value ? { thread_states_seen_at: threadStatesSeenAt.value } : {}),
    version: versionToSave(version.value, exePath.value, activeCatalogVersion.value),
    cover_image: coverImage.value,
    tags: tags.value,
    rating: rating.value,
    developer: developer.value,
    engine: engine.value,
    launch_mode: launchMode.value,
    command_line_args: commandLineArgs.value,
    screenshots: selectedScreenshots.value,
  });
};
</script>

<template>
  <div
    v-if="isOpen"
    class="fixed inset-0 z-50 flex items-center justify-center p-4"
  >
    <!-- Overlay -->
    <div
      class="absolute inset-0 bg-black/70 backdrop-blur-sm transition-opacity"
      @click="close"
    ></div>

    <!-- Modal Content -->
    <div
      ref="modalRef"
      role="dialog"
      aria-modal="true"
      aria-label="Add game"
      tabindex="-1"
      class="modal-content w-full max-w-lg rounded-2xl shadow-2xl relative overflow-hidden transform transition-all flex flex-col max-h-screen"
    >
      <div
        class="px-6 py-5 flex items-center justify-between"
        style="
          border-bottom: 1px solid var(--border);
          background: var(--bg-surface);
        "
      >
        <h3 class="text-xl font-bold" style="color: var(--text-primary)">
          Add game
        </h3>
        <button
          @click="close"
          aria-label="Close"
          title="Close (Esc)"
          class="transition-colors"
          style="color: var(--text-muted)"
          onmouseover="this.style.color = 'var(--text-primary)'"
          onmouseout="this.style.color = 'var(--text-muted)'"
        >
          <svg
            class="w-6 h-6"
            xmlns="http://www.w3.org/2000/svg"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
          >
            <path
              stroke-linecap="round"
              stroke-linejoin="round"
              stroke-width="2"
              d="M6 18L18 6M6 6l12 12"
            />
          </svg>
        </button>
      </div>

      <div class="p-6 overflow-y-auto space-y-5 flex-1">
        <div>
          <label
            class="block text-sm font-medium mb-1.5"
            style="color: var(--text-secondary)"
          >
            Game title <span class="text-red-400 text-xs" aria-hidden="true">*</span>
          </label>
          <input
            v-model="title"
            type="text"
            placeholder="e.g. My Awesome RPG"
            class="modal-input w-full !py-3 font-medium"
            @keydown.enter="save"
          />
        </div>

        <div>
          <label
            class="block text-sm font-medium mb-1.5"
            style="color: var(--text-secondary)"
          >
            Path to executable <span v-if="!canWishlist" class="text-red-400 text-xs" aria-hidden="true">*</span>
          </label>
          <div class="flex gap-2">
            <input
              v-model="exePath"
              type="text"
              placeholder="/path/to/game.exe"
              class="modal-input flex-1 !py-3 text-sm font-mono"
              @change="inspectExePath"
              @keydown.enter="save"
            />
            <button @click="browseExe" class="modal-btn !py-3">Browse</button>
          </div>
          <PathStatus :path="exePath" kind="file" />
          <p class="text-xs mt-2" style="color: var(--text-muted)">
            The .exe or .sh file that launches the game.
            <span v-if="canWishlist">Leave empty to add to your wishlist.</span>
            <template v-if="engine || version">
              Detected:
              <span style="color: var(--text-secondary)">{{
                [engine, version && (/^[0-9]/.test(version) ? `v${version}` : version)].filter(Boolean).join(", ")
              }}</span>
            </template>
          </p>
        </div>

        <div>
          <label
            class="block text-sm font-medium mb-1.5"
            style="color: var(--text-secondary)"
            for="add-game-f95-url"
            >F95Zone thread URL</label
          >
          <input
            id="add-game-f95-url"
            v-model="f95Url"
            @change="lookupPartner('f95')"
            type="text"
            placeholder="https://f95zone.to/threads/..."
            class="modal-input w-full !py-3 text-sm"
            style="color: var(--brand)"
            @keydown.enter="save"
          />
          <p class="text-xs mt-2" style="color: var(--text-muted)">
            Optional. Enables update checks from the F95 thread.
          </p>
        </div>

        <div v-if="showLc">
          <label for="add-game-lc-url" class="block text-sm font-medium mb-1.5" style="color: var(--text-secondary)">LewdCorner thread URL</label>
          <input
            id="add-game-lc-url"
            v-model="lcUrl"
            type="text"
            placeholder="https://lewdcorner.com/threads/..."
            class="modal-input w-full !py-3 text-sm"
            style="color: var(--brand)"
            :aria-invalid="!!lcError"
            :aria-describedby="lcError ? 'add-game-lc-error' : undefined"
            @change="lookupPartner('lc')"
          />
          <p v-if="lcError" id="add-game-lc-error" class="text-xs mt-2" style="color: var(--danger-text)" role="alert">{{ lcError }}</p>
        </div>
          <div class="form-field">
            <label for="add-game-site-page" class="modal-label">Other site page</label>
            <textarea id="add-game-site-page" v-model="otherSitePages" class="modal-input w-full"
              rows="2" placeholder="One URL per line" :aria-invalid="!!siteLinkError"
              :aria-describedby="siteLinkError ? 'add-game-site-error' : undefined" />
            <p v-if="siteLinkError" id="add-game-site-error" class="text-xs mt-2" style="color: var(--danger-text)" role="alert">{{ siteLinkError }}</p>
          </div>

        <div v-if="links.length" class="space-y-2">
          <h3 class="text-sm font-medium" style="color: var(--text-secondary)">Store links</h3>
          <p v-for="link in links" :key="`${link.source}:${link.id}`" class="text-sm break-all" style="color: var(--text-muted)">{{ storeLabel(link.source) }} · {{ link.id }}</p>
        </div>

        <div>
          <label
            for="add-game-developer"
            class="block text-sm font-medium mb-1.5"
            style="color: var(--text-secondary)"
            >Developer</label
          >
          <input
            id="add-game-developer"
            v-model="developer"
            type="text"
            placeholder="Creator or studio"
            class="modal-input w-full !py-3 text-sm"
            @keydown.enter="save"
          />
          <p v-if="f95Url.trim() && !developer.trim()" class="text-xs mt-2" style="color: var(--text-muted)">
            Optional. Filled from the F95 thread when left empty.
          </p>
        </div>

        <div v-if="links.length || showCatalogFields || readQueryValue(route.query.action) === 'import'" class="grid grid-cols-2 gap-3">
          <label class="text-sm" style="color: var(--text-secondary)">
            Version
            <input
              v-model="version"
              type="text"
              :placeholder="activeCatalogVersion ? `Latest: ${activeCatalogVersion}` : ''"
              class="modal-input w-full mt-1.5"
            />
          </label>
          <label class="col-span-2 text-sm" style="color: var(--text-secondary)">
            Tags
            <input v-model="tags" type="text" class="modal-input w-full mt-1.5" placeholder="Comma-separated tags" />
          </label>
          <label class="col-span-2 text-sm" style="color: var(--text-secondary)">
            Cover image URL
            <input v-model="coverImage" type="url" class="modal-input w-full mt-1.5" />
          </label>
        </div>

        <div>
          <label
            class="block text-sm font-medium mb-1.5"
            style="color: var(--text-secondary)"
            >Launch mode</label
          >
          <select v-model="launchMode" class="modal-input w-full !py-3 text-sm">
            <option
              v-for="option in launchModeOptions"
              :key="option.value"
              :value="option.value"
            >
              {{ option.label }}
            </option>
          </select>
          <p class="text-xs mt-2" style="color: var(--text-muted)">
            Auto detects the runtime. Custom Command runs your command in the game folder; Linux Native and RPGMaker Linux use native launchers.
          </p>
        </div>
        <div>
          <label for="add-command" class="block text-sm font-medium mb-1.5" style="color: var(--text-secondary)">{{ launchMode === 'custom' ? 'Command' : 'Command-line arguments' }}</label>
          <input id="add-command" v-model="commandLineArgs" type="text" class="modal-input w-full font-mono" :placeholder="launchMode === 'custom' ? 'e.g. onscripter %command% or xsystem35' : 'e.g. gamemoderun %command% --fullscreen'" @keydown.enter="save" />
          <p v-if="launchMode === 'custom'" class="text-xs mt-2" style="color: var(--text-muted)">Use %command% for the target path, or run a command as written in the game folder.</p>
        </div>
      </div>

      <div
        class="px-6 py-5 flex justify-end gap-3"
        style="border-top: 1px solid var(--border); background: var(--bg-inset)"
      >
        <button
          v-if="readQueryValue(route.query.action) === 'import'"
          @click="installFromArchive"
          :disabled="saving || isSubmitting || !!lcError || findingPartner"
          class="px-5 py-2.5 rounded-lg text-sm font-medium mr-auto disabled:opacity-50"
          style="color: var(--brand)"
        >
          Install from archive
        </button>
        <button
          @click="close"
          class="px-5 py-2.5 rounded-lg text-sm font-medium transition-colors"
          style="color: var(--text-secondary)"
        >
          Cancel
        </button>
        <button
          @click="save"
          :disabled="!canSave"
          class="ui-btn-solid px-6 py-2.5 rounded-lg text-sm font-bold transition-all disabled:cursor-not-allowed"
          style="background: var(--brand); color: var(--on-brand); box-shadow: var(--shadow-brand)"
        >
          {{ (saving || isSubmitting) ? "Adding…" : "Save to library" }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.modal-content {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  box-shadow: var(--shadow-modal);
}

.modal-input {
  background: var(--bg-raised);
  border: 1px solid var(--border);
  border-radius: 0.5rem;
  padding: 0.5rem 1rem;
  color: var(--text-primary);
  transition: all 0.15s ease;
}
.modal-input::placeholder {
  color: var(--text-muted);
}
.modal-input:focus {
  outline: none;
  border-color: var(--brand);
  box-shadow: 0 0 0 3px var(--brand-glow);
}

.modal-btn {
  background: var(--bg-overlay);
  border: 1px solid var(--border-hover);
  color: var(--text-primary);
  padding: 0.5rem 1rem;
  border-radius: 0.5rem;
  font-size: 0.875rem;
  font-weight: 500;
  transition: all 0.15s ease;
}
.modal-btn:hover {
  background: var(--border-hover);
}
</style>
