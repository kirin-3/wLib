// SPDX-License-Identifier: GPL-3.0-or-later
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import test from "node:test";
import { useLanguage } from "../i18n/index.ts";
import type { DownloadErrorHint, DownloadFailureCode, DownloadQueueJob, DownloadQueueState, UpdateDownloadJob } from "../services/api";
import {
  FAILURE_ACTION_LABELS,
  awaitsSeedAnswer,
  installLabel,
  isModJob,
  installRequestForJob,
  jobHasVersion,
  installSource,
  addedNotice,
  chartPoints,
  clampLimitKib,
  limitInMebibytes,
  downloadPollMs,
  moveOrder,
  runQueueCommand,
  chartSummary,
  failureInfo,
  forecastText,
  gameDownloadStatus,
  groupDownloads,
  holdText,
  jobForGame,
  jobName,
  updateJobForGame,
  pauseNeedsConfirm,
  progressText,
  removeNeedsConfirm,
  rowActions,
  sectionHeading,
  sectionOf,
  shouldAutoOpen,
  sidebarBadge,
  sourceLabel,
  stateChangeAnnouncement,
  stateText,
  totalTimeLeft,
} from "./downloadQueue.ts";

const MIB = 1024 ** 2;

const job = (over: Partial<DownloadQueueJob> = {}): DownloadQueueJob => ({
  job_id: "j1", kind: "host", game_id: 1, title: "Game", version: "1.0", state: "queued", reason: "", position: 0,
  error_code: "", error_text: "", bytes_done: 0, bytes_total: null, speed: 0, eta: null, retries: 0,
  retry_at: null, retry_in: null, created_at: 1, finished_at: null, can_continue: true,
  source: { host: "pixeldrain" }, details: {}, ...over,
});

const STATES: DownloadQueueState[] = ["preparing", "queued", "retry_wait", "held", "running", "paused", "attention", "ready"];
const CODES: DownloadFailureCode[] = [
  "network", "removed", "quota", "challenge", "invalid", "file_type", "disk", "write", "download_root_missing", "sign_in",
  "extension", "needs_browser", "check_timeout", "permission", "mirror_gone", "no_file", "engine", "unknown",
];

test("every state has a section, words and actions", () => {
  const sections = STATES.map((state) => sectionOf(job({ state })));
  assert.deepEqual(sections, ["upnext", "upnext", "upnext", "upnext", "downloading", "paused", "needs", "ready"]);
  for (const state of STATES) {
    assert.ok(stateText(job({ state, error_code: state === "attention" ? "network" : "" })).length > 0, state);
  }
  assert.deepEqual(rowActions(job({ state: "running" })), ["pause", "remove"]);
  assert.deepEqual(rowActions(job({ state: "queued" })), ["now", "pause", "up", "down", "top", "remove"]);
  assert.deepEqual(rowActions(job({ state: "paused" })), ["resume", "now", "remove"]);
  assert.deepEqual(rowActions(job({ state: "ready" })), ["install", "remove"]);
  assert.deepEqual(rowActions(job({ state: "attention", error_code: "removed" })), ["another", "remove"]);
});

test("state words", () => {
  assert.equal(stateText(job({ state: "running", bytes_done: 43, bytes_total: 100 })), "Downloading 43%");
  assert.equal(stateText(job({ state: "running" })), "Downloading");
  assert.equal(stateText(job({ state: "running", kind: "torrent", details: { hint: "Finding peers" } })), "Finding peers");
  assert.equal(stateText(job({ state: "retry_wait", retry_in: 30 })), "Retrying in 30 s");
  assert.equal(stateText(job({ state: "held", reason: "battery" })), "Waiting while on battery");
  assert.equal(stateText(job({ state: "held", reason: "game" })), "Waiting while a game runs");
  assert.equal(stateText(job({ state: "paused", bytes_done: 30, bytes_total: 100 })), "Paused at 30%");
  assert.equal(stateText(job({ state: "preparing", kind: "torrent" })), "Fetching the torrent");
  assert.equal(stateText(job({ state: "attention", reason: "browser_check" })), "Continue in the browser window that opened");
  assert.equal(stateText(job({ state: "queued", bytes_total: 2 * MIB })), "Waiting · 2.0 MiB");
});

test("a saved F95 download that needs a fresh link offers Continue in browser", () => {
  const waiting = job({ state: "attention", error_code: "needs_browser", source: { site: "f95" } });
  assert.equal(failureInfo(waiting).sentence, "Continue in browser to get a new download link.");
  assert.deepEqual(rowActions(waiting), ["continue_browser", "another", "remove"]);
  assert.equal(FAILURE_ACTION_LABELS.continue_browser, "Continue in browser");
});

test("an older extension prompts for an update", () => {
  const waiting = job({ state: "attention", error_code: "extension", error_text: "⟦Güncelle⟧", error_hint: "old_extension" });
  assert.equal(failureInfo(waiting).sentence, "Update the wLib extension to download in-app.");
});

test("sections appear only when they hold a download, in page order", () => {
  const jobs = [
    job({ job_id: "a", state: "queued" }),
    job({ job_id: "b", state: "attention", error_code: "network" }),
    job({ job_id: "c", state: "running" }),
    job({ job_id: "d", state: "running" }),
    job({ job_id: "e", state: "retry_wait" }),
  ];
  const sections = groupDownloads(jobs);
  assert.deepEqual(sections.map((section) => section.id), ["needs", "downloading", "upnext"]);
  assert.deepEqual(sections.map((section) => section.count), [1, 2, 2]);
  assert.equal(sectionHeading(sections[1]!, { active: 2, max_active: 3 }), "Downloading · 2 · 2 of 3 slots in use");
  assert.equal(sectionHeading(sections[0]!), "Needs you · 1");
  const seeding = [{ job_id: "s" } as UpdateDownloadJob];
  const offer = { game_id: 1, game_title: "G", installed_version: "1", latest_version: "2", archive_path: "/d/g.zip", archive_version: "2", guessed_title: "G", key: "k" };
  const withExtras = groupDownloads([], seeding, [offer]);
  assert.deepEqual(withExtras.map((section) => section.id), ["ready", "seeding"]);
  assert.deepEqual(groupDownloads([]), []);
});

test("a finished torrent with an open seeding question needs the user", () => {
  const torrent = job({ kind: "torrent", state: "ready", details: { seed_state: "awaiting_answer" } });
  assert.equal(sectionOf(torrent), "needs");
  assert.deepEqual(rowActions(torrent), []);
  assert.deepEqual(sidebarBadge([torrent]), { count: 0, warning: true });
});

test("browser rows show waiting, confirmation, expiry and install actions", () => {
  const waiting = job({
    kind: "browser", state: "attention", reason: "browser_download",
    source: { host: "gofile" }, details: { stage: "waiting_file" },
  });
  const ask = { ...waiting, details: { stage: "ask", candidate: "TFoG-0.5.zip" }, title: "The Fall of Grace" };
  const expired = job({ ...waiting, error_code: "no_file", details: {} });
  const ready = job({ ...waiting, state: "ready", bytes_done: 12, bytes_total: 12 });
  const actions = ["reopen", "choose_file", "another", "remove"];

  assert.equal(sourceLabel(waiting), "Gofile in your browser");
  assert.equal(stateText(waiting), "Waiting for your browser download");
  assert.equal(sectionOf(waiting), "browser");
  assert.deepEqual(sidebarBadge([waiting]), {count: 1, warning: false});
  assert.deepEqual(rowActions(waiting), actions);
  assert.match(failureInfo({ ...waiting, details: { stage: "waiting_file", detection_disabled: true } }).sentence, /Choose file…/);

  assert.equal(stateText(ask), "Is TFoG-0.5.zip the download for The Fall of Grace?");
  assert.equal(sectionOf(ask), "needs");
  assert.deepEqual(sidebarBadge([ask]), {count: 1, warning: true});
  assert.deepEqual(rowActions(ask), ["use_file", "reject_file", ...actions]);
  assert.equal(stateText(expired), "No file found");
  assert.deepEqual(rowActions(expired), actions);
  assert.equal(sectionOf(expired), "needs");

  assert.deepEqual(groupDownloads([waiting, job({ state: "paused" }), ready]).map((section) => section.id), ["paused", "browser", "ready"]);
  assert.equal(installLabel(ready), "Install game");
  assert.equal(removeNeedsConfirm(ready), false);
  assert.equal(shouldAutoOpen(ready, [ready], [], false), false);
});

test("every failure code has a sentence and fitting actions", () => {
  for (const code of CODES) {
    const info = failureInfo(job({ state: "attention", error_code: code, error_text: "something went wrong" }));
    assert.ok(info.sentence.length > 10, code);
    assert.ok(info.actions.includes("remove"), code);
  }
  assert.ok(failureInfo(job({ state: "attention", error_code: "network" })).actions.includes("retry"));
  assert.ok(!failureInfo(job({ state: "attention", error_code: "removed" })).actions.includes("retry"));
  assert.ok(failureInfo(job({ state: "attention", error_code: "mirror_gone" })).actions.includes("another"));
  assert.ok(failureInfo(job({ state: "attention", kind: "torrent", error_code: "sign_in" })).actions.includes("settings"));
  assert.match(failureInfo(job({ state: "attention", error_code: "sign_in", error_text: "⟦Oturum aç⟧", error_hint: "f95_sign_in" })).sentence, /F95Zone/);
});

test("each error of a download has the sentence and the buttons of its code and hint", () => {
  const cases = JSON.parse(readFileSync(new URL("../../../tests/fixtures/download_errors.json", import.meta.url), "utf8")) as {
    error: string; site?: "f95" | "lc"; kind?: "host" | "torrent"; code: DownloadFailureCode; hint: DownloadErrorHint; detail: string; row: unknown;
  }[];
  for (const { error, site, kind, code, hint, detail, row } of cases) {
    const failed = job({
      state: "attention", kind: kind ?? "host", error_code: code, error_text: error, error_hint: hint, error_detail: detail,
      source: site ? { site } : {},
    });
    assert.deepEqual(failureInfo(failed), row, error);
  }
});

test("a refused file type names the type and does not blame the mirror", () => {
  const refused = (error_detail: string) =>
    failureInfo(job({ state: "attention", error_code: "file_type", error_text: "⟦Dosya türü⟧", error_detail }));
  const apk = refused("wLib cannot install .apk files.");
  assert.equal(apk.sentence, "wLib cannot install .apk files.");
  assert.deepEqual(apk.actions, ["another", "remove"]);
  assert.equal(refused("An .AppImage file runs only on Linux.").sentence, "An .AppImage file runs only on Linux.");
  assert.equal(refused("").sentence, "wLib cannot install this type of file.");
  for (const info of [apk, refused("")]) assert.doesNotMatch(info.sentence, /mirror|damaged|valid/i);
  assert.doesNotMatch(failureInfo(job({ state: "attention", error_code: "invalid" })).sentence, /valid archive/);
});

test("download switch failures offer the extension guide first", () => {
  const buzzheavier = job({ state: "attention", error_code: "permission", source: { host: "buzzheavier" } });
  const lewdCorner = job({
    state: "attention", error_code: "unknown", source: { site: "lc" },
    error_text: "⟦LewdCorner⟧", error_hint: "lc_downloads_off",
  });
  const removed = job({ state: "attention", error_code: "removed", source: { host: "buzzheavier" } });
  assert.deepEqual(rowActions(buzzheavier), ["extension", "retry", "another", "remove"]);
  assert.deepEqual(rowActions(lewdCorner), ["extension", "retry", "another", "remove"]);
  assert.deepEqual(rowActions(removed), ["another", "remove"]);
});

test("a failure says how far the download got", () => {
  const stopped = failureInfo(job({ state: "attention", error_code: "network", bytes_done: 43, bytes_total: 100 }));
  assert.equal(stopped.sentence, "The host stopped responding. It stopped at 43%.");
  assert.deepEqual(stopped.actions, ["retry", "another", "remove"]);
  const disk = failureInfo(job({ state: "attention", error_code: "disk", bytes_done: 0, bytes_total: 10 * MIB }), 2 * MIB);
  assert.match(disk.sentence, /needs 10\.0 MiB and 2\.0 MiB is free/);
  assert.match(failureInfo(job({ state: "attention", error_code: "unknown", error_text: "Odd" })).sentence, /^Odd\./);
});

test("an unknown failure shows its reason, with the full stop that English had", context => {
  context.after(() => useLanguage("en", {}, []));
  const sentence = (error_text: string, bytes_done = 0) => failureInfo(job({ state: "attention", error_code: "unknown", error_text, bytes_done, bytes_total: 100 })).sentence;
  assert.equal(sentence("Odd"), "Odd.");
  assert.equal(sentence("Odd."), "Odd.");
  assert.equal(sentence("Odd.", 43), "Odd.. It stopped at 43%.");
  useLanguage("tr", {}, []);
  assert.equal(sentence("Garip"), "Garip");
  assert.equal(sentence("Bekleniyor..."), "Bekleniyor...");
});

test("progress text with known and unknown sizes", () => {
  const torrent = job({ kind: "torrent", state: "running", bytes_done: 50 * MIB, bytes_total: 100 * MIB, speed: MIB, eta: 50, details: { peers: 14, upload_speed: 0 } });
  assert.equal(progressText(torrent), "50.0 MiB of 100 MiB · 50% · 1.0 MiB/s · ↑ 0 B/s · under a minute left · 14 peers");
  const unknown = job({ state: "running", bytes_done: 3 * MIB, speed: MIB });
  assert.equal(progressText(unknown), "3.0 MiB · 1.0 MiB/s");
  assert.equal(progressText(job({ state: "queued" })), "");
});

test("sources", () => {
  assert.equal(sourceLabel(job({ kind: "torrent", source: { rpdl_id: 4 } })), "RPDL torrent");
  assert.equal(sourceLabel(job({ source: { host: "mega" } })), "MEGA");
  assert.equal(sourceLabel(job({ source: { host: "pixeldrain" } })), "Pixeldrain");
  assert.equal(sourceLabel(job({ source: {} })), "File host");
});

test("confirmations", () => {
  assert.equal(removeNeedsConfirm(job({ bytes_done: 0 })), false);
  assert.equal(removeNeedsConfirm(job({ bytes_done: 5 })), true);
  assert.equal(removeNeedsConfirm(job({ state: "ready" })), true);
  assert.equal(pauseNeedsConfirm(job({ state: "running", can_continue: false })), true);
  assert.equal(pauseNeedsConfirm(job({ state: "running", can_continue: true })), false);
});

test("time left counts running and waiting downloads", () => {
  const jobs = [
    job({ state: "running", bytes_done: 50, bytes_total: 100 }),
    job({ state: "queued", bytes_total: 150 }),
    job({ state: "paused", bytes_total: 1000 }),
  ];
  assert.equal(totalTimeLeft(jobs, 10), 20);
  assert.equal(totalTimeLeft(jobs, 0), null);
  assert.equal(totalTimeLeft([job({ state: "queued", bytes_total: null })], 10), null);
});

test("forecast words", () => {
  const GIB = 1024 ** 3;
  assert.deepEqual(forecastText({ needed: 41 * GIB, free: 212 * GIB, unknown: 0, fits: true, missing: 0 }),
    { text: "The downloads need 41.0 GiB; 212 GiB is free.", warning: false });
  const short = forecastText({ needed: 60 * GIB, free: 45 * GIB, unknown: 1, fits: false, missing: 15 * GIB });
  assert.equal(short.warning, true);
  assert.match(short.text, /15\.0 GiB more/);
  assert.match(short.text, /1 download has an unknown size/);
  assert.equal(forecastText({ needed: 0, free: null, unknown: 2, fits: true, missing: 0 }).text, "The downloads need 0 B. 2 downloads have an unknown size.");
});

test("sidebar badge", () => {
  assert.deepEqual(sidebarBadge([job({ state: "running" }), job({ state: "queued" })]), { count: 2, warning: false });
  assert.deepEqual(sidebarBadge([job({ state: "attention" }), job({ state: "ready" })]), { count: 1, warning: true });
  assert.deepEqual(sidebarBadge([]), { count: 0, warning: false });
});

test("game status and the job it follows", () => {
  assert.equal(gameDownloadStatus(job({ state: "running", bytes_done: 43, bytes_total: 100 })), "Downloading 43%");
  assert.equal(gameDownloadStatus(job({ state: "queued" })), "Queued");
  assert.equal(gameDownloadStatus(job({ state: "paused" })), "Paused");
  assert.equal(gameDownloadStatus(job({ state: "attention" })), "Download needs you");
  assert.equal(gameDownloadStatus(job({ state: "ready" })), "Ready to install");
  assert.equal(gameDownloadStatus(undefined), "");
  const jobs = [job({ job_id: "old", state: "ready" }), job({ job_id: "new", state: "running" }), job({ job_id: "x", game_id: 2 })];
  assert.equal(jobForGame(jobs, 1)?.job_id, "new");
  assert.equal(jobForGame(jobs, 3), undefined);
});

test("the install dialog opens by itself only in the four right cases", () => {
  const done = job({ job_id: "done", state: "ready" });
  // Only download, game not running, no dialog open: opens.
  assert.equal(shouldAutoOpen(done, [done], [], false), true);
  // Another download is unfinished.
  assert.equal(shouldAutoOpen(done, [done, job({ job_id: "other", game_id: 2, state: "queued" })], [], false), false);
  // A finished one beside it does not count.
  assert.equal(shouldAutoOpen(done, [done, job({ job_id: "other", game_id: 2, state: "ready" })], [], false), true);
  // The game runs.
  assert.equal(shouldAutoOpen(done, [done], [1], false), false);
  // An install dialog is open.
  assert.equal(shouldAutoOpen(done, [done], [], true), false);
  assert.equal(shouldAutoOpen(job({ state: "running" }), [], [], false), false);
});

test("hold words", () => {
  assert.match(holdText("game"), /when the game closes/);
  assert.match(holdText("battery"), /mains power/);
  assert.match(holdText("local_only"), /Local only/);
  assert.equal(holdText(""), "");
  assert.equal(stateText(job({ state: "held", reason: "local_only" })), "Waiting because Local only is on");
  assert.equal(stateText(job({ state: "held", reason: "battery" })), "Waiting while on battery");
});

test("Local only: an unanswered seeding question does not block installation", () => {
  const asking = job({ kind: "torrent", state: "ready", details: { stage: "done", seed_state: "awaiting_answer" } });
  assert.equal(awaitsSeedAnswer(asking), true);
  assert.deepEqual(rowActions(asking), []);
  const suppressed = job({
    kind: "torrent",
    state: "ready",
    details: { stage: "done", seed_state: "awaiting_answer", seed_prompt_suppressed: true },
  });
  assert.equal(awaitsSeedAnswer(suppressed), false);
  assert.deepEqual(rowActions(suppressed), ["install", "remove"]);
});

test("chart points and text alternative", () => {
  assert.equal(chartPoints([0, 10], 100, 20), "0.0,20.0 100.0,0.0");
  assert.equal(chartPoints([5], 100, 20), "");
  assert.match(chartSummary([MIB, 3 * MIB]), /peak 3\.0 MiB\/s/);
  assert.equal(chartSummary([]), "No speed samples yet.");
});

test("state change announcements", () => {
  assert.equal(stateChangeAnnouncement(job({ state: "queued" }), job({ state: "running" })), "Game is downloading.");
  assert.equal(stateChangeAnnouncement(job({ state: "running" }), job({ state: "running" })), "");
  assert.equal(stateChangeAnnouncement(undefined, job({ state: "ready" })), "");
  assert.equal(stateChangeAnnouncement(job({ state: "running" }), job({ state: "attention" })), "Game needs you.");
});

test("poll rate follows the queue", async () => {
  const { downloadPollMs } = await import("./downloadQueue.ts");
  assert.equal(downloadPollMs([job({ state: "running" })]), 500);
  assert.equal(downloadPollMs([job({ state: "preparing" })]), 500);
  assert.equal(downloadPollMs([job({ state: "attention", reason: "browser_check" })]), 500);
  assert.equal(downloadPollMs([job({ state: "queued" })]), 2000);
  assert.equal(downloadPollMs([job({ state: "paused" })]), 2000);
  assert.equal(downloadPollMs([job({ state: "ready" })]), 10_000);
  assert.equal(downloadPollMs([]), 10_000);
});

test("a command refreshes the list and reports a refusal", async () => {
  const { runQueueCommand } = await import("./downloadQueue.ts");
  const refreshed: number[] = [];
  const reports: string[] = [];
  assert.equal(await runQueueCommand(async () => ({ success: true }), () => { refreshed.push(1); }, (m) => reports.push(m)), true);
  assert.equal(await runQueueCommand(async () => ({ success: false, error: "The download was not found" }), () => { refreshed.push(2); }, (m) => reports.push(m)), false);
  assert.equal(await runQueueCommand(async () => { throw new Error("offline"); }, () => { refreshed.push(3); }, (m) => reports.push(m)), false);
  assert.deepEqual(refreshed, [1, 2, 3]);
  assert.deepEqual(reports, ["The download was not found", "offline"]);
});

test("moving a waiting download keeps the other rows in their slots", () => {
  const all = ["run", "a", "b", "c", "paused"];
  const waiting = ["a", "b", "c"];
  assert.deepEqual(moveOrder(all, waiting, "c", 0), ["run", "c", "a", "b", "paused"]);
  assert.deepEqual(moveOrder(all, waiting, "a", 1), ["run", "b", "a", "c", "paused"]);
  assert.deepEqual(moveOrder(all, waiting, "b", 9), ["run", "a", "c", "b", "paused"]);
  assert.deepEqual(moveOrder(all, waiting, "run", 0), all);
});

test("the speed limit field accepts whole KiB/s and 0 for none", () => {
  assert.equal(clampLimitKib(512.4), 512);
  assert.equal(clampLimitKib(-5), 0);
  assert.equal(clampLimitKib("abc"), 0);
  assert.equal(clampLimitKib(1e12), 10_485_760);
});

test("a KiB/s limit also reads as MiB/s", () => {
  assert.equal(limitInMebibytes(0), "No limit");
  assert.equal(limitInMebibytes(""), "No limit");
  assert.equal(limitInMebibytes(1024), "1 MiB/s");
  assert.equal(limitInMebibytes(2560), "2.5 MiB/s");
  assert.equal(limitInMebibytes(64), "0.06 MiB/s");
  assert.equal(limitInMebibytes(20480), "20 MiB/s");
  assert.equal(limitInMebibytes(10752), "10.5 MiB/s");
});

test("the added notice says when the download waits for the game", () => {
  assert.equal(addedNotice("Eternum", false), "Eternum was added to Downloads.");
  assert.match(addedNotice("Eternum", true), /starts when the game closes/);
});

test("poll rate: fast while bytes move, slower while waiting, slow when idle", () => {
  assert.equal(downloadPollMs([job({ state: "running" })]), 500);
  assert.equal(downloadPollMs([job({ state: "queued" })]), 2000);
  assert.equal(downloadPollMs([job({ state: "ready" })]), 10_000);
  assert.equal(downloadPollMs([]), 10_000);
});

test("a queue command refreshes the list and reports a refusal", async () => {
  let refreshed = 0;
  const reports: string[] = [];
  const ok = await runQueueCommand(async () => ({ success: false, error: "Not found" }), () => { refreshed++; }, (m) => reports.push(m));
  assert.equal(ok, false);
  assert.equal(refreshed, 1);
  assert.deepEqual(reports, ["Not found"]);
  assert.equal(await runQueueCommand(async () => ({ success: true }), () => { refreshed++; }, (m) => reports.push(m)), true);
  assert.equal(refreshed, 2);
});

test("install wording follows the current wishlist flag", () => {
  assert.equal(installLabel(job({ game_wishlisted: true })), "Install game");
  assert.equal(installLabel(job({ game_wishlisted: false })), "Install update");
  assert.equal(installLabel(job()), "Install update");
});

test("LewdCorner checks and failures appear under Needs you", () => {
  const checking = job({source: {site: "lc"}, state: "attention", reason: "browser_check"});
  const check = "Finish the LewdCorner check in your browser";
  assert.equal(sectionOf(checking), "needs");
  assert.equal(stateText(checking), check);
  assert.match(failureInfo(checking).sentence, /Finish the LewdCorner check/);
  const expired = job({source: {site: "lc"}, state: "attention", error_code: "check_timeout", error_text: "⟦Denetim⟧", error_hint: "lc_check"});
  assert.equal(failureInfo(expired).sentence, check);
  assert.ok(failureInfo(expired).actions.includes("retry"));
  const signIn = "Sign in to LewdCorner in your browser";
  assert.equal(failureInfo(job({error_code: "sign_in", error_text: "⟦Oturum aç⟧", error_hint: "lc_sign_in"})).sentence, signIn);
});

test("finished host download carries its saved archive password into the install request", () => {
  const withPass = job({
    game_id: 7,
    state: "ready",
    source: { host: "pixeldrain", archive_password: "f95zone" },
    details: { archive_path: "/tmp/game.zip" },
  });
  assert.deepEqual(installSource(withPass), {
    archivePath: "/tmp/game.zip",
    sourceKind: "archive",
    archivePassword: "f95zone",
  });
  assert.deepEqual(installRequestForJob(withPass), {
    gameId: 7,
    archivePath: "/tmp/game.zip",
    archivePassword: "f95zone",
    version: "1.0",
  });

  const withoutPass = job({
    game_id: 8,
    state: "ready",
    source: { host: "pixeldrain" },
    details: { archive_path: "/tmp/other.zip" },
  });
  assert.deepEqual(installRequestForJob(withoutPass), {
    gameId: 8,
    archivePath: "/tmp/other.zip",
    version: "1.0",
  });

  const torrentFolder = job({
    game_id: 9,
    kind: "torrent",
    state: "ready",
    source: { rpdl_id: 42 },
    details: { folder_path: "/tmp/torrent-folder" },
  });
  assert.deepEqual(installRequestForJob(torrentFolder), {
    gameId: 9,
    archivePath: "/tmp/torrent-folder",
    version: "1.0",
  });
});

test("finished download installs under the version it downloaded, not a newer latest version", () => {
  const queuedV2 = job({ game_id: 7, state: "ready", version: " 2.0 ", details: { archive_path: "/tmp/game-v2.zip" } });
  assert.equal(installRequestForJob(queuedV2)?.version, "2.0");
  // An older saved job with no version leaves the dialog's own fallback in place.
  const noVersion = job({ game_id: 7, state: "ready", version: "", details: { archive_path: "/tmp/game.zip" } });
  assert.deepEqual(installRequestForJob(noVersion), { gameId: 7, archivePath: "/tmp/game.zip" });
  // Older jobs saved "Unknown" when the title had no version; that is no version either.
  for (const placeholder of ["Unknown", " n/a ", "None"]) {
    const saved = job({ game_id: 7, state: "ready", version: placeholder, details: { archive_path: "/tmp/game.zip" } });
    assert.deepEqual(installRequestForJob(saved), { gameId: 7, archivePath: "/tmp/game.zip" });
  }
});

test("mod downloads offer Add as mod and never open the install dialog", () => {
  const mod = job({ job_id: "mod", state: "ready", source: { purpose: "mod", label: "Uncensor Patch" } });
  assert.equal(isModJob(mod), true);
  assert.equal(installLabel(mod), "Add as mod");
  assert.equal(stateText(mod), "Ready to add as a mod");
  assert.equal(shouldAutoOpen(mod, [mod], [], false), false);
  // An unfinished mod download does not stop the dialog for a game download.
  const update = job({ job_id: "update", state: "ready" });
  const running = job({ job_id: "running-mod", state: "running", source: { purpose: "mod", label: "Walkthrough" } });
  assert.equal(shouldAutoOpen(update, [update, running], [], false), true);
  // The game's status follows its own download, not its mods.
  assert.equal(jobForGame([running, update], update.game_id)?.job_id, "update");
  assert.equal(jobForGame([running], running.game_id), undefined);
});

test("a mod browser row asks with the mod's name", () => {
  const row = job({
    kind: "browser",
    title: "Wanted",
    state: "attention",
    reason: "browser_download",
    source: { purpose: "mod", label: "Uncensor Patch" },
    details: { stage: "ask", candidate: "u.7z" },
  });
  assert.equal(stateText(row), "Is u.7z the mod Uncensor Patch for Wanted?");
});

test("a finished download holds the new version, or does not say which one it holds", () => {
  assert.equal(jobHasVersion(job({ version: "0.9.1" }), "v0.9.1"), true);
  assert.equal(jobHasVersion(job({ version: "0.8" }), "0.9.1"), false);
  assert.equal(jobHasVersion(job({ version: "Unknown" }), "0.9.1"), true);
  assert.equal(jobHasVersion(job({ version: "" }), "0.9.1"), true);
});

test("downloads of parts name the part and offer Install part", () => {
  const older = { game_part: "Season 2", game_part_current: false };
  const season = job({ title: "Passion", state: "ready", version: "S3 v0.19", source: older, installs_part: true, details: { archive_path: "/tmp/s2.zip" } });
  assert.equal(jobName(season), "Passion (Season 2)");
  assert.equal(jobName(job({ title: "Passion" })), "Passion");
  assert.equal(installLabel(season), "Install part");
  // The game has the part, or it is not installed at all.
  assert.equal(installLabel(job({ source: older, installs_part: false })), "Install update");
  assert.equal(installLabel(job({ source: older, installs_part: true, game_wishlisted: true })), "Install game");
  // The thread's version belongs to its current part.
  assert.deepEqual(installRequestForJob(season), { gameId: season.game_id, archivePath: "/tmp/s2.zip", part: "Season 2", partCurrent: false });
  assert.deepEqual(installRequestForJob(job({ version: "S4 v1", source: { game_part: "Season 4", game_part_current: true }, details: { archive_path: "/tmp/s4.zip" } })), {
    gameId: 1, archivePath: "/tmp/s4.zip", version: "S4 v1", part: "Season 4", partCurrent: true,
  });
  const asking = job({ kind: "browser", title: "Passion", state: "attention", reason: "browser_download", source: older, details: { stage: "ask", candidate: "p.zip" } });
  assert.equal(stateText(asking), "Is p.zip the download for Passion (Season 2)?");
});

test("an older part is not the update of an installed game", () => {
  const older = { game_part: "Season 2", game_part_current: false };
  const ready = job({ job_id: "old", state: "ready", version: "S3 v0.19", source: older });
  const current = job({ job_id: "new", state: "ready", version: "S3 v0.19", source: { game_part: "Season 3", game_part_current: true } });
  assert.equal(jobHasVersion(ready, "S3 v0.19"), false);
  assert.equal(updateJobForGame([ready], 1), undefined);
  assert.equal(updateJobForGame([job({ ...ready, state: "running" })], 1), undefined);
  // The game's status still names it, and the current part comes first.
  assert.equal(jobForGame([ready], 1)?.job_id, "old");
  assert.equal(jobForGame([job({ ...ready, state: "running" }), current], 1)?.job_id, "new");
  assert.equal(updateJobForGame([ready, current], 1)?.job_id, "new");
  // A game that is not installed can start with any part.
  assert.equal(updateJobForGame([job({ ...ready, game_wishlisted: true })], 1)?.job_id, "old");
});
