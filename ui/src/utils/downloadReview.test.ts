// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { createMemoryHistory, createRouter } from "vue-router";
import type { GameRecord, DownloadQueueJob } from "../services/api.ts";
import { downloadReviewIds, openDownloadReview, takeDownloadReview } from "./downloadReview.ts";

test("review keeps only requested updates that still need and allow a download", () => {
  const updates = [1, 2, 3, 4, 5, 6].map(id => ({ id } as GameRecord));
  const jobs = new Map([[3, "running"], [4, "ready"]]);
  const ids = downloadReviewIds(updates, ({ id }) => ({
    canDownload: id !== 1,
    running: id === 2,
    downloadJob: jobs.has(id) ? { state: jobs.get(id) } as DownloadQueueJob : undefined,
  }), new Set([1, 2, 3, 4, 5, 7]));
  assert.deepEqual([...ids], [5]);
});

async function makeRouter() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: ["/", "/updates"].map(path => ({path, component: {}})),
  });
  await router.push("/");
  return router;
}

test("review survives a delayed mount and is consumed once", async () => {
  const router = await makeRouter();
  await openDownloadReview(router, new Set([42]));
  assert.deepEqual(takeDownloadReview(router.currentRoute.value), new Set([42]));
  assert.equal(takeDownloadReview(router.currentRoute.value), undefined);
});

test("a visit abandoned before mounting cannot replay on a later visit", async () => {
  const router = await makeRouter();
  await openDownloadReview(router, new Set([42]));
  await router.push("/");
  await router.push("/updates");
  assert.equal(takeDownloadReview(router.currentRoute.value), undefined);
});

test("cancelled and empty navigations leave no pending selection", async () => {
  const router = await makeRouter();
  const remove = router.beforeEach(() => false);
  await openDownloadReview(router, new Set([42]));
  remove();
  await openDownloadReview(router, new Set());
  assert.equal(router.currentRoute.value.path, "/");
  await router.push("/updates");
  assert.equal(takeDownloadReview(router.currentRoute.value), undefined);
});
