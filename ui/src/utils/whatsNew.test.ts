// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";

import { decideStyleNotice, decideWhatsNew, NEW_STYLE_VERSION } from "./whatsNew.ts";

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

test("the notice about the New style shows once, after the update that brought it", () => {
  const start = { running: "v2.1.0", seen: "2.0.0", onboardingFinishedAtStart: true, styleChosen: false };
  assert.equal(NEW_STYLE_VERSION, "2.1.0");
  assert.equal(decideStyleNotice(start), true);
  assert.equal(decideStyleNotice({ ...start, running: "v2.3.1" }), true, "the user skipped versions");
  assert.equal(decideStyleNotice({ ...start, seen: "" }), true, "the last version did not record itself");
  assert.equal(decideStyleNotice({ ...start, seen: "2.1.0" }), false, "second start");
  assert.equal(decideStyleNotice({ ...start, running: "v2.2.0", seen: "2.1.0" }), false, "a later update");
  assert.equal(decideStyleNotice({ ...start, seen: "", onboardingFinishedAtStart: false }), false, "fresh install");
  assert.equal(decideStyleNotice({ ...start, styleChosen: true }), false, "the style was picked already");
  assert.equal(decideStyleNotice({ ...start, running: "v2.0.1" }), false, "a version without the New style");
  assert.equal(decideStyleNotice({ ...start, running: "" }), false);
});
