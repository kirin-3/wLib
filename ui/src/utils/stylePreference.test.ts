// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { normalizeStylePreference } from "./stylePreference.ts";

const read = (name: string) => readFileSync(new URL(`../${name}`, import.meta.url), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
const classic = read("style.css");
const ink = read("styleInk.css");
const declared = (css: string) => new Set([...css.matchAll(/(?<=[{;]\s*)(--[\w-]+)\s*:/g)].map((match) => match[1]!));

/** The hex values of one block, by variable name. */
function colors(css: string, selector: string): Record<string, string> {
  const start = css.indexOf(`${selector} {`);
  assert.ok(start >= 0, selector);
  const block = css.slice(start, css.indexOf("}", start));
  return Object.fromEntries([...block.matchAll(/(--[\w-]+):\s*(#[0-9a-f]{6})\s*;/g)].map((match) => [match[1]!, match[2]!]));
}

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
const contrast = (a: string, b: string) => {
  const [low, high] = [luminance(a), luminance(b)].sort((x, y) => x - y) as [number, number];
  return (high + 0.05) / (low + 0.05);
};

test("normalizeStylePreference: Classic only when it was chosen", () => {
  assert.equal(normalizeStylePreference("classic"), "classic");
  for (const value of [null, undefined, "", "ink", "retro"]) assert.equal(normalizeStylePreference(value), "ink");
});

test("the New style only changes variables that exist", () => {
  // Optional ones: a component reads them with a fallback, or only in the New style, so Classic does not set them.
  const optional = /^--(?:button-(?:weight|hover-border|hover-text)|segment-selected-(?:bg|text|border)|logo-(?:a|b)|radius-(?:sm|md|lg|xl|2xl))$/;
  const known = declared(classic);
  assert.deepEqual([...declared(ink)].filter((name) => !known.has(name) && !optional.test(name)), []);
});

test("the New style stays weaker than an accent preset and a user's own :root rule", () => {
  for (const match of ink.matchAll(/([^{}]+)\{/g)) {
    const selector = match[1]!.trim();
    if (!selector.startsWith("@")) assert.match(selector, /^(?::root:where\(\[data-style="ink"\]\)|\.light:where\(\[data-style="ink"\]\)|:where\(\[data-style="ink"\]\) \S)/);
  }
  assert.doesNotMatch(ink, /!important/);
});

for (const [theme, selector] of [["dark", ':root:where([data-style="ink"])'], ["light", '.light:where([data-style="ink"])']] as const)
  test(`the New style is readable in the ${theme} theme`, () => {
    const color = colors(ink, selector);
    const get = (name: string) => {
      const value = color[name];
      assert.ok(value, `${theme} ${name}`);
      return value;
    };
    const check = (front: string, back: string, least: number) => {
      const value = contrast(get(front), get(back));
      assert.ok(value >= least, `${theme}: ${front} on ${back} is ${value.toFixed(2)}:1, needs ${least}:1`);
    };
    const fills = ["--bg-base", "--bg-surface", "--bg-raised", "--bg-overlay", "--bg-inset"];
    for (const fill of fills) {
      for (const text of ["--text-primary", "--text-secondary", "--text-muted", "--text-placeholder"]) check(text, fill, 4.5);
      for (const mark of ["--border-control", "--brand", "--toggle-off", "--toggle-active"]) check(mark, fill, 3);
    }
    for (const fill of fills.slice(0, 2)) check("--brand", fill, 4.5);
    check("--on-brand", "--brand", 4.5);
    check("--on-play", "--play", 4.5);
    check("--selected-text", "--selected-bg", 4.5);
    check("--button-hover-text", "--button-hover-bg", 4.5);
    check("--stats-ink-low", "--stats-1", 4.5);
    check("--stats-ink-low", "--stats-2", 4.5);
    check("--stats-ink-high", "--stats-3", 4.5);
    check("--stats-ink-high", "--stats-4", 4.5);
  });
