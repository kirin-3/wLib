// SPDX-License-Identifier: GPL-3.0-or-later
// The fix that wLib runs before the scripts of a game that compares NW.js
// versions as text (core/runner_nwjs_version.js).
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const FIX = readFileSync(new URL("../../../core/runner_nwjs_version.js", import.meta.url), "utf8");

function versionsAfterFix(version: string, enabled = true) {
  const process = { env: enabled ? { WLIB_NWJS_VERSION_FIX: "1" } : {} };
  const versions = { nw: version, "node-webkit": version, chromium: "160.0.0.0" };
  Object.defineProperty(process, "versions", { value: versions, writable: false, configurable: true, enumerable: true });
  vm.runInNewContext(FIX, { process });
  return (process as unknown as { versions: typeof versions }).versions;
}

test("versions from 0.100 pass a text comparison", () => {
  for (const version of ["0.100.0", "0.112.0", "0.123.0", "0.129.9"]) {
    const versions = versionsAfterFix(version);
    assert.ok(versions["node-webkit"] >= "0.13.0", version);
    assert.equal(versions.nw, version);
    assert.equal(versions.chromium, "160.0.0.0");
  }
});

test("versions that compare correctly stay as they are", () => {
  for (const version of ["0.12.3", "0.13.0", "0.31.0", "0.99.1", "0.130.0"]) {
    assert.equal(versionsAfterFix(version)["node-webkit"], version);
  }
});

test("other games see the real version", () => {
  assert.equal(versionsAfterFix("0.123.0", false)["node-webkit"], "0.123.0");
});

test("a page without Node is left alone", () => {
  assert.doesNotThrow(() => vm.runInNewContext(FIX, {}));
});
