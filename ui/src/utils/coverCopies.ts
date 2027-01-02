// SPDX-License-Identifier: GPL-3.0-or-later
import type { ApiBasicResponse, CoverCopyJob } from "../services/api";

// Qt cannot read AVIF covers, the page can. So the backend (core/cover_cards.py)
// hands the page one large AVIF cover at a time and stores the small copy.

/** Python: a cover waits for its copy. */
export const COVER_COPIES_EVENT = "wlib-cover-copies";

// Like the copies that Qt makes: CARD_MAX_WIDTH and WEBP_QUALITY in core/cover_cards.py.
const COPY_WIDTH = 640;
const COPY_QUALITY = 0.8;
const MAX_VISIBLE_GAMES = 200;

export interface CoverCopyApi {
  getCoverCopyJob(visibleGameIds: number[]): Promise<ApiBasicResponse & { job?: CoverCopyJob | null }>;
  saveCoverCopy(token: string, data: string): Promise<ApiBasicResponse>;
}

export interface CoverCopyPage {
  /** The window is hidden or a game runs: make no copies now. */
  paused(): boolean;
  /** Resolves when the page has nothing better to do. */
  idle(): Promise<void>;
  visibleGameIds(): number[];
  /** A small WebP copy as base64. */
  shrink(data: string, type: string): Promise<string>;
}

export const shrinkCover = async (data: string, type: string): Promise<string> => {
  const bytes = Uint8Array.from(atob(data), (char) => char.charCodeAt(0));
  const cover = await createImageBitmap(new Blob([bytes], { type }));
  try {
    const canvas = new OffscreenCanvas(COPY_WIDTH, Math.max(1, Math.round((cover.height * COPY_WIDTH) / cover.width)));
    const context = canvas.getContext("2d");
    if (!context) throw new Error("Canvas is unavailable");
    context.imageSmoothingQuality = "high";
    context.drawImage(cover, 0, 0, canvas.width, canvas.height);
    const copy = new Uint8Array(await (await canvas.convertToBlob({ type: "image/webp", quality: COPY_QUALITY })).arrayBuffer());
    let binary = "";
    for (let offset = 0; offset < copy.length; offset += 0x8000) {
      binary += String.fromCharCode(...copy.subarray(offset, offset + 0x8000));
    }
    return btoa(binary);
  } finally {
    cover.close();
  }
};

/** The games whose cards or rows are on screen. */
export const visibleGameIds = (): number[] =>
  Array.from(document.querySelectorAll<HTMLElement>("[data-game-id]"))
    .filter((item) => {
      const box = item.getBoundingClientRect();
      return box.height > 0 && box.bottom > 0 && box.top < window.innerHeight;
    })
    .map((item) => Number(item.dataset.gameId))
    .filter((id) => Number.isInteger(id) && id > 0)
    .slice(0, MAX_VISIBLE_GAMES);

export const whenIdle = (): Promise<void> => new Promise((resolve) => { requestIdleCallback(() => resolve()); });

/**
 * Returns `run`: make the copies that wait, one after the other, until none is
 * left or the page pauses. Call it when copies may wait and when a pause ends.
 */
export const createCoverCopier = (api: CoverCopyApi, page: CoverCopyPage): (() => Promise<void>) => {
  let running = false;
  let calledAgain = false;

  const copyAll = async (): Promise<void> => {
    while (!page.paused()) {
      await page.idle();
      if (page.paused()) return;
      const { success, job } = await api.getCoverCopyJob(page.visibleGameIds());
      if (!success || !job) return;
      let copy = "";
      try {
        copy = await page.shrink(job.data, job.type);
      } catch (error) {
        // The card keeps the original cover, so this is not worth a message.
        console.warn("Could not make a small copy of a cover", error);
      }
      await api.saveCoverCopy(job.token, copy);
    }
  };

  return async () => {
    // A call during the last request must not get lost: more covers can wait now.
    calledAgain = true;
    if (running) return;
    running = true;
    try {
      while (calledAgain) {
        calledAgain = false;
        await copyAll();
      }
    } catch (error) {
      console.warn("Could not make small copies of covers", error);
    } finally {
      running = false;
    }
  };
};
