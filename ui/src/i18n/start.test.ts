// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { beforeEach, test } from "node:test";
import { parse as parseVue } from "@vue/compiler-sfc";
import ts from "typescript";
import { pageLanguage, t, useLanguage } from "./index.ts";
import { startLanguage, type StartSources } from "./start.ts";

const reports: string[] = [];
const sources = (changes: Partial<StartSources> = {}): StartSources => ({
  own: (code) => (code === "de" ? Promise.resolve({ "stats.title": "Statistik" }) : null),
  tried: () => Promise.resolve({ "stats.title": "Zahlen" }),
  report: (error) => reports.push(String(error)),
  ...changes,
});
beforeEach(() => { useLanguage("en", {}, []); reports.length = 0; });

test("an address without a language is an English page and loads nothing", async () => {
  const never = () => { throw new Error("nothing may load"); };
  for (const search of ["", "?build=1.0&gamingMode=1", "?lang=", "?lang=..%2Fde", "?lang=<b>", "?lang=en"]) {
    assert.equal(await startLanguage(search, sources({ own: never, tried: never })), "en", search);
    assert.equal(t("stats.title"), "Stats");
  }
  assert.deepEqual(reports, []);
});

test("a language of wLib", async () => {
  assert.equal(await startLanguage("?build=1.0&lang=de", sources()), "de");
  assert.deepEqual([pageLanguage(), t("stats.title")], ["de", "Statistik"]);
});

test("without its texts the page starts in English and says so in the log", async () => {
  assert.equal(await startLanguage("?lang=fr", sources()), "en");
  assert.equal(await startLanguage("?lang=de", sources({ own: () => Promise.reject(new Error("no such file")) })), "en");
  assert.equal(pageLanguage(), "en");
  assert.equal(reports.length, 2);
  assert.match(reports[1] ?? "", /no such file/);
});

test("the texts of a tried file come from the backend", async () => {
  assert.equal(await startLanguage("?lang=tr&langFile=1", sources()), "tr");
  assert.equal(t("stats.title"), "Zahlen");
  // A copy of the English file.
  assert.equal(await startLanguage("?langFile=1", sources()), "en");
  assert.equal(t("stats.title"), "Zahlen");
});

test("without an answer of the backend the page starts with the texts of wLib", async () => {
  const silent = sources({ tried: () => new Promise(() => {}), waitMs: 10 });
  assert.equal(await startLanguage("?lang=de&langFile=1", silent), "de");
  assert.equal(t("stats.title"), "Statistik");
  assert.match(reports[0] ?? "", /in time/);
  assert.equal(await startLanguage("?lang=tr&langFile=1", sources({ tried: () => Promise.reject(new Error("x")) })), "en");
});

// --- code that runs before the texts --------------------------------------------

const READERS = new Set(["t", "tCount", "tCountPlain", "rawText", "searchWords"]);
type ReadSource = (path: string) => string | null;
/** Calls that read a text in the modules that `entry` imports itself, which run before the language is known. */
const earlyReads = (entry: string, read: ReadSource): string[] => {
  const found: string[] = [], seen = new Set<string>(), wait = [entry];
  for (let path = wait.pop(); path; path = wait.pop()) {
    if (seen.has(path) || path.endsWith("/i18n/index.ts")) continue;
    seen.add(path);
    let code = read(path) ?? "";
    if (path.endsWith(".vue")) { const { descriptor } = parseVue(code); code = `${descriptor.script?.content ?? ""}\n${descriptor.scriptSetup?.content ?? ""}`; }
    const file = ts.createSourceFile(path, code, ts.ScriptTarget.Latest, true);
    const visit = (node: ts.Node): void => {
      if (ts.isCallExpression(node) && ts.isIdentifier(node.expression) && READERS.has(node.expression.text)) found.push(`${path}: ${node.getText()}`);
      ts.forEachChild(node, visit);
    };
    visit(file);
    for (const item of file.statements) {
      if (!(ts.isImportDeclaration(item) && !item.importClause?.isTypeOnly) && !(ts.isExportDeclaration(item) && item.moduleSpecifier && !item.isTypeOnly)) continue;
      const from = (item.moduleSpecifier as ts.StringLiteral).text;
      if (!from.startsWith(".") || /\.(css|json)$/.test(from)) continue;
      const base = new URL(from, `file://${path}`).pathname;
      const next = [base, `${base}.ts`, `${base}.vue`, `${base}/index.ts`].find((name) => /\.(ts|vue)$/.test(name) && read(name) !== null);
      if (!next) throw new Error(`${path} imports ${from}, which is not there`);
      wait.push(next);
    }
  }
  return found;
};

test("no module that main.ts imports itself reads a text", () => {
  const root = new URL("../", import.meta.url);
  const inSource: ReadSource = (path) => { const url = new URL(`.${path}`, root); return existsSync(url) ? readFileSync(url, "utf8") : null; };
  assert.deepEqual(earlyReads("/main.ts", inSource), [], "The language is not known yet there, see docs/localization.md");
});

test("the test above finds a text that is read too early", () => {
  const files: Record<string, string> = {
    "/main.ts": 'import { a } from "./a"; import type { Late } from "./late"; import("./app");',
    "/a.ts": 'export { b } from "./b.ts"; const format = (part: string) => part;',
    "/b.ts": 'import { t } from "./i18n"; export const b = t("stats.title");',
    "/late.ts": 'export const late = t("late");',
    "/app.ts": 'export const app = t("app");',
    "/i18n/index.ts": "export const t = (name: string) => rawText(name);",
  };
  assert.deepEqual(earlyReads("/main.ts", (path) => files[path] ?? null), ['/b.ts: t("stats.title")']);
});
