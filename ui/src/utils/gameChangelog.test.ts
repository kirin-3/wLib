// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import {
  CHANGELOG_TRUNCATED_NOTE,
  changelogFailureMessage,
  changelogNoteSentences,
  changelogTarget,
  olderEntriesLabel,
} from "./gameChangelog.ts";

test("changelogTarget follows gamePage(game, game.latest_site)", () => {
  const f95Only = changelogTarget({
    f95_url: "https://f95zone.to/threads/game.100/",
    lc_url: "",
    lc_mode: "",
    links: [],
    primary_source: "",
    latest_site: "f95",
  });
  assert.deepEqual(f95Only, {
    site: "f95",
    siteName: "F95Zone",
    url: "https://f95zone.to/threads/game.100/",
    pageLabel: "F95 thread",
  });

  const lcOnly = changelogTarget({
    f95_url: "https://f95zone.to/threads/game.100/",
    lc_url: "https://lewdcorner.com/threads/200/",
    lc_mode: "on",
    links: [],
    primary_source: "",
    latest_site: "lc",
  });
  assert.deepEqual(lcOnly, {
    site: "lc",
    siteName: "LewdCorner",
    url: "https://lewdcorner.com/threads/200/",
    pageLabel: "LC thread",
  });

  const bothDefaultF95 = changelogTarget({
    f95_url: "https://f95zone.to/threads/game.100/",
    lc_url: "https://lewdcorner.com/threads/200/",
    lc_mode: "on",
    links: [],
    primary_source: "",
    latest_site: "both",
  });
  assert.equal(bothDefaultF95?.site, "f95");

  const bothPrimaryLc = changelogTarget({
    f95_url: "https://f95zone.to/threads/game.100/",
    lc_url: "https://lewdcorner.com/threads/200/",
    lc_mode: "on",
    links: [],
    primary_source: "lc",
    latest_site: "both",
  });
  assert.equal(bothPrimaryLc?.site, "lc");

  const ryuugamesUpdate = changelogTarget({
    f95_url: "https://f95zone.to/threads/game.100/",
    lc_url: "",
    lc_mode: "",
    links: [{ source: "ryuugames", id: "55", url: "https://www.ryuugames.com/post-55/" }],
    primary_source: "",
    latest_site: "ryuugames",
  });
  assert.equal(ryuugamesUpdate, null);

  const noPage = changelogTarget({
    f95_url: "",
    lc_url: "",
    lc_mode: "",
    links: [],
    primary_source: "",
    latest_site: "",
  });
  assert.equal(noPage, null);
});

test("changelogNoteSentences builds every note sentence", () => {
  assert.deepEqual(
    changelogNoteSentences(["latest_missing"], "wip.8642", "wip.8648"),
    ["The changelog has no entry for wip.8648."],
  );
  assert.deepEqual(
    changelogNoteSentences(["installed_missing"], "Demo", "0.3"),
    ["The changelog does not name version Demo. Showing the newest entry."],
  );
  assert.deepEqual(
    changelogNoteSentences(["latest_missing", "installed_missing"], "Demo", "0.4"),
    [
      "The changelog has no entry for 0.4.",
      "The changelog does not name version Demo. Showing the newest entry.",
    ],
  );
  assert.deepEqual(
    changelogNoteSentences(["unsplit"], "0.1", "0.2"),
    ["Could not tell which changes belong to the update. Showing the changelog as written."],
  );
  assert.deepEqual(changelogNoteSentences(["unknown_code"], "0.1", "0.2"), []);
});

test("labels and failure messages cover signed-out, no-extension and truncation", () => {
  assert.equal(olderEntriesLabel(3), "Show older entries (3)");
  assert.match(CHANGELOG_TRUNCATED_NOTE, /200,000/);
  assert.match(changelogFailureMessage("f95", "login_required"), /Sign in to F95Zone/);
  assert.match(changelogFailureMessage("lc", "lc_login_required"), /Sign in to LewdCorner/);
  assert.match(changelogFailureMessage("f95", "extension_unavailable"), /wLib extension/);
  assert.match(changelogFailureMessage("lc", "lc_extension_unavailable"), /LewdCorner switch/);
  assert.equal(
    changelogFailureMessage("f95", "rate_limited", "Rate limited by F95Zone; try again in 30 seconds"),
    "Rate limited by F95Zone; try again in 30 seconds",
  );
});
