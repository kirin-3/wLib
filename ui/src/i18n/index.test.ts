// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { afterEach, test } from "node:test";
import {
  foldForSearch, formatDate, formatDateTime, formatFixed, formatList, formatLocale, formatLocaleFor, formatNumber, formatTime, pageLanguage, searchWords, t, tCount,
  tCountPlain, useLanguage, type CountName, type TextName,
} from "./index.ts";

const json = (path: string) => JSON.parse(readFileSync(new URL(`../../../${path}`, import.meta.url), "utf8")) as Record<string, string>;
const german = json("tests/fixtures/locales/de.json");
const polish = json("tests/fixtures/locales/pl.json");
afterEach(() => useLanguage("en", {}, []));

test("the page has the plural forms and number marks of the shared cases", () => {
  type Cases = Record<string, { forms: Record<string, number[]>; numbers: [number, number, string][] }>;
  const cases = json("tests/fixtures/plural_cases.json") as unknown as Cases;
  assert.ok(Object.keys(cases).length > 30);
  for (const [code, { forms, numbers }] of Object.entries(cases)) {
    // Each form as its own text.
    const texts = Object.fromEntries(Object.keys(forms).map((form) => [`stats.sessions_${form}`, form]));
    useLanguage(code, texts, []);
    for (const [form, counts] of Object.entries(forms)) for (const count of counts) assert.equal(tCount("stats.sessions", count), form, `${code} ${count}`);
    if (code === "en") continue; // follows the computer, see below
    for (const [value, decimals, text] of numbers) {
      assert.equal(formatNumber(value, { minimumFractionDigits: decimals, maximumFractionDigits: decimals }), text, `${code} ${value}`);
    }
  }
});

test("a text without a translation shows in English", () => {
  useLanguage("de", german, []);
  assert.equal(pageLanguage(), "de");
  assert.equal(t("tray.open"), "wLib öffnen");
  assert.equal(t("tray.quit"), "Quit wLib", "empty in the file");
  assert.equal(t("stats.title"), "Stats", "not in the file");
});

test("a missing form shows the English one for that number", () => {
  useLanguage("pl", polish, []);
  assert.deepEqual([1, 3, 5, 22].map((count) => tCount("tray.status.downloads", count)), ["1 pobieranie", "3 pobierania", "5 downloads", "22 pobierania"]);
  assert.equal(tCount("stats.sessions", 5), "5 sessions");
  // English has another form for 1 than the form that is missing here.
  useLanguage("pl", {}, []);
  assert.equal(tCount("stats.sessions", 1), "1 session");
});

test("values go in once, wherever the translation puts them", () => {
  useLanguage("de", { "stats.date_range": "{{end}} seit {{start}}", "stats.sessions_other": "viele Sitzungen" }, []);
  assert.equal(t("stats.date_range", { start: "{{end}} $& <b>", end: "$1 {{start}}" }), "$1 {{start}} seit {{end}} $& <b>");
  assert.equal(tCount("stats.sessions", 2), "viele Sitzungen");
});

test("a name or value that is not there is an error in the tests", () => {
  for (const wrong of ["stats.nothing", "constructor", "__proto__"]) assert.throws(() => t(wrong as TextName), wrong);
  assert.throws(() => tCount("stats.title" as CountName, 1));
  assert.throws(() => t("stats.date_range", { start: "x" }), /got no value for "end"/);
});

test("numbers and dates take the region of the computer when it is one of the language", () => {
  assert.equal(formatLocaleFor("de", ["de-AT", "en"]), "de-AT");
  assert.equal(formatLocaleFor("de", ["en-US", "de-CH"]), "de-CH");
  assert.equal(formatLocaleFor("de", ["en-US"]), "de");
  assert.equal(formatLocaleFor("zh-CN", ["zh-TW"]), "zh-CN");
  const january = new Date(2027, 0, 5);
  useLanguage("de", german, ["de-AT"]);
  assert.equal(formatDate(january, { month: "long" }), "Jänner");
  useLanguage("de", german, ["en-US"]);
  assert.equal(formatDate(january, { month: "long", year: "numeric" }), "Januar 2027");
  assert.equal(formatDate(new Date(2027, 2, 1), { month: "long", year: "numeric" }), "März 2027");
});

test("English keeps the format of the computer", () => {
  useLanguage("en", {}, ["de-DE"]);
  assert.equal(formatLocale(), undefined);
  assert.equal(formatNumber(1234.5), (1234.5).toLocaleString());
  assert.equal(formatLocaleFor("en-XA", ["de"]), undefined);
});

test("English on a German computer looks as before", () => {
  // The tests run in the format of this computer, so a helper must give the same as the plain call, whatever it is.
  useLanguage("en", {}, ["de-DE"]);
  const day = new Date(2027, 2, 5, 16, 7, 9);
  const short = { dateStyle: "medium", timeStyle: "short" } as const;
  for (const n of [0, 1.25, 12.345, 1234.5, 1234567]) {
    assert.equal(formatFixed(n, 1), n.toFixed(1));
    assert.equal(formatFixed(n), n.toFixed(0));
    assert.equal(formatNumber(n), n.toLocaleString());
    assert.equal(formatNumber(n, undefined, "en-US"), n.toLocaleString("en-US"));
  }
  assert.equal(formatFixed(1234.5, 1), "1234.5");
  assert.equal(formatNumber(1234.5, undefined, "de"), "1.234,5", "the third value is the locale for English");
  assert.equal(formatTime(day), day.toLocaleTimeString());
  assert.equal(formatDateTime(day), day.toLocaleString());
  assert.equal(formatDateTime(day, short), day.toLocaleString(undefined, short));
  assert.equal(formatDate(day), day.toLocaleDateString());
  assert.equal(tCount("stats.games", 1234), `${(1234).toLocaleString()} games`);
  assert.equal(tCountPlain("stats.games", 1234), "1234 games");
});

test("another language has its own marks", () => {
  useLanguage("de", german, []);
  assert.equal(formatFixed(12.5, 1), "12,5");
  assert.equal(formatFixed(1234), "1.234");
  assert.equal(formatNumber(1234.5, undefined, "en-US"), "1.234,5");
  assert.equal(tCountPlain("stats.games", 1234), "1.234 games");
  useLanguage("tr", {}, []);
  assert.equal(formatFixed(1234.5, 1), "1.234,5");
  assert.equal(formatNumber(0.5, { style: "percent" }), "%50");
  assert.equal(formatTime(new Date(2027, 2, 5, 16, 7), { timeStyle: "short" }), "16:07");
});

test("a list in a sentence", () => {
  const lists = [["A"], ["A", "B"], ["A", "B", "C"]];
  assert.deepEqual(lists.map((items) => formatList(items)), ["A", "A and B", "A, B and C"]);
  assert.deepEqual(lists.map((items) => formatList(items, "conjunction", "en")), ["A", "A and B", "A, B, and C"]);
  assert.deepEqual(lists.map((items) => formatList(items, "disjunction")), ["A", "A or B", "A, B or C"]);
  useLanguage("de", german, []);
  assert.deepEqual(lists.map((items) => formatList(items)), ["A", "A und B", "A, B und C"]);
});

test("search words are there in the language and in English", () => {
  const label = "settings.language.label", help = "settings.language.help";
  assert.equal(searchWords(help, label), t(help), "English: the label is on the page");
  assert.equal(searchWords("", label), "");
  useLanguage("de", { [label]: "Sprache", [help]: "Wörter" }, []);
  assert.equal(searchWords(help, label), "Wörter Text that is not translated yet shows in English. Language");
  assert.equal(searchWords("", label), "Language");
});

test("letters are compared without case and accents", () => {
  assert.deepEqual(["İndirme", "indirme", "INDIRME", "ındirme"].map(foldForSearch), Array(4).fill("indirme"));
  assert.equal(foldForSearch("Größe Écran"), "große ecran");
  assert.equal(foldForSearch("다운로드 下载"), "다운로드 下载");
});
