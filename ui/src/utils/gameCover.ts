// SPDX-License-Identifier: GPL-3.0-or-later
import { reactive } from "vue";
import { isRemoteMediaAllowed } from "./networkPolicy.ts";

interface CoverGame {
  cover_local_url?: string;
  cover_cache_url?: string;
  cover_image_path?: string;
  cover_card_still_url?: string;
  cover_card_anim_url?: string;
  cover_animated?: boolean;
}

// Replacement files have fresh URLs. A failed URL is tried only once, across
// all cover views, and a newly chosen cover is always eligible again.
const failedSources = reactive(new Set<string>());

// The wLib window never loads LC images: they need the user's LC login.
export function isLewdCornerMedia(url: string): boolean {
  try {
    const host = new URL(url).hostname;
    return host === "lewdcorner.com" || host.endsWith(".lewdcorner.com");
  } catch {
    return false;
  }
}

export function gameCoverSrc(game: CoverGame | null | undefined): string {
  return [game?.cover_local_url, game?.cover_cache_url, game?.cover_image_path]
    .find((url): url is string =>
      !!url && !failedSources.has(url) && !isLewdCornerMedia(url) &&
      // Local only or a turned-off site: no live fallback, the placeholder shows.
      isRemoteMediaAllowed(url)) || "";
}

export function gameCoverError(event: Event, game: CoverGame): boolean {
  const target = event.currentTarget as HTMLImageElement | null;
  const src = target?.getAttribute("src") || gameCoverSrc(game);
  if (src) failedSources.add(src);
  const fallback = gameCoverSrc(game);
  if (target && fallback && fallback !== src) target.src = fallback;
  return !!fallback;
}

export interface CoverCardSources {
  still: string;
  anim: string;
  original: string;
  // Draw the original's first frame as the still layer.
  frame: boolean;
}

// Dense views show the small copies when they exist and have not failed.
// The animated layer needs a still copy, which also marks the cover as
// animated: without a usable animated copy (too long to copy, or it failed to
// load) the original plays there instead, so animation is never lost. An
// animated cover without a usable still copy (not made yet, or Qt cannot make
// one) gets a still frame drawn from the original, so it never plays when the
// animation setting says it must not.
export function coverCardSources(game: CoverGame | null | undefined): CoverCardSources {
  const usable = (url: string | undefined): string =>
    url && !failedSources.has(url) && isRemoteMediaAllowed(url) ? url : "";
  const still = usable(game?.cover_card_still_url);
  const original = gameCoverSrc(game);
  if (still) return { still, anim: usable(game?.cover_card_anim_url) || original, original, frame: false };
  const frame = !!game?.cover_animated && !!original;
  return { still: "", anim: frame ? original : "", original, frame };
}

export function coverAnimError(event: Event): void {
  const src = (event.currentTarget as HTMLImageElement | null)?.getAttribute("src");
  if (src) failedSources.add(src);
}

/** The frame of the game details cover: most covers are wide forum banners. */
export const DETAIL_COVER_RATIO = 16 / 9;

/** The part of an image (0 to 1) that shows when it fills a frame of another shape. */
export function coverVisibleShare(width: number, height: number, frame = DETAIL_COVER_RATIO): number {
  if (!(width > 0) || !(height > 0)) return 1;
  const ratio = width / height;
  return Math.min(ratio / frame, frame / ratio);
}

/** Fill the frame when that hides little of the image; else show the whole image (box art, square store covers). */
export function detailCoverFit(width: number, height: number): "cover" | "contain" {
  return coverVisibleShare(width, height) >= 0.75 ? "cover" : "contain";
}
