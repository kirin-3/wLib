// SPDX-License-Identifier: GPL-3.0-or-later
// The More menu of the game details window. Safe actions come first, so the
// first item (which takes focus when the menu opens) never changes files.
// The file actions follow after a separator; the two that delete are marked.

export interface DetailPage {
  url: string;
  site: string;
  label: string;
}

export interface MoreMenuInput {
  /** The page that "Open <site>" in the header opens. */
  primaryPage?: DetailPage | undefined;
  /** Other thread pages of the game (the header shows only the primary one). */
  otherPages: readonly DetailPage[];
  canCheckUpdates: boolean;
  checksOff?: boolean;
  checkingUpdates: boolean;
  /** An uninstalled game has no folder: no Open folder, Move or Uninstall. */
  hasFiles: boolean;
  /** The folder of the default executable; empty when the game has none. */
  folder: string;
  deleting: boolean;
  moving: boolean;
}

export type MoreMenuAction =
  | { kind: "check-updates" }
  | { kind: "toggle-checks" }
  | { kind: "open"; url: string }
  | { kind: "copy"; url: string }
  | { kind: "open-folder"; path: string }
  | { kind: "move" }
  | { kind: "uninstall" }
  | { kind: "remove" };

export interface MoreMenuItem {
  id: string;
  label: string;
  action: MoreMenuAction;
  disabled?: boolean;
  title?: string;
  /** Red text: the action deletes files or the library entry. */
  danger?: boolean;
  /** Draw a separator above this item. */
  separatorBefore?: boolean;
}

const MOVING_NOTE = "This game is being moved. Wait for the move to finish.";

export function moreMenuItems(input: MoreMenuInput): MoreMenuItem[] {
  const safe: MoreMenuItem[] = [];
  if (input.canCheckUpdates) {
    safe.push({
      id: "check-updates",
      label: input.checkingUpdates ? "Checking for updates…" : "Check for updates",
      action: { kind: "check-updates" },
      disabled: input.checkingUpdates,
    });
  }
  if (input.canCheckUpdates || input.checksOff) {
    safe.push({ id: "toggle-checks", label: input.checksOff ? "Resume update checks" : "Stop checking for updates", action: { kind: "toggle-checks" } });
  }
  if (input.primaryPage) {
    const page = input.primaryPage;
    safe.push({ id: `copy-${page.site}`, label: `Copy ${page.label} link`, action: { kind: "copy", url: page.url } });
  }
  for (const page of input.otherPages) {
    safe.push({ id: `open-${page.site}`, label: `Open ${page.label}`, action: { kind: "open", url: page.url } });
    safe.push({ id: `copy-${page.site}`, label: `Copy ${page.label} link`, action: { kind: "copy", url: page.url } });
  }
  if (input.hasFiles && input.folder) {
    safe.push({ id: "open-folder", label: "Open folder", action: { kind: "open-folder", path: input.folder } });
  }

  const files: MoreMenuItem[] = [];
  if (input.hasFiles) {
    const busy = input.deleting || input.moving;
    const title = input.moving ? MOVING_NOTE : undefined;
    files.push({ id: "move", label: "Move…", action: { kind: "move" }, disabled: busy, ...(title ? { title } : {}) });
    files.push({ id: "uninstall", label: "Uninstall…", action: { kind: "uninstall" }, disabled: busy, danger: true, ...(title ? { title } : {}) });
  }
  files.push({ id: "remove", label: "Remove from library", action: { kind: "remove" }, disabled: input.deleting, danger: true });

  const [firstFile, ...restFiles] = files;
  if (!firstFile) return safe;
  return [...safe, { ...firstFile, separatorBefore: safe.length > 0 }, ...restFiles];
}

/**
 * The item that takes focus when the menu opens: the first one that is safe
 * and enabled. With none, the menu itself takes focus, so Enter cannot start
 * an action that deletes.
 */
export function initialMoreMenuItem(items: readonly MoreMenuItem[]): MoreMenuItem | undefined {
  return items.find((item) => !item.danger && !item.disabled);
}
