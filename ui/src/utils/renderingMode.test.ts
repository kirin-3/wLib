// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";

import {
  fallbackNote,
  formatFallbackDate,
  normalizeGraphicsFallback,
  normalizeGraphicsRendering,
  renderingRows,
} from "./renderingMode.ts";

test("the setting is Automatic unless it is exactly software", () => {
  assert.equal(normalizeGraphicsRendering("software"), "software");
  for (const value of ["auto", "", "Software", null, undefined, 1]) assert.equal(normalizeGraphicsRendering(value), "auto");
});

test("a fallback needs a time", () => {
  assert.deepEqual(normalizeGraphicsFallback({ at: "2026-12-14T10:00:00Z", reason: "qt-message", message: "Failed to create RHI" }), {
    at: "2026-12-14T10:00:00Z", reason: "qt-message", message: "Failed to create RHI",
  });
  assert.deepEqual(normalizeGraphicsFallback({ at: "2026-12-14T10:00:00Z" }), { at: "2026-12-14T10:00:00Z", reason: "crash", message: "" });
  for (const value of [null, undefined, "", {}, { at: "" }, { reason: "crash" }, "2026-12-14"]) assert.equal(normalizeGraphicsFallback(value), null);
});

test("dates and the Settings note", () => {
  assert.equal(formatFallbackDate("2026-12-14T23:30:00Z", "en-US", "UTC"), "December 14, 2026");
  assert.equal(formatFallbackDate("not a date"), "not a date");
  assert.equal(
    fallbackNote({ at: "2026-12-14T10:00:00Z", reason: "crash", message: "" }, "en-US", "UTC"),
    "wLib switched to software rendering after a GPU failure on December 14, 2026. Choose Automatic to try the GPU again.",
  );
});

test("Diagnostics rows for each reason", () => {
  const rows = (rendering: Parameters<typeof renderingRows>[0]) => renderingRows(rendering, "en-US", "UTC");
  assert.deepEqual(rows(undefined), [["Rendering", "Not available"], ["Rendering reason", "Not available"]]);
  assert.deepEqual(rows({}), [["Rendering", "Not available"], ["Rendering reason", "Not available"]]);
  assert.deepEqual(rows({ mode: "gpu", reason: "automatic", detail: "", fallback_at: "" }), [["Rendering", "GPU"], ["Rendering reason", "Automatic: Qt uses the GPU"]]);
  assert.deepEqual(rows({ mode: "software", reason: "setting", detail: "", fallback_at: "" })[1], ["Rendering reason", "Graphics rendering setting is Software"]);
  assert.deepEqual(rows({ mode: "software", reason: "fallback", detail: "Failed to create GBM buffer", fallback_at: "2026-12-14T10:00:00Z" }), [
    ["Rendering", "Software"],
    ["Rendering reason", "Switched to software after a GPU failure on December 14, 2026: Failed to create GBM buffer"],
  ]);
  assert.deepEqual(rows({ mode: "software", reason: "fallback", detail: "", fallback_at: "" })[1], ["Rendering reason", "Switched to software after a GPU failure"]);
  assert.deepEqual(rows({ mode: "software", reason: "environment", detail: "LIBGL_ALWAYS_SOFTWARE=1", fallback_at: "" })[1], ["Rendering reason", "Your environment asks for software rendering (LIBGL_ALWAYS_SOFTWARE=1)"]);
  assert.deepEqual(rows({ mode: "software", reason: "launcher:fallback:software", detail: "fallback:software", fallback_at: "" })[1], ["Rendering reason", "The wLib launcher chose software rendering (fallback:software)"]);
});
