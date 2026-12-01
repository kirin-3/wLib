// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";

import type { AppUpdateStatus } from "../services/api";
import { appUpdateCardView, installerName, isAppUpdateActive, shouldAutoRestart } from "./appUpdateView.ts";

const MB = 1024 * 1024;

const status = (fields: Partial<AppUpdateStatus>): AppUpdateStatus => ({
  success: true,
  state: "idle",
  kind: "appimage",
  method: "appimage",
  version: "1.2.0",
  bytes_done: 0,
  bytes_total: 0,
  error: "",
  error_code: "",
  manual_path: "",
  manual_command: "",
  installer_app: "",
  busy_reason: "",
  busy_kind: "",
  failure: null,
  ...fields,
});

const view = (s: AppUpdateStatus | null, extra: Partial<Parameters<typeof appUpdateCardView>[0]> = {}) =>
  appUpdateCardView({ method: "appimage", blockedReason: "", status: s, later: false, actionError: "", ...extra });

const labels = (v: ReturnType<typeof appUpdateCardView>) => [v.primary?.label, ...v.secondary.map((b) => b.label)];

test("an updatable install shows Update now, others Latest release", () => {
  assert.deepEqual(view(status({})).primary, { action: "update", label: "Update now" });
  assert.deepEqual(view(null).primary, { action: "update", label: "Update now" });
  const page = view(null, { method: "release-page" });
  assert.deepEqual(page.primary, { action: "release-page", label: "Latest release" });
  assert.equal(page.message, "");
  assert.deepEqual(view(null, { method: "" }).primary?.label, "Latest release");
});

test("a blocked install shows Latest release with the reason", () => {
  const v = view(null, { method: "release-page", blockedReason: "wLib cannot write to /opt/apps." });
  assert.equal(v.primary?.label, "Latest release");
  assert.match(v.message, /cannot write to \/opt\/apps/);
  const refused = view(status({ state: "failed", error: "No room.", error_code: "not_updatable" }));
  assert.equal(refused.primary?.label, "Latest release");
  assert.match(refused.message, /No room\./);
  assert.equal(refused.error, "");
});

test("download progress ends with an ellipsis and offers Cancel", () => {
  const v = view(status({ state: "downloading", bytes_done: 96 * MB, bytes_total: 240 * MB }));
  assert.equal(v.progressText, "Downloading 96.0 MB of 240.0 MB…");
  assert.equal(v.progressPercent, 40);
  assert.deepEqual(labels(v), ["Cancel"]);
  const unknown = view(status({ state: "downloading", bytes_done: 2 * MB }));
  assert.equal(unknown.progressPercent, null);
  assert.ok(unknown.progressText.endsWith("…"));
  for (const state of ["verifying", "staging", "restarting"] as const) {
    assert.ok(view(status({ state })).progressText.endsWith("…"), state);
  }
});

test("waiting for the installer app offers Check again and the command", () => {
  const v = view(status({
    state: "waiting_installer",
    kind: "deb",
    installer_app: "org.kde.discover.desktop",
    manual_path: "/home/u/Downloads/w.deb",
    manual_command: "sudo apt install /home/u/Downloads/w.deb",
  }));
  assert.match(v.message, /Finish the install in Discover/);
  assert.equal(v.primary?.label, "Check again");
  assert.deepEqual(labels(v), ["Check again", "Open installer", "Show in folder", "Copy command", "Cancel"]);
  assert.equal(v.manualCommand, "sudo apt install /home/u/Downloads/w.deb");
  assert.equal(installerName("unknown.desktop"), "the installer app");
});

test("the manual install card shows the path, Show in folder and the command", () => {
  const v = view(status({
    state: "manual_install",
    kind: "rpm",
    manual_path: "/home/u/Downloads/w.rpm",
    manual_command: "sudo zypper install --allow-unsigned-rpm /home/u/Downloads/w.rpm",
  }));
  assert.equal(v.manualPath, "/home/u/Downloads/w.rpm");
  assert.deepEqual(labels(v), ["Copy command", "Show in folder", "Check again", "Cancel"]);
  const unknown = view(status({ state: "manual_install", manual_path: "/x.rpm" }));
  assert.match(unknown.message, /your package manager/);
  assert.deepEqual(labels(unknown), ["Show in folder", "Check again", "Cancel"]);
});

test("ready and waiting offer Restart now and Later until Later is chosen", () => {
  assert.deepEqual(labels(view(status({ state: "ready" }))), ["Restart now", "Later"]);
  assert.deepEqual(labels(view(status({ state: "ready" }), { later: true })), ["Restart now"]);
  const busy = view(status({ state: "waiting_idle", busy_reason: "A game is running. wLib restarts when it closes." }));
  assert.equal(busy.message, "A game is running. wLib restarts when it closes.");
  assert.deepEqual(labels(busy), ["Restart now", "Later"]);
  assert.deepEqual(labels(view(status({ state: "restarting" }))), [undefined]);
});

test("errors show next to the action", () => {
  const failed = view(status({ state: "failed", error: "The download was damaged.", error_code: "checksum_mismatch" }));
  assert.equal(failed.primary?.label, "Update now");
  assert.equal(failed.error, "The download was damaged.");
  const msi = view(status({ failure: { error: "The installer did not finish.", log_path: "C:\\l.log", version: "1.2.0" } }));
  assert.match(msi.error, /The installer did not finish\. Log: C:\\l\.log/);
  assert.equal(view(status({}), { actionError: "Could not start." }).error, "Could not start.");
});

test("polling and the automatic restart", () => {
  assert.equal(isAppUpdateActive(null), false);
  assert.equal(isAppUpdateActive(status({})), false);
  assert.equal(isAppUpdateActive(status({ state: "downloading" })), true);
  assert.equal(isAppUpdateActive(status({ state: "waiting_idle" })), true);
  assert.equal(shouldAutoRestart(status({ state: "ready" }), false), true);
  assert.equal(shouldAutoRestart(status({ state: "ready" }), true), false);
  assert.equal(shouldAutoRestart(status({ state: "waiting_idle" }), false), false);
});
