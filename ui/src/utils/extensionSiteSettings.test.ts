// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
  EXTENSION_HIDDEN_GROUND, EXTENSION_ICON_GUIDE, EXTENSION_MARK_GROUND, EXTENSION_SITE_SWITCHES,
} from "./extensionSiteSettings.ts";
import { PLAY_STATUS_LABELS } from "./playStatus.ts";

const extension = (file: string) => readFileSync(new URL(`../../../extension/${file}`, import.meta.url), "utf8");
/** `[attributes, label]` of each switch of the extension settings. */
const switches = [...extension("options.html").matchAll(/<label\b[^>]*>\s*<input\b([^>]*\btype="checkbox"[^>]*)>([^<]+)<\/label>/g)]
  .map(([, attributes, name]) => [attributes!, name!.trim()] as const);

test("the guide lists the extension's switches in options page order", () => {
  const sites = switches.filter(([attributes]) => !attributes.includes("data-page-setting"));
  assert.deepEqual(EXTENSION_SITE_SWITCHES.map(({ name }) => name), sites.map(([, name]) => name));
});

test("the guide explains every icon switch and every icon of the extension", () => {
  const icons = switches.flatMap(([attributes, name]) => {
    const setting = /data-page-setting="(icon[A-Z]\w*)"/.exec(attributes)?.[1];
    return setting ? [{ setting, name }] : [];
  });
  assert.equal(icons.length, 4);
  assert.deepEqual(EXTENSION_ICON_GUIDE.map(({ setting, name }) => ({ setting, name })), icons);
  assert.ok(EXTENSION_ICON_GUIDE.every(({ description }) => description));

  const marks = EXTENSION_ICON_GUIDE.flatMap((entry) => entry.marks);
  const table = /const ICONS = \{([\s\S]*?)\n {4}\};/.exec(extension("page-marks.js"))![1]!;
  const drawn = [...table.matchAll(/^ {8}'?([\w-]+)'?:/gm)].map(([, name]) => name!);
  assert.deepEqual(marks.map(({ mark }) => mark).sort(), drawn.sort());
  // The statuses have the names of the app, and only "Not started" has no icon of its own.
  const labels = Object.values(PLAY_STATUS_LABELS).filter((label) => label !== "Not started");
  assert.deepEqual(EXTENSION_ICON_GUIDE[1]!.marks.map(({ label }) => label), [...labels, "Your own status"]);
});

test("the icons in the guide have the extension's colors", () => {
  const css = extension("content.css");
  const colors = new Map([...css.matchAll(/((?:\.wlib-mark--[\w-]+,?\s*)+)\{ color: (#\w+); \}/g)]
    .flatMap(([, names, color]) => [...names!.matchAll(/--([\w-]+)/g)].map(([, name]) => [name!, color!] as const)));
  for (const { mark, color } of EXTENSION_ICON_GUIDE.flatMap((entry) => entry.marks)) {
    if (mark !== "hidden") assert.equal(color, colors.get(mark), mark);
  }
  assert.match(css, new RegExp(`\\.wlib-mark \\{[^}]*background: ${EXTENSION_MARK_GROUND};`));
  assert.match(css, new RegExp(`\\.wlib-mark--hidden \\{[^}]*background: ${EXTENSION_HIDDEN_GROUND};[^}]*color: #fff;`));
});
