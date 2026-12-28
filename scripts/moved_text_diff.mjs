// SPDX-License-Identifier: GPL-3.0-or-later
// Lists each text that the page's files had in their code before a commit and that is
// no text of locales/en.json now. Values are compared by their position. What is left
// is a sentence that was built from pieces, a name, or a mistake. A helper for moving
// the text of the page (docs/localization.md).
//
//     node --experimental-strip-types scripts/moved_text_diff.mjs [<commit>]
//
// Without a commit it compares the files of the working tree with HEAD.
import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { existsSync, readFileSync } from "node:fs";
import { textsIn } from "../ui/src/i18n/pageText.ts";

const ts = createRequire(new URL("../ui/package.json", import.meta.url))("typescript");
const root = new URL("..", import.meta.url).pathname;
const git = (...args) => execFileSync("git", args, { cwd: root, encoding: "utf8", maxBuffer: 1 << 28 });
const [commit] = process.argv.slice(2);
const before = commit ? `${commit}^` : "HEAD";
const changed = git("diff", "--name-only", "--diff-filter=MDR", before, ...(commit ? [commit] : []), "--", "ui/src").trim().split("\n")
  .filter((name) => /\.(vue|ts)$/.test(name) && !name.includes(".test.") && !name.includes("services/mock/"));

const VALUE = "\u0001";
const plain = (text) => text.replace(/<\/?[a-z][a-z0-9_]*>/g, "").replace(/\s+/g, " ").trim();
// "1 game" was often written out, and is now a form with {{count}}.
const english = Object.entries(JSON.parse(readFileSync(`${root}locales/en.json`, "utf8")))
  .flatMap(([name, text]) => (name.endsWith("_one") ? [text, text.replace("{{count}}", "1")] : [text])).map((text) => text.replace(/\{\{[a-z0-9_]+\}\}/g, VALUE));
const whole = new Set(english.map(plain));
// A text node of a template is a piece between values and marks.
const pieces = new Set(english.flatMap((text) => text.split(/\u0001|<\/?[a-z][a-z0-9_]*>/).map(plain)));

/** The text of a piece of code as a user sees it, and whether it is only a piece. */
const shown = (code) => {
  const attribute = /^[\w-]+="(.*)"$/s.exec(code);
  if (attribute) return { text: attribute[1], piece: false };
  if (!/^["'`]/.test(code)) return { text: code, piece: true };
  const node = ts.createSourceFile("x.ts", code, ts.ScriptTarget.Latest, true).statements[0].expression;
  return { text: ts.isTemplateExpression(node) ? [node.head.text, ...node.templateSpans.map((span) => span.literal.text)].join(VALUE) : node.text, piece: false };
};

let left = 0;
for (const name of changed) {
  const now = existsSync(root + name) ? new Set(textsIn(name, readFileSync(root + name, "utf8")).map(({ text }) => text)) : new Set();
  const missing = textsIn(name, git("show", `${before}:${name}`)).map(({ text }) => text).filter((code) => {
    const { text, piece } = shown(code);
    return !now.has(code) && !whole.has(plain(text)) && !(piece && pieces.has(plain(text)));
  });
  if (!missing.length) continue;
  left += missing.length;
  console.log(`${name}\n${[...new Set(missing)].map((text) => `    ${text.replace(/\s+/g, " ")}`).join("\n")}`);
}
console.log(`${left} texts of ${changed.length} files`);
