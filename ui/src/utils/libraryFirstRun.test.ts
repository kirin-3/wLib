// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import {
  EXTENSION_SITE_NAMES,
  LIBRARY_FIRST_RUN_LEAD,
  LIBRARY_FIRST_RUN_LOCAL_NOTE,
  libraryFirstRunActions,
} from "./libraryFirstRun.ts";

test("local ways come first and need no site", () => {
  const { local, optional } = libraryFirstRunActions({ catalogEnabled: false });
  assert.deepEqual(local.map((action) => action.id), ["add", "external"]);
  assert.deepEqual(optional.map((action) => action.id), ["extension"]);
  assert.match(LIBRARY_FIRST_RUN_LOCAL_NOTE, /do not need a site account or the browser extension/);
});

test("the catalog shows only while it is on", () => {
  const { optional } = libraryFirstRunActions({ catalogEnabled: true });
  assert.deepEqual(optional.map((action) => action.id), ["extension", "discover"]);
});

test("the copy names an adult game manager and launcher that welcomes any game", () => {
  assert.match(LIBRARY_FIRST_RUN_LEAD, /manages and launches your adult games/);
  assert.match(LIBRARY_FIRST_RUN_LEAD, /Any other game is welcome/);
});

test("the extension names both forums beside the other sites it supports", () => {
  const extension = libraryFirstRunActions({ catalogEnabled: false }).optional[0]!;
  assert.equal(extension.detail, "Add games from F95Zone, LewdCorner, DLsite, VNDB, Ryuugames and Steam pages.");
});

test("each named extension site has an extension host permission", () => {
  const manifest = JSON.parse(
    readFileSync(new URL("../../../extension/manifest.json", import.meta.url), "utf8"),
  ) as { host_permissions?: string[]; optional_host_permissions?: string[] };
  const hosts = [...(manifest.host_permissions ?? []), ...(manifest.optional_host_permissions ?? [])].join(" ");
  const domains: Record<(typeof EXTENSION_SITE_NAMES)[number], string> = {
    F95Zone: "f95zone.to",
    LewdCorner: "lewdcorner.com",
    DLsite: "dlsite.com",
    VNDB: "vndb.org",
    Ryuugames: "ryuugames.com",
    Steam: "store.steampowered.com",
  };
  for (const name of EXTENSION_SITE_NAMES) assert.ok(hosts.includes(domains[name]), name);
});
