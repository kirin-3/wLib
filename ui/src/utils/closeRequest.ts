// SPDX-License-Identifier: GPL-3.0-or-later
// The question "Keep wLib running?" when the user closes the window while
// work runs (core/app_close.py), and the choices of the setting behind it.
import type { CloseBehavior, CloseRequestAnswer, CloseWorkItem } from "../services/api";
import { APP_UPDATE_HASH } from "./appVersion.ts";
import type { ConfirmOptions, ConfirmResultAction } from "./confirm";

export const CLOSE_REQUEST_EVENT = "wlib-close-request";
/** "Remember my choice" changed the setting; an open Settings page shows it. */
export const CLOSE_BEHAVIOR_EVENT = "wlib-close-behavior-changed";
/** The tray and a clicked notification open a page of the app. */
export const OPEN_PAGE_EVENT = "wlib-open-page";
const OPEN_PAGES = ["/downloads", "/updates", `/updates${APP_UPDATE_HASH}`];

/** The page to open, or "" for one that the backend must not open. */
export const openPagePath = (detail: unknown): string => {
  const path = (detail as { path?: unknown } | null | undefined)?.path;
  return OPEN_PAGES.find((page) => page === path) ?? "";
};

export const CLOSE_BEHAVIOR_OPTIONS: readonly { value: CloseBehavior; label: string }[] = [
  { value: "ask", label: "Ask if something is running" },
  { value: "finish", label: "Finish the work, then quit" },
  { value: "tray", label: "Always keep in the tray" },
  { value: "quit", label: "Always quit" },
];

export const normalizeCloseBehavior = (value: unknown): CloseBehavior =>
  CLOSE_BEHAVIOR_OPTIONS.find((option) => option.value === value)?.value ?? "ask";

/** Why "Always keep in the tray" is off, or "". */
export const noTrayText = (trayAvailable: boolean, choice: CloseBehavior): string => {
  if (trayAvailable) return "";
  const reason = "“Always keep in the tray” needs a system tray, and this desktop has none.";
  return choice === "tray" ? `${reason} Until it has one, wLib finishes its work and then quits.` : reason;
};

const names = (titles: readonly string[], count: number): string => {
  const shown = titles.slice(0, 2).map((title) => `“${title}”`);
  if (!shown.length) return "";
  const rest = count - shown.length;
  if (rest > 0) return `${shown.join(", ")} and ${rest} more`;
  return shown.join(" and ");
};

const forGame = (item: CloseWorkItem, one: string, many: string, unnamed: string): string => {
  const list = names(item.titles, item.count);
  if (!list) return unnamed;
  return (item.count === 1 ? one : many).replace("{}", list);
};

const downloadsAfterQuit = ({ count, restarts }: CloseWorkItem): string => {
  if (!restarts) return "They continue at the next start.";
  if (restarts >= count) return "They start over at the next start.";
  return `At the next start, ${restarts} of them ${restarts === 1 ? "starts" : "start"} over and the others continue.`;
};

/** One line: what runs, and what quitting does to it. */
export const closeWorkLine = (item: CloseWorkItem): string => {
  const list = names(item.titles, item.count);
  switch (item.kind) {
    case "download":
      return item.count === 1
        ? `${list || "A download"} is not downloaded yet. It ${item.restarts ? "starts over" : "continues"} at the next start.`
        : `${item.count} downloads are not finished${list ? `: ${list}` : ""}. ${downloadsAfterQuit(item)}`;
    case "game":
      return item.count === 1
        ? `${list || "A game"} is running. Its playtime is not counted after quitting.`
        : `${item.count} games are running${list ? `: ${list}` : ""}. Their playtime is not counted after quitting.`;
    case "import":
      return "An import into the library is running. Quitting stops it, and you must start it again.";
    case "ui":
      return "A change to several games is running. Quitting stops it, and the rest of the games stay as they are.";
    case "files":
      switch (item.job) {
        case "install":
          return `${forGame(item, "The install of {}", "The install of {}", "An install")} is running. Quitting stops it, and you must start it again.`;
        case "move":
          return `${forGame(item, "{} is moving to another folder", "{} are moving to another folder", "Files are moving to another folder")}. Quitting stops the move.`;
        case "copy":
          return `${forGame(item, "{} is being copied to your library folder", "{} are being copied to your library folder", "Games are being copied to your library folder")}. Quitting stops the copies, and games that are not copied yet stay in their original folder.`;
        case "uninstall":
          return `${forGame(item, "{} is being uninstalled", "{} are being uninstalled", "An uninstall is running")}. Quitting can leave some of the files.`;
        case "saves":
          return `${forGame(item, "The saves of {}", "The saves of {}", "Save backups")} are being copied. Quitting stops it.`;
        default:
          return `${forGame(item, "The files of {}", "The files of {}", "Game files")} are being changed. Quitting stops it, and you must start it again.`;
      }
  }
};

export const closeQuestion = (work: readonly CloseWorkItem[]): ConfirmOptions => ({
  title: "Keep wLib running?",
  message: [
    ...work.map(closeWorkLine),
    "If it keeps running, the window closes and wLib quits when this is done.",
  ].join("\n\n"),
  confirmLabel: "Keep running",
  secondaryLabel: "Quit now",
  checkboxLabel: "Remember my choice",
});

const ANSWERS: Record<ConfirmResultAction, CloseRequestAnswer> = {
  confirm: "keep",
  secondary: "quit",
  cancel: "cancel",
};

export interface CloseRequestHooks {
  /** Shows the question before any other open question. */
  ask: (options: ConfirmOptions) => Promise<{ action: ConfirmResultAction; checked: boolean }>;
  /** Tells the backend that the question is on screen. */
  shown: () => Promise<unknown>;
  answer: (answer: CloseRequestAnswer, remember: boolean) => Promise<unknown>;
}

/** Handles each close request; a second one while the question is open only
 *  confirms that it is still shown. */
export const createCloseRequestHandler = (hooks: CloseRequestHooks) => {
  let open = false;
  return async (work: readonly CloseWorkItem[]): Promise<void> => {
    if (open) {
      await hooks.shown();
      return;
    }
    open = true;
    try {
      const answered = hooks.ask(closeQuestion(work));
      await hooks.shown();
      const { action, checked } = await answered;
      open = false;
      await hooks.answer(ANSWERS[action], checked);
    } finally {
      open = false;
    }
  };
};
