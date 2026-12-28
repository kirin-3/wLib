// SPDX-License-Identifier: GPL-3.0-or-later
// The text of these files was moved to locales/en.json and stays there
// (docs/localization.md, "Move the text of a file"). Names of texts are checked by
// `npm run typecheck`; Python and unused texts by tests/test_moved_text.py.
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";
import { parse as parseVue } from "@vue/compiler-sfc";
import ts from "typescript";

const root = new URL("../", import.meta.url);
// Add a file here when its text moves.
const MOVED = [
  "views/StatsView.vue",
  ...readdirSync(new URL("components/stats/", root)).filter((name) => /\.(vue|ts)$/.test(name) && !name.includes(".test.")).map((name) => `components/stats/${name}`),
  "components/settings/LanguageSettings.vue",
  "utils/playStats.ts",
  "composables/useStatsEnabled.ts",
];
// Names that no language translates.
const NAMES = ["wLib", "F95Zone", "LewdCorner", "DLsite", "Steam", "itch.io", "Patreon", "Discord", "GitHub"];
const TEXT_ATTRIBUTES = new Set(["title", "label", "placeholder", "alt", "help", "note", "aria-label", "aria-description", "aria-roledescription", "aria-valuetext"]);
const TEXT_FIELDS = new Set([...TEXT_ATTRIBUTES, "message", "text", "confirmLabel", "cancelLabel", "ariaLabel", "description", "heading"]);

const withoutNames = (text: string) => NAMES.reduce((rest, name) => rest.replaceAll(name, ""), text);
const hasLetters = (text: string) => /\p{L}/u.test(withoutNames(text));
/** A sentence or label: a capital letter first and a space. */
const looksLikeText = (text: string) => /^\s*(\p{Lu}|wLib)/u.test(text) && /\p{L}\S* +\S/u.test(text);

// --- script code --------------------------------------------------------------

/** An error for developers, or the log. */
const forDevelopers = (node: ts.Node): boolean => {
  for (let at: ts.Node | undefined = node; at; at = at.parent) {
    if (ts.isCallExpression(at) && /^console\./.test(at.expression.getText())) return true;
    if (ts.isNewExpression(at) && at.expression.getText() === "Error") return true;
    if (ts.isImportDeclaration(at) || ts.isTypeNode(at)) return true;
    // t("name") and the options of formatDate have no text.
    if (ts.isStatement(at)) return false;
  }
  return false;
};
const fieldOf = (node: ts.Node): string => {
  const { parent } = node;
  if (ts.isPropertyAssignment(parent) && parent.initializer === node) return parent.name.getText().replaceAll(/["']/g, "");
  if (ts.isConditionalExpression(parent) || ts.isParenthesizedExpression(parent) || (ts.isBinaryExpression(parent) && parent.right === node)) return fieldOf(parent);
  return "";
};

const textInCode = (code: string, field = ""): string[] => {
  const file = ts.createSourceFile("x.ts", code, ts.ScriptTarget.Latest, true);
  const lines = code.split("\n");
  const found: string[] = [];
  const visit = (node: ts.Node): void => {
    const texts = ts.isStringLiteralLike(node) ? [node.text]
      : ts.isTemplateExpression(node) ? [[node.head.text, ...node.templateSpans.map((span) => span.literal.text)].join("x")]
        : [];
    const own = field || (texts.length ? fieldOf(node) : "");
    for (const text of texts) {
      const isText = TEXT_FIELDS.has(own) ? hasLetters(text) && !/^[\w-]+(\.[\w-]+)+$/.test(text) : looksLikeText(text);
      const line = lines[file.getLineAndCharacterOfPosition(node.getStart()).line] ?? "";
      if (isText && !forDevelopers(node) && !line.includes("i18n-ignore")) found.push(node.getText());
    }
    ts.forEachChild(node, visit);
  };
  visit(file);
  return found;
};

// --- templates ----------------------------------------------------------------

interface TemplateNode {
  type: number;
  content?: string | TemplateNode;
  children?: TemplateNode[];
  branches?: TemplateNode[];
  props?: { type: number; name: string; value?: { content: string }; arg?: { content?: string }; exp?: { content?: string } }[];
}
const TEXT = 2, INTERPOLATION = 5, ATTRIBUTE = 6;

const textInTemplate = (node: TemplateNode): string[] => {
  const found: string[] = [];
  if (node.type === TEXT && hasLetters(node.content as string)) found.push((node.content as string).trim());
  if (node.type === INTERPOLATION) {
    const code = (node.content as TemplateNode).content as string;
    // What stands between {{ }} is shown, so any text in it counts.
    found.push(...textInCode(`(${code})`).concat(shownText(code)));
  }
  for (const prop of node.props ?? []) {
    if (prop.type === ATTRIBUTE) {
      if (TEXT_ATTRIBUTES.has(prop.name) && hasLetters(prop.value?.content ?? "")) found.push(`${prop.name}="${prop.value?.content ?? ""}"`);
    } else if (prop.exp?.content) {
      const name = prop.arg?.content ?? "";
      found.push(...textInCode(`(${prop.exp.content})`));
      if (TEXT_ATTRIBUTES.has(name)) found.push(...shownText(prop.exp.content));
    }
  }
  return [...new Set([...found, ...(node.children ?? []).flatMap(textInTemplate)])];
};
/** Literals that are the whole value or one side of `a ? "x" : "y"`, not arguments. */
const shownText = (code: string): string[] => {
  const file = ts.createSourceFile("x.ts", `(${code})`, ts.ScriptTarget.Latest, true);
  const found: string[] = [];
  const visit = (node: ts.Node): void => {
    if (ts.isCallExpression(node) || ts.isElementAccessExpression(node)) return;
    if (ts.isConditionalExpression(node)) { visit(node.whenTrue); visit(node.whenFalse); return; }
    if (ts.isBinaryExpression(node) && /^[=!<>]/.test(node.operatorToken.getText())) return;
    if (ts.isStringLiteralLike(node) && hasLetters(node.text)) found.push(node.getText());
    if (ts.isTemplateExpression(node) && [node.head, ...node.templateSpans.map((span) => span.literal)].some(({ text }) => hasLetters(text))) found.push(node.getText());
    ts.forEachChild(node, visit);
  };
  visit(file);
  return found;
};

const textIn = (name: string, source: string): string[] => {
  if (!name.endsWith(".vue")) return textInCode(source);
  const { descriptor } = parseVue(source);
  const template = descriptor.template?.ast as unknown as TemplateNode | undefined;
  return [...textInCode(descriptor.scriptSetup?.content ?? ""), ...textInCode(descriptor.script?.content ?? ""), ...(template ? textInTemplate(template) : [])];
};

// --- the files ----------------------------------------------------------------

for (const name of MOVED) {
  test(`${name} has no text of its own`, () => {
    assert.deepEqual(textIn(name, readFileSync(new URL(name, root), "utf8")), [], `Put this text into locales/en.json and read it with t(), see docs/localization.md`);
  });
}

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
  ["a field of a dialog", page("<p />", 'confirm({ title: "Delete", confirmLabel: ok ? "Yes" : t("stats.title") });'), true],
  ["a text from locales", page("<p :title=\"t('stats.title')\">{{ t('stats.title') }}</p>"), false],
  ["the name of a site", page('<a title="F95Zone">F95Zone</a>'), false],
  ["numbers and marks", page("<p>· {{ count }} %</p>"), false],
  ["classes and keys", page('<p class="Some class" :class="open ? \'is-open\' : \'\'" data-testid="x y" @keydown="on(\'ArrowLeft\')" />'), false],
  ["a name that is put together", page("<p />", "const key = `Arrow${side}`;"), false],
  ["a comparison", page("<p>{{ kind === 'month' ? a : b }}</p>"), false],
  ["the log and errors", page("<p />", 'console.error("Could not load it", error); throw new Error("No such day");'), false],
  ["a marked line", page("<p />", 'const tool = "Some Tool"; // i18n-ignore: a name'), false],
  ["a field with a name of a text", page("<p />", 'const row = { label: "stats.title" };'), false],
];
for (const [what, source, wrong] of SAMPLES) {
  test(`${wrong ? "finds" : "allows"} ${what}`, () => assert.equal(textIn("x.vue", source).length > 0, wrong, textIn("x.vue", source).join()));
}
