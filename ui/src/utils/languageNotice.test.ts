// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { after, beforeEach, test } from "node:test";
import { createServer } from "vite";

const saved: unknown[] = [];
const events: unknown[] = [];
let saves: Record<string, unknown> = {};
let loads = true;
let loaded = 0;
Object.assign(globalThis, {
  window: {
    pywebview: { api: {
      save_settings: (settings: unknown) => { saved.push(settings); return Promise.resolve(saves); },
      load_page_again: () => { loaded += 1; return Promise.resolve({ success: loads }); },
    } },
    addEventListener() {}, removeEventListener() {},
    dispatchEvent: (event: CustomEvent) => { events.push(event.detail); return true; },
  },
  location: { search: "?lang=de", pathname: "/", hash: "#/" },
  history: { state: null, replaceState: (_state: unknown, _title: string, next: string) => { address = next; } },
});
let address = "";

const server = await createServer({ configFile: false, server: { middlewareMode: true, watch: null, hmr: false }, optimizeDeps: { noDiscovery: true }, appType: "custom" });
after(() => server.close());
const { useLanguage } = await server.ssrLoadModule("/src/i18n/index.ts") as typeof import("../i18n/index.ts");
useLanguage("de", {});
const { decideLanguageNotice, showLanguageNotice } = await server.ssrLoadModule("/src/utils/languageNotice.ts") as typeof import("./languageNotice.ts");
const { closeToastsWithKey, dismissToast, toasts, toastComesBack } = await server.ssrLoadModule("/src/utils/toast.ts") as typeof import("./toast.ts");
const { describePage } = await server.ssrLoadModule("/src/utils/pageResume.ts") as typeof import("./pageResume.ts");
describePage(() => ({
  started: true, view: "library", setup: false, dialogs: 0, questions: 0, layer: false, toasts: 0, pendingUndo: 0, busy: false, calls: 0, typed: false, holds: [],
}), () => ({ path: "/", values: {}, scroll: {} }));

const notice = () => toasts.find((toast) => toast.key === "language");
const settled = () => new Promise((resolve) => setTimeout(resolve, 20));
beforeEach(() => {
  for (const toast of [...toasts]) dismissToast(toast.id);
  saved.length = events.length = loaded = 0;
  saves = { success: true, page_language: { language: "en", from_file: false } };
  loads = true;
  address = "";
});

test("only a language that wLib took by itself gets the notice, and only once", () => {
  const taken = { shown: "de", fromFile: false, chosen: "", seen: false };
  assert.equal(decideLanguageNotice(taken), true);
  assert.equal(decideLanguageNotice({ ...taken, shown: "en" }), false);
  assert.equal(decideLanguageNotice({ ...taken, fromFile: true }), false);
  assert.equal(decideLanguageNotice({ ...taken, chosen: "de" }), false);
  assert.equal(decideLanguageNotice({ ...taken, seen: true }), false);
});

test("it stays, does not hold the page, and closes once a language is chosen", () => {
  showLanguageNotice();
  const shown = notice();
  assert.ok(shown);
  assert.equal(shown.timeoutMs, undefined);
  assert.equal(toastComesBack(shown), true);
  assert.deepEqual(shown.again, { name: "language" });
  showLanguageNotice();
  assert.equal(toasts.length, 1);
  closeToastsWithKey("language");
  assert.equal(notice(), undefined);
});

test("Use English saves it and loads the page again", async () => {
  showLanguageNotice();
  const shown = notice()!;
  dismissToast(shown.id);
  shown.action!.run();
  await settled();
  assert.deepEqual(saved, [{ language: "en" }]);
  assert.equal(loaded, 1);
  assert.deepEqual(events, [{ language: "en", waits: false }]);
  assert.equal(toasts.length, 0);
});

test("a page that cannot load again says that English comes at the next start", async () => {
  loads = false;
  showLanguageNotice();
  notice()!.action!.run();
  await settled();
  assert.deepEqual(events, [{ language: "en", waits: true }]);
  assert.equal(address, "/#/");
  assert.deepEqual(toasts.map(({ message }) => message), ["wLib shows English the next time it starts."]);
});

test("a choice that cannot be saved keeps the language", async () => {
  saves = { success: false, error: "database is locked" };
  showLanguageNotice();
  const shown = notice()!;
  dismissToast(shown.id);
  shown.action!.run();
  await settled();
  assert.equal(loaded, 0);
  assert.deepEqual(events, []);
  assert.deepEqual(toasts.map(({ type, message }) => [type, message]), [["error", "Could not change the language: database is locked"]]);
});
