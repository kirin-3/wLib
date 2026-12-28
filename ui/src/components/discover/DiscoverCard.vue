<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// One Discover card: the cover (loaded only near the screen), title, developer,
// engine and version, the game's status and age ("3d ago": the last update, or
// the release under "Latest release", or the time the catalog added it under
// "Recently added"), one source cluster ("F95Zone +3"; the
// preview lists every site) and the library marker. Emits the card on
// activation, and on a menu request, so the parent can bind one handler for
// every card.
import { computed, onUnmounted, ref, watch, type ComponentPublicInstance } from "vue";
import { IconBookmarkFilled, IconCalendar, IconCalendarPlus, IconEyeOff, IconRefresh, IconStarFilled } from "@tabler/icons-vue";
import { formatFixed, formatList, t, tCount, tCountPlain } from "../../i18n";
import CoverPlaceholder from "../CoverPlaceholder.vue";
import type { DiscoverCard, DiscoverSort } from "../../services/api";
import { discoverCoverUrl, discoverSiteNames, discoverSourceSummary, discoverStatusLabel } from "../../utils/discoverView";
import { DISCOVER_LIBRARY_LABELS } from "../../utils/discoverActions";
import { discoverCardDate } from "../../utils/discoverFacts";
import { engineLabel } from "../../utils/engines";
import { hiddenReasonText } from "../../utils/discoverHidden";
import { reasonText } from "../../utils/discoverTaste";

// `sort` is the order the cards are in: it picks the date the card shows.
const props = defineProps<{ card: DiscoverCard; primary: boolean; sort: DiscoverSort }>();
const emit = defineEmits<{
  activate: [card: DiscoverCard, element: HTMLElement];
  menu: [card: DiscoverCard, event: MouseEvent | KeyboardEvent];
}>();

// The initials show until the cover has loaded; then the cover fades in over
// them and they go once the fade is done. A cover that fails keeps them.
const failed = ref(false);
const loaded = ref(false);
const covered = ref(false);
let fadeTimer: ReturnType<typeof setTimeout> | undefined;
watch(() => props.card.cover_url, () => {
  clearTimeout(fadeTimer);
  failed.value = false;
  loaded.value = false;
  covered.value = false;
});
onUnmounted(() => clearTimeout(fadeTimer));
const cover = computed(() => (failed.value ? "" : discoverCoverUrl(props.card.cover_url)));
const onLoad = () => {
  loaded.value = true;
  clearTimeout(fadeTimer);
  fadeTimer = setTimeout(() => { covered.value = true; }, 250);
};
// A card that scrolls back into view finds its cover in the cache: show it at
// once, with no fade.
const checkCached = (element: Element | ComponentPublicInstance | null) => {
  if (loaded.value || !(element instanceof HTMLImageElement)) return;
  if (element.complete && element.naturalWidth > 0) {
    loaded.value = true;
    covered.value = true;
  }
};
const siteList = computed(() => {
  const names = discoverSiteNames(props.card.sites);
  return formatList(names);
});
const sources = computed(() => discoverSourceSummary(props.card.sites));
const status = computed(() => discoverStatusLabel(props.card.status));
const date = computed(() => discoverCardDate(props.card, props.sort));
// The Library's words: "Installed" or "Wishlist" (both are library games).
const marker = computed(() => {
  const state = props.card.library?.state;
  return state ? (DISCOVER_LIBRARY_LABELS[state] ?? "") : "";
});
const markerSpoken = computed(() => (props.card.library?.state === "wishlisted" ? t("discover.card.on_your_wishlist") : marker.value));
// The star: the weighted F95 rating, or the plain one while the review count is unknown.
const rating = computed(() => {
  const { score, rating: thread, rating_count: count, wrating } = props.card;
  if (score === null) return { text: "", title: "" };
  const shown = formatFixed(score, 1);
  const title = wrating !== null && thread !== null
    ? tCountPlain("discover.card.rating_adjusted", count ?? 0, { rating: shown, thread: formatFixed(thread, 1) })
    : t("discover.card.rating_no_count", { rating: shown });
  return { text: t("discover.card.rating", { rating: shown }), title };
});
// "Show hidden" is on: why the Hidden list leaves this game out.
const hiddenBy = computed(() => (props.card.hidden?.length ? hiddenReasonText(props.card.hidden) : ""));
// Under "For you": why the game is here. Every card keeps the line, also an
// empty one, so all rows have one height.
const forYou = computed(() => props.sort === "for_you");
const reason = computed(() => (forYou.value ? reasonText(props.card.reason) : ""));
const label = computed(() =>
  [
    props.card.title,
    hiddenBy.value && t("discover.card.hidden", { hidden_by: hiddenBy.value }),
    props.card.developer && t("discover.card.by", { developer: props.card.developer }),
    reason.value,
    status.value,
    date.value?.spoken,
    props.card.engine && engineLabel(props.card.engine),
    markerSpoken.value,
    rating.value.text,
    siteList.value && t("discover.card.on", { site_list: siteList.value }),
  ]
    .filter(Boolean)
    .join(". "),
);
const activate = (event: Event) => emit("activate", props.card, event.currentTarget as HTMLElement);
// Right-click, the ContextMenu key or Shift+F10 open the card's actions menu.
const openMenu = (event: MouseEvent | KeyboardEvent) => {
  if (event instanceof KeyboardEvent && event.key !== "ContextMenu" && !(event.shiftKey && event.key === "F10")) return;
  event.preventDefault();
  emit("menu", props.card, event);
};
</script>

<template>
  <button
    type="button"
    class="discover-card ui-cover-card text-left flex flex-col"
    :class="{ 'discover-card--hidden': hiddenBy }"
    :data-discover-key="card.key"
    :data-controller-primary="primary ? '' : undefined"
    :aria-label="label"
    @click="activate"
    @contextmenu="openMenu"
    @keydown="openMenu"
  >
    <div class="discover-card-cover ui-cover-frame w-full aspect-[16/9] overflow-hidden">
      <CoverPlaceholder v-if="!covered || !cover" :title="card.title" class="discover-card-placeholder absolute inset-0" />
      <img
        v-if="cover"
        :ref="checkCached"
        :src="cover"
        alt=""
        loading="lazy"
        decoding="async"
        referrerpolicy="no-referrer"
        class="discover-card-image absolute inset-0 w-full h-full object-cover object-top"
        :class="{ 'discover-card-image--loaded': loaded }"
        @load="onLoad"
        @error="failed = true"
      />
      <span v-if="marker" class="discover-marker absolute top-2 left-2" :data-state="card.library?.state">
        <IconBookmarkFilled v-if="card.library?.state === 'wishlisted'" class="w-3 h-3" aria-hidden="true" />
        {{ marker }}
      </span>
      <span
        v-if="card.score !== null"
        class="discover-rating absolute top-2 right-2"
        :title="rating.title"
      >
        <IconStarFilled class="w-3 h-3" aria-hidden="true" />
        {{ formatFixed(card.score, 1) }}
      </span>
      <span v-if="hiddenBy" class="discover-hidden-label absolute bottom-2 left-2" :title="t('discover.card.hidden', { hidden_by: hiddenBy })">
        <IconEyeOff class="w-3 h-3 shrink-0" aria-hidden="true" />
        <span class="truncate">{{ t("discover.card.hidden", { hidden_by: hiddenBy }) }}</span>
      </span>
    </div>
    <div class="ui-cover-card-text w-full flex flex-col min-w-0 flex-1">
      <div class="discover-card-text flex flex-col gap-1" :class="{ 'discover-card-text--reason': forYou }">
        <p class="text-sm font-semibold leading-snug line-clamp-2">{{ card.title }}</p>
        <p class="discover-card-meta text-xs">
          <span v-if="card.developer" class="discover-card-dev">{{ card.developer }}</span>
          <span v-if="card.engine" class="shrink-0">{{ engineLabel(card.engine) }}</span>
          <span v-if="card.version" class="discover-card-version">{{ card.version }}</span>
        </p>
        <p v-if="forYou" class="discover-card-reason text-xs" :title="reason || undefined">{{ reason }}</p>
      </div>
      <div class="discover-card-foot mt-auto pt-1.5" aria-hidden="true">
        <span v-if="status" class="discover-status" :data-status="card.status">{{ status }}</span>
        <span v-if="date" class="discover-age" :title="date.full">
          <IconCalendar v-if="date.kind === 'released'" class="discover-age-icon" aria-hidden="true" />
          <IconCalendarPlus v-else-if="date.kind === 'added'" class="discover-age-icon" aria-hidden="true" />
          <IconRefresh v-else class="discover-age-icon" aria-hidden="true" />
          <span class="discover-age-long">{{ date.long }}</span><span class="discover-age-short">{{ date.value }}</span>
        </span>
        <span v-if="sources.lead" class="discover-sources" :title="t('discover.card.on_hint', { site_list: siteList })">
          <span class="discover-sources-lead">{{ sources.lead }}</span><span v-if="sources.more" class="discover-sources-more">+{{ sources.more }}</span>
        </span>
      </div>
    </div>
  </button>
</template>

<style scoped>
/* A size container: a narrow card shortens its age ("2mo ago" to "2mo"). */
.discover-card {
  container-type: inline-size;
}
.discover-card-cover {
  background: linear-gradient(135deg, var(--bg-raised), var(--bg-inset));
}
.discover-card-image {
  opacity: 0;
  transition: opacity var(--motion-base) ease-out;
}
.discover-card-image--loaded {
  opacity: 1;
}
@media (prefers-reduced-motion: reduce) {
  .discover-card-image {
    transition: none;
  }
}
.discover-marker,
.discover-rating {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  border-radius: var(--radius-sm);
  padding: 0.125rem 0.375rem;
  font-size: 0.75rem;
  font-weight: 700;
  line-height: 1.2;
}
.discover-marker {
  background: var(--brand);
  color: var(--on-brand);
}
/* Badges on the cover get a near-solid dark backing in both themes. The
   theme scrim is too thin in the light theme: over a bright cover the yellow
   fell to about 3.5:1. At 88% the yellow keeps 9:1 and white 13:1 on any cover. */
.discover-marker[data-state="wishlisted"],
.discover-rating {
  background: var(--cover-badge-bg);
  border: 1px solid var(--overlay-border);
}
.discover-marker[data-state="wishlisted"] {
  color: var(--overlay-control-text);
}
.discover-rating {
  color: var(--cover-rating);
  font-variant-numeric: tabular-nums;
}
/* A hidden game while "Show hidden" is on: only the cover is dimmed, so every
   text keeps its contrast, and a label on the cover names the reason. */
.discover-card--hidden .discover-card-placeholder,
.discover-card--hidden .discover-card-image--loaded {
  opacity: 0.3;
  filter: grayscale(1);
}
.discover-hidden-label {
  display: flex;
  align-items: center;
  gap: 0.25rem;
  max-width: calc(100% - 1rem);
  border: 1px solid var(--overlay-border);
  border-radius: var(--radius-sm);
  padding: 0.125rem 0.375rem;
  background: var(--cover-badge-bg);
  color: var(--overlay-control-text);
  font-size: 0.75rem;
  font-weight: 700;
  line-height: 1.2;
}
/* Room for two title lines and the meta line on every card, so the windowed
   grid measures one row height; a one-line title leaves the space below. */
.discover-card-text {
  min-height: calc(2 * 1.375 * 0.875rem + 0.25rem + 1rem);
}
.discover-card-text--reason {
  min-height: calc(2 * 1.375 * 0.875rem + 0.5rem + 2rem);
}
.discover-card-reason {
  min-height: 1rem;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-secondary);
  font-weight: 600;
}
.discover-card-meta {
  display: flex;
  min-width: 0;
  min-height: 1rem;
  overflow: hidden;
  white-space: nowrap;
  color: var(--text-secondary);
}
.discover-card-meta > * + *::before {
  content: "·";
  content: "·" / "";
  padding: 0 0.35rem;
  color: var(--text-muted);
}
.discover-card-dev,
.discover-card-version {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
}
.discover-card-version {
  flex-shrink: 0;
  max-width: 35%;
}
.discover-card-foot {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  min-height: 1.6rem;
}
/* The Library's thread-status colors (GameRow pills, GameCard facts). */
.discover-status {
  display: inline-flex;
  align-items: center;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0.15rem 0.4rem;
  background: var(--bg-raised);
  color: var(--text-secondary);
  font-size: 0.75rem;
  font-weight: 700;
  line-height: 1.2;
  white-space: nowrap;
  flex-shrink: 0;
}
.discover-status[data-status="completed"] {
  color: var(--success-text);
}
.discover-status[data-status="onhold"] {
  color: var(--warning-text);
}
.discover-status[data-status="abandoned"] {
  color: var(--danger-text);
}
/* The age: an icon names which date it is (update or release); the title has
   the full date. It never shrinks; the site name gives way first. */
.discover-age {
  display: inline-flex;
  align-items: center;
  gap: 0.2rem;
  flex-shrink: 0;
  color: var(--text-secondary);
  font-size: 0.75rem;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.discover-age-short {
  display: none;
}
/* Narrow cards (17.5rem and less): "2mo ago" becomes "2mo", so the
   status, the age and the site name keep one line. The icon still names
   which date it is. */
@container (max-width: 17.5rem) {
  .discover-age-long {
    display: none;
  }
  .discover-age-short {
    display: inline;
  }
}
.discover-age-icon {
  width: 0.75rem;
  height: 0.75rem;
  flex-shrink: 0;
  color: var(--text-muted);
}
.discover-sources {
  margin-left: auto;
  min-width: 0;
  display: inline-flex;
  align-items: baseline;
  gap: 0.2rem;
  color: var(--text-secondary);
  font-size: 0.75rem;
  font-weight: 600;
  white-space: nowrap;
}
.discover-sources-lead {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
}
.discover-sources-more {
  color: var(--text-muted);
  font-variant-numeric: tabular-nums;
}
</style>
