// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { compareVersions, hasNewerVersion, sameVersion } from "./versionOrder.ts";

const fixture = new URL("../../../tests/fixtures/version_order_cases.json", import.meta.url);
const cases = JSON.parse(readFileSync(fixture, "utf8")) as {
  same_version: [string, string, boolean][];
  compare_versions: [string, string, -1 | 0 | 1 | null][];
  has_update: [string, string, string, boolean][];
};

for (const [a, b, expected] of cases.same_version) {
  test(`sameVersion compares "${a}" with "${b}"`, () => {
    assert.equal(sameVersion(a, b), expected);
  });
}

for (const [a, b, expected] of cases.compare_versions) {
  test(`compareVersions orders "${a}" and "${b}"`, () => {
    assert.equal(compareVersions(a, b), expected);
    // The other way around; `&&` keeps 0 and null as they are.
    assert.equal(compareVersions(b, a), expected && -expected);
  });
}

for (const [installed, latest, skipped, expected] of cases.has_update) {
  test(`hasNewerVersion goes from "${installed}" to "${latest}" with "${skipped}" skipped`, () => {
    assert.equal(hasNewerVersion(installed, latest, skipped), expected);
  });
}
