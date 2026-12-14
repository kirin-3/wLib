// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

// A backdrop filter makes the page blur everything behind the element on each
// frame. Over animated covers, and in software rendering, that costs a full
// blur pass per frame. Dialogs use a solid scrim and toasts a solid background.
const SRC_DIR = join(dirname(fileURLToPath(import.meta.url)), "..");
const BLUR_PATTERN = /backdrop-blur|backdrop-filter/;

function vueFiles(dir: string): string[] {
  const found: string[] = [];
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) {
      found.push(...vueFiles(path));
    } else if (name.endsWith(".vue")) {
      found.push(path);
    }
  }
  return found;
}

test("no component uses a backdrop blur or backdrop filter", () => {
  const files = vueFiles(SRC_DIR);
  assert.ok(files.length > 20, "expected to find the Vue components");
  const offenders: string[] = [];
  for (const file of files) {
    const lines = readFileSync(file, "utf8").split("\n");
    lines.forEach((line, index) => {
      if (BLUR_PATTERN.test(line)) {
        offenders.push(`${relative(SRC_DIR, file)}:${index + 1}`);
      }
    });
  }
  assert.deepEqual(offenders, []);
});
