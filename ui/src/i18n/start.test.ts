// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";
import { pageLanguage, t, useLanguage } from "./index.ts";
import { startLanguage, type StartSources } from "./start.ts";

const reports: string[] = [];
const sources = (changes: Partial<StartSources> = {}): StartSources => ({
  own: (code) => (code === "de" ? Promise.resolve({ "stats.title": "Statistik" }) : null),
  tried: () => Promise.resolve({ "stats.title": "Zahlen" }),
  report: (error) => reports.push(String(error)),
  ...changes,
});
beforeEach(() => { useLanguage("en", {}, []); reports.length = 0; });

test("an address without a language is an English page and loads nothing", async () => {
  const never = () => { throw new Error("nothing may load"); };
  for (const search of ["", "?build=1.0&gamingMode=1", "?lang=", "?lang=..%2Fde", "?lang=<b>", "?lang=en"]) {
    assert.equal(await startLanguage(search, sources({ own: never, tried: never })), "en", search);
    assert.equal(t("stats.title"), "Stats");
  }
  assert.deepEqual(reports, []);
});

test("a language of wLib", async () => {
  assert.equal(await startLanguage("?build=1.0&lang=de", sources()), "de");
  assert.deepEqual([pageLanguage(), t("stats.title")], ["de", "Statistik"]);
});

test("without its texts the page starts in English and says so in the log", async () => {
  assert.equal(await startLanguage("?lang=fr", sources()), "en");
  assert.equal(await startLanguage("?lang=de", sources({ own: () => Promise.reject(new Error("no such file")) })), "en");
  assert.equal(pageLanguage(), "en");
  assert.equal(reports.length, 2);
  assert.match(reports[1] ?? "", /no such file/);
});

test("the texts of a tried file come from the backend", async () => {
  assert.equal(await startLanguage("?lang=tr&langFile=1", sources()), "tr");
  assert.equal(t("stats.title"), "Zahlen");
  // A copy of the English file.
  assert.equal(await startLanguage("?langFile=1", sources()), "en");
  assert.equal(t("stats.title"), "Zahlen");
});

test("without an answer of the backend the page starts with the texts of wLib", async () => {
  const silent = sources({ tried: () => new Promise(() => {}), waitMs: 10 });
  assert.equal(await startLanguage("?lang=de&langFile=1", silent), "de");
  assert.equal(t("stats.title"), "Statistik");
  assert.match(reports[0] ?? "", /in time/);
  assert.equal(await startLanguage("?lang=tr&langFile=1", sources({ tried: () => Promise.reject(new Error("x")) })), "en");
});
