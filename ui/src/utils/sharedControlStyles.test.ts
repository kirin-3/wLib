// SPDX-License-Identifier: GPL-3.0-or-later
// A scoped style does not reach a child component. A child of a dialog that borrows the
// dialog's own button or field class therefore has no border and no fill. A component
// may use such a class only when its own <style> defines it; the shared classes
// (.ui-card-btn, .settings-input) come from style.css and work everywhere.
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const LOCAL_CLASSES = ["modal-btn", "modal-input", "modal-label", "tools-btn", "saves-btn", "fs-btn", "gs-btn", "ts-btn", "plugins-btn"];
const root = fileURLToPath(new URL("../components", import.meta.url));

test("a component that uses a local button or field class also styles it", () => {
  const missing: string[] = [];
  for (const file of readdirSync(root, { recursive: true, encoding: "utf8" }).filter((name) => name.endsWith(".vue"))) {
    const source = readFileSync(join(root, file), "utf8");
    const styleAt = source.lastIndexOf("<style");
    const markup = styleAt < 0 ? source : source.slice(0, styleAt);
    const style = styleAt < 0 ? "" : source.slice(styleAt);
    for (const name of LOCAL_CLASSES) {
      if (new RegExp(`["' ]${name}["' ]`).test(markup) && !new RegExp(`\\.${name}[^\\w-]`).test(style)) missing.push(`${file}: ${name}`);
    }
  }
  assert.deepEqual(missing, []);
});
