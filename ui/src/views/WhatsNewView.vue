<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import TText from "../components/TText.vue";
import { usePageResume } from "../composables/usePageResume";
import { formatDate, t } from "../i18n";
import { computed, onMounted, ref } from "vue";
import { IconCircleCheck, IconDownload, IconSparkles } from "@tabler/icons-vue";
import { api, onWebviewReady, type AppReleaseNotes } from "../services/api";
import { loadBundledReleaseNotes } from "../utils/bundledReleaseNotes";
import { buildReleaseEntries, type BundledReleaseNotes, type ReleaseEntry, type ReleaseNotesSectionName } from "../utils/releaseNotes";
import { renderReleaseNotes } from "../utils/releaseNotesHtml";
import { getSafeNotesLinkUrl, renderedLinkHref } from "../utils/notesLinks";
import { notifyError } from "../utils/toast";

interface RenderedSection {
  name: ReleaseNotesSectionName;
  title: string;
  html: string;
}

interface RenderedEntry extends Omit<ReleaseEntry, "sections"> {
  sections: RenderedSection[];
  fixes: RenderedSection | null;
}

const SECTION_TITLES: Record<ReleaseNotesSectionName, string> = {
  New: t("news.page.new"),
  Performance: t("news.page.performance"),
  Fixes: t("news.page.fixes_and_improvements"),
  Updating: t("news.page.updating"),
};

const REVIEW_URL = "https://f95zone.to/threads/288927/reviews/";

const loading = ref(true);
const loadError = ref("");
const bundled = ref<BundledReleaseNotes[]>([]);
const remote = ref<AppReleaseNotes[]>([]);
const runningVersion = ref("");

const entries = computed<RenderedEntry[]>(() =>
  buildReleaseEntries(bundled.value, remote.value, runningVersion.value).map((entry) => {
    const rendered = entry.sections.map((section) => ({
      name: section.name,
      title: SECTION_TITLES[section.name],
      html: renderReleaseNotes(section.markdown, 2),
    }));
    return {
      ...entry,
      sections: rendered.filter((section) => section.name !== "Fixes"),
      fixes: rendered.find((section) => section.name === "Fixes") ?? null,
    };
  }),
);

const releaseDate = (date: string): string => {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return date;
  const parsed = new Date(`${date}T00:00:00`);
  if (Number.isNaN(parsed.getTime())) return date;
  return formatDate(parsed, { year: "numeric", month: "long", day: "numeric" });
};

const openNotesLink = async (event: MouseEvent) => {
  const href = renderedLinkHref(event.target);
  if (href === null) return;
  event.preventDefault();
  const url = getSafeNotesLinkUrl(href);
  if (!url) return;
  try {
    const result = await api.openInBrowser(url);
    if (result && result.success === false) notifyError(result.error || t("news.page.could_not_open_the_link"));
  } catch (error) {
    notifyError(String(error));
  }
};

const loadNewerReleases = async () => {
  // Offline or rate-limited: the page shows the bundled notes only.
  try {
    const release = await api.check_app_updates();
    if (release?.success && Array.isArray(release.newer_releases)) {
      remote.value = release.newer_releases;
    }
  } catch (error) {
    console.error("Could not read newer releases", error);
  }
};

onMounted(async () => {
  try {
    bundled.value = await loadBundledReleaseNotes();
  } catch (error) {
    console.error("Could not load release notes", error);
    loadError.value = t("news.page.release_notes_could");
  } finally {
    loading.value = false;
  }
  onWebviewReady(async () => {
    try {
      runningVersion.value = (await api.get_app_version())?.version || "";
    } catch (error) {
      console.error("Could not read the app version", error);
    }
    await loadNewerReleases();
  });
});

// A page in the tray may be unloaded (utils/pageResume.ts).
usePageResume("whats-new");
</script>

<template>
  <div class="allow-text-selection whats-new-page ui-page-column">
    <header class="mb-8">
      <h2 class="ui-page-heading text-3xl font-bold mb-2 tracking-tight" style="color: var(--text-primary)">
        <IconSparkles class="ui-page-heading-icon" aria-hidden="true" />
        <span>{{ t("news.page.whats_new") }}</span>
      </h2>
      <p class="text-sm" style="color: var(--text-secondary)">
        {{ t("news.page.release_notes_for_each_wlib") }}
      </p>
      <p class="text-sm mt-1" style="color: var(--text-secondary)" @click="openNotesLink">
        <TText name="news.page.do_you_like_wlib_write"><template #link="{ text }"><a :href="REVIEW_URL" class="review-link" data-testid="whats-new-review">{{ text }}</a></template></TText>
      </p>
    </header>

    <p v-if="loading" class="text-sm" style="color: var(--text-muted)" role="status">{{ t("news.page.loading_release_notes") }}</p>
    <p v-else-if="loadError" class="text-sm" style="color: var(--danger-text)" role="alert">{{ loadError }}</p>
    <p v-else-if="!entries.length" class="text-sm" style="color: var(--text-muted)">{{ t("news.page.no_release_notes_yet") }}</p>

    <div v-else class="space-y-6" data-testid="whats-new-list" @click="openNotesLink">
      <article
        v-for="(entry, index) in entries"
        :key="entry.version"
        class="release-entry rounded-xl p-6"
        :class="{ 'release-entry--newer': entry.status === 'newer' }"
        :aria-labelledby="`release-${entry.version}`"
        :data-version="entry.version"
        data-testid="whats-new-entry"
      >
        <div class="flex flex-wrap items-center gap-x-3 gap-y-2 mb-4">
          <!-- The entry's focus stop for keyboard and controller; the article
               itself is not focusable, so moves can reach its links and Fixes. -->
          <h3
            :id="`release-${entry.version}`"
            tabindex="0"
            :data-controller-primary="index === 0 ? '' : undefined"
            class="release-entry-title text-xl font-bold font-mono rounded-md"
            style="color: var(--text-primary)"
          >wLib {{ entry.version }}</h3>
          <time v-if="entry.date" :datetime="entry.date" class="text-sm" style="color: var(--text-muted)">
            {{ releaseDate(entry.date) }}
          </time>
          <span
            v-if="entry.status === 'installed'"
            class="release-badge release-badge--installed"
            data-testid="whats-new-installed"
          >
            <IconCircleCheck class="w-3.5 h-3.5" aria-hidden="true" />
            {{ t("news.page.installed") }}
          </span>
          <template v-else-if="entry.status === 'newer'">
            <span class="release-badge release-badge--newer" data-testid="whats-new-not-installed">
              {{ t("news.page.not_installed_yet") }}
            </span>
            <router-link to="/updates" class="ui-card-btn ui-card-btn--primary ml-auto" data-testid="whats-new-open-updates">
              <IconDownload class="ui-action-icon" aria-hidden="true" />
              {{ t("news.page.open_updates") }}
            </router-link>
          </template>
        </div>

        <section v-for="section in entry.sections" :key="section.name" class="mb-4 last:mb-0">
          <h4 class="release-section-title">{{ section.title }}</h4>
          <div class="release-notes-md text-sm" style="color: var(--text-secondary)" v-html="section.html"></div>
        </section>

        <details v-if="entry.fixes" class="release-fixes rounded-lg" data-testid="whats-new-fixes">
          <!-- tabindex: controller moves only visit elements in FOCUSABLE. -->
          <summary class="release-fixes-summary rounded-lg" tabindex="0">{{ entry.fixes.title }}</summary>
          <div class="release-notes-md text-sm px-4 pb-4 pt-1" style="color: var(--text-secondary)" v-html="entry.fixes.html"></div>
        </details>
      </article>
    </div>
  </div>
</template>

<style scoped>
.review-link { color: var(--brand); text-decoration: underline; text-underline-offset: 2px; }
.review-link:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; border-radius: var(--radius-sm); }

.release-entry {
  background: var(--bg-surface);
  border: 1px solid var(--border);
}
.release-entry--newer { border-color: var(--brand-deep); }
.release-entry-title:focus-visible { outline: 2px solid var(--brand); outline-offset: 4px; }

.release-badge {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  padding: 0.125rem 0.5rem;
  border-radius: var(--radius-full);
  font-size: 0.75rem;
  font-weight: 600;
  line-height: 1.25rem;
}
.release-badge--installed {
  background: var(--success-bg);
  border: 1px solid var(--success-border);
  color: var(--success-text);
}
.release-badge--newer {
  background: var(--brand-glow);
  border: 1px solid var(--brand-deep);
  color: var(--brand);
}

.release-section-title {
  margin-bottom: 0.5rem;
  font-size: 0.75rem;
  font-weight: 700;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  color: var(--text-muted);
}

.release-fixes {
  margin-top: 1rem;
  background: var(--bg-inset);
  border: 1px solid var(--border);
}
/* Fits its text, so controller moves down from the entry heading reach it
   before the next entry (spatial focus weighs sideways distance). */
.release-fixes-summary {
  width: fit-content;
  cursor: pointer;
  padding: 0.625rem 1rem;
  font-size: 0.875rem;
  font-weight: 600;
  color: var(--text-primary);
}
.release-fixes-summary:hover { background: var(--bg-raised); }
.release-fixes-summary:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
</style>
