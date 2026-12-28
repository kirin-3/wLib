// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { useLanguage } from "../i18n/index.ts";
import { editIdList, SPOKEN_HELP_MAX, splitHelp } from "./helpText.ts";

test("short help is spoken in full", () => {
  assert.deepEqual(splitHelp("Seeding shares the files with others. It runs only while wLib is open."),
    ["Seeding shares the files with others. It runs only while wLib is open.", ""]);
  assert.deepEqual(splitHelp(""), ["", ""]);
});

test("long help is spoken up to the last whole sentence that fits", () => {
  const help = "Which wLib games appear as Steam shortcuts. At the next sync, wLib removes the shortcuts and artwork of all other games. To mark a game, turn on Show in Steam on its Launch tab.";
  const [spoken, rest] = splitHelp(help);
  assert.equal(spoken, "Which wLib games appear as Steam shortcuts. At the next sync, wLib removes the shortcuts and artwork of all other games.");
  assert.equal(spoken + rest, help);
  assert.ok(spoken.length <= SPOKEN_HELP_MAX);
});

test("one long first sentence stays whole", () => {
  const first = `Stop ${"requests, ".repeat(20)}now.`;
  assert.deepEqual(splitHelp(`${first} Cached files stay.`), [first, " Cached files stay."]);
});

test("a dot inside a name does not end a sentence", () => {
  assert.deepEqual(splitHelp("Links to itch.io pages and Flash (.swf) games.", 10), ["Links to itch.io pages and Flash (.swf) games.", ""]);
});

test("help in another language ends its sentences its own way", (context) => {
  context.after(() => useLanguage("en", {}, []));
  useLanguage("zh-Hans", {}, []);
  assert.deepEqual(splitHelp("下载会继续。关闭窗口后停止。", 7), ["下载会继续。", "关闭窗口后停止。"]);
  useLanguage("tr", {}, []);
  assert.deepEqual(splitHelp("Dosyalar kalır. İndirme sürer. Şimdi biter.", 32), ["Dosyalar kalır. İndirme sürer.", " Şimdi biter."]);
});

test("an id list keeps the ids of others", () => {
  assert.equal(editIdList(null, ["help"]), "help");
  assert.equal(editIdList("warning", ["help"]), "help warning");
  assert.equal(editIdList("help warning", ["help", "error"]), "help error warning");
  assert.equal(editIdList("help error warning", ["help"], ["help", "error"]), "help warning");
  assert.equal(editIdList("help", [], ["help"]), "");
});
