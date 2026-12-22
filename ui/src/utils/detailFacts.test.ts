// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { detailFacts, playtimeText, type DetailFactValues } from "./detailFacts.ts";

const empty: DetailFactValues = {
  rating: { label: "Rating", value: "", note: "" },
  playtimeSeconds: 0,
  lastPlayed: "",
  releaseDate: "",
  languages: "",
  translation: "",
  development: { value: "", note: "" },
  exeModified: "",
  threadUpdated: "",
};

test("a game without facts shows none", () => {
  assert.deepEqual(detailFacts(empty), []);
  assert.deepEqual(detailFacts({ ...empty, playtimeSeconds: null, releaseDate: "  " }), []);
});

test("only facts with a value show, stats first", () => {
  const facts = detailFacts({
    ...empty,
    rating: { label: "F95 rating", value: "4.6/5", note: "312 reviews" },
    playtimeSeconds: 7200,
    languages: "English",
    threadUpdated: "Dec 1, 2026",
  });
  assert.deepEqual(facts.map((fact) => fact.id), ["rating", "playtime", "languages", "thread-updated"]);
  assert.equal(facts[0]?.note, "312 reviews");
  assert.deepEqual(facts.filter((fact) => fact.wideOnly).map((fact) => fact.id), ["thread-updated"]);
});

test("a short playtime never shows as 0.0 hrs", () => {
  assert.equal(playtimeText(0), "");
  assert.equal(playtimeText(undefined), "");
  assert.equal(playtimeText(20), "Under 0.1 hrs");
  assert.equal(playtimeText(180), "0.1 hrs");
  assert.equal(playtimeText(3600), "1.0 hrs");
  assert.equal(playtimeText(9000), "2.5 hrs");
});
