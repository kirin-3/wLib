// SPDX-License-Identifier: GPL-3.0-or-later
import { useRouter } from "vue-router";
import type { ModSeed } from "../components/GameModsTab.vue";

/** The route that opens Game Detail on the Mods tab, optionally with a mod archive's preview. */
export function gameModsLocation(gameId: number, seed: ModSeed | null = null) {
  return {
    path: "/",
    query: {
      action: "open",
      gameId: String(gameId),
      tab: "mods",
      ...(seed ? { modArchive: seed.path, madeFor: seed.madeFor, jobId: seed.jobId } : {}),
    },
  };
}

/** Open Game Detail on the Mods tab, optionally with a mod archive's preview. */
export function useOpenGameMods() {
  const router = useRouter();
  return (gameId: number, seed: ModSeed | null = null) => router.push(gameModsLocation(gameId, seed));
}
