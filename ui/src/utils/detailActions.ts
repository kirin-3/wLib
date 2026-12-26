// SPDX-License-Identifier: GPL-3.0-or-later
// The More menu of the game details window, and the one main action of its footer.
// Safe actions come first in the menu, so the first item (which takes focus when
// the menu opens) never changes files. An update is the first item: it only opens
// the download picker or the install dialog, and nothing starts before the user
// chooses there. An update that cannot start now is left out, so the first item
// always works; the footer says why. The file actions follow after a separator;
// the two that delete are marked.
import { queuedGameNote } from "./gameFiles.ts";

export interface DetailPage {
  url: string;
  site: string;
  label: string;
}

/**
 * What the update button does: "download" opens the build picker, "install-ready"
 * installs the finished download, "install" asks for an archive. The button, the More
 * menu and Alt+U read the same kind.
 */
export type UpdateKind = "download" | "install-ready" | "install";

export const updateKind = ({ canDownload, downloadReady }: { canDownload: boolean; downloadReady: boolean }): UpdateKind =>
  downloadReady ? "install-ready" : canDownload ? "download" : "install";

export interface MoreMenuInput {
  /** The page that "Open <site>" in the header opens. */
  primaryPage?: DetailPage | undefined;
  /** Other thread pages of the game (the header shows only the primary one). */
  otherPages: readonly DetailPage[];
  canCheckUpdates: boolean;
  checksOff?: boolean;
  checkingUpdates: boolean;
  /** An update that can start now. */
  update?: { kind: UpdateKind; version: string } | undefined;
  /** An uninstalled game has no folder: no Open folder, Move or Uninstall. */
  hasFiles: boolean;
  /** The folder of the default executable; empty when the game has none. */
  folder: string;
  deleting: boolean;
  moving: boolean;
  /** The queued job is a copy of a folder import. */
  copying?: boolean;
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

export function moreMenuItems(input: MoreMenuInput): MoreMenuItem[] {
  const safe: MoreMenuItem[] = [];
  if (input.update) {
    const { kind, version } = input.update;
    const label = `${kind === "download" ? "Download" : "Install"} update ${version}`.trim() + (kind === "install" ? " from archive…" : "");
    safe.push({ id: "update", label, action: { kind: "update" } });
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
    const title = input.moving ? queuedGameNote(!!input.copying) : undefined;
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

/** The words for installing a downloaded archive: the same in every button and menu. */
export const INSTALL_ARCHIVE_LABEL = "Install from archive…";
export const INSTALL_UPDATE_LABEL = "Install update from archive…";

export interface FooterActionInput {
  backingUpSaves: boolean;
  /** The game has an executable to start. */
  installed: boolean;
  running: boolean;
  /** The executable is set, but no file is there and no other launch target can start. */
  exeMissing?: boolean;
  /** wLib can download a build of this game. */
  canDownload?: boolean;
  /** Why a download cannot start now (it already runs, or it waits for the user). */
  downloadBlockedReason?: string;
  /** A finished download of this game waits to be installed. */
  downloadReady?: boolean;
  /** The footer also has the update button, which already gets the game. */
  hasUpdate?: boolean;
}

export interface FooterMenuItem {
  id: "download" | "archive" | "exe";
  label: string;
  disabled?: boolean;
  disabledReason?: string;
}

/**
 * The main button of the footer. Controller X runs the same action and the hints
 * bar shows the same label, so a new state is added here only.
 */
export interface FooterAction {
  id: "backup" | "download" | "install-ready" | "archive" | "exe" | "stop" | "play";
  label: string;
  title: string;
  /** Why the action is off; the button is disabled and controller X shows this text. */
  blockedReason?: string;
  /** Text beside the button: why it is not Play, when the header does not say it. */
  hint?: string;
  /** The other ways to do the same: with items, the button is a split button. */
  menu: readonly FooterMenuItem[];
}

const ARCHIVE_ITEM: FooterMenuItem = { id: "archive", label: INSTALL_ARCHIVE_LABEL };
const EXE_ITEM: FooterMenuItem = { id: "exe", label: "Choose executable…" };

/** A game with no executable: the first way to get it that works now. */
const setupAction = (input: FooterActionInput): FooterAction => {
  if (input.downloadReady) {
    return { id: "install-ready", label: "Install game", title: "Install the downloaded files", menu: [ARCHIVE_ITEM, EXE_ITEM] };
  }
  if (input.canDownload) {
    const blocked = input.downloadBlockedReason;
    return {
      id: "download",
      label: "Download game",
      title: "Choose a build to download and install",
      ...(blocked ? { blockedReason: blocked } : {}),
      menu: [ARCHIVE_ITEM, EXE_ITEM],
    };
  }
  return { id: "archive", label: INSTALL_ARCHIVE_LABEL, title: "Install the game from an archive you downloaded", menu: [EXE_ITEM] };
};

/** The executable is gone: moved, deleted, or on a drive that is not connected. */
const missingAction = (input: FooterActionInput): FooterAction => {
  const blocked = input.downloadBlockedReason;
  const again: FooterMenuItem = {
    id: "download",
    label: "Download again",
    ...(blocked ? { disabled: true, disabledReason: blocked } : {}),
  };
  return {
    id: "exe",
    label: EXE_ITEM.label,
    title: "Show the path in the Launch tab, where you can correct it",
    hint: "The game file was not found",
    menu: input.hasUpdate ? [] : [...(input.canDownload ? [again] : []), ARCHIVE_ITEM],
  };
};

export function footerAction(input: FooterActionInput): FooterAction {
  if (input.backingUpSaves) {
    return { id: "backup", label: "Backing up saves…", title: "Backing up saves…", blockedReason: "wLib is backing up the saves. Try again when the backup is done.", menu: [] };
  }
  if (input.running) return { id: "stop", label: "Stop", title: "Stop the game", menu: [] };
  if (!input.installed) return setupAction(input);
  if (input.exeMissing) return missingAction(input);
  return { id: "play", label: "Play", title: "Play game", menu: [] };
}
