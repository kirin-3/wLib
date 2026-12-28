<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { useKeptScroll, useKeptValue, usePageResume } from "../composables/usePageResume";
import { keepValue, resumeKnown } from "../utils/pageResume";
import { refreshEventGameIds } from "../utils/libraryRefresh";
import { useSitesOff } from "../composables/useSitesOff";
// Discover: browse, search and filter the installed game catalog. Results come
// from the device-local Discover index in pages; only the cards near the
// visible area are in the page (utils/libraryWindow.ts), as in the Library.
import { onScopeDispose, computed, nextTick, onMounted, onUnmounted, ref, shallowRef, useTemplateRef, watch } from "vue";
import { useRouter } from "vue-router";
import {
  IconBan,
  IconChecks,
  IconChevronDown,
  IconCircleCheck,
  IconCompass,
  IconEyeOff,
  IconFilterFilled,
  IconLoader2,
  IconPlayerPause,
  IconProgress,
  IconRefresh,
  IconSparkles,
  IconX,
  IconZoom,
} from "@tabler/icons-vue";
import FilterPill from "../components/FilterPill.vue";
import DiscoverCardView from "../components/discover/DiscoverCard.vue";
import HiddenListDialog from "../components/discover/HiddenListDialog.vue";
import SavedSearchRow from "../components/discover/SavedSearchRow.vue";
import SearchNameField from "../components/discover/SearchNameField.vue";
import TasteDialog from "../components/discover/TasteDialog.vue";
import DiscoverGameModal from "../components/modals/DiscoverGameModal.vue";
import ContextMenu from "../components/ContextMenu.vue";
import TagColorPicker from "../components/TagColorPicker.vue";
import { colorForTag, loadTagColors } from "../utils/tagColors";
import { useDiscoverHidden } from "../composables/useDiscoverHidden";
import { useDiscoverSeen } from "../composables/useDiscoverSeen";
import { useDiscoverTaste } from "../composables/useDiscoverTaste";
import { useDiscoverWishlist } from "../composables/useDiscoverWishlist";
import { useSavedSearchActions } from "../composables/useSavedSearchActions";
import { copyLink } from "../utils/copyLink";
import { discoverCardMenuItems, type DiscoverMenuAction } from "../utils/discoverCardMenu";
import { focusIndexAfterHide, hiddenReasonOf, hiddenTagKeys, withoutHiddenTags } from "../utils/discoverHidden";
import { discoverSinceText, NO_ADDED, usableDiscoverSorts, usableDiscoverView } from "../utils/discoverSeen";
import { discoverCountText } from "../utils/discoverTaste";
import { f95ThreadUrl, lcThreadUrl } from "../utils/threadLinks";
import { libraryOpenQuery } from "../utils/storeLinks";
import { dismissToast, notifyError, notifyUndo } from "../utils/toast";
import { engineLabel } from "../utils/engines";
import { discoverFilterView, dropFilter, filterMessage, focusIsFree, handOverFilter, takeFilter, type FilterLink } from "../utils/filterLinks";
import { useFiltersPane } from "../composables/useFiltersPane";
import { useEventListener } from "../composables/useEventListener";
import { formatDate, formatFixed, formatList, formatNumber, t, tCountPlain } from "../i18n";
import { modalStack } from "../utils/modalKeyboard";
import { onRadioGroupKeydown } from "../utils/radioGroup";
import { isSearchShortcut } from "../utils/searchShortcut";
import {
  api,
  type DiscoverAdded,
  type DiscoverCard,
  type DiscoverFiltersResponse,
  type DiscoverHiddenKind,
  type DiscoverQuery,
  type DiscoverSort,
  type DiscoverStatus,
  type DiscoverStatusResponse,
} from "../services/api";
import { controllerFocusText, refreshControllerHints, useControllerActions } from "../utils/controllerActions";
import { focusCandidates } from "../utils/spatialFocus";
import { tvModeActive } from "../utils/tvMode";
import { toCssPx } from "../utils/interfaceScalePreference";
import { useWindowCssWidth } from "../utils/windowWidth";
import {
  FOCUS_HOLD_MS,
  createFirstFrame,
  gridColumnCount,
  keptDiscoverWindow,
  measuredPitch,
  nextMetrics,
  renderWindow,
  sameWindow,
  showsOtherGames,
  type RenderWindow,
  type WindowMetrics,
  type WindowView,
} from "../utils/libraryWindow";
import {
  DISCOVER_RATING_STEPS,
  DISCOVER_SITES,
  DISCOVER_STATUSES,
  HIDE_LIBRARY_LABEL,
  NEW_GAMES_LABEL,
  activeDiscoverFilterCount,
  clearDiscoverFilters,
  describeDiscoverNoResults,
  discoverFilterChips,
  discoverQuery,
  discoverQueryKey,
  discoverResultsView,
  discoverSectionCounts,
  discoverSession,
  discoverShowGamesLabel,
  discoverTagKey,
  discoverLanguageLabel,
  discoverLanguageList,
  discoverTagList,
  excludeSite,
  excludeTag,
  includeSite,
  includeTag,
  readDiscoverView,
  removeDiscoverFilter,
  siteState,
  tagPillState,
  toggleDiscoverSection,
  toggleEngine,
  toggleLanguage,
  toggleStatus,
  UNKNOWN_LANGUAGE_LABEL,
  writeDiscoverView,
  type DiscoverFilterChip,
  type DiscoverFilterSection,
  type DiscoverSession,
  type DiscoverRatingStep,
  type DiscoverViewState,
} from "../utils/discoverView";

const router = useRouter();

const view = ref<DiscoverViewState>(readDiscoverView());
watch(view, (state) => writeDiscoverView(state), { deep: true });
// Whether the catalog says when it added its games. Without dates, "New games"
// and "Recently added" are gone and do nothing, like a filter for a site that
// is turned off in Settings; `view` keeps the choices.
const dates = ref(!discoverSession.queryKey || !!discoverSession.added.until);
const sitesOff = useSitesOff();
const usableView = computed(() => usableDiscoverView(view.value, dates.value, sitesOff.value));
const search = ref(discoverSession.search);
watch(search, (text) => { discoverSession.search = text; });
// Not a filter: off after each start, and Clear filters leaves it alone.
const showHidden = ref(discoverSession.showHidden);
watch(showHidden, (on) => { discoverSession.showHidden = on; });
const { hidden, revision: hiddenRevision, load: loadHidden, hide, unhide } = useDiscoverHidden();
const hiddenTags = computed(() => hiddenTagKeys(hidden.value));
// A tag that gets hidden is no filter any more.
watch(hidden, (list) => { view.value = withoutHiddenTags(view.value, list); }, { immediate: true });

// Saved searches: the pill row, and "Save search" in the chip row.
const savedSearches = useSavedSearchActions({
  view,
  usable: usableView,
  search,
  hidden,
  root: () => scope.value,
  focusSearch: () => searchInput.value?.focus(),
  // One click, not typing: the results load at once.
  loaded: () => { typed = false; },
});
const { saved, active: activeSaved, canSave: canSaveSearch, saveOpen: saveSearchOpen } = savedSearches;
const savedSearchRow = useTemplateRef<InstanceType<typeof SavedSearchRow>>("savedSearchRow");
const saveSearchButton = useTemplateRef<HTMLButtonElement>("saveSearchButton");
function closeSaveSearch(): void {
  saveSearchOpen.value = false;
  void nextTick(() => saveSearchButton.value?.focus());
}
/** Controller B closes an open name field. */
function closeNameField(): boolean {
  if (savedSearchRow.value?.closeField()) return true;
  if (!saveSearchOpen.value) return false;
  closeSaveSearch();
  return true;
}

const status = ref<DiscoverStatusResponse | null>(null);
const filterOptions = ref<DiscoverFiltersResponse | null>(null);
const games = shallowRef<DiscoverCard[]>([]);
// The sort the shown cards are in. It changes with the cards, not with the
// select, so the old cards keep their dates while a new sort loads.
const cardsSort = ref<DiscoverSort>(view.value.sort);
const total = ref(0);
/** How many matching games are on the Hidden list. */
const hiddenTotal = ref(0);
const nextOffset = ref<number | null>(null);
// "For you": the token of the order the shown cards are in. Further pages send
// it, so the order holds; a first page asks for a new order. `enough` is false
// while wLib does not know the user's taste.
const { revision: tasteRevision, refresh: refreshTaste } = useDiscoverTaste();
let ranking = "";
const enough = ref(true);
const sortChoice = computed({
  get: () => usableView.value.sort,
  set: (sort: DiscoverSort) => { view.value.sort = sort; },
});
const forYou = computed(() => sortChoice.value === "for_you");
/** The taste choices the shown order follows. */
let shownTaste = tasteRevision.value;
// The new games: the dates that came with the shown cards, and whether these
// cards are only the new games.
const added = shallowRef<DiscoverAdded>(NO_ADDED);
const cardsNew = ref(false);
const loading = ref(false);
/** The running request loads the first page of a new query. */
const loadingFirstPage = ref(false);
const loadError = ref("");
/** The offset of the page that failed, so Try again loads that page. */
const loadErrorOffset = ref(0);
const retrying = ref(false);
const tagSearch = ref("");

const ready = computed(() => status.value?.ready === true);
const catalogOff = computed(() => status.value !== null && status.value.enabled === false);
const notInstalled = computed(() => status.value !== null && status.value.enabled !== false && !status.value.installed);
const building = computed(() => status.value !== null && !!status.value.installed && !status.value.ready);
const filterCount = computed(() => activeDiscoverFilterCount(usableView.value));
const filterChips = computed(() => discoverFilterChips(usableView.value));
const noResults = computed(() => describeDiscoverNoResults(search.value, filterChips.value, undefined, hiddenTotal.value, cardsSort.value === "for_you"));
// "without your games" is about the shown cards, so it follows their sort.
const countText = computed(() => discoverCountText(
  total.value, hiddenTotal.value, cardsSort.value === "for_you", cardsNew.value ? discoverSinceText(added.value.since) : "",
));
const tasteUnknown = computed(() => forYou.value && cardsSort.value === "for_you" && !enough.value && results.value.body !== "error");
// The sites the catalog covers, and the date of the installed catalog.
const subtitle = computed(() => {
  const names = DISCOVER_SITES.map((site) => site.label);
  const sites = t("discover.page.games_from", { sites: formatList(names) });
  const built = status.value?.built_at ? new Date(status.value.built_at) : null;
  if (!built || Number.isNaN(built.getTime())) return sites;
  return `${sites} ${t("discover.page.catalog_from", { date: formatDate(built, { dateStyle: "medium" }) })}`;
});
// The full search hint needs about 23rem; a phone-width window gets the short one.
const windowWidth = useWindowCssWidth();
// TV mode puts the search and the controls on one row, so the search gets the short hint.
const searchPlaceholder = computed(() =>
  windowWidth.value < 480 || tvModeActive.value ? t("discover.page.search_title_or_developer") : t("discover.page.search_by_title_original_title"),
);
const filtersButtonLabel = computed(() => (filterCount.value > 0 ? t("discover.page.filters_active", { filter_count: filterCount.value }) : t("discover.page.filters")));
const query = computed(() => discoverQuery(usableView.value, search.value, 0, showHidden.value));
const queryKey = computed(() => discoverQueryKey(query.value));

// The top tags, every chosen tag, and the rest after "Show all". The full
// list is a few hundred pills at most, so it has no cap.
const showAllTags = ref(false);
const tagList = computed(() => discoverTagList(filterOptions.value?.tags ?? [], view.value, tagSearch.value, showAllTags.value, hiddenTags.value));
const showAllLanguages = ref(false);
const languageList = computed(() => discoverLanguageList(filterOptions.value?.languages ?? [], view.value, showAllLanguages.value));
const unknownLanguageCount = computed(() => filterOptions.value?.unknown_language_count ?? 0);
const sectionCounts = computed(() => discoverSectionCounts(view.value));
const toggleSection = (section: DiscoverFilterSection) => { view.value = toggleDiscoverSection(view.value, section); };
// Status and rating show as pills with the Library's icons, so both filter
// panes look the same.
const statusIcons: Record<DiscoverStatus, typeof IconCircleCheck> = {
  ongoing: IconProgress,
  completed: IconCircleCheck,
  onhold: IconPlayerPause,
  abandoned: IconBan,
};
const statusCount = (key: DiscoverStatus) => filterOptions.value?.statuses?.find((item) => item.key === key)?.count;
const ratingSteps = DISCOVER_RATING_STEPS.filter((step): step is Exclude<DiscoverRatingStep, ""> => step !== "");
/** A second click on the picked step shows every rating again. */
const toggleRating = (step: DiscoverRatingStep) => { view.value = { ...view.value, minRating: view.value.minRating === step ? "" : step }; };
// Each section heading's clear button.
const clearSection = (section: DiscoverFilterSection) => {
  const v = view.value;
  if (section === "sources") view.value = { ...v, includeSites: [], excludeSites: [] };
  else if (section === "status") view.value = { ...v, statuses: [] };
  else if (section === "rating") view.value = { ...v, minRating: "" };
  else if (section === "engines") view.value = { ...v, includeEngines: [] };
  else if (section === "languages") view.value = { ...v, includeLanguages: [], unknownLanguage: false };
  else view.value = { ...v, includeTags: [], excludeTags: [] };
  // The button goes away with the filters, so the heading takes its focus.
  void nextTick(() => {
    if (focusIsFree(null)) document.querySelector<HTMLElement>(`[aria-controls="discover-filter-${section}"]`)?.focus();
  });
};
/** "No filters on", "1 filter on", "3 filters on". */
const filtersOnLabel = (count: number) => (count === 0 ? t("discover.page.no_filters") : tCountPlain("discover.page.filters_on", count));

// The filter pane: beside the cards in wide windows (its open state is saved),
// a drawer over them in narrow ones, as in the Library.
const filtersPane = useTemplateRef<HTMLElement>("filtersPane");
const inlineFiltersOpen = computed({
  get: () => view.value.filtersOpen,
  set: (open: boolean) => { view.value.filtersOpen = open; },
});
const { asDrawer: filtersAsDrawer, drawerOpen: filtersDrawerOpen, shown: filtersShown, closeDrawer: closeFiltersDrawer, toggle: toggleFilters } =
  useFiltersPane(filtersPane, inlineFiltersOpen);

// The closed pane is empty until it opens for the first time.
const filtersBuilt = ref(filtersShown.value);
watch(filtersShown, (shown) => { if (shown) filtersBuilt.value = true; }, { flush: "sync" });

// --- Loading results ---------------------------------------------------------
let request = 0;
const pageQuery = (offset: number, token: string): DiscoverQuery => ({
  ...discoverQuery(usableView.value, search.value, offset, showHidden.value),
  ...(token && forYou.value ? { ranking: token } : {}),
});
/** The library changed while a page loaded: its cards can be out of date. */
let changedWhileLoading = false;
/**
 * Load one page. True when this page loaded. `keepError` leaves the error card
 * on screen while Try again runs, so its button keeps focus.
 */
async function loadPage(offset: number, keepError = false): Promise<boolean> {
  const ticket = ++request;
  loading.value = true;
  loadingFirstPage.value = offset === 0;
  if (!keepError) loadError.value = "";
  const key = queryKey.value;
  const { sort, newOnly } = usableView.value;
  const revision = hiddenRevision.value;
  const taste = tasteRevision.value;
  const token = offset === 0 ? resumedRanking : ranking;
  resumedRanking = "";
  const result = await api.searchDiscover(pageQuery(offset, token));
  if (ticket !== request) return false;
  loading.value = false;
  loadingFirstPage.value = false;
  if (!result.success) {
    // The "not ready" and "turned off" messages are plain text; any other
    // error is a database message that means nothing to the user.
    const known = result.error_code === "not_ready" || result.error_code === "catalog_off";
    if (!known && result.error) console.warn("Discover search failed:", result.error);
    loadError.value = known && result.error ? result.error : t("discover.page.could_not_search_the_catalog");
    loadErrorOffset.value = offset;
    focusFirstResult = false;
    if (known) void refreshStatus();
    // The Hidden list changed while this next page loaded: the cards above are
    // out of date. After a failed first page, Try again loads them anyway.
    else if (offset > 0 && shownRevision !== hiddenRevision.value) void refreshLoaded();
    return false;
  }
  loadError.value = "";
  if (offset > 0 && (result.ranking ?? "") !== token) {
    // The order is gone (wLib keeps two), and this page is from a new one.
    ranking = result.ranking ?? "";
    void refreshLoaded(offset + (result.games?.length ?? 0));
    return true;
  }
  const page = result.games ?? [];
  const before = games.value;
  games.value = offset === 0 ? page : [...games.value.slice(0, offset), ...page];
  cardsSort.value = sort;
  // The first page: games of a catalog that installs later stay new.
  if (offset === 0) showAdded(result.added, newOnly);
  total.value = result.total ?? games.value.length;
  hiddenTotal.value = result.hidden_total ?? 0;
  nextOffset.value = result.next_offset ?? null;
  ranking = result.ranking ?? "";
  enough.value = result.enough !== false;
  if (offset === 0) shownTaste = taste;
  keepResults(key);
  if (offset === 0) hiddenListShown(revision, before);
  if (offset === 0 && focusFirstResult) void focusLinkResult(true);
  if (shownRevision !== hiddenRevision.value || changedWhileLoading) void refreshLoaded();
  else loadWantedCards();
  return true;
}

function showAdded(dated: DiscoverAdded = NO_ADDED, newOnly: boolean): void {
  added.value = dated;
  cardsNew.value = newOnly;
  // A newer catalog can have dates now, or none any more.
  dates.value = !!dated.until;
}

function keepResults(key: string): void {
  Object.assign(discoverSession, {
    queryKey: key, games: games.value, total: total.value, hiddenTotal: hiddenTotal.value, nextOffset: nextOffset.value,
    ranking, enough: enough.value, tasteRevision: shownTaste, added: added.value,
  });
}

/** The "For you" order the page had before it was unloaded in the tray; the first request takes it. */
let resumedRanking = "";
/** As many cards as the page showed before it was unloaded in the tray. */
let wantedCards: { key: string; count: number } | null = null;
function loadWantedCards(): void {
  if (!wantedCards) return;
  const next = nextOffset.value;
  if (wantedCards.key === queryKey.value && next !== null && games.value.length < wantedCards.count) void loadPage(next);
  else wantedCards = null;
}

const results = computed(() =>
  discoverResultsView({
    loading: loading.value,
    firstPage: loadingFirstPage.value,
    error: loadError.value,
    errorOffset: loadErrorOffset.value,
    total: total.value,
    shown: games.value.length,
  }),
);

// The old cards dim only when the new page takes a moment, so a fast answer
// does not flash. A timer, not a CSS delay: the motion setting turns off
// transitions, and the delay must stay.
const refreshCue = ref(false);
let refreshCueTimer: ReturnType<typeof setTimeout> | undefined;
watch(() => results.value.refreshing, (refreshing) => {
  clearTimeout(refreshCueTimer);
  if (refreshing) refreshCueTimer = setTimeout(() => { refreshCue.value = true; }, 150);
  else refreshCue.value = false;
});

/** Try the failed page again. On success, focus goes to its first card. */
async function retryLoad(): Promise<void> {
  if (retrying.value) return;
  retrying.value = true;
  const offset = loadErrorOffset.value;
  if (offset === 0) {
    discoverSession.scrollTop = 0;
    scroller.value?.scrollTo({ top: 0 });
  }
  const loaded = await loadPage(offset, true);
  retrying.value = false;
  if (!loaded) return;
  await nextTick();
  const key = games.value[offset]?.key;
  if (key) scroller.value?.querySelector<HTMLElement>(`[data-discover-key="${CSS.escape(key)}"]`)?.focus();
}

function loadFirstPage(): void {
  discoverSession.scrollTop = 0;
  scroller.value?.scrollTo({ top: 0 });
  void loadPage(0);
}

// The revision of the Hidden list that the shown cards follow. A page request
// that was on its way during a hide holds the old list, so the refresh runs
// again after it.
let shownRevision = hiddenRevision.value;
watch(hiddenRevision, () => void refreshLoaded());
/** The shown range now follows `revision`; a hide can have taken the focused card. */
function hiddenListShown(revision: number, before: readonly DiscoverCard[]): void {
  const changed = revision !== shownRevision;
  shownRevision = revision;
  if (changed) keepCardFocus(before);
}

/**
 * Load the same range again after the library or the Hidden list changed, or
 * the first `wanted` games after the order was lost.
 */
async function refreshLoaded(wanted = games.value.length): Promise<void> {
  if (!ready.value) return;
  if (loading.value) { changedWhileLoading = true; return; }
  changedWhileLoading = false;
  const count = Math.max(wanted, 1);
  const ticket = ++request;
  const { sort, newOnly } = usableView.value;
  const revision = hiddenRevision.value;
  const taste = tasteRevision.value;
  let token = ranking;
  let restarts = 0;
  let known = true;
  let dated: DiscoverAdded | undefined;
  let fresh: DiscoverCard[] = [];
  let totalCount = total.value;
  let hiddenCount = hiddenTotal.value;
  let next: number | null = null;
  for (let offset = 0; offset < count; offset += 120) {
    const result = await api.searchDiscover(pageQuery(offset, token));
    if (ticket !== request) return;
    if (!result.success) {
      // Only markers can be old: keep the cards. A hidden game must not stay,
      // so load from the start, which also shows the error and Try again.
      // Nor cards of an order that is gone: the next page would not fit them.
      if (shownRevision !== hiddenRevision.value || token !== discoverSession.ranking) loadFirstPage();
      return;
    }
    const answered = result.ranking ?? "";
    if (answered !== token) {
      token = answered;
      if (offset > 0) {
        // The earlier pages are from another order: start again, but not forever.
        if (++restarts > 3) { loadFirstPage(); return; }
        fresh = [];
        offset = -120;
        continue;
      }
    }
    known = result.enough !== false;
    if (offset === 0) dated = result.added;
    fresh.push(...(result.games ?? []));
    totalCount = result.total ?? fresh.length;
    hiddenCount = result.hidden_total ?? 0;
    next = result.next_offset ?? null;
    if (next === null) break;
  }
  const before = games.value;
  games.value = fresh;
  cardsSort.value = sort;
  showAdded(dated, newOnly);
  total.value = totalCount;
  hiddenTotal.value = hiddenCount;
  nextOffset.value = next;
  if (token !== discoverSession.ranking) shownTaste = taste;
  ranking = token;
  enough.value = known;
  keepResults(queryKey.value);
  hiddenListShown(revision, before);
  // "For you" also loses a card that went to the wishlist.
  if (sort === "for_you") keepCardFocus(before);
}

/** The taste choices changed: load the new order. The open window does it when it closes. */
function followTaste(): void {
  if (forYou.value && ready.value && !tasteOpen.value && shownTaste !== tasteRevision.value) loadFirstPage();
}
watch(tasteRevision, followTaste);

// "Mark all as seen" covers the whole catalog, not only the shown games. The
// button keeps its place and its focus when the list gets empty.
const { revision: seenRevision, marking: markingSeen, markSeen } = useDiscoverSeen();
const markSeenButton = useTemplateRef<HTMLButtonElement>("markSeenButton");
const canMarkSeen = computed(() => added.value.any && !markingSeen.value);
async function markAllSeen(): Promise<void> {
  if (!canMarkSeen.value) return;
  if (await markSeen(added.value.until)) added.value = { ...added.value, any: false };
}
watch(seenRevision, () => {
  if (!ready.value) return;
  if (usableView.value.newOnly) loadFirstPage();
  // The pressed Undo button goes away with its message.
  void nextTick(() => { if (!modalStack.length && focusIsFree(null)) (markSeenButton.value ?? filtersButton.value)?.focus(); });
});

// The place of the focused card that a hide took out of the results; null when
// no focus has to move.
let lostCardIndex: number | null = null;
function keepCardFocus(before: readonly DiscoverCard[]): void {
  const index = focusedKey === null ? -1 : before.findIndex((game) => game.key === focusedKey);
  if (index < 0 || games.value.some((game) => game.key === focusedKey)) return;
  lostCardIndex = index;
  void restoreCardFocus();
}
/**
 * Focus the card that took the place of the lost one, else the last card, else
 * the search. Only when nothing else has focus and no dialog is open;
 * closePreview tries again.
 */
async function restoreCardFocus(): Promise<void> {
  await nextTick();
  if (lostCardIndex === null || modalStack.length) return;
  const index = focusIndexAfterHide(lostCardIndex, games.value.length);
  const active = document.activeElement;
  // Also when the hidden card still has focus: its element goes with the next render.
  const activeKey = active?.closest<HTMLElement>("[data-discover-key]")?.dataset.discoverKey;
  const lost = active === null || active === document.body || (activeKey !== undefined && !games.value.some((game) => game.key === activeKey));
  lostCardIndex = null;
  if (!lost) return;
  const key = index === null ? undefined : games.value[index]?.key;
  if (!key) { searchInput.value?.focus(); return; }
  // The windowed grid keeps the row of the focused card in the page.
  focusedKey = key;
  updateWindow();
  await nextTick();
  (cardElement(null, key) ?? searchInput.value)?.focus();
}

let searchTimer: ReturnType<typeof setTimeout> | undefined;
// Set while the latest change is typed text: typing waits a moment, a filter
// click loads at once.
let typed = false;
watch(search, () => { typed = true; }, { flush: "sync" });
/** Undo of a link puts the earlier results back itself. */
let keptResults = false;
watch(queryKey, () => {
  if (!ready.value || keptResults) return;
  clearTimeout(searchTimer);
  searchTimer = setTimeout(loadFirstPage, typed ? 250 : 0);
  typed = false;
});

let statusTimer: ReturnType<typeof setTimeout> | undefined;
async function refreshStatus(): Promise<void> {
  clearTimeout(statusTimer);
  const result = await api.getDiscoverStatus();
  const wasReady = ready.value;
  status.value = discoverSession.status = result;
  if (result.ready) {
    if (!wasReady) dates.value = result.dates === true;
    if (!wasReady) await onReady();
  } else if (result.installed) {
    // The index builds on the catalog thread; look again soon.
    statusTimer = setTimeout(() => void refreshStatus(), 2000);
  }
}

async function onReady(): Promise<void> {
  void api.getDiscoverFilters().then((result) => { if (result.success) filterOptions.value = result; });
  await showKeptResults();
}

/** The results of the session when they belong to the current query, else a new request. */
async function showKeptResults(): Promise<void> {
  const orderHolds = !forYou.value || discoverSession.tasteRevision === tasteRevision.value;
  if (discoverSession.queryKey === queryKey.value && discoverSession.games.length && orderHolds) {
    games.value = discoverSession.games;
    total.value = discoverSession.total;
    hiddenTotal.value = discoverSession.hiddenTotal;
    nextOffset.value = discoverSession.nextOffset;
    cardsSort.value = usableView.value.sort;
    added.value = discoverSession.added;
    cardsNew.value = usableView.value.newOnly;
    ranking = discoverSession.ranking;
    enough.value = discoverSession.enough;
    shownTaste = discoverSession.tasteRevision;
    await nextTick();
    measureWindow();
    scroller.value?.scrollTo({ top: discoverSession.scrollTop });
    if (focusFirstResult) void focusLinkResult(true);
    void refreshLoaded();
  } else {
    void loadPage(0);
  }
}

function clearSearch(): void {
  search.value = "";
  void nextTick(() => searchInput.value?.focus());
}

const showHiddenButton = useTemplateRef<HTMLButtonElement>("showHiddenButton");
const hiddenListButton = useTemplateRef<HTMLButtonElement>("hiddenListButton");
/** With no hidden match left, the toggle goes away when it is turned off. */
function toggleShowHidden(): void {
  showHidden.value = !showHidden.value;
  if (!showHidden.value && !hiddenTotal.value) hiddenListButton.value?.focus();
}
/** Show hidden of the no-results card. That card goes away, so focus goes to the toggle. */
function showHiddenResults(): void {
  showHidden.value = true;
  void nextTick(() => showHiddenButton.value?.focus());
}

const filtersButton = useTemplateRef<HTMLButtonElement>("filtersButton");
const chipRow = useTemplateRef<HTMLElement>("chipRow");

/**
 * Clear every filter. The chip row and the no-results actions go away with
 * the filters, so their buttons move focus to the Filters button; the pane's
 * Clear all stays and keeps focus.
 */
function clearFilters(moveFocus = true): void {
  if (!filterCount.value) return;
  view.value = clearDiscoverFilters(view.value);
  if (moveFocus) void nextTick(() => filtersButton.value?.focus());
}

/** Remove one chip's filter and put focus on the chip that takes its place. */
function removeChip(chip: DiscoverFilterChip, index: number): void {
  view.value = removeDiscoverFilter(view.value, chip);
  void nextTick(() => {
    const chips = chipRow.value?.querySelectorAll<HTMLElement>("[data-filter-chip]");
    const next = chips?.[Math.min(index, chips.length - 1)];
    (next ?? filtersButton.value)?.focus();
  });
}

// --- The card window -----------------------------------------------------------
const scroller = useTemplateRef<HTMLElement>("scroller");
const windowContainer = useTemplateRef<HTMLElement>("windowContainer");
let windowMetrics: WindowMetrics | null = keptDiscoverWindow.metrics;
let pitchStale = true;
let measuredWidth = -1;
let windowView: WindowView = { top: 0, height: keptDiscoverWindow.height };
const shownWindow = shallowRef<RenderWindow>(renderWindow(0, null, { top: 0, height: 0 }));
let focusedKey: string | null = null;
let focusMovedAt = -Infinity;
let focusHoldTimer: ReturnType<typeof setTimeout> | undefined;

// Other cards appear: render the ones on screen first. Their few rows do not
// give the exact pitch, so the old one stays until the other rows are there.
const firstFrame = createFirstFrame(() => {
  pitchStale = true;
  updateWindow();
});
const updateWindow = () => {
  const focus = focusedKey === null ? -1 : games.value.findIndex((game) => game.key === focusedKey);
  const moving = performance.now() - focusMovedAt < FOCUS_HOLD_MS;
  const next = renderWindow(games.value.length, windowMetrics, windowView, focus < 0 ? null : focus, moving, !firstFrame.active);
  if (!sameWindow(next, shownWindow.value)) shownWindow.value = next;
  // Load the next page before the last loaded row comes into view.
  const columns = windowMetrics?.columns ?? 1;
  // After an error, only Try again loads more, so scrolling does not repeat a failing request.
  if (nextOffset.value !== null && !loading.value && !loadError.value && next.end >= games.value.length - columns * 2) {
    void loadPage(nextOffset.value);
  }
};
function measureWindow(): void {
  const element = scroller.value;
  const container = windowContainer.value;
  if (!element || !container || !container.isConnected) {
    updateWindow();
    return;
  }
  if (container.clientWidth !== measuredWidth) {
    measuredWidth = container.clientWidth;
    pitchStale = true;
  }
  const style = getComputedStyle(container);
  const columns = gridColumnCount(style.gridTemplateColumns);
  const items = container.querySelectorAll<HTMLElement>(":scope > [data-discover-key]");
  const firstItem = items[0];
  if (firstItem) {
    const first = firstItem.getBoundingClientRect();
    const rows = Math.ceil(items.length / columns);
    const lastRowTop = items[(rows - 1) * columns]?.getBoundingClientRect().top ?? first.top;
    const pitch = measuredPitch(toCssPx(first.top), toCssPx(lastRowTop), rows, toCssPx(first.height), Number.parseFloat(style.rowGap) || 0);
    if (pitch > 0) {
      windowMetrics = nextMetrics(windowMetrics, { columns, pitch }, pitchStale && !firstFrame.active);
      pitchStale = false;
    }
  }
  const origin = toCssPx(container.getBoundingClientRect().top - element.getBoundingClientRect().top) - element.clientTop + element.scrollTop;
  windowView = { top: element.scrollTop - origin, height: element.clientHeight };
  Object.assign(keptDiscoverWindow, { metrics: windowMetrics, height: windowView.height });
  updateWindow();
}
const renderedGames = computed(() => {
  const { start, end } = shownWindow.value;
  return start === 0 && end >= games.value.length ? games.value : games.value.slice(start, end);
});
watch(games, (list, old) => {
  if (!showsOtherGames(old, list, shownWindow.value, (game) => game.key)) return;
  firstFrame.hold();
  updateWindow();
});
watch(games, () => { pitchStale = true; measureWindow(); }, { flush: "post" });
watch(shownWindow, measureWindow, { flush: "post" });
let resize: ResizeObserver | null = null;
watch([scroller, windowContainer], (elements) => {
  resize?.disconnect();
  if (typeof ResizeObserver === "undefined") return;
  resize ??= new ResizeObserver(() => measureWindow());
  for (const element of elements) if (element) resize.observe(element);
}, { flush: "post" });
const onScroll = () => {
  if (scroller.value) discoverSession.scrollTop = scroller.value.scrollTop;
  measureWindow();
};
const trackFocus = (event: FocusEvent) => {
  const target = event.target instanceof Element ? event.target.closest<HTMLElement>("[data-discover-key]") : null;
  const key = target?.dataset.discoverKey ?? null;
  if (key === focusedKey) return;
  focusedKey = key;
  if (key === null) return;
  focusMovedAt = performance.now();
  clearTimeout(focusHoldTimer);
  focusHoldTimer = setTimeout(updateWindow, FOCUS_HOLD_MS + 50);
  measureWindow();
};
const gridStyle = computed(() => ({
  paddingTop: `${shownWindow.value.padTop}px`,
  // The next-page error card brings its own bottom space.
  paddingBottom: `calc(${results.value.moreError ? "1rem" : "3rem"} + ${shownWindow.value.padBottom}px)`,
}));

// --- Keyboard ------------------------------------------------------------------
// Ctrl+F, or "/" outside a text field, focuses the search, as in the Library.
// Not while a dialog, the open filter drawer or a card menu has focus.
useEventListener(window, "keydown", (event) => {
  if (modalStack.length || cardMenu.value || event.defaultPrevented || !isSearchShortcut(event)) return;
  if (!searchInput.value) return;
  event.preventDefault();
  searchInput.value.focus();
  searchInput.value.select();
});

/** Focus the first card in view. False when no card shows. */
function focusFirstCard(): boolean {
  const container = windowContainer.value;
  const card =
    container?.querySelector<HTMLElement>("[data-discover-key][data-controller-primary]") ??
    container?.querySelector<HTMLElement>("[data-discover-key]");
  card?.focus();
  return !!card;
}
// The skip buttons come before the open filter pane, so Tab does not have to
// pass every filter to reach the search or the cards.
const skipLinksShown = computed(() => ready.value && !filtersAsDrawer.value && filtersShown.value);
const skipToSearch = () => searchInput.value?.focus();
const skipToGames = () => { if (!focusFirstCard()) searchInput.value?.focus(); };

// The drawer footer: its main button closes the drawer and goes to the cards.
const countKnown = computed(() => results.value.body !== "error" && !results.value.searching && !results.value.refreshing);
const showGamesLabel = computed(() => discoverShowGamesLabel(total.value, countKnown.value));
async function showGames(): Promise<void> {
  closeFiltersDrawer();
  // Closing gives focus back to the Filters button; with cards on screen,
  // the first card in view takes it instead.
  await nextTick();
  focusFirstCard();
}

// --- Controller ----------------------------------------------------------------
const scope = useTemplateRef<HTMLElement>("scope");
const searchInput = useTemplateRef<HTMLInputElement>("searchInput");
/**
 * Controller X shows or hides the filters. The drawer takes focus itself and
 * gives it back on close. The pane beside the cards gets focus when it opens,
 * and gives it to the Filters button when it hides with focus inside.
 * (X on a focused filter pill excludes it instead: utils/controllerActions.ts.)
 */
async function toggleFiltersFromController(): Promise<void> {
  if (filtersAsDrawer.value) { toggleFilters(); return; }
  const pane = filtersPane.value;
  const opening = !filtersShown.value;
  if (!opening && pane?.contains(document.activeElement)) filtersButton.value?.focus();
  toggleFilters();
  await nextTick();
  if (opening && pane) focusCandidates(pane)[0]?.focus();
  refreshControllerHints();
}
useControllerActions(scope, {
  back: closeNameField,
  move: (direction) => savedSearchRow.value?.catchMove(direction) ?? false,
  search: () => { if (searchInput.value) { controllerFocusText(searchInput.value); searchInput.value.select(); } },
  play: () => { void toggleFiltersFromController(); },
  // Menu opens the focused card's actions menu, as in the Library.
  menu: () => (document.activeElement as HTMLElement | null)?.dispatchEvent(new KeyboardEvent("keydown", { key: "ContextMenu", bubbles: true, cancelable: true })),
  hints: () => [
    { button: "A", label: (document.activeElement as HTMLElement | null)?.closest("[data-discover-key]") ? t("frame.controller.preview") : t("frame.controller.select") },
    { button: "X", label: filtersShown.value ? t("frame.controller.hide_filters") : t("frame.controller.filters") },
    { button: "Menu", label: t("frame.controller.actions") }, // i18n-ignore: a button of the controller
    { button: "B", label: t("frame.controller.back") },
    { button: "Y", label: t("frame.controller.search") },
    { button: "LT/RT", label: t("frame.controller.page") },
  ],
});
// The open drawer is a dialog, so the page's scope does not reach into it.
// There X goes back to the cards, as the drawer's "Show N games" button does.
const filtersDrawerScope = computed(() => (filtersAsDrawer.value && filtersDrawerOpen.value ? filtersPane.value : null));
useControllerActions(filtersDrawerScope, {
  play: () => { void showGames(); },
  hints: () => [{ button: "A", label: t("frame.controller.select") }, { button: "X", label: t("frame.controller.show_games") }, { button: "B", label: t("frame.controller.close_filters") }],
});

// A change to some library games does not change the catalog or the "in
// library" set beyond what the games store already gives; only full ones reload.
// A sync or an import can also change the Hidden list.
const onLibraryChanged = (event: Event) => {
  if (refreshEventGameIds(event)) return;
  void loadHidden();
  void savedSearches.load();
  if (tasteOpen.value) void refreshTaste();
  void refreshLoaded();
};

// --- Links from a game's tag, developer or engine (utils/filterLinks.ts) ---------
interface FilterLinkSnapshot {
  view: DiscoverViewState;
  search: string;
  loadedName: string;
  results: Omit<DiscoverSession, "opened" | "status" | "search" | "activeSearch" | "showHidden">;
}
let filterLinkToast: number | null = null;
const closeFilterLinkToast = () => {
  if (filterLinkToast !== null) dismissToast(filterLinkToast);
  filterLinkToast = null;
};
/** The first card of the next loaded results takes focus. */
let focusFirstResult = false;
/** Not while a dialog is open or when the user went on to another control. */
async function focusLinkResult(first: boolean): Promise<void> {
  focusFirstResult = false;
  if (first) await nextTick();
  // The scroll event comes later: without this, the first card in view is an old one.
  measureWindow();
  await nextTick();
  if (modalStack.length || !focusIsFree(windowContainer.value)) return;
  const card = first
    ? cardElement(null, games.value[0]?.key)
    : windowContainer.value?.querySelector<HTMLElement>("[data-discover-key][data-controller-primary]");
  // After Undo, the place was just restored and must stay.
  (card ?? searchInput.value)?.focus({ preventScroll: !first });
}
/** Show the games with one value as the only filter. `values` are its spellings. */
function applyFilterTarget({ target, values }: FilterLink): void {
  const { opened: _opened, status: _status, search: _search, activeSearch: _activeSearch, showHidden: _showHidden, ...shownResults } = discoverSession;
  const before: FilterLinkSnapshot = {
    view: view.value,
    search: search.value,
    loadedName: savedSearches.loadedName(),
    results: shownResults,
  };
  const shownKey = queryKey.value;
  view.value = discoverFilterView(view.value, target.kind, values);
  search.value = "";
  typed = false;
  savedSearches.setLoadedName("");
  discoverSession.scrollTop = 0;
  scroller.value?.scrollTo({ top: 0 });
  focusFirstResult = true;
  // The page can show exactly these games already; then nothing loads.
  if (ready.value && queryKey.value === shownKey && !loading.value) void focusLinkResult(true);
  filterLinkToast = notifyUndo(filterMessage(target), () => undoFilterTarget(before), { key: "filter-link", keepFocus: true });
}
async function undoFilterTarget(before: FilterLinkSnapshot): Promise<void> {
  filterLinkToast = null;
  focusFirstResult = false;
  // The pane stays as it is now.
  const { filtersOpen, sections } = view.value;
  view.value = withoutHiddenTags({ ...before.view, filtersOpen, sections }, hidden.value);
  search.value = before.search;
  typed = false;
  savedSearches.setLoadedName(before.loadedName);
  if (!ready.value) return;
  keptResults = true;
  await nextTick();
  keptResults = false;
  clearTimeout(searchTimer);
  request++;
  Object.assign(discoverSession, before.results);
  loading.value = false;
  loadingFirstPage.value = false;
  loadError.value = "";
  await showKeptResults();
  await focusLinkResult(false);
}
/** A link of the preview: in Discover, or in the Library. */
async function followFilterLink(link: FilterLink): Promise<void> {
  closePreview();
  if (link.page === "discover") {
    applyFilterTarget(link);
    return;
  }
  handOverFilter(link);
  const opened = await router.push("/").then((failure) => !failure, () => false);
  if (!opened) dropFilter();
}

let left = false;
/**
 * The first visit after a start loads the default saved search before the first
 * request, so the remembered filters never show first. A page that came back
 * from the tray is no first visit, also when it was unloaded on another page.
 * A link of the Library goes before the default, also before the first request.
 */
async function start(): Promise<void> {
  const link = takeFilter("discover");
  if (!discoverSession.opened) {
    await resumeKnown;
    if (left) return;
    search.value = discoverSession.search;
    savedSearches.resume();
  }
  const lists = Promise.allSettled([savedSearches.load(), loadHidden()]);
  if (!discoverSession.opened) {
    await lists;
    if (left) return;
    discoverSession.opened = true;
    if (!link) savedSearches.showDefault();
  }
  if (link) applyFilterTarget(link);
  if (!link && discoverSession.status?.ready) {
    // Show the kept results at once; the answers below correct them.
    status.value = discoverSession.status;
    await onReady();
    if (left) return;
  }
  await refreshStatus();
}
onMounted(() => {
  window.addEventListener("wlib-refresh-library", onLibraryChanged);
  void loadTagColors().catch(console.error);
  void start();
});
onUnmounted(() => {
  left = true;
  closeFilterLinkToast();
  window.removeEventListener("wlib-refresh-library", onLibraryChanged);
  resize?.disconnect();
  clearTimeout(searchTimer);
  clearTimeout(statusTimer);
  clearTimeout(focusHoldTimer);
  clearTimeout(refreshCueTimer);
  firstFrame.stop();
  request++;
});

// The preview dialog for the chosen card; focus returns to `previewOrigin`.
const previewKey = ref<string | null>(null);
let previewOrigin: HTMLElement | null = null;
const openPreview = (card: DiscoverCard, element: HTMLElement) => {
  previewOrigin = element;
  previewKey.value = card.key;
};
// A card element, or the shown card with its key when the element re-rendered.
const cardElement = (element: HTMLElement | null, key: string | undefined): HTMLElement | null =>
  element?.isConnected ? element : key ? scroller.value?.querySelector<HTMLElement>(`[data-discover-key="${CSS.escape(key)}"]`) ?? null : null;
const closePreview = () => {
  previewKey.value = null;
  cardElement(previewOrigin, previewOrigin?.dataset.discoverKey)?.focus({ preventScroll: true });
  previewOrigin = null;
  void restoreCardFocus();
};

// The card actions menu. It keeps a copy of the card: the card element can
// unmount while the menu is open (the grid is virtualized).
const cardMenu = shallowRef<{ card: DiscoverCard; trigger: HTMLElement; x: number; y: number } | null>(null);
const cardMenuItems = computed(() => (cardMenu.value ? discoverCardMenuItems(cardMenu.value.card) : []));
const openCardMenu = (card: DiscoverCard, event: MouseEvent | KeyboardEvent) => {
  const trigger = event.currentTarget as HTMLElement;
  const rect = trigger.getBoundingClientRect();
  cardMenu.value = {
    card,
    trigger,
    x: event instanceof MouseEvent ? event.clientX : rect.left,
    y: event instanceof MouseEvent ? event.clientY : rect.bottom,
  };
};
const cardMenuFallback = () => cardElement(null, cardMenu.value?.card.key);
const { addToWishlist } = useDiscoverWishlist();
const openThread = async (url: string) => {
  const result = await api.openInBrowser(url);
  if (!result.success) notifyError(result.error || t("discover.page.could_not_open_the_page"));
};
const chooseCardMenuItem = async (id: string) => {
  const menu = cardMenu.value;
  if (!menu) return;
  const { card, trigger } = menu;
  const action = id as DiscoverMenuAction;
  if (action === "preview") openPreview(card, cardElement(trigger, card.key) ?? trigger);
  else if (action === "library" && card.library) {
    void router.push({ path: "/", query: libraryOpenQuery({ id: card.library.game_id, f95_url: f95ThreadUrl(card.f95_id) }) });
  } else if (action === "wishlist") {
    const result = await addToWishlist(card.key, card.title);
    if (!result.added) notifyError(result.error);
  } else if (action === "open-f95") await openThread(f95ThreadUrl(card.f95_id));
  else if (action === "copy-f95") await copyLink(f95ThreadUrl(card.f95_id));
  else if (action === "open-lc") await openThread(lcThreadUrl(card.lc_id));
  else if (action === "copy-lc") await copyLink(lcThreadUrl(card.lc_id));
  else if (action === "hide-game") await hide("game", card.key);
  else if (action === "hide-developer") await hide("developer", card.developer);
  else {
    const reason = hiddenReasonOf(card, action);
    if (reason) await unhide(reason.kind, reason.value);
  }
};

// The Hidden list window, opened from the count row or a hidden tag's pill.
const hiddenListOpen = ref(false);
const hiddenListTab = ref<DiscoverHiddenKind>("game");
const openHiddenList = (tab: DiscoverHiddenKind = "game") => {
  hiddenListTab.value = tab;
  hiddenListOpen.value = true;
};
// The "Your taste" window of "For you". On close the focus goes to the button
// in the count row, also when the message for too little data opened it: that
// message can be gone.
const tasteOpen = ref(false);
const tasteButton = useTemplateRef<HTMLButtonElement>("tasteButton");
function closeTaste(): void {
  tasteOpen.value = false;
  void nextTick(() => tasteButton.value?.focus());
  followTaste();
}
/** A tag pill: a hidden tag opens the Hidden list, any other tag filters. */
const chooseTag = (name: string) => {
  if (tagPillState(view.value, name, hiddenTags.value) === "hidden") openHiddenList("tag");
  else view.value = includeTag(view.value, name, hiddenTags.value);
};
const tagColorPicker = ref<{ tag: string; anchor: HTMLElement } | null>(null);
/** The color picker of a tag pill, as in the Library. A hidden tag shows no color, so it has none. */
function openTagColorPicker(event: MouseEvent | KeyboardEvent, name: string): void {
  if (hiddenTags.value.has(discoverTagKey(name))) return;
  event.preventDefault();
  tagColorPicker.value = { tag: name, anchor: event.currentTarget as HTMLElement };
}
/** Shift+F10, the context-menu key, and the controller Menu button, which sends that key. */
function onTagPillKeydown(event: KeyboardEvent, name: string): void {
  if (event.key === "ContextMenu" || (event.key === "F10" && event.shiftKey)) openTagColorPicker(event, name);
}
// Sites turned off in Settings are no filter choice (the search hides games
// found only on them).
const discoverSiteOptions = computed(() => DISCOVER_SITES.filter((site) => !sitesOff.value.includes(site.key)));

// A page in the tray may be unloaded (utils/pageResume.ts). The filters are
// stored; the search and the number of loaded cards are only here.
usePageResume("discover", () => (previewKey.value || cardMenu.value || tagColorPicker.value || hiddenListOpen.value || tasteOpen.value || retrying.value ? "Discover is in use" : ""));
useKeptValue("discover.tagSearch", tagSearch);
onScopeDispose(keepValue({
  key: "discover.results",
  read: () => ({ search: search.value, showHidden: showHidden.value, count: games.value.length, ranking }),
  write: (value) => {
    const kept = value as { search?: unknown; showHidden?: unknown; count?: unknown; ranking?: unknown } | null;
    if (typeof kept?.search === "string") search.value = kept.search;
    if (typeof kept?.showHidden === "boolean") showHidden.value = kept.showHidden;
    if (typeof kept?.ranking === "string" && !ready.value) resumedRanking = kept.ranking;
    if (typeof kept?.count !== "number") return;
    wantedCards = { key: queryKey.value, count: kept.count };
    if (ready.value && !loading.value) loadWantedCards();
  },
}));
useKeptScroll("discover", () => scroller.value);
</script>

<template>
  <div ref="scope" class="h-full flex overflow-hidden relative">
    <!-- Keyboard: skip past the open filter pane. Hidden until Tab focuses
         them; controller moves skip them (data-controller-skip). -->
    <div v-if="skipLinksShown" class="discover-skip-links">
      <button type="button" class="discover-skip" data-controller-skip @click="skipToSearch">{{ t("discover.page.skip_to_search") }}</button>
      <button v-if="results.body === 'cards' && games.length" type="button" class="discover-skip" data-controller-skip @click="skipToGames">{{ t("discover.page.skip_to_games") }}</button>
    </div>
    <!-- Filters: a pane beside the cards in wide windows, a drawer over them in narrow ones. -->
    <div v-if="ready && filtersAsDrawer && filtersDrawerOpen" class="filters-backdrop" aria-hidden="true" @click="closeFiltersDrawer"></div>
    <aside
      v-if="ready"
      ref="filtersPane"
      :inert="!filtersShown"
      :aria-hidden="!filtersShown"
      :role="filtersAsDrawer ? 'dialog' : undefined"
      :aria-modal="filtersAsDrawer && filtersShown ? 'true' : undefined"
      :aria-labelledby="filtersAsDrawer ? 'discover-filters-title' : undefined"
      :aria-label="filtersAsDrawer ? undefined : t('discover.page.discover_filters')"
      :tabindex="filtersAsDrawer ? -1 : undefined"
      :class="
        filtersAsDrawer
          ? ['discover-filters filters-drawer', { 'filters-drawer--open': filtersDrawerOpen }]
          : ['discover-filters shrink-0 h-full collapse-width-transition', view.filtersOpen ? 'w-64' : 'w-0 discover-filters-collapsed']
      "
    >
      <div v-if="filtersBuilt" class="discover-filters-scroll h-full flex flex-col overflow-y-auto overflow-x-hidden" :class="filtersAsDrawer ? 'w-full' : 'w-64'">
        <div v-if="filtersAsDrawer" class="filters-drawer-head">
          <h2 id="discover-filters-title" class="filters-drawer-title">{{ t("discover.page.filters") }}</h2>
          <button type="button" class="ui-icon-btn filters-drawer-close" :aria-label="t('discover.page.close_filters')" :title="t('discover.page.close_filters')" @click="closeFiltersDrawer">
            <IconX class="w-5 h-5" aria-hidden="true" />
          </button>
        </div>
        <div class="discover-filters-body">
          <div class="discover-pane-head">
            <span class="discover-pane-count">{{ filtersOnLabel(filterCount) }}</span>
            <!-- aria-disabled, not disabled: the button keeps focus after a clear.
                 The drawer has its Clear all in the footer. -->
            <button
              v-if="!filtersAsDrawer"
              type="button"
              class="filter-clear ui-action-btn"
              :aria-disabled="filterCount === 0"
              @click="clearFilters(false)"
            >{{ t("discover.page.clear_all") }}</button>
          </div>
          <!-- The same section look as the Library's filter pane: the label
               beside each heading says how the picked values combine, and the
               X clears the section. -->
          <section>
            <div class="filter-section-head">
              <button
                type="button"
                class="filter-section-toggle ui-hover-surface"
                :aria-expanded="view.sections.sources"
                aria-controls="discover-filter-sources"
                @click="toggleSection('sources')"
              >
                <IconChevronDown class="filter-section-chevron" aria-hidden="true" />
                <span id="discover-filter-sources-label">{{ t("discover.page.sources") }}</span>
              </button>
              <span class="filter-rule" :title="t('discover.page.shows_games_from_any_included')">{{ t("discover.page.any") }}</span>
              <button
                v-if="discoverSectionCounts(usableView).sources"
                type="button"
                class="filter-clear filter-clear--icon"
                :aria-label="t('discover.page.clear_source_filters')"
                :title="t('discover.page.clear_source_filters')"
                @click="clearSection('sources')"
              >
                <IconX class="w-3.5 h-3.5" aria-hidden="true" />
              </button>
            </div>
            <div v-show="view.sections.sources" id="discover-filter-sources" class="discover-pill-list mt-3" role="group" aria-labelledby="discover-filter-sources-label">
              <FilterPill
                v-for="site in discoverSiteOptions"
                :key="site.key"
                :label="site.label"
                :state="siteState(view, site.key)"
                excludable
                @activate="view = includeSite(view, site.key)"
                @exclude="view = excludeSite(view, site.key)"
              />
            </div>
          </section>
          <section>
            <div class="filter-section-head">
              <button
                type="button"
                class="filter-section-toggle ui-hover-surface"
                :aria-expanded="view.sections.status"
                aria-controls="discover-filter-status"
                @click="toggleSection('status')"
              >
                <IconChevronDown class="filter-section-chevron" aria-hidden="true" />
                <span id="discover-filter-status-label">{{ t("discover.page.status") }}</span>
              </button>
              <span class="filter-rule" :title="t('discover.page.shows_games_with_any')">{{ t("discover.page.any") }}</span>
              <button
                v-if="sectionCounts.status"
                type="button"
                class="filter-clear filter-clear--icon"
                :aria-label="t('discover.page.clear_status_filters')"
                :title="t('discover.page.clear_status_filters')"
                @click="clearSection('status')"
              >
                <IconX class="w-3.5 h-3.5" aria-hidden="true" />
              </button>
            </div>
            <div v-show="view.sections.status" id="discover-filter-status" class="mt-2">
              <p id="discover-filter-status-hint" class="filter-section-note mb-2.5">{{ t("discover.page.counts_are_for_the_whole") }}</p>
              <div class="discover-pill-list" role="group" aria-labelledby="discover-filter-status-label" aria-describedby="discover-filter-status-hint">
                <FilterPill
                  v-for="option in DISCOVER_STATUSES"
                  :key="option.key"
                  :label="option.label"
                  :count="statusCount(option.key)"
                  :state="view.statuses.includes(option.key) ? 'include' : 'neutral'"
                  @activate="view = toggleStatus(view, option.key)"
                >
                  <template #icon>
                    <component :is="statusIcons[option.key]" aria-hidden="true" />
                  </template>
                </FilterPill>
              </div>
            </div>
          </section>
          <section>
            <div class="filter-section-head">
              <button
                type="button"
                class="filter-section-toggle ui-hover-surface"
                :aria-expanded="view.sections.rating"
                aria-controls="discover-filter-rating"
                @click="toggleSection('rating')"
              >
                <IconChevronDown class="filter-section-chevron" aria-hidden="true" />
                <span id="discover-filter-rating-label">{{ t("discover.page.f95_rating") }}</span>
              </button>
              <span class="filter-rule" :title="t('discover.page.shows_games_with_a_rating')">{{ t("discover.page.one") }}</span>
              <button
                v-if="sectionCounts.rating"
                type="button"
                class="filter-clear filter-clear--icon"
                :aria-label="t('discover.page.clear_rating_filter')"
                :title="t('discover.page.clear_rating_filter')"
                @click="clearSection('rating')"
              >
                <IconX class="w-3.5 h-3.5" aria-hidden="true" />
              </button>
            </div>
            <div v-show="view.sections.rating" id="discover-filter-rating" class="mt-2">
              <p id="discover-filter-rating-hint" class="filter-section-note mb-2.5">{{ t("discover.page.star_score_on_each_card") }}</p>
              <div class="discover-pill-list" role="group" aria-labelledby="discover-filter-rating-label" aria-describedby="discover-filter-rating-hint">
                <FilterPill
                  v-for="step in ratingSteps"
                  :key="step"
                  :label="`${step}+`"
                  :title="t('discover.page.rating_of_or_higher', { step })"
                  :state="view.minRating === step ? 'include' : 'neutral'"
                  @activate="toggleRating(step)"
                />
              </div>
            </div>
          </section>
          <section v-if="filterOptions?.engines?.length">
            <div class="filter-section-head">
              <button
                type="button"
                class="filter-section-toggle ui-hover-surface"
                :aria-expanded="view.sections.engines"
                aria-controls="discover-filter-engines"
                @click="toggleSection('engines')"
              >
                <IconChevronDown class="filter-section-chevron" aria-hidden="true" />
                <span id="discover-filter-engine-label">{{ t("discover.page.engines") }}</span>
              </button>
              <span class="filter-rule" :title="t('discover.page.shows_games_made_with_any')">{{ t("discover.page.any") }}</span>
              <button
                v-if="sectionCounts.engines"
                type="button"
                class="filter-clear filter-clear--icon"
                :aria-label="t('discover.page.clear_engine_filters')"
                :title="t('discover.page.clear_engine_filters')"
                @click="clearSection('engines')"
              >
                <IconX class="w-3.5 h-3.5" aria-hidden="true" />
              </button>
            </div>
            <div v-show="view.sections.engines" id="discover-filter-engines" class="discover-pill-list mt-3" role="group" aria-labelledby="discover-filter-engine-label">
              <FilterPill
                v-for="engine in filterOptions.engines"
                :key="engine.name"
                :label="engineLabel(engine.name)"
                :count="engine.count"
                :state="view.includeEngines.includes(engine.name) ? 'include' : 'neutral'"
                @activate="view = toggleEngine(view, engine.name)"
              />
            </div>
          </section>
          <section v-if="languageList.total" data-testid="discover-languages">
            <div class="filter-section-head">
              <button
                type="button"
                class="filter-section-toggle ui-hover-surface"
                :aria-expanded="view.sections.languages"
                aria-controls="discover-filter-languages"
                @click="toggleSection('languages')"
              >
                <IconChevronDown class="filter-section-chevron" aria-hidden="true" />
                <span id="discover-filter-languages-label">{{ t("discover.page.languages") }}</span>
              </button>
              <span class="filter-rule" :title="t('discover.page.shows_games_available_in_any')">{{ t("discover.page.any") }}</span>
              <button
                v-if="sectionCounts.languages"
                type="button"
                class="filter-clear filter-clear--icon"
                :aria-label="t('discover.page.clear_language_filters')"
                :title="t('discover.page.clear_language_filters')"
                @click="clearSection('languages')"
              >
                <IconX class="w-3.5 h-3.5" aria-hidden="true" />
              </button>
            </div>
            <div v-show="view.sections.languages" id="discover-filter-languages" class="mt-3">
              <div id="discover-filter-language-list" class="discover-pill-list" role="group" aria-labelledby="discover-filter-languages-label">
                <FilterPill
                  v-for="language in languageList.shown"
                  :key="language.name"
                  :label="discoverLanguageLabel(language.name)"
                  :count="language.count"
                  :state="view.includeLanguages.includes(language.name) ? 'include' : 'neutral'"
                  @activate="view = toggleLanguage(view, language.name)"
                />
              </div>
              <button
                v-if="languageList.foldable"
                type="button"
                class="discover-languages-more ui-action-btn ui-hover-surface mt-3"
                :aria-expanded="showAllLanguages"
                aria-controls="discover-filter-language-list"
                @click="showAllLanguages = !showAllLanguages"
              >
                <IconChevronDown class="discover-tags-more-icon" :class="{ 'discover-tags-more-icon--up': showAllLanguages }" aria-hidden="true" />
                {{ showAllLanguages ? t("discover.page.show_fewer") : t("discover.page.show_all", { total: formatFixed(languageList.total) }) }}
              </button>
              <label v-if="sectionCounts.languages" class="discover-unknown-language mt-3">
                <span class="relative inline-flex shrink-0">
                  <input
                    type="checkbox"
                    role="switch"
                    class="sr-only peer"
                    :checked="view.unknownLanguage"
                    @change="view = { ...view, unknownLanguage: !view.unknownLanguage }"
                  />
                  <span class="ui-toggle"></span>
                </span>
                <span>{{ t("discover.filter.unknown_language_count", { label: UNKNOWN_LANGUAGE_LABEL, number: formatNumber(unknownLanguageCount, undefined, "en-US") }) }}</span>
              </label>
            </div>
          </section>
          <section v-if="filterOptions?.tags?.length">
            <div class="filter-section-head">
              <button
                type="button"
                class="filter-section-toggle ui-hover-surface"
                :aria-expanded="view.sections.tags"
                aria-controls="discover-filter-tags"
                @click="toggleSection('tags')"
              >
                <IconChevronDown class="filter-section-chevron" aria-hidden="true" />
                <span id="discover-filter-tags-label">{{ t("discover.page.tags") }}</span>
              </button>
              <div
                class="filter-match-switch"
                role="radiogroup"
                :aria-label="t('discover.page.tag_match_mode')"
                data-controller-group
                @keydown="onRadioGroupKeydown"
              >
                <button
                  type="button"
                  role="radio"
                  class="filter-match-option"
                  :class="{ 'filter-match-option--active': view.tagMatch === 'all' }"
                  :aria-checked="view.tagMatch === 'all'"
                  :tabindex="view.tagMatch === 'all' ? 0 : -1"
                  @click="view = { ...view, tagMatch: 'all' }"
                >{{ t("discover.page.all") }}</button>
                <button
                  type="button"
                  role="radio"
                  class="filter-match-option"
                  :class="{ 'filter-match-option--active': view.tagMatch === 'any' }"
                  :aria-checked="view.tagMatch === 'any'"
                  :tabindex="view.tagMatch === 'any' ? 0 : -1"
                  @click="view = { ...view, tagMatch: 'any' }"
                >{{ t("discover.page.any_button") }}</button>
              </div>
              <button
                v-if="sectionCounts.tags"
                type="button"
                class="filter-clear filter-clear--icon"
                :aria-label="t('discover.page.clear_tag_filters')"
                :title="t('discover.page.clear_tag_filters')"
                @click="clearSection('tags')"
              >
                <IconX class="w-3.5 h-3.5" aria-hidden="true" />
              </button>
            </div>
            <div v-show="view.sections.tags" id="discover-filter-tags" class="mt-2">
              <p id="discover-filter-tags-hint" class="filter-section-note mb-2.5">{{ t("discover.page.f95zone_and_lewdcorner_tags") }}</p>
              <input v-model="tagSearch" data-page-kept type="search" :aria-label="t('discover.page.search_all_tags')" :placeholder="t('discover.page.search_all_tags_placeholder')" class="discover-input w-full rounded-lg px-3 py-2 text-xs mb-3" />
              <div id="discover-filter-tag-list" class="discover-pill-list" role="group" aria-labelledby="discover-filter-tags-label" aria-describedby="discover-filter-tags-hint">
                <FilterPill
                  v-for="tag in tagList.shown"
                  :key="tag.key"
                  :label="tag.name"
                  :count="tag.count"
                  :color="hiddenTags.has(discoverTagKey(tag.name)) ? undefined : colorForTag(tag.name)"
                  :state="tagPillState(view, tag.name, hiddenTags)"
                  :title="hiddenTags.has(discoverTagKey(tag.name)) ? t('discover.page.on_your_hidden_list_click') : undefined"
                  excludable
                  class="tag-pill"
                  :data-tag="tag.name"
                  @activate="chooseTag(tag.name)"
                  @exclude="view = excludeTag(view, tag.name, hiddenTags)"
                  @contextmenu="openTagColorPicker($event, tag.name)"
                  @keydown="onTagPillKeydown($event, tag.name)"
                />
                <p v-if="!tagList.shown.length" class="text-xs italic" style="color: var(--text-muted)">{{ t("discover.page.no_matching_tags") }}</p>
              </div>
              <button
                v-if="tagList.foldable"
                type="button"
                class="discover-tags-more ui-action-btn ui-hover-surface mt-3"
                :aria-expanded="showAllTags"
                aria-controls="discover-filter-tag-list"
                @click="showAllTags = !showAllTags"
              >
                <IconChevronDown class="discover-tags-more-icon" :class="{ 'discover-tags-more-icon--up': showAllTags }" aria-hidden="true" />
                {{ showAllTags ? t("discover.page.show_fewer") : t("discover.page.show_all", { total: formatFixed(tagList.total) }) }}
              </button>
            </div>
          </section>
        </div>
        <!-- The drawer covers the count, so its footer shows it on the main button. -->
        <div v-if="filtersAsDrawer" class="filters-drawer-foot">
          <button
            type="button"
            class="ui-card-btn filters-drawer-foot-btn"
            :aria-disabled="filterCount === 0"
            @click="clearFilters(false)"
          >{{ t("discover.page.clear_all") }}</button>
          <button
            type="button"
            class="ui-card-btn ui-card-btn--primary filters-drawer-foot-btn filters-drawer-show"
            @click="showGames"
          >{{ showGamesLabel }}</button>
        </div>
      </div>
    </aside>

    <div
      ref="scroller"
      class="discover-scroller flex-1 min-w-0 p-5 overflow-y-auto flex flex-col relative"
      :class="{ 'is-tv-mode': tvModeActive }"
      @scroll.passive="onScroll"
      @focusin="trackFocus"
    >
      <header class="discover-header mb-4 shrink-0">
        <div class="discover-header-row">
          <h2 class="ui-page-heading text-3xl font-bold tracking-tight shrink-0" style="color: var(--text-primary)">
            <IconCompass class="ui-page-heading-icon" />
            <span>{{ t("discover.page.discover") }}</span>
          </h2>
          <p class="discover-subtitle text-sm" aria-hidden="true" :title="subtitle">{{ subtitle }}</p>
          <p class="sr-only">{{ subtitle }}</p>
        </div>
      </header>

      <div v-if="catalogOff || notInstalled" class="discover-state rounded-xl p-6 max-w-xl" role="status">
        <p class="font-semibold">{{ catalogOff ? t("discover.page.game_catalog_is_turned_off") : t("discover.page.game_catalog_is_not_downloaded") }}</p>
        <p class="text-sm mt-2" style="color: var(--text-secondary)">
          {{ catalogOff
            ? t("discover.page.discover_shows_the_games")
            : t("discover.page.wlib_downloads") }}
        </p>
        <button type="button" class="ui-setup-btn mt-4 px-4 py-2 rounded-lg text-sm font-semibold" data-controller-primary @click="router.push('/settings#catalog')">{{ t("discover.page.open_catalog_settings") }}</button>
      </div>

      <div v-else-if="status === null || building" class="discover-state rounded-xl p-6 max-w-xl flex items-center gap-3" role="status">
        <IconLoader2 class="w-5 h-5 animate-spin shrink-0" aria-hidden="true" />
        <span>{{ status === null ? t("discover.page.loading_discover") : t("discover.page.getting_the_catalog_ready") }}</span>
      </div>

      <template v-else>
        <div class="discover-toolbar mb-4 shrink-0">
          <div class="discover-toolbar-search relative">
            <IconZoom class="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4" style="color: var(--text-muted)" aria-hidden="true" />
            <input
              ref="searchInput"
              v-model="search"
              data-page-kept
              type="text"
              :aria-label="t('discover.page.search_the_catalog')"
              :placeholder="searchPlaceholder"
              class="discover-input w-full rounded-lg pl-10 pr-10 py-2 text-sm focus:outline-none"
            />
            <button v-if="search" type="button" :aria-label="t('discover.page.clear_search')" class="ui-icon-btn absolute right-2 top-1/2 -translate-y-1/2 p-1 rounded-sm" @click="search = ''; searchInput?.focus()">
              <IconX class="w-4 h-4" />
            </button>
          </div>
          <div class="discover-toolbar-controls">
            <label class="flex items-center gap-2 text-sm">
              <span style="color: var(--text-secondary)">{{ t("discover.page.sort") }}</span>
              <select v-model="sortChoice" data-page-kept :aria-label="t('discover.page.sort_label')" class="discover-input rounded-lg px-3 py-2 text-sm">
                <option v-for="sort in usableDiscoverSorts(dates)" :key="sort.key" :value="sort.key">{{ sort.label }}</option>
              </select>
            </label>
            <button
              v-if="dates"
              type="button"
              class="discover-toolbar-btn ui-action-btn ui-hover-surface"
              :aria-pressed="view.newOnly"
              :title="t('discover.page.show_only_games_added')"
              @click="view.newOnly = !view.newOnly"
            >
              {{ NEW_GAMES_LABEL }}
            </button>
            <!-- "For you" always hides them; the choice stays for the other sorts.
                 aria-disabled, not disabled, so the title shows. -->
            <button
              type="button"
              class="discover-toolbar-btn ui-action-btn ui-hover-surface"
              :aria-pressed="forYou || view.hideLibrary"
              :aria-disabled="forYou || undefined"
              :title="forYou ? t('discover.page.for_you_never_shows_games') : t('discover.page.hide_all_games_already')"
              @click="forYou || (view.hideLibrary = !view.hideLibrary)"
            >
              {{ HIDE_LIBRARY_LABEL }}
            </button>
            <button
              ref="filtersButton"
              type="button"
              class="discover-toolbar-btn ui-action-btn relative ui-hover-surface"
              :aria-expanded="filtersShown"
              :aria-label="filtersButtonLabel"
              :title="filtersShown ? t('discover.page.hide_filters') : t('discover.page.show_filters')"
              @click="toggleFilters"
            >
              <IconFilterFilled class="ui-action-icon" />
              <span>{{ t("discover.page.filters") }}</span>
              <span v-if="filterCount > 0" aria-hidden="true" class="discover-filter-count absolute -top-1.5 -right-1.5 min-w-5 h-5 rounded-(--radius-full) px-1 text-xs font-bold tabular-nums flex items-center justify-center">{{ filterCount }}</span>
            </button>
          </div>
        </div>

        <SavedSearchRow
          v-if="saved.searches.length"
          ref="savedSearchRow"
          class="discover-saved-searches shrink-0"
          :saved="saved"
          :active="activeSaved"
          :rename="savedSearches.rename"
          @choose="savedSearches.choose"
          @update="savedSearches.update"
          @set-default="savedSearches.setDefault"
          @remove="savedSearches.remove"
        />

        <!-- The count is the live region; it changes once per answer. The
             spinner sits outside it, so a refresh is not read out twice. The
             error card has its own alert, so the count goes quiet then. -->
        <div class="discover-count-row shrink-0" :class="{ 'discover-count-row--quiet': results.body === 'error' }">
          <p class="discover-count text-sm" role="status" aria-live="polite">
            <template v-if="results.body === 'error'"></template>
            <template v-else-if="results.searching">{{ t("discover.page.searching") }}</template>
            <template v-else>{{ countText }}</template>
          </p>
          <IconLoader2 v-if="refreshCue" class="discover-count-spinner" aria-hidden="true" />
          <div class="discover-count-actions">
            <!-- aria-disabled, not disabled: the button keeps focus after a click. -->
            <button
              v-if="usableView.newOnly"
              ref="markSeenButton"
              type="button"
              class="discover-count-btn ui-action-btn ui-hover-surface"
              :aria-disabled="!canMarkSeen"
              :title="added.any || !added.until ? t('discover.page.marks_every_new_game') : t('discover.page.catalog_has_no_new_games')"
              @click="markAllSeen"
            >
              <IconChecks class="ui-action-icon" aria-hidden="true" />
              {{ t("discover.page.mark_all_as_seen") }}
            </button>
            <button
              v-if="forYou"
              ref="tasteButton"
              type="button"
              class="discover-count-btn ui-action-btn ui-hover-surface"
              aria-haspopup="dialog"
              :title="t('discover.page.see_and_change_what')"
              @click="tasteOpen = true"
            >
              <IconSparkles class="ui-action-icon" aria-hidden="true" />
              {{ t("discover.page.your_taste") }}
            </button>
            <button
              v-if="hiddenTotal > 0 || showHidden"
              ref="showHiddenButton"
              type="button"
              class="discover-count-btn ui-action-btn ui-hover-surface"
              :aria-pressed="showHidden"
              :title="t('discover.page.show_the_hidden_games')"
              @click="toggleShowHidden"
            >{{ t("discover.page.show_hidden") }}</button>
            <button
              ref="hiddenListButton"
              type="button"
              class="discover-count-btn ui-action-btn ui-hover-surface"
              aria-haspopup="dialog"
              :title="t('discover.page.see_and_change_what_discover')"
              @click="openHiddenList()"
            >
              <IconEyeOff class="ui-action-icon" aria-hidden="true" />
              {{ t("discover.page.hidden_list") }}
            </button>
          </div>
        </div>

        <div v-if="filterChips.length || canSaveSearch" ref="chipRow" class="discover-chips mb-4 shrink-0" role="group" :aria-label="t('discover.page.active_filters')">
          <button
            v-for="(chip, index) in filterChips"
            :key="chip.key"
            type="button"
            data-filter-chip
            class="filter-chip ui-action-btn"
            :class="{ 'filter-chip--excluded': chip.excluded }"
            :aria-label="chip.removeLabel"
            :title="chip.removeLabel"
            @click="removeChip(chip, index)"
          >
            <span class="filter-chip-label">{{ chip.label }}</span>
            <IconX class="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
          </button>
          <button v-if="filterChips.length" type="button" class="filter-clear ui-action-btn" @click="clearFilters()">{{ t("discover.page.clear_all") }}</button>
          <SearchNameField v-if="saveSearchOpen" :label="t('discover.page.name_of_the_saved_search')" :submit="savedSearches.saveAs" @cancel="closeSaveSearch" />
          <button
            v-else-if="canSaveSearch"
            ref="saveSearchButton"
            type="button"
            class="discover-count-btn ui-action-btn ui-hover-surface"
            :title="t('discover.page.save_the_current_search_filters')"
            @click="saveSearchOpen = true"
          >{{ t("discover.page.save_search") }}</button>
        </div>

        <!-- "For you" with too few games to know the user's taste. -->
        <div v-if="tasteUnknown" class="discover-state rounded-xl p-6 max-w-xl mb-4 shrink-0" data-testid="taste-unknown">
          <div role="status">
            <p class="font-semibold discover-state-title">{{ t("discover.page.wlib_does_not_know") }}</p>
            <p class="text-sm mt-2 discover-state-detail">{{ t("discover.page.for_you_needs_at_least") }}</p>
          </div>
          <div class="discover-state-actions mt-4">
            <button type="button" class="ui-setup-btn px-4 py-2 rounded-lg text-sm font-semibold" aria-haspopup="dialog" @click="tasteOpen = true">
              <IconSparkles class="ui-action-icon" aria-hidden="true" />
              {{ t("discover.page.your_taste") }}
            </button>
          </div>
        </div>

        <div v-if="results.body === 'error'" class="discover-state rounded-xl p-6 max-w-xl">
          <div role="alert">
            <p class="font-semibold discover-state-title">{{ loadError }}</p>
            <p class="text-sm mt-2 discover-state-detail">{{ t("discover.page.your_search_and_filters_stay") }}</p>
          </div>
          <div class="discover-state-actions mt-4">
            <button
              type="button"
              class="discover-retry ui-setup-btn px-4 py-2 rounded-lg text-sm font-semibold"
              data-controller-primary
              :aria-disabled="retrying"
              @click="retryLoad"
            >
              <IconLoader2 v-if="retrying" class="ui-action-icon discover-retry-spinner" aria-hidden="true" />
              <IconRefresh v-else class="ui-action-icon" aria-hidden="true" />
              {{ retrying ? t("discover.page.trying_again") : t("common.button.try_again") }}
            </button>
          </div>
        </div>

        <div v-else-if="results.body === 'empty'" class="discover-state rounded-xl p-6 max-w-xl">
          <div role="status">
            <p class="font-semibold discover-state-title">{{ noResults.title }}</p>
            <p v-if="noResults.detail" class="text-sm mt-2 discover-state-detail">{{ noResults.detail }}</p>
          </div>
          <div v-if="search.trim() || filterCount || hiddenTotal" class="discover-state-actions mt-4">
            <button
              v-if="search.trim()"
              type="button"
              class="ui-setup-btn px-4 py-2 rounded-lg text-sm font-semibold"
              data-controller-primary
              @click="clearSearch"
            >
              <IconX class="ui-action-icon" aria-hidden="true" />
              {{ t("discover.page.clear_search") }}
            </button>
            <button
              v-if="filterCount"
              type="button"
              :class="search.trim() ? 'discover-toolbar-btn ui-action-btn ui-hover-surface' : 'ui-setup-btn px-4 py-2 rounded-lg text-sm font-semibold'"
              :data-controller-primary="search.trim() ? undefined : ''"
              @click="clearFilters()"
            >
              <IconFilterFilled class="ui-action-icon" aria-hidden="true" />
              {{ t("discover.page.clear_filters") }}
            </button>
            <button
              v-if="hiddenTotal && !showHidden"
              type="button"
              class="discover-toolbar-btn ui-action-btn ui-hover-surface"
              :data-controller-primary="search.trim() || filterCount ? undefined : ''"
              @click="showHiddenResults"
            >
              <IconEyeOff class="ui-action-icon" aria-hidden="true" />
              {{ t("discover.page.show_hidden") }}
            </button>
          </div>
        </div>

        <div
          v-else
          ref="windowContainer"
          class="discover-cards grid gap-4"
          :class="{ 'discover-cards--refreshing': refreshCue }"
          :style="gridStyle"
          :aria-busy="results.refreshing || undefined"
        >
          <DiscoverCardView
            v-for="(card, index) in renderedGames"
            :key="card.key"
            :card="card"
            :primary="shownWindow.start + index === shownWindow.primary"
            :sort="cardsSort"
            @activate="openPreview"
            @menu="openCardMenu"
          />
        </div>

        <!-- A next page failed: the loaded cards stay, the error goes under them. -->
        <div v-if="results.moreError" class="discover-state rounded-xl p-6 max-w-xl mb-12 shrink-0">
          <div role="alert">
            <p class="font-semibold discover-state-title">{{ t("discover.page.could_not_load_more_games") }}</p>
            <p class="text-sm mt-2 discover-state-detail">{{ t("discover.page.games_above_stay") }}</p>
          </div>
          <div class="discover-state-actions mt-4">
            <button
              type="button"
              class="discover-retry ui-setup-btn px-4 py-2 rounded-lg text-sm font-semibold"
              :aria-disabled="retrying"
              @click="retryLoad"
            >
              <IconLoader2 v-if="retrying" class="ui-action-icon discover-retry-spinner" aria-hidden="true" />
              <IconRefresh v-else class="ui-action-icon" aria-hidden="true" />
              {{ retrying ? t("discover.page.trying_again") : t("common.button.try_again") }}
            </button>
          </div>
        </div>
      </template>
    </div>
    <DiscoverGameModal :game-key="previewKey" @close="closePreview" @changed="refreshLoaded()" @filter="followFilterLink" />
    <HiddenListDialog :open="hiddenListOpen" :tab="hiddenListTab" :tags="filterOptions?.tags ?? []" @close="hiddenListOpen = false" />
    <TasteDialog :open="tasteOpen" :tags="filterOptions?.tags ?? []" @close="closeTaste" />
    <ContextMenu
      v-if="cardMenu"
      :key="cardMenu.card.key"
      :title="cardMenu.card.title"
      :items="cardMenuItems"
      :x="cardMenu.x"
      :y="cardMenu.y"
      :trigger="cardMenu.trigger"
      :fallback-focus="cardMenuFallback"
      @select="chooseCardMenuItem"
      @close="cardMenu = null"
    />
    <TagColorPicker v-if="tagColorPicker" :key="tagColorPicker.tag" :tag="tagColorPicker.tag" :anchor="tagColorPicker.anchor" @close="tagColorPicker = null" />
  </div>
</template>

<style scoped>
.discover-filters {
  background: var(--bg-surface);
  border-right: 1px solid var(--border);
}
.discover-filters-collapsed {
  border-right: 0 solid transparent;
}
/* The top padding matches the page's, so the pane's first row lines up
   with the page heading. */
.discover-filters-body {
  display: flex;
  flex-direction: column;
  gap: 1.5rem;
  padding: 1.25rem 1rem 1.5rem;
}
/* Narrow windows: the pane slides in over the cards from the left edge, as
   in the Library (LibraryView.vue has the same rules). */
.filters-backdrop {
  position: fixed;
  inset: 0;
  z-index: 45;
  background: var(--overlay-scrim);
}
.filters-drawer {
  position: fixed;
  top: 0;
  left: 0;
  z-index: 46;
  width: min(20rem, calc(var(--app-vw) - 3rem));
  height: var(--app-vh);
  border-right: 1px solid var(--border);
  box-shadow: var(--shadow-modal);
  transform: translateX(-100%);
  visibility: hidden;
  transition: transform var(--motion-slow) cubic-bezier(0.16, 1, 0.3, 1), visibility 0s linear var(--motion-slow);
}
.filters-drawer--open {
  transform: none;
  visibility: visible;
  transition: transform var(--motion-slow) cubic-bezier(0.16, 1, 0.3, 1), visibility 0s;
}
@media (prefers-reduced-motion: reduce) {
  .filters-drawer,
  .filters-drawer--open {
    transition: none;
  }
}
.filters-drawer-head {
  position: sticky;
  top: 0;
  z-index: 1;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  padding: 0.75rem 0.75rem 0.5rem 1rem;
  background: var(--bg-surface);
  border-bottom: 1px solid var(--border);
}
.filters-drawer-title {
  color: var(--text-primary);
  font-size: 1rem;
  font-weight: var(--dialog-title-weight);
  letter-spacing: var(--dialog-title-tracking);
}
/* Controller and TV mode: the drawer ends above the fixed controller hints
   bar (2.5rem, the same room the app shell keeps for it), so the footer shows. */
:global(html[data-input="controller"] .discover-filters.filters-drawer),
:global(html.tv-mode .discover-filters.filters-drawer) {
  height: calc(var(--app-vh) - 2.5rem);
}
/* The drawer footer stays at the bottom edge while the filters scroll. The
   scroll padding keeps a focused filter clear of the sticky head and footer. */
.filters-drawer .discover-filters-scroll {
  scroll-padding-block: 4.5rem 5.5rem;
}
.filters-drawer .discover-filters-body {
  flex: 1 0 auto;
}
.filters-drawer-foot {
  position: sticky;
  bottom: 0;
  z-index: 1;
  display: flex;
  gap: 0.5rem;
  padding: 0.75rem 1rem;
  background: var(--bg-surface);
  border-top: 1px solid var(--border);
}
.filters-drawer-foot-btn {
  min-height: 2.5rem;
  font-size: 0.875rem;
}
.filters-drawer-show {
  flex: 1 1 auto;
  font-variant-numeric: tabular-nums;
}
@media (pointer: coarse) {
  .filters-drawer-foot-btn {
    min-height: 2.75rem;
  }
}
/* Skip buttons: out of sight until Tab reaches them, then over the pane's
   top corner. data-controller-skip keeps controller moves off them. */
.discover-skip {
  position: absolute;
  top: 0.75rem;
  left: 0.75rem;
  z-index: 30;
  padding: 0.5rem 0.875rem;
  border: 1px solid var(--border-hover);
  border-radius: var(--radius-lg);
  background: var(--bg-raised);
  box-shadow: var(--shadow-card);
  color: var(--text-primary);
  font-size: 0.875rem;
  font-weight: 600;
  white-space: nowrap;
}
.discover-skip:not(:focus) {
  width: 1px;
  height: 1px;
  padding: 0;
  border: 0;
  overflow: hidden;
  clip-path: inset(50%);
}
.filters-drawer-close {
  display: grid;
  place-items: center;
  width: 2.5rem;
  height: 2.5rem;
  border-radius: var(--radius-lg);
  color: var(--text-secondary);
}
/* Section headings fold their section. The same rules as the Library's
   filter pane (LibraryView.vue): the toggle, the match rule and a Clear button. */
.filter-section-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  align-items: center;
  gap: 0.375rem;
  min-height: 2.25rem;
}
.filter-section-toggle {
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  gap: 0.375rem;
  min-width: 0;
  min-height: 2.25rem;
  padding: 0.25rem;
  border-radius: var(--radius-md);
  color: var(--text-muted);
  font-size: 0.75rem;
  font-weight: 700;
  letter-spacing: 0.1em;
  text-align: left;
  text-transform: uppercase;
  transition: background-color 0.15s ease, color 0.15s ease;
}
.filter-section-toggle > span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.filter-section-toggle:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.filter-section-chevron {
  width: 0.875rem;
  height: 0.875rem;
  flex-shrink: 0;
  transition: transform 0.15s ease-out;
}
.filter-section-toggle[aria-expanded="false"] .filter-section-chevron {
  transform: rotate(-90deg);
}
.filter-rule {
  flex-shrink: 0;
  color: var(--text-muted);
  font-size: 0.75rem;
  white-space: nowrap;
  cursor: help;
}
.filter-match-switch {
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
  padding: 2px;
  border: 1px solid var(--border-control);
  border-radius: var(--radius-md);
  background: var(--bg-raised);
}
.filter-match-option {
  padding: 0.15rem 0.375rem;
  border-radius: var(--radius-sm);
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-secondary);
  font-size: 0.75rem;
  font-weight: 600;
  line-height: 1.2;
  white-space: nowrap;
}
.filter-match-option:hover {
  color: var(--text-primary);
}
.filter-match-option--active,
.filter-match-option--active:hover {
  border-color: var(--selected-border);
  background: var(--selected-bg);
  color: var(--selected-text);
}
.filter-match-option:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 1px;
}
.filter-section-note {
  color: var(--text-muted);
  font-size: 0.75rem;
  line-height: 1.35;
  text-wrap: pretty;
}
/* "Show all (N)" / "Show fewer" under the language and tag pills. */
.discover-languages-more,
.discover-tags-more {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  min-height: 2rem;
  padding: 0.25rem 0.625rem 0.25rem 0.5rem;
  border-radius: var(--radius-lg);
  color: var(--text-secondary);
  font-size: 0.8125rem;
  font-weight: 500;
}
.discover-languages-more:hover,
.discover-tags-more:hover {
  color: var(--text-primary);
}
.discover-languages-more:focus-visible,
.discover-tags-more:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.discover-tags-more-icon {
  width: 0.875rem;
  height: 0.875rem;
  transition: transform 0.15s ease-out;
}
.discover-tags-more-icon--up {
  transform: rotate(180deg);
}
.discover-unknown-language {
  display: flex;
  align-items: center;
  gap: 0.625rem;
  min-height: 2.25rem;
  color: var(--text-secondary);
  font-size: 0.8125rem;
  line-height: 1.35;
  cursor: pointer;
}
@media (prefers-reduced-motion: reduce) {
  .filter-section-chevron,
  .discover-tags-more-icon {
    transition: none;
  }
}
/* The pane's first row: how many filters are on, and Clear all. */
/* As tall as the page heading's line (text-3xl), so both centers line up. */
.discover-pane-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  min-height: 2.25rem;
  padding-inline-start: 0.25rem;
}
.filters-drawer .discover-pane-head {
  min-height: 1.75rem;
}
.discover-pane-count {
  color: var(--text-secondary);
  font-size: 0.75rem;
  font-variant-numeric: tabular-nums;
}
/* The row gap leaves room for a pill's exclude button on its top corner;
   the pane's padding keeps the top-right one inside the scroll area. */
.discover-pill-list {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem 0.375rem;
}
/* Clear controls, as in the Library's filter pane. */
.filter-clear {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  min-height: 2.25rem;
  padding: 0.125rem 0.25rem;
  border-radius: var(--radius-sm);
  color: var(--text-secondary);
  font-size: 0.75rem;
  font-weight: 500;
  transition: color 0.15s ease;
}
.filter-clear:hover:not([aria-disabled="true"]) {
  color: var(--danger-text);
}
.filter-clear[aria-disabled="true"] {
  color: var(--text-muted);
  cursor: default;
}
.filter-clear:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.filter-clear--icon {
  display: grid;
  place-items: center;
  width: 2.25rem;
  height: 2.25rem;
  min-width: 2.25rem;
  margin-right: -0.375rem;
  padding: 0;
}
.discover-pane-head .filter-clear {
  padding-inline: 0.75rem;
}
/* Touch screens: bigger targets, as in the Library. */
@media (pointer: coarse) {
  .filter-section-head,
  .filter-section-toggle,
  .filter-clear {
    min-height: 2.75rem;
  }
  .filter-clear--icon {
    width: 2.75rem;
    height: 2.75rem;
    min-width: 2.75rem;
  }
}
/* Active-filter chips, as in the Library. An excluded value keeps the
   pill's red tone, so the row reads the same way as the pane. */
.discover-chips {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.filter-chip {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  max-width: 100%;
  /* A 36px target (44px on touch screens), as in the Library. */
  min-height: 2.25rem;
  padding: 0.25rem 0.75rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg-raised);
  color: var(--text-primary);
  font-size: 0.75rem;
}
.filter-chip:hover {
  border-color: var(--border-hover);
  background: var(--bg-overlay);
}
.filter-chip--excluded,
.filter-chip--excluded:hover {
  border-color: var(--danger-text);
  background: var(--danger-bg);
  color: var(--danger-text);
}
.filter-chip:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.filter-chip-label {
  min-width: 0;
  overflow-wrap: anywhere;
  text-align: start;
}
/* The same fill, edge and focus ring as .settings-input: a raised fill, an
   edge of 3:1 or more, and a 1px accent ring (no glow) on focus. Controller
   and TV mode add their bigger ring from style.css. */
.discover-input {
  /* The height of the toolbar buttons beside it, so the row lines up. */
  min-height: 2.375rem;
  background: var(--bg-raised);
  border: 1px solid var(--border-control);
  color: var(--text-primary);
  transition: border-color var(--motion-fast) ease, box-shadow var(--motion-fast) ease;
}
/* The global placeholder is half the text color (3.3:1 on white); the
   placeholder token keeps 4.5:1 or more on the raised fill in both themes. */
.discover-input::placeholder {
  color: var(--text-placeholder);
  opacity: 1;
}
.discover-input:focus {
  outline: none;
  border-color: var(--brand);
  box-shadow: 0 0 0 1px var(--brand);
}
/* Touch screens: after the base rules, so the bigger targets win. */
@media (pointer: coarse) {
  .filter-chip,
  .discover-input {
    min-height: 2.75rem;
  }
}
.discover-header {
  container-type: inline-size;
}
.discover-header-row {
  display: flex;
  align-items: center;
  gap: 1rem;
}
.discover-subtitle {
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  color: var(--text-secondary);
}
@container (max-width: 36rem) {
  .discover-subtitle {
    display: none;
  }
}
.discover-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.75rem;
}
/* Wide enough for the whole placeholder. When the controls do not fit
   beside it, they wrap to the row below and the search keeps the full row. */
.discover-toolbar-search {
  flex: 1 1 23rem;
  min-width: min(100%, 23rem);
}
.discover-toolbar-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.75rem;
  margin-left: auto;
}
.discover-toolbar-btn {
  min-height: 2.375rem;
  padding: 0.375rem 0.75rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  color: var(--text-primary);
  font-size: 0.875rem;
  font-weight: 500;
}
/* On: "Hide library games" is pressed, or the filter pane is shown. */
.discover-toolbar-btn[aria-pressed="true"],
.discover-toolbar-btn[aria-expanded="true"] {
  background: var(--selected-bg);
  border-color: var(--selected-border);
  color: var(--selected-text);
}
.discover-toolbar-btn[aria-disabled="true"] {
  border-style: dashed;
  color: var(--text-secondary);
  cursor: default;
}
.discover-filter-count {
  background: var(--brand);
  color: var(--on-brand);
}
/* TV mode: a compact header, as in the Library, so more of the first card row
   shows on a TV or Steam Deck screen. The subtitle hides (its screen reader
   copy stays) and the search shares one row with the controls when they fit. */
.discover-scroller.is-tv-mode {
  padding: 0.75rem 1rem;
}
.is-tv-mode .discover-header {
  margin-bottom: 0.5rem;
}
.is-tv-mode .discover-header .ui-page-heading {
  font-size: 1.5rem;
  line-height: 1.75rem;
}
.is-tv-mode .discover-header .ui-page-heading-icon {
  width: 1.375rem;
  height: 1.375rem;
}
.is-tv-mode .discover-subtitle {
  display: none;
}
.is-tv-mode .discover-toolbar {
  margin-bottom: 0.625rem;
}
.is-tv-mode .discover-toolbar-search {
  flex: 1 1 12rem;
  min-width: min(100%, 12rem);
}
/* The row brings 4px of its own room for the focus rings. */
.discover-saved-searches {
  margin-bottom: calc(0.75rem - 4px);
}
.is-tv-mode .discover-saved-searches {
  margin-bottom: calc(0.5rem - 4px);
}
.is-tv-mode .discover-count-row {
  margin-bottom: 0.5rem;
}
.discover-count-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
  min-height: 1.25rem;
  margin-bottom: 0.75rem;
}
/* No visible count beside the error card; the live region stays in place. */
.discover-count-row--quiet {
  min-height: 0;
  margin-bottom: 0;
}
.discover-count {
  color: var(--text-secondary);
}
/* The hidden games: the toggle and the list, at the end of the count row. */
.discover-count-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 0.5rem;
  margin-left: auto;
}
.discover-count-btn {
  min-height: 2.25rem;
  padding: 0.25rem 0.625rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  color: var(--text-secondary);
  font-size: 0.8125rem;
  font-weight: 500;
}
.discover-count-btn[aria-disabled="true"] {
  border-style: dashed;
  color: var(--text-muted);
  cursor: default;
}
.discover-count-btn:not([aria-disabled="true"]):hover {
  color: var(--text-primary);
}
.discover-count-btn[aria-pressed="true"] {
  background: var(--selected-bg);
  border-color: var(--selected-border);
  color: var(--selected-text);
}
@media (pointer: coarse) {
  .discover-count-btn {
    min-height: 2.75rem;
  }
}
.discover-count-spinner {
  width: 0.875rem;
  height: 0.875rem;
  flex-shrink: 0;
  color: var(--text-muted);
  animation: discover-spin 0.9s linear infinite;
}
.discover-retry[aria-disabled="true"] {
  cursor: progress;
}
.discover-retry-spinner {
  animation: discover-spin 0.9s linear infinite;
}
@keyframes discover-spin {
  to {
    transform: rotate(360deg);
  }
}
/* The motion setting and the system setting stop the turn; the icon stays. */
.motion-off .discover-count-spinner,
.motion-off .discover-retry-spinner {
  animation: none;
}
@media (prefers-reduced-motion: reduce) {
  .discover-count-spinner,
  .discover-retry-spinner {
    animation: none;
  }
}
.discover-state {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  color: var(--text-primary);
}
.discover-state-title,
.discover-state-detail {
  overflow-wrap: anywhere;
}
.discover-state-detail {
  color: var(--text-secondary);
}
.discover-state-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}
.discover-state-actions > button {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
}
.discover-cards {
  row-gap: 1.5rem;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 220px), 1fr));
  transition: opacity var(--motion-fast) ease-out;
}
/* A new query is loading: the old cards stay, dimmed, until it answers. */
.discover-cards--refreshing {
  opacity: 0.55;
}
</style>
