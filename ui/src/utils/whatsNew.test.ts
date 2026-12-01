// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";

import { decideWhatsNew } from "./whatsNew.ts";

const NOTED = ["1.0.0", "1.1.0", "1.2.0"];

test("fresh install records the version and shows no toast", () => {
  assert.deepEqual(
    decideWhatsNew({ running: "v1.1.0", notedVersions: NOTED, seen: "", onboardingFinishedAtStart: false }),
    { show: false, version: "1.1.0", record: "1.1.0" },
  );
});

test("first version with the feature shows the toast to a set-up user", () => {
  assert.deepEqual(
    decideWhatsNew({ running: "v1.1.0", notedVersions: NOTED, seen: "", onboardingFinishedAtStart: true }),
    { show: true, version: "1.1.0", record: "1.1.0" },
  );
});

test("update from a seen version shows the toast", () => {
  assert.deepEqual(
    decideWhatsNew({ running: "v1.1.0", notedVersions: NOTED, seen: "1.0.0", onboardingFinishedAtStart: true }),
    { show: true, version: "1.1.0", record: "1.1.0" },
  );
});

test("second start of the same version shows nothing and saves nothing", () => {
  assert.deepEqual(
    decideWhatsNew({ running: "v1.1.0", notedVersions: NOTED, seen: "1.1.0", onboardingFinishedAtStart: true }),
    { show: false, version: "1.1.0", record: "" },
  );
  assert.equal(
    decideWhatsNew({ running: "1.1.0", notedVersions: NOTED, seen: "v1.1.0", onboardingFinishedAtStart: false }).show,
    false,
  );
});

test("patch without notes shows nothing but records the version", () => {
  assert.deepEqual(
    decideWhatsNew({ running: "v1.1.1", notedVersions: NOTED, seen: "1.1.0", onboardingFinishedAtStart: true }),
    { show: false, version: "1.1.1", record: "1.1.1" },
  );
});

test("skipped versions still show the toast for the running version", () => {
  assert.deepEqual(
    decideWhatsNew({ running: "v1.2.0", notedVersions: NOTED, seen: "1.0.0", onboardingFinishedAtStart: true }),
    { show: true, version: "1.2.0", record: "1.2.0" },
  );
});

test("an older running version than the seen one shows nothing", () => {
  assert.deepEqual(
    decideWhatsNew({ running: "v1.1.0", notedVersions: NOTED, seen: "1.2.0", onboardingFinishedAtStart: true }),
    { show: false, version: "1.1.0", record: "" },
  );
});

test("no running version does nothing", () => {
  assert.deepEqual(
    decideWhatsNew({ running: "", notedVersions: NOTED, seen: "", onboardingFinishedAtStart: true }),
    { show: false, version: "", record: "" },
  );
});
