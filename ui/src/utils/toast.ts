// SPDX-License-Identifier: GPL-3.0-or-later
import { reactive } from "vue";
import { pageLanguage, t } from "../i18n/index.ts";

export type ToastType = "info" | "success" | "error";

export interface ToastAction {
  label: string;
  run: () => void;
}

export interface Toast {
  id: number;
  /** Toasts about one state of one thing share a key; a new one closes the older one. */
  key?: string | undefined;
  type: ToastType;
  title: string;
  message: string;
  action?: ToastAction | undefined;
  undo?: (() => Promise<void>) | undefined;
  /** The undo button's label; "Undo" when unset. */
  undoLabel?: string | undefined;
  /** With a controller, a new Undo button takes the focus. True when the page places the focus itself. */
  keepFocus?: boolean | undefined;
  onExpire?: (() => void | Promise<void>) | undefined;
  timeoutMs?: number | undefined;
  held?: boolean | undefined;
  /** Set when the page can make the notice again from its name and one value, with its
   *  button and in the language of the page (`notices` in utils/pageAppState.ts). */
  again?: { name: string; value?: string } | undefined;
}

/** Whether a notice can come back on a page that loads again (utils/pageAppState.ts). */
export const toastComesBack = (toast: Toast): boolean =>
  !toast.undo && !toast.onExpire && (!toast.action || !!toast.again);

export const toasts = reactive<Toast[]>([]);
let nextToastId = 1;

const PLAIN_TOAST_MS = 5000;
const ACTION_TOAST_MS = 8000;

const toastTimers = new Map<number, ReturnType<typeof setTimeout>>();
const clearToastTimer = (id: number) => {
  const timer = toastTimers.get(id);
  if (timer !== undefined) clearTimeout(timer);
  toastTimers.delete(id);
};

export const dismissToast = (id: number): void => {
  const index = toasts.findIndex((toast) => toast.id === id);
  if (index === -1) return;
  const [toast] = toasts.splice(index, 1);
  clearToastTimer(id);
  if (toast?.onExpire) void toast.onExpire();
};

// Nobody can read a notice of a hidden page (minimized or in the tray), so its
// time stops. An offer that does something when it ends keeps its time.
const pageHidden = (): boolean => typeof document !== "undefined" && document.visibilityState === "hidden";
const waitsForPage = (toast: Toast | undefined): boolean => !!toast && !toast.undo && !toast.onExpire;

const startToastTimer = (id: number, durationMs: number): void => {
  clearToastTimer(id);
  if (pageHidden() && waitsForPage(toasts.find((toast) => toast.id === id))) return;
  toastTimers.set(id, setTimeout(() => dismissToast(id), durationMs));
};

/** The page was hidden or shown: a shown notice gets its whole time. */
export const followPageVisibility = (): void => {
  for (const toast of toasts) {
    if (toast.timeoutMs === undefined || toast.held || !waitsForPage(toast)) continue;
    if (pageHidden()) clearToastTimer(toast.id);
    else startToastTimer(toast.id, toast.timeoutMs);
  }
};

// "Stopped" and "resumed" for the same game: only the last one is true. The
// older offer ends as if its time ran out, so its onExpire still runs.
export const closeToastsWithKey = (key: string | undefined): void => {
  if (!key) return;
  for (const id of toasts.filter((toast) => toast.key === key).map((toast) => toast.id)) dismissToast(id);
};

export const setToastHeld = (id: number, held: boolean): void => {
  const toast = toasts.find((item) => item.id === id);
  if (!toast || toast.timeoutMs === undefined || Boolean(toast.held) === held) return;
  toast.held = held;
  if (held) clearToastTimer(id);
  else startToastTimer(id, toast.timeoutMs);
};

/** Gives a notice without a timer one after all. */
export const closeToastIn = (id: number, timeoutMs: number): void => {
  const toast = toasts.find((item) => item.id === id);
  if (!toast || toast.timeoutMs !== undefined) return;
  toast.timeoutMs = timeoutMs;
  startToastTimer(id, timeoutMs);
};

export const notifyUndo = (
  message: string,
  undo: () => Promise<void>,
  options: {
    onExpire?: () => void | Promise<void>;
    /** Time before the toast closes and onExpire runs; 8 s when unset. */
    timeoutMs?: number;
    /** The undo button's label, for example "Cancel". */
    undoLabel?: string;
    /** Optional secondary action shown next to Undo (for example "Skip v0.9"). */
    action?: ToastAction;
    /** Closes an open toast with the same key, for example "update-checks:12". */
    key?: string;
    /** Leaves the focus of a controller user where the page puts it. */
    keepFocus?: boolean;
  } = {},
): number => {
  closeToastsWithKey(options.key);
  const id = nextToastId++;
  const timeoutMs = options.timeoutMs ?? ACTION_TOAST_MS;
  toasts.push({
    id,
    key: options.key,
    type: "success",
    title: "",
    message,
    action: options.action,
    undo,
    undoLabel: options.undoLabel,
    keepFocus: options.keepFocus,
    onExpire: options.onExpire,
    timeoutMs,
    held: false,
  });
  startToastTimer(id, timeoutMs);
  return id;
};

export const runUndo = async (id: number): Promise<void> => {
  const index = toasts.findIndex((toast) => toast.id === id && toast.undo);
  if (index === -1) return;
  const [toast] = toasts.splice(index, 1);
  clearToastTimer(id);
  try { await toast?.undo?.(); }
  catch (error) { notifyError(t("frame.toast.undo_failed", { reason: String(error) })); }
};

export const runNewestUndo = async (): Promise<void> => {
  const toast = [...toasts].reverse().find((item) => item.undo);
  if (toast) await runUndo(toast.id);
};

// Error toasts stay until dismissed so their text can be read and any action
// can be taken. Plain info/success toasts auto-dismiss after 5 s; info/success
// toasts with an action auto-dismiss after 8 s. Any timed toast pauses while
// held (hover or focus) and restarts its full countdown on release.
// A toast with the same type, title and text as an open non-Undo toast
// replaces it, clearing the old timer so a repeated message shows once with
// a fresh countdown. A toast with a `key` also replaces the open toast with
// that key, whatever it says.
export const notify = (
  message: string,
  type: ToastType = "info",
  title = "",
  action?: ToastAction,
  options: {
    key?: string;
    /** No timer: it stays until the user closes it, as an error does. */
    stays?: boolean;
    again?: Toast["again"];
  } = {},
): number => {
  closeToastsWithKey(options.key);
  const duplicate = toasts.findIndex((toast) =>
    !toast.undo && toast.type === type && toast.title === title && toast.message === message);
  if (duplicate !== -1) {
    const [replaced] = toasts.splice(duplicate, 1);
    if (replaced) clearToastTimer(replaced.id);
  }
  const id = nextToastId++;
  const timeoutMs = type === "error" || options.stays ? undefined : action ? ACTION_TOAST_MS : PLAIN_TOAST_MS;
  toasts.push({ id, key: options.key, type, title, message, action, timeoutMs, held: false, again: options.again });
  if (timeoutMs !== undefined) startToastTimer(id, timeoutMs);
  return id;
};

export const notifyError = (message: string, title = ""): number => notify(message, "error", title);

const GENERIC_FAILURE = t("frame.toast.something_went_wrong_try_again");

/** The readable reason in a thrown value: no "Error:" prefix, no "[object Object]", never empty.
 *  In another language it stays as the backend wrote it: "i" has another capital letter in Turkish,
 *  and Chinese ends a sentence with "。". */
export const errorReason = (error: unknown, fallback = GENERIC_FAILURE): string => {
  const raw = error instanceof Error ? error.message : typeof error === "string" ? error : "";
  const text = raw.replace(/^(?:[A-Za-z]*Error:\s*)+/, "").trim();
  if (!text || /^unknown error\.?$/i.test(text) || text === t("frame.unknown_error") || text === "[object Object]" || text === "undefined") return fallback;
  if (pageLanguage() !== "en") return text;
  // A word that starts lower case and has a capital later is a name (wLib): keep it.
  const sentence = /^[a-z]+[A-Z]/.test(text) ? text : text.charAt(0).toUpperCase() + text.slice(1);
  return /[.!?…]$/.test(sentence) ? sentence : `${sentence}.`;
};
