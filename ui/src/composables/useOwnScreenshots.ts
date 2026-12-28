// SPDX-License-Identifier: GPL-3.0-or-later
// Adding, moving and removing the user's own screenshots in the game details.
// A removed file is only hidden until its Undo offer ends, so what is hidden
// lives here and not in the dialog: the dialog can close during the offer.
import { computed, reactive, ref, shallowRef, watch, type Ref } from "vue";
import { t } from "../i18n/index.ts";
import { api, type GameScreenshot, type GameScreenshotsResponse, type OwnScreenshotsResponse } from "../services/api";
import { displayScreenshots } from "../utils/screenshots";
import {
  MAX_SCREENSHOT_BYTES,
  TOO_LARGE_REASON,
  addedMessage,
  isTextTarget,
  moveOwnItem,
  ownItems,
  pastedImages,
  withOwnOrder,
  type RefusedScreenshot,
} from "../utils/ownScreenshots";
import { errorReason, notify, notifyError, notifyUndo } from "../utils/toast";
import { useEventListener } from "./useEventListener";
import { openModalCount } from "./useNativeDrop";

const hiddenItems = reactive(new Map<number, Set<string>>());
/** The newest gallery after a change, for the dialog that shows this game. */
const changed = shallowRef<{ gameId: number; gallery: GameScreenshotsResponse } | null>(null);
const addingTo = ref<number | null>(null);

const hide = (gameId: number, item: string) => {
  hiddenItems.set(gameId, new Set([...(hiddenItems.get(gameId) ?? []), item]));
};
const unhide = (gameId: number, item: string) => {
  const rest = new Set(hiddenItems.get(gameId) ?? []);
  rest.delete(item);
  if (rest.size) hiddenItems.set(gameId, rest);
  else hiddenItems.delete(gameId);
};

let running = 0;
let started = 0;

/**
 * Run one change and show its gallery. When another change ran at the same
 * time, read the gallery again: either answer could be the older one.
 * `stale` tells that a newer order waits, so this answer must not show.
 */
async function change(
  gameId: number,
  call: () => Promise<OwnScreenshotsResponse>,
  stale: () => boolean = () => false,
): Promise<OwnScreenshotsResponse> {
  const alone = running === 0;
  const mine = ++started;
  running++;
  let result: OwnScreenshotsResponse;
  try { result = await call(); }
  finally { running--; }
  if (!result?.success || result.cancelled) return result;
  const fresh = alone && started === mine ? result : await api.getGameScreenshots(gameId);
  if (fresh.success && fresh.screenshots && !stale()) changed.value = { gameId, gallery: fresh };
  return result;
}

const reload = async (gameId: number) => {
  const gallery = await api.getGameScreenshots(gameId);
  if (gallery.success && gallery.screenshots) changed.value = { gameId, gallery };
};

/** Say what an add did, and why images were refused. */
export function reportAdded(added: number, refused: readonly RefusedScreenshot[]): void {
  if (!added && !refused.length) return;
  const { text, failed } = addedMessage(added, refused);
  notify(text, failed ? "error" : "success");
}

/** Show "Adding…" on a game while the bridge copies several dropped images. */
export async function whileAddingDropped<T>(gameId: number, work: () => Promise<T>): Promise<T> {
  // Another add runs: it shows its own state, and the backend does them in turn.
  if (addingTo.value !== null) return work();
  addingTo.value = gameId;
  try { return await work(); }
  finally { addingTo.value = null; }
}

/** Several images dropped on an open game: the bridge added them already. */
export function showDroppedScreenshots(gameId: number, result: OwnScreenshotsResponse): void {
  if (result.screenshots) changed.value = { gameId, gallery: result };
  reportAdded(result.added?.length ?? 0, result.refused ?? []);
}

const GONE = new Set(["screenshot_not_found", "game_not_found"]);

/** The Undo offer of a removed file ended: delete the copy now. */
async function deleteFile(gameId: number, item: string): Promise<void> {
  try {
    const result = await change(gameId, () => api.removeGameScreenshot(gameId, item));
    if (!result.success) {
      if (GONE.has(result.error_code ?? "")) await reload(gameId);
      else notifyError(t("game.screenshots.screenshot_was_not_removed", { reason: errorReason(result.error) }));
    }
  } catch (error) {
    notifyError(t("game.screenshots.screenshot_was_not_removed", { reason: errorReason(error) }));
  } finally {
    unhide(gameId, item);
  }
}

async function removeLink(gameId: number, item: string): Promise<void> {
  hide(gameId, item);
  let position = 0;
  try {
    const result = await change(gameId, () => api.removeGameScreenshot(gameId, item));
    if (!result.success) {
      notifyError(t("game.screenshots.screenshot_was_not_removed", { reason: errorReason(result.error) }));
      if (GONE.has(result.error_code ?? "")) await reload(gameId);
      return;
    }
    position = result.position ?? 0;
  } catch (error) {
    notifyError(t("game.screenshots.screenshot_was_not_removed", { reason: errorReason(error) }));
    return;
  } finally {
    unhide(gameId, item);
  }
  // Undo puts this one link back; other edits made in the meantime stay.
  notifyUndo(t("game.screenshots.screenshot_removed"), async () => {
    const result = await change(gameId, () => api.restoreGameScreenshot(gameId, item, position));
    if (!result.success) throw new Error(errorReason(result.error));
  }, { keepFocus: true });
}

// The newest order per game that still waits to be saved.
const waitingOrders = new Map<number, string[]>();
const arranging = new Set<number>();

async function saveOrder(gameId: number, order: string[]): Promise<void> {
  waitingOrders.set(gameId, order);
  if (arranging.has(gameId)) return;
  arranging.add(gameId);
  try {
    for (let next = waitingOrders.get(gameId); next; next = waitingOrders.get(gameId)) {
      const items = next;
      waitingOrders.delete(gameId);
      const result = await change(gameId, () => api.arrangeGameScreenshots(gameId, items), () => waitingOrders.has(gameId));
      if (result.success) continue;
      waitingOrders.delete(gameId);
      notifyError(errorReason(result.error));
      await reload(gameId);
    }
  } catch (error) {
    waitingOrders.delete(gameId);
    notifyError(t("game.screenshots.order_was_not_saved", { reason: errorReason(error) }));
    await reload(gameId).catch(() => undefined);
  } finally {
    arranging.delete(gameId);
  }
}

const readBase64 = (file: File): Promise<string> => new Promise((resolve, reject) => {
  const reader = new FileReader();
  reader.onload = () => resolve(String(reader.result).split(",", 2)[1] ?? "");
  reader.onerror = () => reject(reader.error ?? new Error(t("game.screenshots.image_not_read")));
  reader.readAsDataURL(file);
});

export function useOwnScreenshots(options: {
  gameId: () => number | null | undefined;
  isOpen: () => boolean;
  /** The images of the last gallery answer, own ones first. */
  loaded: Ref<GameScreenshot[] | null>;
  /** Show a new gallery without a request. */
  apply: (gallery: GameScreenshotsResponse) => void;
}) {
  const current = () => (options.isOpen() ? options.gameId() ?? null : null);
  watch(changed, (value) => {
    if (value && value.gameId === current()) options.apply(value.gallery);
  });

  const removing = computed(() => hiddenItems.get(options.gameId() ?? -1) ?? new Set<string>());
  /** What the strip and the lightbox show. */
  const shown = computed(() =>
    displayScreenshots(options.loaded.value ?? []).filter((image) => !image.item || !removing.value.has(image.item)));

  /** One add at a time: large files take some seconds. */
  const add = async (gameId: number, work: () => Promise<void>) => {
    if (addingTo.value !== null) {
      notify(t("game.screenshots.wlib_still_adds_screenshots_try"), "info");
      return;
    }
    addingTo.value = gameId;
    try { await work(); }
    catch (error) { notifyError(t("game.screenshots.screenshots_were_not_added", { reason: errorReason(error) })); }
    finally { addingTo.value = null; }
  };
  const addWith = (gameId: number, call: () => Promise<OwnScreenshotsResponse>) => add(gameId, async () => {
    const result = await change(gameId, call);
    if (!result.success) notifyError(errorReason(result.error));
    else reportAdded(result.added?.length ?? 0, result.refused ?? []);
  });

  const choose = async () => {
    const gameId = current();
    if (gameId !== null) await addWith(gameId, () => api.chooseGameScreenshots(gameId));
  };
  const addDropped = (gameId: number, stageId: string) =>
    addWith(gameId, () => api.addDroppedScreenshot(stageId, gameId));

  const addPasted = (gameId: number, files: File[]) => add(gameId, async () => {
    let added = 0;
    const refused: RefusedScreenshot[] = [];
    for (const file of files) {
      // A captured image has no name of its own.
      const name = file.name && file.name !== "image.png" ? file.name : t("game.screenshots.pasted_image");
      if (file.size > MAX_SCREENSHOT_BYTES) {
        refused.push({ name, reason: TOO_LARGE_REASON, code: "failed" });
        continue;
      }
      try {
        const data = await readBase64(file);
        const result = await change(gameId, () => api.addGameScreenshot(gameId, data));
        added += result.added?.length ?? 0;
        if (!result.success) refused.push({ name, reason: errorReason(result.error), code: "failed" });
        else refused.push(...(result.refused ?? []).map((item) => ({ ...item, name })));
      } catch (error) {
        refused.push({ name, reason: errorReason(error), code: "failed" });
      }
    }
    reportAdded(added, refused);
  });
  useEventListener(window, "paste", (event: ClipboardEvent) => {
    // The game at the paste gets the images, whatever opens afterwards.
    const gameId = current();
    if (gameId === null || event.defaultPrevented || isTextTarget(event.target) || openModalCount() > 1) return;
    const files = pastedImages(event.clipboardData);
    if (!files.length) return;
    event.preventDefault();
    void addPasted(gameId, files);
  });

  /** Move an own image to a place among the own images that show. */
  const move = (item: string, to: number) => {
    const gameId = current();
    const images = options.loaded.value;
    if (gameId === null || !images) return;
    const all = ownItems(images);
    const visible = new Set(ownItems(shown.value));
    const order = moveOwnItem(all, new Set(all.filter((id) => !visible.has(id))), item, to);
    if (!order) return;
    options.loaded.value = withOwnOrder(images, order);
    void saveOrder(gameId, order);
  };

  const remove = (item: string) => {
    const gameId = current();
    if (gameId === null) return;
    if (!item.startsWith("file:")) {
      void removeLink(gameId, item);
      return;
    }
    hide(gameId, item);
    notifyUndo(t("game.screenshots.screenshot_removed"), async () => unhide(gameId, item), {
      keepFocus: true,
      onExpire: () => deleteFile(gameId, item),
    });
  };

  return {
    shown,
    adding: computed(() => addingTo.value !== null && addingTo.value === options.gameId()),
    /** An add runs, for this game or another one: a new one has to wait. */
    busy: computed(() => addingTo.value !== null),
    choose,
    addDropped,
    move,
    remove,
  };
}
