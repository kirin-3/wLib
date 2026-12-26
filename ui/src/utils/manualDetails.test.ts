// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  DEVELOPMENT_STATUS_VALUES,
  TRANSLATION_STATUS_VALUES,
  isValidWebScreenshotUrl,
  parseDevelopmentStatus,
  parseTranslationStatus,
  parseUserScreenshotLines,
  publisherError,
  releaseDateError,
  resolveDisplayedDevelopmentStatus,
  summarizePersonalRating,
  userScreenshotLinesError,
} from "./manualDetails.ts";

test("releaseDateError validates real calendar dates", () => {
  assert.equal(releaseDateError(""), "");
  assert.equal(releaseDateError("  "), "");
  assert.equal(releaseDateError("2024-02-29"), "");
  assert.equal(releaseDateError("2026-12-16"), "");
  assert.notEqual(releaseDateError("2023-02-29"), "");
  assert.notEqual(releaseDateError("2024-02-30"), "");
  assert.notEqual(releaseDateError("2024-04-31"), "");
  assert.notEqual(releaseDateError("2024-13-01"), "");
  assert.notEqual(releaseDateError("2024-00-10"), "");
  assert.notEqual(releaseDateError("2024/01/01"), "");
  assert.notEqual(releaseDateError("not a date"), "");
});

test("user screenshot helpers accept http(s) URLs and reject non-web references", () => {
  assert.equal(isValidWebScreenshotUrl("https://cdn.example.com/a.png"), true);
  assert.equal(isValidWebScreenshotUrl("http://example.com/b.jpg"), true);
  assert.equal(isValidWebScreenshotUrl("file:///tmp/a.png"), false);
  assert.equal(isValidWebScreenshotUrl("javascript:alert(1)"), false);
  assert.equal(isValidWebScreenshotUrl("data:image/png;base64,AA=="), false);
  assert.equal(isValidWebScreenshotUrl("/home/user/a.png"), false);
  assert.equal(isValidWebScreenshotUrl("https://example.com/a b.png"), false);

  const lines = "https://cdn.example.com/1.png\n\nhttps://cdn.example.com/1.png\nhttps://cdn.example.com/2.webp";
  assert.equal(userScreenshotLinesError(lines), "");
  assert.deepEqual(parseUserScreenshotLines(lines), [
    "https://cdn.example.com/1.png",
    "https://cdn.example.com/2.webp",
  ]);
  assert.notEqual(userScreenshotLinesError("https://cdn.example.com/1.png\nfile:///etc/passwd"), "");
});

test("translation and development status parsers recognize canonical values only", () => {
  for (const val of TRANSLATION_STATUS_VALUES) {
    assert.equal(parseTranslationStatus(` ${val.toUpperCase()} `), val);
  }
  assert.equal(parseTranslationStatus("unknown"), "");
  for (const val of DEVELOPMENT_STATUS_VALUES) {
    assert.equal(parseDevelopmentStatus(` ${val.toUpperCase()} `), val);
  }
  assert.equal(parseDevelopmentStatus("finished"), "");
});

test("resolveDisplayedDevelopmentStatus prefers manual status with clear attribution", () => {
  const manual = resolveDisplayedDevelopmentStatus({
    development_status: "ongoing",
    thread_completed: 1,
  });
  assert.deepEqual(manual, {
    status: "ongoing",
    label: "Ongoing",
    tone: "ongoing",
    origin: "manual",
    attribution: "Your status",
  });

  const observed = resolveDisplayedDevelopmentStatus({
    development_status: "",
    thread_completed: 1,
  });
  assert.equal(observed?.origin, "observed");
  assert.equal(observed?.attribution, "Observed from source");
  assert.equal(observed?.label, "Completed");
  // The user's own status and the thread's use the same word.
  assert.equal(resolveDisplayedDevelopmentStatus({ development_status: "completed" })?.label, "Completed");

  assert.equal(resolveDisplayedDevelopmentStatus({ development_status: "", thread_completed: 0 }), null);
});

test("summarizePersonalRating averages rated categories separately from site ratings", () => {
  assert.equal(summarizePersonalRating({}), null);
  assert.deepEqual(
    summarizePersonalRating({ rating_graphics: 4, rating_story: 5, rating_fappability: 0, rating_gameplay: 0 }),
    { average: "4.5/5", ratedCount: 2 },
  );
});

test("publisher errors appear before a value could be truncated", () => {
  assert.equal(publisherError("🐈".repeat(200)), "");
  assert.notEqual(publisherError("x".repeat(201)), "");
});

test("manual screenshot fields reject malformed and excess entries before saving", () => {
  const urls = Array.from({ length: 50 }, (_, index) => `https://example.com/${index}.jpg`);
  assert.equal(userScreenshotLinesError([...urls, urls[0]].join("\n")), "");
  assert.notEqual(userScreenshotLinesError([...urls, "https://example.com/extra.jpg"].join("\n")), "");
  for (const url of ["https:example.com/a", "https:///example.com/a", "https://example.com/a\\b"]) {
    assert.equal(isValidWebScreenshotUrl(url), false, url);
  }
});

test("real ISO calendar years have the same meaning as in Python", () => {
  assert.equal(releaseDateError("0096-02-29"), "");
  assert.notEqual(releaseDateError("0000-01-01"), "");
});
