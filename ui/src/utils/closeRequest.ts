// SPDX-License-Identifier: GPL-3.0-or-later
// The question "Keep wLib running?" when the user closes the window while
// work runs (core/app_close.py), and the choices of the setting behind it.
import { formatFixed, formatList, t, tCount, tCountPlain } from "../i18n/index.ts";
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
  { value: "ask", label: t("frame.close.behavior.ask") },
  { value: "finish", label: t("frame.close.behavior.finish") },
  { value: "tray", label: t("frame.close.behavior.tray") },
  { value: "quit", label: t("frame.close.behavior.quit") },
];

export const normalizeCloseBehavior = (value: unknown): CloseBehavior =>
  CLOSE_BEHAVIOR_OPTIONS.find((option) => option.value === value)?.value ?? "ask";

/** Why "Always keep in the tray" is off, or "". */
export const noTrayText = (trayAvailable: boolean, choice: CloseBehavior): string => {
  if (trayAvailable) return "";
  return choice === "tray"
    ? t("frame.close.no_tray_chosen")
    : t("frame.close.no_tray");
};

const names = (titles: readonly string[], count: number): string => {
  const shown = titles.slice(0, 2).map((title) => t("common.quoted", { text: title }));
  if (!shown.length) return "";
  const rest = count - shown.length;
  if (rest > 0) return t("common.names_and_more", { names: shown.join(t("common.list_separator")), number: rest });
  return formatList(shown);
};

const downloadsAfterQuit = ({ count, restarts }: CloseWorkItem): string => {
  if (!restarts) return t("frame.close.downloads_continue");
  if (restarts >= count) return t("frame.close.downloads_start_over");
  return tCountPlain("frame.close.some_downloads_start_over", restarts);
};

/** Jobs on the files of games: a text for the named games, and one when no name is known. */
const filesLine = (job: CloseWorkItem["job"], games: string, count: number): string => {
  switch (job) {
    case "install":
      return games ? t("frame.close.install", { games })
        : t("frame.close.install_unnamed");
    case "move":
      return games ? tCount("frame.close.move", count, { games })
        : t("frame.close.move_unnamed");
    case "copy":
      return games ? tCount("frame.close.copy", count, { games })
        : t("frame.close.copy_unnamed");
    case "uninstall":
      return games ? tCount("frame.close.uninstall", count, { games })
        : t("frame.close.uninstall_unnamed");
    case "saves":
      return games ? t("frame.close.saves", { games }) : t("frame.close.saves_unnamed");
    default:
      return games ? t("frame.close.files", { games })
        : t("frame.close.files_unnamed");
  }
};

/** One line: what runs, and what quitting does to it. */
export const closeWorkLine = (item: CloseWorkItem): string => {
  const games = names(item.titles, item.count);
  const { count } = item;
  const number = formatFixed(count);
  switch (item.kind) {
    case "download":
      if (count === 1) {
        if (item.restarts) {
          return games ? t("frame.close.download_starts_over", { games })
            : t("frame.close.download_starts_over_unnamed");
        }
        return games ? t("frame.close.download_continues", { games })
          : t("frame.close.download_continues_unnamed");
      }
      return `${games ? t("frame.close.downloads", { number, games }) : t("frame.close.downloads_unnamed", { number })} ${downloadsAfterQuit(item)}`;
    case "game":
      if (count === 1) {
        return games ? t("frame.close.game", { games })
          : t("frame.close.game_unnamed");
      }
      return games ? t("frame.close.games", { number, games })
        : t("frame.close.games_unnamed", { number });
    case "import":
      return t("frame.close.import");
    case "ui":
      return t("frame.close.changes");
    case "files":
      return filesLine(item.job, games, count);
  }
};

export const closeQuestion = (work: readonly CloseWorkItem[]): ConfirmOptions => ({
  title: t("frame.close.question.title"),
  message: [
    ...work.map(closeWorkLine),
    t("frame.close.question.message"),
  ].join("\n\n"),
  confirmLabel: t("frame.close.question.keep"),
  secondaryLabel: t("frame.close.question.quit"),
  checkboxLabel: t("frame.close.question.remember"),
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
