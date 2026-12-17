<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, nextTick, ref, useTemplateRef, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { IconArchive, IconChevronDown, IconLibraryPlus, IconStarFilled, IconX } from "@tabler/icons-vue";
import {
  api,
  CONSERVATIVE_PLATFORM_CAPABILITIES,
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
import { openInstallArchive } from "../../utils/installArchive";
import PathStatus from "../PathStatus.vue";
import CoverImage from "../CoverImage.vue";
import MatchIdentityPicker from "../MatchIdentityPicker.vue";
import CoverPlaceholder from "../CoverPlaceholder.vue";
import { gameCoverSrc } from "../../utils/gameCover";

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
  displayVersion,
  f95ThreadId,
  f95UrlError,
  findMatchingTitles,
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
  addPersonalBookmark,
  bookmarkDisplayHost,
  bookmarkDisplayLabel,
  removePersonalBookmark,
  removeSiteLineMatching,
  updatePersonalBookmark,
  validateBookmarkLabel,
  validateBookmarkUrl,
} from "../../utils/personalBookmarks";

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
  rating: string;
  developer: string;
  engine: string;
  launch_mode: LaunchMode;
  command_line_args: string;
  screenshots: string[];
}

// saving: the parent is still adding (it fetches F95 metadata, which can take minutes).
const isOpen = defineModel<boolean>({ required: true });
// error: the last failed add, shown at its field (LibraryView routes it).
const props = defineProps<{
  saving?: boolean;
  error?: AddGameError | null | undefined;
  existingGames?: readonly Pick<GameRecord, "id" | "title">[] | undefined;
}>();
const emit = defineEmits<{
  save: [payload: AddGamePayload];
  "open-game": [gameId: number];
}>();

const route = useRoute();
const router = useRouter();

const links = ref<StoreLink[]>([]);
const otherSitePages = ref("");
const archiveLinkError = ref<AddGameError | null>(null);
const submittedPages = ref("");
watch(otherSitePages, () => { archiveLinkError.value = null; });
const submittedSiteLinks = computed(() => otherSitePages.value.split(/\r?\n/).map(url => url.trim()).filter(Boolean));
const sitePagesInput = useTemplateRef<HTMLTextAreaElement>("sitePagesInput");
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
    pendingBookmarkError.value = "This bookmark address is already listed.";
    return;
  }
  personalBookmarks.value = added.bookmarks;
  otherSitePages.value = removeSiteLineMatching(otherSitePages.value, candidate.url);
  dismissedBookmarkCandidateUrl.value = candidate.url;
  pendingBookmarkLabel.value = "";
  pendingBookmarkError.value = "";
  await nextTick();
  sitePagesInput.value?.focus();
};

const cancelPendingBookmark = async () => {
  const candidate = activeBookmarkCandidate.value;
  if (candidate) dismissedBookmarkCandidateUrl.value = candidate.url;
  pendingBookmarkLabel.value = "";
  pendingBookmarkError.value = "";
  await nextTick();
  sitePagesInput.value?.focus();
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
    newBookmarkError.value = classified?.error || "Could not check this address. Try again.";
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
    newBookmarkError.value = "This bookmark address is already listed.";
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
      editBookmarkError.value = classified?.error || "Could not check this address. Try again.";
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
const title = ref("");
const originalTitle = ref("");
const exePath = ref("");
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
  if (error.field === "title" && error.value !== undefined && title.value.trim() !== error.value) return null;
  if (error.field === "exe" && error.value !== undefined && exePath.value.trim() !== error.value) return null;
  if (error.field === "ownership" && error.value !== undefined && ownership.value !== error.value) return null;
  if (error.field === "f95" && error.value !== undefined && f95Url.value.trim() !== error.value) return null;
  if (error.field === "lc" && error.value !== undefined && normalizeLcThreadUrl(lcUrl.value) !== error.value) return null;
  return error;
});
const fieldError = (field: AddGameError["field"]) => (shownError.value?.field === field ? shownError.value : null);
const activeBookmarkCandidate = computed<BookmarkCandidate | null>(() => {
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
// The applied match: its selected identities and the field values it filled,
// so a changed selection replaces only what the match filled.
const appliedMatch = ref<{
  candidate: GameMatchCandidate;
  filled: { f95Url: string; lcUrl: string; addedPages: string[] };
} | null>(null);
// Sites the user entered before the match: shown, never replaced.
const matchLockedSites = computed(() => {
  const filled = appliedMatch.value?.filled;
  const locked: string[] = links.value.map(link => link.source);
  if (f95Url.value.trim() && f95Url.value !== filled?.f95Url) locked.push("f95");
  if (lcUrl.value.trim() && lcUrl.value !== filled?.lcUrl) locked.push("lc");
  return locked;
});
const lcSuggested = ref("");
const lcSuggestedFor = ref("");
// A catalog partner thread of the entered one: offered, saved only when chosen.
const partnerOffer = ref<{ site: "f95" | "lc"; url: string } | null>(null);
// Catalog-only store links of an extension add: saved only when chosen.
const suggestedLinks = ref<StoreLink[]>([]);
const suggestedIdentities = computed(() =>
  suggestedLinks.value.map((link) => ({ key: `${link.source}:${link.id}`, site: link.source, id: link.id, url: link.url })),
);
const chosenSuggestions = computed(() =>
  suggestedIdentities.value
    .filter((item) => links.value.some((link) => `${link.source}:${link.id}` === item.key))
    .map((item) => item.key),
);
const toggleSuggestedLink = (key: string) => {
  const link = suggestedLinks.value.find((item) => `${item.source}:${item.id}` === key);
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
const lookupText = computed(() => addGameLookupText(shownLookup.value, showPreview.value));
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
// Version, tags and cover show once a lookup, an import or store links give them a value.
const showDetailFields = computed(() =>
  links.value.length > 0 || showCatalogFields.value || readQueryValue(route.query.action) === "import",
);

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
const setPrefillForm = (form: AddGamePrefillForm) => {
  title.value = form.title;
  developer.value = form.developer;
  coverImage.value = form.coverImage;
  tags.value = form.tags;
  rating.value = form.rating;
  engine.value = form.engine;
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
  if (!url) return;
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
      setPrefillForm(base);
      lookup.value = { state: "not-found", source, filled: partner };
      return;
    }
    const applied = applyCatalogEntry(base, entry, guessed.value.title);
    lastCatalogFill = catalogFill(base, applied);
    setPrefillForm(applied);
    if (applied.catalogVersion) {
      catalogVersion.value = applied.catalogVersion;
      catalogVersionSource.value = source;
      catalogVersionFor.value = url;
    }
    if (applied.coverImage || applied.tags || applied.catalogVersion || applied.links.length) {
      showCatalogFields.value = true;
    }
    lookup.value = {
      state: "found",
      filled: [...catalogFilledNames(before, applied), ...partner],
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
  links: links.value, personalBookmarks: personalBookmarks.value, otherSitePages: otherSitePages.value, title: title.value,
  originalTitle: originalTitle.value, exePath: exePath.value, f95Url: f95Url.value,
  lcUrl: lcUrl.value, version: version.value, coverImage: coverImage.value, tags: tags.value,
  rating: rating.value, developer: developer.value, engine: engine.value,
  launchMode: launchMode.value, commandLineArgs: commandLineArgs.value,
});
const cleanDraft = ref("");
const hasNewBookmark = computed(() => !!(newBookmarkUrl.value.trim() || newBookmarkLabel.value.trim()));
const isDirty = computed(() => draftKey() !== cleanDraft.value || hasNewBookmark.value || editingBookmarkIndex.value !== null);
watch([newBookmarkUrl, newBookmarkLabel], () => { newBookmarkError.value = ""; });

// A bookmark requires explicit confirmation. Never silently drop its inputs on Save.
const unfinishedBookmark = () => {
  if (editingBookmarkIndex.value !== null) {
    editBookmarkError.value ||= "Save or cancel this bookmark edit first.";
    editBookmarkLabelInput.value?.[0]?.focus();
    return true;
  }
  if (!hasNewBookmark.value) return false;
  newBookmarkError.value ||= "Add this bookmark or clear its fields first.";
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
      title.value = readQueryValue(query.title);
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
      lastCatalogFill = {};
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
    ownership.value = "wishlist";
    ownershipUserChosen.value = false;
    f95Url.value = "";
    lcUrl.value = "";
    lcSuggested.value = "";
    lcSuggestedFor.value = "";
    partnerOffer.value = null;
    suggestedLinks.value = [];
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
    lastCatalogFill = {};
    guessed.value = { title: "", version: "", engine: "" };
    inspectRequest++;
    lookup.value = null;
    lookupFor.value = null;
    f95Touched.value = false;
    lcTouched.value = false;
    exeError.value = "";
    matchCandidates.value = [];
    matchReasons.value = [];
    matchConflict.value = null;
    appliedMatch.value = null;
    acknowledgedTitleKey.value = "";
  },
);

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
  if (closePromptOpen) return;
  if (isDirty.value) {
    closePromptOpen = true;
    try {
      const discard = await confirmAction({
        title: "Discard this game?",
        message: "The details you entered are not saved.",
        confirmLabel: "Discard",
        cancelLabel: "Keep editing",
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
  if (!isDirty.value) close();
};

const installFromArchive = async () => {
  if (props.saving || isSubmitting.value || lcError.value || f95Error.value || findingPartner.value) return;
  if (unfinishedBookmark()) return;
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
        message: result?.error || "Check this site page before installing.",
        ...(result?.kind === "unknown_host" && result.url
          ? { bookmarkCandidate: { url: result.url, host: result.host || "" } } : {}),
      };
      sitePagesInput.value?.focus();
      return;
    }
  }
  const seed = {
    ...(ownershipUserChosen.value ? { ownership: ownership.value } : {}),
    links: [...links.value, ...submittedSiteLinks.value],
    ...(personalBookmarks.value.length ? { personalBookmarks: personalBookmarks.value.map((item) => ({ ...item })) } : {}),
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
  // An empty form sends no seed: the install dialog then reads the thread link itself.
  const empty = !isDirty.value && readQueryValue(route.query.action) !== "import";
  isOpen.value = false;
  await router.replace({ query: {} });
  openInstallArchive(empty ? {} : { seed });
};

const modalRef = useTemplateRef<HTMLElement>("modalRef");
// The thread link fills most fields, so the dialog opens with focus there.
useModalKeyboard(modalRef, () => isOpen.value, () => void requestClose(), () => f95Input.value);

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
  appliedMatch.value = null;
  partnerOffer.value = null;
};

const applyMatchCandidate = (
  candidate: GameMatchCandidate,
  selected?: string[],
) => {
  if (candidate.conflict) return;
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
  };
  matchCandidates.value = [];
  matchReasons.value = [];
  matchConflict.value = null;
  if (fill.filledF95) {
    void lookupPartner("f95");
  } else if (fill.filledLc) {
    void lookupPartner("lc");
  }
};

// Values filled from the exe path; replaced again when the path changes, unless edited.
const guessed = ref({ title: "", version: "", engine: "" });
let inspectRequest = 0;
const inspectExePath = async () => {
  const path = exePath.value.trim();
  const request = ++inspectRequest;
  matchCandidates.value = [];
  matchReasons.value = [];
  matchConflict.value = null;
  clearMatchFill();
  if (!path) return;
  try {
    const guess = await api.inspectGamePath(path);
    if (request !== inspectRequest || !isOpen.value || !guess?.success) return;
    if (!title.value || title.value === guessed.value.title) title.value = guess.title || "";
    if (!version.value || version.value === guessed.value.version) version.value = guess.version || "";
    if (!engine.value || engine.value === guessed.value.engine) engine.value = guess.engine || "";
    guessed.value = { title: guess.title || "", version: guess.version || "", engine: guess.engine || "" };
    try {
      const matched = await api.matchGameNames([
        { name: guess.title || "", folder: folderNameFromExePath(path) },
      ]);
      if (request !== inspectRequest || !isOpen.value || !matched?.success) return;
      const result = matched.results?.[0];
      if (!result) return;
      if (result.status === "sure" && result.match) {
        const conflict = result.conflict ?? result.match.conflict;
        if (conflict) {
          matchConflict.value = conflict;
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
    if (request === inspectRequest && isOpen.value) exeError.value = "Could not read this file. Check the path.";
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
    if (isOpen.value) exeError.value = "Could not open the file picker. Type the path instead.";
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
const canSave = computed(() => saveBlock.value === null);
// The fields Save needs now. The label says "Required" and the field has aria-required.
const required = addGameRequired();
const saveReason = computed(() => saveBlock.value?.reason ?? "");
// Values read from the chosen file. Catalog values show in the lookup line.
const detectedText = computed(() => {
  if (!exePath.value.trim()) return "";
  return [guessed.value.engine, guessed.value.version && displayVersion(guessed.value.version)].filter(Boolean).join(", ");
});
const versionHint = computed(() => addGameVersionHint(
  version.value, activeCatalogVersion.value, !exePath.value.trim(),
));
const launchHelp = computed(() => launchModeHelp(launchModeOptions.value));
const launchSummary = computed(() => launchOptionsSummary(
  launchMode.value,
  launchModeOptions.value.find((option) => option.value === launchMode.value)?.label ?? "",
  commandLineArgs.value,
));

// The game preview: shown once a lookup found the thread, or a cover is set.
const showPreview = computed(() => shownLookup.value?.state === "found" || !!coverImage.value.trim());
const previewCover = computed(() => ({ cover_image_path: coverImage.value.trim() }));
const previewHasCover = computed(() => !!gameCoverSrc(previewCover.value));
const previewVersion = computed(() => {
  if (version.value.trim()) return { label: "Installed", value: displayVersion(version.value) };
  if (activeCatalogVersion.value) return { label: "Latest", value: displayVersion(activeCatalogVersion.value) };
  return null;
});
const previewStates = computed(() => threadStateFacts({
  completed: threadCompleted.value,
  onhold: threadOnhold.value,
  abandoned: threadAbandoned.value,
}));
// Opening "Launch options" at the end of a scrolled form brings its fields into view.
const launchOptions = useTemplateRef<HTMLElement>("launchOptions");
const toggleLaunchOptions = async () => {
  launchOpen.value = !launchOpen.value;
  if (!launchOpen.value) return;
  await nextTick();
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  launchOptions.value?.scrollIntoView({ block: "nearest", behavior: reduce ? "auto" : "smooth" });
};
const argsPlaceholder = computed(() => commandLineArgsPlaceholder(launchMode.value, platformCapabilities.value.platform));

const dismissedLc = computed(() => {
  const suggested = lcSuggested.value;
  if (!suggested || lcSuggestedFor.value !== f95Url.value.trim() || normalizeLcThreadUrl(lcUrl.value) === suggested) return "";
  return suggested.match(/[0-9]+(?=\/$)/)?.[0] || "";
});

const titleInput = useTemplateRef<HTMLInputElement>("titleInput");
const exeInput = useTemplateRef<HTMLInputElement>("exeInput");
const f95Input = useTemplateRef<HTMLInputElement>("f95Input");
const lcInput = useTemplateRef<HTMLInputElement>("lcInput");
const blockFieldInput = (field: AddGameBlockField): HTMLInputElement | null => {
  if (field === "title") return titleInput.value;
  if (field === "f95") return f95Input.value;
  if (field === "lc") return lcInput.value;
  return null;
};

// Save, Enter in a field and the controller Menu button: add the game, or go to the first field to fix.
const attemptSave = () => {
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
  hints: ADD_GAME_CONTROLLER_HINTS,
});

const save = () => {
  if (!canSave.value || unfinishedBookmark()) return;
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
          Add game
        </h2>
        <button
          type="button"
          @click="requestClose"
          aria-label="Close"
          title="Close (Esc)"
          class="add-game-close ui-icon-btn -mr-2 rounded-lg"
        >
          <IconX class="w-5 h-5" aria-hidden="true" />
        </button>
      </div>

      <div class="add-game-body overflow-y-auto flex-1" data-controller-scroll>
        <!-- Links first: a thread link fills the title, developer, tags, cover and version. -->
        <section class="add-game-section" aria-labelledby="add-game-links-heading" aria-describedby="add-game-links-hint">
          <div class="add-game-section-heading">
            <h3 id="add-game-links-heading" class="detail-group-heading">Links</h3>
            <p id="add-game-links-hint" class="add-game-hint">
              Paste a thread link. wLib fills in the details and checks it for updates.
            </p>
          </div>

          <div>
            <label for="add-game-f95-url" class="add-game-label settings-field-label">F95Zone thread URL</label>
            <input
              id="add-game-f95-url"
              ref="f95Input"
              v-model="f95Url"
              data-controller-primary
              @change="f95Touched = true; lookupPartner('f95')"
              @blur="f95Touched = true"
              type="text"
              autocomplete="off"
              placeholder="https://f95zone.to/threads/..."
              class="settings-input w-full"
              :aria-invalid="!!(shownF95Error || fieldError('f95'))"
              :aria-describedby="[shownF95Error || fieldError('f95') ? 'add-game-f95-error' : '', lookupText ? 'add-game-lookup-status' : ''].filter(Boolean).join(' ') || undefined"
              @keydown.enter.prevent="attemptSave"
            />
            <p v-if="shownF95Error" id="add-game-f95-error" class="add-game-error" role="alert">{{ shownF95Error }}</p>
            <div v-else-if="fieldError('f95')" id="add-game-f95-error" class="add-game-error" role="alert">
              <span>{{ fieldError('f95')?.message }}</span>
              <button v-if="fieldError('f95')?.gameId" type="button" class="ui-card-btn" @click="emit('open-game', fieldError('f95')?.gameId ?? 0)">Open the game</button>
            </div>
          </div>

          <div v-if="showLc">
            <label for="add-game-lc-url" class="add-game-label settings-field-label">LewdCorner thread URL</label>
            <input
              id="add-game-lc-url"
              ref="lcInput"
              v-model="lcUrl"
              type="text"
              autocomplete="off"
              placeholder="https://lewdcorner.com/threads/..."
              class="settings-input w-full"
              :aria-invalid="!!(shownLcError || fieldError('lc'))"
              :aria-describedby="[shownLcError || fieldError('lc') ? 'add-game-lc-error' : '', lookupText ? 'add-game-lookup-status' : ''].filter(Boolean).join(' ') || undefined"
              @change="lcTouched = true; lookupPartner('lc')"
              @blur="lcTouched = true"
              @keydown.enter.prevent="attemptSave"
            />
            <p v-if="shownLcError" id="add-game-lc-error" class="add-game-error" role="alert">{{ shownLcError }}</p>
            <div v-else-if="fieldError('lc')" id="add-game-lc-error" class="add-game-error" role="alert">
              <span>{{ fieldError('lc')?.message }}</span>
              <button v-if="fieldError('lc')?.gameId" type="button" class="ui-card-btn" @click="emit('open-game', fieldError('lc')?.gameId ?? 0)">Open the game</button>
            </div>
          </div>

          <!-- One live line for the catalog lookup of either thread link. It stays in
               the page so screen readers announce each change; empty, it takes no room. -->
          <p id="add-game-lookup-status" role="status" class="add-game-hint add-game-lookup">{{ lookupText }}</p>
          <div v-if="suggestedLinks.length" class="add-game-match-candidates" data-suggested-links>
            <p class="add-game-hint">The catalog links these pages to this game. They are saved only if you select them.</p>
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
              The catalog pairs this thread with {{ partnerOffer.site === "f95" ? "an F95Zone" : "a LewdCorner" }} thread:
              {{ partnerOffer.url }}. It is not saved unless you add it.
            </p>
            <button type="button" class="ui-card-btn" data-partner-accept @click="acceptPartnerOffer">
              Add this link too
            </button>
          </div>

          <div>
            <label for="add-game-site-page" class="add-game-label settings-field-label">Other site pages</label>
            <textarea
              id="add-game-site-page"
              ref="sitePagesInput"
              v-model="otherSitePages"
              autocomplete="off"
              class="settings-input w-full"
              rows="2"
              placeholder="One URL per line"
              :aria-invalid="!!fieldError('site')"
              :aria-describedby="fieldError('site') ? 'add-game-site-error' : undefined"
            />
            <div v-if="activeBookmarkCandidate" class="add-game-bookmark-confirm" role="region" aria-label="Confirm personal bookmark" data-bookmark-confirm>
              <p class="add-game-hint">
                wLib does not know this site. Save <span class="font-mono" style="color: var(--text-primary)">{{ activeBookmarkCandidate.url }}</span> as a personal bookmark?
              </p>
              <p class="add-game-hint">Bookmarks are personal references only and travel with your library, including query strings.</p>
              <div>
                <label for="add-game-bookmark-confirm-label" class="add-game-label settings-field-label">Label (optional)</label>
                <input
                  id="add-game-bookmark-confirm-label"
                  ref="addBookmarkConfirmLabelInput"
                  v-model="pendingBookmarkLabel"
                  type="text"
                  autocomplete="off"
                  placeholder="Creator page, devlog…"
                  class="settings-input w-full"
                  @keydown.enter.prevent="confirmPendingBookmark"
                  @keydown.esc.stop.prevent="cancelPendingBookmark"
                />
                <p v-if="pendingBookmarkError" class="add-game-error" role="alert">{{ pendingBookmarkError }}</p>
              </div>
              <div class="add-game-title-warning-actions">
                <button type="button" class="ui-card-btn ui-card-btn--primary" data-confirm-bookmark @click="confirmPendingBookmark">Save as bookmark</button>
                <button type="button" class="ui-card-btn" data-cancel-bookmark @click="cancelPendingBookmark">Cancel</button>
              </div>
            </div>
            <div v-else-if="fieldError('site')" id="add-game-site-error" class="add-game-error" role="alert">
              <span>{{ fieldError('site')?.message }}</span>
              <button v-if="fieldError('site')?.gameId" type="button" class="ui-card-btn" @click="emit('open-game', fieldError('site')?.gameId ?? 0)">Open the game</button>
            </div>
          </div>

          <div class="space-y-2" data-add-personal-bookmarks>
            <h4 class="add-game-label settings-field-label">Personal bookmarks</h4>
            <p class="add-game-hint">
              Personal web links for your own reference. They never match games, check updates or fetch pages. Bookmarks travel with your library, including query strings.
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
                      placeholder="Label (optional)"
                      aria-label="Bookmark label"
                      class="settings-input w-full"
                      @keydown.enter.prevent="saveEditDraftBookmark"
                      @keydown.esc.stop.prevent="cancelEditDraftBookmark"
                    />
                    <input
                      v-model="editBookmarkUrl"
                      type="url"
                      autocomplete="off"
                      placeholder="https://…"
                      aria-label="Bookmark URL"
                      class="settings-input w-full font-mono"
                      @keydown.enter.prevent="saveEditDraftBookmark"
                      @keydown.esc.stop.prevent="cancelEditDraftBookmark"
                    />
                    <p v-if="editBookmarkError" class="add-game-error" role="alert">{{ editBookmarkError }}</p>
                    <div class="add-game-title-warning-actions">
                      <button type="button" class="ui-card-btn ui-card-btn--primary" @click="saveEditDraftBookmark">Save</button>
                      <button type="button" class="ui-card-btn" @click="cancelEditDraftBookmark">Cancel</button>
                    </div>
                  </div>
                </template>
                <template v-else>
                  <div class="min-w-0 flex-1">
                    <div class="truncate text-sm" style="color: var(--text-primary)">{{ bookmarkDisplayLabel(bm) }}</div>
                    <div class="truncate text-xs font-mono" style="color: var(--text-muted)" :title="bm.url">{{ bookmarkDisplayHost(bm.url) }}</div>
                  </div>
                  <div class="flex items-center gap-1.5 shrink-0">
                    <button type="button" class="ui-card-btn" :aria-label="`Open bookmark ${bookmarkDisplayLabel(bm)}`" @click="openDraftBookmark(bm.url)">Open</button>
                    <button type="button" class="ui-card-btn" :aria-label="`Edit bookmark ${bookmarkDisplayLabel(bm)}`" :data-bookmark-edit="index" @click="startEditDraftBookmark(index)">Edit</button>
                    <button type="button" class="ui-card-btn" :aria-label="`Remove bookmark ${bookmarkDisplayLabel(bm)}`" @click="removeDraftBookmark(index)">Remove</button>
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
                placeholder="https://example.com/page"
                aria-label="Personal bookmark URL"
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
                  placeholder="Label (optional)"
                  aria-label="Personal bookmark label"
                  class="settings-input min-w-0 flex-1"
                  @keydown.enter.prevent="addDraftBookmark"
                />
                <button type="button" class="ui-card-btn" :disabled="!newBookmarkUrl.trim()" @click="addDraftBookmark">Add</button>
              </div>
            </div>
            <p v-if="newBookmarkError || fieldError('bookmarks')" class="add-game-error" role="alert">
              {{ newBookmarkError || fieldError('bookmarks')?.message }}
            </p>
          </div>

          <div v-if="links.length">
            <h4 class="add-game-label settings-field-label">Store links</h4>
            <ul class="add-game-store-links">
              <li v-for="link in links" :key="`${link.source}:${link.id}`" class="add-game-store-link">
                {{ storeLabel(link.source) }} <span class="font-mono">{{ link.id }}</span>
              </li>
            </ul>
          </div>

          <div
            v-if="matchConflict"
            class="add-game-match-conflict"
            role="status"
            data-match-conflict
          >
            <span>Already in your library as {{ matchConflict.title }}.</span>
            <button
              type="button"
              class="ui-card-btn"
              @click="emit('open-game', matchConflict.id)"
            >
              Open the game
            </button>
          </div>

          <div
            v-else-if="appliedMatch"
            class="add-game-match-candidates"
            data-match-applied
          >
            <p class="add-game-hint">
              Catalog match: {{ formatCandidateLabel(appliedMatch.candidate) }}. Selected links are saved; partners are not.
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
              Possible catalog matches<template v-if="matchReasons.length"> ({{ formatMatchReasons(matchReasons) }})</template>:
            </p>
            <div class="add-game-match-list">
              <button
                v-for="cand in matchCandidates"
                :key="cand.key"
                type="button"
                class="ui-card-btn add-game-match-btn"
                :disabled="!!cand.conflict"
                :title="cand.conflict ? `Already in your library as ${cand.conflict.title}` : undefined"
                @click="applyMatchCandidate(cand)"
              >
                <span>{{ formatCandidateLabel(cand) }}</span>
                <span v-if="cand.conflict" class="add-game-match-reason">
                  Already in your library as {{ cand.conflict.title }}
                </span>
              </button>
            </div>
          </div>
        </section>

        <section class="add-game-section" aria-label="Game">
          <!-- The game the links point to: the cover confirms the lookup found the right one. -->
          <div v-if="showPreview" class="add-game-preview" role="group" aria-label="Game preview">
            <div class="add-game-preview-cover">
              <CoverImage v-if="previewHasCover" :game="previewCover" img-class="w-full h-full object-cover" />
              <CoverPlaceholder v-else class="w-full h-full" :title="title" />
            </div>
            <div class="min-w-0">
              <p class="add-game-preview-title">{{ title.trim() || "Untitled" }}</p>
              <p v-if="developer.trim()" class="add-game-preview-developer">by {{ developer.trim() }}</p>
              <p v-if="engine.trim() || previewVersion || rating.trim() || previewStates.length" class="add-game-preview-facts">
                <span v-if="engine.trim()">{{ engine.trim() }}</span>
                <span v-if="previewVersion">{{ previewVersion.label }} <span class="font-mono" style="color: var(--text-primary)">{{ previewVersion.value }}</span></span>
                <span v-if="rating.trim()" class="add-game-preview-rating"><IconStarFilled class="w-3 h-3" aria-hidden="true" /><span class="sr-only">Rating </span>{{ rating.trim() }}</span>
                <span v-for="state in previewStates" :key="state.tone" class="add-game-fact" :class="`add-game-fact--${state.tone}`">{{ state.label }}</span>
              </p>
            </div>
          </div>

          <div>
            <label for="add-game-title" class="add-game-label settings-field-label">
              Game title <span v-if="required.title" class="add-game-required" aria-hidden="true">Required</span>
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
                  titleMatches.length === 1
                    ? `A game named “${titleMatches[0]?.title}” is already in your library. Continuing saves a separate entry.`
                    : `${titleMatches.length} games named “${titleMatches[0]?.title}” are already in your library. Continuing saves a separate entry.`
                }}
              </span>
              <div class="add-game-title-warning-actions">
                <button
                  type="button"
                  class="ui-card-btn"
                  @click="emit('open-game', titleMatches[0]?.id ?? 0)"
                >
                  Open existing
                </button>
                <button
                  type="button"
                  class="ui-card-btn"
                  @click="acknowledgeTitleWarning"
                >
                  Continue
                </button>
              </div>
            </div>
          </div>

          <div>
            <label for="add-game-exe" class="add-game-label settings-field-label">
              Path to executable <span v-if="required.exe" class="add-game-required" aria-hidden="true">Required</span>
            </label>
            <div class="flex gap-2">
              <input
                id="add-game-exe"
                ref="exeInput"
                v-model="exePath"
                type="text"
                autocomplete="off"
                placeholder="/path/to/game.exe"
                class="settings-input flex-1 font-mono"
                :aria-required="required.exe ? 'true' : undefined"
                :aria-invalid="!!(exeError || fieldError('exe'))"
                :aria-describedby="[exeError || fieldError('exe') ? 'add-game-exe-error' : '', 'add-game-exe-hint'].filter(Boolean).join(' ')"
                @change="inspectExePath"
                @keydown.enter.prevent="attemptSave"
              />
              <button type="button" @click="browseExe" class="ui-card-btn">Browse</button>
            </div>
            <PathStatus :path="exePath" kind="file" />
            <p v-if="exeError || fieldError('exe')" id="add-game-exe-error" class="add-game-error" role="alert">{{ exeError || fieldError('exe')?.message }}</p>
            <p id="add-game-exe-hint" class="add-game-hint mt-2">
              The .exe or .sh file that launches the game.
              <span>Leave empty to keep it not installed.</span>
              <template v-if="detectedText">
                Detected in the file:
                <span style="color: var(--text-secondary)">{{ detectedText }}</span>
              </template>
            </p>
          </div>
          <div>
            <label for="add-game-ownership" class="add-game-label settings-field-label">
              Ownership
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

        <section class="add-game-section" aria-label="Details">
          <div>
            <label for="add-game-developer" class="add-game-label settings-field-label">Developer</label>
            <input
              id="add-game-developer"
              v-model="developer"
              type="text"
              autocomplete="off"
              class="settings-input w-full"
              :aria-describedby="f95Url.trim() && !developer.trim() ? 'add-game-developer-hint' : undefined"
              @keydown.enter.prevent="attemptSave"
            />
            <p v-if="f95Url.trim() && !developer.trim()" id="add-game-developer-hint" class="add-game-hint mt-2">
              Filled from the F95 thread when left empty.
            </p>
          </div>
          <template v-if="showDetailFields">
            <div>
              <label for="add-game-version" class="add-game-label settings-field-label">Installed version</label>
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
              <label for="add-game-tags" class="add-game-label settings-field-label">Tags</label>
              <input id="add-game-tags" v-model="tags" type="text" autocomplete="off" class="settings-input w-full" placeholder="Comma-separated tags" @keydown.enter.prevent="attemptSave" />
            </div>
            <div>
              <label for="add-game-cover" class="add-game-label settings-field-label">Cover image URL</label>
              <input id="add-game-cover" v-model="coverImage" type="url" autocomplete="off" class="settings-input w-full" @keydown.enter.prevent="attemptSave" />
            </div>
          </template>
        </section>

        <section class="add-game-launch" aria-label="Launch options">
          <button
            type="button"
            class="add-game-disclosure"
            :aria-expanded="launchOpen"
            aria-controls="add-game-launch-options"
            @click="toggleLaunchOptions"
          >
            <IconChevronDown class="add-game-disclosure-chevron" aria-hidden="true" />
            <span class="detail-group-heading">Launch options</span>
            <span class="add-game-hint">{{ launchSummary }}</span>
          </button>
          <div id="add-game-launch-options" ref="launchOptions" :hidden="!launchOpen">
            <div class="add-game-section pt-3">
              <!-- Hidden when the platform offers one mode only (Windows: Auto detect). -->
              <div v-if="launchModeOptions.length > 1">
                <label for="add-game-launch-mode" class="add-game-label settings-field-label">Launch mode</label>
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
                <label for="add-command" class="add-game-label settings-field-label">{{ launchMode === 'custom' ? 'Command' : 'Command-line arguments' }}</label>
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
                <p v-if="launchMode === 'custom'" id="add-command-help" class="add-game-hint mt-2">Use %command% for the target path, or run a command as written in the game folder.</p>
              </div>
            </div>
          </div>
        </section>
      </div>

      <div
        class="add-game-footer px-6 py-3"
        style="border-top: 1px solid var(--border); background: var(--bg-inset)"
      >
        <div v-if="fieldError('form')" class="add-game-error basis-full" role="alert">
          <span>{{ fieldError('form')?.message }}</span>
          <button v-if="fieldError('form')?.gameId" type="button" class="ui-card-btn" @click="emit('open-game', fieldError('form')?.gameId ?? 0)">Open the game</button>
        </div>
        <!-- An archive on disk: the install dialog adds the game with these details. -->
        <button
          type="button"
          class="add-game-archive ui-card-btn"
          :disabled="saving || isSubmitting || !!lcError || !!f95Error || findingPartner"
          @click="installFromArchive"
        >
          <IconArchive class="ui-action-icon" aria-hidden="true" />
          Install from archive
        </button>
        <!-- Why Save is blocked: beside the buttons, or on its own line above them when narrow. -->
        <p v-if="saveReason" id="add-game-save-reason" class="add-game-save-reason">{{ saveReason }}</p>
        <div class="add-game-footer-actions">
          <button type="button" class="ui-card-btn" @click="requestClose">Cancel</button>
          <button
            type="button"
            class="ui-card-btn ui-card-btn--primary"
            :aria-disabled="saveBlock ? 'true' : undefined"
            :aria-describedby="saveReason ? 'add-game-save-reason' : undefined"
            @click="attemptSave"
          >
            {{ (saving || isSubmitting) ? "Adding…" : "Save to library" }}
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
  border: 1px solid var(--border);
  box-shadow: var(--shadow-modal);
}
/* Dialog title: the headline size with its 20px accent icon (DESIGN.md). */
.add-game-heading {
  font-size: 1.125rem;
  font-weight: 700;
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

.add-game-store-links {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}
.add-game-store-link {
  display: inline-flex;
  align-items: baseline;
  gap: 0.375rem;
  max-width: 100%;
  padding: 0.25rem 0.625rem;
  border: 1px solid var(--border);
  border-radius: 0.625rem;
  background: var(--bg-raised);
  font-size: 0.75rem;
  color: var(--text-secondary);
  overflow-wrap: anywhere;
}
.add-game-store-link .font-mono {
  color: var(--text-primary);
}

/* The game preview: the cover carries the color; the frame stays neutral. */
.add-game-preview {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  padding: 0.75rem;
  border: 1px solid var(--border);
  border-radius: 0.75rem;
  background: var(--bg-raised);
}
.add-game-preview-cover {
  position: relative;
  width: 7rem;
  aspect-ratio: 16 / 9;
  flex-shrink: 0;
  overflow: hidden;
  border-radius: 0.5rem;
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
  border-radius: 0.375rem;
  text-align: left;
}
.add-game-disclosure:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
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
  border-radius: 0.625rem;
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
  border-radius: 0.625rem;
  background: var(--bg-raised);
}

.add-game-bookmark-item {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  padding: 0.5rem 0.625rem;
  border: 1px solid var(--border);
  border-radius: 0.625rem;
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
