// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { discoverAge, discoverCardDate, discoverFactLine } from "./discoverFacts.ts";

const NOW = Date.UTC(2026, 11, 12, 12); // 2026-12-12 12:00 UTC
const DAY = 86_400;
const nowSeconds = NOW / 1000;

test("ages are short on the card and in words for screen readers", () => {
  assert.deepEqual(discoverAge(0.4), { value: "today", suffix: "", spoken: "today" });
  assert.deepEqual(discoverAge(-2), { value: "today", suffix: "", spoken: "today" });
  assert.deepEqual(discoverAge(1), { value: "1d", suffix: " ago", spoken: "1 day ago" });
  assert.deepEqual(discoverAge(13.9), { value: "13d", suffix: " ago", spoken: "13 days ago" });
  assert.deepEqual(discoverAge(14), { value: "2w", suffix: " ago", spoken: "2 weeks ago" });
  assert.deepEqual(discoverAge(60), { value: "8w", suffix: " ago", spoken: "8 weeks ago" });
  assert.deepEqual(discoverAge(61), { value: "2mo", suffix: " ago", spoken: "2 months ago" });
  assert.deepEqual(discoverAge(364), { value: "11mo", suffix: " ago", spoken: "11 months ago" });
  assert.deepEqual(discoverAge(365), { value: "1y", suffix: " ago", spoken: "1 year ago" });
  assert.deepEqual(discoverAge(800), { value: "2y", suffix: " ago", spoken: "2 years ago" });
});

test("the card shows the last update, except under Latest release", () => {
  const card = { updated_ts: nowSeconds - 3 * DAY, released_at: "2024-12-12" };
  assert.deepEqual(discoverCardDate(card, "updated", NOW), {
    kind: "updated",
    value: "3d",
    suffix: " ago",
    spoken: "Updated 3 days ago",
    full: "Last update 2026-12-09",
  });
  // Rating and title sorts keep the update date: it tells if a game is still worked on.
  assert.equal(discoverCardDate(card, "rating", NOW)?.kind, "updated");
  assert.equal(discoverCardDate(card, "title", NOW)?.kind, "updated");
  assert.deepEqual(discoverCardDate(card, "released", NOW), {
    kind: "released",
    value: "2y",
    suffix: " ago",
    spoken: "Released 2 years ago",
    full: "Released 2024-12-12",
  });
});

test("an unknown date shows nothing and a future release shows its date", () => {
  assert.equal(discoverCardDate({ updated_ts: 0, released_at: "2024-01-01" }, "updated", NOW), null);
  assert.equal(discoverCardDate({ updated_ts: nowSeconds, released_at: "" }, "released", NOW), null);
  assert.equal(discoverCardDate({ updated_ts: nowSeconds, released_at: "2024" }, "released", NOW), null);
  assert.deepEqual(discoverCardDate({ updated_ts: 0, released_at: "2027-02-01" }, "released", NOW), {
    kind: "released",
    value: "2027-02-01",
    suffix: "",
    spoken: "Release date 2027-02-01",
    full: "Release date 2027-02-01",
  });
  // Released today.
  assert.equal(discoverCardDate({ updated_ts: 0, released_at: "2026-12-12" }, "released", NOW)?.value, "today");
});

test("the preview's fact line: status, version, last update and engine", () => {
  const game = { status: "ongoing" as const, version: " v0.8.1 ", updated_ts: Date.UTC(2026, 6, 30) / 1000, engine: "Ren'Py" };
  assert.deepEqual(discoverFactLine(game, false), [
    { kind: "status", text: "Ongoing" },
    { kind: "version", text: "v0.8.1" },
    { kind: "updated", text: "Updated 2026-07-30" },
    { kind: "engine", text: "Ren'Py" },
  ]);
  // The installed version line already shows the newest version.
  assert.deepEqual(discoverFactLine(game, true).map((fact) => fact.kind), ["status", "updated", "engine"]);
  // Unknown parts are left out.
  assert.deepEqual(discoverFactLine({ status: "", version: "", updated_ts: 0, engine: "" }, false), []);
  assert.deepEqual(discoverFactLine({ status: "onhold", version: "", updated_ts: 0, engine: "" }, false), [{ kind: "status", text: "On hold" }]);
});
