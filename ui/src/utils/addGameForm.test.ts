// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  ADD_GAME_CONTROLLER_HINTS,
  ADD_GAME_FAILED,
  DUPLICATE_GAME,
  F95_URL_ERROR,
  LC_URL_ERROR,
  addGameDraftKey,
  addGameErrorFromResult,
  addGameLookupText,
  addGameOwnershipSummary,
  addGameRequired,
  addGameSaveBlock,
  addGameVersionHint,
  addedGameMessage,
  catalogFilledNames,
  chosenCollections,
  collectionsDraftValue,
  collectionsSummary,
  displayVersion,
  joinNames,
  keepKnownCollections,
  launchOptionsChanged,
  launchOptionsSummary,
  normalizeTitleKey,
  threadStateFacts,
  f95ThreadId,
  f95UrlError,
  findExistingGame,
  findMatchingTitles,
  hasThread,
} from "./addGameForm.ts";

test("f95ThreadId reads F95Zone thread URLs only", () => {
  assert.equal(f95ThreadId("https://f95zone.to/threads/eternum.123/"), "123");
  assert.equal(f95ThreadId("https://www.f95zone.to/threads/123"), "123");
  assert.equal(f95ThreadId("f95zone.to/threads/a.b.456/post-9"), "456");
  assert.equal(f95ThreadId("http://F95ZONE.to/Threads/789/"), "789");
  assert.equal(f95ThreadId("  https://f95zone.to/threads/0042/ "), "42");
  assert.equal(f95ThreadId("not a url"), "");
  assert.equal(f95ThreadId("threads/123"), "");
  assert.equal(f95ThreadId("https://f95zone.to/forums/games.2/"), "");
  assert.equal(f95ThreadId("https://lewdcorner.com/threads/123/"), "");
  assert.equal(f95ThreadId("ftp://f95zone.to/threads/123/"), "");
  assert.equal(f95ThreadId(undefined), "");
});

test("f95UrlError accepts empty and thread URLs and waits for an LC move", () => {
  assert.equal(f95UrlError("", ""), "");
  assert.equal(f95UrlError("https://f95zone.to/threads/1/", ""), "");
  assert.equal(f95UrlError("not a url", ""), F95_URL_ERROR);
  // An LC thread in the F95 field moves to the empty LC field on change.
  assert.equal(f95UrlError("https://lewdcorner.com/threads/5/", ""), "");
  assert.equal(f95UrlError("https://lewdcorner.com/threads/5/", "https://lewdcorner.com/threads/6/"), F95_URL_ERROR);
});

test("addGameDraftKey ignores key order and surrounding spaces", () => {
  const a = addGameDraftKey({ title: "Game ", links: [{ source: "dlsite", id: "RJ1", url: "x" }] });
  const b = addGameDraftKey({ links: [{ source: "dlsite", id: "RJ1", url: "y" }], title: "Game" });
  assert.equal(a, b);
  assert.notEqual(a, addGameDraftKey({ title: "Game 2", links: [] }));
});

const games = [
  { id: 1, f95_url: "https://f95zone.to/threads/old-slug.100/", lc_url: "", links: [] },
  { id: 2, f95_url: "", lc_url: "https://lewdcorner.com/threads/20/", links: [] },
  { id: 3, f95_url: "", lc_url: "", links: [{ source: "dlsite", id: "RJ3", url: "" }] },
];

test("findExistingGame matches by thread identity and store link", () => {
  assert.equal(findExistingGame(games, { f95_url: "https://f95zone.to/threads/100/" })?.game.id, 1);
  assert.equal(findExistingGame(games, { f95_url: "https://f95zone.to/threads/100/" })?.field, "f95");
  assert.equal(findExistingGame(games, { lc_url: "https://lewdcorner.com/threads/x.20/" })?.field, "lc");
  assert.equal(findExistingGame(games, { links: [{ source: "dlsite", id: "RJ3", url: "" }, "https://vndb.org/v1"] })?.game.id, 3);
  assert.equal(findExistingGame(games, { f95_url: "https://f95zone.to/threads/999/" }), null);
});

test("addGameErrorFromResult routes each failure to its field", () => {
  assert.deepEqual(
    addGameErrorFromResult({ error_code: "duplicate_url", error: "A game with this URL is already in your library" },
      { f95_url: " https://f95zone.to/threads/100/ " }, games),
    { field: "f95", message: DUPLICATE_GAME, gameId: 1, value: "https://f95zone.to/threads/100/" },
  );
  assert.deepEqual(
    addGameErrorFromResult({ error_code: "duplicate_url" }, { lc_url: "https://lewdcorner.com/threads/20" }, games),
    { field: "lc", message: DUPLICATE_GAME, gameId: 2, value: "https://lewdcorner.com/threads/20/" },
  );
  // The game is not in the loaded list: the message still shows, without "Open the game".
  assert.deepEqual(
    addGameErrorFromResult({ error_code: "duplicate_url" }, { f95_url: "https://f95zone.to/threads/7/" }, games),
    { field: "form", message: DUPLICATE_GAME, gameId: undefined, value: undefined },
  );
  assert.deepEqual(
    addGameErrorFromResult({ error_code: "invalid_title", error: "Game title is required" }, { title: "   " }, games),
    { field: "title", message: "Game title is required", value: "" },
  );
  assert.deepEqual(
    addGameErrorFromResult({ error_code: "invalid_exe_path", error: "Game executable path must be a string" }, { exe_path: "" }, games),
    { field: "exe", message: "Game executable path must be a string", value: "" },
  );
  assert.deepEqual(
    addGameErrorFromResult({ error_code: "invalid_ownership", error: "Ownership must be owned, wishlist, or unknown" }, { ownership: "bad" }, games),
    { field: "ownership", message: "Ownership must be owned, wishlist, or unknown", value: "bad" },
  );
  assert.deepEqual(
    addGameErrorFromResult({ error_code: "invalid_f95_url" }, { f95_url: "junk " }, games),
    { field: "f95", message: F95_URL_ERROR, value: "junk" },
  );
  assert.deepEqual(
    addGameErrorFromResult({ error_code: "invalid_lc_url" }, { lc_url: "junk " }, games),
    { field: "lc", message: LC_URL_ERROR, value: "junk" },
  );
  assert.deepEqual(
    addGameErrorFromResult({ error_code: "unknown_site", error: "wLib does not know this site or page." }, {}, games),
    { field: "site", message: "wLib does not know this site or page." },
  );
  assert.deepEqual(
    addGameErrorFromResult(
      {
        error_code: "unknown_site",
        error: "wLib does not know this site. Save it as a personal bookmark instead.",
        bookmark_candidate: { url: "https://indie.example/game", host: "indie.example" },
      },
      {},
      games,
    ),
    {
      field: "site",
      message: "wLib does not know this site. Save it as a personal bookmark instead.",
      bookmarkCandidate: { url: "https://indie.example/game", host: "indie.example" },
    },
  );
  assert.deepEqual(
    addGameErrorFromResult(
      { error_code: "malformed_known_site", error: "This is not a supported DLsite page URL." },
      {},
      games,
    ),
    { field: "site", message: "This is not a supported DLsite page URL." },
  );
  assert.deepEqual(
    addGameErrorFromResult(
      { error_code: "invalid_site_url", error: "Web links cannot contain a username or password." },
      {},
      games,
    ),
    { field: "site", message: "Web links cannot contain a username or password." },
  );
  assert.deepEqual(
    addGameErrorFromResult(
      { error_code: "invalid_personal_bookmarks", error: "Only http:// and https:// web addresses are supported." },
      {},
      games,
    ),
    { field: "bookmarks", message: "Only http:// and https:// web addresses are supported." },
  );
  assert.deepEqual(
    addGameErrorFromResult({ error_code: "thread_conflict", error: "This game already has a different F95Zone thread." }, {}, games),
    { field: "site", message: "This game already has a different F95Zone thread." },
  );
  assert.deepEqual(
    addGameErrorFromResult(
      { error_code: "duplicate_url", existing_game_id: 3, existing_title: "Original Work" },
      { links: ["https://www.dlsite.com/maniax/work/=/product_id/RJ3.html"] },
      games,
    ),
    { field: "site", message: "Already in your library as “Original Work”.", gameId: 3, value: undefined },
  );
  assert.deepEqual(addGameErrorFromResult({}, {}, games), { field: "form", message: ADD_GAME_FAILED });
  assert.deepEqual(addGameErrorFromResult({ error: "disk full" }, {}, games), { field: "form", message: "Could not add the game: disk full" });
});

test("findMatchingTitles compares normalized titles in the loaded library", () => {
  assert.equal(normalizeTitleKey("  Shadow   Quest  "), "shadow quest");
  const library = [
    { id: 1, title: "Shadow Quest" },
    { id: 2, title: "Other Game" },
    { id: 3, title: "  SHADOW   quest " },
  ];
  assert.deepEqual(findMatchingTitles(library, "shadow quest").map((g) => g.id), [1, 3]);
  assert.deepEqual(findMatchingTitles(library, "   "), []);
  assert.deepEqual(findMatchingTitles(library, "Shadow Quest 2"), []);
});

test("addGameOwnershipSummary describes resulting ownership and install state", () => {
  assert.equal(addGameOwnershipSummary("wishlist", ""), "Saves as Wishlist and not installed (offers Set up).");
  assert.equal(addGameOwnershipSummary("owned", ""), "Saves as Owned and not installed (offers Set up).");
  assert.equal(addGameOwnershipSummary("unknown", ""), "Saves as Unknown ownership and not installed (offers Set up).");
  assert.equal(addGameOwnershipSummary("owned", "/g/game.exe"), "Saves as Owned and installed (offers Play).");
  assert.equal(addGameOwnershipSummary("wishlist", "/g/game.exe"), "Saves as Wishlist and installed (offers Play).");
});

test("addGameSaveBlock allows title-only saves and names optional input errors", () => {
  const ready = {
    title: "Game",
    f95Error: "", lcError: "", lookingUp: false, saving: false,
  };
  assert.equal(addGameSaveBlock(ready), null);
  assert.deepEqual(addGameSaveBlock({ ...ready, saving: true, title: "" }), { reason: "", field: "" });
  assert.deepEqual(addGameSaveBlock({ ...ready, lookingUp: true, title: "" }), { reason: "Waiting for the thread lookup…", field: "" });
  assert.deepEqual(addGameSaveBlock({ ...ready, title: "", f95Error: "x" }), { reason: "Add a title.", field: "title" });
  assert.deepEqual(addGameSaveBlock({ ...ready, title: "  \t\n ", f95Error: "x" }), { reason: "Add a title.", field: "title" });
  assert.deepEqual(addGameSaveBlock({ ...ready, f95Error: "x" }), { reason: "Fix the F95Zone thread link.", field: "f95" });
  assert.deepEqual(addGameSaveBlock({ ...ready, lcError: "x" }), { reason: "Fix the LewdCorner thread link.", field: "lc" });
});

test("joinNames and displayVersion read as plain text", () => {
  assert.equal(joinNames([]), "");
  assert.equal(joinNames(["title"]), "title");
  assert.equal(joinNames(["title", "cover"]), "title and cover");
  assert.equal(joinNames(["title", "developer", "tags", "cover"]), "title, developer, tags and cover");
  assert.equal(displayVersion("1.07"), "v1.07");
  assert.equal(displayVersion("v1.07"), "v1.07");
  assert.equal(displayVersion("Final"), "Final");
});

test("catalogFilledNames lists only the fields that changed", () => {
  const before = { title: "", developer: "Me", tags: "", coverImage: "", links: [] };
  const after = {
    title: "Ambrosia", developer: "Me", tags: "rpg", coverImage: "https://c/x.jpg",
    links: [{ source: "dlsite" as const, id: "RJ1", url: "https://dlsite/RJ1" }],
  };
  assert.deepEqual(catalogFilledNames(before, after), ["title", "tags", "cover", "store links"]);
  assert.deepEqual(catalogFilledNames(before, before), []);
});

test("addGameLookupText says what the lookup did", () => {
  assert.equal(addGameLookupText(null), "");
  assert.equal(addGameLookupText(null, true, ["tags", "cover", "rating"]), "Filled tags, cover and rating from the catalog.");
  assert.equal(addGameLookupText({ state: "looking" }), "Looking up the thread…");
  assert.equal(
    addGameLookupText({ state: "found", filled: ["title", "developer", "tags", "cover"], engine: "RPGM", version: "1.07" }),
    "Filled title, developer, tags and cover from the catalog (RPGM, latest v1.07).",
  );
  // The preview shows the engine and version: the line does not repeat them.
  assert.equal(
    addGameLookupText({ state: "found", filled: ["title", "cover"], engine: "RPGM", version: "1.07" }, true),
    "Filled title and cover from the catalog.",
  );
  assert.equal(
    addGameLookupText({ state: "found", filled: [], engine: "", version: "" }),
    "Found in the catalog. Kept what you entered.",
  );
  assert.equal(
    addGameLookupText({ state: "not-found", source: "f95", filled: [] }),
    "Not in the catalog. wLib reads the thread after you save.",
  );
  assert.match(addGameLookupText({ state: "not-found", source: "lc", filled: ["F95Zone link"] }), /^Filled F95Zone link\. Not in the catalog\./);
  assert.match(addGameLookupText({ state: "failed" }), /You can still save the game\.$/);
});

test("addGameVersionHint explains an empty version", () => {
  assert.equal(addGameVersionHint("", "", false), "Leave empty if you don't know.");
  assert.equal(addGameVersionHint("", "v1.07", false), "Leave empty if you don't know. Latest on the thread: v1.07.");
  assert.equal(addGameVersionHint("", "1.07", true), "Leave empty to save v1.07, the latest on the thread.");
  assert.equal(addGameVersionHint("0.9", "1.07", true), "Leave empty if you don't know. Latest on the thread: v1.07.");
});

test("addedGameMessage names the game, the wishlist and what hides it", () => {
  const base = { wishlisted: false, attached: false, hiddenBy: "" as const };
  assert.equal(addedGameMessage("Ambrosia", base), "Added “Ambrosia”.");
  assert.equal(addedGameMessage("Ambrosia", { ...base, wishlisted: true }), "Added “Ambrosia” to your wishlist.");
  assert.equal(
    addedGameMessage("Ambrosia", { ...base, attached: true }),
    "Added the thread to “Ambrosia”, which was already in your library.",
  );
  assert.equal(addedGameMessage("A", { ...base, hiddenBy: "filters" }), "Added “A”. Your filters hide it.");
  assert.equal(addedGameMessage("A", { ...base, hiddenBy: "search" }), "Added “A”. Your search hides it.");
  assert.equal(addedGameMessage("A", { ...base, hiddenBy: "collection", collection: "RPG" }), "Added “A”. The “RPG” tab hides it.");
});

test("threadStateFacts uses the Library card words in card order", () => {
  assert.deepEqual(threadStateFacts({}), []);
  assert.deepEqual(threadStateFacts({ completed: false, onhold: false, abandoned: false }), []);
  assert.deepEqual(threadStateFacts({ completed: true }).map((fact) => fact.label), ["Completed"]);
  assert.deepEqual(
    threadStateFacts({ completed: true, onhold: true, abandoned: true }).map((fact) => fact.tone),
    ["finished", "onhold", "abandoned"],
  );
});

test("launch options open only with a change from the default", () => {
  assert.equal(launchOptionsChanged("auto", ""), false);
  assert.equal(launchOptionsChanged("auto", "  "), false);
  assert.equal(launchOptionsChanged("auto", "--debug"), true);
  assert.equal(launchOptionsChanged("wine_proton", ""), true);
});

test("launchOptionsSummary names the mode and the arguments", () => {
  assert.equal(launchOptionsSummary("auto", "Auto detect", ""), "All at default");
  assert.equal(launchOptionsSummary("auto", "Auto detect", "--debug"), "Arguments set");
  assert.equal(launchOptionsSummary("wine_proton", "Wine / Proton", ""), "Wine / Proton");
  assert.equal(launchOptionsSummary("native", "Linux native", "-w"), "Linux native, arguments set");
  assert.equal(launchOptionsSummary("custom", "Custom command", "run.sh"), "Custom command, command set");
});

test("addGameRequired marks only the title as required", () => {
  const required = addGameRequired();
  const base = { title: "Game", f95Error: "", lcError: "", lookingUp: false, saving: false };
  assert.deepEqual(required, { title: true, exe: false });
  assert.equal(addGameSaveBlock({ ...base, title: "" })?.field, "title");
  assert.equal(addGameSaveBlock(base), null);
});

test("the Add game controller hints name Menu as Save", () => {
  assert.deepEqual(
    ADD_GAME_CONTROLLER_HINTS.find((hint) => hint.button === "Menu"),
    { button: "Menu", label: "Save" },
  );
  assert.deepEqual(ADD_GAME_CONTROLLER_HINTS.map((hint) => hint.button), ["A", "B", "Menu"]);
});

test("collections are sent only when they differ from the collection for new games", () => {
  assert.equal(chosenCollections([], ""), undefined);
  assert.equal(chosenCollections(["Inbox"], "inbox"), undefined);
  // An unticked default is a choice: an empty list, not "nothing".
  assert.deepEqual(chosenCollections([], "Inbox"), []);
  assert.deepEqual(chosenCollections(["Backlog"], ""), ["Backlog"]);
  assert.deepEqual(chosenCollections(["Inbox", "Backlog"], "Inbox"), ["Inbox", "Backlog"]);
});

test("the draft value of the collections changes only with a real change", () => {
  assert.equal(collectionsDraftValue([], ""), "");
  assert.equal(collectionsDraftValue(["Inbox"], "INBOX"), "");
  assert.notEqual(collectionsDraftValue([], "Inbox"), "");
  assert.equal(collectionsDraftValue(["B", "a"], ""), collectionsDraftValue(["A", "b"], ""));
  const key = (ticked: string[]) => addGameDraftKey({ title: "", collections: collectionsDraftValue(ticked, "Inbox") });
  assert.equal(key(["Inbox"]), addGameDraftKey({ title: "", collections: "" }));
  assert.notEqual(key(["Inbox"]), key(["Inbox", "Backlog"]));
});

test("lost collections are dropped and the rest follow the list", () => {
  assert.deepEqual(keepKnownCollections(["best of", "Gone", "Backlog"], ["Backlog", "Inbox", "Best of"]), ["Backlog", "Best of"]);
  assert.deepEqual(keepKnownCollections([""], ["Backlog"]), []);
});

test("collectionsSummary names the ticked collections", () => {
  assert.equal(collectionsSummary([]), "None");
  assert.equal(collectionsSummary(["Inbox"]), "Inbox");
  assert.equal(collectionsSummary(["Inbox", "Best of"]), "Inbox, Best of");
});

test("a missing collection shows at the Collections group", () => {
  assert.deepEqual(
    addGameErrorFromResult(
      { error: "The collection 'Backlog' does not exist.", error_code: "unknown_collection", collection: "Backlog" }, {}, [],
    ),
    { field: "collections", message: "The collection 'Backlog' does not exist.", collection: "Backlog" },
  );
  assert.deepEqual(
    addGameErrorFromResult({ error: "The collections are not valid.", error_code: "invalid_collections" }, {}, []),
    { field: "collections", message: "The collections are not valid." },
  );
});

test("a duplicate thread offers the file as a part only with an executable", () => {
  const result = { error_code: "duplicate_url", existing_game_id: 1, existing_title: "The Fiery Scion", same_thread: true };
  const attempt = { f95_url: "https://f95zone.to/threads/100/", exe_path: "/games/Scion3/Scion.sh" };
  assert.deepEqual(addGameErrorFromResult(result, attempt, games).partOf, { gameId: 1, title: "The Fiery Scion" });
  assert.equal(addGameErrorFromResult(result, { ...attempt, exe_path: " " }, games).partOf, undefined);
  assert.equal(addGameErrorFromResult({ ...result, same_thread: false }, attempt, games).partOf, undefined);
});

test("a file can be a part only of the game with the same thread", () => {
  const game = { f95_url: "https://f95zone.to/threads/some-game.123/", lc_url: "https://lewdcorner.com/threads/456/" };
  assert.equal(hasThread(game, ["f95:123"]), true);
  assert.equal(hasThread(game, ["dlsite:RJ1", "lc:456"]), true);
  assert.equal(hasThread(game, ["f95:456", "lc:123", "dlsite:RJ1"]), false);
  assert.equal(hasThread({ f95_url: "", lc_url: "" }, ["f95:", "lc:"]), false);
  assert.equal(hasThread(undefined, ["f95:123"]), false);
});
