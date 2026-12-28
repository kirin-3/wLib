// SPDX-License-Identifier: GPL-3.0-or-later
// Finds text that a file of the page has in its own code, for the tests
// (movedFiles.test.ts). Not part of the app.
import { parse as parseVue } from "@vue/compiler-sfc";
import ts from "typescript";

/** Names that no language translates. */
export const NAMES = [
  "wLib",
  // Sites and stores
  "F95Zone", "LewdCorner", "DLsite", "VNDB", "Ryuugames", "Anime-Sharing", "Steam Linux Runtime", "Steam Deck", "Steam", "itch.io", "Patreon", "Discord", "GitHub", "SubscribeStar", "Ko-fi", "Gumroad", "Fanza", "FANZA", "DMM",
  // Engines
  "Ren'Py", "RPG Maker", "RPGM", "Unity", "Unreal Engine", "Godot", "Flash", "Java", "HTML", "WebGL", "Wolf RPG", "Tads", "RAGS", "QSP", "ADRIFT", "Twine", "EasyRPG", "NW.js",
  // Systems and tools
  "Windows", "Linux", "Android", "Wayland", "Xbox", "PlayStation", "Chromium", "UMU-Proton", "Proton", "Wine", "Winecfg", "Winetricks", "GameMode", "MangoHud", "Gamescope", "BepInEx", "WebEngine", "Qt",
  "F95Checker", "XLibrary", "Atlas", "Game-List", "Playnite",
  // File hosts
  "Pixeldrain", "Gofile", "Buzzheavier", "Dropbox", "Google Drive",
];
const TEXT_ATTRIBUTES = new Set(["title", "label", "placeholder", "alt", "help", "note", "aria-label", "aria-description", "aria-roledescription", "aria-valuetext", "topic"]);
/** Also what our components take: `menu-label`, `button-title`. */
const isTextAttribute = (name: string) => TEXT_ATTRIBUTES.has(name) || /-(label|title|text|note|help|hint)$/.test(name);
const TEXT_FIELDS = new Set([...TEXT_ATTRIBUTES, "message", "text", "confirmLabel", "cancelLabel", "ariaLabel", "description", "heading"]);

export interface PageText {
  /** As it is written in the code. */
  text: string;
  /** The place in the file. */
  start: number;
  end: number;
}

// "Winecfg" before "Wine".
const LONGEST_FIRST = [...NAMES].sort((a, b) => b.length - a.length);
const withoutNames = (text: string) => LONGEST_FIRST.reduce((rest, name) => rest.replaceAll(name, ""), text);
const hasLetters = (text: string) => /\p{L}/u.test(withoutNames(text));
/** A sentence or label: a capital letter first, or wLib, and a space. */
const looksLikeSentence = (text: string) => /^\s*(\p{Lu}|wLib|e\.g\. )/u.test(text) && /\p{L}\S* +\S/u.test(text) && hasLetters(text);
/** One word such as "Installed" or "Loading…". "ArrowLeft" is the name of a key. */
const looksLikeWord = (text: string) => /^\p{Lu}\p{Ll}+(-\p{L}+)*[.!?…:]?$/u.test(text) && hasLetters(text);
/** Two words in a row ("needs you"), which no key or class name has. */
const hasTwoWords = (text: string) => /(?<![\p{L}\d_-])\p{L}[\p{Ll}'’]+ \p{L}[\p{Ll}'’]*(?![\p{L}\d_-])/u.test(text) && !/[;{}<>=]|var\(|\bsolid\b/.test(text) && hasLetters(text);
const isStyle = (text: string) => /\b(color-mix|rgba?|var|calc)\(/.test(text);
/** A value and a word: `${count} games`, `by ${name}`. */
const hasWordAtValue = (parts: readonly string[]) => parts.length > 1 && /\0 \p{L}[\p{Ll}'’]+(?=[.,!?:]?$| \0)|^\p{L}[\p{Ll}'’]+:? \0(?![\p{L}\d_-])/u.test(parts.join("\0"));

// --- script code --------------------------------------------------------------

/** An error for developers, the log, or no text at all: an import or a type. The words that an
    error uses when the backend gives no reason (`result.error || "Could not save"`) are shown. */
const forDevelopers = (node: ts.Node): boolean => {
  let shown = false, inStatement = false;
  for (let at: ts.Node | undefined = node, before: ts.Node | undefined; at; before = at, at = at.parent) {
    // The reasons why a page stays loaded go to the log (core/page_unload.py).
    if (ts.isCallExpression(at) && /^(usePage(Hold|Resume)|useSettingsGroupLoad)$/.test(at.expression.getText())) return true;
    if (inStatement) continue;
    if (ts.isBinaryExpression(at) && at.right === before && /^(\|\||\?\?)$/.test(at.operatorToken.getText())) shown = true;
    if (ts.isCallExpression(at) && /^console\.\w+$/.test(at.expression.getText())) return true;
    if (ts.isNewExpression(at) && at.expression.getText() === "Error") return !shown;
    if (ts.isImportDeclaration(at) || ts.isExportDeclaration(at) || ts.isTypeNode(at)) return true;
    if (ts.isStatement(at)) inStatement = true;
  }
  return false;
};
const fieldOf = (node: ts.Node): string => {
  const { parent } = node;
  if (ts.isPropertyAssignment(parent) && parent.initializer === node) return parent.name.getText().replaceAll(/["']/g, "");
  if (ts.isConditionalExpression(parent) || ts.isParenthesizedExpression(parent) || (ts.isBinaryExpression(parent) && parent.right === node)) return fieldOf(parent);
  return "";
};

const VALUE_FIELDS = new Set(["value", "key", "code"]);
const COMPARING = new Set(["includes", "has", "startsWith", "endsWith", "indexOf", "querySelector", "querySelectorAll", "matches", "closest"]);
/** The value is only compared, or it is a key or a saved value: `kind === "Playing"`, `case "Tab":`, `["Tab", "Enter"].includes(key)`. */
const isCompared = (node: ts.Node): boolean => {
  const { parent } = node;
  // A tab has an English name as its id: `activeTab.value = "Overview"`, `selectTab("Overview")`.
  if (ts.isBinaryExpression(parent)) return /^[=!]==?$/.test(parent.operatorToken.getText()) || (parent.right === node && /Tab(\.value)?$/.test(parent.left.getText()));
  if (ts.isCallExpression(parent) && /\b(show|select)Tab$/.test(parent.expression.getText())) return true;
  if (ts.isCaseClause(parent)) return parent.expression === node;
  if (ts.isCallExpression(parent) && ts.isPropertyAccessExpression(parent.expression)) return parent.arguments.some((item) => item === node) && COMPARING.has(parent.expression.name.text);
  if (ts.isArrayLiteralExpression(parent)) return ts.isPropertyAccessExpression(parent.parent) && COMPARING.has(parent.parent.name.text);
  // A saved value or the name of a key: `{ value: "Playing", label: … }`, `{ key: "Escape" }`.
  if (ts.isPropertyAssignment(parent) && parent.initializer === node && VALUE_FIELDS.has(parent.name.getText())) return true;
  return (ts.isPropertyAssignment(parent) && parent.name === node) || ts.isElementAccessExpression(parent);
};

const IGNORE = "i18n-ignore";
/** The line of the text, or the first line of the constant that it stands in, says why it is no text. */
const isMarked = (node: ts.Node, lineAt: (position: number) => string): boolean => {
  if (lineAt(node.getStart()).includes(IGNORE)) return true;
  for (let at: ts.Node | undefined = node.parent; at; at = at.parent) if (ts.isVariableStatement(at) && lineAt(at.getStart()).includes(IGNORE)) return true;
  return false;
};

/** The fixed parts of a text; null for code that is none. */
const literalParts = (node: ts.Node): string[] | null => ts.isStringLiteralLike(node) ? [node.text]
  : ts.isTemplateExpression(node) ? [node.head.text, ...node.templateSpans.map((span) => span.literal.text)]
    : null;

const textInCode = (code: string, offset: number): PageText[] => {
  const file = ts.createSourceFile("x.ts", code, ts.ScriptTarget.Latest, true);
  const lines = code.split("\n");
  const lineAt = (position: number) => lines[file.getLineAndCharacterOfPosition(position).line] ?? "";
  const found: PageText[] = [];
  const visit = (node: ts.Node): void => {
    const parts = literalParts(node);
    if (parts) {
      // A value inside a template string stands for a word.
      const text = parts.join("x");
      const isField = TEXT_FIELDS.has(fieldOf(node)) && parts.some(hasLetters) && !/^[\w-]+(\.[\w-]+)+$/.test(text);
      const isWord = parts.length === 1 && looksLikeWord(text);
      const isText = isField || isWord || looksLikeSentence(text) || parts.some(hasTwoWords) || hasWordAtValue(parts);
      if (isText && !isStyle(text) && !isCompared(node) && !forDevelopers(node) && !isMarked(node, lineAt)) {
        found.push({ text: node.getText(), start: offset + node.getStart(), end: offset + node.getEnd() });
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(file);
  return found;
};

/** Literals that are the whole value or one side of `a ? "x" : "y"`, not arguments. */
const shownText = (code: string, offset: number): PageText[] => {
  const file = ts.createSourceFile("x.ts", code, ts.ScriptTarget.Latest, true);
  const found: PageText[] = [];
  const visit = (node: ts.Node): void => {
    if (ts.isCallExpression(node) || ts.isElementAccessExpression(node)) return;
    if (ts.isConditionalExpression(node)) { visit(node.whenTrue); visit(node.whenFalse); return; }
    if (ts.isBinaryExpression(node) && /^[=!<>]/.test(node.operatorToken.getText())) return;
    if (literalParts(node)?.some(hasLetters)) found.push({ text: node.getText(), start: offset + node.getStart(), end: offset + node.getEnd() });
    ts.forEachChild(node, visit);
  };
  visit(file);
  return found;
};

// --- templates ----------------------------------------------------------------

interface Loc { start: { offset: number }; end: { offset: number } }
interface TemplateNode {
  type: number;
  loc: Loc;
  content?: string | TemplateNode;
  children?: TemplateNode[];
  props?: { type: number; name: string; loc: Loc; value?: { content: string }; arg?: { content?: string }; exp?: { content?: string; loc: Loc } }[];
}
const TEXT = 2, INTERPOLATION = 5, ATTRIBUTE = 6;

const textInTemplate = (node: TemplateNode): PageText[] => {
  const found: PageText[] = [];
  const place = ({ start, end }: Loc) => ({ start: start.offset, end: end.offset });
  // Brackets around an expression: `{ a: "x" }` is an object there, not a block.
  const inBrackets = (code: string, loc: Loc) => [`(${code})`, loc.start.offset - 1] as const;
  if (node.type === TEXT && hasLetters(node.content as string)) found.push({ text: (node.content as string).trim(), ...place(node.loc) });
  if (node.type === INTERPOLATION) {
    const { content, loc } = node.content as TemplateNode & { content: string };
    // What stands between {{ }} is shown, so any text in it counts.
    found.push(...textInCode(...inBrackets(content, loc)), ...shownText(...inBrackets(content, loc)));
  }
  for (const prop of node.props ?? []) {
    if (prop.type === ATTRIBUTE) {
      const text = prop.value?.content ?? "";
      if (isTextAttribute(prop.name) ? hasLetters(text) : looksLikeSentence(text) && !/^(class|style|d|data-.*|content)$/.test(prop.name)) found.push({ text: `${prop.name}="${text}"`, ...place(prop.loc) });
    } else if (prop.exp?.content && !/^(class|style|key|id|data-.*)$/.test(prop.arg?.content ?? "")) {
      found.push(...textInCode(...inBrackets(prop.exp.content, prop.exp.loc)));
      if (isTextAttribute(prop.arg?.content ?? "")) found.push(...shownText(...inBrackets(prop.exp.content, prop.exp.loc)));
    }
  }
  return [...found, ...(node.children ?? []).flatMap(textInTemplate)];
};

/** The texts in the code of one file, in its order. `name` ends with .vue or .ts. */
export const textsIn = (name: string, source: string): PageText[] => {
  const all: PageText[] = [];
  if (!name.endsWith(".vue")) all.push(...textInCode(source, 0));
  else {
    const { descriptor } = parseVue(source, { sourceMap: false });
    for (const script of [descriptor.script, descriptor.scriptSetup]) if (script) all.push(...textInCode(script.content, script.loc.start.offset));
    if (descriptor.template?.ast) all.push(...textInTemplate(descriptor.template.ast as unknown as TemplateNode));
  }
  return [...new Map(all.map((item) => [`${item.start}-${item.end}`, item])).values()].sort((a, b) => a.start - b.start);
};
