// SPDX-License-Identifier: GPL-3.0-or-later
// The files of the page have no text in their code: it is in locales/en.json
// (docs/localization.md, "Move the text of a file"). Names of texts are checked by
// `npm run typecheck`; Python and unused texts by tests/test_moved_text.py.
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";
import { textsIn } from "./pageText.ts";

const root = new URL("../", import.meta.url);
/** Files whose text is English on purpose. */
const OWN_TEXT: Record<string, string> = {
  "utils/pageResume.ts": "why the page stays loaded, for the log",
  "utils/releaseNotes.ts": "the headings of the release notes, which stay English",
};
// Files that still have text of their own. Take a file out when its text moves.
const WAITING: Record<string, string[]> = {
  "2. Shared texts and the app frame": [
    "composables/useStatsEnabled.ts", "utils/tagColors.ts",
    "App.vue", "components/ConfirmDialog.vue", "components/ContextMenu.vue", "components/ControllerHints.vue", "components/FieldLockMark.vue",
    "components/FieldSaveFeedback.vue", "components/PathStatus.vue", "components/SaveErrorLine.vue", "components/SidebarBrand.vue",
    "components/TagColorPicker.vue", "composables/useNativeDrop.ts", "services/api.ts", "startApp.ts", "utils/closeRequest.ts",
    "utils/controllerActions.ts", "utils/copyLink.ts", "utils/engines.ts", "utils/fieldOrder.ts", "utils/gameFiles.ts", "utils/gameSources.ts",
    "utils/gameUpdateStatus.ts", "utils/launchMode.ts", "utils/lewdcorner.ts", "utils/libraryGames.ts", "utils/libraryViewState.ts",
    "utils/metadataLocks.ts", "utils/nativeDrop.ts", "utils/ownership.ts", "utils/pendingRemovals.ts", "utils/playStatus.ts", "utils/saveError.ts",
    "utils/sourceSites.ts", "utils/storeLinks.ts", "utils/styleNotice.ts", "utils/toast.ts",
  ],
  "3. Library": [
    "components/BulkActionBar.vue", "components/BulkWineDialog.vue", "components/FilterPill.vue", "components/library/GameCard.vue",
    "components/library/GameRow.vue", "components/library/GameSeriesFields.vue", "components/library/GameSeriesList.vue",
    "components/library/LibraryViewMenu.vue", "components/library/MoveQueuePanel.vue", "components/library/RandomPickDialog.vue",
    "utils/bulkActions.ts", "utils/filterLinks.ts", "utils/filterPillController.ts", "utils/libraryFilterGroups.ts", "utils/libraryFilters.ts",
    "utils/libraryFirstRun.ts", "utils/libraryLaunchGuard.ts", "utils/librarySelectionSummary.ts", "utils/libraryStickyContext.ts",
    "utils/libraryUpdateAction.ts", "utils/series.ts", "views/LibraryView.vue",
  ],
  "4. Game window": [
    "utils/threadDetails.ts",
    "components/AddedFilesSection.vue", "components/GameCoverPicker.vue", "components/GameDownloadSources.vue", "components/GameFieldSources.vue",
    "components/GameGallerySources.vue", "components/GameMetadataLocks.vue", "components/GameRunnerOptions.vue", "components/GameScreenshots.vue",
    "components/GameTagSources.vue", "components/GameTrackingSources.vue", "components/MoveGameDialog.vue", "components/ScreenshotLightbox.vue",
    "components/UninstallDialog.vue", "components/library/GameLaunchCommands.vue", "components/modals/GameDetailModal.vue",
    "composables/useOwnScreenshots.ts", "composables/useVersionDefault.ts", "utils/addedFiles.ts", "utils/detailActions.ts", "utils/detailFacts.ts",
    "utils/easyrpg.ts", "utils/galleryChoice.ts", "utils/gameDetailPending.ts", "utils/gamescope.ts", "utils/launchCommands.ts",
    "utils/launchIntegrations.ts", "utils/manualDetails.ts", "utils/ownScreenshots.ts", "utils/pendingUninstalls.ts", "utils/performanceTools.ts",
    "utils/personalBookmarks.ts", "utils/playJournal.ts", "utils/removedTags.ts", "utils/runnerOptions.ts", "utils/sandbox.ts",
    "utils/sourceListings.ts", "utils/tagPolicy.ts", "utils/updateTrial.ts", "utils/webPlayer.ts",
  ],
  "5. Game tools: mods, saves, recipes, RPG Maker, Unity": [
    "components/GameCompanionTools.vue", "components/GameModRow.vue", "components/GameModsTab.vue", "components/GameRecipes.vue",
    "components/GameSavesSection.vue", "components/GameToolsTab.vue", "components/ModPreviewDialog.vue", "components/NwjsVersionsDialog.vue",
    "components/RecipeApplyDialog.vue", "components/RecipeMakeDialog.vue", "components/RgssRawNode.vue", "components/RpgmPluginAddDialog.vue",
    "components/RpgmPluginsCard.vue", "components/RpgmRawNode.vue", "components/WebMediaDialog.vue", "components/modals/RpgmSaveEditor.vue",
    "composables/useWebMediaConversion.ts", "utils/gameMods.ts", "utils/gameSaves.ts", "utils/gameTools.ts", "utils/recipes.ts",
    "utils/rpgmPlugins.ts", "utils/rpgmSaveEditor.ts", "utils/unityDecensor.ts", "utils/unityTools.ts", "utils/webMedia.ts",
  ],
  "6. Settings": [
    "components/settings/LanguageSettings.vue",
    "components/CatalogSettings.vue", "components/CompanionToolsSettings.vue", "components/FileHostAccounts.vue",
    "components/LaunchCommandVariables.vue", "components/LocaleEmulatorSettings.vue", "components/SandboxSettings.vue",
    "components/SourceOrderEditor.vue", "components/SteamSettings.vue", "components/TorrentSettings.vue", "components/UmuSettings.vue",
    "components/settings/AutoSaveBackupSettings.vue", "components/settings/DataFolderSetting.vue", "components/settings/DownloadSourceSettings.vue",
    "components/settings/EasyRpgSettings.vue", "components/settings/FieldOrderSettings.vue", "components/settings/LaunchCommandSettings.vue",
    "components/settings/RunnerScriptsSetting.vue", "components/settings/RunnerSetting.vue", "components/settings/RunningGamesReadiness.vue",
    "components/settings/SaveBackupFolderSetting.vue", "components/settings/SettingRow.vue", "components/settings/SettingsHelpLink.vue",
    "components/settings/SiteHealthLine.vue", "components/settings/ToolInstallHint.vue", "components/settings/TrackingSettings.vue",
    "composables/useGamescopeSettings.ts", "utils/catalog.ts", "utils/controllerButtons.ts", "utils/dataFolder.ts", "utils/displayServer.ts",
    "utils/extensionSiteSettings.ts", "utils/folderPattern.ts", "utils/linkBrowser.ts", "utils/localeEmulator.ts", "utils/loginEntry.ts",
    "utils/networkPolicy.ts", "utils/renderingMode.ts", "utils/rpgmakerRunner.ts", "utils/runtimeInstall.ts", "utils/saveBackupFolder.ts",
    "utils/settingsPointers.ts", "utils/settingsReadiness.ts", "utils/settingsScope.ts", "utils/settingsSummary.ts", "utils/sourceHealth.ts",
    "utils/steam.ts", "utils/stylePreference.ts", "utils/textSizePreference.ts", "utils/themePreference.ts", "utils/torrentSettings.ts",
    "views/SettingsView.vue",
  ],
  "7. Add, import, install": [
    "components/DlsitePurchasesPanel.vue", "components/ExternalImportPanel.vue", "components/FindLinksReviewDialog.vue",
    "components/MatchIdentityPicker.vue", "components/modals/AddGameModal.vue", "components/modals/AddGamePartDialog.vue",
    "components/modals/ImportFolderModal.vue", "components/modals/InstallArchiveModal.vue", "components/modals/OwnershipReviewDialog.vue",
    "utils/addGameForm.ts", "utils/addGameLookup.ts", "utils/addGamePaste.ts", "utils/dlsitePurchases.ts", "utils/f95AccountImport.ts",
    "utils/gameMatch.ts", "utils/importCopy.ts", "utils/importPattern.ts", "utils/installArchive.ts", "utils/matchReview.ts",
    "utils/ownershipReview.ts",
  ],
  "8. Updates and downloads": [
    "components/ChangelogDialog.vue", "components/UpdateSettingsDialog.vue", "components/downloads/DownloadQuickSettings.vue",
    "components/downloads/DownloadRow.vue", "components/downloads/DownloadSpeedSummary.vue", "components/downloads/UpdateBuildGroup.vue",
    "components/modals/UpdateDownloadModal.vue", "composables/useAppUpdate.ts", "composables/useUpdateDownloads.ts", "utils/additionalFiles.ts",
    "utils/appUpdateView.ts", "utils/downloadPolicy.ts", "utils/downloadQueue.ts", "utils/gameChangelog.ts", "utils/listingObservations.ts",
    "utils/torrentDownloads.ts", "utils/updateCheck.ts", "utils/updateDownloads.ts", "views/DownloadsView.vue", "views/UpdatesView.vue",
  ],
  "9. Discover": [
    "components/discover/DiscoverCard.vue", "components/discover/HiddenListDialog.vue", "components/discover/SavedSearchRow.vue",
    "components/discover/SearchNameField.vue", "components/discover/TasteDialog.vue", "components/modals/DiscoverGameModal.vue",
    "composables/useDiscoverHidden.ts", "composables/useDiscoverSearches.ts", "composables/useDiscoverSeen.ts", "composables/useDiscoverTaste.ts",
    "composables/useDiscoverWishlist.ts", "composables/useSavedSearchActions.ts", "utils/discoverActions.ts", "utils/discoverCardMenu.ts",
    "utils/discoverFacts.ts", "utils/discoverHidden.ts", "utils/discoverSearches.ts", "utils/discoverSeen.ts", "utils/discoverTaste.ts",
    "utils/discoverView.ts", "views/DiscoverView.vue",
  ],
  "10. Storage, sync, backup, setup, extension, diagnostics, what's new": [
    "components/ExtensionInstallSteps.vue", "components/LibrarySyncPanel.vue", "components/onboarding/ImportStep.vue",
    "components/onboarding/OnboardingOverlay.vue", "components/onboarding/OnboardingStepRail.vue", "components/onboarding/SourcesStep.vue",
    "components/onboarding/WelcomeStep.vue", "components/storage/StorageCategoryBreakdown.vue", "components/storage/StorageCleanupSection.vue",
    "components/storage/StorageGamesList.vue", "utils/extensionPairing.ts", "utils/onboarding.ts", "utils/storage.ts",
    "utils/syncProblem.ts", "views/DiagnosticsView.vue", "views/ExtensionView.vue", "views/LibraryBackupView.vue", "views/StorageView.vue",
    "views/SyncView.vue", "views/WhatsNewView.vue",
  ],
};
const waiting = new Set(Object.values(WAITING).flat());

// services/mock/ plays the backend, whose text is English.
const files = readdirSync(root, { recursive: true, encoding: "utf8" }).map((name) => name.replaceAll("\\", "/"))
  .filter((name) => /\.(vue|ts)$/.test(name) && !name.includes(".test.") && !name.startsWith("services/mock/")).sort();
const textOf = (name: string): string[] => textsIn(name, readFileSync(new URL(name, root), "utf8")).map(({ text }) => text);

test("the files of the page have no text of their own", () => {
  assert.ok(files.length > 300, `Only ${files.length} files`);
  const wrong = files.filter((name) => !waiting.has(name) && !(name in OWN_TEXT)).flatMap((name) => textOf(name).map((text) => `${name}: ${text}`));
  assert.deepEqual(wrong, [], "Put this text into locales/en.json and read it with t(), see docs/localization.md");
});

test("the lists have only files that have text", () => {
  assert.equal(waiting.size, Object.values(WAITING).flat().length, "A file is there twice");
  assert.deepEqual([...waiting, ...Object.keys(OWN_TEXT)].filter((name) => !files.includes(name) || !textOf(name).length), [], "Take these files off the list");
});

// --- the test itself ------------------------------------------------------------

const page = (template: string, script = "") => `<script setup lang="ts">\n${script}\n</script>\n<template>${template}</template>`;
const SAMPLES: [string, string, boolean][] = [
  ["a text", page("<button>Export</button>"), true],
  ["a text in an attribute", page('<button title="Export" />'), true],
  ["a text in a bound attribute", page('<button :aria-label="open ? \'Close\' : name" />'), true],
  ["a text between braces", page("<p>{{ busy ? 'Loading' : t('stats.title') }}</p>"), true],
  ["a template string between braces", page("<p>{{ `${count} games` }}</p>"), true],
  ["a sentence in the script", page("<p />", 'const note = "Nothing to show";'), true],
  ["a template string in the script", page("<p />", "const note = `Could not load ${reason}`;"), true],
  ["a sentence that starts with wLib", page("<p />", 'const note = "wLib shows it later";'), true],
  ["a template string that starts with a value", page("<p />", "show(`${title} is on your wishlist.`);"), true],
  ["a number and a word", page("<p />", "const line = `${count} games`;"), true],
  ["words in lower case", page("<p />", 'const reason = "needs a restart";'), true],
  ["a field of a dialog", page("<p />", 'confirm({ title: "Delete", confirmLabel: ok ? "Yes" : t("stats.title") });'), true],
  ["a text from locales", page("<p :title=\"t('stats.title')\">{{ t('stats.title') }}</p>"), false],
  ["the name of a site", page('<a title="F95Zone">F95Zone</a>'), false],
  ["numbers and marks", page("<p>· {{ count }} %</p>"), false],
  ["classes and keys", page('<p class="Some class" :class="open ? \'is-open\' : \'\'" data-testid="x y" @keydown="on(\'ArrowLeft\')" />'), false],
  ["styles and class names", page('<p :class="on ? \'flex grow\' : \'\'" />', 'const style = "border: 1px solid var(--border)"; const names = `row ${kind}-row`; root.querySelector("ul li button");'), false],
  ["why a page stays loaded", page("<p />", 'usePageHold(() => (open.value ? "a menu is open" : ""));'), false],
  ["a name that is put together", page("<p />", "const key = `Arrow${side}`;"), false],
  ["a word in the script", page("<p />", 'const label = done ? "Installed" : name;'), true],
  ["a word with a mark", page("<p />", 'show("Loading…");'), true],
  ["a list of words", page("<p />", 'const TABS = ["Overview", "Notes"];'), true],
  ["a component's own attribute", page('<Row empty-text="Nothing here" />'), true],
  ["a comparison", page("<p>{{ kind === 'month' ? a : b }}</p>"), false],
  ["a comparison with a word", page("<p v-if=\"status === 'Playing'\" />", 'const on = key !== "Enter" && ["Tab", "Escape"].includes(key) && !name.startsWith("Digit") && known.has("All");'), false],
  ["a case", page("<p />", 'switch (key) { case "Enter": run(); }'), false],
  ["a word that a case gives", page("<p />", 'switch (key) { case "Enter": show("Confirm"); }'), true],
  ["a word as a key", page("<p />", 'const row = { "Playing": 1, On: 2 }; row["Playing"] = 2;'), false],
  ["a saved value beside its label", page("<p />", 'const row = { value: "Playing", label: name }; send({ key: "Escape" });'), false],
  ["a word as a type", page("<p />", 'type Kind = "Playing" | "Archived"; const kind = value as "Playing";'), false],
  ["the name of a key", page("<p />", 'press("ArrowLeft");'), false],
  ["the name of an engine or tool", page("<p />", 'const tools = ["Unity", "MangoHud", "Google Drive"];'), false],
  ["a constant with a mark", page("<p />", 'const VALUES = [ // i18n-ignore: saved values\n  "Playing",\n  "On Hold",\n];'), false],
  ["a constant after one with a mark", page("<p />", 'const VALUES = ["Playing"]; // i18n-ignore: saved values\nconst LABELS = ["Playing"];'), true],
  ["values without words", page("<p />", "const row = { label: `${title} (${year})` };"), false],
  ["the log and errors", page("<p />", 'console.error("Could not load it", error); throw new Error("No such day");'), false],
  ["the words of an error without a reason", page("<p />", 'throw new Error(result.error || "Could not save");'), true],
  ["a marked line", page("<p />", 'const tool = "Some Tool"; // i18n-ignore: a name'), false],
  ["a field with a name of a text", page("<p />", 'const row = { label: "stats.title" };'), false],
];
for (const [what, source, wrong] of SAMPLES) {
  test(`${wrong ? "finds" : "allows"} ${what}`, () => {
    const found = textsIn("x.vue", source).map(({ text }) => text);
    assert.equal(found.length > 0, wrong, found.join());
  });
}
