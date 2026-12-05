// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import type { DownloadQueueJob } from "../services/api.ts";
import { resolveLibraryUpdateAction, updateTagPresentation } from "./libraryUpdateAction.ts";

function makeJob(overrides: Partial<DownloadQueueJob> = {}): DownloadQueueJob {
  return {
    job_id: "job-1",
    game_id: 1,
    title: "Alpha",
    version: "1.02",
    game_wishlisted: false,
    kind: "host",
    state: "running",
    reason: "",
    can_continue: true,
    bytes_done: 42,
    bytes_total: 100,
    speed: 1024,
    eta: 10,
    retry_in: null,
    error_code: "",
    error_text: "",
    created_at: 1,
    updated_at: 1,
    finished_at: null,
    source: { site: "f95", host: "pixeldrain" },
    details: {},
    ...overrides,
  };
}

test("resolveLibraryUpdateAction opens the build picker when a download site exists", () => {
  const action = resolveLibraryUpdateAction({
    version: "1.02",
    canDownload: true,
    running: false,
  });
  assert.equal(action.intent, "download");
  assert.equal(action.downloading, false);
  assert.equal(action.statusText, "");
  assert.equal(action.tagAriaLabel, "Download update 1.02");
  assert.equal(action.tagTitle, "Download update 1.02");
  assert.equal(action.menuLabel, "Download update");
  assert.equal(action.menuDisabledReason, "");
});

test("resolveLibraryUpdateAction falls back to archive install when no download site exists", () => {
  const action = resolveLibraryUpdateAction({
    version: " 2.0 ",
    canDownload: false,
    running: false,
  });
  assert.equal(action.intent, "install-file");
  assert.equal(action.tagAriaLabel, "Install update 2.0");
  assert.equal(action.menuLabel, "Install update");
  assert.equal(action.menuDisabledReason, "");
});

test("resolveLibraryUpdateAction blocks while the game is running", () => {
  const dl = resolveLibraryUpdateAction({ version: "1.02", canDownload: true, running: true });
  assert.equal(dl.intent, "blocked-running");
  assert.equal(dl.menuDisabledReason, "Close the game before you download an update");
  assert.equal(dl.blockedMessage, "Close the game before you download an update.");

  const file = resolveLibraryUpdateAction({ version: "1.02", canDownload: false, running: true });
  assert.equal(file.intent, "blocked-running");
  assert.equal(file.menuDisabledReason, "Close the game before installing its update");
  assert.equal(file.blockedMessage, "Close the game before installing its update.");
});

test("resolveLibraryUpdateAction opens Downloads for unfinished jobs and seed-prompt torrents", () => {
  const active = resolveLibraryUpdateAction({
    version: "1.02",
    canDownload: true,
    running: false,
    downloadJob: makeJob({ state: "running", bytes_done: 42, bytes_total: 100 }),
  });
  assert.equal(active.intent, "open-downloads");
  assert.equal(active.downloading, true);
  assert.equal(active.statusText, "Downloading 42%");
  assert.equal(active.tagAriaLabel, "Downloading 42%. Open Downloads");
  assert.equal(active.menuLabel, "Downloading 42% — Open Downloads");
  assert.equal(active.menuDisabledReason, "");

  const queued = resolveLibraryUpdateAction({
    version: "1.02",
    canDownload: true,
    running: false,
    downloadJob: makeJob({ state: "queued" }),
  });
  assert.equal(queued.intent, "open-downloads");
  assert.equal(queued.downloading, false);
  assert.equal(queued.statusText, "Queued");
  assert.equal(queued.menuLabel, "Queued — Open Downloads");

  const seedPrompt = resolveLibraryUpdateAction({
    version: "1.02",
    canDownload: true,
    running: false,
    downloadJob: makeJob({ kind: "torrent", state: "ready", details: { seed_state: "awaiting_answer" } }),
  });
  assert.equal(seedPrompt.intent, "open-downloads");
  assert.equal(seedPrompt.statusText, "Download needs you");
});

test("resolveLibraryUpdateAction installs directly when a download is ready", () => {
  const ready = resolveLibraryUpdateAction({
    version: "1.02",
    canDownload: true,
    running: false,
    downloadJob: makeJob({ state: "ready", details: { archive_path: "/tmp/a.zip" } }),
  });
  assert.equal(ready.intent, "install-ready");
  assert.equal(ready.statusText, "Ready to install");
  assert.equal(ready.tagAriaLabel, "Install update 1.02");
  assert.equal(ready.menuLabel, "Install downloaded update");
  assert.equal(ready.menuDisabledReason, "");

  const readyRunning = resolveLibraryUpdateAction({
    version: "1.02",
    canDownload: true,
    running: true,
    downloadJob: makeJob({ state: "ready", details: { archive_path: "/tmp/a.zip" } }),
  });
  assert.equal(readyRunning.intent, "blocked-running");
  assert.equal(readyRunning.menuDisabledReason, "Close the game before installing its update");
});

test("updateTagPresentation reflects idle, active download, ready and selection mode states", () => {
  const idle = updateTagPresentation({
    version: "1.02",
    gameTitle: "Alpha",
    canDownload: true,
    running: false,
    downloadStatus: "",
    downloadRunning: false,
    downloadReady: false,
    selectionMode: false,
    selected: false,
  });
  assert.equal(idle.ariaLabel, "Download update 1.02");
  assert.equal(idle.showStatus, false);

  const blankVersion = updateTagPresentation({
    version: "   ",
    gameTitle: "Alpha",
    canDownload: true,
    running: false,
    downloadStatus: "",
    downloadRunning: false,
    downloadReady: false,
    selectionMode: false,
    selected: false,
  });
  assert.equal(blankVersion.ariaLabel, "Download update");

  const active = updateTagPresentation({
    version: "1.02",
    gameTitle: "Alpha",
    canDownload: true,
    running: false,
    downloadStatus: "Downloading 42%",
    downloadRunning: true,
    downloadReady: false,
    selectionMode: false,
    selected: false,
  });
  assert.equal(active.showStatus, true);
  assert.equal(active.downloading, true);
  assert.equal(active.ariaLabel, "Downloading 42%. Open Downloads");

  const selecting = updateTagPresentation({
    version: "1.02",
    gameTitle: "Alpha",
    canDownload: true,
    running: false,
    downloadStatus: "",
    downloadRunning: false,
    downloadReady: false,
    selectionMode: true,
    selected: false,
  });
  assert.equal(selecting.ariaLabel, "Update 1.02, select Alpha");
  assert.equal(selecting.title, "Select Alpha");

  const selected = updateTagPresentation({
    version: "1.02",
    gameTitle: "Alpha",
    canDownload: true,
    running: false,
    downloadStatus: "",
    downloadRunning: false,
    downloadReady: false,
    selectionMode: true,
    selected: true,
  });
  assert.equal(selected.ariaLabel, "Update 1.02, deselect Alpha");
  assert.equal(selected.title, "Deselect Alpha");
});
