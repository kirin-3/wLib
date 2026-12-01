// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";

import { buildReleaseEntries, parseReleaseNotes, versionFromNotesPath } from "./releaseNotes.ts";

const FILE = `---
date: 2026-12-15
---

## New

### Discover tab
- Browse the catalog.

## Highlights
- dropped

## Fixes
- **Sync:** fixed.

## Updating
- Carries over.
`;

const note = (version: string, date: string) => ({
  version,
  raw: `---\ndate: ${date}\n---\n\n## New\n- In ${version}.\n`,
});

test("parseReleaseNotes reads the date and the known sections in order", () => {
  const parsed = parseReleaseNotes(FILE);
  assert.equal(parsed.date, "2026-12-15");
  assert.deepEqual(
    parsed.sections.map((s) => s.name),
    ["New", "Fixes", "Updating"],
  );
  assert.equal(parsed.sections[0]?.markdown, "### Discover tab\n- Browse the catalog.");
  assert.equal(parsed.sections[1]?.markdown, "- **Sync:** fixed.");
});

test("parseReleaseNotes reads a GitHub notes part with no front matter", () => {
  const parsed = parseReleaseNotes("## New\n- One.\r\n\r\n## Performance\n- Fast.");
  assert.equal(parsed.date, "");
  assert.deepEqual(
    parsed.sections.map((s) => [s.name, s.markdown]),
    [
      ["New", "- One."],
      ["Performance", "- Fast."],
    ],
  );
});

test("parseReleaseNotes drops empty sections", () => {
  assert.deepEqual(parseReleaseNotes("## New\n\n## Fixes\n- x").sections.map((s) => s.name), ["Fixes"]);
});

test("versionFromNotesPath takes the file name", () => {
  assert.equal(versionFromNotesPath("/home/x/release-notes/1.1.0.md"), "1.1.0");
  assert.equal(versionFromNotesPath("../release-notes/0.4.10.md"), "0.4.10");
});

test("buildReleaseEntries sorts newest first and marks the installed version", () => {
  const entries = buildReleaseEntries(
    [note("0.4.9", "2026-11-23"), note("1.0.0", "2026-11-27"), note("0.4.10", "2026-11-25")],
    [],
    "v1.0.0",
  );
  assert.deepEqual(
    entries.map((e) => [e.version, e.status]),
    [
      ["1.0.0", "installed"],
      ["0.4.10", "older"],
      ["0.4.9", "older"],
    ],
  );
  assert.equal(entries[0]?.date, "2026-11-27");
  assert.equal(entries[0]?.url, "https://github.com/kirin-3/wLib/releases/tag/v1.0.0");
});

test("buildReleaseEntries adds newer GitHub releases as not installed", () => {
  const entries = buildReleaseEntries(
    [note("1.0.0", "2026-11-27")],
    [
      { version: "v1.2.0", date: "2027-01-20", url: "https://example.com/1.2.0", notes: "## New\n- Two." },
      { version: "v1.1.0", date: "2027-01-05", url: "", notes: "## New\n- One." },
      { version: "v1.1.5", date: "2027-01-10", url: "", notes: "no sections" },
    ],
    "1.0.0",
  );
  assert.deepEqual(
    entries.map((e) => [e.version, e.status]),
    [
      ["1.2.0", "newer"],
      ["1.1.0", "newer"],
      ["1.0.0", "installed"],
    ],
  );
  assert.equal(entries[0]?.url, "https://example.com/1.2.0");
  assert.equal(entries[1]?.url, "https://github.com/kirin-3/wLib/releases/tag/v1.1.0");
});

test("buildReleaseEntries keeps the bundled text over GitHub for the same version", () => {
  const entries = buildReleaseEntries(
    [note("1.1.0", "2027-01-05")],
    [{ version: "v1.1.0", date: "2027-01-06", url: "", notes: "## New\n- GitHub text." }],
    "1.1.0",
  );
  assert.equal(entries.length, 1);
  assert.equal(entries[0]?.sections[0]?.markdown, "- In 1.1.0.");
  assert.equal(entries[0]?.date, "2027-01-05");
});

test("buildReleaseEntries marks nothing installed without a running version", () => {
  const entries = buildReleaseEntries([note("1.0.0", "2026-11-27")], [], "");
  assert.equal(entries[0]?.status, "older");
});
