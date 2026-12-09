// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import type { DlsitePurchaseItem, DlsitePurchasePreview } from "../services/api.ts";
import {
  defaultSelection,
  importResultText,
  otherWorksText,
  readProgressText,
  selectableWorknos,
  selectionSummary,
  toggleWorkno,
} from "./dlsitePurchases.ts";

const item = (workno: string): DlsitePurchaseItem => ({ workno, title: workno, original_title: "", developer: "", image_url: "" });
const items = (prefix: string, count: number) => Array.from({ length: count }, (_, n) => item(`${prefix}${n}`));

// The spec's preview: 10 games, 6 new, 3 to link, 1 already linked.
const preview: DlsitePurchasePreview = {
  groups: { new: items("N", 6), link: items("L", 3), linked: items("K", 1), ambiguous: items("A", 1) },
  other_works: 12,
  total: 11,
};

test("new and link rows start selected; linked and ambiguous rows cannot be chosen", () => {
  assert.equal(defaultSelection(preview).length, 9);
  const selectable = selectableWorknos(preview);
  assert.ok(selectable.has("N0") && selectable.has("L2"));
  assert.ok(!selectable.has("K0") && !selectable.has("A0"));
  assert.equal(selectionSummary(preview, defaultSelection(preview)), "6 to add, 3 to link");
});

test("a row can be cleared and chosen again", () => {
  const cleared = toggleWorkno(defaultSelection(preview), "N0", false);
  assert.equal(selectionSummary(preview, cleared), "5 to add, 3 to link");
  assert.equal(toggleWorkno(cleared, "N0", true).length, 9);
  assert.equal(toggleWorkno(cleared, "N1", true).length, 8, "no duplicate");
});

test("texts", () => {
  assert.equal(otherWorksText(12), "12 other works, such as voice and manga, are not games.");
  assert.equal(otherWorksText(0), "");
  assert.equal(importResultText(6, 3), "6 games added to your wishlist, 3 games got a DLsite link.");
  assert.equal(importResultText(0, 0), "Nothing was imported.");
  assert.equal(readProgressText({ step: "works", done: 100, total: 163 }), "Reading purchase details: 100 of 163…");
  assert.equal(readProgressText({}), "Checking your DLsite sign-in…");
});
