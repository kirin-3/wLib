<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// The preview of one catalog game from Discover: details, screenshots, the
// sites it is on, and the Add to wishlist, Download and Open in library actions.
// It sends no request to F95 or LewdCorner; images load from the hosts the
// backend hands out (LC screenshots through local addresses).
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, useTemplateRef, watch } from "vue";
import { useRouter } from "vue-router";
import {
  IconBookmarkFilled,
  IconBookmarkPlus,
  IconCheck,
  IconChevronDown,
  IconChevronUp,
  IconCopy,
  IconDownload,
  IconExternalLink,
  IconEyeOff,
  IconLibrary,
  IconLoader2,
  IconRefresh,
  IconStarFilled,
  IconX,
} from "@tabler/icons-vue";
import ContextMenu from "../ContextMenu.vue";
import TagColorPicker from "../TagColorPicker.vue";
import { colorForTag } from "../../utils/tagColors";
import CoverPlaceholder from "../CoverPlaceholder.vue";
import ScreenshotLightbox from "../ScreenshotLightbox.vue";
import { displayScreenshots } from "../../utils/screenshots";
import { api, type DiscoverGameDetails, type GameRecord } from "../../services/api";
import { gamesStore } from "../../composables/useGamesStore";
import { useUpdateDownloads } from "../../composables/useUpdateDownloads";
import { discardWhenPickerCloses } from "../../composables/useDiscoverDownload";
import { rovingIndex, useModalKeyboard } from "../../utils/modalKeyboard";
import { libraryOpenQuery } from "../../utils/storeLinks";
import { notify } from "../../utils/toast";
import { copyLink } from "../../utils/copyLink";
import { useDiscoverWishlist } from "../../composables/useDiscoverWishlist";
import MatchIdentityPicker from "../MatchIdentityPicker.vue";
import {
  DISCOVER_STATUS_LABELS,
  discoverActions,
  discoverDate,
  discoverEntryTitle,
  discoverFocusAfterWishlist,
  discoverLoadError,
  discoverRatingNote,
  pickerRecord,
} from "../../utils/discoverActions";
import { DISCOVER_SITES, discoverCoverUrl, discoverLanguageLabel, discoverTagKey } from "../../utils/discoverView";
import { discoverFactLine } from "../../utils/discoverFacts";
import { discoverHideItems, hiddenReasonOf, hiddenReasonText } from "../../utils/discoverHidden";
import { useDiscoverHidden } from "../../composables/useDiscoverHidden";
import { useFilterLinkMenu } from "../../composables/useFilterLinkMenu";
import { formatFixed, t } from "../../i18n";
import { useControllerActions } from "../../utils/controllerActions";
import { engineLabel } from "../../utils/engines";
import { filterLinkHint, filterLinkName, type FilterLink, type FilterTarget } from "../../utils/filterLinks";
import type { DiscoverHiddenKind } from "../../services/api";

const props = defineProps<{ gameKey: string | null }>();
const emit = defineEmits<{
  close: [];
  changed: [];
  /** A tag, the developer or the engine was chosen: show the games that share it. */
  filter: [link: FilterLink];
}>();

const router = useRouter();
const downloads = useUpdateDownloads();
const dialog = useTemplateRef<HTMLElement>("dialog");
const isOpen = computed(() => props.gameKey !== null);
const close = () => emit("close");
useModalKeyboard(dialog, () => isOpen.value, close);
useControllerActions(dialog, {
  hints: () => [
    { button: "A", label: t("frame.controller.select") },
    { button: "B", label: t("frame.controller.back") },
    ...(document.activeElement?.closest("[data-filter-link]") ? [{ button: "Menu", label: t("frame.controller.options") }] : []), // i18n-ignore: a button of the controller
  ],
});

const game = ref<DiscoverGameDetails | null>(null);
// The identity keys Wishlist saves; the other listings stay catalog partners.
const wishlistSelection = ref<string[]>([]);
const toggleWishlistIdentity = (key: string) => {
  const identities = game.value?.identities ?? [];
  const next = wishlistSelection.value.includes(key)
    ? wishlistSelection.value.filter((item) => item !== key)
    : [...wishlistSelection.value, key];
  wishlistSelection.value = identities.map((item) => item.key).filter((item) => next.includes(item));
};
const screenshots = ref<{ thumb: string; full: string }[]>([]);
const failedShots = ref(new Set<string>());
// Thumbnails and the cover fade in once loaded; until then a still frame of the
// final size holds their place.
const loadedShots = ref(new Set<string>());
// The address of the hero image that has loaded; a new address fades in again.
const heroLoaded = ref("");
const loadError = ref<{ title: string; detail: string } | null>(null);
const actionError = ref("");
const busy = ref<"" | "wishlist" | "download">("");
const coverFailed = ref(false);
const lightboxIndex = ref<number | null>(null);
// Read by screen readers when a header action changes; the region stays in the
// dialog, so the text is announced even when the toast is not.
const announcement = ref("");
const announce = async (text: string) => {
  announcement.value = "";
  await nextTick();
  announcement.value = text;
};
let request = 0;

async function load(key: string): Promise<void> {
  const ticket = ++request;
  loadError.value = null;
  const [details, shots] = await Promise.all([api.getDiscoverGame(key), api.getDiscoverScreenshots(key)]);
  if (ticket !== request) return;
  if (!details.success || !details.game) {
    // Errors without a code are database messages: logged, and shown as the cause.
    if (!details.error_code && details.error) console.warn("Discover game failed to load:", details.error);
    loadError.value = discoverLoadError(details);
    game.value = null;
    return;
  }
  game.value = details.game;
  // Wishlist saves the default identity unless the user picks others.
  const fallback = details.game.identities?.[0]?.key ?? "";
  const chosen = details.game.selected ?? fallback;
  wishlistSelection.value = chosen ? [chosen] : [];
  screenshots.value = shots.success ? (shots.screenshots ?? []) : [];
}

// The developer, the engine and the tags lead to the games that share them.
const { menu: linkMenu, items: linkMenuItems, open: openLinkMenu, onKeydown: onLinkKeydown, linkOf, close: closeLinkMenu } = useFilterLinkMenu("discover");
/** The open menu of the Hide… button. */
const hideMenu = shallowRef<{ title: string; items: { id: string; label: string }[]; trigger: HTMLElement; x: number; y: number } | null>(null);
watch(() => props.gameKey, (key) => {
  game.value = null;
  screenshots.value = [];
  failedShots.value = new Set();
  loadedShots.value = new Set();
  actionError.value = "";
  coverFailed.value = false;
  heroLoaded.value = "";
  lightboxIndex.value = null;
  announcement.value = "";
  hideMenu.value = null;
  closeLinkMenu();
  if (key) void load(key);
}, { immediate: true });

// The game's library row: its installed version and the Library's update state.
const libraryRecord = computed<GameRecord | undefined>(() => {
  const id = game.value?.library?.game_id;
  return id === undefined ? undefined : gamesStore.games.value.find((item) => item.id === id);
});
const actions = computed(() => (game.value ? discoverActions(game.value, libraryRecord.value) : null));
// The installed version line: "1.0 → 2.0" for an update, "Up to date 2.0", or
// "Installed 1.0" when wLib cannot tell.
const versionLine = computed(() => {
  const update = actions.value?.update;
  return update && (update.state === "update" || update.installed) ? update : null;
});
// Status, version, last update and engine under the title. The version is
// left out when the version line under the actions already has the newest one.
const factLine = computed(() =>
  game.value ? discoverFactLine(game.value, versionLine.value?.state === "update" || versionLine.value?.state === "current") : [],
);
// Download reads the version line and the note under it.
const downloadDescribedBy = computed(() => {
  const ids = [
    versionLine.value ? "discover-version" : "",
    actions.value?.download.reason || actions.value?.download.note ? "discover-download-note" : "",
  ].filter(Boolean);
  return ids.length ? ids.join(" ") : undefined;
});
const cover = computed(() => (game.value && !coverFailed.value ? discoverCoverUrl(game.value.cover_url) : ""));
// displayScreenshots: no raw LC URLs, and no remote images under Local only or from a turned-off site.
const shownShots = computed(() => displayScreenshots(screenshots.value).filter((image) => !failedShots.value.has(image.full)));
// The wide image at the top: the cover, else the first screenshot. A cover
// that is still loading keeps the full frame; only a cover that is missing or
// failed hands the frame to a screenshot. With neither, a thin band of the
// title's color stays, so a sparse game does not open on an empty slab. The
// screenshot also stays first in the strip below: the strip is the full set,
// in the site's order, and the frame crops the image.
const hero = computed<{ src: string; shot: { full: string } | null } | null>(() => {
  if (cover.value) return { src: cover.value, shot: null };
  const first = shownShots.value[0];
  return first ? { src: first.full, shot: first } : null;
});
const heroFailed = (image: { src: string; shot: { full: string } | null }) => {
  if (image.shot) markShotFailed(image.shot);
  else coverFailed.value = true;
};
const siteName = (site: string) => DISCOVER_SITES.find((item) => item.key === site)?.label ?? site;
const facts = computed(() => {
  const value = game.value;
  if (!value) return [];
  const rows: { label: string; value: string; link?: FilterTarget["kind"] }[] = [];
  if (value.developer) rows.push({ label: t("discover.game.developer"), value: value.developer, link: "developer" });
  if (value.version) rows.push({ label: t("discover.game.version"), value: value.version_site ? `${value.version} (${siteName(value.version_site)})` : value.version });
  if (value.status) rows.push({ label: t("discover.game.status"), value: DISCOVER_STATUS_LABELS[value.status] ?? value.status });
  if (value.engine) rows.push({ label: t("discover.game.engine"), value: value.engine, link: "engine" });
  if (value.released_at) rows.push({ label: t("discover.game.released"), value: value.released_at });
  if (value.updated_ts) rows.push({ label: t("discover.game.last_update"), value: discoverDate(value.updated_ts) });
  if (value.languages?.length) rows.push({ label: t("discover.game.languages"), value: value.languages.map(discoverLanguageLabel).join(t("common.list_separator")) });
  return rows;
});
// The weighted rating says in words what changed it; there is no tooltip to read.
const ratingNote = computed(() => (game.value ? discoverRatingNote(game.value) : ""));

// A long overview folds to seven lines. Show more appears only when the text
// is cut: the fold is measured on the folded text when it loads and when its
// width changes.
const overview = useTemplateRef<HTMLElement>("overview");
const overviewMore = useTemplateRef<HTMLElement>("overviewMore");
const overviewOpen = ref(false);
const overviewFolds = ref(false);
const measureOverview = () => {
  const element = overview.value;
  if (!element || overviewOpen.value) return;
  overviewFolds.value = element.scrollHeight > element.clientHeight + 1;
};
let overviewObserver: ResizeObserver | null = null;
watch(overview, (element) => {
  overviewObserver?.disconnect();
  overviewObserver = null;
  if (!element || typeof ResizeObserver === "undefined") return;
  overviewObserver = new ResizeObserver(measureOverview);
  overviewObserver.observe(element);
});
onBeforeUnmount(() => overviewObserver?.disconnect());
watch(() => game.value?.overview, async () => {
  overviewOpen.value = false;
  overviewFolds.value = false;
  await nextTick();
  measureOverview();
});
// Show less can move the button above the view; it stays in view and keeps focus.
const toggleOverview = async () => {
  overviewOpen.value = !overviewOpen.value;
  if (overviewOpen.value) return;
  await nextTick();
  overviewMore.value?.scrollIntoView({ block: "nearest" });
};
const originalTitle = computed(() => {
  const value = game.value;
  return value?.original_title && value.original_title !== value.title ? value.original_title : "";
});

// --- Hide -------------------------------------------------------------------
// The "Hide…" button opens a menu above this dialog, and the menu of a thread
// tag ends with "Set color…" and "Hide tag". A menu is mounted on the page, so its own Esc and
// controller B close only it.
const { hide, unhide } = useDiscoverHidden();
const hiddenBy = computed(() => (game.value?.hidden?.length ? hiddenReasonText(game.value.hidden) : ""));
const hiddenTag = (tag: string) =>
  game.value?.hidden?.find((reason) => reason.kind === "tag" && discoverTagKey(reason.value) === discoverTagKey(tag));
const openMenuAt = (event: MouseEvent, title: string, items: { id: string; label: string }[]) => {
  const trigger = event.currentTarget as HTMLElement;
  const rect = trigger.getBoundingClientRect();
  hideMenu.value = { title, items, trigger, x: rect.left, y: rect.bottom };
};
const openHideMenu = (event: MouseEvent) => {
  if (game.value) openMenuAt(event, game.value.title, discoverHideItems(game.value));
};
const tagTarget = (tag: string): FilterTarget => ({ kind: "tag", value: tag });
const tagMenuItems = (tag: string) => hiddenTag(tag)
  ? [{ id: `unhide-tag:${tag}`, label: t("discover.game.unhide_tag") }]
  : [{ id: "set-color", label: t("discover.game.set_color") }, { id: `hide-tag:${tag}`, label: t("discover.game.hide_tag") }];
const tagColorPicker = shallowRef<{ tag: string; anchor: HTMLElement } | null>(null);
watch(() => props.gameKey, () => { tagColorPicker.value = null; });
const followTarget = (target: FilterTarget) => emit("filter", { page: "discover", target, values: [target.value] });
/** A hidden tag is no filter: its click opens the menu with "Unhide tag". */
const chooseTag = (event: MouseEvent, tag: string) => {
  if (hiddenTag(tag)) openLinkMenu(event, tagTarget(tag), tagMenuItems(tag));
  else followTarget(tagTarget(tag));
};
function chooseLinkMenuItem(id: string): void {
  const link = linkOf(id);
  const open = linkMenu.value;
  if (link) emit("filter", link);
  else if (id === "set-color") tagColorPicker.value = open && { tag: open.target.value, anchor: open.trigger };
  else chooseHideItem(id);
}
let hiding = false;
/** A hide closes the preview; an unhide keeps it and shows what is left. */
async function changeHidden(run: () => Promise<boolean>, closes: boolean): Promise<void> {
  const key = props.gameKey;
  if (hiding || !key) return;
  hiding = true;
  const done = await run();
  hiding = false;
  if (!done || props.gameKey !== key) return;
  if (closes) close();
  else await load(key);
}
function chooseHideItem(id: string): void {
  const value = game.value;
  if (!value) return;
  const hideAs = (kind: DiscoverHiddenKind, name: string) => void changeHidden(() => hide(kind, name), true);
  const reason = hiddenReasonOf(value, id);
  if (reason) void changeHidden(() => unhide(reason.kind, reason.value), false);
  else if (id === "hide-game") hideAs("game", value.key);
  else if (id === "hide-developer") hideAs("developer", value.developer);
  else if (id.startsWith("hide-tag:")) hideAs("tag", id.slice("hide-tag:".length));
  else if (id.startsWith("unhide-tag:")) {
    const tag = hiddenTag(id.slice("unhide-tag:".length));
    if (tag) void changeHidden(() => unhide("tag", tag.value), false);
  }
}
// The tag list is one Tab stop: the arrow keys, Home and End move inside it.
const activeTag = ref(0);
watch(() => game.value?.key, () => { activeTag.value = 0; });
const onTagKeydown = (event: KeyboardEvent, tag: string, index: number) => {
  onLinkKeydown(event, tagTarget(tag), tagMenuItems(tag));
  const count = game.value?.tags.length ?? 0;
  const key = event.key === "ArrowDown" ? "ArrowRight" : event.key === "ArrowUp" ? "ArrowLeft" : event.key;
  const next = rovingIndex(key, index, count);
  if (next === null) return;
  event.preventDefault();
  activeTag.value = next;
  (event.currentTarget as HTMLElement).closest("ul")?.querySelectorAll<HTMLElement>("[data-discover-tag]")[next]?.focus();
};

const { addToWishlist, refreshLibrary } = useDiscoverWishlist({ onChange: () => emit("changed") });

// The header action that takes focus when Add to wishlist goes away.
const focusAfterWishlist = () => {
  const target = discoverFocusAfterWishlist(actions.value);
  const element = target === "dialog" ? null : dialog.value?.querySelector<HTMLElement>(`[data-discover-action="${target}"]`);
  (element ?? dialog.value)?.focus();
};

// After Undo removed the game: reload this dialog when it still shows the game.
async function afterUndo(key: string): Promise<void> {
  if (props.gameKey !== key) return;
  await load(key);
  if (props.gameKey !== key) return;
  void announce(t("discover.game.removed_from_your_wishlist"));
  await nextTick();
  // Focus was on the toast's Undo button, outside this dialog, and that toast
  // is going away.
  if (!dialog.value?.contains(document.activeElement)) dialog.value?.querySelector<HTMLElement>('[data-discover-action="wishlist"]')?.focus();
}

// The modal can close or show another game while a request runs: results for
// a game that is no longer shown change the library, but not this dialog.
async function wishlist(): Promise<void> {
  const value = game.value;
  const key = props.gameKey;
  if (!value || !key || busy.value) return;
  busy.value = "wishlist";
  actionError.value = "";
  try {
    const selected = value.identities ? wishlistSelection.value : undefined;
    const result = await addToWishlist(value.key, value.title, () => afterUndo(key), selected);
    if (!result.added) {
      if (props.gameKey === key) actionError.value = result.error;
      return;
    }
    if (props.gameKey !== key) return;
    await load(key);
    if (props.gameKey !== key) return;
    void announce(t("discover.game.added_to_your_wishlist"));
  } finally {
    busy.value = "";
  }
  // The Add to wishlist button is gone; focus goes to the next header action.
  if (props.gameKey === key) {
    await nextTick();
    if (!dialog.value?.contains(document.activeElement) || document.activeElement === dialog.value) focusAfterWishlist();
  }
}

async function download(): Promise<void> {
  const value = game.value;
  const key = props.gameKey;
  if (!value || !key || busy.value || !actions.value?.download.enabled) return;
  busy.value = "download";
  actionError.value = "";
  const shown = () => props.gameKey === key;
  let gameId = value.library?.game_id ?? null;
  let created = false;
  if (gameId === null) {
    // Save the identities whose providers offer the builds: both forum threads,
    // or only the DLsite purchase or Ryuugames post, with no forum partner.
    const result = await api.addDiscoverGame(value.key, value.download.identities);
    if (!result.success || typeof result.game_id !== "number") {
      busy.value = "";
      if (shown()) actionError.value = result.error || t("discover.game.could_not_add_the_game");
      return;
    }
    gameId = result.game_id;
    created = result.created === true;
  }
  await gamesStore.refresh();
  busy.value = "";
  const record: GameRecord | undefined = gamesStore.games.value.find((item) => item.id === gameId);
  if (!record) {
    if (shown()) actionError.value = t("discover.game.wlib_added_the_game");
    return;
  }
  window.dispatchEvent(new Event("wlib-refresh-library"));
  emit("changed");
  // The build picker opens even when this dialog closed meanwhile: the game is
  // added, and closing the picker without a download removes it again.
  if (created) {
    discardWhenPickerCloses(record.id, downloads.selectedGame, () => {
      void refreshLibrary();
      if (props.gameKey) void load(props.gameKey);
    });
  }
  downloads.open(pickerRecord(record, actions.value?.update));
  if (shown()) void load(key);
}

function openInLibrary(): void {
  const value = game.value;
  if (!value?.library) return;
  const f95Url = value.f95_id !== null ? `https://f95zone.to/threads/${value.f95_id}/` : "";
  close();
  void router.push({ path: "/", query: libraryOpenQuery({ id: value.library.game_id, f95_url: f95Url }) });
}

async function openSite(url: string): Promise<void> {
  if (!url) return;
  const result = await api.openInBrowser(url);
  if (!result.success) notify(result.error || t("discover.game.could_not_open_the_page"), "error");
}

const markShotFailed = (image: { full: string }) => {
  failedShots.value = new Set([...failedShots.value, image.full]);
};
const markShotLoaded = (image: { full: string }) => {
  loadedShots.value = new Set([...loadedShots.value, image.full]);
};

// The button goes away while the game loads, so focus moves to the dialog.
const retryLoad = () => {
  if (!props.gameKey) return;
  dialog.value?.focus();
  void load(props.gameKey);
};
</script>

<template>
  <Teleport to="body">
    <div v-if="isOpen" class="fixed inset-0 z-50 flex items-center justify-center p-4">
      <!-- The same plain scrim as the Library game dialog (no backdrop blur). -->
      <div class="absolute inset-0 bg-black/85" aria-hidden="true" @click="close"></div>
      <section
        ref="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="discover-game-title"
        tabindex="-1"
        class="modal-content relative flex w-full max-w-3xl max-h-[min(calc(var(--app-vh)*0.9),52rem)] flex-col overflow-hidden rounded-xl outline-none"
      >
        <!-- The title, the actions and Close stay in view while the details
             below scroll. Close is a cell of the header grid, not a floating
             button, so it never covers the title, the actions or the content.
             It stays first in the DOM, so it is still the first Tab stop. -->
        <header class="discover-header" :class="{ 'discover-header--alone': !game }">
          <button
            type="button"
            class="discover-close modal-close-btn transition-colors"
            :aria-label="t('common.button.close')"
            :title="t('discover.game.close_esc')"
            @click="close"
          >
            <IconX class="ui-action-icon" aria-hidden="true" />
          </button>

          <div v-if="!game && loadError" class="discover-heading">
            <div role="alert">
              <p id="discover-game-title" class="discover-state-title font-semibold">{{ loadError.title }}</p>
              <p v-if="loadError.detail" class="discover-load-detail mt-1 text-sm">{{ loadError.detail }}</p>
            </div>
            <button type="button" class="modal-toolbar-action ui-action-btn mt-4" @click="retryLoad">
              <IconRefresh class="ui-action-icon" aria-hidden="true" />
              {{ t("common.button.try_again") }}
            </button>
          </div>
          <div v-else-if="!game" class="discover-heading discover-loading flex items-center gap-3" role="status">
            <IconLoader2 class="w-5 h-5 animate-spin" aria-hidden="true" />
            <span id="discover-game-title">{{ t("discover.game.loading_the_game") }}</span>
          </div>

          <template v-else>
            <div class="discover-heading">
              <h2 id="discover-game-title" class="discover-title" :title="game.title">{{ game.title }}</h2>
              <p v-if="originalTitle" class="discover-subtitle" :title="originalTitle">{{ originalTitle }}</p>
              <!-- What decides "is it alive, what is it" at a glance; the
                   Details section below keeps every fact. -->
              <p v-if="factLine.length" class="discover-factline" data-testid="discover-factline">
                <span class="discover-factline-list">
                  <span
                    v-for="fact in factLine"
                    :key="fact.kind"
                    :class="`discover-factline-${fact.kind}`"
                    :data-status="fact.kind === 'status' ? game.status : undefined"
                  >{{ fact.text }}</span>
                </span>
              </p>
            </div>
            <div class="discover-actions">
              <!-- Busy and unavailable actions use aria-disabled, not disabled: the
                   button keeps focus while it works, and Tab still reaches it and
                   reads why Download is off. The click handlers check both. -->
              <button
                v-if="actions?.wishlist"
                type="button"
                class="modal-toolbar-action ui-action-btn"
                data-discover-action="wishlist"
                :aria-disabled="busy !== '' ? 'true' : undefined"
                :aria-busy="busy === 'wishlist' ? 'true' : undefined"
                @click="wishlist"
              >
                <IconLoader2 v-if="busy === 'wishlist'" class="ui-action-icon animate-spin" aria-hidden="true" />
                <IconBookmarkPlus v-else class="ui-action-icon" aria-hidden="true" />
                {{ t("discover.game.add_to_wishlist") }}
              </button>
              <button
                v-if="actions?.download.shown"
                type="button"
                class="modal-toolbar-action ui-action-btn"
                :class="{
                  'modal-toolbar-action--primary': actions.download.kind === 'first',
                  'modal-toolbar-action--update': actions.download.kind === 'update',
                }"
                data-discover-action="download"
                :data-download-kind="actions.download.kind"
                :aria-disabled="busy !== '' || !actions.download.enabled ? 'true' : undefined"
                :aria-busy="busy === 'download' ? 'true' : undefined"
                :aria-describedby="downloadDescribedBy"
                @click="download"
              >
                <IconLoader2 v-if="busy === 'download'" class="ui-action-icon animate-spin" aria-hidden="true" />
                <IconDownload v-else class="ui-action-icon" aria-hidden="true" />
                {{ actions.download.label }}
              </button>
              <button v-if="actions?.openInLibrary" type="button" class="modal-toolbar-action ui-action-btn" data-discover-action="openInLibrary" @click="openInLibrary">
                <IconLibrary class="ui-action-icon" aria-hidden="true" />
                {{ t("discover.game.open_in_library") }}
              </button>
              <button
                type="button"
                class="modal-toolbar-action ui-action-btn"
                data-discover-action="hide"
                aria-haspopup="menu"
                :aria-expanded="hideMenu !== null ? 'true' : 'false'"
                @click="openHideMenu"
              >
                <IconEyeOff class="ui-action-icon" aria-hidden="true" />
                {{ hiddenBy ? t("discover.game.unhide") : t("discover.game.hide") }}
              </button>
            </div>
            <!-- An installed game: the versions, as in the Updates list and the
                 Library game dialog (old muted, new in the update green). -->
            <p v-if="versionLine" id="discover-version" class="discover-version text-xs" data-testid="discover-version">
              <template v-if="versionLine.state === 'update'">
                <span class="discover-version-change">
                  <span v-if="!versionLine.installed">{{ t("discover.game.new_version") }}{{ " " }}</span>
                  <span class="font-mono">
                    <span v-if="versionLine.installed" class="whitespace-nowrap">{{ versionLine.installed }}<span class="mx-1" aria-hidden="true">→</span><span class="sr-only">{{ " " }}{{ t("discover.game.to") }}{{ " " }}</span></span>
                    <span class="discover-version-new">{{ versionLine.latest }}</span>
                  </span>
                </span>
                <span class="sr-only">. </span>
                <span>{{ t("discover.game.saves_are_kept") }}</span>
              </template>
              <template v-else-if="versionLine.state === 'current'">
                <span class="discover-version-state">
                  <IconCheck class="discover-version-icon" aria-hidden="true" />
                  {{ t("discover.game.up_to_date") }}
                </span>
                <span class="sr-only">: </span>
                <span class="discover-version-current font-mono">{{ versionLine.installed }}</span>
              </template>
              <template v-else>
                <span>{{ t("discover.game.installed") }}</span>
                <span class="sr-only">: </span>
                <span class="discover-version-current font-mono">{{ versionLine.installed }}</span>
              </template>
            </p>
            <!-- Why Download is off, or what it also does for a new game. -->
            <p
              v-if="actions?.download.shown && (actions.download.reason || actions.download.note)"
              id="discover-download-note"
              class="discover-note text-xs"
            >{{ actions.download.reason || actions.download.note }}</p>
            <p v-if="actionError" role="alert" class="discover-error text-sm">{{ actionError }}</p>
          </template>
        </header>

        <template v-if="game">
          <div class="discover-body min-h-0 flex-1 overflow-y-auto">
            <!-- A fixed frame, so the details do not move while the image loads;
                 the thin band is used only when no image is known. -->
            <div class="discover-hero relative w-full" :class="hero ? 'discover-hero--image' : 'discover-hero--band'">
              <CoverPlaceholder v-if="!hero || heroLoaded !== hero.src" :title="game.title" class="absolute inset-0" />
              <img
                v-if="hero"
                :key="hero.src"
                :src="hero.src"
                alt=""
                referrerpolicy="no-referrer"
                class="discover-fade absolute inset-0 w-full h-full object-cover object-top"
                :class="{ 'discover-fade--in': heroLoaded === hero.src }"
                @load="heroLoaded = hero.src"
                @error="heroFailed(hero)"
              />
            </div>

            <div class="discover-sections">
              <div v-if="actions?.libraryLabel || game.score !== null || hiddenBy" class="flex flex-wrap items-center gap-2">
                <span v-if="actions?.libraryLabel" class="discover-pill discover-library-pill">
                  <IconBookmarkFilled v-if="game.library?.state === 'wishlisted'" class="w-3.5 h-3.5" aria-hidden="true" />
                  <IconCheck v-else class="w-3.5 h-3.5" aria-hidden="true" />
                  {{ actions.libraryLabel }}
                </span>
                <span v-if="hiddenBy" class="discover-pill discover-hidden-pill" data-testid="discover-hidden">
                  <IconEyeOff class="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                  {{ t("discover.game.hidden", { hidden_by: hiddenBy }) }}
                </span>
                <span v-if="game.score !== null" class="discover-pill discover-rating-pill">
                  <IconStarFilled class="w-3.5 h-3.5" aria-hidden="true" />
                  {{ formatFixed(game.score, 1) }} <span class="discover-rating-note">{{ ratingNote }}</span>
                </span>
              </div>

              <section v-if="shownShots.length" aria-labelledby="discover-shots-label">
                <h3 id="discover-shots-label" class="discover-label">{{ t("discover.game.screenshots") }}</h3>
                <div class="discover-strip" role="group" :aria-label="t('discover.game.game_screenshots')">
                  <button
                    v-for="(image, index) in shownShots"
                    :key="image.full"
                    type="button"
                    class="discover-thumb"
                    :aria-label="t('discover.game.view_screenshot', { value: index + 1 })"
                    @click="lightboxIndex = index"
                  >
                    <img
                      :src="image.thumb"
                      :alt="t('discover.game.screenshot', { value: index + 1 })"
                      loading="lazy"
                      referrerpolicy="no-referrer"
                      class="discover-fade"
                      :class="{ 'discover-fade--in': loadedShots.has(image.full) }"
                      @load="markShotLoaded(image)"
                      @error="markShotFailed(image)"
                    />
                  </button>
                </div>
              </section>

              <!-- One section: the thread tags, then DLsite's genres as a second
                   group that names its source. -->
              <section v-if="game.tags.length || game.dlsite_genres?.length" aria-labelledby="discover-tags-label">
                <h3 id="discover-tags-label" class="discover-label">{{ t("discover.game.tags") }}</h3>
                <ul v-if="game.tags.length" class="discover-chips" :aria-label="t('discover.game.thread_tags')">
                  <!-- One Tab stop for the list (roving tabindex). -->
                  <li v-for="(tag, index) in game.tags" :key="tag">
                    <button
                      type="button"
                      class="discover-tag discover-tag--button"
                      :class="{ 'discover-tag--hidden': hiddenTag(tag) }"
                      data-discover-tag
                      data-filter-link="tag"
                      :data-tag-color="hiddenTag(tag) ? undefined : colorForTag(tag)"
                      :aria-haspopup="hiddenTag(tag) ? 'menu' : undefined"
                      :aria-label="hiddenTag(tag) ? t('discover.game.hidden_label', { tag }) : filterLinkName(tagTarget(tag))"
                      :title="hiddenTag(tag) ? undefined : filterLinkHint('tag')"
                      :tabindex="index === activeTag ? 0 : -1"
                      @focus="activeTag = index"
                      @keydown="onTagKeydown($event, tag, index)"
                      @click="chooseTag($event, tag)"
                      @contextmenu="openLinkMenu($event, tagTarget(tag), tagMenuItems(tag))"
                    ><IconEyeOff v-if="hiddenTag(tag)" class="w-3 h-3 shrink-0" aria-hidden="true" />{{ tag }}</button>
                  </li>
                </ul>
                <div v-if="game.dlsite_genres?.length" :class="{ 'discover-genres--after': game.tags.length }">
                  <h4 id="discover-genres-label" class="discover-sublabel">{{ t("discover.game.dlsite_genres") }}</h4>
                  <ul class="discover-chips" aria-labelledby="discover-genres-label">
                    <li v-for="genre in game.dlsite_genres" :key="genre" class="discover-tag discover-tag--dlsite">{{ genre }}</li>
                  </ul>
                </div>
              </section>

              <section v-if="game.overview?.trim()" aria-labelledby="discover-overview-label">
                <h3 id="discover-overview-label" class="discover-label">{{ t("discover.game.description") }}</h3>
                <p
                  id="discover-overview-text"
                  ref="overview"
                  class="discover-overview"
                  :class="{ 'discover-overview--folded': !overviewOpen, 'discover-overview--cut': !overviewOpen && overviewFolds }"
                >{{ game.overview }}</p>
                <button
                  v-if="overviewFolds"
                  ref="overviewMore"
                  type="button"
                  class="discover-more"
                  aria-controls="discover-overview-text"
                  :aria-expanded="overviewOpen ? 'true' : 'false'"
                  @click="toggleOverview"
                >
                  <IconChevronUp v-if="overviewOpen" class="w-4 h-4" aria-hidden="true" />
                  <IconChevronDown v-else class="w-4 h-4" aria-hidden="true" />
                  {{ overviewOpen ? t("discover.game.show_less") : t("discover.game.show_more") }}
                </button>
              </section>

              <section v-if="facts.length" aria-labelledby="discover-facts-label">
                <h3 id="discover-facts-label" class="discover-label">{{ t("discover.game.details") }}</h3>
                <dl class="discover-facts">
                  <div v-for="fact in facts" :key="fact.label" class="discover-fact">
                    <dt>{{ fact.label }}</dt>
                    <dd v-if="fact.link">
                      <button
                        type="button"
                        class="discover-fact-link"
                        :data-filter-link="fact.link"
                        :aria-label="filterLinkName({ kind: fact.link, value: fact.value })"
                        :title="filterLinkHint(fact.link)"
                        @click="followTarget({ kind: fact.link, value: fact.value })"
                        @contextmenu="openLinkMenu($event, { kind: fact.link, value: fact.value })"
                        @keydown="onLinkKeydown($event, { kind: fact.link, value: fact.value })"
                      >{{ fact.link === "engine" ? engineLabel(fact.value) : fact.value }}</button>
                    </dd>
                    <dd v-else>{{ fact.value }}</dd>
                  </div>
                </dl>
              </section>

              <section v-if="game.entries.length" aria-labelledby="discover-sites-label">
                <h3 id="discover-sites-label" class="discover-label">{{ t("discover.game.found") }}</h3>
                <ul>
                  <!-- The site's own title shows only when it differs from the
                       dialog's title (a Japanese DLsite title, for example). -->
                  <li v-for="entry in game.entries" :key="`${entry.site}:${entry.id}`" class="discover-site">
                    <div class="discover-site-text">
                      <span class="discover-site-name">{{ entry.name }}</span>
                      <span v-if="entry.site === 'lc' && entry.tier?.toLowerCase() === 'premium'" class="discover-plus">{{ t("discover.game.lc_plus_members_only") }}</span>
                      <span v-if="discoverEntryTitle(entry.title, game.title)" class="discover-site-title">{{ discoverEntryTitle(entry.title, game.title) }}</span>
                    </div>
                    <div v-if="entry.url" class="discover-site-links">
                      <button type="button" class="modal-toolbar-action ui-action-btn" :aria-label="t('discover.game.open_the_page', { entry: entry.name })" @click="openSite(entry.url)">
                        <IconExternalLink class="ui-action-icon" aria-hidden="true" />
                        {{ t("common.button.open") }}
                      </button>
                      <button type="button" class="modal-toolbar-action ui-action-btn" :title="t('discover.game.copy_the_page_link', { entry: entry.name })" :aria-label="t('discover.game.copy_the_page_link', { entry: entry.name })" @click="copyLink(entry.url)">
                        <IconCopy class="ui-action-icon" aria-hidden="true" />
                      </button>
                    </div>
                  </li>
                </ul>
                <div
                  v-if="actions?.wishlist && (game.identities?.length ?? 0) > 1"
                  class="discover-save-choice"
                  data-discover-save-choice
                >
                  <p class="discover-sublabel">{{ t("discover.game.wishlist_saves") }}</p>
                  <MatchIdentityPicker
                    :identities="game.identities ?? []"
                    :selected="wishlistSelection"
                    @toggle="toggleWishlistIdentity"
                  />
                  <p class="discover-save-hint">{{ t("discover.game.unselected_sites_stay_linked_through") }}</p>
                </div>
              </section>
            </div>
          </div>
        </template>
        <p class="sr-only" aria-live="polite">{{ announcement }}</p>
      </section>
    </div>
    <ContextMenu
      v-if="hideMenu"
      :title="hideMenu.title"
      :items="hideMenu.items"
      :x="hideMenu.x"
      :y="hideMenu.y"
      :trigger="hideMenu.trigger"
      @select="chooseHideItem"
      @close="hideMenu = null"
    />
    <ContextMenu
      v-if="linkMenu"
      :key="`${linkMenu.target.kind}:${linkMenu.target.value}`"
      :title="linkMenu.target.value"
      :items="linkMenuItems"
      :x="linkMenu.x"
      :y="linkMenu.y"
      :trigger="linkMenu.trigger"
      @select="chooseLinkMenuItem"
      @close="closeLinkMenu"
    />
    <TagColorPicker v-if="tagColorPicker" :key="tagColorPicker.tag" :tag="tagColorPicker.tag" :anchor="tagColorPicker.anchor" @close="tagColorPicker = null" />
    <ScreenshotLightbox :images="shownShots.map((image) => image.full)" :start-index="lightboxIndex" @close="lightboxIndex = null" />
  </Teleport>
</template>

<style scoped>
/* The dialog shell and the buttons match the Library game dialog
   (GameDetailModal.vue): same frame, close button and toolbar actions. */
.modal-content {
  background: var(--bg-surface);
  border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border));
  box-shadow: var(--shadow-modal);
  color: var(--text-primary);
  contain: layout paint;
}
.modal-close-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 2.375rem;
  height: 2.375rem;
  border-radius: var(--radius-lg);
  border: 1px solid var(--border);
  background: var(--bg-raised);
  color: var(--text-muted);
}
.modal-close-btn:hover {
  background: var(--bg-overlay);
  color: var(--text-primary);
}
.modal-toolbar-action {
  min-height: 2.375rem;
  padding: 0.5rem 0.75rem;
  border: var(--button-border-width) solid var(--quiet-button-border, var(--border));
  border-radius: var(--radius-lg);
  background: var(--quiet-button-bg, var(--bg-raised));
  color: var(--text-primary);
  font-size: 0.75rem;
  font-weight: 500;
}
.modal-toolbar-action:hover:not(:disabled, [aria-disabled="true"]) {
  background: var(--quiet-button-hover-bg, var(--bg-overlay));
  border-color: var(--button-hover-border, var(--border-hover));
  color: var(--button-hover-text, var(--text-primary));
}
/* Download game is the one filled accent action. */
.modal-toolbar-action--primary {
  background: var(--brand);
  border-color: var(--brand);
  color: var(--on-brand);
  font-weight: 600;
}
.modal-toolbar-action--primary:hover:not(:disabled, [aria-disabled="true"]) {
  background: var(--brand);
  border-color: var(--brand);
  color: var(--on-brand);
  filter: brightness(1.08);
}
/* Download update: the fixed update green (Fixed Green Rule), never the accent. */
.modal-toolbar-action--update {
  background: var(--play);
  border-color: var(--play);
  color: var(--on-play);
  font-weight: 600;
}
.modal-toolbar-action--update:hover:not(:disabled, [aria-disabled="true"]) {
  background: var(--play);
  border-color: var(--play);
  color: var(--on-play);
  filter: brightness(1.15);
}
/* A busy or unavailable action (aria-disabled) looks like every disabled
   button in the app (.ui-card-btn:disabled in style.css): a flat raised fill,
   muted text and a dashed edge, never faded. A filled Download loses its
   accent or green too, because a faded fill still looks clickable. The note
   under the actions says why Download is off. It stays focusable, and its
   focus ring keeps full strength. Declared after the filled kinds so it wins. */
.modal-toolbar-action[aria-disabled="true"] {
  background: var(--bg-raised);
  border-style: dashed;
  border-color: var(--border-hover);
  color: var(--text-muted);
  filter: none;
  cursor: not-allowed;
}
.modal-toolbar-action[aria-busy="true"] {
  cursor: progress;
}
.modal-toolbar-action:focus-visible,
.discover-thumb:focus-visible,
.discover-more:focus-visible,
.modal-close-btn:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}

/* The header does not scroll. Narrow windows: the title and Close share the
   first row and the actions take the whole second row. From 768px the actions
   sit between the title and Close (at most two actions, so the title keeps
   about 20rem). The note and the error take full rows under them; they are
   placed only when shown, so no empty row adds a gap. */
.discover-header {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  grid-template-areas:
    "heading close"
    "actions actions";
  align-items: start;
  gap: 0.75rem 1rem;
  flex-shrink: 0;
  padding: 1rem;
  border-bottom: 1px solid var(--border);
}
/* Loading and load errors: no actions row and nothing under the header. */
.discover-header--alone {
  grid-template-areas: "heading close";
  border-bottom: none;
}
.discover-heading {
  grid-area: heading;
  min-width: 0;
}
.discover-close {
  grid-area: close;
}
/* Centers the loading line and the error title on Close. */
.discover-loading {
  min-height: 2.5rem;
}
.discover-state-title {
  padding-top: 0.5rem;
}
.discover-title {
  /* Centers the first line on the 2.5rem Close button beside it. */
  padding-top: 0.55rem;
  font-size: 1.125rem;
  font-weight: var(--dialog-title-weight);
  letter-spacing: var(--dialog-title-tracking);
  line-height: 1.3;
  overflow-wrap: anywhere;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.discover-subtitle {
  margin-top: 0.125rem;
  overflow: hidden;
  color: var(--text-secondary);
  font-size: 0.875rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}
/* One line under the title; it wraps between facts in narrow windows. The
   status takes the Library's thread-status colors. Every fact has a
   separator in front; the list starts one separator to the left and the line
   clips it, so no line starts with a dot after a wrap. */
.discover-factline {
  margin-top: 0.375rem;
  overflow: hidden;
  color: var(--text-secondary);
  font-size: 0.8125rem;
  line-height: 1.4;
}
.discover-factline-list {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  margin-left: -1rem;
}
.discover-factline-list > * {
  position: relative;
  min-width: 0;
  padding-left: 1rem;
  overflow-wrap: anywhere;
}
.discover-factline-list > *::before {
  content: "·";
  content: "·" / "";
  position: absolute;
  left: 0;
  width: 1rem;
  color: var(--text-muted);
  text-align: center;
}
.discover-factline-status {
  color: var(--text-primary);
  font-weight: 600;
}
.discover-factline-status[data-status="completed"] {
  color: var(--success-text);
}
.discover-factline-status[data-status="onhold"] {
  color: var(--warning-text);
}
.discover-factline-status[data-status="abandoned"] {
  color: var(--danger-text);
}
.discover-factline-version {
  font-family: var(--font-data);
  font-size: 0.75rem;
}
.discover-factline-updated {
  font-variant-numeric: tabular-nums;
}
/* The header's side padding matches the sections below it. */
@media (min-width: 641px) {
  .discover-header {
    padding: 1.25rem 1.5rem;
  }
  .discover-header--alone {
    padding: 1.5rem;
  }
}
@media (min-width: 768px) {
  .discover-header {
    grid-template-columns: minmax(0, 1fr) auto auto;
    grid-template-areas: "heading actions close";
    gap: 0.75rem 1.25rem;
  }
  .discover-header--alone {
    grid-template-areas: "heading . close";
  }
  .discover-loading {
    min-height: 2.375rem;
  }
  .discover-state-title {
    padding-top: 0.45rem;
  }
  /* The larger title, centered on the 2.375rem buttons. */
  .discover-title {
    padding-top: 0.3rem;
    font-size: 1.25rem;
  }
}
.discover-actions {
  grid-area: actions;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.discover-error {
  grid-column: 1 / -1;
  color: var(--danger-text);
}
.discover-version {
  grid-column: 1 / -1;
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 0.25rem 0.75rem;
  min-width: 0;
  color: var(--text-secondary);
}
.discover-version-change {
  min-width: 0;
  overflow-wrap: anywhere;
}
.discover-version-new {
  color: var(--success-text);
  font-weight: 600;
}
.discover-version-current {
  color: var(--text-primary);
  overflow-wrap: anywhere;
}
.discover-version-state {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  align-self: center;
}
.discover-version-icon {
  width: 0.875rem;
  height: 0.875rem;
  flex-shrink: 0;
  color: var(--success-text);
}
.discover-note {
  grid-column: 1 / -1;
  max-width: 65ch;
  color: var(--text-secondary);
  line-height: 1.45;
}
.discover-load-detail {
  max-width: 65ch;
  color: var(--text-secondary);
}

.discover-hero {
  background: linear-gradient(135deg, var(--bg-raised), var(--bg-inset));
}
/* 16:7, but never more than 30% of the window: on short windows the top of
   the screenshot strip stays in view. The image is cropped from its top. */
.discover-hero--image {
  aspect-ratio: 16 / 7;
  max-height: calc(var(--app-vh) * 0.3);
}
/* No cover and no screenshot: a thin band in the title's color, with small
   initials, instead of an empty 16:7 slab. */
.discover-hero--band {
  height: 4rem;
}
/* Sections sit 1.75rem apart; a heading sits 0.5rem over its content. */
.discover-sections {
  display: flex;
  flex-direction: column;
  gap: 1.75rem;
  padding: 1.5rem;
}
/* Section headings: the Library dialog's label (sentence case, secondary
   color), one weight up because here they are the only structure. */
.discover-label {
  margin-bottom: 0.5rem;
  color: var(--text-secondary);
  font-size: 0.75rem;
  font-weight: 600;
  line-height: 1rem;
}
/* About 80 characters a line: Inter's "0" is wider than its average letter. */
.discover-overview {
  max-width: 60ch;
  color: var(--text-secondary);
  font-size: 0.875rem;
  line-height: 1.625;
  white-space: pre-line;
  overflow-wrap: anywhere;
}
/* Seven lines. A height, not line-clamp: line-clamp puts its "…" on the
   empty line between two paragraphs. The last line fades out only when text
   is cut. */
.discover-overview--folded {
  max-height: calc(7 * 1.625em);
  overflow: hidden;
}
.discover-overview--cut {
  mask-image: linear-gradient(to bottom, #000 calc(100% - 3.25em), transparent);
}
/* A text button: no frame, so it does not compete with the header actions.
   The negative margin keeps the label on the text's edge; the padding is the
   hit area. No animation: the text opens at once. */
.discover-more {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  min-height: 2rem;
  margin: 0.25rem 0 0 -0.5rem;
  padding: 0.25rem 0.5rem;
  border-radius: var(--radius-lg);
  color: var(--text-primary);
  font-size: 0.8125rem;
  font-weight: 600;
}
.discover-more:hover {
  background: var(--bg-raised);
}
.discover-more:active {
  background: var(--bg-overlay);
}
/* The state and rating pills match the Library's state pills (GameRow.vue):
   outlined and quiet, so Download stays the only filled control. */
.discover-pill {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0.15rem 0.45rem;
  background: var(--bg-raised);
  color: var(--text-primary);
  font-size: 0.75rem;
  font-weight: 700;
  line-height: 1.2;
}
.discover-library-pill svg {
  color: var(--text-secondary);
}
.discover-hidden-pill {
  max-width: 100%;
  overflow-wrap: anywhere;
}
.discover-rating-note {
  color: var(--text-secondary);
  font-weight: 500;
}
.discover-rating-pill svg {
  color: var(--warning-text);
}
.discover-plus {
  display: inline-flex;
  align-items: center;
  border: 1px solid var(--brand-deep);
  border-radius: var(--radius-sm);
  padding: 0.05rem 0.35rem;
  background: var(--brand-glow);
  /* The accent alone on its own tint is under 4.5:1 in the light theme; a
     share of the text color keeps every accent above it in both themes. */
  color: color-mix(in oklab, var(--brand) 70%, var(--text-primary));
  font-size: 0.75rem;
  font-weight: 700;
  line-height: 1.2;
}
/* Label over value, two to three across, so seven facts take three rows. */
.discover-facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.75rem 1.5rem;
  font-size: 0.875rem;
}
@media (min-width: 641px) {
  .discover-facts {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
.discover-fact {
  min-width: 0;
}
.discover-facts dt {
  color: var(--text-muted);
  font-size: 0.75rem;
}
.discover-facts dd {
  margin-top: 0.125rem;
  color: var(--text-primary);
  overflow-wrap: anywhere;
}
.discover-fact-link {
  max-width: 100%;
  /* A taller target without a taller row. */
  margin-block: -0.125rem;
  padding-block: 0.125rem;
  border-radius: var(--radius-sm);
  text-align: start;
  overflow-wrap: anywhere;
  text-decoration: underline;
  text-decoration-color: var(--border-control);
  text-underline-offset: 0.2em;
}
.discover-fact-link:hover {
  text-decoration-color: currentColor;
}
.discover-fact-link:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
/* The padding keeps a focused thumbnail's ring (2px plus a 2px offset) inside
   the scroll box, which clips on both axes; the margin puts the thumbnails
   back on the section's edge. */
.discover-strip {
  display: flex;
  gap: 0.5rem;
  overflow-x: auto;
  margin: -0.25rem;
  padding: 0.25rem 0.25rem 0.5rem;
}
/* A fixed 16:9 frame, so the strip has its final size before the images load. */
.discover-thumb {
  flex: 0 0 auto;
  width: calc(6rem * 16 / 9);
  height: 6rem;
  border-radius: var(--radius-lg);
  overflow: hidden;
  border: 1px solid var(--border);
  background: linear-gradient(135deg, var(--bg-raised), var(--bg-inset));
  padding: 0;
}
.discover-thumb:hover {
  border-color: var(--brand);
}
.discover-thumb img {
  width: 100%;
  height: 100%;
  display: block;
  object-fit: cover;
}
.discover-fade {
  opacity: 0;
  transition: opacity var(--motion-base) ease-out;
}
.discover-fade--in {
  opacity: 1;
}
@media (prefers-reduced-motion: reduce) {
  .discover-fade {
    transition: none;
  }
}
.discover-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 0.375rem;
}
.discover-tag {
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  padding: 0.15rem 0.55rem;
  background: var(--bg-raised);
  color: var(--text-secondary);
  font-size: 0.75rem;
  line-height: 1.2;
}
/* A thread tag shows the games with it; its menu has Set color and Hide tag. */
.discover-tag--button {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  min-height: 1.75rem;
  text-align: start;
}
.discover-tag--button:hover {
  border-color: var(--border-hover);
  color: var(--text-primary);
}
.discover-tag--button[data-tag-color] {
  border-color: var(--tag-border);
  background: var(--tag-bg);
  color: var(--tag-text);
}
.discover-tag--button[data-tag-color]:hover {
  border-color: var(--tag-text);
}
.discover-tag--button:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.discover-tag--hidden {
  border-style: dashed;
  border-color: var(--border-control);
}
@media (pointer: coarse) {
  .discover-tag--button {
    min-height: 2.75rem;
  }
}
/* DLsite's genres: the same chip without the fill, under their own label. */
.discover-tag--dlsite {
  background: transparent;
}
.discover-genres--after {
  margin-top: 0.875rem;
}
.discover-sublabel {
  margin-bottom: 0.375rem;
  color: var(--text-muted);
  font-size: 0.75rem;
  font-weight: 500;
}
/* A plain list with rules between the rows, not a stack of cards. The name
   is on the left; Open and Copy stay together on the right, so they line up
   from row to row. */
.discover-site {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  min-height: 3rem;
  padding: 0.375rem 0;
}
.discover-site + .discover-site {
  border-top: 1px solid var(--border);
}
/* The first row sits under its heading like any section's content. */
.discover-site:first-child {
  padding-top: 0;
}
.discover-site:last-child {
  padding-bottom: 0;
}
.discover-site-text {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 0.125rem 0.5rem;
  min-width: 0;
}
.discover-site-links {
  display: flex;
  flex-shrink: 0;
  gap: 0.5rem;
  margin-left: auto;
}
.discover-site-name {
  font-size: 0.875rem;
  font-weight: 600;
}
.discover-site-title {
  flex-basis: 100%;
  color: var(--text-secondary);
  font-size: 0.75rem;
  overflow-wrap: anywhere;
}

/* Narrow windows: tap targets of at least 40px. */
@media (max-width: 767px) {
  .modal-close-btn {
    width: 2.5rem;
    height: 2.5rem;
  }
  .modal-toolbar-action,
  .discover-more {
    min-height: 2.5rem;
  }
}
@media (max-width: 640px) {
  .discover-sections {
    padding: 1rem;
  }
}
.discover-save-choice {
  margin-top: 0.75rem;
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
}

.discover-save-hint {
  font-size: 0.75rem;
  color: var(--text-muted);
}
</style>
