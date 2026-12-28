// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import { changePageLanguage, searchWithLanguage, type PageAccess } from "./languageChange.ts";
import { PAGE_STARTS, REQUEST_OPEN } from "./pageResume.ts";

const setup = (changes: Partial<PageAccess> = {}, search = "?build=1.0") => {
  const page = { search, loads: 0, waits: 0 };
  const access: PageAccess = {
    shown: { language: "en", from_file: false },
    blocker: () => "",
    load: () => { page.loads += 1; return Promise.resolve(true); },
    search: () => page.search,
    replaceSearch: (next) => { page.search = next; },
    wait: () => { page.waits += 1; return Promise.resolve(); },
    ...changes,
  };
  return { page, access };
};
const german = { language: "de", from_file: false };

test("a calm page loads again and leaves its address to the backend", async () => {
  const { page, access } = setup();
  assert.equal(await changePageLanguage(german, false, access), "loads");
  assert.deepEqual([page.loads, page.search], [1, "?build=1.0"]);
});

test("a page with something to lose stays, and the next one has the language", async () => {
  const { page, access } = setup({ blocker: () => "a field has unsaved input" });
  assert.equal(await changePageLanguage(german, false, access), "later");
  assert.deepEqual([page.loads, page.waits, page.search], [0, 0, "?build=1.0&lang=de"]);
  // The user chooses the old language again: nothing waits any more.
  assert.equal(await changePageLanguage({ language: "en", from_file: false }, false, access), "same");
  assert.deepEqual([page.loads, page.search], [0, "?build=1.0"]);
});

test("a status poll that is on its way does not count", async () => {
  let asked = 0;
  const { page, access } = setup({ blocker: () => (++asked < 4 ? REQUEST_OPEN : "") });
  assert.equal(await changePageLanguage(german, false, access), "loads");
  assert.equal(page.waits, 3);
  for (const reason of [REQUEST_OPEN, PAGE_STARTS]) {
    const slow = setup({ blocker: () => reason });
    assert.equal(await changePageLanguage(german, false, slow.access), "later");
    assert.equal(slow.page.waits, 40, "it waits two seconds, not for ever");
  }
});

test("when the backend cannot load the page, the change waits too", async () => {
  const { page, access } = setup({ load: () => Promise.resolve(false) });
  assert.equal(await changePageLanguage(german, false, access), "later");
  assert.equal(page.search, "?build=1.0&lang=de");
});

test("a corrected file loads the page again in the same language", async () => {
  const shown = { language: "de", from_file: true };
  const { page, access } = setup({ shown }, "?lang=de&langFile=1");
  assert.equal(await changePageLanguage(shown, true, access), "loads");
  assert.equal(page.loads, 1);
  assert.equal(await changePageLanguage(shown, false, access), "same");
  assert.equal(page.loads, 1);
});

test("only the language of the address changes", () => {
  const search = "?build=1.0%2Babc&gamingMode=1";
  const other = searchWithLanguage(search, { language: "zh-CN", from_file: true });
  assert.equal(other, `${search}&lang=zh-CN&langFile=1`);
  assert.equal(searchWithLanguage(other, { language: "en", from_file: false }), search);
  assert.equal(searchWithLanguage("?lang=de", { language: "en", from_file: false }), "");
});
