// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { dayText, dayTimeText } from "./dateText.ts";

// Newer ICU data puts a narrow no-break space before AM and PM.
const plain = (text: string) => text.replace(/\u202f/g, " ");

test("a date without a time is the same day in every time zone", () => {
  const before = process.env.TZ;
  try {
    for (const zone of ["America/Los_Angeles", "UTC", "Pacific/Auckland"]) {
      process.env.TZ = zone;
      assert.equal(dayText("2024-02-29", "en-US"), "Feb 29, 2024", zone);
      assert.equal(dayText("2025-01-01", "en-US"), "Jan 1, 2025", zone);
    }
  } finally {
    if (before === undefined) delete process.env.TZ;
    else process.env.TZ = before;
  }
});

test("a time shows as a local day, with or without the time of day", () => {
  assert.equal(dayText("2026-12-20T18:05:09", "en-US"), "Dec 20, 2026");
  assert.equal(plain(dayTimeText("2026-12-20T18:05:09", { locale: "en-US" })), "Dec 20, 2026, 6:05 PM");
  assert.equal(plain(dayTimeText("2026-12-20T18:05:09", { locale: "en-US", seconds: true })), "Dec 20, 2026, 6:05:09 PM");
});

test("a value that is no full date stays as written", () => {
  for (const value of ["2024", "2024-03", "2024-02-31", "TBA"]) assert.equal(dayText(value, "en-US"), value);
  assert.equal(dayText(""), "");
  assert.equal(dayText(null), "");
  assert.equal(dayTimeText(undefined), "");
});
