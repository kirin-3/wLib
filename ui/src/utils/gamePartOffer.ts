// SPDX-License-Identifier: GPL-3.0-or-later
// "Add this file to that game as a part": asked when a thread the user enters
// belongs to another library game. AddGamePartDialog.vue (in App.vue) shows it.
import { shallowRef } from "vue";

export interface GamePartOffer {
  /** The library game that has the thread. */
  gameId: number;
  title: string;
  /** The executable that becomes a part of it. */
  exePath: string;
  /** The version of the file, when it is known. */
  version?: string;
}

interface OpenOffer extends GamePartOffer {
  resolve: (name: string | null) => void;
}

export const gamePartOffer = shallowRef<OpenOffer | null>(null);

/** Resolves with the name of the added part, or null when the user cancelled. */
export const offerGamePart = (offer: GamePartOffer): Promise<string | null> =>
  new Promise((resolve) => {
    gamePartOffer.value?.resolve(null);
    gamePartOffer.value = { ...offer, resolve };
  });

export const closeGamePartOffer = (name: string | null): void => {
  const offer = gamePartOffer.value;
  gamePartOffer.value = null;
  offer?.resolve(name);
};
