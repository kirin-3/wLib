// SPDX-License-Identifier: GPL-3.0-or-later
// The user's own screenshots of a game (core/user_screenshots.py): the order,
// what a paste holds, and what to say after an add. Each own image in the
// gallery answer has an `item` id; site images have none and never move.
import { t, tCountPlain } from "../i18n/index.ts";

/** Same limit as core/image_validation.py. */
export const MAX_SCREENSHOT_BYTES = 20 * 1024 * 1024;
export const TOO_LARGE_REASON = t("game.screenshots.image_is_larger_than_20");

export interface OwnImage { item?: string | undefined }

export interface RefusedScreenshot {
  name: string;
  reason: string;
  /** `limit`: it did not fit; `failed`: the image itself was refused. */
  code?: string | undefined;
}

export const ownItems = (images: readonly OwnImage[]): string[] =>
  images.flatMap((image) => (image.item ? [image.item] : []));

/**
 * The whole own list after moving `item` to place `to` among the items that
 * show. An item in `hidden` (its removal can still be undone, or this device
 * loads no web images) keeps its place. Null when nothing moves.
 */
export function moveOwnItem(all: readonly string[], hidden: ReadonlySet<string>, item: string, to: number): string[] | null {
  const shown = all.filter((id) => !hidden.has(id));
  const from = shown.indexOf(item);
  const target = Math.max(0, Math.min(to, shown.length - 1));
  if (from < 0 || from === target) return null;
  shown.splice(from, 1);
  shown.splice(target, 0, item);
  let next = 0;
  return all.map((id) => (hidden.has(id) ? id : shown[next++] ?? id));
}

/** The gallery with the own images in `order`; site images stay behind them. */
export function withOwnOrder<T extends OwnImage>(images: readonly T[], order: readonly string[]): T[] {
  const own = new Map(images.flatMap((image) => (image.item ? [[image.item, image] as const] : [])));
  return [
    ...order.flatMap((id) => own.get(id) ?? []),
    ...images.filter((image) => !image.item || !order.includes(image.item)),
  ];
}

/** Where a paste belongs to the field and not to the game. */
export function isTextTarget(target: EventTarget | null): boolean {
  const element = target as (Partial<HTMLElement> & { closest?: Element["closest"] }) | null;
  return !!element?.isContentEditable || !!element?.closest?.("input, textarea, [contenteditable='true'], [contenteditable='']");
}

/** The images of a paste: image data or copied image files. Page text and HTML are never read. */
export function pastedImages(data: Pick<DataTransfer, "files"> | null | undefined): File[] {
  return Array.from(data?.files ?? []).filter((file) => file.type.startsWith("image/"));
}


const NAMED_AT_MOST = 3;

/** One message for an add: how many came in, how many did not fit, and why others were refused. */
export function addedMessage(added: number, refused: readonly RefusedScreenshot[]): { text: string; failed: boolean } {
  const parts: string[] = [];
  if (added) parts.push(tCountPlain("game.screenshots.added", added));
  const full = refused.filter((item) => item.code === "limit");
  if (full[0]) parts.push(`${tCountPlain("game.screenshots.did_not_fit", full.length)} ${full[0].reason}`);
  const failed = refused.filter((item) => item.code !== "limit");
  for (const item of failed.slice(0, NAMED_AT_MOST)) parts.push(t("game.screenshots.was_not_added", { item: item.name, reason: item.reason }));
  if (failed.length > NAMED_AT_MOST) parts.push(tCountPlain("game.screenshots.more_refused", failed.length - NAMED_AT_MOST));
  return { text: parts.join(" "), failed: refused.length > 0 };
}
