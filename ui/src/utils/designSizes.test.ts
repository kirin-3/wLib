// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

// The text sizes and corner sizes of the design system (DESIGN.md, "Typography" and "Shapes"). A new size
// belongs in DESIGN.md first. Before that, use the nearest one here.
const TEXT_SIZES = [0.75, 0.8125, 0.875, 1, 1.125, 1.25, 1.5, 1.875];
/** Only for a count in a small round badge. */
const COUNT_BADGE_SIZE = 0.6875;
const COUNT_BADGE = /count|editor-tab-badge/;
const CORNERS = [0.25, 0.375, 0.5, 0.625, 0.75, 1];
const ROUND = "9999px";
/** Tailwind classes with a size that is not on the lists. */
const TAILWIND_TEXT = /(?<![\w-])text-[4-9]xl(?![\w-])/g;
const TAILWIND_CORNERS = /(?<![\w-])rounded(?:-(?:tl|tr|bl|br|t|b|l|r|s|e|ss|se|es|ee))?-(?:xs|3xl|4xl)(?![\w-])/g;
/** The initials on a cover grow with the cover, so they are art, not text. */
const EXCEPTIONS = ["components/CoverPlaceholder.vue: clamp(0.75rem, 22cqmin, 3rem)"];

const SRC_DIR = join(dirname(fileURLToPath(import.meta.url)), "..");

function styledFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return styledFiles(path);
    return /\.(vue|css)$/.test(name) ? [path] : [];
  });
}

/** True when each size in a CSS value is on the list, or relative to the text around it. */
export function allowedValue(value: string, sizes: readonly number[]): boolean {
  const text = value.replace(/!important/g, "").trim();
  if (/^(inherit|initial|unset|var\(--[\w-]+\))$/.test(text)) return true;
  // A border width inside calc() moves a corner inward; it is not a size of its own.
  const lengths = text.replace(/^calc\((.+?) - 1px\)$/, "$1").split(/[\s/]+(?![^(]*\))/);
  return lengths.every((part) => {
    const length = part.replace(/^calc\((.+?) - 1px\)$/, "$1");
    if (length === "0" || length === ROUND || length === "50%") return true;
    const match = /^(\d*\.?\d+)(rem|em)$/.exec(length);
    return !!match && (match[2] === "em" || sizes.includes(Number(match[1])));
  });
}

/** The selector of the rule that holds the character at `index`. */
function selectorAt(source: string, index: number): string {
  const open = source.lastIndexOf("{", index);
  const start = Math.max(source.lastIndexOf("}", open), source.lastIndexOf(";", open), source.lastIndexOf("*/", open), source.lastIndexOf(">", open - 1));
  return source.slice(start + 1, open).trim();
}

function offenders(): string[] {
  const files = styledFiles(SRC_DIR);
  assert.ok(files.length > 50, "expected to find the Vue components and the style sheet");
  const found: string[] = [];
  for (const file of files) {
    const source = readFileSync(file, "utf8");
    const name = relative(SRC_DIR, file).replaceAll("\\", "/");
    const add = (index: number, value: string) => {
      if (!EXCEPTIONS.includes(`${name}: ${value}`)) found.push(`${name}:${source.slice(0, index).split("\n").length} ${value}`);
    };
    for (const match of source.matchAll(/(?<![\w-])font-size:\s*([^;}"]+)/g)) {
      const value = match[1]!.trim();
      const badge = COUNT_BADGE.test(selectorAt(source, match.index));
      if (!allowedValue(value, badge ? [...TEXT_SIZES, COUNT_BADGE_SIZE] : TEXT_SIZES)) add(match.index, value);
    }
    for (const match of source.matchAll(/(?<![\w-])border-(?:(?:top|bottom)-(?:left|right)-|(?:start|end)-(?:start|end)-)?radius:\s*([^;}"]+)/g))
      if (!allowedValue(match[1]!, CORNERS)) add(match.index, match[1]!.trim());
    for (const match of source.matchAll(/(?<![\w-])(text|rounded(?:-[a-z]{1,2})?)-\[(?:length:)?([\d.][^\]]*)\]/g))
      if (!allowedValue(match[2]!, match[1] === "text" ? TEXT_SIZES : CORNERS)) add(match.index, match[0]);
    for (const pattern of [TAILWIND_TEXT, TAILWIND_CORNERS])
      for (const match of source.matchAll(pattern)) add(match.index, match[0]);
  }
  return found;
}

test("allowedValue takes listed, relative and empty sizes", () => {
  for (const value of ["0.75rem", ".75rem", "0.85em", "inherit", "var(--size)", "1rem !important"]) assert.ok(allowedValue(value, TEXT_SIZES), value);
  for (const value of ["0.7rem", "12px", "1.1rem", "calc(0.7rem - 1px)", "clamp(1rem, 2vw, 2rem)"]) assert.ok(!allowedValue(value, TEXT_SIZES), value);
  for (const value of ["0 0 0.75rem 0.75rem", "9999px 0 0 9999px", "50%", "calc(0.75rem - 1px) calc(0.75rem - 1px) 0 0"]) assert.ok(allowedValue(value, CORNERS), value);
  for (const value of ["0.3rem", "4px", "0 0.45rem"]) assert.ok(!allowedValue(value, CORNERS), value);
});

test("every text size and corner size is on the design lists", () => {
  assert.deepEqual(offenders(), []);
});
