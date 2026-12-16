// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  addPersonalBookmark,
  bookmarkDedupKey,
  bookmarkDisplayHost,
  bookmarkDisplayLabel,
  removePersonalBookmark,
  removeSiteLineMatching,
  updatePersonalBookmark,
  validateBookmarkLabel,
  validateBookmarkUrl,
  validatePersonalBookmarksList,
} from "./personalBookmarks.ts";

test("validateBookmarkUrl normalizes scheme, host and default ports while keeping fragments", () => {
  const res = validateBookmarkUrl("HtTpS://Creator.Example:443/devlog?page=2#ch-4");
  assert.deepEqual(res, {
    ok: true,
    url: "https://creator.example/devlog?page=2#ch-4",
    host: "creator.example",
  });
  assert.deepEqual(validateBookmarkUrl("https://EXAMPLE.org./page"), validateBookmarkUrl("https://example.org/page"));
  const httpRes = validateBookmarkUrl("HTTP://Creator.Example:80/page");
  assert.deepEqual(httpRes, {
    ok: true,
    url: "http://creator.example/page",
    host: "creator.example",
  });
  assert.equal(bookmarkDedupKey("https://example.com"), bookmarkDedupKey("https://EXAMPLE.com:443/"));
  assert.notEqual(bookmarkDedupKey("https://example.com/a#1"), bookmarkDedupKey("https://example.com/a#2"));
  assert.notEqual(bookmarkDedupKey("http://example.com/a"), bookmarkDedupKey("https://example.com/a"));
});

test("validateBookmarkUrl rejects credentials, non-web schemes, control chars and invalid addresses", () => {
  for (const bad of [
    "",
    "   ",
    "not a url",
    "https:///missing-host",
    "https:missing-slashes",
    "http:/single",
    "https://example.org/ctrl\n",
    "https://%76ndb.org/v1",
    "javascript:alert(1)",
    "file:///tmp/game",
    "ftp://example.com/file",
    "https://user:pass@example.com/game",
    "https://user@example.com/game",
    "https://:@example.com/game",
    "https://example.com/has space",
    "https://example.com/line\nbreak",
    "https://example.com/back\\slash",
    "https://example.com:99999/game",
  ]) {
    const res = validateBookmarkUrl(bad);
    assert.equal(res.ok, false, `expected invalid: ${bad}`);
  }
});

test("add, edit, deduplicate and remove preserve order and reject duplicate edits", () => {
  const added1 = addPersonalBookmark([], { label: "Blog", url: "https://Indie.Example/blog#top" });
  assert.equal(added1.ok, true);
  if (!added1.ok) return;
  assert.equal(added1.duplicate, false);

  const dup = addPersonalBookmark(added1.bookmarks, { label: "Other", url: "HTTPS://indie.example:443/blog#top" });
  assert.equal(dup.ok, true);
  if (!dup.ok) return;
  assert.equal(dup.duplicate, true);
  assert.equal(dup.bookmarks.length, 1);

  const added2 = addPersonalBookmark(added1.bookmarks, { label: "", url: "https://indie.example/faq#q1" });
  assert.equal(added2.ok, true);
  if (!added2.ok) return;
  assert.equal(added2.bookmarks.length, 2);

  const edited = updatePersonalBookmark(added2.bookmarks, 1, { label: "FAQ", url: "https://indie.example/faq#q2" });
  assert.equal(edited.ok, true);
  if (!edited.ok) return;
  assert.deepEqual(edited.bookmarks, [
    { label: "Blog", url: "https://indie.example/blog#top" },
    { label: "FAQ", url: "https://indie.example/faq#q2" },
  ]);

  const conflict = updatePersonalBookmark(edited.bookmarks, 1, { label: "Dup", url: "https://indie.example/blog#top" });
  assert.equal(conflict.ok, false);

  const removed = removePersonalBookmark(edited.bookmarks, 0);
  assert.deepEqual(removed, [{ label: "FAQ", url: "https://indie.example/faq#q2" }]);
});

test("display formatting, label validation and site line removal work as plain text", () => {
  assert.equal(bookmarkDisplayLabel({ label: "Devlog", url: "https://indie.example/p#1" }), "Devlog");
  assert.equal(bookmarkDisplayLabel({ label: "", url: "https://www.indie.example/p#1" }), "indie.example/p#1");
  assert.equal(bookmarkDisplayHost("https://www.indie.example/p#1"), "indie.example");
  assert.equal(validateBookmarkLabel("ok").ok, true);
  assert.equal(validateBookmarkLabel("bad\nlabel").ok, false);
  assert.equal(
    removeSiteLineMatching("https://vndb.org/v17\nhttps://Indie.Example/game#top\n", "https://indie.example/game#top"),
    "https://vndb.org/v17",
  );
  const validated = validatePersonalBookmarksList([
    { label: "A", url: "https://a.example/" },
    { label: "Dup", url: "https://A.example" },
  ]);
  assert.equal(validated.ok, true);
  if (validated.ok) assert.equal(validated.bookmarks.length, 1);
});
