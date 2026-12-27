// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";

import { chineseScript, isWindows } from "./systemFonts.ts";

test("chineseScript: the first of Chinese, Japanese and Korean counts", () => {
  for (const languages of [["zh"], ["zh-CN", "zh", "en"], ["en-US", "zh-SG", "ja"], ["ZH-hans-HK"]]) assert.equal(chineseScript(languages), "simplified", languages.join());
  for (const languages of [["zh-TW"], ["en", "zh-HK"], ["zh-Hant"], ["zh-MO", "ja"]]) assert.equal(chineseScript(languages), "traditional", languages.join());
  for (const languages of [[], ["en"], ["ja", "zh-CN"], ["ko-KR", "zh"], ["za"]]) assert.equal(chineseScript(languages), null, languages.join());
});

test("isWindows: reads the system from the user agent", () => {
  assert.equal(isWindows("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) QtWebEngine/6.10.1 Chrome/134.0.0.0 Safari/537.36"), true);
  assert.equal(isWindows("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) QtWebEngine/6.10.1 Chrome/134.0.0.0 Safari/537.36"), false);
});
