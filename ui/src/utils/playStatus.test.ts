import test from "node:test";
import assert from "node:assert/strict";
import { getPlayStatusMeta, getPlayStatusOptions, normalizePlayStatus, validateCustomPlayStatuses } from "./playStatus.ts";

test("custom status names that normalize to a built-in status are rejected", () => {
  assert.equal(validateCustomPlayStatuses(["Backlog"]), "");
  assert.match(validateCustomPlayStatuses(["Replaying"]), /reserved/);
  assert.match(validateCustomPlayStatuses(["in_progress"]), /reserved/);
  assert.match(validateCustomPlayStatuses(["playing"]), /already exists/);
});

test("the shown name of a built-in status is taken, its stored name is reserved", () => {
  assert.equal(validateCustomPlayStatuses(["finished"]), "Play status 'finished' already exists.");
  assert.equal(validateCustomPlayStatuses(["Completed"]), "Play status 'Completed' is reserved.");
  assert.equal(validateCustomPlayStatuses(["completed"]), "Play status 'completed' is reserved.");
  // A "Finished" from before the update stays, and other names can be added.
  assert.equal(validateCustomPlayStatuses(["Finished", "Backlog"], ["Finished"]), "");
  assert.match(validateCustomPlayStatuses(["Finished", "finished"], ["Finished"]), /already exists/);
  assert.match(validateCustomPlayStatuses(["Finished", "Completed"], ["Finished"]), /reserved/);
  // The stored list never frees another built-in name.
  assert.match(validateCustomPlayStatuses(["Playing"], ["Playing"]), /already exists/);
  assert.match(validateCustomPlayStatuses(["Completed"], ["Completed"]), /reserved/);
  assert.deepEqual(getPlayStatusOptions(["Finished"]).filter((option) => option.label === "Finished").map((option) => option.value), ["Completed", "Finished"]);
});

test("custom statuses survive legacy fallback and share a presentation", () => {
  assert.equal(normalizePlayStatus("  Backlog  ", "completed"), "Backlog");
  assert.equal(normalizePlayStatus("x".repeat(50)), "x".repeat(40));
  assert.equal(normalizePlayStatus(""), "Not Started");
  assert.equal(normalizePlayStatus("playing"), "Playing");
  assert.equal(normalizePlayStatus("On Hold", "waiting_update"), "Waiting For Update");
  assert.equal(getPlayStatusMeta("Backlog").toneClass, "ui-status-tone-custom");
  assert.equal(getPlayStatusMeta("Backlog").icon, getPlayStatusMeta("Replay").icon);
  assert.equal(normalizePlayStatus("constructor"), "constructor");
  assert.equal(getPlayStatusMeta("__proto__").toneClass, "ui-status-tone-custom");
  assert.deepEqual(getPlayStatusOptions(["Backlog", "backlog", "Playing", "Replay"]).slice(7).map((option) => option.value), ["Backlog", "Replay"]);
  assert.doesNotThrow(() => getPlayStatusOptions(undefined as unknown as string[]));
  assert.equal(validateCustomPlayStatuses([null as unknown as string, 123 as unknown as string]), "Play status names must contain 1–40 characters.");
});

test("the former Abandoned status reads as Archived with the archive icon", async () => {
  const { IconArchive } = await import("@tabler/icons-vue");
  assert.equal(normalizePlayStatus("abandoned"), "Archived");
  assert.equal(normalizePlayStatus("Abandoned"), "Archived");
  assert.equal(normalizePlayStatus("archived"), "Archived");
  assert.equal(normalizePlayStatus("On Hold", "abandoned"), "Archived");
  const meta = getPlayStatusMeta("Abandoned");
  assert.equal(meta.value, "Archived");
  assert.equal(meta.icon, IconArchive);
  assert.equal(meta.toneClass, "ui-status-tone-archived");
  assert.equal(validateCustomPlayStatuses(["abandoned"]), "Play status 'abandoned' is reserved.");
});

test("built-in statuses keep Title Case values and show sentence-case labels", () => {
  assert.deepEqual(
    getPlayStatusOptions([]).map((option) => [option.value, option.label]),
    [
      ["Not Started", "Not started"],
      ["Plan to Play", "Plan to play"],
      ["Playing", "Playing"],
      ["Waiting For Update", "Waiting for update"],
      ["On Hold", "On hold"],
      ["Completed", "Finished"],
      ["Archived", "Archived"],
    ],
  );
  assert.equal(getPlayStatusMeta("Completed").value, "Completed");
  assert.equal(getPlayStatusMeta("Completed").label, "Finished");
  assert.equal(getPlayStatusMeta("waiting_update").label, "Waiting for update");
  assert.equal(getPlayStatusMeta("Backlog").label, "Backlog");
});
