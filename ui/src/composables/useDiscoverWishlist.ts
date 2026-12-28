// SPDX-License-Identifier: GPL-3.0-or-later
// Discover's Add to wishlist, shared by the preview dialog and the card menu.
// It adds the catalog game as wishlisted, shows the success message (with Undo
// when this call created the game), refreshes the library and fires
// `wlib-refresh-library` so Discover refreshes its cards. Callers keep their
// own focus, announcement and error display.
import { t } from "../i18n/index.ts";
import { api } from "../services/api";
import { gamesStore } from "./useGamesStore";
import { notify, notifyError, notifyUndo } from "../utils/toast";

export interface WishlistResult {
  added: boolean;
  /** The reason the add failed; empty when it worked. */
  error: string;
}

export interface WishlistOptions {
  /** Runs after each library refresh that this composable does. */
  onChange?: () => void;
}

export function useDiscoverWishlist(options: WishlistOptions = {}) {
  const refreshLibrary = async (): Promise<void> => {
    await gamesStore.refresh();
    window.dispatchEvent(new Event("wlib-refresh-library"));
    options.onChange?.();
  };

  // Undo removes the game again, only when this add created it; the backend
  // keeps a game that has a download or a game file by then.
  const undoWishlist = async (
    gameId: number,
    title: string,
    onUndone?: () => void | Promise<void>,
  ): Promise<void> => {
    const result = await api.discardDiscoverGame(gameId);
    if (!result.success) {
      notifyError(result.error || t("discover.wishlist.could_not_remove", { title }));
      return;
    }
    if (!result.removed) {
      notify(t("discover.wishlist.stays_in_your_library", { title }), "info");
      return;
    }
    await refreshLibrary();
    await onUndone?.();
  };

  /**
   * Adds the game; `onUndone` runs after Undo removed it again. `selected`
   * lists the identity keys to save (default: the preview's default).
   */
  const addToWishlist = async (
    key: string,
    title: string,
    onUndone?: () => void | Promise<void>,
    selected?: string[],
  ): Promise<WishlistResult> => {
    const result = await api.addDiscoverGame(key, selected);
    if (!result.success) return { added: false, error: result.error || t("discover.wishlist.could_not_add_the_game") };
    const message = t("discover.wishlist.is_on_your_wishlist", { title });
    if (result.created === true && typeof result.game_id === "number") {
      const gameId = result.game_id;
      notifyUndo(message, () => undoWishlist(gameId, title, onUndone));
    } else {
      notify(message, "success");
    }
    await refreshLibrary();
    return { added: true, error: "" };
  };

  return { addToWishlist, refreshLibrary };
}
