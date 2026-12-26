// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import type { CloseWorkItem } from "../services/api";
import {
  CLOSE_BEHAVIOR_OPTIONS,
  closeQuestion,
  closeWorkLine,
  createCloseRequestHandler,
  noTrayText,
  normalizeCloseBehavior,
  openPagePath,
} from "./closeRequest.ts";
import { confirmChoiceFirst, confirmQueue, confirmThreeWay, resolveConfirmation } from "./confirm.ts";

const item = (fields: Partial<CloseWorkItem>): CloseWorkItem => ({ kind: "download", job: "", count: 1, titles: [], restarts: 0, ...fields });

test("each kind of work says what quitting does to it", () => {
  assert.equal(closeWorkLine(item({ titles: ["Alpha"] })), "“Alpha” is not downloaded yet. It continues at the next start.");
  assert.equal(
    closeWorkLine(item({ count: 4, titles: ["A", "B", "C", "D"] })),
    "4 downloads are not finished: “A”, “B” and 2 more. They continue at the next start.",
  );
  assert.equal(closeWorkLine(item({ kind: "game", titles: ["Alpha"] })), "“Alpha” is running. Its playtime is not counted after quitting.");
  assert.equal(
    closeWorkLine(item({ kind: "files", job: "install", titles: ["Alpha"] })),
    "The install of “Alpha” is running. Quitting stops it, and you must start it again.",
  );
  assert.match(closeWorkLine(item({ kind: "files", job: "install" })), /^An install is running\. Quitting stops it/);
  for (const job of ["move", "copy", "uninstall", "saves", "tool", "something new"]) {
    assert.match(closeWorkLine(item({ kind: "files", job })), /Quitting/);
    assert.match(closeWorkLine(item({ kind: "files", job, count: 2, titles: ["A", "B"] })), /“A” and “B”.*Quitting/);
  }
  assert.match(closeWorkLine(item({ kind: "files", job: "copy", titles: ["A"] })), /“A” is being copied.*stay in their original folder\.$/);
  assert.match(closeWorkLine(item({ kind: "import" })), /Quitting stops it/);
  assert.match(closeWorkLine(item({ kind: "ui" })), /Quitting stops it/);
});

test("a download that cannot continue says that it starts over", () => {
  assert.equal(closeWorkLine(item({ titles: ["Alpha"], restarts: 1 })), "“Alpha” is not downloaded yet. It starts over at the next start.");
  assert.match(closeWorkLine(item({ count: 3, restarts: 3 })), /They start over at the next start\.$/);
  assert.match(closeWorkLine(item({ count: 3, restarts: 1 })), /1 of them starts over and the others continue\.$/);
  assert.match(closeWorkLine(item({ count: 4, restarts: 2 })), /2 of them start over and the others continue\.$/);
});

test("the question has the three answers and the checkbox", () => {
  const question = closeQuestion([item({ titles: ["Alpha"] }), item({ kind: "game", titles: ["Beta"] })]);
  assert.equal(question.title, "Keep wLib running?");
  assert.deepEqual([question.confirmLabel, question.secondaryLabel, question.checkboxLabel], ["Keep running", "Quit now", "Remember my choice"]);
  assert.match(question.message, /“Alpha”[^]*“Beta”/);
});

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

const setup = () => {
  const calls: unknown[] = [];
  const handle = createCloseRequestHandler({
    ask: confirmChoiceFirst,
    shown: async () => { calls.push("shown"); },
    answer: async (answer, remember) => { calls.push([answer, remember]); },
  });
  return { calls, handle };
};

test("two closes make one question, and both are confirmed", async () => {
  const { calls, handle } = setup();
  const first = handle([item({})]);
  await settle();
  await handle([item({})]);
  assert.equal(confirmQueue.length, 1);
  assert.deepEqual(calls, ["shown", "shown"]);
  resolveConfirmation(true, true, "confirm");
  await first;
  assert.deepEqual(calls.at(-1), ["keep", true]);

  // The next close asks again.
  const next = handle([item({})]);
  await settle();
  resolveConfirmation(false, false, "secondary");
  await next;
  assert.deepEqual(calls.slice(-2), ["shown", ["quit", false]]);
  const last = handle([item({})]);
  resolveConfirmation(false, true);
  await last;
  assert.deepEqual(calls.at(-1), ["cancel", true]);
});

test("the question comes before one that is already open", async () => {
  const { calls, handle } = setup();
  const other = confirmThreeWay({ title: "Other", message: "", confirmLabel: "OK" });
  const mine = handle([item({})]);
  assert.deepEqual(confirmQueue.map((entry) => entry.title), ["Keep wLib running?", "Other"]);
  await settle();
  resolveConfirmation(false);
  await mine;
  assert.deepEqual(calls.at(-1), ["cancel", false]);
  assert.equal(confirmQueue[0]?.title, "Other");
  resolveConfirmation(true);
  assert.equal(await other, "confirm");
});

test("an answer that fails leaves the next close working", async () => {
  let fail = true;
  const handle = createCloseRequestHandler({
    ask: async () => ({ action: "cancel", checked: false }),
    shown: async () => undefined,
    answer: async () => { if (fail) throw new Error("bridge"); },
  });
  await assert.rejects(handle([]), /bridge/);
  fail = false;
  await handle([]);
});

test("the setting", () => {
  assert.deepEqual(CLOSE_BEHAVIOR_OPTIONS.map((option) => option.value), ["ask", "finish", "tray", "quit"]);
  assert.equal(normalizeCloseBehavior("tray"), "tray");
  assert.equal(normalizeCloseBehavior("minimize"), "ask");
  assert.equal(noTrayText(true, "tray"), "");
  assert.match(noTrayText(false, "ask"), /this desktop has none\.$/);
  assert.match(noTrayText(false, "tray"), /finishes its work and then quits/);
});

test("only known pages open", () => {
  assert.equal(openPagePath({ path: "/downloads" }), "/downloads");
  assert.equal(openPagePath({ path: "/updates#app-update" }), "/updates#app-update");
  assert.equal(openPagePath({ path: "https://example.com" }), "");
  assert.equal(openPagePath(null), "");
});
