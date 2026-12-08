// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { f95ThreadUrl, lcThreadUrl } from "./threadLinks.ts";

test("thread URLs come from positive IDs only", () => {
  assert.equal(f95ThreadUrl(223393), "https://f95zone.to/threads/223393/");
  assert.equal(lcThreadUrl(1234), "https://lewdcorner.com/threads/1234/");
  for (const bad of [null, undefined, 0, -5, 1.5, Number.NaN]) {
    assert.equal(f95ThreadUrl(bad), "");
    assert.equal(lcThreadUrl(bad), "");
  }
});
