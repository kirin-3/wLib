<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, useTemplateRef, watch, type Ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { IconArchive, IconCheck, IconChevronDown, IconLibraryPlus, IconStarFilled, IconX } from "@tabler/icons-vue";
import {
  api,
  CONSERVATIVE_PLATFORM_CAPABILITIES,
  type AddGameLookupIdentity,
  type AddGameLookupResponse,
  type AddGameLookupRow,
  type AddGameResponse,
  type BookmarkCandidate,
  type CatalogMatchSelection,
  type GameMatchCandidate,
  type GameMatchConflict,
  type GameMatchReason,
  type GameOwnership,
  type GameRecord,
  type PersonalBookmark,
  type PlatformCapabilities,
  type StoreLink,
} from "../../services/api";
import { gamesStore } from "../../composables/useGamesStore";
import { OWNERSHIP_LABELS, OWNERSHIP_VALUES } from "../../utils/ownership";
import {
  computeAddGameFieldFill,
  formatMatchReasons,
  toggleSelection,
  folderNameFromExePath,
  candidateIdentities,
  formatCandidateLabel,
} from "../../utils/gameMatch";
import { commandLineArgsPlaceholder, getLaunchModeOptions, launchModeHelp } from "../../utils/launchMode";
import type { LaunchMode } from "../../utils/launchMode";
import { loadPlatformCapabilities } from "../../utils/platformCapabilities";
import { useModalKeyboard } from "../../utils/modalKeyboard";
import { useControllerActions } from "../../utils/controllerActions";
import { ADD_GAME_HANDOFF_EVENT, openInstallArchive, type AddGameHandoffDetail } from "../../utils/installArchive";
import { useEventListener } from "../../composables/useEventListener";
import { t, tCountPlain } from "../../i18n";
import PathStatus from "../PathStatus.vue";
import CoverImage from "../CoverImage.vue";
import MatchIdentityPicker from "../MatchIdentityPicker.vue";
import CoverPlaceholder from "../CoverPlaceholder.vue";
import { gameCoverSrc } from "../../utils/gameCover";
import { readCoverText } from "../../utils/coverLink";

import { normalizeLcThreadUrl } from "../../utils/lewdcorner";
import { queryText, readQueryScreenshots, readStoreLinks, storeLabel } from "../../utils/storeLinks";
import {
  applyCatalogEntry,
  catalogFill,
  clearCatalogFill,
  versionToSave,
  type AddGamePrefillForm,
} from "../../utils/addGamePrefill";
import {
  ADD_GAME_CONTROLLER_HINTS,
  LC_URL_ERROR,
  addGameDraftKey,
  addGameOwnershipSummary,
  addGameRequired,
  addGameLookupText,
  addGameSaveBlock,
  addGameVersionHint,
  catalogFilledNames,
  chosenCollections,
  collectionsDraftValue,
  collectionsSummary,
  displayVersion,
  f95ThreadId,
  f95UrlError,
  findMatchingTitles,
  hasThread,
  keepKnownCollections,
  launchOptionsChanged,
  launchOptionsSummary,
  normalizeTitleKey,
  threadStateFacts,
  type AddGameBlockField,
  type AddGameError,
  type AddGameLookup,
} from "../../utils/addGameForm";
import { confirmAction } from "../../utils/confirm";
import {
  clearLayer,
  createRequestGate,
  deliberateBlanks,
  emptyLayers,
  fieldOrigin,
  DRAFT_FIELDS,
  remoteVersion,
  replaceLayer,
  resolveDraft,
  setTyped,
  submittedDraft,
  type DraftField,
  type DraftLayer,
  type DraftLayers,
} from "../../utils/addGameDraft";
import {
  initialPasteRows,
  correctedPasteRow,
  pasteFinished,
  pasteProblems,
  pasteReady,
  rowNote,
  rowSelectable,
  rowsToSubmit,
  type PasteMode,
  type PasteRow,
} from "../../utils/addGamePaste";
import {
  LOOKUP_DEBOUNCE_MS,
  lookupOptions,
  lookupStatus,
  moveActive,
  siteLabel,
  siteTaken,
  type LookupOption,
} from "../../utils/addGameLookup";
import {
  addPersonalBookmark,
  bookmarkDisplayHost,
  bookmarkDisplayLabel,
  removePersonalBookmark,
  removeSiteLineMatching,
  updatePersonalBookmark,
  validateBookmarkLabel,
  validateBookmarkUrl,
} from "../../utils/personalBookmarks";
import TText from "../TText.vue";

interface AddGamePayload {
  catalog_match?: CatalogMatchSelection;
  links: (StoreLink | string)[];
  personal_bookmarks: PersonalBookmark[];
  title: string;
  original_title: string;
  exe_path: string;
  ownership?: GameOwnership;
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
  site_tags?: string[];
  rating: string;
  developer: string;
  engine: string;
  launch_mode: LaunchMode;
  command_line_args: string;
  screenshots: string[];
  /** Fields the user emptied on purpose, with the value they hid. */
  cleared_fields?: Partial<Record<DraftField, string>>;
  /** One ID per draft: a repeated Save of it adds no second game. */
  request_id?: string;
  /** `site:id` keys chosen in the shared input, checked again at add. */
  entered_identities?: string[];
  /** A cover image dropped on the draft; applied to the new game after the add. */
  dropped_cover_stage?: string;
  /** The ticked collections, only when they differ from the collection for new games. */
  collections?: string[];
}

// saving: the parent is still adding (it fetches F95 metadata, which can take minutes).
const isOpen = defineModel<boolean>({ required: true });
// The draft went to the archive installer and comes back if the install is cancelled.
let handoffPending = false;
let restoringDraft = false;
// error: the last failed add, shown at its field (LibraryView routes it).
const props = defineProps<{
  saving?: boolean;
  error?: AddGameError | null | undefined;
  existingGames?: readonly Pick<GameRecord, "id" | "title">[] | undefined;
}>();
const emit = defineEmits<{
  save: [payload: AddGamePayload];
  "open-game": [gameId: number];
  /** The file becomes a part of the game that has the thread. */
  "add-part": [game: { gameId: number; title: string }, exePath: string];
}>();

const route = useRoute();
const router = useRouter();

const links = ref<StoreLink[]>([]);
const otherSitePages = ref("");
const archiveLinkError = ref<AddGameError | null>(null);
const submittedPages = ref("");
watch(otherSitePages, () => { archiveLinkError.value = null; });
const submittedSiteLinks = computed(() => otherSitePages.value.split(/\r?\n/).map(url => url.trim()).filter(Boolean));
const lookupInput = useTemplateRef<HTMLInputElement>("lookupInput");
// A bookmark the shared input offered (an unfamiliar host); saved only after confirmation.
const bookmarkOffer = ref<BookmarkCandidate | null>(null);
// The site and ID of each selected page URL, for its removable item.
const pageIdentities = ref<Record<string, { site: string; id: string }>>({});
const personalBookmarks = ref<PersonalBookmark[]>([]);
const newBookmarkUrl = ref("");
const newBookmarkLabel = ref("");
const newBookmarkError = ref("");
const newBookmarkUrlInput = useTemplateRef<HTMLInputElement>("newBookmarkUrlInput");
const editingBookmarkIndex = ref<number | null>(null);
const editBookmarkLabel = ref("");
const editBookmarkUrl = ref("");
const editBookmarkError = ref("");
const editBookmarkLabelInput = useTemplateRef<HTMLInputElement[]>("editBookmarkLabelInput");
const dismissedBookmarkCandidateUrl = ref("");
const pendingBookmarkLabel = ref("");
const pendingBookmarkError = ref("");
const addBookmarkConfirmLabelInput = useTemplateRef<HTMLInputElement>("addBookmarkConfirmLabelInput");
watch(
  () => props.error,
  (error) => {
    if (error) isSubmitting.value = false;
    collectionsErrorSeen.value = false;
    if (error?.field === "collections") {
      if (error.collection) dropLostCollection(error.collection);
      void openGroup(collectionsOpen, collectionsGroup);
    }
    dismissedBookmarkCandidateUrl.value = "";
    pendingBookmarkLabel.value = "";
    pendingBookmarkError.value = "";
  },
);

const confirmPendingBookmark = async () => {
  const candidate = activeBookmarkCandidate.value;
  if (!candidate) return;
  pendingBookmarkError.value = "";
  const labelRes = validateBookmarkLabel(pendingBookmarkLabel.value);
  if (!labelRes.ok) {
    pendingBookmarkError.value = labelRes.error;
    return;
  }
  const added = addPersonalBookmark(personalBookmarks.value, {
    label: labelRes.label,
    url: candidate.url,
  });
  if (!added.ok) {
    pendingBookmarkError.value = added.error;
    return;
  }
  if (added.duplicate) {
    pendingBookmarkError.value = t("add.form.this_bookmark_address_is_already");
    return;
  }
  personalBookmarks.value = added.bookmarks;
  if (bookmarkOffer.value) {
    bookmarkOffer.value = null;
    resetLookup();
  } else {
    otherSitePages.value = removeSiteLineMatching(otherSitePages.value, candidate.url);
    dismissedBookmarkCandidateUrl.value = candidate.url;
  }
  pendingBookmarkLabel.value = "";
  pendingBookmarkError.value = "";
  await nextTick();
  lookupInput.value?.focus();
};

const cancelPendingBookmark = async () => {
  const candidate = activeBookmarkCandidate.value;
  if (bookmarkOffer.value) bookmarkOffer.value = null;
  else if (candidate) dismissedBookmarkCandidateUrl.value = candidate.url;
  pendingBookmarkLabel.value = "";
  pendingBookmarkError.value = "";
  await nextTick();
  lookupInput.value?.focus();
};

const addDraftBookmark = async () => {
  newBookmarkError.value = "";
  const url = newBookmarkUrl.value;
  const urlRes = validateBookmarkUrl(url);
  if (!urlRes.ok) {
    newBookmarkError.value = urlRes.error;
    return;
  }
  const input = newBookmarkUrl.value;
  const classified = await api.classifyManualLink(urlRes.url, f95Url.value, lcUrl.value).catch(() => null);
  if (input !== newBookmarkUrl.value || !isOpen.value) return;
  if (!classified?.success && classified?.kind !== "thread_conflict") {
    newBookmarkError.value = classified?.error || t("add.form.could_not_check_this_address");
    return;
  }
  const added = addPersonalBookmark(personalBookmarks.value, {
    label: newBookmarkLabel.value,
    url: urlRes.url,
  });
  if (!added.ok) {
    newBookmarkError.value = added.error;
    return;
  }
  if (added.duplicate) {
    newBookmarkError.value = t("add.form.this_bookmark_address_is_already");
    return;
  }
  personalBookmarks.value = added.bookmarks;
  newBookmarkUrl.value = "";
  newBookmarkLabel.value = "";
  await nextTick();
  newBookmarkUrlInput.value?.focus();
};

const startEditDraftBookmark = async (index: number) => {
  const current = personalBookmarks.value[index];
  if (!current) return;
  editingBookmarkIndex.value = index;
  editBookmarkLabel.value = current.label;
  editBookmarkUrl.value = current.url;
  editBookmarkError.value = "";
  await nextTick();
  editBookmarkLabelInput.value?.[0]?.focus();
};

const saveEditDraftBookmark = async () => {
  const index = editingBookmarkIndex.value;
  if (index === null) return;
  const current = personalBookmarks.value[index];
  if (!current) return;
  const urlRes = validateBookmarkUrl(editBookmarkUrl.value);
  if (!urlRes.ok) {
    editBookmarkError.value = urlRes.error;
    return;
  }
  if (urlRes.url !== current.url) {
    const input = editBookmarkUrl.value;
    const classified = await api.classifyManualLink(urlRes.url, f95Url.value, lcUrl.value).catch(() => null);
    if (input !== editBookmarkUrl.value || !isOpen.value || index !== editingBookmarkIndex.value || personalBookmarks.value[index] !== current) return;
    if (!classified?.success && classified?.kind !== "thread_conflict") {
      editBookmarkError.value = classified?.error || t("add.form.could_not_check_this_address");
      return;
    }
  }
  const updated = updatePersonalBookmark(personalBookmarks.value, index, {
    label: editBookmarkLabel.value,
    url: urlRes.url,
  });
  if (!updated.ok) {
    editBookmarkError.value = updated.error;
    return;
  }
  personalBookmarks.value = updated.bookmarks;
  await cancelEditDraftBookmark();
};

const cancelEditDraftBookmark = async () => {
  const index = editingBookmarkIndex.value;
  editingBookmarkIndex.value = null;
  editBookmarkError.value = "";
  await nextTick();
  modalRef.value?.querySelector<HTMLButtonElement>(`[data-bookmark-edit="${index}"]`)?.focus();
};

const removeDraftBookmark = (index: number) => {
  if (editingBookmarkIndex.value === index) cancelEditDraftBookmark();
  else if (editingBookmarkIndex.value !== null && editingBookmarkIndex.value > index) {
    editingBookmarkIndex.value -= 1;
  }
  personalBookmarks.value = removePersonalBookmark(personalBookmarks.value, index);
};

const openDraftBookmark = (url: string) => {
  const checked = validateBookmarkUrl(url);
  if (!checked.ok) return;
  void api.openInBrowser(checked.url);
};
// The draft: one value per field and origin (utils/addGameDraft.ts).
const layers = ref<DraftLayers>(emptyLayers());
const draftValues = computed(() => resolveDraft(layers.value));
// A field the user edits: reading shows the winning value, writing records a typed value.
const draftField = (field: DraftField) => computed<string>({
  get: () => draftValues.value[field],
  set: (value: string) => { layers.value = setTyped(layers.value, field, value); },
});
// The selection layer: the chosen catalog group, then its thread's catalog entry.
const candidateValues = ref<DraftLayer>({});
const threadValues = ref<DraftLayer>({});
const previewSites = new Set(["dlsite", "steam", "vndb", "itch", "ryuugames"]);
// Store-only selections use the preview layer. Other matches keep their group values.
const refreshSelection = () => {
  const group = currentMatch.value?.selected.some(key => !previewSites.has(key.split(":")[0] ?? "")) ? candidateValues.value : {};
  const thread = replaceLayer(emptyLayers(), "selection", threadValues.value).selection;
  layers.value = replaceLayer(layers.value, "selection", { ...group, ...thread });
};
const title = draftField("title");
const originalTitle = ref("");
const exePath = ref("");
// A cover image dropped on the draft (staged by the backend, written after the add).
const droppedCover = ref<{ stageId: string; previewUrl: string; name: string } | null>(null);
const removeDroppedCover = () => {
  const stageId = droppedCover.value?.stageId;
  droppedCover.value = null;
  if (stageId) void api.discardDroppedCover(stageId).catch(() => undefined);
};
const ownership = ref<GameOwnership>("wishlist");
const ownershipUserChosen = ref(false);
const ownershipOptions = OWNERSHIP_VALUES.map((value) => ({
  value,
  label: OWNERSHIP_LABELS[value],
}));
const onOwnershipChange = (event: Event) => {
  ownershipUserChosen.value = true;
  ownership.value = (event.target as HTMLSelectElement).value as GameOwnership;
};
const ownershipSummary = computed(() => addGameOwnershipSummary(ownership.value, exePath.value));
const libraryGames = computed(() => props.existingGames ?? gamesStore.games.value);
const titleMatches = computed(() => findMatchingTitles(libraryGames.value, title.value));
const acknowledgedTitleKey = ref("");
const showTitleWarning = computed(() => {
  const key = normalizeTitleKey(title.value);
  return !!key && titleMatches.value.length > 0 && acknowledgedTitleKey.value !== key;
});
const acknowledgeTitleWarning = () => {
  acknowledgedTitleKey.value = normalizeTitleKey(title.value);
};
const f95Url = ref("");
const lcUrl = ref("");
const lcEnabled = ref(false);
const showLc = computed(() => lcEnabled.value || !!lcUrl.value || !!readQueryValue(route.query.lcurl));
const lcError = computed(() =>
  lcUrl.value.trim() && !normalizeLcThreadUrl(lcUrl.value) ? LC_URL_ERROR : "",
);
const f95Error = computed(() => f95UrlError(f95Url.value, lcUrl.value));
// A link error shows once the user leaves the field (or Save points to it),
// not while the first characters are typed. It still blocks Save at once.
const f95Touched = ref(false);
const lcTouched = ref(false);
const shownF95Error = computed(() => (f95Touched.value ? f95Error.value : ""));
const shownLcError = computed(() => (lcTouched.value ? lcError.value : ""));
// A server error hides once the user changes the value that failed.
const shownError = computed(() => {
  const error = archiveLinkError.value ?? props.error;
  if (error?.field === "site" && submittedPages.value !== otherSitePages.value) return null;
  if (!error) return null;
  if (error.field === "collections" && collectionsErrorSeen.value) return null;
  if (error.field === "title" && error.value !== undefined && title.value.trim() !== error.value) return null;
  if (error.field === "exe" && error.value !== undefined && exePath.value.trim() !== error.value) return null;
  if (error.field === "ownership" && error.value !== undefined && ownership.value !== error.value) return null;
  if (error.field === "f95" && error.value !== undefined && f95Url.value.trim() !== error.value) return null;
  if (error.field === "lc" && error.value !== undefined && normalizeLcThreadUrl(lcUrl.value) !== error.value) return null;
  return error;
});
const offerPart = (error: Pick<AddGameError, "partOf"> | null) => {
  if (error?.partOf) emit("add-part", error.partOf, exePath.value.trim());
};
const fieldError = (field: AddGameError["field"]) => (shownError.value?.field === field ? shownError.value : null);
const activeBookmarkCandidate = computed<BookmarkCandidate | null>(() => {
  if (bookmarkOffer.value) return bookmarkOffer.value;
  const candidate = fieldError("site")?.bookmarkCandidate;
  if (!candidate || candidate.url === dismissedBookmarkCandidateUrl.value) return null;
  return candidate;
});
watch(activeBookmarkCandidate, async (candidate) => {
  if (!candidate) return;
  pendingBookmarkLabel.value = "";
  pendingBookmarkError.value = "";
  await nextTick();
  addBookmarkConfirmLabelInput.value?.focus();
});
// The last catalog lookup of a thread link, kept only while that link stays unchanged.
const lookup = ref<AddGameLookup | null>(null);
const lookupFor = ref<{ source: "f95" | "lc"; url: string } | null>(null);
// Browse or path inspection failed (a bridge exception, not a missing file).
const exeError = ref("");
const matchCandidates = ref<GameMatchCandidate[]>([]);
const matchReasons = ref<GameMatchReason[]>([]);
const matchConflict = ref<GameMatchConflict | null>(null);
type ThreadOwner = { gameId: number; title: string };
const ownerOfThread = (game: { id: number; title: string }, keys: readonly string[]): ThreadOwner | undefined =>
  hasThread(gamesStore.games.value.find((entry) => entry.id === game.id), keys) ? { gameId: game.id, title: game.title } : undefined;
/** The game with the thread that the catalog found for the file. */
const matchOwner = ref<ThreadOwner | undefined>();
/** Offers the file of the form to the library game that has its thread. */
const partOwner = computed(() => (exePath.value.trim() ? lookupOwner.value ?? matchOwner.value : undefined));
// The applied match: its selected identities and the field values it filled,
// so a changed selection replaces only what the match filled.
// `origin`: "file" for a match of the chosen file, "search" for a choice in the shared input.
// Another file replaces only a file match.
const appliedMatch = ref<{
  candidate: GameMatchCandidate;
  filled: { f95Url: string; lcUrl: string; addedPages: string[] };
  origin: "file" | "search";
} | null>(null);
// Sites the user entered before the match: shown, never replaced.
const matchLockedSites = computed(() => {
  const filled = appliedMatch.value?.filled;
  const locked: string[] = links.value.map(link => link.source);
  if (f95Url.value.trim() && f95Url.value !== filled?.f95Url) locked.push("f95");
  if (lcUrl.value.trim() && lcUrl.value !== filled?.lcUrl) locked.push("lc");
  for (const url of submittedSiteLinks.value) {
    const page = pageIdentities.value[url];
    if (page && !filled?.addedPages.includes(url)) locked.push(page.site);
  }
  return locked;
});
const lcSuggested = ref("");
const lcSuggestedFor = ref("");
// A catalog partner thread of the entered one: offered, saved only when chosen.
const partnerOffer = ref<{ site: "f95" | "lc"; url: string } | null>(null);
// Catalog-only store links of an extension add: saved only when chosen.
const suggestedLinks = ref<StoreLink[]>([]);
// Store links the catalog entry of the chosen thread lists: offered, saved only when chosen.
const threadSuggestedLinks = ref<StoreLink[]>([]);
const offeredLinks = computed(() => {
  const seen = new Set<string>();
  return [...suggestedLinks.value, ...threadSuggestedLinks.value].filter((link) => {
    const key = `${link.source}:${link.id}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
});
const suggestedIdentities = computed(() =>
  offeredLinks.value.map((link) => ({ key: `${link.source}:${link.id}`, site: link.source, id: link.id, url: link.url })),
);
const chosenSuggestions = computed(() =>
  suggestedIdentities.value
    .filter((item) => links.value.some((link) => `${link.source}:${link.id}` === item.key))
    .map((item) => item.key),
);
const toggleSuggestedLink = (key: string) => {
  const link = offeredLinks.value.find((item) => `${item.source}:${item.id}` === key);
  if (!link) return;
  links.value = chosenSuggestions.value.includes(key)
    ? links.value.filter((item) => `${item.source}:${item.id}` !== key)
    : [...links.value, link];
};
const acceptPartnerOffer = () => {
  const offer = partnerOffer.value;
  if (!offer) return;
  if (offer.site === "f95" && !f95Url.value.trim()) {
    f95Url.value = offer.url;
  } else if (offer.site === "lc" && !lcUrl.value.trim()) {
    lcUrl.value = offer.url;
    // Clearing an accepted partner later records it as dismissed.
    lcSuggested.value = offer.url;
    lcSuggestedFor.value = f95Url.value.trim();
  }
  partnerOffer.value = null;
};
const threadCompleted = ref<boolean>();
// The thread's On Hold and Abandoned prefixes, when the page or catalog gave them.
const threadOnhold = ref<boolean>();
const threadAbandoned = ref<boolean>();
// The catalog's read time of the two states; empty for an LC page read.
const threadStatesSeenAt = ref("");
const findingPartner = ref(false);
let partnerRequest = 0;
const shownLookup = computed<AddGameLookup | null>(() => {
  if (findingPartner.value) return { state: "looking" };
  const target = lookupFor.value;
  if (!lookup.value || !target) return null;
  const current = target.source === "f95" ? f95Url.value.trim() : normalizeLcThreadUrl(lcUrl.value);
  return current === target.url ? lookup.value : null;
});
const lookupText = computed(() => {
  const fields = DRAFT_FIELDS.filter(field => fieldOrigin(layers.value, field) === "site")
    .map(field => field === "coverImage" ? "cover" : field);
  return addGameLookupText(shownLookup.value, showPreview.value, fields);
});
const version = draftField("version");
// The version an extension page sent: a reference, never the installed version.
const extensionVersion = ref("");
// The version of the chosen catalog group, until a thread lookup gives one.
const candidateVersion = ref("");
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
const coverImage = draftField("coverImage");
const coverText = (value: string) => readCoverText(value, platformCapabilities.value.platform === "windows");
// Screenshots sent by an LC page add, kept only for that LC thread.
const screenshots = ref<string[]>([]);
const screenshotsFor = ref("");
const selectedScreenshots = computed(() =>
  screenshotsFor.value && normalizeLcThreadUrl(lcUrl.value) === screenshotsFor.value ? screenshots.value : [],
);
const tags = draftField("tags");
const rating = draftField("rating");
const developer = draftField("developer");
const engine = draftField("engine");
const launchMode = ref<LaunchMode>("auto");
const commandLineArgs = ref("");
// Collections: the one for new games (Settings) is ticked when the form opens.
const collectionOptions = ref<string[]>([]);
const newGameCollection = ref("");
const tickedCollections = ref<string[]>([]);
const hasSmartCollections = ref(false);
const collectionsState = ref<"loading" | "ready" | "failed">("loading");
const collectionsOpen = ref(false);
const newCollectionName = ref("");
const newCollectionInput = useTemplateRef<HTMLInputElement>("newCollectionInput");
const newCollectionError = ref("");
const creatingCollection = ref(false);
// A changed tick answers the error of the last add.
const collectionsErrorSeen = ref(false);
let collectionsRequest = 0;
const collectionsToSend = computed(() =>
  collectionsState.value === "ready" ? chosenCollections(tickedCollections.value, newGameCollection.value) : undefined,
);
const collectionsStateText = computed(() => {
  if (collectionsState.value === "loading") return t("add.form.loading");
  return collectionsState.value === "failed" ? t("add.form.could_not_load") : collectionsSummary(tickedCollections.value);
});

const loadCollections = async (settings = api.getSettings()) => {
  const request = ++collectionsRequest;
  if (collectionsState.value !== "ready") collectionsState.value = "loading";
  try {
    const loaded = await settings;
    if (request !== collectionsRequest || !isOpen.value) return;
    // Ticks the user changed stay (also in a draft that comes back from the archive installer).
    const changed = chosenCollections(tickedCollections.value, newGameCollection.value) !== undefined;
    collectionOptions.value = loaded.collections ?? [];
    newGameCollection.value = loaded.new_game_collection ?? "";
    hasSmartCollections.value = !!loaded.library_filter_presets?.length;
    tickedCollections.value = keepKnownCollections(
      changed ? tickedCollections.value : [newGameCollection.value], collectionOptions.value,
    );
    collectionsState.value = "ready";
  } catch (error) {
    console.error("Could not load the collections", error);
    if (request === collectionsRequest && collectionsState.value !== "ready") collectionsState.value = "failed";
  }
};

// Sync or another window removed a ticked collection: untick it and read the list again.
const dropLostCollection = (name: string) => {
  const key = name.trim().toLowerCase();
  const keep = (entry: string) => entry.toLowerCase() !== key;
  collectionOptions.value = collectionOptions.value.filter(keep);
  tickedCollections.value = tickedCollections.value.filter(keep);
  void loadCollections();
};

const toggleCollection = (name: string) => {
  collectionsErrorSeen.value = true;
  tickedCollections.value = tickedCollections.value.includes(name)
    ? tickedCollections.value.filter((entry) => entry !== name)
    : keepKnownCollections([...tickedCollections.value, name], collectionOptions.value);
};

const addCollection = async () => {
  if (creatingCollection.value) return;
  const name = newCollectionName.value.trim();
  if (!name) {
    newCollectionError.value = t("add.form.enter_a_collection_name");
    return;
  }
  const draft = draftRequestId;
  creatingCollection.value = true;
  newCollectionError.value = "";
  try {
    const result = await api.createCollection(name);
    if (draft !== draftRequestId) return;
    if (!result?.success) {
      newCollectionError.value = result?.error || t("add.form.could_not_create_the_collection");
      return;
    }
    // A list that is still loading does not have the new collection.
    collectionsRequest++;
    collectionOptions.value = result.collections ?? [...collectionOptions.value, name];
    tickedCollections.value = keepKnownCollections([...tickedCollections.value, name], collectionOptions.value);
    collectionsErrorSeen.value = true;
    newCollectionName.value = "";
  } catch (error) {
    console.error("Could not create the collection", error);
    if (draft === draftRequestId) newCollectionError.value = t("add.form.could_not_create_the_collection");
  } finally {
    creatingCollection.value = false;
  }
};
watch(newCollectionName, () => { newCollectionError.value = ""; });
// "Launch options" is closed unless it holds a change from the default.
const launchOpen = ref(false);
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
    console.error("Failed to load RPG Maker Linux runner status", e);
    rpgmakerLinuxRunnerAvailable.value = false;
  }
};

const readQueryValue = (value: unknown): string => {
  if (Array.isArray(value)) {
    return typeof value[0] === "string" ? value[0] : "";
  }
  return typeof value === "string" ? value : "";
};

// The fields the last catalog lookup filled, so a lookup of another thread can replace them.
let lastCatalogFill: Partial<AddGamePrefillForm> = {};
const prefillForm = (): AddGamePrefillForm => ({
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
});
// Links and thread states follow the old fill rules; descriptive fields use the selection layer.
const setLinkStates = (form: AddGamePrefillForm) => {
  links.value = form.links;
  threadCompleted.value = form.threadCompleted;
  threadOnhold.value = form.threadOnhold;
  threadAbandoned.value = form.threadAbandoned;
  threadStatesSeenAt.value = form.threadStatesSeenAt;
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
  // Only a real thread link is looked up; a bad one shows its error instead.
  const url = source === "f95" ? (f95ThreadId(f95) ? f95 : "") : normalizeLcThreadUrl(lc);
  findingPartner.value = false;
  lookup.value = null;
  lookupFor.value = null;
  if (catalogVersionSource.value === source && url !== catalogVersionFor.value) {
    clearCatalogVersion();
  }
  // Invalidate the previous thread's layer immediately, even if the next
  // lookup fails or the selection changes to a store without a thread.
  if (!url || catalogVersionFor.value !== url) {
    threadValues.value = {};
    threadSuggestedLinks.value = [];
    refreshSelection();
    setLinkStates(clearCatalogFill(prefillForm(), lastCatalogFill));
    lastCatalogFill = {};
    clearCatalogVersion();
    if (!url) return;
  }
  findingPartner.value = true;
  try {
    const result = await api.lookupLcPartner(url);
    if (request !== partnerRequest || !isOpen.value || f95 !== f95Url.value.trim() || lc !== lcUrl.value.trim()) return;
    // The partner thread stays a suggestion: it is saved only when chosen.
    const partner: string[] = [];
    partnerOffer.value = null;
    if (source === "lc" && !f95 && result.f95_url) {
      partnerOffer.value = { site: "f95", url: result.f95_url };
    }
    if (source === "f95" && !lc && result.lc_url) {
      partnerOffer.value = { site: "lc", url: result.lc_url };
    }
    lookupFor.value = { source, url };
    const entry = result.catalog_entry;
    const before = prefillForm();
    // Values an earlier lookup filled (the user changed the link) give way to this thread.
    const base = clearCatalogFill(before, lastCatalogFill);
    lastCatalogFill = {};
    if (!entry) {
      threadValues.value = {};
      threadSuggestedLinks.value = [];
      refreshSelection();
      setLinkStates(base);
      lookup.value = { state: "not-found", source, filled: partner };
      return;
    }
    // Read every entry value; the draft decides which ones show.
    const read = applyCatalogEntry(
      { ...base, links: [], title: "", developer: "", coverImage: "", tags: "", rating: "", engine: "" },
      entry,
    );
    // Partner store links of the thread are offered, never selected for the user.
    threadSuggestedLinks.value = read.links.filter(
      (link) => !base.links.some((own) => own.source === link.source && own.id === link.id),
    );
    const applied = { ...read, links: base.links };
    lastCatalogFill = catalogFill(base, { ...applied, title: base.title, developer: base.developer, coverImage: base.coverImage, tags: base.tags, rating: base.rating, engine: base.engine });
    threadValues.value = {
      title: applied.title,
      developer: applied.developer,
      coverImage: applied.coverImage,
      tags: applied.tags,
      rating: applied.rating,
      engine: applied.engine,
    };
    refreshSelection();
    setLinkStates(applied);
    const after = prefillForm();
    if (applied.catalogVersion) {
      catalogVersion.value = applied.catalogVersion;
      catalogVersionSource.value = source;
      catalogVersionFor.value = url;
    }
    lookup.value = {
      state: "found",
      filled: [...catalogFilledNames(before, after), ...partner],
      engine: String(entry.engine || ""),
      version: applied.catalogVersion,
    };
  } catch (error) {
    console.error("Could not look up the catalog thread", error);
    if (request === partnerRequest && isOpen.value) {
      lookup.value = { state: "failed" };
      lookupFor.value = { source, url };
    }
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

// Unsaved input: any value the user can enter differs from the form as it opened.
const draftKey = () => addGameDraftKey({
  ownership: ownershipUserChosen.value ? ownership.value : "",
  links: links.value, personalBookmarks: personalBookmarks.value, otherSitePages: otherSitePages.value,
  ...resolveDraft(clearLayer(layers.value, "site")),
  blanks: JSON.stringify(deliberateBlanks(layers.value)),
  originalTitle: originalTitle.value, exePath: exePath.value, f95Url: f95Url.value,
  lcUrl: lcUrl.value,
  launchMode: launchMode.value, commandLineArgs: commandLineArgs.value,
  collections: collectionsDraftValue(tickedCollections.value, newGameCollection.value),
});
const cleanDraft = ref("");
const hasNewBookmark = computed(() => !!(newBookmarkUrl.value.trim() || newBookmarkLabel.value.trim()));
const isDirty = computed(() =>
  draftKey() !== cleanDraft.value || hasNewBookmark.value || editingBookmarkIndex.value !== null || pasteRows.value !== null || droppedCover.value !== null
  || !!newCollectionName.value.trim(),
);
watch([newBookmarkUrl, newBookmarkLabel], () => { newBookmarkError.value = ""; });

// A bookmark and a new collection need their own Add. Never silently drop their inputs on Save.
const unfinishedInput = () => {
  if (editingBookmarkIndex.value !== null) {
    editBookmarkError.value ||= t("add.form.save_or_cancel_this_bookmark");
    editBookmarkLabelInput.value?.[0]?.focus();
    return true;
  }
  if (newCollectionName.value.trim()) {
    newCollectionError.value ||= t("add.form.add_this_collection_or_clear");
    void openGroup(collectionsOpen, collectionsGroup).then(() => newCollectionInput.value?.focus());
    return true;
  }
  if (!hasNewBookmark.value) return false;
  newBookmarkError.value ||= t("add.form.add_this_bookmark_or_clear");
  newBookmarkUrlInput.value?.focus();
  return true;
};

// Auto-fill from query params when opened
watch(
  () => [isOpen.value, route.query] as const,
  ([isOpen, query], previous) => {
    if (!isOpen) {
      return;
    }

    const imported = readQueryValue(query.action) === "import";
    if (imported) {
      links.value = readStoreLinks(queryText(query.links));
      // The page's values are the extension layer: edits and selections win over them.
      // The store values stay until the links change: the same page can be sent twice.
      layers.value = replaceLayer({ ...emptyLayers(), site: layers.value.site }, "extension", {
        title: readQueryValue(query.title),
        // A page can send an address that is no full link; the user did not type it.
        coverImage: coverText(readQueryValue(query.coverImage)).kind === "link" ? readQueryValue(query.coverImage) : "",
        tags: parseImportedTags(readQueryValue(query.tags)),
        rating: readQueryValue(query.rating),
        developer: readQueryValue(query.developer),
        engine: readQueryValue(query.engine),
      });
      candidateValues.value = {};
      threadValues.value = {};
      candidateVersion.value = "";
      extensionVersion.value = readQueryValue(query.version);
      originalTitle.value = readQueryValue(query.originalTitle);
      partnerRequest++;
      findingPartner.value = false;
      f95Url.value = readQueryValue(query.f95url);
      lcUrl.value = readQueryValue(query.lcurl);
      // Imported links are complete: a bad one shows its error at once.
      f95Touched.value = !!f95Url.value.trim();
      lcTouched.value = !!lcUrl.value.trim();
      lookup.value = null;
      lookupFor.value = null;
      // The page's catalog partners: offered, never filled in.
      lcSuggested.value = "";
      lcSuggestedFor.value = "";
      const offeredLc = readQueryValue(query.lcSuggested);
      const offeredF95 = readQueryValue(query.f95Suggested);
      partnerOffer.value = offeredLc && !lcUrl.value.trim()
        ? { site: "lc", url: offeredLc }
        : offeredF95 && !f95Url.value.trim()
          ? { site: "f95", url: offeredF95 }
          : null;
      suggestedLinks.value = readStoreLinks(queryText(query.suggestedLinks));
      const completed = readQueryValue(query.threadCompleted);
      threadCompleted.value = completed ? completed === "true" : undefined;
      const onhold = readQueryValue(query.threadOnhold);
      threadOnhold.value = onhold ? onhold === "true" : undefined;
      const abandoned = readQueryValue(query.threadAbandoned);
      threadAbandoned.value = abandoned ? abandoned === "true" : undefined;
      threadStatesSeenAt.value = readQueryValue(query.threadStatesSeenAt);
      clearCatalogVersion();
      screenshots.value = readQueryScreenshots(query.screenshots);
      screenshotsFor.value = normalizeLcThreadUrl(lcUrl.value);
      lastCatalogFill = {};
    }
    // A draft back from the archive installer keeps its unsaved state.
    if (restoringDraft) {
      restoringDraft = false;
      return;
    }
    // The form as it opened (or as an import filled it) is not unsaved input.
    if (imported || !previous?.[0]) {
      cleanDraft.value = draftKey();
      launchOpen.value = launchOptionsChanged(launchMode.value, commandLineArgs.value);
    }
  },
  { immediate: true },
);

watch(
  () => isOpen.value,
  (isOpen) => {
    if (isOpen) {
      const settings = api.getSettings();
      void settings.then(loaded => { lcEnabled.value = !!loaded.lc_enabled; }).catch(console.error);
      void loadCollections(settings);
      void loadRpgmakerLinuxRunnerStatus();
      return;
    }
    // Handed to the archive installer: the draft waits until the install ends.
    if (handoffPending) return;
    // Reset on every close, including when the parent closes the modal after saving.
    resetForm();
  },
);

function resetForm() {
  coverPickError.value = "";
  removeDroppedCover();
  isSubmitting.value = false;
  links.value = [];
  layers.value = emptyLayers();
  candidateValues.value = {};
  threadValues.value = {};
  extensionVersion.value = "";
  candidateVersion.value = "";
  resetLookup();
  bookmarkOffer.value = null;
  pageIdentities.value = {};
  pasteRows.value = null;
  pasteEdit.value = null;
  pasteError.value = "";
  pasteMode.value = "";
  pasteBusy.value = false;
  pasteRequestIds.clear();
  draftRequestId = newRequestId();
  originalTitle.value = "";
  exePath.value = "";
  ownership.value = "wishlist";
  ownershipUserChosen.value = false;
  f95Url.value = "";
  lcUrl.value = "";
  lcSuggested.value = "";
  lcSuggestedFor.value = "";
  partnerOffer.value = null;
  suggestedLinks.value = [];
  threadSuggestedLinks.value = [];
  threadCompleted.value = undefined;
  threadOnhold.value = undefined;
  threadAbandoned.value = undefined;
  threadStatesSeenAt.value = "";
  findingPartner.value = false;
  partnerRequest++;
  clearCatalogVersion();
  screenshots.value = [];
  screenshotsFor.value = "";
  otherSitePages.value = "";
  submittedPages.value = "";
  archiveLinkError.value = null;
  personalBookmarks.value = [];
  newBookmarkUrl.value = "";
  newBookmarkLabel.value = "";
  newBookmarkError.value = "";
  editingBookmarkIndex.value = null;
  editBookmarkLabel.value = "";
  editBookmarkUrl.value = "";
  editBookmarkError.value = "";
  dismissedBookmarkCandidateUrl.value = "";
  pendingBookmarkLabel.value = "";
  pendingBookmarkError.value = "";
  launchMode.value = "auto";
  commandLineArgs.value = "";
  launchOpen.value = false;
  collectionsRequest++;
  collectionOptions.value = [];
  newGameCollection.value = "";
  tickedCollections.value = [];
  hasSmartCollections.value = false;
  collectionsState.value = "loading";
  collectionsOpen.value = false;
  newCollectionName.value = "";
  newCollectionError.value = "";
  lastCatalogFill = {};
  inspectRequest++;
  lookup.value = null;
  lookupFor.value = null;
  f95Touched.value = false;
  lcTouched.value = false;
  exeError.value = "";
  matchCandidates.value = [];
  matchReasons.value = [];
  matchConflict.value = null;
  matchOwner.value = undefined;
  appliedMatch.value = null;
  acknowledgedTitleKey.value = "";
}

const close = () => {
  if (readQueryValue(route.query.action) === "import") {
    router.replace({ query: {} });
  }
  isOpen.value = false;
};


// X, Cancel, Esc and controller B ask before they discard unsaved input.
// A successful add closes from LibraryView and never asks.
let closePromptOpen = false;
const requestClose = async () => {
  if (closePromptOpen || pasteBusy.value || isSubmitting.value || props.saving) return;
  if (pasteRows.value) {
    await closePastePreview();
    return;
  }
  if (isDirty.value) {
    closePromptOpen = true;
    try {
      const discard = await confirmAction({
        title: t("add.form.request_close.title"),
        message: t("add.form.request_close.message"),
        confirmLabel: t("common.button.discard"),
        cancelLabel: t("add.form.request_close.cancel_button"),
        danger: true,
      });
      if (!discard || !isOpen.value) return;
    } finally {
      closePromptOpen = false;
    }
  }
  close();
};
// A click beside the dialog closes only an empty form: a stray click must not
// discard input, and it should not open a question either.
const closeFromBackdrop = () => {
  if (!isDirty.value && !isSubmitting.value && !props.saving) close();
};

const installFromArchive = async () => {
  if (pasteRows.value || props.saving || isSubmitting.value || lcError.value || f95Error.value || findingPartner.value) return;
  if (unfinishedInput()) return;
  if (coverNeedsCheck()) {
    const draft = draftRequestId;
    const usable = await settleCover();
    if (draft !== draftRequestId || !isOpen.value) return;
    if (!usable) {
      coverInput.value?.focus();
      return;
    }
  }
  // Resolve unfamiliar addresses here while the user can still confirm or fix them.
  const pages = otherSitePages.value;
  for (const url of submittedSiteLinks.value) {
    const result = await api.classifyManualLink(url, f95Url.value, lcUrl.value).catch(() => null);
    if (!isOpen.value || pages !== otherSitePages.value) return;
    if (!result?.success || result.kind === "unknown_host") {
      submittedPages.value = pages;
      dismissedBookmarkCandidateUrl.value = "";
      archiveLinkError.value = {
        field: "site",
        message: result?.error || t("add.form.check_this_site_page_before"),
        ...(result?.kind === "unknown_host" && result.url
          ? { bookmarkCandidate: { url: result.url, host: result.host || "" } } : {}),
      };
      lookupInput.value?.focus();
      return;
    }
  }
  const submitted = submittedDraft(layers.value);
  const seed = {
    ...(droppedCover.value ? { droppedCoverStage: droppedCover.value.stageId } : {}),
    ...(ownershipUserChosen.value ? { ownership: ownership.value } : {}),
    ...(collectionsToSend.value ? { collections: collectionsToSend.value } : {}),
    links: [...links.value, ...submittedSiteLinks.value],
    ...(personalBookmarks.value.length ? { personalBookmarks: personalBookmarks.value.map((item) => ({ ...item })) } : {}),
    title: title.value, version: version.value, creator: developer.value,
    engine: engine.value, f95Url: f95Url.value, coverImage: submitted.coverImage,
    tags: submitted.tags, rating: submitted.rating,
    siteTags: submitted.site_tags, clearedFields: deliberateBlanks(layers.value),
    lcUrl: normalizeLcThreadUrl(lcUrl.value), lcDismissed: dismissedLc.value,
    screenshots: selectedScreenshots.value,
    ...(threadCompleted.value !== undefined ? { threadCompleted: threadCompleted.value } : {}),
    ...(threadOnhold.value !== undefined ? { threadOnhold: threadOnhold.value } : {}),
    ...(threadAbandoned.value !== undefined ? { threadAbandoned: threadAbandoned.value } : {}),
    ...(threadStatesSeenAt.value ? { threadStatesSeenAt: threadStatesSeenAt.value } : {}),
  };
  // An empty form sends no seed: the install dialog then reads the thread link itself.
  const empty = !isDirty.value && readQueryValue(route.query.action) !== "import";
  // Keep the draft: a cancelled install opens this dialog again with the same edits.
  handoffPending = true;
  isOpen.value = false;
  await router.replace({ query: {} });
  openInstallArchive(empty ? { returnToAddGame: true } : { seed, returnToAddGame: true });
};

useEventListener(window, ADD_GAME_HANDOFF_EVENT, (event: Event) => {
  if (!handoffPending) return;
  handoffPending = false;
  if ((event as CustomEvent<AddGameHandoffDetail>).detail?.installed) {
    // The installer added the game: this draft is done.
    resetForm();
    return;
  }
  restoringDraft = true;
  isOpen.value = true;
});

const modalRef = useTemplateRef<HTMLElement>("modalRef");
// The shared input takes a title, link or code, so the dialog opens with focus there.
useModalKeyboard(modalRef, () => isOpen.value, () => void requestClose(), () => lookupInput.value);

// Only links still filled by the preview belong to the match. Typed
// replacements and links entered before browsing remain independent.
const currentMatch = computed<CatalogMatchSelection | undefined>(() => {
  const applied = appliedMatch.value;
  if (!applied) return undefined;
  const { filled, candidate } = applied;
  const selected = candidateIdentities(candidate).filter(item => {
    if (item.site === "f95") return filled.f95Url && filled.f95Url === f95Url.value;
    if (item.site === "lc") return filled.lcUrl && filled.lcUrl === lcUrl.value;
    return filled.addedPages.includes(item.url) && submittedSiteLinks.value.includes(item.url);
  }).map(item => item.key);
  return selected.length ? { key: candidate.key, selected } : undefined;
});

watch(() => currentMatch.value?.selected.join(","), () => refreshSelection());

const clearMatchFill = () => {
  // Undo the previous match's fill where the user left it unchanged.
  const previous = appliedMatch.value?.filled;
  if (previous) {
    if (previous.f95Url && f95Url.value === previous.f95Url) f95Url.value = "";
    if (previous.lcUrl && lcUrl.value === previous.lcUrl) lcUrl.value = "";
    if (previous.addedPages.length) {
      otherSitePages.value = otherSitePages.value.split(/\r?\n/)
        .filter(line => !previous.addedPages.includes(line.trim())).join("\n");
    }
  }
  if (previous?.f95Url || previous?.lcUrl) {
    void lookupPartner(lcUrl.value && !f95Url.value ? "lc" : "f95");
  }
  appliedMatch.value = null;
  partnerOffer.value = null;
  candidateValues.value = {};
  candidateVersion.value = "";
  refreshSelection();
};

const applyMatchCandidate = (
  candidate: GameMatchCandidate,
  selected?: string[],
  origin: "file" | "search" = appliedMatch.value?.candidate.key === candidate.key ? appliedMatch.value.origin : "file",
) => {
  if (candidate.conflict) return;
  selectionRevision++;
  clearMatchFill();
  const fill = computeAddGameFieldFill(
    {
      f95Url: f95Url.value,
      lcUrl: lcUrl.value,
      otherSitePages: otherSitePages.value,
      links: links.value,
    },
    candidate,
    selected,
  );
  f95Url.value = fill.f95Url;
  lcUrl.value = fill.lcUrl;
  otherSitePages.value = fill.otherSitePages;
  appliedMatch.value = {
    candidate,
    filled: {
      f95Url: fill.filledF95 ? fill.f95Url : "",
      lcUrl: fill.filledLc ? fill.lcUrl : "",
      addedPages: fill.addedPages,
    },
    origin,
  };
  for (const item of candidateIdentities(candidate)) {
    if (fill.addedPages.includes(item.url)) pageIdentities.value = { ...pageIdentities.value, [item.url]: { site: item.site, id: item.id } };
  }
  // The group's own values; a thread lookup adds more on top.
  candidateValues.value = {
    title: candidate.title,
    developer: candidate.developer ?? "",
    engine: candidate.engine ?? "",
  };
  candidateVersion.value = candidate.version ?? "";
  refreshSelection();
  matchCandidates.value = [];
  matchReasons.value = [];
  matchConflict.value = null;
  matchOwner.value = undefined;
  if (fill.filledF95) {
    void lookupPartner("f95");
  } else if (fill.filledLc) {
    void lookupPartner("lc");
  }
};

let inspectRequest = 0;
let selectionRevision = 0;
const inspectExePath = async () => {
  const path = exePath.value.trim();
  const request = ++inspectRequest;
  const revision = selectionRevision;
  // A previous query must not reopen the suggestions over a file choice. A thread
  // that a library game has stays: this file can be a part of that game.
  if (lookupOwner.value) listOpen.value = false;
  else resetLookup();
  matchCandidates.value = [];
  matchReasons.value = [];
  matchConflict.value = null;
  matchOwner.value = undefined;
  // A choice in the shared input stays; only a match of the last file goes.
  const searchChoice = appliedMatch.value?.origin === "search";
  if (!searchChoice) clearMatchFill();
  layers.value = clearLayer(layers.value, "file");
  if (!path) return;
  try {
    const guess = await api.inspectGamePath(path);
    if (request !== inspectRequest || path !== exePath.value.trim() || !isOpen.value || !guess?.success) return;
    // The file layer: replaced by the next file, below edits and selections.
    layers.value = replaceLayer(layers.value, "file", {
      title: guess.title || "",
      version: guess.version || "",
      engine: guess.engine || "",
    });
    if (revision !== selectionRevision || appliedMatch.value?.origin === "search") return;
    try {
      const matched = await api.matchGameNames([
        { name: guess.title || "", folder: folderNameFromExePath(path) },
      ]);
      if (request !== inspectRequest || revision !== selectionRevision || path !== exePath.value.trim() || !isOpen.value || !matched?.success) return;
      const result = matched.results?.[0];
      if (!result) return;
      if (result.status === "sure" && result.match) {
        const conflict = result.conflict ?? result.match.conflict;
        if (conflict) {
          matchConflict.value = conflict;
          matchOwner.value = ownerOfThread(conflict, candidateIdentities(result.match).map((item) => item.key));
        } else {
          applyMatchCandidate(result.match);
        }
      } else if (result.status === "unsure" && result.candidates.length) {
        matchCandidates.value = result.candidates;
        matchReasons.value = result.reasons ?? [];
      }
    } catch {
      // Offline catalog match is optional; ignore errors so manual entry stays clean.
    }
  } catch (e) {
    console.error("Failed to inspect game path", e);
    if (request === inspectRequest && isOpen.value) exeError.value = t("add.form.could_not_read_this_file");
  }
};

const browseExe = async () => {
  exeError.value = "";
  try {
    const p = await api.browseFile(exePath.value || "");
    if (!isOpen.value) return;
    if (p) {
      exePath.value = p;
      void inspectExePath();
    }
  } catch (e) {
    console.error("Failed to browse file", e);
    if (isOpen.value) exeError.value = t("add.form.could_not_open_the_file");
  }
};

watch(exePath, () => {
  exeError.value = "";
  if (!ownershipUserChosen.value) {
    ownership.value = exePath.value.trim() ? "owned" : "wishlist";
  }
});

// Why Save cannot add the game yet (null: it can). Save stays focusable and
// says why; pressing it (or Enter in a field) moves focus to the field to fix.
const saveBlock = computed(() => addGameSaveBlock({
  title: title.value,
  f95Error: f95Error.value,
  lcError: lcError.value,
  lookingUp: findingPartner.value,
  saving: !!props.saving || isSubmitting.value,
}));
const canSave = computed(() => !pasteRows.value && saveBlock.value === null);
// The fields Save needs now. The label says "Required" and the field has aria-required.
const required = addGameRequired();
const saveReason = computed(() => pasteRows.value ? t("add.form.finish_reviewing_the_pasted_links") : saveBlock.value?.reason ?? "");
// Values read from the chosen file. Catalog values show in the lookup line.
const detectedText = computed(() => {
  if (!exePath.value.trim()) return "";
  const file = layers.value.file;
  return [file.engine, file.version && displayVersion(file.version)].filter(Boolean).join(", ");
});
// The latest version from the selection or the extension page, labelled apart from the installed one.
const remote = computed(() => remoteVersion(activeCatalogVersion.value || (currentMatch.value ? candidateVersion.value : ""), extensionVersion.value));
const versionHint = computed(() => addGameVersionHint(
  version.value, remote.value.value, !exePath.value.trim(),
));
const launchHelp = computed(() => launchModeHelp(launchModeOptions.value));
const launchSummary = computed(() => launchOptionsSummary(
  launchMode.value,
  launchModeOptions.value.find((option) => option.value === launchMode.value)?.label ?? "",
  commandLineArgs.value,
));

// The game preview: shown once a lookup found the thread, or a cover is set.
const showPreview = computed(() => shownLookup.value?.state === "found" || !!coverImage.value.trim() || droppedCover.value !== null);
const previewCover = computed(() => ({ cover_image_path: coverImage.value.trim() }));
const previewHasCover = computed(() => !!gameCoverSrc(previewCover.value));
const previewVersion = computed(() => {
  if (version.value.trim()) return { label: t("add.form.installed"), value: displayVersion(version.value) };
  if (remote.value.value) return { label: t("add.form.latest"), value: displayVersion(remote.value.value) };
  return null;
});
const previewStates = computed(() => threadStateFacts({
  completed: threadCompleted.value,
  onhold: threadOnhold.value,
  abandoned: threadAbandoned.value,
}));
// Opening a group at the end of a scrolled form brings its fields into view.
const launchOptions = useTemplateRef<HTMLElement>("launchOptions");
const collectionsGroup = useTemplateRef<HTMLElement>("collectionsGroup");
async function openGroup(open: Ref<boolean>, group: Readonly<Ref<HTMLElement | null>>) {
  open.value = true;
  await nextTick();
  const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  group.value?.scrollIntoView?.({ block: "nearest", behavior: reduce ? "auto" : "smooth" });
}
const toggleLaunchOptions = () => {
  if (launchOpen.value) launchOpen.value = false;
  else void openGroup(launchOpen, launchOptions);
};
const toggleCollections = () => {
  if (collectionsOpen.value) collectionsOpen.value = false;
  else void openGroup(collectionsOpen, collectionsGroup);
};
const argsPlaceholder = computed(() => commandLineArgsPlaceholder(launchMode.value, platformCapabilities.value.platform));

const dismissedLc = computed(() => {
  const suggested = lcSuggested.value;
  if (!suggested || lcSuggestedFor.value !== f95Url.value.trim() || normalizeLcThreadUrl(lcUrl.value) === suggested) return "";
  return suggested.match(/[0-9]+(?=\/$)/)?.[0] || "";
});

const titleInput = useTemplateRef<HTMLInputElement>("titleInput");
const exeInput = useTemplateRef<HTMLInputElement>("exeInput");
const blockFieldInput = (field: AddGameBlockField): HTMLInputElement | null => {
  if (field === "title") return titleInput.value;
  if (field === "f95" || field === "lc") return lookupInput.value;
  return null;
};

// Save, Enter in a field and the controller Menu button: add the game, or go to the first field to fix.
const attemptSave = () => {
  if (pasteRows.value) {
    pasteRegion.value?.querySelector?.<HTMLInputElement>("input:enabled")?.focus();
    return;
  }
  const block = saveBlock.value;
  if (!block) {
    save();
    return;
  }
  if (block.field === "f95") f95Touched.value = true;
  if (block.field === "lc") lcTouched.value = true;
  blockFieldInput(block.field)?.focus();
};

// Controller: Menu saves from any field, so a controller user does not walk down to Save.
useControllerActions(modalRef, {
  menu: () => attemptSave(),
  move(direction) {
    if (!shownOptions.value.length || (direction !== "down" && direction !== "up")) return false;
    // A on a text input opens the keyboard. Move real focus to the option
    // so A activates it, while keyboard arrows keep focus in the combobox.
    const fromInput = document.activeElement === lookupInput.value;
    const step = direction === "down" ? 1 : -1;
    activeOption.value = moveActive(shownOptions.value, fromInput ? (step === 1 ? -1 : 0) : activeOption.value, step);
    const option = activeOptionId.value && document.getElementById(activeOptionId.value);
    if (!option) return false;
    option.focus();
    return true;
  },
  hints: ADD_GAME_CONTROLLER_HINTS,
});


// --- The shared input: a title, a game URL, a work code or several links ----
const lookupQuery = ref("");
// A paste of several lines shows as one line; the lookup reads the lines.
const pastedText = ref<{ shown: string; raw: string } | null>(null);
const lookupInputText = () =>
  pastedText.value && pastedText.value.shown === lookupQuery.value ? pastedText.value.raw : lookupQuery.value;
const lookupReply = ref<AddGameLookupResponse | null>(null);
const lookupReplyFor = ref("");
const lookupLooking = ref(false);
const lookupGate = createRequestGate();
let lookupTimer: ReturnType<typeof setTimeout> | undefined;
const listOpen = ref(false);
const activeOption = ref(-1);
// Why the last choice was refused, with the game to open when it is a duplicate.
const lookupMessage = ref<{ text: string; gameId?: number | undefined; owner?: ThreadOwner | undefined } | null>(null);
// Only a reply for the text in the field counts.
const currentReply = computed(() => (lookupReplyFor.value === lookupInputText().trim() ? lookupReply.value : null));
const options = computed(() => lookupOptions(currentReply.value, lookupInputText()));
const shownOptions = computed(() => (listOpen.value ? options.value : []));
const lookupStatusText = computed(() =>
  lookupMessage.value?.text || lookupStatus(currentReply.value, lookupLooking.value, lookupInputText()),
);
/** The library game that has the thread the user looked up. A file can be added to it as a part. */
const lookupOwner = computed(() => {
  const reply = currentReply.value;
  if (reply?.kind === "identity" && reply.identity && reply.existing) return ownerOfThread(reply.existing, [reply.identity.key]);
  return lookupMessage.value?.owner;
});
const activeOptionId = computed(() => {
  const option = shownOptions.value[activeOption.value];
  return option ? `add-game-option-${option.id}` : undefined;
});

watch(activeOptionId, (id) => {
  if (id) lookupInput.value?.ownerDocument?.getElementById(id)?.scrollIntoView({ block: "nearest" });
}, { flush: "post" });

function resetLookup() {
  if (lookupTimer) clearTimeout(lookupTimer);
  lookupTimer = undefined;
  lookupGate.cancel();
  lookupQuery.value = "";
  pastedText.value = null;
  lookupReply.value = null;
  lookupReplyFor.value = "";
  lookupLooking.value = false;
  listOpen.value = false;
  activeOption.value = -1;
  lookupMessage.value = null;
}

const runLookup = async () => {
  const text = lookupInputText().trim();
  const token = lookupGate.begin();
  if (!text) {
    lookupReply.value = null;
    lookupReplyFor.value = "";
    lookupLooking.value = false;
    listOpen.value = false;
    return;
  }
  lookupLooking.value = true;
  try {
    const reply = await api.lookupAddGameInput(text);
    if (!token.current || !isOpen.value) return;
    lookupReply.value = reply;
    lookupReplyFor.value = text;
    const doc = lookupInput.value?.ownerDocument;
    listOpen.value = options.value.length > 0 && (!doc || doc.activeElement === lookupInput.value);
    activeOption.value = moveActive(options.value, -1, 1);
  } catch (error) {
    console.error("Could not look up the Add game input", error);
    if (!token.current || !isOpen.value) return;
    lookupReply.value = { success: false, error: t("add.form.could_not_look_this_up") };
    lookupReplyFor.value = text;
  } finally {
    if (token.current) lookupLooking.value = false;
  }
};

const scheduleLookup = (delay: number) => {
  lookupMessage.value = null;
  if (lookupTimer) clearTimeout(lookupTimer);
  // A reply for older text must not show.
  lookupGate.cancel();
  lookupLooking.value = !!lookupInputText().trim();
  if (!lookupLooking.value) listOpen.value = false;
  lookupTimer = setTimeout(() => {
    lookupTimer = undefined;
    void runLookup();
  }, delay);
};

const onLookupInput = (event: Event) => {
  pastedText.value = null;
  lookupQuery.value = (event.target as HTMLInputElement).value;
  scheduleLookup(LOOKUP_DEBOUNCE_MS);
};

const onLookupPaste = (event: ClipboardEvent) => {
  const raw = event.clipboardData?.getData("text") ?? "";
  if (!/\r?\n/.test(raw.trim())) return;
  event.preventDefault();
  const shown = raw.trim().split(/\s*\r?\n\s*/).filter(Boolean).join(" ");
  pastedText.value = { shown, raw };
  lookupQuery.value = shown;
  scheduleLookup(0);
};

const onLookupFocusOut = (event: FocusEvent) => {
  if (!(event.currentTarget as HTMLElement).contains(event.relatedTarget as Node | null)) listOpen.value = false;
};

const closeList = () => {
  listOpen.value = false;
  activeOption.value = -1;
  lookupInput.value?.focus();
};

const onLookupKeydown = (event: KeyboardEvent) => {
  const list = options.value;
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    if (!list.length) return;
    event.preventDefault();
    if (!listOpen.value) {
      listOpen.value = true;
      activeOption.value = moveActive(list, -1, 1);
      return;
    }
    activeOption.value = moveActive(list, activeOption.value, event.key === "ArrowDown" ? 1 : -1);
    return;
  }
  if (event.key === "Enter") {
    event.preventDefault();
    const option = listOpen.value ? list[activeOption.value] : undefined;
    if (option && !option.disabled) {
      void chooseOption(option);
      return;
    }
    if (lookupInputText().trim()) {
      if (list.length) {
        listOpen.value = true;
        activeOption.value = moveActive(list, -1, 1);
      }
      return;
    }
    attemptSave();
    return;
  }
  // Esc and controller Back close the list first; the draft stays.
  if (event.key === "Escape" && listOpen.value) {
    event.preventDefault();
    event.stopPropagation();
    closeList();
    return;
  }
  if (event.key === "Tab") listOpen.value = false;
};

const onListKeydown = (event: KeyboardEvent) => {
  if (event.key !== "Escape") return;
  event.preventDefault();
  event.stopPropagation();
  closeList();
};

const threadIdOf = (site: "f95" | "lc", url: string): string =>
  site === "f95" ? f95ThreadId(url.trim()) || "" : normalizeLcThreadUrl(url).match(/\/threads\/(\d+)\//)?.[1] || "";

// Identities the draft holds that a new choice must not silently replace.
// The applied match's own fill can be replaced by another selection.
const draftIdentities = (includeMatch: boolean) => {
  const filled = includeMatch ? undefined : appliedMatch.value?.filled;
  const items: { site: string; id: string }[] = [];
  if (f95Url.value.trim() && f95Url.value !== filled?.f95Url) items.push({ site: "f95", id: threadIdOf("f95", f95Url.value) });
  if (lcUrl.value.trim() && lcUrl.value !== filled?.lcUrl) items.push({ site: "lc", id: threadIdOf("lc", lcUrl.value) });
  for (const link of links.value) items.push({ site: link.source, id: link.id });
  for (const url of submittedSiteLinks.value) {
    const identity = pageIdentities.value[url];
    if (identity && !filled?.addedPages.includes(url)) items.push(identity);
  }
  return items;
};

const siteGate = createRequestGate();
const storeKeys = computed(() => {
  const keys = draftIdentities(true)
    .filter(({ site }) => previewSites.has(site))
    .map(({ site, id }) => `${site}:${id}`);
  return [...new Set(keys)].sort();
});
watch([isOpen, () => JSON.stringify(storeKeys.value)], async ([open], _, onCleanup) => {
  const token = siteGate.begin();
  onCleanup(() => siteGate.cancel());
  if (!open) return;
  const keys = storeKeys.value;
  // Keep a match usable while the local lookup runs or if the bridge fails.
  const fromMatch = currentMatch.value?.selected.some(key => keys.includes(key));
  layers.value = replaceLayer(layers.value, "site", fromMatch ? candidateValues.value : {});
  if (!keys.length) return;
  const reply = await api.getAddGameValues(keys).catch(() => null);
  // Without catalog values for the links, the match keeps its own.
  if (token.current && reply?.success && Object.values(reply.values ?? {}).some(Boolean)) {
    layers.value = replaceLayer(layers.value, "site", reply.values ?? {});
  }
}, { immediate: true });

const selectIdentity = (identity: AddGameLookupIdentity | { key: string; site: string; id: string; url: string }, candidate: GameMatchCandidate | null) => {
  lookupMessage.value = null;
  listOpen.value = false;
  if (candidate?.conflict) {
    lookupMessage.value = {
      text: t("add.form.already_in_your_library", { title: candidate.conflict.title }),
      gameId: candidate.conflict.id,
      owner: ownerOfThread(candidate.conflict, candidateIdentities(candidate).map((item) => item.key)),
    };
    return;
  }
  if (siteTaken(identity.site, identity.id, draftIdentities(!candidate))) {
    lookupMessage.value = { text: t("add.form.this_game_already", { site: siteLabel(identity.site) }) };
    return;
  }
  if (candidate) applyMatchCandidate(candidate, [identity.key], "search");
  else addExplicitIdentity(identity);
  resetLookup();
  lookupInput.value?.focus();
};

// One identity the user gave without a catalog group: a thread or a page link.
function addExplicitIdentity(identity: { site: string; id: string; url: string }) {
  selectionRevision++;
  if (identity.site === "f95") {
    if (!f95Url.value.trim()) {
      f95Url.value = identity.url;
      f95Touched.value = true;
      void lookupPartner("f95");
    }
  } else if (identity.site === "lc") {
    if (!lcUrl.value.trim()) {
      lcUrl.value = identity.url;
      lcTouched.value = true;
      void lookupPartner("lc");
    }
  } else if (
    !submittedSiteLinks.value.includes(identity.url) &&
    !links.value.some((link) => link.source === identity.site && link.id === identity.id)
  ) {
    otherSitePages.value = [otherSitePages.value.trimEnd(), identity.url].filter(Boolean).join("\n");
    pageIdentities.value = { ...pageIdentities.value, [identity.url]: { site: identity.site, id: identity.id } };
  }
}

// The identities the user chose in the shared input (threads and pages), as `site:id`.
const enteredIdentityKeys = (): string[] => {
  const keys = [...chosenSuggestions.value];
  for (const item of selectedItems.value) {
    if (item.kind === "f95" || item.kind === "lc") keys.push(`${item.kind}:${item.id}`);
    else if (item.kind === "page" && pageIdentities.value[item.url]) {
      const identity = pageIdentities.value[item.url]!;
      keys.push(`${identity.site}:${identity.id}`);
    }
  }
  return keys;
};

// --- A paste of several links: preview, grouping and per-row results ------
const pasteRows = ref<PasteRow[] | null>(null);
const pasteMode = ref<PasteMode | "">("");
const pasteBusy = ref(false);
const pasteEdit = ref<{ index: number; text: string; error: string; checking: boolean } | null>(null);
const pasteError = ref("");
const beginPasteEdit = async (item: PasteRow) => {
  if (pasteBusy.value || item.status === "added") return;
  pasteEdit.value = { index: item.row.index, text: item.row.text, error: "", checking: false };
  await nextTick();
  pasteRegion.value?.querySelector?.<HTMLInputElement>(`#add-game-paste-link-${item.row.index}`)?.focus();
};

const checkPasteEdit = async (item: PasteRow) => {
  const edit = pasteEdit.value;
  const rows = pasteRows.value;
  if (!rows || !edit || edit.checking || pasteBusy.value || edit.index !== item.row.index) return;
  const text = edit.text.trim();
  edit.checking = true;
  const reply = await api.lookupAddGameInput(text).catch(() => null);
  if (edit !== pasteEdit.value || rows !== pasteRows.value) return;
  edit.checking = false;
  const corrected = correctedPasteRow(rows, item, text, reply);
  if (typeof corrected === "string") {
    edit.error = corrected;
    return;
  }
  if (item.row.identity?.key !== corrected.row.identity?.key) pasteRequestIds.delete(edit.index);
  rows.splice(rows.indexOf(item), 1, corrected);
  pasteEdit.value = null;
  pasteError.value = "";
};
// One request ID per row, so a retry of a row whose add went through adds nothing.
const pasteRequestIds = new Map<number, string>();
const pasteDraft = computed(() => (pasteMode.value === "one" ? draftIdentities(true) : []));
const pasteProblemMap = computed(() =>
  pasteRows.value ? pasteProblems(pasteRows.value, pasteMode.value, pasteDraft.value) : new Map<number, string>(),
);
const pasteCanConfirm = computed(() =>
  !!pasteRows.value && !pasteEdit.value && !pasteBusy.value && pasteReady(pasteRows.value, pasteMode.value, pasteDraft.value),
);
const pasteAdded = computed(() => pasteRows.value?.filter((item) => item.status === "added").length ?? 0);
const pasteFailed = computed(() => pasteRows.value?.filter((item) => item.status === "failed").length ?? 0);
const pasteDone = computed(() => !!pasteRows.value && pasteMode.value === "separate" && pasteFinished(pasteRows.value));
const pasteConfirmLabel = computed(() => {
  if (pasteMode.value === "one") return t("add.form.use_for_this_game");
  if (pasteMode.value === "separate") {
    const count = pasteRows.value ? rowsToSubmit(pasteRows.value, "separate").length : 0;
    if (pasteFailed.value && !pasteBusy.value) return tCountPlain("add.form.retry_games", count);
    return tCountPlain("add.form.add_games", count);
  }
  return t("add.form.choose_how_to_add");
});
const pasteRegion = useTemplateRef<HTMLElement>("pasteRegion");
const newRequestId = (): string =>
  typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
// The draft's own ID: a second Save of the same draft never adds a second game.
let draftRequestId = newRequestId();

async function openPastePreview(rows: AddGameLookupRow[]) {
  pasteRows.value = initialPasteRows(rows);
  pasteMode.value = "";
  pasteRequestIds.clear();
  resetLookup();
  await nextTick();
  pasteRegion.value?.querySelector?.<HTMLInputElement>("input[name='add-game-paste-mode']")?.focus();
}

const closePastePreview = async () => {
  if (pasteBusy.value) return;
  pasteRows.value = null;
  pasteEdit.value = null;
  pasteError.value = "";
  pasteMode.value = "";
  await nextTick();
  lookupInput.value?.focus();
};

const togglePasteRow = (item: PasteRow) => {
  if (pasteBusy.value || !rowSelectable(item, pasteMode.value)) return;
  item.selected = !item.selected;
};

const submitPastedRow = (item: PasteRow): Promise<AddGameResponse> => {
  const identity = item.row.identity;
  if (!identity) return Promise.resolve({ success: false, error: t("add.form.this_line") });
  const candidate = item.row.candidate && !item.row.candidate.conflict ? item.row.candidate : null;
  const requestId = pasteRequestIds.get(item.row.index) ?? newRequestId();
  pasteRequestIds.set(item.row.index, requestId);
  const thread = identity.site === "f95" || identity.site === "lc";
  return api.addGame(
    item.title.trim(), "", identity.site === "f95" ? identity.url : "",
    // A wish keeps the catalog version as its reference, as a single add does.
    candidate?.version ?? "", "", "", "", candidate?.developer ?? "", candidate?.engine ?? "",
    false, false, false, "", "", "auto", "",
    thread ? [] : [identity.url], identity.site === "lc" ? identity.url : "", "", "",
    undefined, [], undefined, undefined, "", "", "wishlist", undefined,
    candidate ? { key: candidate.key, selected: [identity.key] } : undefined,
    {
      request_id: requestId, entered_identities: [identity.key],
      ...(collectionsToSend.value ? { collections: collectionsToSend.value } : {}),
    },
  );
};

const confirmPaste = async () => {
  const rows = pasteRows.value;
  const mode = pasteMode.value;
  if (!rows || !pasteCanConfirm.value) return;
  if (mode === "one") {
    const chosen = rowsToSubmit(rows, "one");
    let bookmarks = personalBookmarks.value;
    for (const item of chosen) {
      if (item.row.kind !== "bookmark" || !item.row.bookmark) continue;
      const added = addPersonalBookmark(bookmarks, { label: "", url: item.row.bookmark.url });
      if (!added.ok) {
        pasteError.value = added.error;
        return;
      }
      bookmarks = added.bookmarks;
    }
    const identities = chosen.flatMap((item) => (item.row.kind === "identity" && item.row.identity ? [item.row.identity] : []));
    // The first catalog group gives the details and the match; the rest are explicit links.
    // Keep the user's existing match when adding more links to this game.
    const group = currentMatch.value ? null : chosen.find((item) => item.row.kind === "identity" && item.row.candidate && !item.row.candidate.conflict)?.row.candidate ?? null;
    const inGroup = new Set(group ? candidateIdentities(group).map((item) => item.key) : []);
    const groupKeys = identities.filter((identity) => inGroup.has(identity.key)).map((identity) => identity.key);
    if (group && groupKeys.length) applyMatchCandidate(group, groupKeys, "search");
    for (const identity of identities) {
      if (!inGroup.has(identity.key)) addExplicitIdentity(identity);
    }
    personalBookmarks.value = bookmarks;
    await closePastePreview();
    return;
  }
  pasteBusy.value = true;
  try {
    for (const item of rowsToSubmit(rows, "separate")) {
      item.status = "saving";
      item.error = "";
      let result: AddGameResponse | null = null;
      try {
        result = await submitPastedRow(item);
      } catch (error) {
        console.error("Could not add a pasted game", error);
      }
      // The dialog or the preview closed: stop. Rows already added stay added.
      if (!isOpen.value || pasteRows.value !== rows) return;
      if (result?.success && typeof result.id === "number") {
        item.status = "added";
        item.gameId = result.id;
      } else {
        item.status = "failed";
        item.error = result?.error || t("add.form.could_not_add_this_game");
        if (typeof result?.existing_game_id === "number") item.gameId = result.existing_game_id;
        // A retry of the row then works without the lost collection.
        if (result?.collection) dropLostCollection(result.collection);
      }
    }
  } finally {
    pasteBusy.value = false;
  }
};

async function chooseOption(option: LookupOption) {
  if (option.disabled || pasteRows.value) return;
  if (option.kind === "title") {
    title.value = option.title;
    resetLookup();
    lookupInput.value?.focus();
    return;
  }
  if (option.kind === "bookmark") {
    listOpen.value = false;
    bookmarkOffer.value = option.bookmark;
    return;
  }
  if (option.kind === "multi") {
    listOpen.value = false;
    openPastePreview(option.rows);
    return;
  }
  if (option.kind === "identity") {
    selectIdentity(option.identity, option.candidate);
    return;
  }
  const identity = candidateIdentities(option.candidate).find((item) => item.key === option.identityKey);
  if (identity) selectIdentity(identity, option.candidate);
}

// The removable items: threads, store links from the extension and chosen pages.
interface SelectedItem {
  key: string;
  kind: "f95" | "lc" | "link" | "page";
  label: string;
  id: string;
  url: string;
}
const pageHost = (url: string): string => {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
};
const selectedItems = computed<SelectedItem[]>(() => {
  const items: SelectedItem[] = [];
  if (f95Url.value.trim()) {
    items.push({ key: "f95", kind: "f95", label: siteLabel("f95"), id: threadIdOf("f95", f95Url.value) || f95Url.value.trim(), url: f95Url.value.trim() });
  }
  if (lcUrl.value.trim()) {
    items.push({ key: "lc", kind: "lc", label: siteLabel("lc"), id: threadIdOf("lc", lcUrl.value) || lcUrl.value.trim(), url: lcUrl.value.trim() });
  }
  for (const link of links.value) {
    items.push({ key: `link:${link.source}:${link.id}`, kind: "link", label: storeLabel(link.source), id: link.id, url: link.url });
  }
  for (const url of submittedSiteLinks.value) {
    const identity = pageIdentities.value[url];
    items.push({
      key: `page:${url}`,
      kind: "page",
      label: identity ? siteLabel(identity.site) : pageHost(url),
      id: identity?.id ?? url,
      url,
    });
  }
  return items;
});

const removeSelected = async (item: SelectedItem) => {
  selectionRevision++;
  lookupMessage.value = null;
  if (item.kind === "f95") {
    f95Url.value = "";
    if (partnerOffer.value?.site === "lc") partnerOffer.value = null;
    void lookupPartner(lcUrl.value.trim() ? "lc" : "f95");
  } else if (item.kind === "lc") {
    lcUrl.value = "";
    if (partnerOffer.value?.site === "f95") partnerOffer.value = null;
    void lookupPartner(f95Url.value.trim() ? "f95" : "lc");
  } else if (item.kind === "link") {
    links.value = links.value.filter((link) => `link:${link.source}:${link.id}` !== item.key);
  } else {
    otherSitePages.value = removeSiteLineMatching(otherSitePages.value, item.url);
  }
  await nextTick();
  lookupInput.value?.focus();
};

const save = () => {
  if (!canSave.value || unfinishedInput()) return;
  if (coverNeedsCheck()) {
    const draft = draftRequestId;
    void settleCover().then((usable) => {
      if (draft !== draftRequestId || !isOpen.value) return;
      if (usable) save();
      else coverInput.value?.focus();
    });
    return;
  }
  const blanks = deliberateBlanks(layers.value);
  const submitted = submittedDraft(layers.value);
  const entered = enteredIdentityKeys();
  archiveLinkError.value = null;
  submittedPages.value = otherSitePages.value;
  isSubmitting.value = true;
  emit("save", {
    ...(currentMatch.value ? { catalog_match: currentMatch.value } : {}),
    links: [...links.value, ...submittedSiteLinks.value],
    personal_bookmarks: personalBookmarks.value.map((item) => ({ ...item })),
    title: title.value.trim(),
    original_title: originalTitle.value.trim(),
    exe_path: exePath.value.trim(),
    ownership: ownership.value,
    f95_url: f95Url.value.trim(),
    lc_url: normalizeLcThreadUrl(lcUrl.value),
    lc_dismissed: dismissedLc.value,
    ...(threadCompleted.value !== undefined ? { thread_completed: threadCompleted.value } : {}),
    ...(threadOnhold.value !== undefined ? { thread_onhold: threadOnhold.value } : {}),
    ...(threadAbandoned.value !== undefined ? { thread_abandoned: threadAbandoned.value } : {}),
    ...(threadStatesSeenAt.value ? { thread_states_seen_at: threadStatesSeenAt.value } : {}),
    version: versionToSave(version.value, exePath.value, remote.value.value),
    cover_image: submitted.coverImage,
    tags: submitted.tags,
    ...(submitted.site_tags ? { site_tags: submitted.site_tags } : {}),
    rating: submitted.rating,
    developer: developer.value,
    engine: engine.value,
    launch_mode: launchMode.value,
    command_line_args: commandLineArgs.value,
    screenshots: selectedScreenshots.value,
    ...(Object.keys(blanks).length ? { cleared_fields: blanks } : {}),
    request_id: draftRequestId,
    ...(entered.length ? { entered_identities: entered } : {}),
    ...(droppedCover.value ? { dropped_cover_stage: droppedCover.value.stageId } : {}),
    ...(collectionsToSend.value ? { collections: collectionsToSend.value } : {}),
  });
};

// Desktop drops (LibraryView routes them): a game file fills an empty file
// field only, so typed input stays; an image becomes the draft's cover.
const choosingCover = ref(false);
const coverPickError = ref("");
const acceptsDrops = () => isOpen.value && !pasteRows.value && !isSubmitting.value && !props.saving && !choosingCover.value;
const useDroppedFile = (path: string) => {
  if (!acceptsDrops() || exePath.value.trim()) return false;
  exePath.value = path;
  void inspectExePath();
  return true;
};
const useDroppedCover = (cover: { stageId: string; previewUrl: string; name: string }) => {
  if (!acceptsDrops()) return false;
  coverPickError.value = "";
  const previous = droppedCover.value?.stageId;
  droppedCover.value = cover;
  if (previous && previous !== cover.stageId) void api.discardDroppedCover(previous).catch(() => undefined);
  return true;
};
const chooseDraftCover = async () => {
  if (!acceptsDrops()) return;
  const draft = draftRequestId;
  choosingCover.value = true;
  coverPickError.value = "";
  try {
    const selected = await api.chooseDraftCover();
    choosingCover.value = false;
    if (selected.cancelled) return;
    if (selected.stage_id && selected.preview_url) {
      if (draft !== draftRequestId || !useDroppedCover({ stageId: selected.stage_id, previewUrl: selected.preview_url, name: selected.name || "" })) {
        void api.discardDroppedCover(selected.stage_id).catch(() => undefined);
      }
    } else if (draft === draftRequestId) coverPickError.value = selected.error || t("add.form.could_not_load_the_cover");
  } catch {
    if (draft === draftRequestId) coverPickError.value = t("add.form.could_not_open_the_image");
  } finally {
    choosingCover.value = false;
  }
};
// The cover field also takes the path of an image: it becomes the draft's local
// cover, and the field shows the link from before again.
const coverInput = useTemplateRef<HTMLInputElement>("coverInput");
let coverBeforeEdit: string | undefined;
let coverCheck: Promise<boolean> | null = null;
const coverNeedsCheck = () => coverCheck !== null || ["path", "other"].includes(coverText(coverImage.value).kind);
const onCoverFocus = () => {
  if (!coverNeedsCheck()) coverBeforeEdit = layers.value.typed.coverImage;
};
const onCoverBlur = () => {
  // Save tries a refused path again; leaving the field does not.
  if (!coverPickError.value) void settleCover();
};
watch(coverImage, () => { coverPickError.value = ""; });
/** False when the field keeps text that is no cover; it then shows why. */
const settleCover = (): Promise<boolean> => {
  coverCheck ??= checkCover().finally(() => { coverCheck = null; });
  return coverCheck;
};
const checkCover = async (): Promise<boolean> => {
  const typed = coverImage.value;
  const cover = coverText(typed);
  if (cover.kind === "empty" || cover.kind === "link") return true;
  if (cover.kind === "other") {
    coverPickError.value = t("game.message.cover_link_not_valid");
    return false;
  }
  const draft = draftRequestId;
  choosingCover.value = true;
  const staged = await api.stageDraftCover(cover.path).catch(() => null);
  choosingCover.value = false;
  const stageId = staged?.stage_id;
  if (!stageId || !staged.preview_url) {
    if (draft === draftRequestId && coverImage.value === typed) coverPickError.value = staged?.error || t("add.form.could_not_load_the_cover");
    return false;
  }
  if (draft !== draftRequestId || coverImage.value !== typed || !useDroppedCover({ stageId, previewUrl: staged.preview_url, name: staged.name || "" })) {
    void api.discardDroppedCover(stageId).catch(() => undefined);
    return false;
  }
  const { coverImage: _path, ...rest } = layers.value.typed;
  layers.value = { ...layers.value, typed: coverBeforeEdit === undefined ? rest : { ...rest, coverImage: coverBeforeEdit } };
  return true;
};
onBeforeUnmount(removeDroppedCover);
defineExpose({ acceptsDrops, hasGameFile: () => !!exePath.value.trim(), useDroppedFile, useDroppedCover });
</script>

<template>
  <div
    v-if="isOpen"
    class="add-game-layer fixed inset-0 z-50 flex items-center justify-center p-4"
  >
    <!-- Overlay -->
    <div
      class="absolute inset-0 bg-black/85 transition-opacity"
      @click="closeFromBackdrop"
    ></div>

    <!-- Modal Content -->
    <div
      ref="modalRef"
      role="dialog"
      aria-modal="true"
      aria-labelledby="add-game-title-heading"
      tabindex="-1"
      spellcheck="false"
      class="add-game-dialog w-full max-w-lg rounded-2xl relative overflow-hidden flex flex-col"
    >
      <div
        class="px-6 py-4 flex items-center justify-between"
        style="
          border-bottom: 1px solid var(--border);
          background: var(--bg-surface);
        "
      >
        <h2 id="add-game-title-heading" class="add-game-heading ui-section-heading">
          <IconLibraryPlus class="ui-section-icon" aria-hidden="true" />
          {{ t("add.form.add_game") }}
        </h2>
        <button
          type="button"
          @click="requestClose"
          :aria-label="t('common.button.close')"
          :title="t('add.form.close_esc')"
          data-toast-ceiling
          class="add-game-close ui-icon-btn -mr-2 rounded-lg"
        >
          <IconX class="w-5 h-5" aria-hidden="true" />
        </button>
      </div>

      <div class="add-game-body overflow-y-auto flex-1" data-controller-scroll>
        <!-- Links first: a thread link fills the title, developer, tags, cover and version. -->
        <section class="add-game-section" aria-labelledby="add-game-links-heading" aria-describedby="add-game-links-hint">
          <div class="add-game-section-heading">
            <h3 id="add-game-links-heading" class="detail-group-heading">{{ t("add.form.links") }}</h3>
            <p id="add-game-links-hint" class="add-game-hint">
              {{ t("add.form.search_by_title_or_paste") }}
            </p>
          </div>

          <div class="add-game-lookup-field" @focusout="onLookupFocusOut">
            <label for="add-game-lookup" class="add-game-label settings-field-label">{{ t("add.form.title_game_link_or_code") }}</label>
            <input
              id="add-game-lookup"
              ref="lookupInput"
              :value="lookupQuery"
              :disabled="!!pasteRows"
              data-controller-primary
              type="text"
              role="combobox"
              autocomplete="off"
              aria-autocomplete="list"
              aria-controls="add-game-lookup-list"
              :aria-expanded="shownOptions.length > 0"
              :aria-activedescendant="activeOptionId"
              aria-describedby="add-game-lookup-hint add-game-search-status"
              :placeholder="t('add.form.eternum_https_rj123456')"
              class="settings-input w-full"
              @input="onLookupInput"
              @paste="onLookupPaste"
              @keydown="onLookupKeydown"
            />
            <p id="add-game-lookup-hint" class="sr-only">
              {{ t("add.form.type_a_title_to_search") }}
            </p>
            <div
              :hidden="!shownOptions.length"
              id="add-game-lookup-list"
              role="listbox"
              :aria-label="t('add.form.suggestions')"
              class="add-game-suggestions"
              data-lookup-list
              @keydown="onListKeydown"
            >
              <button
                v-for="(option, index) in shownOptions"
                :id="`add-game-option-${option.id}`"
                :key="option.id"
                type="button"
                role="option"
                tabindex="-1"
                class="add-game-suggestion"
                :class="{ 'add-game-suggestion--active': index === activeOption }"
                :aria-selected="index === activeOption"
                :aria-disabled="option.disabled ? 'true' : undefined"
                :data-lookup-option="option.kind"
                @mousedown.prevent
                @mouseenter="activeOption = index"
                @keydown.esc.stop.prevent="closeList"
                @click="chooseOption(option)"
              >
                <span class="add-game-suggestion-label">{{ option.label }}</span>
                <span v-if="option.detail" class="add-game-suggestion-detail">{{ option.detail }}</span>
              </button>
            </div>
            <!-- One live line for the shared input; it never moves focus. -->
            <p id="add-game-search-status" role="status" class="add-game-hint add-game-search-status" :class="{ 'sr-only': !lookupStatusText }">
              {{ lookupStatusText }}
              <button
                v-if="lookupMessage?.gameId"
                type="button"
                class="ui-card-btn"
                @click="emit('open-game', lookupMessage.gameId)"
              >
                {{ t("add.form.open_the_game") }}
              </button>
              <button v-if="partOwner && lookupOwner" type="button" class="ui-card-btn" data-testid="lookup-offer-part" @click="offerPart({ partOf: partOwner })">{{ t("add.form.add_the_file_below") }}</button>
            </p>
            <div v-if="fieldError('site')" id="add-game-site-error" class="add-game-error" role="alert">
              <span>{{ fieldError('site')?.message }}</span>
              <button v-if="fieldError('site')?.gameId" type="button" class="ui-card-btn" @click="emit('open-game', fieldError('site')?.gameId ?? 0)">{{ t("add.form.open_the_game") }}</button>
              <button v-if="fieldError('site')?.partOf" type="button" class="ui-card-btn" data-testid="offer-part" @click="offerPart(fieldError('site'))">{{ t("add.form.add_this_file") }}</button>
            </div>
          </div>

          <div
            v-if="pasteRows"
            ref="pasteRegion"
            class="add-game-paste"
            role="region"
            aria-labelledby="add-game-paste-heading"
            data-paste-preview
          >
            <h4 id="add-game-paste-heading" class="add-game-label settings-field-label">{{ t("add.form.pasted_links") }}</h4>
            <fieldset class="add-game-paste-mode" :disabled="pasteBusy || pasteAdded > 0">
              <legend class="add-game-hint">{{ t("add.form.add_these_links") }}</legend>
              <label>
                <input v-model="pasteMode" type="radio" name="add-game-paste-mode" value="one" data-paste-mode="one" />
                {{ t("add.form.one_game") }}
              </label>
              <label>
                <input v-model="pasteMode" type="radio" name="add-game-paste-mode" value="separate" data-paste-mode="separate" />
                {{ t("add.form.separate_games") }}
              </label>
            </fieldset>
            <ul class="add-game-paste-rows">
              <li
                v-for="item in pasteRows"
                :key="item.row.index"
                class="add-game-paste-row"
                :data-paste-row="item.row.index"
                :data-paste-status="item.status"
              >
                <label class="add-game-paste-check">
                  <input
                    type="checkbox"
                    :checked="item.selected"
                    :disabled="pasteBusy || !rowSelectable(item, pasteMode)"
                    :aria-describedby="`add-game-paste-note-${item.row.index}`"
                    @change="togglePasteRow(item)"
                  />
                  <span class="min-w-0">
                    <span class="block truncate text-sm" style="color: var(--text-primary)">
                      <template v-if="item.row.identity">{{ item.row.identity.label }} <span class="font-mono">{{ item.row.identity.id }}</span></template>
                      <template v-else-if="item.row.bookmark">{{ t("add.form.bookmark", { host: item.row.bookmark.host }) }}</template>
                      <template v-else>{{ item.row.text }}</template>
                    </span>
                    <span v-if="item.row.candidate" class="block truncate add-game-hint">{{ item.row.candidate.title }}</span>
                  </span>
                </label>
                <div v-if="pasteEdit?.index === item.row.index" class="space-y-1">
                  <input
                    :id="`add-game-paste-link-${item.row.index}`"
                    v-model="pasteEdit.text"
                    :aria-label="t('add.form.link_or_code_for_row', { value: item.row.index + 1 })"
                    :disabled="pasteEdit.checking"
                    class="settings-input w-full"
                    @keydown.enter.prevent="checkPasteEdit(item)"
                    @keydown.esc.stop.prevent="pasteEdit = null"
                  />
                  <p v-if="pasteEdit.error" role="alert" class="add-game-error">{{ pasteEdit.error }}</p>
                  <button type="button" class="ui-card-btn" :disabled="pasteEdit.checking" :data-paste-check="item.row.index" @click="checkPasteEdit(item)">
                    {{ pasteEdit.checking ? t("add.form.checking") : t("add.form.check_link") }}
                  </button>
                  <button type="button" class="ui-card-btn" @click="pasteEdit = null">{{ t("add.form.cancel_edit") }}</button>
                </div>
                <button
                  v-else-if="item.status !== 'added'"
                  type="button"
                  :disabled="pasteBusy || !!pasteEdit"
                  :data-paste-edit="item.row.index"
                  class="ui-card-btn"
                  @click="beginPasteEdit(item)"
                >{{ t("add.form.edit_link") }}</button>
                <input
                  v-if="pasteMode === 'separate' && item.row.kind === 'identity' && item.selected"
                  v-model="item.title"
                  type="text"
                  autocomplete="off"
                  class="settings-input w-full"
                  :aria-label="t('add.form.title', { text: item.row.text })"
                  :disabled="pasteBusy || item.status === 'added'"
                  :placeholder="t('add.form.game_title')"
                />
                <p
                  :id="`add-game-paste-note-${item.row.index}`"
                  class="add-game-hint"
                  :class="{ 'add-game-error': item.status === 'failed' || pasteProblemMap.has(item.row.index) }"
                >
                  {{ item.status === "failed" ? item.error : pasteProblemMap.get(item.row.index) || (item.status === "saving" ? t("add.form.adding") : rowNote(item, pasteMode)) }}
                  <button
                    v-if="item.gameId && (item.status === 'added' || item.status === 'failed' || item.row.existing || item.row.candidate?.conflict)"
                    type="button"
                    class="ui-card-btn"
                    @click="emit('open-game', item.gameId ?? 0)"
                  >
                    {{ t("add.form.open_the_game") }}
                  </button>
                </p>
              </li>
            </ul>
            <p v-if="pasteError" class="add-game-error" role="alert">{{ pasteError }}</p>
            <p class="add-game-hint" role="status">
              <template v-if="pasteAdded">{{ t("add.form.pasted_added", { paste_added: pasteAdded, paste_failed: pasteAdded + pasteFailed }) }}</template>
              <template v-if="pasteFailed"> {{ t("add.form.failed_fix_them_and_retry", { paste_failed: pasteFailed }) }}</template>
            </p>
            <div class="add-game-title-warning-actions">
              <button
                v-if="!pasteDone"
                type="button"
                class="ui-card-btn ui-card-btn--primary"
                data-paste-confirm
                :aria-disabled="pasteCanConfirm ? undefined : 'true'"
                @click="confirmPaste"
              >
                {{ pasteBusy ? t("add.form.adding") : pasteConfirmLabel }}
              </button>
              <button type="button" class="ui-card-btn" data-paste-cancel :disabled="pasteBusy" @click="closePastePreview">
                {{ pasteAdded ? t("common.button.done") : t("common.button.cancel") }}
              </button>
            </div>
          </div>

          <div v-if="selectedItems.length" class="space-y-1" data-selected-items>
            <h4 class="add-game-label settings-field-label">{{ t("add.form.selected_links") }}</h4>
            <ul class="add-game-selected">
              <li v-for="item in selectedItems" :key="item.key" class="add-game-selected-item" :data-selected-item="item.key">
                <span class="min-w-0 truncate" :title="item.url">{{ item.label }} <span class="font-mono">{{ item.id }}</span></span>
                <button
                  type="button"
                  class="ui-icon-btn add-game-selected-remove"
                  :aria-label="t('add.form.remove', { item: item.label, id: item.id })"
                  :data-remove-item="item.key"
                  @click="removeSelected(item)"
                >
                  <IconX class="w-4 h-4" aria-hidden="true" />
                </button>
              </li>
            </ul>
            <p v-if="shownF95Error" id="add-game-f95-error" class="add-game-error" role="alert">{{ shownF95Error }}</p>
            <div v-else-if="fieldError('f95')" id="add-game-f95-error" class="add-game-error" role="alert">
              <span>{{ fieldError('f95')?.message }}</span>
              <button v-if="fieldError('f95')?.gameId" type="button" class="ui-card-btn" @click="emit('open-game', fieldError('f95')?.gameId ?? 0)">{{ t("add.form.open_the_game") }}</button>
              <button v-if="fieldError('f95')?.partOf" type="button" class="ui-card-btn" data-testid="offer-part" @click="offerPart(fieldError('f95'))">{{ t("add.form.add_this_file") }}</button>
            </div>
            <p v-if="shownLcError" id="add-game-lc-error" class="add-game-error" role="alert">{{ shownLcError }}</p>
            <div v-else-if="fieldError('lc')" id="add-game-lc-error" class="add-game-error" role="alert">
              <span>{{ fieldError('lc')?.message }}</span>
              <button v-if="fieldError('lc')?.gameId" type="button" class="ui-card-btn" @click="emit('open-game', fieldError('lc')?.gameId ?? 0)">{{ t("add.form.open_the_game") }}</button>
              <button v-if="fieldError('lc')?.partOf" type="button" class="ui-card-btn" data-testid="offer-part" @click="offerPart(fieldError('lc'))">{{ t("add.form.add_this_file") }}</button>
            </div>
          </div>

          <!-- One live line for the catalog lookup of either thread link. It stays in
               the page so screen readers announce each change; empty, it takes no room. -->
          <p id="add-game-lookup-status" role="status" class="add-game-hint add-game-lookup">{{ lookupText }}</p>
          <div v-if="offeredLinks.length" class="add-game-match-candidates" data-suggested-links>
            <p class="add-game-hint">{{ t("add.form.catalog_links_these_pages") }}</p>
            <MatchIdentityPicker
              :identities="suggestedIdentities"
              :selected="chosenSuggestions"
              @toggle="toggleSuggestedLink"
            />
          </div>
          <div
            v-if="partnerOffer && !(partnerOffer.site === 'f95' ? f95Url.trim() : lcUrl.trim())"
            class="add-game-match-candidates"
            data-partner-offer
          >
            <p class="add-game-hint">
              {{ partnerOffer.site === "f95" ? t("add.form.catalog_pairs_this_thread", { url: partnerOffer.url }) : t("add.form.catalog_pairs_this_thread_with_a", { url: partnerOffer.url }) }}
            </p>
            <button type="button" class="ui-card-btn" data-partner-accept @click="acceptPartnerOffer">
              {{ t("add.form.add_this_link_too") }}
            </button>
          </div>

          <div v-if="activeBookmarkCandidate" class="add-game-bookmark-confirm" role="region" :aria-label="t('add.form.confirm_personal_bookmark')" data-bookmark-confirm>
            <p class="add-game-hint">
              <TText name="add.form.save_as_bookmark_question" :values="{ url: activeBookmarkCandidate.url }"><template #address="{ text }"><span class="font-mono" style="color: var(--text-primary)">{{ text }}</span></template></TText>
            </p>
            <p class="add-game-hint">{{ t("add.form.bookmarks_are_personal_references_only") }}</p>
            <div>
              <label for="add-game-bookmark-confirm-label" class="add-game-label settings-field-label">{{ t("add.form.label_optional") }}</label>
              <input
                id="add-game-bookmark-confirm-label"
                ref="addBookmarkConfirmLabelInput"
                v-model="pendingBookmarkLabel"
                type="text"
                autocomplete="off"
                :placeholder="t('add.form.creator_page_devlog')"
                class="settings-input w-full"
                @keydown.enter.prevent="confirmPendingBookmark"
                @keydown.esc.stop.prevent="cancelPendingBookmark"
              />
              <p v-if="pendingBookmarkError" class="add-game-error" role="alert">{{ pendingBookmarkError }}</p>
            </div>
            <div class="add-game-title-warning-actions">
              <button type="button" class="ui-card-btn ui-card-btn--primary" data-confirm-bookmark @click="confirmPendingBookmark">{{ t("add.form.save_as_bookmark") }}</button>
              <button type="button" class="ui-card-btn" data-cancel-bookmark @click="cancelPendingBookmark">{{ t("common.button.cancel") }}</button>
            </div>
          </div>

          <div class="space-y-2" data-add-personal-bookmarks>
            <h4 class="add-game-label settings-field-label">{{ t("add.form.personal_bookmarks") }}</h4>
            <p class="add-game-hint">
              {{ t("add.form.personal_web_links") }}
            </p>
            <ul v-if="personalBookmarks.length" class="space-y-2">
              <li v-for="(bm, index) in personalBookmarks" :key="bm.url" class="add-game-bookmark-item">
                <template v-if="editingBookmarkIndex === index">
                  <div class="space-y-2 w-full">
                    <input
                      ref="editBookmarkLabelInput"
                      v-model="editBookmarkLabel"
                      type="text"
                      autocomplete="off"
                      :placeholder="t('add.form.label_optional')"
                      :aria-label="t('add.form.bookmark_label')"
                      class="settings-input w-full"
                      @keydown.enter.prevent="saveEditDraftBookmark"
                      @keydown.esc.stop.prevent="cancelEditDraftBookmark"
                    />
                    <input
                      v-model="editBookmarkUrl"
                      type="url"
                      autocomplete="off"
                      :placeholder="t('add.form.https')"
                      :aria-label="t('add.form.bookmark_url')"
                      class="settings-input w-full font-mono"
                      @keydown.enter.prevent="saveEditDraftBookmark"
                      @keydown.esc.stop.prevent="cancelEditDraftBookmark"
                    />
                    <p v-if="editBookmarkError" class="add-game-error" role="alert">{{ editBookmarkError }}</p>
                    <div class="add-game-title-warning-actions">
                      <button type="button" class="ui-card-btn ui-card-btn--primary" @click="saveEditDraftBookmark">{{ t("common.button.save") }}</button>
                      <button type="button" class="ui-card-btn" @click="cancelEditDraftBookmark">{{ t("common.button.cancel") }}</button>
                    </div>
                  </div>
                </template>
                <template v-else>
                  <div class="min-w-0 flex-1">
                    <div class="truncate text-sm" style="color: var(--text-primary)">{{ bookmarkDisplayLabel(bm) }}</div>
                    <div class="truncate text-xs font-mono" style="color: var(--text-muted)" :title="bm.url">{{ bookmarkDisplayHost(bm.url) }}</div>
                  </div>
                  <div class="flex items-center gap-1.5 shrink-0">
                    <button type="button" class="ui-card-btn" :aria-label="t('add.form.open_bookmark', { bookmark_display: bookmarkDisplayLabel(bm) })" @click="openDraftBookmark(bm.url)">{{ t("common.button.open") }}</button>
                    <button type="button" class="ui-card-btn" :aria-label="t('add.form.edit_bookmark', { bookmark_display: bookmarkDisplayLabel(bm) })" :data-bookmark-edit="index" @click="startEditDraftBookmark(index)">{{ t("common.button.edit") }}</button>
                    <button type="button" class="ui-card-btn" :aria-label="t('add.form.remove_bookmark', { bookmark_display: bookmarkDisplayLabel(bm) })" @click="removeDraftBookmark(index)">{{ t("common.button.remove") }}</button>
                  </div>
                </template>
              </li>
            </ul>
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <input
                id="add-game-bookmark-url"
                ref="newBookmarkUrlInput"
                v-model="newBookmarkUrl"
                type="url"
                autocomplete="off"
                :placeholder="t('add.form.https_example_com_page')"
                :aria-label="t('add.form.personal_bookmark_url')"
                class="settings-input w-full font-mono"
                :aria-invalid="!!(newBookmarkError || fieldError('bookmarks'))"
                @keydown.enter.prevent="addDraftBookmark"
              />
              <div class="flex gap-2">
                <input
                  id="add-game-bookmark-label"
                  v-model="newBookmarkLabel"
                  type="text"
                  autocomplete="off"
                  :placeholder="t('add.form.label_optional')"
                  :aria-label="t('add.form.personal_bookmark_label')"
                  class="settings-input min-w-0 flex-1"
                  @keydown.enter.prevent="addDraftBookmark"
                />
                <button type="button" class="ui-card-btn" :disabled="!newBookmarkUrl.trim()" @click="addDraftBookmark">{{ t("common.button.add") }}</button>
              </div>
            </div>
            <p v-if="newBookmarkError || fieldError('bookmarks')" class="add-game-error" role="alert">
              {{ newBookmarkError || fieldError('bookmarks')?.message }}
            </p>
          </div>

          <div
            v-if="matchConflict"
            class="add-game-match-conflict"
            role="status"
            data-match-conflict
          >
            <span>{{ t("add.form.already_in_your_library", { title: matchConflict.title }) }}</span>
            <button
              type="button"
              class="ui-card-btn"
              @click="emit('open-game', matchConflict.id)"
            >
              {{ t("add.form.open_the_game") }}
            </button>
          </div>

          <div
            v-else-if="appliedMatch"
            class="add-game-match-candidates"
            data-match-applied
          >
            <p class="add-game-hint">
              {{ t("add.form.catalog_match_selected_links", { candidate: formatCandidateLabel(appliedMatch.candidate) }) }}
            </p>
            <MatchIdentityPicker
              :identities="candidateIdentities(appliedMatch.candidate)"
              :selected="currentMatch?.selected ?? []"
              :locked-sites="matchLockedSites"
              @toggle="applyMatchCandidate(appliedMatch.candidate, toggleSelection(appliedMatch.candidate, currentMatch?.selected ?? [], $event))"
            />
          </div>

          <div
            v-else-if="matchCandidates.length"
            class="add-game-match-candidates"
            data-match-candidates
          >
            <p class="add-game-hint">
              {{ matchReasons.length ? t("add.form.possible_matches_why", { reasons: formatMatchReasons(matchReasons) }) : t("add.form.possible_matches") }}
            </p>
            <div class="add-game-match-list">
              <button
                v-for="cand in matchCandidates"
                :key="cand.key"
                type="button"
                class="ui-card-btn add-game-match-btn"
                :disabled="!!cand.conflict"
                :title="cand.conflict ? t('add.form.already_in_your_library_hint', { title: cand.conflict.title }) : undefined"
                @click="applyMatchCandidate(cand)"
              >
                <span>{{ formatCandidateLabel(cand) }}</span>
                <span v-if="cand.conflict" class="add-game-match-reason">
                  {{ t("add.form.already_in_your_library_button", { title: cand.conflict.title }) }}
                </span>
              </button>
            </div>
          </div>
        </section>

        <section class="add-game-section" :aria-label="t('add.form.game')">
          <!-- The game the links point to: the cover confirms the lookup found the right one. -->
          <div v-if="showPreview" class="add-game-preview" role="group" :aria-label="t('add.form.game_preview')">
            <div class="add-game-preview-cover">
              <img v-if="droppedCover" :src="droppedCover.previewUrl" :alt="t('game.header.cover', { title: title.trim() || t('add.form.game') })" class="w-full h-full object-cover" />
              <CoverImage v-else-if="previewHasCover" :game="previewCover" img-class="w-full h-full object-cover" />
              <CoverPlaceholder v-else class="w-full h-full" :title="title" />
            </div>
            <div class="min-w-0">
              <p class="add-game-preview-title">{{ title.trim() || t("add.form.untitled") }}</p>
              <p v-if="developer.trim()" class="add-game-preview-developer">{{ t("add.form.by", { trim: developer.trim() }) }}</p>
              <p v-if="engine.trim() || previewVersion || rating.trim() || previewStates.length" class="add-game-preview-facts">
                <span v-if="engine.trim()">{{ engine.trim() }}</span>
                <span v-if="previewVersion">{{ previewVersion.label }} <span class="font-mono" style="color: var(--text-primary)">{{ previewVersion.value }}</span></span>
                <span v-if="rating.trim()" class="add-game-preview-rating"><IconStarFilled class="w-3 h-3" aria-hidden="true" /><span class="sr-only">{{ t("add.form.rating") }}{{ " " }}</span>{{ rating.trim() }}</span>
                <span v-for="state in previewStates" :key="state.tone" class="add-game-fact" :class="`add-game-fact--${state.tone}`">{{ state.label }}</span>
              </p>
            </div>
          </div>

          <div>
            <label for="add-game-title" class="add-game-label settings-field-label">
              {{ t("add.form.game_title") }} <span v-if="required.title" class="add-game-required" aria-hidden="true">{{ t("add.form.required") }}</span>
            </label>
            <input
              id="add-game-title"
              ref="titleInput"
              v-model="title"
              type="text"
              autocomplete="off"
              class="settings-input w-full"
              aria-required="true"
              :aria-invalid="!!fieldError('title')"
              :aria-describedby="[fieldError('title') ? 'add-game-title-error' : '', showTitleWarning ? 'add-game-title-warning' : '', saveBlock?.field === 'title' ? 'add-game-save-reason' : ''].filter(Boolean).join(' ') || undefined"
              @keydown.enter.prevent="attemptSave"
            />
            <p v-if="fieldError('title')" id="add-game-title-error" class="add-game-error" role="alert">{{ fieldError('title')?.message }}</p>
            <div
              v-if="showTitleWarning"
              id="add-game-title-warning"
              class="add-game-title-warning"
              role="status"
              data-title-warning
            >
              <span>
                {{
                  tCountPlain("add.form.games_named_are_already", titleMatches.length, { title: titleMatches[0]?.title })
                }}
              </span>
              <div class="add-game-title-warning-actions">
                <button
                  type="button"
                  class="ui-card-btn"
                  @click="emit('open-game', titleMatches[0]?.id ?? 0)"
                >
                  {{ t("add.form.open_existing") }}
                </button>
                <button
                  type="button"
                  class="ui-card-btn"
                  @click="acknowledgeTitleWarning"
                >
                  {{ t("common.button.continue") }}
                </button>
              </div>
            </div>
          </div>

          <div>
            <label for="add-game-exe" class="add-game-label settings-field-label">
              {{ t("add.form.path_to_executable") }} <span v-if="required.exe" class="add-game-required" aria-hidden="true">{{ t("add.form.required") }}</span>
            </label>
            <div class="flex gap-2">
              <input
                id="add-game-exe"
                ref="exeInput"
                v-model="exePath"
                type="text"
                autocomplete="off"
                :placeholder="t('add.form.path_to_game_exe')"
                class="settings-input flex-1 font-mono"
                :aria-required="required.exe ? 'true' : undefined"
                :aria-invalid="!!(exeError || fieldError('exe'))"
                :aria-describedby="[exeError || fieldError('exe') ? 'add-game-exe-error' : '', 'add-game-exe-hint'].filter(Boolean).join(' ')"
                @change="inspectExePath"
                @keydown.enter.prevent="attemptSave"
              />
              <button type="button" @click="browseExe" class="ui-card-btn">{{ t("common.button.browse") }}</button>
            </div>
            <PathStatus :path="exePath" kind="file" />
            <p v-if="exeError || fieldError('exe')" id="add-game-exe-error" class="add-game-error" role="alert">{{ exeError || fieldError('exe')?.message }}</p>
            <!-- The thread belongs to a library game: the file can be another season or episode of it. -->
            <div v-if="partOwner" class="add-game-match-conflict mt-2" data-testid="exe-offer-part">
              <span>{{ t("add.form.already_has_this_thread", { title: partOwner.title }) }}</span>
              <button type="button" class="ui-card-btn" @click="offerPart({ partOf: partOwner })">{{ t("add.form.add_this_file") }}</button>
            </div>
            <p id="add-game-exe-hint" class="add-game-hint mt-2">
              {{ t("add.form.launch_file") }}
              <span>{{ t("add.form.leave_empty_to_keep") }}</span>
              <template v-if="detectedText">
                {{ " " }}<TText name="add.form.detected" :values="{ found: detectedText }"><template #found="{ text }"><span style="color: var(--text-secondary)">{{ text }}</span></template></TText>
              </template>
            </p>
          </div>
          <div>
            <label for="add-game-ownership" class="add-game-label settings-field-label">
              {{ t("add.form.ownership") }}
            </label>
            <select
              id="add-game-ownership"
              :value="ownership"
              class="settings-input w-full"
              :aria-invalid="!!fieldError('ownership')"
              :aria-describedby="[fieldError('ownership') ? 'add-game-ownership-error' : '', 'add-game-ownership-hint'].filter(Boolean).join(' ')"
              @change="onOwnershipChange"
            >
              <option v-for="option in ownershipOptions" :key="option.value" :value="option.value">
                {{ option.label }}
              </option>
            </select>
            <p v-if="fieldError('ownership')" id="add-game-ownership-error" class="add-game-error" role="alert">{{ fieldError('ownership')?.message }}</p>
            <p id="add-game-ownership-hint" class="add-game-hint mt-2" data-ownership-summary>{{ ownershipSummary }}</p>
          </div>
        </section>

        <section class="add-game-section" :aria-label="t('add.form.details')">
          <div>
            <label for="add-game-developer" class="add-game-label settings-field-label">{{ t("add.form.developer") }}</label>
            <input
              id="add-game-developer"
              v-model="developer"
              type="text"
              autocomplete="off"
              class="settings-input w-full"
              :aria-describedby="f95Url.trim() && !developer.trim() && layers.typed.developer === undefined ? 'add-game-developer-hint' : undefined"
              @keydown.enter.prevent="attemptSave"
            />
            <p v-if="f95Url.trim() && !developer.trim() && layers.typed.developer === undefined" id="add-game-developer-hint" class="add-game-hint mt-2">
              {{ t("add.form.filled_from_the_f95_thread") }}
            </p>
          </div>
          <div>
            <label for="add-game-engine" class="add-game-label settings-field-label">{{ t("add.form.engine") }}</label>
            <input id="add-game-engine" v-model="engine" type="text" autocomplete="off" class="settings-input w-full" @keydown.enter.prevent="attemptSave" />
          </div>
          <div>
            <label for="add-game-version" class="add-game-label settings-field-label">{{ t("add.form.installed_version") }}</label>
            <input
              id="add-game-version"
              v-model="version"
              type="text"
              autocomplete="off"
              class="settings-input w-full font-mono"
              aria-describedby="add-game-version-hint"
              @keydown.enter.prevent="attemptSave"
            />
            <p id="add-game-version-hint" class="add-game-hint mt-2">{{ versionHint }}</p>
          </div>
          <div>
            <label for="add-game-tags" class="add-game-label settings-field-label">{{ t("add.form.tags") }}</label>
            <input id="add-game-tags" v-model="tags" type="text" autocomplete="off" class="settings-input w-full" :placeholder="t('add.form.comma_separated_tags')" @keydown.enter.prevent="attemptSave" />
          </div>
          <div>
            <label for="add-game-cover" class="add-game-label settings-field-label">{{ t("add.form.cover_image_url") }}</label>
            <input
              id="add-game-cover"
              ref="coverInput"
              v-model="coverImage"
              type="text"
              autocomplete="off"
              spellcheck="false"
              class="settings-input w-full"
              :aria-invalid="coverPickError ? 'true' : undefined"
              :aria-describedby="coverPickError ? 'add-game-cover-error' : undefined"
              @focus="onCoverFocus"
              @blur="onCoverBlur"
              @keydown.enter.prevent="attemptSave"
            />
            <button type="button" class="ui-card-btn w-full mt-2" :disabled="!acceptsDrops()" @click="chooseDraftCover">{{ t("add.form.choose_image_file") }}</button>
            <p v-if="coverPickError" id="add-game-cover-error" role="alert" class="add-game-error">{{ coverPickError }}</p>
            <div v-if="droppedCover" class="add-game-dropped-cover" data-testid="add-game-dropped-cover">
              <span class="min-w-0 truncate">{{ t("add.form.local_cover_it_is_saved", { dropped_cover: droppedCover.name }) }}</span>
              <button type="button" class="ui-card-btn" data-testid="add-game-remove-dropped-cover" @click="removeDroppedCover">{{ t("common.button.remove") }}</button>
            </div>
          </div>
        </section>

        <section class="add-game-launch" :aria-label="t('add.form.collections')" data-add-game-collections>
          <button
            type="button"
            class="add-game-disclosure"
            :aria-expanded="collectionsOpen"
            aria-controls="add-game-collections"
            @click="toggleCollections"
          >
            <IconChevronDown class="add-game-disclosure-chevron" aria-hidden="true" />
            <span class="detail-group-heading">{{ t("add.form.collections") }}</span>
            <span class="add-game-hint add-game-collections-summary">{{ collectionsStateText }}</span>
          </button>
          <div id="add-game-collections" ref="collectionsGroup" :hidden="!collectionsOpen">
            <div class="add-game-section pt-3">
              <p v-if="fieldError('collections')" class="add-game-error" role="alert">{{ fieldError('collections')?.message }}</p>
              <p v-if="collectionsState === 'loading'" class="add-game-hint" role="status">{{ t("add.form.loading_the_collections") }}</p>
              <div v-else-if="collectionsState === 'failed'" class="add-game-error" role="alert">
                <span>{{ t("add.form.could_not_load_the_collections") }}</span>
                <button type="button" class="ui-card-btn" @click="loadCollections()">{{ t("common.button.try_again") }}</button>
              </div>
              <template v-else>
                <div v-if="collectionOptions.length" class="add-game-collection-list" role="group" :aria-label="t('add.form.collections_of_this_game')">
                  <button
                    v-for="name in collectionOptions"
                    :key="name"
                    type="button"
                    class="collection-chip"
                    :class="{ 'collection-chip-active': tickedCollections.includes(name) }"
                    :aria-pressed="tickedCollections.includes(name)"
                    :disabled="pasteBusy"
                    @click="toggleCollection(name)"
                  >
                    <IconCheck v-if="tickedCollections.includes(name)" class="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                    <span class="min-w-0 truncate leading-normal">{{ name }}</span>
                  </button>
                </div>
                <p v-else class="add-game-hint">{{ t("add.form.no_collections_yet") }}</p>
                <div>
                  <label for="add-game-new-collection" class="add-game-label settings-field-label">{{ t("add.form.new_collection") }}</label>
                  <div class="flex gap-2">
                    <input
                      id="add-game-new-collection"
                      ref="newCollectionInput"
                      v-model="newCollectionName"
                      type="text"
                      autocomplete="off"
                      class="settings-input min-w-0 flex-1"
                      :aria-invalid="!!newCollectionError"
                      :aria-describedby="newCollectionError ? 'add-game-new-collection-error' : undefined"
                      @keydown.enter.prevent="addCollection"
                    />
                    <button type="button" class="ui-card-btn" :aria-label="t('add.form.add_collection')" :disabled="pasteBusy" @click="addCollection">{{ t("common.button.add") }}</button>
                  </div>
                  <p v-if="newCollectionError" id="add-game-new-collection-error" class="add-game-error" role="alert">{{ newCollectionError }}</p>
                </div>
              </template>
              <p v-if="hasSmartCollections" class="add-game-hint">{{ t("add.form.smart_collections_are_not_listed") }}</p>
            </div>
          </div>
        </section>

        <section class="add-game-launch" :aria-label="t('add.form.launch_options')">
          <button
            type="button"
            class="add-game-disclosure"
            :aria-expanded="launchOpen"
            aria-controls="add-game-launch-options"
            @click="toggleLaunchOptions"
          >
            <IconChevronDown class="add-game-disclosure-chevron" aria-hidden="true" />
            <span class="detail-group-heading">{{ t("add.form.launch_options") }}</span>
            <span class="add-game-hint">{{ launchSummary }}</span>
          </button>
          <div id="add-game-launch-options" ref="launchOptions" :hidden="!launchOpen">
            <div class="add-game-section pt-3">
              <!-- Hidden when the platform offers one mode only (Windows: Auto detect). -->
              <div v-if="launchModeOptions.length > 1">
                <label for="add-game-launch-mode" class="add-game-label settings-field-label">{{ t("add.form.launch_mode") }}</label>
                <select id="add-game-launch-mode" v-model="launchMode" class="settings-input w-full" aria-describedby="add-game-launch-help">
                  <option
                    v-for="option in launchModeOptions"
                    :key="option.value"
                    :value="option.value"
                  >
                    {{ option.label }}
                  </option>
                </select>
                <p id="add-game-launch-help" class="add-game-hint mt-2">{{ launchHelp }}</p>
              </div>
              <div>
                <label for="add-command" class="add-game-label settings-field-label">{{ launchMode === 'custom' ? t("add.form.command") : t("add.form.command_line_arguments") }}</label>
                <input
                  id="add-command"
                  v-model="commandLineArgs"
                  type="text"
                  autocomplete="off"
                  class="settings-input w-full font-mono"
                  :placeholder="argsPlaceholder"
                  :aria-describedby="launchMode === 'custom' ? 'add-command-help' : undefined"
                  @keydown.enter.prevent="attemptSave"
                />
                <p v-if="launchMode === 'custom'" id="add-command-help" class="add-game-hint mt-2">{{ t("add.form.use_command_for_the_target") }}</p>
              </div>
            </div>
          </div>
        </section>
      </div>

      <div
        data-toast-floor
        class="add-game-footer px-6 py-3"
        style="border-top: 1px solid var(--border); background: var(--bg-inset)"
      >
        <div v-if="fieldError('form')" class="add-game-error basis-full" role="alert">
          <span>{{ fieldError('form')?.message }}</span>
          <button v-if="fieldError('form')?.gameId" type="button" class="ui-card-btn" @click="emit('open-game', fieldError('form')?.gameId ?? 0)">{{ t("add.form.open_the_game") }}</button>
              <button v-if="fieldError('form')?.partOf" type="button" class="ui-card-btn" data-testid="offer-part" @click="offerPart(fieldError('form'))">{{ t("add.form.add_this_file") }}</button>
        </div>
        <!-- An archive on disk: the install dialog adds the game with these details. -->
        <button
          type="button"
          class="add-game-archive ui-card-btn"
          :disabled="!!pasteRows || saving || isSubmitting || !!lcError || !!f95Error || findingPartner"
          @click="installFromArchive"
        >
          <IconArchive class="ui-action-icon" aria-hidden="true" />
          {{ t("add.form.install_from_archive") }}
        </button>
        <!-- Why Save is blocked: beside the buttons, or on its own line above them when narrow. -->
        <p v-if="saveReason" id="add-game-save-reason" class="add-game-save-reason">{{ saveReason }}</p>
        <div class="add-game-footer-actions">
          <button type="button" class="ui-card-btn" @click="requestClose">{{ t("common.button.cancel") }}</button>
          <button
            type="button"
            class="ui-card-btn ui-card-btn--primary"
            :aria-disabled="!canSave ? 'true' : undefined"
            :aria-describedby="saveReason ? 'add-game-save-reason' : undefined"
            @click="attemptSave"
          >
            {{ (saving || isSubmitting) ? t("add.form.adding") : t("add.form.save_to_library") }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* Root zoom scales raw vh, so cap the height with --app-vh (as the other dialogs do).
   The header and footer stay visible; only the form body scrolls. */
.add-game-dialog {
  max-height: calc(var(--app-vh) * 0.9);
}
/* Controller and TV mode: keep the dialog above the fixed controller hints bar
   (2.5rem, the same room the app shell keeps for it). */
html[data-input="controller"] .add-game-layer,
html.tv-mode .add-game-layer {
  padding-bottom: calc(1rem + 2.5rem);
}
html[data-input="controller"] .add-game-dialog,
html.tv-mode .add-game-dialog {
  max-height: min(calc(var(--app-vh) * 0.9), calc(var(--app-vh) - 4.5rem));
}

.add-game-dialog {
  background: var(--bg-surface);
  border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border));
  box-shadow: var(--shadow-modal);
}
/* Dialog title: the headline size with its 20px accent icon (DESIGN.md). */
.add-game-heading {
  font-size: 1.125rem;
  font-weight: var(--dialog-title-weight);
  letter-spacing: var(--dialog-title-tracking);
  line-height: 1.75rem;
  color: var(--text-primary);
}

.add-game-close {
  color: var(--text-muted);
  transition: color var(--motion-fast) ease, background-color var(--motion-fast) ease;
}
.add-game-close:hover {
  color: var(--text-primary);
  background: var(--surface-hover);
}

/* Targets: 36px or more; 44px on a touch screen (DESIGN.md). Browse stretches to its field. */
.add-game-error .ui-card-btn,
.add-game-footer .ui-card-btn {
  min-height: 2.25rem;
}
@media (pointer: coarse) {
  .settings-input:not(textarea),
  .add-game-disclosure,
  .add-game-collection-list .collection-chip,
  .add-game-error .ui-card-btn,
  .add-game-footer .ui-card-btn {
    min-height: 2.75rem;
  }
}

/* Body rhythm: 1.5rem between sections, 1rem between the fields of a section,
   0.375rem from a label to its field, 0.5rem from a field to its hint or error. */
.add-game-body {
  display: flex;
  flex-direction: column;
  gap: 1.5rem;
  padding: 1rem 1.5rem 1.25rem;
}
/* A section title with its note on the same line (as "Launch options" shows its state). */
.add-game-section-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  column-gap: 0.5rem;
}
.add-game-section {
  display: flex;
  flex-direction: column;
  gap: 1rem;
}
/* Field labels use the shared .settings-field-label type; here only the gap to the field. */
.add-game-label {
  margin-bottom: 0.375rem;
}
/* "Required" beside the label: words, not only a mark. Screen readers get aria-required. */
.add-game-required {
  margin-left: 0.375rem;
  font-size: 0.75rem;
  font-weight: 400;
  color: var(--text-muted);
}
.add-game-hint {
  font-size: 0.75rem;
  line-height: 1rem;
  color: var(--text-muted);
}
/* The lookup line stays in the page for screen readers; empty, it takes no room. */
.add-game-lookup {
  margin-top: -0.5rem;
}
.add-game-lookup:empty {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}

/* The shared input: a positioned list under the field. */
.add-game-lookup-field {
  position: relative;
}
.add-game-search-status {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
  margin-top: 0.375rem;
}
.add-game-suggestions {
  display: flex;
  flex-direction: column;
  margin-top: 0.25rem;
  max-height: 16rem;
  overflow-y: auto;
  padding: 0.25rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-chip);
  background: var(--bg-raised);
}
.add-game-suggestion {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 0.125rem;
  width: 100%;
  padding: 0.5rem 0.625rem;
  border-radius: var(--radius-lg);
  text-align: left;
  color: var(--text-primary);
  font-size: 0.875rem;
}
.add-game-suggestion--active,
.add-game-suggestion:focus-visible {
  background: var(--bg-surface);
  outline: 2px solid var(--brand);
  outline-offset: -2px;
}
.add-game-suggestion[aria-disabled="true"] {
  color: var(--text-muted);
  cursor: default;
}
.add-game-suggestion-label {
  overflow-wrap: anywhere;
}
.add-game-suggestion-detail {
  font-size: 0.75rem;
  color: var(--text-muted);
  overflow-wrap: anywhere;
}
@media (pointer: coarse) {
  .add-game-suggestion {
    min-height: 2.75rem;
  }
}

/* Selected links: one removable item per identity. */
.add-game-selected {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}
.add-game-selected-item {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  max-width: 100%;
  padding: 0.125rem 0.25rem 0.125rem 0.625rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-chip);
  background: var(--bg-raised);
  font-size: 0.75rem;
  color: var(--text-secondary);
}
.add-game-selected-item .font-mono {
  color: var(--text-primary);
}
.add-game-selected-remove {
  width: 1.75rem;
  height: 1.75rem;
}

/* Several pasted links: grouping choice and one row per line. */
.add-game-paste {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  padding: 0.75rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-xl);
  background: var(--bg-raised);
}
.add-game-paste-mode {
  display: flex;
  flex-wrap: wrap;
  gap: 0.375rem 1rem;
  font-size: 0.875rem;
  color: var(--text-primary);
}
.add-game-paste-mode legend {
  width: 100%;
  margin-bottom: 0.25rem;
}
.add-game-paste-mode label,
.add-game-paste-check {
  display: inline-flex;
  align-items: center;
  gap: 0.5rem;
}
.add-game-paste-rows {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}
.add-game-paste-row {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  padding-top: 0.5rem;
  border-top: 1px solid var(--border);
}
.add-game-paste-row p {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}

.add-game-dropped-cover {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  margin-top: 0.375rem;
  font-size: 0.75rem;
  color: var(--text-secondary);
}

/* The game preview: the cover carries the color; the frame stays neutral. */
.add-game-preview {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  padding: 0.75rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-xl);
  background: var(--bg-raised);
}
.add-game-preview-cover {
  position: relative;
  width: 7rem;
  aspect-ratio: 16 / 9;
  flex-shrink: 0;
  overflow: hidden;
  border-radius: var(--radius-lg);
  background: var(--bg-inset);
}
.add-game-preview-title {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  overflow: hidden;
  font-size: 1rem;
  font-weight: 600;
  line-height: 1.375rem;
  color: var(--text-primary);
  overflow-wrap: anywhere;
}
.add-game-preview-developer {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 0.75rem;
  line-height: 1rem;
  color: var(--text-secondary);
}
.add-game-preview-facts {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.25rem 0.75rem;
  margin-top: 0.375rem;
  font-size: 0.75rem;
  line-height: 1rem;
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}
.add-game-preview-rating {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  color: var(--text-primary);
}
/* Thread states in the Library card's words and colors. */
.add-game-fact {
  font-weight: 600;
}
.add-game-fact--finished {
  color: var(--success-text);
}
.add-game-fact--onhold {
  color: var(--warning-text);
}
.add-game-fact--abandoned {
  color: var(--danger-text);
}

/* "Launch options": a closed group with its state beside the toggle. */
.add-game-launch {
  border-top: 1px solid var(--border);
  padding-top: 0.75rem;
}
.add-game-disclosure {
  display: flex;
  width: 100%;
  min-height: 2.25rem;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.25rem 0.5rem;
  border-radius: var(--radius-md);
  text-align: left;
}
.add-game-disclosure:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.add-game-collections-summary {
  min-width: 0;
  overflow-wrap: anywhere;
}
.add-game-collection-list {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}
.add-game-collection-list .collection-chip {
  gap: 0.375rem;
  max-width: 100%;
}
.add-game-disclosure-chevron {
  width: 1rem;
  height: 1rem;
  flex-shrink: 0;
  color: var(--text-muted);
  transform: rotate(-90deg);
  transition: transform 0.15s ease;
}
.add-game-disclosure[aria-expanded="true"] .add-game-disclosure-chevron {
  transform: none;
}
.add-game-disclosure:hover .add-game-disclosure-chevron {
  color: var(--text-primary);
}
@media (prefers-reduced-motion: reduce) {
  .add-game-disclosure-chevron {
    transition: none;
  }
}

.add-game-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem 0.75rem;
}
.add-game-footer-actions {
  display: flex;
  flex: none;
  gap: 0.75rem;
  margin-left: auto;
}
/* Why Save is blocked: its own line above the buttons, at the Save side. */
.add-game-save-reason {
  order: -1;
  flex-basis: 100%;
  text-align: right;
  font-size: 0.75rem;
  line-height: 1rem;
  color: var(--text-muted);
}

/* A field error (and a failed add in the footer), with a way to the game that already exists. */
.add-game-error {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.25rem 0.75rem;
  margin-top: 0.5rem;
  font-size: 0.75rem;
  line-height: 1rem;
  color: var(--danger-text);
}
.add-game-footer .add-game-error {
  order: -2;
  margin-top: 0;
}

.add-game-match-conflict {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.35rem 0.75rem;
  font-size: 0.75rem;
  line-height: 1.1rem;
  color: var(--warning-text, var(--text-secondary));
}

.add-game-title-warning {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem 0.75rem;
  margin-top: 0.5rem;
  padding: 0.625rem 0.75rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-chip);
  background: var(--bg-raised);
  font-size: 0.75rem;
  line-height: 1.1rem;
  color: var(--warning-text, var(--text-secondary));
}

.add-game-title-warning-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}

.add-game-bookmark-confirm {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  margin-top: 0.5rem;
  padding: 0.75rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-chip);
  background: var(--bg-raised);
}

.add-game-bookmark-item {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  padding: 0.5rem 0.625rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-chip);
  background: var(--bg-raised);
}

.add-game-title-warning .ui-card-btn {
  min-height: 2.25rem;
}
@media (pointer: coarse) {
  .add-game-title-warning .ui-card-btn {
    min-height: 2.75rem;
  }
}

.add-game-match-candidates {
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
}

.add-game-match-list {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
}

.add-game-match-btn {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.35rem;
  font-size: 0.75rem;
  text-align: left;
}

.add-game-match-reason {
  color: var(--text-muted);
}

</style>
