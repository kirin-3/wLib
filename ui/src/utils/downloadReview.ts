// SPDX-License-Identifier: GPL-3.0-or-later
import type { Router, RouteLocationNormalizedLoaded } from "vue-router";
import type { GameRecord } from "../services/api.ts";
import { resolveLibraryUpdateAction, type LibraryUpdateActionInput } from "./libraryUpdateAction.ts";

// The out-in transition can mount Updates after push() resolves. Key by the
// confirmed route object, which is unique even on a later Back/Forward visit.
const reviews = new WeakMap<RouteLocationNormalizedLoaded, ReadonlySet<number>>();

export async function openDownloadReview(router: Router, ids: ReadonlySet<number>) {
  if (!ids.size) return;
  const remove = router.afterEach((to, _from, failure) => {
    if (!failure && to.path === "/updates" && !to.redirectedFrom) reviews.set(to, ids);
  });
  try {
    await router.push("/updates");
  } finally {
    remove();
  }
}

export function takeDownloadReview(route: RouteLocationNormalizedLoaded) {
  const ids = reviews.get(route);
  reviews.delete(route);
  return ids;
}

// Call with available updates only. Ready archives belong to Install, and
// unfinished downloads to Downloads, just as on the Library card.
export function downloadReviewIds(
  updates: readonly GameRecord[],
  describe: (game: GameRecord) => LibraryUpdateActionInput,
  requested?: ReadonlySet<number>,
): Set<number> {
  const ids = new Set<number>();
  for (const game of updates) {
    if (requested && !requested.has(game.id)) continue;
    if (resolveLibraryUpdateAction(describe(game)).intent === "download") ids.add(game.id);
  }
  return ids;
}
