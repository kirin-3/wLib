// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  LOCKABLE_FIELDS,
  coerceMetadataLocked,
  fieldLockButtonLabel,
  fieldLockDescription,
  fieldLockState,
  isFieldLocked,
  lockAllDescription,
  lockListSummary,
  normalizeLockedFields,
  resetDisabledReason,
  toggleLockedField,
  validateLockedFieldsInput,
} from "./metadataLocks.ts";
import { shownRating } from "./gameSources.ts";

describe("metadataLocks helpers", () => {
  it("normalizes locked fields, drops malformed IDs, and keeps canonical order", () => {
    assert.deepEqual(
      normalizeLockedFields(["TAGS", "title", "bogus", 42, "cover_image_path", "Title"]),
      ["title", "cover_image_path", "tags"],
    );
    assert.deepEqual(normalizeLockedFields('["screenshots","rating","bad"]'), [
      "screenshots",
      "rating",
    ]);
    assert.deepEqual(normalizeLockedFields("not-json"), []);
    assert.equal(coerceMetadataLocked(1), true);
    assert.equal(coerceMetadataLocked("false"), false);
  });

  it("validates explicit locked_fields payloads strictly", () => {
    const ok = validateLockedFieldsInput(["tags", "TITLE", "tags"]);
    assert.equal(ok.ok, true);
    if (ok.ok) assert.deepEqual(ok.fields, ["title", "tags"]);

    const badUnknown = validateLockedFieldsInput(["title", "rating_count"]);
    assert.equal(badUnknown.ok, false);

    const badType = validateLockedFieldsInput("title");
    assert.equal(badType.ok, false);
  });

  it("composes whole-game and individual locks while preserving nested choices", () => {
    const nested = fieldLockState(true, ["cover_image_path"], "cover_image_path");
    assert.deepEqual(nested, { locked: true, direct: true, byGame: true });

    const maskedOther = fieldLockState(true, ["cover_image_path"], "title");
    assert.deepEqual(maskedOther, { locked: true, direct: false, byGame: true });

    // Turning off whole-game lock preserves cover_image_path and frees title.
    assert.equal(isFieldLocked(false, ["cover_image_path"], "cover_image_path"), true);
    assert.equal(isFieldLocked(false, ["cover_image_path"], "title"), false);

    const toggled = toggleLockedField(["title"], "overview");
    assert.deepEqual(toggled, ["title", "overview"]);
    assert.deepEqual(toggleLockedField(toggled, "title"), ["overview"]);
    assert.equal(LOCKABLE_FIELDS.length, 12);
  });

  it("produces clear accessible descriptions and reset guard reasons", () => {
    const byDirect = fieldLockState(false, ["title"], "title");
    assert.match(resetDisabledReason("title", byDirect), /Unlock title/i);
    assert.match(fieldLockButtonLabel("title", byDirect), /Unlock title/i);

    const byGame = fieldLockState(true, [], "title");
    assert.match(resetDisabledReason("title", byGame), /Lock all metadata/i);
    assert.match(fieldLockDescription("title", byGame), /Lock all metadata/i);

    const byBoth = fieldLockState(true, ["title"], "title");
    assert.match(resetDisabledReason("title", byBoth), /Lock all metadata.*unlock title/i);
    assert.match(lockAllDescription(true, 2), /2 individual field locks/i);
    assert.equal(resetDisabledReason("title", fieldLockState(false, [], "title")), "");
  });

  it("keeps shownRating on frozen stored tuple when site rating is locked", () => {
    const liveSources = [
      {
        site: "f95",
        display_name: "F95Zone",
        external_id: "100",
        url: "https://f95zone.to/threads/100/",
        origin: "own" as const,
        primary: true,
        ignored: false,
        rating: "4.9/5 (900 reviews)",
        rating_count: 900,
      },
    ];
    const unlocked = shownRating(liveSources, {
      rating: "4.2/5 (100 reviews)",
      rating_count: 100,
      rating_site: "f95",
      metadata_locked: false,
      locked_fields: [],
    });
    assert.equal(unlocked.value, "4.9/5");
    assert.equal(unlocked.ratingCount, 900);

    const locked = shownRating(liveSources, {
      rating: "4.2/5 (100 reviews)",
      rating_count: 100,
      rating_site: "f95",
      metadata_locked: false,
      locked_fields: ["rating"],
    });
    assert.equal(locked.value, "4.2/5");
    assert.equal(locked.ratingCount, 100);
    assert.equal(locked.sourceKey, "");
  });
});

it("the closed lock list names what is locked", () => {
  assert.equal(lockListSummary(false, []), "Nothing is locked");
  assert.equal(lockListSummary(false, ["title", "tags"]), "Locked: Title, Tags");
  assert.equal(lockListSummary(false, ["title", "engine", "tags", "rating", "aliases"]), "Locked: Title, Engine, Tags and 2 more");
  assert.equal(lockListSummary(true, ["title"]), "All metadata is locked");
});
