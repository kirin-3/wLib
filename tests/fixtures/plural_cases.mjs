// SPDX-License-Identifier: GPL-3.0-or-later
// Writes plural_cases.json: `node tests/fixtures/plural_cases.mjs`. The plural
// forms and number marks of the languages in RULES (core/translation_files.py)
// come from the Intl of Node, so they do not depend on that table.
import { writeFileSync } from "node:fs";

const CODES = [
  "be", "bg", "ca", "cs", "da", "de", "el", "en", "es", "et", "fi", "fr", "hr", "hu", "id", "it", "ja", "ko", "lt", "lv",
  "ms", "nb", "nl", "pl", "pt", "pt-PT", "ro", "ru", "sk", "sl", "sr", "sv", "th", "tr", "uk", "vi", "zh-CN", "zh-TW",
];
const COUNTS = [...Array(33).keys(), 40, 99, 100, 101, 102, 103, 105, 110, 111, 112, 113, 119, 120, 121, 122, 1000, 1001, 1_000_000, 1_000_001, 2_000_000];
const NUMBERS = [[0, 0], [7, 0], [12.5, 1], [999.94, 1], [1234, 0], [1234.5, 1], [12_345, 0], [1_234_567.25, 2]];

const lines = CODES.map((code) => {
  const rules = new Intl.PluralRules(code);
  const forms = {};
  for (const count of COUNTS) (forms[rules.select(count)] ??= []).push(count);
  const numbers = NUMBERS.map(([value, digits]) =>
    [value, digits, value.toLocaleString(code, { minimumFractionDigits: digits, maximumFractionDigits: digits })]);
  return `  ${JSON.stringify(code)}: ${JSON.stringify({ forms, numbers })}`;
});
writeFileSync(new URL("plural_cases.json", import.meta.url), `{\n${lines.join(",\n")}\n}\n`);
