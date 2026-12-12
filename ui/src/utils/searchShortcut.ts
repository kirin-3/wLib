// SPDX-License-Identifier: GPL-3.0-or-later
// The page search shortcut of the Library and Discover: Ctrl+F (Cmd+F) from
// anywhere on the page, and "/" when focus is not in a text field.

/** The key event fields the check reads. */
export type SearchShortcutEvent = Pick<KeyboardEvent, "key" | "ctrlKey" | "metaKey" | "altKey" | "target">;

const TYPING_FIELDS = "input, textarea, select, [contenteditable='true']";

/** True when the event comes from a field that takes typed text. */
export const isTypingTarget = (target: EventTarget | null): boolean => {
  if (!target || !("closest" in target) || typeof target.closest !== "function") return false;
  return (target as Element).closest(TYPING_FIELDS) !== null;
};

/** True when the key moves focus to the page's search field. */
export const isSearchShortcut = (event: SearchShortcutEvent): boolean => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "f") return true;
  return event.key === "/" && !event.ctrlKey && !event.metaKey && !event.altKey && !isTypingTarget(event.target);
};
