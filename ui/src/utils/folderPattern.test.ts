import test from "node:test";
import assert from "node:assert/strict";
import { DEFAULT_FOLDER_PATTERN, folderPatternError, folderPatternExample, unknownFolderTokens } from "./folderPattern.ts";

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
