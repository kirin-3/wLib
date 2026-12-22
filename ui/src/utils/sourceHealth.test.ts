// SPDX-License-Identifier: GPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";

import type {
  BulkUpdateResultItem,
  CheckSourceFailure,
  SourceHealthRow,
  SourceHealthState,
} from "../services/api";
import {
  foldedResultIds,
  isSilentProviderLine,
  retryDisabledReason,
  siteHealthStatusLine,
  sourceFailureLines,
  sourceStateText,
} from "./sourceHealth.ts";

const ALL_STATES: SourceHealthState[] = [
  "cooldown",
  "sign_in_required",
  "extension_required",
  "browser_check",
  "unreachable",
  "server_error",
];

test("every state names its provider and gives plain guidance", () => {
  const now = Date.parse("2026-12-20T14:00:00Z");
  for (const state of ALL_STATES) {
    const f95 = sourceStateText("f95", state, "", now);
    assert.match(f95, /F95Zone/);
    const steam = sourceStateText("steam", state, "", now);
    assert.match(steam, /Steam/);
    assert.doesNotMatch(steam, /F95Zone/);
  }
  const withRetry = sourceStateText("f95", "cooldown", "2026-12-20T14:00:40Z", now);
  assert.match(withRetry, /F95Zone/);
  assert.match(withRetry, /40 seconds/);

  const lcSignIn = sourceStateText("lc", "sign_in_required", "", now);
  assert.match(lcSignIn, /Sign in to LewdCorner in the browser with the wLib extension/i);
});

test("sourceFailureLines merges current check with older records and omits cleared sites", () => {
  const now = Date.parse("2026-12-20T14:00:00Z");
  const games = [{ id: 1 }, { id: 2 }, { id: 3 }, { id: 4 }];
  const checkSummary: CheckSourceFailure[] = [
    {
      site: "f95",
      operation: "versions",
      state: "cooldown",
      code: "rate_limited",
      game_ids: [1, 2],
      retry_at: "2026-12-20T14:00:45Z",
      ended_failed: false,
    },
  ];
  const record: SourceHealthRow[] = [
    // F95 recovered, so record has state === "". Still shows because checkSummary had 2 failed games.
    {
      site: "f95",
      operation: "versions",
      state: "",
      code: "",
      first_failed_at: "",
      last_failed_at: "",
      last_success_at: "2026-12-20T14:00:00Z",
      retry_at: "",
      game_ids: [],
      pending: false,
    },
    // LC failed earlier before restart; game 99 was deleted so only game 3 stays retryable.
    {
      site: "lc",
      operation: "versions",
      state: "sign_in_required",
      code: "lc_login_required",
      first_failed_at: "2026-12-20T12:00:00Z",
      last_failed_at: "2026-12-20T12:00:00Z",
      last_success_at: "",
      retry_at: "",
      game_ids: [3, 99],
      pending: true,
    },
    // VNDB was cleared and not in checkSummary -> must NOT show.
    {
      site: "vndb",
      operation: "values",
      state: "",
      code: "",
      first_failed_at: "",
      last_failed_at: "",
      last_success_at: "2026-12-20T13:55:00Z",
      retry_at: "",
      game_ids: [],
      pending: false,
    },
  ];

  const lines = sourceFailureLines(checkSummary, record, games, now);
  assert.deepEqual(
    lines.map((l) => l.site),
    ["f95", "lc"],
  );
  assert.equal(lines[0]?.affectedCount, 2);
  assert.equal(lines[0]?.endedFailed, false);
  assert.deepEqual(lines[1]?.retryGameIds, [3]);
  assert.equal(lines[1]?.fromRecord, true);
});

test("foldedResultIds folds only provider-class results for that site, never game failures", () => {
  const results: BulkUpdateResultItem[] = [
    {
      id: 1,
      title: "Limited",
      current_version: "1.0",
      latest_version: "",
      has_update: false,
      error: "Rate limited",
      error_code: "rate_limited",
      site: "f95",
      source_state: "cooldown",
    },
    {
      id: 2,
      title: "Deleted Thread",
      current_version: "1.0",
      latest_version: "",
      has_update: false,
      error: "Thread not found",
      error_code: "not_found",
      site: "f95",
    },
    {
      id: 3,
      title: "LC Failed",
      current_version: "1.0",
      latest_version: "",
      has_update: false,
      error: "Sign in",
      error_code: "lc_login_required",
      site: "lc",
      source_state: "sign_in_required",
    },
  ];
  assert.deepEqual(foldedResultIds({ site: "f95" }, results), [1]);
  assert.deepEqual(foldedResultIds({ site: "lc" }, results), [3]);
  assert.deepEqual(foldedResultIds({ site: "vndb" }, results), []);
  assert.equal(isSilentProviderLine({ site: "vndb", operation: "values" }, 0), true);
  assert.equal(isSilentProviderLine({ site: "f95", operation: "versions" }, 1), false);
});

test("retryDisabledReason disables while running, before retry time, or with no games", () => {
  const now = Date.parse("2026-12-20T14:00:00Z");
  const base = {
    site: "f95",
    siteName: "F95Zone",
    retryAt: "2026-12-20T14:00:40Z",
    retryGameIds: [1, 2],
  };
  assert.match(retryDisabledReason(base, true, now), /already running/i);
  const waitReason = retryDisabledReason(base, false, now);
  assert.match(waitReason, /F95Zone asked wLib to wait/i);
  assert.match(waitReason, /40 seconds/);
  assert.equal(retryDisabledReason({ ...base, retryAt: "2026-12-20T13:59:00Z" }, false, now), "");
  assert.match(
    retryDisabledReason({ ...base, retryAt: "", retryGameIds: [] }, false, now),
    /None of the affected games/i,
  );
});

test("siteHealthStatusLine hides cleared sites and turned-off sites", () => {
  const rows: SourceHealthRow[] = [
    {
      site: "lc",
      operation: "versions",
      state: "sign_in_required",
      code: "lc_login_required",
      first_failed_at: "2026-12-20T14:02:00Z",
      last_failed_at: "2026-12-20T14:02:00Z",
      last_success_at: "",
      retry_at: "",
      game_ids: [1],
      pending: false,
    },
    {
      site: "vndb",
      operation: "values",
      state: "",
      code: "",
      first_failed_at: "",
      last_failed_at: "",
      last_success_at: "2026-12-20T14:00:00Z",
      retry_at: "",
      game_ids: [],
      pending: false,
    },
  ];
  const lcLine = siteHealthStatusLine("lc", rows, false);
  assert.ok(lcLine);
  assert.match(lcLine.message, /LewdCorner/);
  assert.notEqual(lcLine.timeLabel, "");
  assert.equal(siteHealthStatusLine("lc", rows, true), null);
  assert.equal(siteHealthStatusLine("vndb", rows, false), null);
});

test("only a failure that the user can fix has an action", () => {
  const line = (site: string, state: SourceHealthState) => siteHealthStatusLine(site, [{
    site, operation: "versions", state, code: "", first_failed_at: "", last_failed_at: "2026-12-20T14:02:00Z",
    last_success_at: "", retry_at: "", game_ids: [], pending: false,
  }], false)?.action;
  assert.deepEqual(line("lc", "sign_in_required"), { label: "Open LewdCorner", url: "https://lewdcorner.com/" });
  assert.deepEqual(line("f95", "browser_check"), { label: "Open F95Zone", url: "https://f95zone.to/" });
  assert.deepEqual(line("f95", "extension_required"), { label: "Set up the extension", route: "/extension" });
  for (const state of ["cooldown", "unreachable", "server_error"] as const) assert.equal(line("f95", state), null);
});
