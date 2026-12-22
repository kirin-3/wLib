// SPDX-License-Identifier: GPL-3.0-or-later
// The More menu of the game details window, and the one main action of its footer.
// Safe actions come first in the menu, so the first item (which takes focus when
// the menu opens) never changes files. An update is the first item: it only opens
// the download picker or the install dialog, and nothing starts before the user
// chooses there. An update that cannot start now is left out, so the first item
// always works; the footer says why. The file actions follow after a separator;
// the two that delete are marked.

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
  /** An update that can start now: "download" opens the picker, "install" the archive dialog. */
  update?: { kind: "download" | "install"; version: string } | undefined;
  /** An uninstalled game has no folder: no Open folder, Move or Uninstall. */
  hasFiles: boolean;
  /** The folder of the default executable; empty when the game has none. */
  folder: string;
  deleting: boolean;
  moving: boolean;
}

export type MoreMenuAction =
  | { kind: "update" }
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
  if (input.update) {
    const verb = input.update.kind === "download" ? "Download" : "Install";
    safe.push({ id: "update", label: `${verb} update ${input.update.version}`.trim(), action: { kind: "update" } });
  }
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

/** Alt+U opens the update. No letter is typed with Alt, so it also works in a text field; AltGr types letters. */
export function isUpdateShortcut(event: Pick<KeyboardEvent, "key" | "ctrlKey" | "metaKey" | "altKey" | "shiftKey" | "getModifierState">): boolean {
  return event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey
    && !event.getModifierState("AltGraph") && event.key.toLowerCase() === "u";
}

export interface FooterActionInput {
  backingUpSaves: boolean;
  /** The game has an executable to start. */
  installed: boolean;
  running: boolean;
}

/**
 * The main button of the footer. Controller X runs the same action and the hints
 * bar shows the same label, so a new state is added here only.
 */
export interface FooterAction {
  id: "backup" | "setup" | "stop" | "play";
  label: string;
  title: string;
  /** Why the action is off; the button is disabled and controller X shows this text. */
  blockedReason?: string;
}

export function footerAction(input: FooterActionInput): FooterAction {
  if (input.backingUpSaves) {
    return { id: "backup", label: "Backing up saves…", title: "Backing up saves…", blockedReason: "wLib is backing up the saves. Try again when the backup is done." };
  }
  if (!input.installed) return { id: "setup", label: "Set up", title: "Choose an executable in the Launch tab" };
  if (input.running) return { id: "stop", label: "Stop", title: "Stop the game and all processes in its Wine prefix." };
  return { id: "play", label: "Play", title: "Play game" };
}
