// SPDX-License-Identifier: GPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";

import {
  INSTALL_ARCHIVE_EVENT,
  openInstallArchive,
  formatInstallError,
  defaultDeleteArchive,
  choicesAfterInspect,
  deleteSourceLabel,
  singleFileWarnings,
  resolveOldVersionChoice,
  mergeArchiveFields,
  preselectLibraryFolder,
  folderSpaceText,
  formatLibraryFreeSpace,
  createInstallPreview,
  knownInstallVersion,
  installVersionDefault,
  planReasonText,
  plannedChoice,
  type InstallArchiveRequest,
} from "./installArchive.ts";

test("openInstallArchive dispatches custom event with details", () => {
  let dispatchedEvent: CustomEvent<InstallArchiveRequest> | null = null;

  const mockWindow = {
    dispatchEvent(event: CustomEvent<InstallArchiveRequest>) {
      dispatchedEvent = event;
      return true;
    },
  };

  (globalThis as unknown as { window: typeof mockWindow }).window = mockWindow;

  try {
    openInstallArchive({ gameId: 42, archivePath: "/path/to/archive.zip", archivePassword: "f95zone" });
    assert.ok(dispatchedEvent);
    assert.equal((dispatchedEvent as CustomEvent<InstallArchiveRequest>).type, INSTALL_ARCHIVE_EVENT);
    assert.deepEqual((dispatchedEvent as CustomEvent<InstallArchiveRequest>).detail, {
      gameId: 42,
      archivePath: "/path/to/archive.zip",
      archivePassword: "f95zone",
    });

    dispatchedEvent = null;
    openInstallArchive();
    assert.ok(dispatchedEvent);
    assert.deepEqual((dispatchedEvent as CustomEvent<InstallArchiveRequest>).detail, {});
  } finally {
    delete (globalThis as unknown as { window?: typeof mockWindow }).window;
  }
});

test("extension seed reaches the install dialog event", () => {
  let detail: InstallArchiveRequest | undefined;
  const mockWindow = {
    dispatchEvent(event: CustomEvent<InstallArchiveRequest>) {
      detail = event.detail;
      return true;
    },
  };
  (globalThis as unknown as { window: typeof mockWindow }).window = mockWindow;
  const seed = {
    title: "Eternum", version: "0.8", creator: "Caribdis", engine: "Ren'Py",
    f95Url: "https://f95zone.to/threads/123/", coverImage: "cover.jpg",
    tags: ["3d"], rating: "4.5",
  };
  try {
    openInstallArchive({ seed });
    assert.deepEqual(detail, { seed });
  } finally {
    delete (globalThis as unknown as { window?: typeof mockWindow }).window;
  }
});

test("metadata fills untouched fields and keeps edits, including cleared fields", () => {
  const current = { title: "My title", version: "1", creator: "", engine: "" };
  const incoming = { title: "Thread title", version: "2", creator: "Dev", engine: "Ren'Py" };
  assert.deepEqual(mergeArchiveFields(current, incoming, new Set(["title", "creator"])), {
    title: "My title", version: "2", creator: "", engine: "Ren'Py",
  });
  assert.deepEqual(mergeArchiveFields(current, { title: "", version: "" }, new Set()), current);
});

test("preview debounces edits, discards stale responses immediately and cancels on close", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const requests: Array<{ input: string; resolve: (value: string) => void; reject: (error: unknown) => void }> = [];
  const applied: string[] = [];
  const errors: unknown[] = [];
  const preview = createInstallPreview(
    (input: string) => new Promise<string>((resolve, reject) => requests.push({ input, resolve, reject })),
    (value) => applied.push(value), (error) => errors.push(error),
  );
  preview.schedule("old");
  t.mock.timers.tick(200);
  preview.schedule("first");
  t.mock.timers.tick(249);
  assert.equal(requests.length, 0);
  t.mock.timers.tick(1);
  assert.equal(requests[0]?.input, "first");
  preview.schedule("second");
  requests[0]!.resolve("stale");
  await Promise.resolve();
  assert.deepEqual(applied, []);
  t.mock.timers.tick(250);
  requests[1]!.resolve("latest");
  await Promise.resolve();
  assert.deepEqual(applied, ["latest"]);
  preview.schedule("closed");
  t.mock.timers.tick(250);
  preview.cancel();
  requests[2]!.reject(new Error("stale failure"));
  await Promise.resolve();
  assert.deepEqual(errors, []);
  preview.schedule("cancelled timer");
  preview.cancel();
  t.mock.timers.tick(250);
  assert.equal(requests.length, 3);
  preview.schedule("failure");
  t.mock.timers.tick(250);
  requests[3]!.reject(new Error("offline"));
  await Promise.resolve();
  assert.equal(errors.length, 1);
});

test("folder preselection follows inspection until the user chooses a disk", () => {
  assert.equal(preselectLibraryFolder("/default", "/second", false), "/second");
  assert.equal(preselectLibraryFolder("/chosen", "/second", true), "/chosen");
  assert.equal(preselectLibraryFolder("/default", undefined, false), "/default");
  assert.equal(formatLibraryFreeSpace(null), "Unavailable");
  assert.equal(formatLibraryFreeSpace(1024 ** 3), "1.0 GiB free");
  assert.equal(folderSpaceText(undefined, true), "Checking free space…");
  assert.equal(folderSpaceText(undefined, false), "Free space unknown");
  assert.equal(folderSpaceText({ available: true, free_bytes: 1024 ** 3 }, false), "1.0 GiB free");
  assert.equal(folderSpaceText({ available: true, free_bytes: 0 }, true), "0.0 B free");
  assert.equal(folderSpaceText({ available: true, free_bytes: null }, true), "Free space unknown");
  assert.equal(folderSpaceText({ available: false, free_bytes: 5 }, true), "Free space unknown");
});

test("only staged archives default to deletion", () => {
  assert.equal(defaultDeleteArchive(true), true);
  assert.equal(defaultDeleteArchive(false), false);
  assert.equal(defaultDeleteArchive(undefined), false);
});

test("a first inspection applies the default choices", () => {
  assert.deepEqual(choicesAfterInspect(null, true, false), { removeOld: true, oldVersionChoice: "remove", deleteArchive: true });
  assert.deepEqual(choicesAfterInspect(null, false, false), { removeOld: true, oldVersionChoice: "remove", deleteArchive: false });
  assert.deepEqual(choicesAfterInspect(null, true, true), { removeOld: true, oldVersionChoice: "remove", deleteArchive: false });
  assert.deepEqual(choicesAfterInspect(null, false, false, "try"), { removeOld: true, oldVersionChoice: "try", deleteArchive: false });
  assert.deepEqual(choicesAfterInspect(null, false, false, "keep"), { removeOld: true, oldVersionChoice: "keep", deleteArchive: false });
  assert.deepEqual(choicesAfterInspect(null, false, false, "remove"), { removeOld: true, oldVersionChoice: "remove", deleteArchive: false });
});

test("re-inspecting the same source keeps the user's choices", () => {
  // The user unchecked both boxes or chose keep/try, then changed the library folder or launch target.
  const kept = { removeOld: false, oldVersionChoice: "keep" as const, deleteArchive: false };
  assert.deepEqual(choicesAfterInspect(kept, true, false, "try"), kept);
  assert.notEqual(choicesAfterInspect(kept, true, false, "try"), kept);
  const tried = { removeOld: true, oldVersionChoice: "try" as const, deleteArchive: false };
  assert.deepEqual(choicesAfterInspect(tried, false, false, "remove"), tried);
  // A user who checked deletion of a non-staged archive keeps it too.
  assert.deepEqual(choicesAfterInspect({ removeOld: true, oldVersionChoice: "remove", deleteArchive: true }, false, false, "try"), {
    removeOld: true,
    oldVersionChoice: "remove",
    deleteArchive: true,
  });
});

test("a doubtful file keeps the old version by default", () => {
  // Settings removes old versions: "try" is offered, and a fixed checkbox starts unticked.
  const first = choicesAfterInspect(null, false, false, "remove", true);
  assert.deepEqual(first, { removeOld: false, oldVersionChoice: "try", deleteArchive: false });
  const resolve = (canKeep: boolean, removable: boolean) =>
    resolveOldVersionChoice({ canKeep, removable, choice: first.oldVersionChoice, removeOld: first.removeOld });
  assert.equal(resolve(true, true), "try");
  assert.equal(resolve(true, false), "keep"); // no "try" offered
  assert.equal(resolve(false, true), "leave");
  assert.equal(choicesAfterInspect(null, false, false, "keep", true).oldVersionChoice, "keep");
  // The user's own choice for this file stays.
  const chosen = { removeOld: true, oldVersionChoice: "remove" as const, deleteArchive: true };
  assert.deepEqual(choicesAfterInspect(chosen, false, false, "try", true), chosen);
  // Without a warning nothing changes.
  assert.deepEqual(choicesAfterInspect(null, true, false, "remove", false), choicesAfterInspect(null, true, false, "remove"));
});

test("each hint has a sentence that says what to do", () => {
  const [installer] = singleFileWarnings(["installer"], true);
  assert.match(installer ?? "", /looks like an installer.*Run it once.*real file/);
  const [extractor] = singleFileWarnings(["self_extractor"], false);
  assert.match(extractor ?? "", /self-extracting archive.*Run it once.*real file/);
  assert.match(singleFileWarnings(["needs_files"], true)[0] ?? "", /probably not start.*Import folder/);
  const [update] = singleFileWarnings(["needs_files"], false);
  assert.match(update ?? "", /probably not start/);
  assert.doesNotMatch(update ?? "", /Import folder/);
  assert.equal(singleFileWarnings(["installer", "needs_files"], true).length, 2);
  assert.deepEqual(singleFileWarnings([], true), []);
  assert.deepEqual(singleFileWarnings(undefined, true), []);
  assert.deepEqual(singleFileWarnings(["toString", "future"] as never[], true), []);
});

test("the delete option names what it deletes", () => {
  assert.equal(deleteSourceLabel("file"), "Delete the file after install");
  assert.equal(deleteSourceLabel("archive"), "Delete archive after install");
});

test("formatInstallError maps password and cancellation codes to clear messages", () => {
  const required = formatInstallError({ error_code: "archive_password_required", error: "raw" });
  assert.match(required, /needs a password/i);
  assert.match(required, /Archive password/i);

  const wrong = formatInstallError({ error_code: "archive_password_wrong", error: "raw" });
  assert.match(wrong, /password is wrong/i);

  assert.equal(
    formatInstallError({ error_code: "install_cancelled", error: "cancelled" }),
    "Install cancelled. Nothing was changed.",
  );
  assert.equal(formatInstallError({ error: "Disk full" }), "Disk full");
  assert.equal(formatInstallError(null), "Install failed.");
});

test("a queued download's version wins over the game's newer latest version", () => {
  // v2 was queued, then an update check found v3: the v2 files install as v2.
  assert.equal(knownInstallVersion(" 2.0 ", "3.0"), "2.0");
  // Manual installs and old jobs with no version fall back to the latest version.
  assert.equal(knownInstallVersion(undefined, " 3.0 "), "3.0");
  assert.equal(knownInstallVersion("  ", "3.0"), "3.0");
  assert.equal(knownInstallVersion("", ""), "");
});

test("the old version choice handles remove, try, keep and unremovable folders", () => {
  const base = { canKeep: true, choice: "remove" as const, removable: true, removeOld: true };
  assert.equal(resolveOldVersionChoice(base), "remove");
  assert.equal(resolveOldVersionChoice({ ...base, choice: "try" }), "try");
  assert.equal(resolveOldVersionChoice({ ...base, choice: "keep" }), "keep");
  // A folder that cannot be removed stays on disk on remove; try falls back to keep.
  assert.equal(resolveOldVersionChoice({ ...base, removable: false }), "leave");
  assert.equal(resolveOldVersionChoice({ ...base, removable: false, choice: "try" }), "keep");
  assert.equal(resolveOldVersionChoice({ ...base, removable: false, choice: "keep" }), "keep");
  // Without keep (in place, ordinary target) the checkbox decides regardless of setting.
  const box = { ...base, canKeep: false };
  assert.equal(resolveOldVersionChoice(box), "remove");
  assert.equal(resolveOldVersionChoice({ ...box, removeOld: false }), "leave");
  assert.equal(resolveOldVersionChoice({ ...box, removable: false }), "leave");
  assert.equal(resolveOldVersionChoice({ ...box, choice: "try" }), "remove");
  assert.equal(resolveOldVersionChoice({ ...box, choice: "keep" }), "remove");
});

test("a collection that is gone sends the user back to Add game", () => {
  assert.equal(
    formatInstallError({ error: "The collection 'Backlog' does not exist.", error_code: "unknown_collection" }),
    "The collection 'Backlog' does not exist. Close this window to choose the collections again.",
  );
});

const plan = (over: object) => ({
  mode: "update" as const, reason: "" as const, target_id: null, name: "", installed_name: "", installed_name_required: false, make_default: false, ...over,
});

test("the plan of a file preselects the install choice or nothing", () => {
  assert.equal(plannedChoice(undefined), "update");
  assert.equal(plannedChoice(plan({})), "update");
  assert.equal(plannedChoice(plan({ mode: "part" })), "part");
  assert.equal(plannedChoice(plan({ mode: "ask", reason: "file_unnamed" })), "");
  assert.equal(planReasonText(plan({ mode: "part" })), "");
  assert.match(planReasonText(plan({ mode: "ask", reason: "file_unnamed" })), /names no part/);
  assert.match(planReasonText(plan({ mode: "ask", reason: "installed_unknown", name: "Part 4" })), /does not know which part is installed.*Part 4/);
});

test("only the current part starts with the thread's version", () => {
  const base = { choice: "update" as const, part: "", partCurrent: false, replacesRelease: true, fileVersion: "0.7", threadVersion: "S3 v0.19" };
  assert.equal(installVersionDefault(base), "S3 v0.19");
  assert.equal(installVersionDefault({ ...base, choice: "version" }), "S3 v0.19");
  assert.equal(installVersionDefault({ ...base, choice: "part", part: "Season 3", partCurrent: true }), "S3 v0.19");
  assert.equal(installVersionDefault({ ...base, choice: "part", part: "Season 2" }), "0.7");
  assert.equal(installVersionDefault({ ...base, choice: "part", part: "Season 2", fileVersion: "" }), "");
  // The user adds a part from a file that names none.
  assert.equal(installVersionDefault({ ...base, choice: "part", fileVersion: "" }), "");
  // An update of an older part from such a file.
  assert.equal(installVersionDefault({ ...base, replacesRelease: false, fileVersion: "" }), "");
});
