// SPDX-License-Identifier: GPL-3.0-or-later
import { tCountPlain } from "../i18n/index.ts";

/** Undo for tags removed in Game details: each Undo brings back the last removed tag. */

export interface RemovedTag {
  tag: string;
  /** The tags of the game just before this one was removed. */
  before: readonly string[];
}

/**
 * The tags with the removed one back in its place: after the nearest tag that
 * stood in front of it and is still there, else first. The same list when the
 * tag is there already.
 */
export const restoreTag = (current: readonly string[], removed: RemovedTag): string[] => {
  if (current.includes(removed.tag)) return [...current];
  const place = removed.before.indexOf(removed.tag);
  const neighbor = removed.before.slice(0, Math.max(0, place)).filter((tag) => current.includes(tag)).pop();
  const at = neighbor === undefined ? 0 : current.indexOf(neighbor) + 1;
  return [...current.slice(0, at), removed.tag, ...current.slice(at)];
};

/** The toast for the tags that an Undo can still bring back, oldest first. */
export const removedTagsMessage = (removed: readonly Pick<RemovedTag, "tag">[]): string => {
  const last = removed[removed.length - 1];
  if (!last) return "";
  return tCountPlain("game.tags.removed_tags_undo_brings_back", removed.length, { tag: last.tag });
};
