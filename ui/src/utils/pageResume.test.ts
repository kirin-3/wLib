// SPDX-License-Identifier: GPL-3.0-or-later
// A page may be unloaded only when nothing would be lost (design D8).
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";
import {
  APP_VALUE, collectPageState, fieldSettled, forgetViewState, holdPage, keepScroll, keepValue, layerOpen,
  pageResumed, registerView, registeredFacts, restoreScroll, resumeKnown, resumePage, startPageReports, unloadBlocker, type PageFacts, type PageState,
} from "./pageResume.ts";

const quiet: PageFacts = {
  started: true, view: "library", setup: false, dialogs: 0, questions: 0, layer: false, toasts: 0, pendingUndo: 0,
  busy: false, calls: 0, typed: false, holds: [],
};

test("a quiet page may go", () => assert.equal(unloadBlocker(quiet), ""));

const blockers: [string, Partial<PageFacts>][] = [
  ["the page still starts", { started: false }],
  ["a view that nobody reviewed", { view: "" }],
  ["the first setup", { setup: true }],
  ["a dialog", { dialogs: 1 }],
  ["a question", { questions: 1 }],
  ["a menu or another layer", { layer: true }],
  ["a notice with a button, such as Undo", { toasts: 1 }],
  ["a removal or uninstall that can still be undone", { pendingUndo: 1 }],
  ["a bulk action or import", { busy: true }],
  ["a request without its answer", { calls: 1 }],
  ["typed text", { typed: true }],
  ["a selection, draft or action of the view", { holds: ["games are selected"] }],
];
for (const [name, facts] of blockers) {
  test(`stays loaded: ${name}`, () => assert.notEqual(unloadBlocker({ ...quiet, ...facts }), ""));
}

// --- sources: nothing is forgotten when a view or dialog is added ----------

const root = new URL("../", import.meta.url);
const vueFiles = (readdirSync(root, { recursive: true }) as string[]).map((name) => name.replaceAll("\\", "/"))
  .filter((name) => name.endsWith(".vue")).sort();
const read = (name: string) => readFileSync(new URL(name, root), "utf8");

test("every view says when it may be unloaded", () => {
  const views = vueFiles.filter((name) => name.startsWith("views/"));
  assert.ok(views.length >= 11);
  for (const name of views) assert.match(read(name), /^usePageResume\("[a-z-]+"/m, name);
});

test("every dialog has a role that keeps the page", () => {
  const dialogs = vueFiles.filter((name) => /useModalKeyboard\(/.test(read(name)));
  assert.ok(dialogs.length >= 20);
  for (const name of dialogs) assert.match(read(name), /aria-modal|role="(dialog|alertdialog|menu|listbox)"|confirmQueue/, name);
});

test("only searches, selections and choices may be marked as kept", () => {
  // Any other changed field keeps the page until a row has saved it. The two
  // folders hold the page by themselves while their draft is not saved.
  const kept = vueFiles.filter((name) => read(name).includes("data-page-kept"));
  assert.deepEqual(kept, ["components/library/GameRow.vue", "components/settings/DataFolderSetting.vue", "components/settings/SaveBackupFolderSetting.vue",
    "views/DiscoverView.vue", "views/LibraryView.vue", "views/SettingsView.vue", "views/UpdatesView.vue"]);
  const marked = kept.flatMap((name) => read(name).split("<").filter((tag) => tag.includes("data-page-kept"))
    .map((tag) => tag.match(/v-model="([\w.]+)"/)?.[1] ?? tag.match(/class="([\w-]+)/)?.[1] ?? "?"));
  assert.deepEqual(marked.sort(), ["bulk-bar", "draft", "draft", "flex", "search", "searchQuery", "searchQuery", "searchQuery",
    "settings-input", "sortChoice", "table-target-select", "tagSearch", "tagSearchQuery"]);
});

test("fields that need a button are drafts, also in a row that saves by itself", () => {
  const settings = read("views/SettingsView.vue");
  for (const model of ["newStatus", "newCollectionName"]) assert.match(settings, new RegExp(`v-model="${model}"\\s+data-draft`), model);
  const accounts = read("components/FileHostAccounts.vue");
  for (const model of ["pixeldrainKey", "megaEmail", "megaPassword", "megaCode", "rpdlUsername", "rpdlPassword"]) {
    assert.match(accounts, new RegExp(`v-model="${model}" data-draft`), model);
  }
});

test("what is edited without typing holds the page by itself", () => {
  const holds: Record<string, string[]> = {
    "views/LibraryView.vue": ["selecting", "selectedIds", "smartEdit", "savePresetOpen", "showNewCollectionInline", "renamingCollection",
      "renamingSeries", "showAddModal", "showImportModal", "showDetailModal", "webMediaOpen", "uninstallOpen", "moveOpen", "bulkWineOpen",
      "findLinksReviewOpen", "ownershipReviewOpen", "matchReviewOpen", "randomPickOpen", "contextMenu", "collectionTabMenu",
      "createCollectionMenu", "seriesMenu", "tagColorPicker", "bulkBusy", "bulkSavesBusy", "addingGame", "updatingId"],
    "views/DiscoverView.vue": ["previewKey", "cardMenu", "hiddenListOpen"],
    "views/UpdatesView.vue": ["selectedUpdateIds", "review", "bulkBusy", "bulkDownloading", "startingCheck", "needsChoice", "settingsOpen", "changelogGame"],
    "views/DownloadsView.vue": ["settingsOpen", "forgettingRoot", "draggedId"],
    "views/StatsView.vue": ["working"],
    "views/StorageView.vue": ["busyAction", "uninstallOpen"],
    "views/SettingsView.vue": ["renameCollectionDraft", "newStatus", "newCollectionName"],
    "views/LibraryBackupView.vue": ["activeTab", "exportPath", "importPath", "exportSections", "importSections", "inspectResult",
      "exporting", "importing", "encryptExport", "exportPassphrase", "importPassphrase", "f95Account"],
    "components/LibrarySyncPanel.vue": ["dialog", "busy", "passphrase", "confirmation", "suggestedFolder", "location"],
    "components/CompanionToolsSettings.vue": ["draft"],
    "components/discover/SavedSearchRow.vue": ["menu"],
    "components/discover/SearchNameField.vue": ["named"],
    "components/settings/FieldOrderSettings.vue": ["draftChanged"],
    "components/settings/DownloadSourceSettings.vue": ["draftChanged"],
    "components/settings/DataFolderSetting.vue": ["draft"],
    "components/settings/SaveBackupFolderSetting.vue": ["draft"],
  };
  for (const [name, states] of Object.entries(holds)) {
    const source = read(name);
    const start = source.search(/^usePage(Resume|Hold)\(/m);
    assert.notEqual(start, -1, name);
    const call = source.slice(start, source.indexOf("\n</script>", start));
    for (const state of states) assert.match(call, new RegExp(`\\b${state}\\b`), `${name}: ${state}`);
  }
});

// --- fields and layers ------------------------------------------------------

const field = (closest: Record<string, string | null> = {}, value = "text", isConnected = true) => ({
  isConnected, value,
  closest: (selector: string) => (selector.slice(1, -1) in closest ? { getAttribute: () => closest[selector.slice(1, -1)] ?? null } : null),
});

test("a changed field keeps the page until something has saved it", () => {
  assert.equal(fieldSettled(field()), false);
  assert.equal(fieldSettled(field({}, "")), false, "emptied text is a change too");
  assert.equal(fieldSettled(field({}, "text", false)), true, "its dialog has closed");
  assert.equal(fieldSettled(field({ "data-page-kept": "" })), true);
  assert.equal(fieldSettled(field({ "data-saves-itself": "" })), true);
  for (const [state, settled] of [["idle", true], ["saved", true], ["saving", false], ["error", false]] as const) {
    assert.equal(fieldSettled(field({ "data-save-state": state })), settled, state);
  }
  assert.equal(fieldSettled(field({ "data-save-state": "saved", "data-draft": "" })), false);
  assert.equal(fieldSettled(field({ "data-save-state": "saved", "data-draft": "" }, "")), true);
});

const layer = (hidden: boolean) => ({ closest: () => (hidden ? {} : null) });
const page = (layers: unknown[], failedRow = false) => ({
  querySelectorAll: () => layers, querySelector: () => (failedRow ? {} : null),
}) as unknown as Document;

test("an open layer counts, a closed drawer does not", () => {
  assert.equal(layerOpen(page([])), false);
  assert.equal(layerOpen(page([layer(true)])), false);
  assert.equal(layerOpen(page([layer(true), layer(false)])), true);
});

test("a row whose save failed keeps the page, also when nothing was typed", () => {
  assert.equal(registeredFacts(page([], true)).typed, true);
  assert.equal(registeredFacts(page([])).typed, false);
});

test("a value that is not valid keeps the page", () => {
  const invalid = { ...page([]), querySelector: (selector: string) => (selector.includes("[aria-invalid='true']") ? {} : null) };
  assert.equal(registeredFacts(invalid as unknown as Document).typed, true);
});

test("a view counts only while it is the only one", () => {
  assert.equal(registeredFacts(page([])).view, "");
  const first = registerView("library");
  assert.equal(registeredFacts(page([])).view, "library");
  const second = registerView("settings");
  assert.equal(registeredFacts(page([])).view, "");
  first();
  assert.equal(registeredFacts(page([])).view, "settings");
  second();
  const free = holdPage(() => "games are selected");
  const silent = holdPage(() => "");
  assert.deepEqual(registeredFacts(page([])).holds, ["games are selected"]);
  free(); silent();
  assert.deepEqual(registeredFacts(page([])).holds, []);
});

// --- the state --------------------------------------------------------------

const target = () => {
  const listeners = new Map<string, () => void>();
  return {
    listeners,
    addEventListener: (name: string, run: () => void) => { listeners.set(name, run); },
    removeEventListener: (name: string) => { listeners.delete(name); },
  } as unknown as Pick<Window, "addEventListener" | "removeEventListener"> & { listeners: Map<string, () => void> };
};
Object.defineProperty(globalThis, "window", { configurable: true, value: target() });

const settled = async (promise: Promise<unknown>) => {
  let done = false;
  void promise.then(() => { done = true; });
  await new Promise((resolve) => setImmediate(resolve));
  return done;
};

test("a page that starts new says so", async () => {
  assert.equal(await settled(resumeKnown), false);
  resumePage({ resumed: false }, "/");
  assert.equal(await settled(resumeKnown), true);
});

test("a page that comes back says so once its values are back", async () => {
  // Its own copy of the module: the promise settles once per page.
  const name = "./pageResume.ts?resumed";
  const page = await import(name) as typeof import("./pageResume.ts");
  let search = "";
  page.keepValue({ key: `${APP_VALUE}discover`, read: () => search, write: (value) => { search = String(value); } });
  const seen = page.resumeKnown.then(() => search);
  assert.equal(await settled(page.resumeKnown), false);
  page.resumePage({ resumed: true, state: { path: "/", values: { [`${APP_VALUE}discover`]: "witch" }, scroll: {} } }, "/discover");
  assert.equal(await seen, "witch");
});

test("the state comes back once, to entries of before and after", async () => {
  let search = "witch";
  const box = { scrollTop: 900, scrollHeight: 2000, clientHeight: 500 } as HTMLElement;
  const stops = [
    keepValue({ key: "library.search", read: () => search, write: (value) => { search = String(value); } }),
    keepScroll({ key: "library", element: () => box }),
    keepScroll({ key: "main", element: () => null }),
  ];
  const state = JSON.parse(JSON.stringify(collectPageState("/"))) as PageState;
  assert.deepEqual(state, { path: "/", values: { "library.search": "witch" }, scroll: { library: 900 } });
  search = ""; box.scrollTop = 0;

  assert.equal(resumePage({ resumed: false, state }, "/"), false);
  assert.equal(resumePage(null, "/"), false);
  assert.equal(pageResumed(), false);
  assert.equal(search, "");

  assert.equal(resumePage({ resumed: true, state: { ...state, values: { ...state.values, "library.tag": "a" } } }, "/"), true);
  assert.equal(pageResumed(), true);
  assert.equal(search, "witch");
  assert.equal(box.scrollTop, 900);
  const got: unknown[] = [];
  const entry = { key: "library.tag", read: () => "", write: (value: unknown) => { got.push(value); } };
  stops.push(keepValue(entry), keepValue(entry));
  assert.deepEqual(got, ["a"], "a view that mounts later gets it, once");
  for (const stop of stops) stop();
  forgetViewState();
});

test("another page than before gets only what belongs to the app", () => {
  const got: string[] = [];
  const stops = ["library.search", `${APP_VALUE}offers`].map((key) => keepValue({ key, read: () => 0, write: () => { got.push(key); } }));
  resumePage({ resumed: true, state: { path: "/", values: { "library.search": "x", [`${APP_VALUE}offers`]: [] }, scroll: { main: 5 } } }, "/downloads");
  assert.deepEqual(got, [`${APP_VALUE}offers`]);
  for (const stop of stops) stop();
});

test("a broken state or entry stops nothing", (context) => {
  context.mock.method(console, "error", () => {});
  const got: unknown[] = [];
  const stops = [
    keepValue({ key: "a", read: () => 0, write: () => { throw new Error("no"); } }),
    keepValue({ key: "b", read: () => 0, write: (value) => { got.push(value); } }),
  ];
  assert.equal(resumePage({ resumed: true, state: null }, "/"), true);
  assert.equal(resumePage({ resumed: true, state: { path: "/", values: [1], scroll: { main: "far" } } }, "/"), true);
  assert.equal(resumePage({ resumed: true, state: { path: "/", values: { a: 1, b: 2 }, scroll: {} } }, "/"), true);
  assert.deepEqual(got, [2]);
  for (const stop of stops) stop();
});

const scrollBox = () => ({ scrollTop: 0, scrollHeight: 100, clientHeight: 100 }) as HTMLElement & { scrollHeight: number };
const settle = () => new Promise((resolve) => setImmediate(resolve));
const advance = async (context: test.TestContext, ms: number) => {
  for (let spent = 0; spent < ms; spent += 20) { context.mock.timers.tick(20); await settle(); }
};

test("scrolling waits for the list and holds the place while rows get their size", async (context) => {
  context.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  const box = scrollBox();
  let done = false;
  void restoreScroll(() => box, 700, target()).then(() => { done = true; });
  await advance(context, 400);
  assert.equal(box.scrollTop, 0);
  Object.assign(box, { scrollHeight: 3000 });
  await advance(context, 100);
  assert.equal(box.scrollTop, 700);
  box.scrollTop = 0; // The view goes to the top for its search.
  await advance(context, 100);
  assert.equal(box.scrollTop, 700);
  assert.equal(done, false);
  await advance(context, 800);
  assert.equal(done, true);
});

test("a shorter list ends at its end, and the user's own move wins", async (context) => {
  context.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  const short = scrollBox();
  let done = false;
  void restoreScroll(() => short, 700, target()).then(() => { done = true; });
  await advance(context, 11_000);
  assert.equal(short.scrollTop, 700, "the browser itself stops at the end");
  assert.equal(done, true);

  for (const end of ["wheel", "navigation"]) {
    const box = scrollBox();
    const page = target();
    void restoreScroll(() => box, 700, page);
    await advance(context, 100);
    if (end === "wheel") page.listeners.get("wheel")?.(); else forgetViewState();
    Object.assign(box, { scrollHeight: 3000 });
    await advance(context, 500);
    assert.equal(box.scrollTop, 0, end);
    assert.equal(page.listeners.size, 0);
  }
});

// --- the reports ------------------------------------------------------------

test("the hidden page reports at once, again, and right before it freezes", async (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  context.mock.method(console, "error", () => {});
  const doc = { ...target(), visibilityState: "visible" };
  const sent: [boolean, string, string][] = [];
  let facts = { ...quiet };
  const stop = startPageReports(doc as unknown as Document, () => facts, () => ({ path: "/x", values: {}, scroll: {} }),
    async (may, reason, state) => { sent.push([may, reason, state.path]); });
  const fire = (name: string) => doc.listeners.get(name)?.();
  assert.deepEqual(sent, []);
  doc.visibilityState = "hidden"; fire("visibilitychange");
  assert.deepEqual(sent, [[true, "", "/x"]]);
  facts = { ...quiet, holds: ["games are selected"] };
  context.mock.timers.tick(3000);
  assert.deepEqual(sent.at(-1), [false, "games are selected", ""]);
  // A request is a matter of milliseconds: look again soon.
  facts = { ...quiet, calls: 1 };
  context.mock.timers.tick(3000);
  assert.equal(sent.at(-1)?.[0], false);
  facts = { ...quiet };
  context.mock.timers.tick(300);
  assert.equal(sent.at(-1)?.[0], true);
  const count = sent.length;
  fire("freeze");
  assert.equal(sent.length, count + 1);
  doc.visibilityState = "visible"; fire("visibilitychange");
  context.mock.timers.tick(60_000);
  assert.equal(sent.length, count + 1, "a page that shows says nothing");
  stop();
  assert.equal(doc.listeners.size, 0);
});

test("a page that cannot read its state says no", () => {
  const original = console.error;
  console.error = () => {};
  const doc = { ...target(), visibilityState: "hidden" };
  const sent: boolean[] = [];
  const stop = startPageReports(doc as unknown as Document, () => quiet, () => { throw new Error("gone"); }, async (may) => { sent.push(may); });
  stop();
  console.error = original;
  assert.deepEqual(sent, [false]);
});
