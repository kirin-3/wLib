// SPDX-License-Identifier: GPL-3.0-or-later
// The rows for the language exist only when the backend shows languages.
import assert from "node:assert/strict";
import { after, test } from "node:test";
import vue from "@vitejs/plugin-vue";
import { createServer, type Plugin } from "vite";
import { createRenderer, h, markRaw, nextTick, provide, type Component } from "vue";

interface Stub { type: string; props: Record<string, unknown>; text: string; children: Stub[]; parent: Stub | null }
const element = (type: string): Stub => markRaw({
  type, props: {}, text: "", children: [], parent: null,
  // What SettingRow and v-show ask of a real element.
  style: {}, querySelectorAll: () => [], querySelector: () => null, addEventListener() {}, removeEventListener() {}, focus() {}, matches: () => false, contains: () => false,
});
const remove = (child: Stub) => {
  if (child.parent) child.parent.children = child.parent.children.filter((node) => node !== child);
  child.parent = null;
};
const setText = (node: Stub, text: string) => { node.text = text; };
const { createApp } = createRenderer<Stub, Stub>({
  patchProp(node, key, _old, value) { node.props[key] = value; },
  insert(child, parent, anchor) {
    remove(child);
    const index = anchor ? parent.children.indexOf(anchor) : parent.children.length;
    parent.children.splice(index, 0, child);
    child.parent = parent;
  },
  remove, createElement: element,
  createText: (text) => Object.assign(element("#text"), { text }),
  createComment: () => element("#comment"),
  setText,
  setElementText(node, text) { node.children = []; setText(node, text); },
  parentNode: (node) => node.parent,
  nextSibling: (node) => node.parent?.children[node.parent.children.indexOf(node) + 1] ?? null,
});
const all = (node: Stub): Stub[] => [node, ...node.children.flatMap(all)];
const textOf = (node: Stub): string => all(node).map(({ text }) => text).join(" ").replace(/\s+/g, " ").trim();

const bridge: Record<string, () => Promise<unknown>> = {};
class Nothing {}
Object.assign(globalThis, {
  window: { pywebview: { api: bridge }, addEventListener() {}, removeEventListener() {}, dispatchEvent() {} },
  document: { activeElement: null, getElementById: () => null, body: null, addEventListener() {}, visibilityState: "visible" },
  location: { search: "", pathname: "/", hash: "#/settings" },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  Element: Nothing, SVGElement: Nothing, HTMLElement: Nothing,
});
// Client render functions, not the SSR ones that ssrLoadModule asks for.
const plugin = vue() as Plugin;
const transform = plugin.transform as { handler: (this: unknown, code: string, id: string, options?: object) => unknown };
const clientVue = {
  ...plugin,
  transform: { ...transform, handler(this: unknown, code: string, id: string, options?: object) { return transform.handler.call(this, code, id, { ...options, ssr: false }); } },
} as Plugin;
const server = await createServer({ configFile: false, plugins: [clientVue], server: { middlewareMode: true, watch: null, hmr: false }, optimizeDeps: { noDiscovery: true }, appType: "custom" });
after(() => server.close());
const { default: LanguageSettings } = await server.ssrLoadModule("/src/components/settings/LanguageSettings.vue") as { default: Component };
const { settingsVisibleRows } = await server.ssrLoadModule("/src/utils/settingsVisibility.ts") as { settingsVisibleRows: symbol };

const rowsWith = async (languages: unknown, file: unknown = null) => {
  bridge.get_settings = () => Promise.resolve({ language: "", ...(languages === undefined ? {} : { languages }) });
  bridge.get_translation_file = () => Promise.resolve({ success: true, file });
  const root = element("root");
  const app = createApp({ setup() { provide(settingsVisibleRows, { value: null }); return () => h(LanguageSettings); } });
  app.mount(root);
  for (let turn = 0; turn < 20; turn++) { await new Promise(setImmediate); await nextTick(); }
  const rows = all(root).filter((node) => "data-settings-row" in node.props);
  app.unmount();
  return rows.map((node) => ({
    id: node.props["data-settings-row"] as string, text: textOf(node), keywords: node.props["data-keywords"] as string,
    options: all(node).filter(({ type }) => type === "option").map(textOf),
  }));
};
const LANGUAGES = [{ code: "en", name: "English" }, { code: "de", name: "Deutsch" }];

test("no row while languages are hidden, so the search finds none", async () => {
  assert.deepEqual(await rowsWith([]), []);
  assert.deepEqual(await rowsWith(undefined), [], "an older backend");
});

test("both rows once languages are shown", async () => {
  const [language, file, ...more] = await rowsWith(LANGUAGES);
  assert.ok(language && file && !more.length);
  assert.deepEqual([language.id, file.id], ["appearance-language", "appearance-translation-file"]);
  assert.deepEqual(language.options, ["Same as computer", "English", "Deutsch"]);
  assert.match(file.text, /^Try a translation file .*Choose file$/);
  // Who does not read English finds the row in their own language.
  for (const word of ["language", "sprache", "dil", "idioma", "語言", "язык"]) {
    assert.equal(language.keywords.includes(word), true, word);
  }
});

test("a tried file shows what it translates and its mistakes", async () => {
  const rows = await rowsWith(LANGUAGES, {
    path: "/home/a/de.json", in_use: true, error: "There is no comma at the end of this line.", error_line: 7, language: "Deutsch",
    translated: 20, total: 180, problem_count: 51, problems: [{ line: 3, name: "stats.title", message: "The value {{x}} is missing." }, { line: 0, name: "", message: "Odd" }],
  });
  assert.match(rows[0]?.text ?? "", /The translation file below is in use/);
  const text = rows[1]?.text ?? "";
  for (const part of [
    "Choose file", "Load again", "Stop", "Line 7: There is no comma", "In use for Deutsch. It translates 20 of 180 texts.",
    "wLib could not use 51 texts:", "Line 3, stats.title: The value {{x}} is missing.", "and 49 more",
  ]) assert.ok(text.includes(part), `${part} in ${text}`);
});
