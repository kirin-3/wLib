// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { createCoverCopier, type CoverCopyPage } from "./coverCopies.ts";

const setup = (names: string[], page: Partial<CoverCopyPage> = {}) => {
  const waiting = [...names];
  const asked: number[][] = [];
  const saved: [string, string][] = [];
  const state = { paused: false, open: 0, mostOpen: 0 };
  const api = {
    getCoverCopyJob: async (ids: number[]) => {
      asked.push(ids);
      const name = waiting.shift();
      if (!name) return { success: true, job: null };
      state.mostOpen = Math.max(state.mostOpen, ++state.open);
      return { success: true, job: { token: name, type: "image/avif", data: name } };
    },
    saveCoverCopy: async (token: string, data: string) => { state.open--; saved.push([token, data]); return { success: true }; },
  };
  const run = createCoverCopier(api, {
    paused: () => state.paused,
    idle: async () => {},
    visibleGameIds: () => [7, 8],
    shrink: async (data) => `small ${data}`,
    ...page,
  });
  return { run, waiting, asked, saved, state, api };
};

test("copies all waiting covers, one at a time, and names the games on screen", async () => {
  const { run, asked, saved, state } = setup(["a", "b"]);
  await run();
  assert.deepEqual(saved, [["a", "small a"], ["b", "small b"]]);
  assert.deepEqual(asked, [[7, 8], [7, 8], [7, 8]]);
  assert.equal(state.mostOpen, 1);
});

test("a cover that cannot be read is answered with empty data and the rest goes on", async () => {
  const warn = console.warn;
  console.warn = () => {};
  try {
    const { run, saved } = setup(["bad", "b"], {
      shrink: async (data) => { if (data === "bad") throw new Error("decode"); return "ok"; },
    });
    await run();
    assert.deepEqual(saved, [["bad", ""], ["b", "ok"]]);
  } finally {
    console.warn = warn;
  }
});

test("a pause stops before the next cover and a later call continues", async () => {
  const { run, saved, state, asked } = setup(["a", "b", "c"], {
    shrink: async (data) => { if (data === "a") state.paused = true; return data; },
  });
  await run();
  assert.deepEqual(saved, [["a", "a"]]);
  assert.equal(asked.length, 1);
  await run();
  assert.equal(asked.length, 1);
  state.paused = false;
  await run();
  assert.deepEqual(saved.map(([token]) => token), ["a", "b", "c"]);
});

test("a pause that starts while the page waits for idle time opens no job", async () => {
  const { run, asked, state } = setup(["a"], { idle: async () => { state.paused = true; } });
  await run();
  assert.equal(asked.length, 0);
});

test("two calls at once work on one cover at a time", async () => {
  const { run, saved, state } = setup(["a", "b"]);
  await Promise.all([run(), run()]);
  assert.deepEqual(saved.map(([token]) => token), ["a", "b"]);
  assert.equal(state.mostOpen, 1);
});

test("a call during the last request looks again", async () => {
  const { run, waiting, saved, api } = setup([]);
  const ask = api.getCoverCopyJob;
  let first = true;
  api.getCoverCopyJob = async (ids) => {
    const answer = await ask(ids);
    if (first) { first = false; waiting.push("late"); void run(); }
    return answer;
  };
  await run();
  assert.deepEqual(saved.map(([token]) => token), ["late"]);
});

test("a failing bridge ends the run, and the next call tries again", async () => {
  const warn = console.warn;
  console.warn = () => {};
  try {
    const { run, saved, api } = setup(["a"]);
    const ask = api.getCoverCopyJob;
    api.getCoverCopyJob = async () => { throw new Error("gone"); };
    await run();
    api.getCoverCopyJob = ask;
    await run();
    assert.equal(saved.length, 1);
  } finally {
    console.warn = warn;
  }
});
