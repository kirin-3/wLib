// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import type { PlaySession, VersionEvent } from "../services/api.ts";
import { buildJournalGroups, journalDuration, versionEventLabel } from "./playJournal.ts";

const makeSession = (partial: Partial<PlaySession> & { id: number; version: string; started_at: string }): PlaySession => ({
  game_id: 1,
  ended_at: partial.started_at,
  duration_seconds: 600,
  ...partial,
});

const makeEvent = (partial: Partial<VersionEvent> & { id: number; version: string; kind: string; at: string }): VersionEvent => ({
  game_id: 1,
  ...partial,
});

test("versionEventLabel maps known kinds and falls back to Changed", () => {
  assert.equal(versionEventLabel("installed"), "Installed");
  assert.equal(versionEventLabel("kept"), "Kept");
  assert.equal(versionEventLabel("added"), "Added");
  assert.equal(versionEventLabel("made_default"), "Made default");
  assert.equal(versionEventLabel("removed"), "Removed");
  assert.equal(versionEventLabel("future_kind"), "Changed");
  assert.equal(versionEventLabel(""), "Changed");
});

test("buildJournalGroups merges sessions and events by normalized version for rolled-back game", () => {
  const sessions = [
    makeSession({ id: 1, version: "0.8", started_at: "2026-01-02T10:00:00Z", duration_seconds: 900 }),
    makeSession({ id: 2, version: "v0.9", started_at: "2026-01-06T12:00:00Z", duration_seconds: 1200 }),
  ];
  const events = [
    makeEvent({ id: 1, version: "0.8", kind: "installed", at: "2026-01-01T08:00:00Z" }),
    makeEvent({ id: 2, version: "v0.8", kind: "kept", at: "2026-01-05T09:00:00Z" }),
    makeEvent({ id: 3, version: "0.9", kind: "installed", at: "2026-01-05T09:00:00Z" }),
    makeEvent({ id: 4, version: " V 0.8 ", kind: "made_default", at: "2026-01-10T15:00:00Z" }),
  ];

  const groups = buildJournalGroups(sessions, events, {
    exe_path: "/games/g/0.8/Game.exe",
    version: "0.8",
    launch_targets: [
      { version: "0.9", version_kind: "kept" },
      { version: "", version_kind: "" },
    ],
  });

  assert.equal(groups.length, 2);
  const [g08, g09] = groups;
  assert.ok(g08 && g09);

  assert.equal(g08.key, "0.8");
  assert.equal(g08.isDefault, true);
  assert.equal(g08.isOnDisk, false);
  assert.equal(g08.notPlayed, false);
  assert.equal(g08.duration, 900);
  assert.deepEqual(
    g08.events.map((e) => e.kind),
    ["installed", "kept", "made_default"],
  );

  assert.equal(g09.key, "0.9");
  assert.equal(g09.isDefault, false);
  assert.equal(g09.isOnDisk, true);
  assert.equal(g09.notPlayed, false);
  assert.equal(g09.duration, 1200);
  assert.deepEqual(
    g09.events.map((e) => e.kind),
    ["installed"],
  );
});

test("buildJournalGroups creates Not played group for version with events only", () => {
  const events = [
    makeEvent({ id: 10, version: "1.2", kind: "added", at: "2026-02-01T14:00:00Z" }),
  ];

  const groups = buildJournalGroups([], events, {
    exe_path: "/games/g/1.0/Game.exe",
    version: "1.0",
    launch_targets: [{ version: "1.2", version_kind: "installed" }],
  });

  assert.equal(groups.length, 1);
  const group = groups[0]!;
  assert.equal(group.key, "1.2");
  assert.equal(group.version, "1.2");
  assert.equal(group.notPlayed, true);
  assert.equal(group.isDefault, false);
  assert.equal(group.isOnDisk, true);
  assert.equal(group.duration, 0);
  assert.equal(group.lastPlayed, "");
  assert.equal(group.events.length, 1);
  assert.equal(group.events[0]!.kind, "added");
});

test("uninstalled game marks no group as Default or On disk and preserves events", () => {
  const events = [
    makeEvent({ id: 1, version: "0.9", kind: "installed", at: "2026-01-01T10:00:00Z" }),
    makeEvent({ id: 2, version: "0.9", kind: "removed", at: "2026-01-03T10:00:00Z" }),
  ];

  const groups = buildJournalGroups([], events, {
    exe_path: "",
    version: "0.9",
    launch_targets: [],
  });

  assert.equal(groups.length, 1);
  assert.equal(groups[0]!.isDefault, false);
  assert.equal(groups[0]!.isOnDisk, false);
  assert.equal(groups[0]!.notPlayed, true);
  assert.deepEqual(
    groups[0]!.events.map((e) => e.kind),
    ["installed", "removed"],
  );
});

test("ordinary non-version launch targets never mark a version On disk, and empty versions stay Unknown", () => {
  const sessions = [
    makeSession({ id: 1, version: "", started_at: "2026-01-01T10:00:00Z", duration_seconds: 120 }),
  ];
  const events = [
    makeEvent({ id: 2, version: "", kind: "installed", at: "2026-01-01T09:00:00Z" }),
    makeEvent({ id: 3, version: "0.5", kind: "installed", at: "2026-01-02T09:00:00Z" }),
  ];

  const groups = buildJournalGroups(sessions, events, {
    exe_path: "/games/g/Game.exe",
    version: "",
    launch_targets: [{ version: "0.5", version_kind: "" }],
  });

  assert.equal(groups.length, 2);
  assert.equal(groups[0]!.key, "0.5");
  assert.equal(groups[0]!.isOnDisk, false);
  assert.equal(groups[1]!.key, "");
  assert.equal(groups[1]!.isDefault, false);
  assert.equal(groups[1]!.isOnDisk, false);
  assert.equal(journalDuration(120), "2m 0s");
});
