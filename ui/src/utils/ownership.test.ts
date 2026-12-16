// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import {
  gameOwnership,
  isInstalled,
  isOwned,
  isOwnershipUnknown,
  isWishlisted,
  parseOwnership,
  resolveOwnership,
} from "./ownership.ts";

interface OwnershipFixtureCase {
  name: string;
  game: { ownership?: unknown; exe_path?: unknown };
  installed: boolean;
  ownership: "owned" | "wishlist" | "unknown";
  wishlisted: boolean;
  owned: boolean;
  unknown: boolean;
}

const FIXTURE_URL = new URL(
  "../../../tests/fixtures/ownership_predicates.json",
  import.meta.url,
);

test("TypeScript ownership predicates match shared Python fixture", () => {
  const cases = JSON.parse(readFileSync(FIXTURE_URL, "utf-8")) as OwnershipFixtureCase[];
  assert.ok(cases.length >= 10);
  for (const item of cases) {
    assert.equal(isInstalled(item.game), item.installed, `${item.name}: installed`);
    assert.equal(gameOwnership(item.game), item.ownership, `${item.name}: ownership`);
    assert.equal(
      resolveOwnership(item.game.ownership, item.game.exe_path),
      item.ownership,
      `${item.name}: resolveOwnership`,
    );
    assert.equal(isWishlisted(item.game), item.wishlisted, `${item.name}: wishlisted`);
    assert.equal(isOwned(item.game), item.owned, `${item.name}: owned`);
    assert.equal(isOwnershipUnknown(item.game), item.unknown, `${item.name}: unknown`);
  }
});

test("parseOwnership accepts only canonical strings", () => {
  assert.equal(parseOwnership("owned"), "owned");
  assert.equal(parseOwnership(" WISHLIST "), "wishlist");
  assert.equal(parseOwnership("Unknown"), "unknown");
  assert.equal(parseOwnership(""), "");
  assert.equal(parseOwnership("bogus"), "");
  assert.equal(parseOwnership(null), "");
  assert.equal(parseOwnership(123), "");
});
