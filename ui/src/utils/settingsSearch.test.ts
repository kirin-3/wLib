// SPDX-License-Identifier: GPL-3.0-or-later
import { test } from "node:test";
import assert from "node:assert/strict";
import { matchSettings } from "./settingsSearch.ts";

const sections = [
  { id: "appearance", title: "Appearance", rows: [{ id: "theme", label: "Theme", keywords: "light dark" }] },
  { id: "renpy", title: "Ren'Py", rows: [{ id: "unpack", label: "Unpack", keywords: "archive" }, { id: "other", label: "Other", keywords: "" }] },
];

test("matches labels and keywords without case sensitivity", () => {
  assert.deepEqual(matchSettings(sections, "DARK"), { sectionIds: ["appearance"], rowIds: ["theme"] });
  assert.deepEqual(matchSettings(sections, "unpack"), { sectionIds: ["renpy"], rowIds: ["unpack"] });
});
test("a matching title shows all rows and empty results are possible", () => {
  assert.deepEqual(matchSettings(sections, "REN'PY"), { sectionIds: ["renpy"], rowIds: ["unpack", "other"] });
  assert.deepEqual(matchSettings(sections, "missing"), { sectionIds: [], rowIds: [] });
  assert.equal(matchSettings(sections, " ").rowIds.length, 3);
});

test("words can span a label, aliases and group context, with direct labels first", () => {
  const running = [{ id: "running", title: "Running games", rows: [
    { id: "setup", label: "Setup", keywords: "wine proton", context: "Check the path" },
    { id: "tool", label: "Tools", keywords: "wine path", context: "Proton" },
    { id: "runner", label: "Proton / Wine executable path", keywords: "" },
  ] }];
  assert.deepEqual(matchSettings(running, " PROTON   path ").rowIds, ["runner", "setup", "tool"]);
  assert.deepEqual(matchSettings(running, "path Wine").rowIds, ["runner", "tool", "setup"]);
  assert.deepEqual(matchSettings(running, "running setup").rowIds, ["setup"]);
  assert.deepEqual(matchSettings(running, "proton unknown").rowIds, []);
});

test("section names outrank incidental labels while specific queries keep their direct match", () => {
  const registry = [
    { id: "sources", title: "Sources", rows: [
      { id: "catalog", label: "Download the game catalog", keywords: "" },
      { id: "provider", label: "Steam", keywords: "provider" },
    ] },
    { id: "downloads", title: "Downloads", rows: [
      { id: "folder", label: "Folder", keywords: "" },
      { id: "queue", label: "Queue", keywords: "" },
    ] },
    { id: "steam", title: "Steam", rows: [{ id: "account", label: "Account", keywords: "" }] },
  ];
  assert.deepEqual(matchSettings(registry, " Download ").rowIds, ["folder", "queue", "catalog"]);
  assert.deepEqual(matchSettings(registry, "Steam").rowIds, ["account", "provider"]);
  assert.deepEqual(matchSettings(registry, "steam provider").rowIds, ["provider"]);
  assert.deepEqual(matchSettings(registry, "download catalog").rowIds, ["catalog"]);
});

test("a phrase in the keywords counts like the label", () => {
  const running = [{ id: "running-games", title: "Running games", rows: [
    { id: "runner", label: "Default runner (Wine / Proton)", keywords: "wine path proton path" },
    { id: "prefix", label: "Default Wine prefix path", keywords: "" },
  ] }];
  assert.deepEqual(matchSettings(running, "wine path").rowIds, ["runner", "prefix"]);
  assert.deepEqual(matchSettings(running, "path wine").rowIds, ["prefix", "runner"]);
});

/** The rows of the page as another language gives them: the label, and the words that `searchWords()` adds. */
const translated = (label: string, english: string, keywords = "") => ({ id: english, label, keywords: `${keywords} ${english}` });

test("another language finds the English label, keywords, group and section too", () => {
  const turkish = [{ id: "running-games", title: "Oyunları çalıştırma", words: "Running games", rows: [
    { ...translated("Kayıt yedekleri", "Save backups to keep"), context: "Yedekler Automatic save backups" },
    translated("Vekil sunucu", "Network", "vekil proxy socks"),
  ] }];
  assert.deepEqual(matchSettings(turkish, "proxy").rowIds, ["Network"]);
  assert.deepEqual(matchSettings(turkish, "backup").rowIds, ["Save backups to keep"]);
  assert.deepEqual(matchSettings(turkish, "automatic").rowIds, ["Save backups to keep"]);
  assert.deepEqual(matchSettings(turkish, "running games").rowIds, ["Save backups to keep", "Network"]);
});

test("another language finds its own words, in any case, without accents and as a part of a word", () => {
  const rows = [translated("Download-Ordner", "Downloads folder"), translated("İndirme klasörü", "Downloads folder (tr)"), translated("下载文件夹", "Downloads folder (zh)")];
  const page = [{ id: "downloads", title: "", rows }];
  assert.deepEqual(matchSettings(page, "ordner").rowIds, ["Downloads folder"]);
  for (const typed of ["indirme", "INDIRME", "İNDİRME", "klasoru"]) assert.deepEqual(matchSettings(page, typed).rowIds, ["Downloads folder (tr)"], typed);
  assert.deepEqual(matchSettings(page, "文件").rowIds, ["Downloads folder (zh)"]);
});
