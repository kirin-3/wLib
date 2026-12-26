// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { createGamesStore, loadFailureMessage, reconcileGames } from "./gamesStore.ts";

interface Game { id: number; title: string; tags?: string[] }

const library = (): Game[] => [
  { id: 1, title: "Alpha", tags: ["a"] },
  { id: 2, title: "Beta" },
];

test("unchanged games keep their object and changed ones are replaced", () => {
  const snapshots = new WeakMap<object, string>();
  const first = reconcileGames<Game>([], library(), snapshots);
  const changed = library();
  changed[1].title = "Beta 2";
  const second = reconcileGames(first, changed, snapshots);
  assert.equal(second[0], first[0]);
  assert.notEqual(second[1], first[1]);
  assert.equal(second[1].title, "Beta 2");
});

test("refresh calls in one tick share one load", async () => {
  let loads = 0;
  const store = createGamesStore<Game>(async () => { loads++; return library(); });
  const results = await Promise.all([store.refresh(), store.refresh(), store.refresh()]);
  assert.deepEqual(results, [true, true, true]);
  assert.equal(loads, 1);
  assert.equal(store.loaded.value, true);
  assert.equal(store.games.value.length, 2);
});

test("a refresh during a load gets one more load after it", async () => {
  let loads = 0;
  let release: () => void = () => {};
  const store = createGamesStore<Game>(async () => {
    loads++;
    if (loads === 1) await new Promise<void>((resolve) => { release = resolve; });
    return [{ id: 1, title: `load ${loads}` }];
  });
  const first = store.refresh();
  await Promise.resolve();
  await Promise.resolve();
  const second = store.refresh();
  const third = store.refresh();
  assert.equal(second, third);
  release();
  await Promise.all([first, second]);
  assert.equal(loads, 2);
  assert.equal(store.games.value[0].title, "load 2");
});

test("an identical reload keeps the same array, so nothing renders again", async () => {
  const store = createGamesStore<Game>(async () => library());
  await store.refresh();
  const before = store.games.value;
  await store.refresh();
  assert.equal(store.games.value, before);
});

test("a failed load keeps the old list and reports false", async () => {
  let fail = false;
  const store = createGamesStore<Game>(async () => { if (fail) throw new Error("down"); return library(); });
  await store.refresh();
  fail = true;
  const originalError = console.error;
  console.error = () => {};
  try {
    assert.equal(await store.refresh(), false);
  } finally {
    console.error = originalError;
  }
  assert.equal(store.games.value.length, 2);
});

test("a failed load keeps its cause until the next good load", async () => {
  let fail: "" | "throw" | "result" = "throw";
  const store = createGamesStore<Game>(async () => {
    if (fail === "throw") throw new Error("database is locked\nTraceback (most recent call last): ...");
    if (fail === "result") return { success: false, error: "Disk full" };
    return library();
  });
  const originalError = console.error;
  console.error = () => {};
  try {
    assert.equal(await store.refresh(), false);
    assert.equal(store.error.value, "database is locked");
    assert.equal(store.loaded.value, false);
    fail = "result";
    assert.equal(await store.refresh(), false);
    assert.equal(store.error.value, "Disk full");
    assert.equal(store.games.value.length, 0);
  } finally {
    console.error = originalError;
  }
  fail = "";
  assert.equal(await store.refresh(), true);
  assert.equal(store.error.value, "");
});

test("load failure messages come from errors, bridge results and plain text", () => {
  assert.equal(loadFailureMessage(new Error("  boom  ")), "boom");
  assert.equal(loadFailureMessage({ name: "OperationalError", message: "no such table: games" }), "no such table: games");
  assert.equal(loadFailureMessage({ success: false, error: "Disk full" }), "Disk full");
  assert.equal(loadFailureMessage({ success: false }), "");
  assert.equal(loadFailureMessage("offline"), "offline");
  assert.equal(loadFailureMessage(null), "");
  assert.equal(loadFailureMessage(42), "");
});

test("patch replaces one game object and the next load restores server data", async () => {
  const store = createGamesStore<Game>(async () => library());
  await store.refresh();
  const [alpha, beta] = store.games.value;
  store.patch(1, { title: "Local" });
  assert.equal(store.games.value[0].title, "Local");
  assert.notEqual(store.games.value[0], alpha);
  assert.equal(store.games.value[1], beta);
  await store.refresh();
  assert.equal(store.games.value[0].title, "Alpha");
});

test("the loaded callback gets the current list", async () => {
  const seen: number[][] = [];
  const store = createGamesStore<Game>(async () => library(), (games) => seen.push(games.map((game) => game.id)));
  await store.refresh();
  assert.deepEqual(seen, [[1, 2]]);
});

// --- Partial refresh (refreshGames, design D8) ---

type ByIds = { success: boolean; games: Game[]; missing: number[] };

const deferred = <T,>() => {
  let resolve: (value: T) => void = () => {};
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
};

const partialStore = (server: Game[]) => {
  const calls: string[] = [];
  const store = createGamesStore<Game>(
    async () => { calls.push("full"); return server.map((game) => ({ ...game })); },
    () => {},
    async (ids) => {
      calls.push(`ids:${ids.join(",")}`);
      const games = server.filter((game) => ids.includes(game.id)).map((game) => ({ ...game }));
      return { success: true, games, missing: ids.filter((id) => !games.some((game) => game.id === id)) } satisfies ByIds;
    },
  );
  return { store, calls };
};

test("a partial refresh merges changed games and keeps the other objects", async () => {
  const server: Game[] = [{ id: 1, title: "Alpha" }, { id: 2, title: "Beta" }, { id: 3, title: "Gamma" }];
  const { store, calls } = partialStore(server);
  await store.refresh();
  const before = store.games.value;
  server[1] = { id: 2, title: "Beta 2" };
  assert.equal(await store.refreshGames([2]), true);
  assert.deepEqual(calls, ["full", "ids:2"]);
  assert.notEqual(store.games.value, before);
  assert.equal(store.games.value[0], before[0]);
  assert.equal(store.games.value[2], before[2]);
  assert.equal(store.games.value[1].title, "Beta 2");
  // Nothing changed: the same array stays.
  const same = store.games.value;
  await store.refreshGames([1]);
  assert.equal(store.games.value, same);
});

test("missing ids leave the list and new ids join it", async () => {
  const server: Game[] = [{ id: 1, title: "Alpha" }, { id: 2, title: "Beta" }];
  const { store } = partialStore(server);
  await store.refresh();
  server.splice(0, 1);
  server.push({ id: 7, title: "New" });
  await store.refreshGames([1, 7]);
  assert.deepEqual(store.games.value.map((game) => game.id), [2, 7]);
});

test("partial calls in one tick share one load; no ids load nothing", async () => {
  const { store, calls } = partialStore([{ id: 1, title: "A" }, { id: 2, title: "B" }]);
  await store.refresh();
  await Promise.all([store.refreshGames([1]), store.refreshGames([2, 1])]);
  assert.deepEqual(calls, ["full", "ids:1,2"]);
  assert.equal(await store.refreshGames([]), true);
  assert.deepEqual(calls, ["full", "ids:1,2"]);
});

test("a later full load wins over an older partial", async () => {
  const server: Game[] = [{ id: 1, title: "v1" }];
  const gate = deferred<void>();
  const calls: string[] = [];
  const store = createGamesStore<Game>(
    async () => { calls.push("full"); return server.map((game) => ({ ...game })); },
    () => {},
    async () => {
      calls.push("partial");
      const answer = { success: true, games: [{ id: 1, title: "partial v2" }], missing: [] };
      await gate.promise;
      return answer;
    },
  );
  await store.refresh();
  const partial = store.refreshGames([1]);
  await Promise.resolve(); await Promise.resolve();
  server[0] = { id: 1, title: "full v3" };
  const full = store.refresh();
  gate.resolve();
  await Promise.all([partial, full]);
  assert.deepEqual(calls, ["full", "partial", "full"]);
  assert.equal(store.games.value[0].title, "full v3");
});

test("an older full load does not overwrite a newer partial", async () => {
  const server: Game[] = [{ id: 1, title: "v1" }];
  const gate = deferred<void>();
  let fullLoads = 0;
  const store = createGamesStore<Game>(
    async () => {
      fullLoads++;
      const answer = server.map((game) => ({ ...game }));
      if (fullLoads === 2) await gate.promise;
      return answer;
    },
    () => {},
    async (ids) => ({ success: true, games: server.filter((game) => ids.includes(game.id)).map((game) => ({ ...game })), missing: [] }),
  );
  await store.refresh();
  const full = store.refresh();
  await Promise.resolve(); await Promise.resolve();
  // The full load read v1; the change happens after that read.
  server[0] = { id: 1, title: "v2" };
  const partial = store.refreshGames([1]);
  gate.resolve();
  await Promise.all([full, partial]);
  assert.equal(store.games.value[0].title, "v2");
});

test("a full request replaces waiting partials", async () => {
  const gate = deferred<void>();
  const calls: string[] = [];
  let fullLoads = 0;
  const store = createGamesStore<Game>(
    async () => {
      fullLoads++;
      calls.push("full");
      if (fullLoads === 2) await gate.promise;
      return [{ id: 1, title: `full ${fullLoads}` }];
    },
    () => {},
    async (ids) => { calls.push(`ids:${ids.join(",")}`); return { success: true, games: [], missing: [] }; },
  );
  await store.refresh();
  const running = store.refresh();
  await Promise.resolve(); await Promise.resolve();
  // Queued behind the running full load, then covered by a newer full request.
  const partial = store.refreshGames([1]);
  const replacing = store.refresh();
  gate.resolve();
  assert.equal(await partial, true);
  await Promise.all([running, replacing]);
  assert.deepEqual(calls, ["full", "full", "full"]);
  assert.equal(store.games.value[0].title, "full 3");
});

test("over the limit, a failed partial, or no by-id loader: a full load", async () => {
  const calls: string[] = [];
  const store = createGamesStore<Game>(
    async () => { calls.push("full"); return [{ id: 1, title: "A" }]; },
    () => {},
    async () => { calls.push("partial"); return { success: false, error: "boom" }; },
  );
  await store.refresh();
  await store.refreshGames(Array.from({ length: 201 }, (_, index) => index + 1));
  assert.deepEqual(calls, ["full", "full"]);
  assert.equal(await store.refreshGames([1]), false);
  // The failed partial load starts a full load by itself.
  await store.refresh();
  assert.deepEqual(calls.slice(2, 4), ["partial", "full"]);
  const plain = createGamesStore<Game>(async () => { calls.push("plain"); return []; });
  await plain.refreshGames([1]);
  assert.equal(calls.at(-1), "plain");
});

test("a load asks with the revision it has, and an unchanged list stays", async () => {
  const asked: string[] = [];
  const store = createGamesStore<Game>(async (known) => {
    asked.push(known);
    return known === "r1" ? { revision: "r1" } : { revision: "r1", games: library() };
  });
  assert.equal(await store.refresh(), true);
  const before = store.games.value;
  assert.equal(await store.refresh(), true);
  assert.deepEqual(asked, ["", "r1"]);
  assert.equal(store.games.value, before);
});

test("after a local change the whole list is asked again", async () => {
  const asked: string[] = [];
  const store = createGamesStore<Game>(
    async (known) => {
      asked.push(known);
      return known === "r1" ? { revision: "r1" } : { revision: "r1", games: library() };
    },
    () => {},
    async () => ({ success: true, games: [{ id: 2, title: "Beta 2" }], missing: [] }),
  );
  await store.refresh();
  store.patch(1, { title: "Local" });
  await store.refresh();
  assert.equal(store.games.value[0].title, "Alpha");
  await store.refreshGames([2]);
  assert.equal(store.games.value[1].title, "Beta 2");
  await store.refresh();
  assert.equal(store.games.value[1].title, "Beta");
  assert.deepEqual(asked, ["", "", ""]);
});

test("a change during a load does not survive the answer that nothing changed", async () => {
  const asked: string[] = [];
  let release: () => void = () => {};
  const store = createGamesStore<Game>(async (known) => {
    asked.push(known);
    if (known !== "r1") return { revision: "r1", games: library() };
    await new Promise<void>((resolve) => { release = resolve; });
    return { revision: "r1" };
  });
  await store.refresh();
  const second = store.refresh();
  await new Promise((resolve) => setTimeout(resolve));
  store.patch(1, { title: "Local" });
  release();
  assert.equal(await second, true);
  assert.equal(store.games.value[0].title, "Alpha");
  assert.deepEqual(asked, ["", "r1", ""]);
});
