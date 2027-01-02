// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import { readCoverText } from "./coverLink.ts";

const linux = (text: string) => readCoverText(text, false);
const windows = (text: string) => readCoverText(text, true);

test("nothing and spaces are empty", () => {
  for (const text of ["", "   ", "\n"]) assert.deepEqual(linux(text), { kind: "empty" });
});

test("a web link loses outer spaces and keeps only its scheme in lower case", () => {
  for (const read of [linux, windows]) {
    assert.deepEqual(read(" HTTPS://i.imgur.com/Abc.png "), { kind: "link", link: "https://i.imgur.com/Abc.png" });
    assert.deepEqual(read("http://nas.local:8080/a.png"), { kind: "link", link: "http://nas.local:8080/a.png" });
  }
});

test("text that is no full link is refused", () => {
  for (const text of ["i.imgur.com/abc.png", "https://", "https:/a.png", "ftp://a.example/a.png", "data:image/png;base64,AA", "covers/a.png", "a"]) {
    assert.deepEqual(linux(text), { kind: "other" }, text);
    assert.deepEqual(windows(text), { kind: "other" }, text);
  }
});

test("paths depend on the system", () => {
  assert.deepEqual(linux(" /home/user/a b.png "), { kind: "path", path: "/home/user/a b.png" });
  assert.deepEqual(linux("~/covers/a.png"), { kind: "path", path: "~/covers/a.png" });
  assert.deepEqual(linux("Z:\\covers\\a.png"), { kind: "other" });
  assert.deepEqual(linux("\\\\NAS\\covers\\a.png"), { kind: "other" });
  assert.deepEqual(windows("Z:\\covers\\a.png"), { kind: "path", path: "Z:\\covers\\a.png" });
  assert.deepEqual(windows("z:/covers/a.png"), { kind: "path", path: "z:/covers/a.png" });
  assert.deepEqual(windows("\\\\NAS\\covers\\a.png"), { kind: "path", path: "\\\\NAS\\covers\\a.png" });
  assert.deepEqual(windows("/home/user/a.png"), { kind: "other" });
  assert.deepEqual(windows("Z:covers\\a.png"), { kind: "other" });
});

test("file addresses become paths", () => {
  assert.deepEqual(linux("file:///home/user/covers/a%20b.png"), { kind: "path", path: "/home/user/covers/a b.png" });
  assert.deepEqual(linux("FILE://localhost/a.png"), { kind: "path", path: "/a.png" });
  assert.deepEqual(linux("file://NAS/covers/a.png"), { kind: "other" });
  assert.deepEqual(windows("file:///Z:/covers/a.png"), { kind: "path", path: "Z:\\covers\\a.png" });
  assert.deepEqual(windows("file://NAS/covers/a.png"), { kind: "path", path: "\\\\NAS\\covers\\a.png" });
  for (const text of ["file:", "file:///%zz", "file://"]) assert.deepEqual(linux(text), { kind: "other" }, text);
});
