// The loader that wLib injects into RPG Maker MV and MZ games
// (core/runner_scripts_loader.js), on a fake NW.js page.
import test from "node:test";
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join } from "node:path";
import vm from "node:vm";

const LOADER = readFileSync(new URL("../../../core/runner_scripts_loader.js", import.meta.url), "utf8");
const FILES: Record<string, string> = {
  cheat_menu: "CheatMenu_EmerladCoder.js",
  cheat_buttons: "cheatbuttons.js",
  message_skip: "UTA_MessageSkipMZ.js",
  text_hooker: "Clipboard_llule.js",
  save_slots: "500slotsCustomizeMaxSaveFile.js",
};
const ALL = Object.keys(FILES).join(",");

interface Page {
  engine?: string;
  scripts?: string;
  plugins?: { name: string; status: boolean }[];
  sources?: Record<string, string>;
  before?: string;
  frame?: boolean;
  opener?: object;
  menu?: string;
}

/** Runs the loader; `step()` is one tick of its timer, `errors` what the game's own handler saw. */
function openPage(t: { after: (fn: () => void) => void }, page: Page) {
  const base = mkdtempSync(join(tmpdir(), "wlib-loader-"));
  t.after(() => rmSync(base, { recursive: true, force: true }));
  const patches = join(base, "nwjs", "nwjs", "packagefiles", "jspatches");
  mkdirSync(join(patches, "js-scripts"), { recursive: true });
  writeFileSync(join(patches, "injectjsend.js"), page.menu ?? "ran.push('menu')");
  for (const [id, file] of Object.entries(FILES)) {
    const source = page.sources?.[id] ?? `ran.push('${id}')`;
    if (source !== "missing") writeFileSync(join(patches, "js-scripts", file), source);
  }

  const listeners: { capture: boolean; fn: (event: unknown) => void }[] = [];
  const log: string[] = [];
  let timer: (() => void) | null = null;
  const sandbox: Record<string, unknown> = {
    ran: [] as string[],
    errors: [] as string[],
    require: createRequire(import.meta.url),
    process: { env: { mainfd: base, WLIB_RUNNER_SCRIPTS: page.scripts ?? ALL } },
    console: { log: (text: string) => log.push(text), error: (text: string) => log.push(text) },
    setInterval: (fn: () => void) => { timer = fn; return 1; },
    clearInterval: () => { timer = null; },
    addEventListener: (_type: string, fn: (event: unknown) => void, capture = false) => listeners.push({ capture, fn }),
    opener: page.opener ?? null,
    $plugins: page.plugins ?? [],
  };
  const context = vm.createContext(sandbox);
  sandbox.window = context;
  sandbox.top = page.frame ? {} : context;
  const run = (text: string) => {
    try {
      vm.runInContext(text, context);
    } catch (error) {
      let stopped = false;
      const event = {
        message: String(error),
        preventDefault: () => undefined,
        stopImmediatePropagation: () => { stopped = true; },
      };
      for (const listener of listeners) if (!stopped) listener.fn(event);
    }
  };
  sandbox.document = {
    head: { appendChild: (element: { text: string }) => run(element.text), removeChild: () => undefined },
    createElement: () => ({ text: "" }),
    getElementById: () => null,
  };
  vm.runInContext(LOADER, context);
  // The game adds its own handler after the loader, and stops on an error.
  listeners.push({ capture: false, fn: (event) => (sandbox.errors as string[]).push((event as { message: string }).message) });
  vm.runInContext(page.before ?? "", context);
  return {
    ran: sandbox.ran as string[],
    errors: sandbox.errors as string[],
    log,
    run,
    step: () => timer?.(),
    waiting: () => timer !== null,
    start(engine = page.engine ?? "MV") {
      vm.runInContext(
        `var Utils = { RPGMAKER_NAME: '${engine}' }; var SceneManager = { _scene: null };
         var PluginManager = { parameters: function (name) { return { from: 'game', name: name } } };`,
        context,
      );
    },
    scene: () => vm.runInContext("SceneManager._scene = {}", context),
  };
}

test("the runner's menu comes first, then the scripts in order at the first scene", (t) => {
  const page = openPage(t, { scripts: "save_slots,text_hooker,message_skip,cheat_buttons,cheat_menu" });
  assert.deepEqual(page.ran, ["menu"]);
  page.step();
  page.start();
  page.step();
  assert.deepEqual(page.ran, ["menu"]);
  page.scene();
  page.step();
  assert.deepEqual(page.ran, ["menu", "cheat_menu", "cheat_buttons", "message_skip", "text_hooker", "save_slots"]);
  assert.equal(page.waiting(), false);
});

test("only the chosen scripts run", (t) => {
  const page = openPage(t, { scripts: "message_skip,unknown" });
  page.start();
  page.scene();
  page.step();
  assert.deepEqual(page.ran, ["menu", "message_skip"]);
  const none = openPage(t, { scripts: "" });
  assert.equal(none.waiting(), false);
  assert.deepEqual(none.ran, ["menu"]);
});

test("each script gets its own settings, and the game keeps its own", (t) => {
  const read = (name: string) => `ran.push(PluginManager.parameters('${name}'))`;
  const page = openPage(t, {
    scripts: "message_skip,save_slots",
    sources: { message_skip: read("UTA_MessageSkipMZ"), save_slots: `${read("CustomizeMaxSaveFile")};${read("Other")}` },
  });
  page.start();
  page.scene();
  page.step();
  page.run(read("CustomizeMaxSaveFile"));
  assert.deepEqual(JSON.parse(JSON.stringify(page.ran.slice(1))), [
    { assignKeyCodes: '["control"]' },
    { SaveFileNumber: "500" },
    { from: "game", name: "Other" },
    { from: "game", name: "CustomizeMaxSaveFile" },
  ]);
});

test("500 save slots never runs in MZ", (t) => {
  const page = openPage(t, { engine: "MZ" });
  page.start();
  page.scene();
  page.step();
  assert.deepEqual(page.ran, ["menu", "cheat_menu", "cheat_buttons", "message_skip", "text_hooker"]);
});

test("a script that the game has does not run again", (t) => {
  const page = openPage(t, {
    plugins: [
      { name: "Cheat_Menu", status: true },
      { name: "cheatbuttons", status: false },
      { name: "save/CustomizeMaxSaveFile", status: true },
    ],
    before: "window.utakata = { MessageSkip: function () {} }",
  });
  page.start();
  page.scene();
  page.step();
  assert.deepEqual(page.ran, ["menu", "cheat_buttons", "text_hooker"]);
});

test("a failing or missing script stops neither the game nor the other scripts", (t) => {
  const page = openPage(t, {
    menu: "throw new Error('menu')",
    sources: { cheat_menu: "throw new Error('broken')", cheat_buttons: "missing", message_skip: "syntax error here" },
  });
  page.start();
  page.scene();
  page.step();
  assert.deepEqual(page.ran, ["text_hooker", "save_slots"]);
  assert.deepEqual(page.errors, []);
  for (const id of ["cheat_menu", "cheat_buttons", "message_skip"]) {
    assert.ok(page.log.some((line) => line.includes(id) && !line.includes("loaded")), id);
  }
  // An error of the game itself still reaches the game.
  page.run("throw new Error('game')");
  assert.deepEqual(page.errors, ["Error: game"]);
});

test("the main window of an old NW.js has an opener that is not a game", (t) => {
  const page = openPage(t, { scripts: "cheat_menu", opener: {} });
  page.start();
  page.scene();
  page.step();
  assert.deepEqual(page.ran, ["menu", "cheat_menu"]);
});

test("frames, child windows and other engines get only the runner's menu", (t) => {
  for (const page of [openPage(t, { frame: true }), openPage(t, { opener: { SceneManager: {} } })]) {
    assert.deepEqual(page.ran, ["menu"]);
    assert.equal(page.waiting(), false);
  }
  const other = openPage(t, {});
  other.start("Tyrano");
  other.scene();
  other.step();
  assert.deepEqual(other.ran, ["menu"]);
  assert.equal(other.waiting(), false);
});
