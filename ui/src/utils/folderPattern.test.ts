import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DEFAULT_FOLDER_PATTERN, folderPatternError, folderPatternExample, importPatternError, importPatternExample, unknownFolderTokens } from "./folderPattern.ts";

test("only unknown tokens are reported, each one once", () => {
  assert.deepEqual(unknownFolderTokens(DEFAULT_FOLDER_PATTERN), []);
  assert.deepEqual(unknownFolderTokens("{engine}/{title} v{version}"), []);
  assert.deepEqual(unknownFolderTokens("{bad}/{title}/{Title}\\{bad}{}"), ["{bad}", "{Title}", "{}"]);
  // Not a token for the installer either: these stay in the folder name.
  assert.deepEqual(unknownFolderTokens("{title/version}"), []);
});

test("the message names the token and the valid ones", () => {
  assert.equal(folderPatternError(DEFAULT_FOLDER_PATTERN), "");
  assert.equal(folderPatternError(""), "");
  assert.equal(folderPatternError("{bad}/{title}"), "wLib does not know {bad}. Use only {creator}, {title}, {version} and {engine}.");
  assert.match(folderPatternError("{bad}", true), /^wLib does not know \{bad\}, so new installs leave it out\. Use only/);
  assert.match(folderPatternError("{a}/{b}/{c}"), /^wLib does not know \{a\}, \{b\} and \{c\}\./);
});

test("the example follows the installer", () => {
  assert.equal(folderPatternExample(DEFAULT_FOLDER_PATTERN, "/games/"), "/games/Caribdis/Eternum/0.8");
  assert.equal(folderPatternExample("{bad}/{title}", ""), "~/games/Eternum");
  assert.equal(folderPatternExample("{bad}", ""), "~/games/Eternum");
  assert.equal(folderPatternExample("Games\\{engine}: {title}", "/g"), "/g/Games/Ren'Py_ Eternum");
});

test("an import refuses the same patterns as the backend, with the same messages", () => {
  const cases = JSON.parse(readFileSync(new URL("../../../tests/fixtures/import_patterns.json", import.meta.url), "utf8")) as {
    readable: string[]; refused: Record<string, string>;
  };
  assert.ok(cases.readable.length && Object.keys(cases.refused).length);
  for (const pattern of cases.readable) assert.equal(importPatternError(pattern), "", pattern);
  for (const [pattern, message] of Object.entries(cases.refused)) assert.equal(importPatternError(pattern), message, pattern);
});

test("the import example shows the folders that fit", () => {
  assert.equal(importPatternExample(DEFAULT_FOLDER_PATTERN), "Caribdis/Eternum/0.8");
  assert.equal(importPatternExample("\\{title} [{version}] [{creator}]\\"), "Eternum [0.8] [Caribdis]");
  assert.equal(importPatternExample(" {engine} / {title}/{title}-{version}"), "Ren'Py/Eternum/Eternum-0.8");
});
