// SPDX-License-Identifier: GPL-3.0-or-later
// Help text of a Settings row and its link to the control (aria-describedby).

/** A screen reader reads the description after each control name, so it gets at most this many characters. */
export const SPOKEN_HELP_MAX = 160;

/**
 * Splits help text for screen readers: the first part describes the control, the
 * rest stays on the page only. The first part is the first sentence, plus each
 * next whole sentence that still fits. Both parts together are the full text.
 */
export const splitHelp = (help: string, max = SPOKEN_HELP_MAX): [spoken: string, rest: string] => {
  // A sentence ends with ".", "!" or "?" before a space and a capital, so "itch.io" and "(.swf) games" do not end one.
  const sentences = help.split(/(?<=[.!?])(?=\s+[A-Z])/);
  let spoken = sentences[0] ?? "";
  for (const sentence of sentences.slice(1)) {
    if (spoken.length + sentence.length > max) break;
    spoken += sentence;
  }
  return [spoken, help.slice(spoken.length)];
};

/** Adds and removes ids in an aria-describedby (or similar) value, and keeps the ids of others. */
export const editIdList = (list: string | null, add: readonly string[], remove: readonly string[] = []): string =>
  [...new Set([...add, ...(list ?? "").split(/\s+/)])].filter((id) => id && !(remove.includes(id) && !add.includes(id))).join(" ");
