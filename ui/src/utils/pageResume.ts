// SPDX-License-Identifier: GPL-3.0-or-later
// A page in the tray may be unloaded to free its memory (core/ui_events.py,
// core/page_unload.py). This module knows whether that is safe, and brings the
// next page back as this one was.
//
// Unknown means no: a view must register itself (usePageResume), and any open
// dialog, typed text, selection or notice keeps the page. The state goes to
// the memory of the backend, so a new start of wLib never restores a view.

/** What keeps the page loaded. All of it must be calm. */
export interface PageFacts {
  /** The page has done all the work of its start. */
  started: boolean;
  /** The name that the shown view registered; "" when it did not. */
  view: string;
  /** The first setup is open, or an extension request waits for its end. */
  setup: boolean;
  /** Dialogs with a keyboard scope (utils/modalKeyboard.ts). */
  dialogs: number;
  /** Open questions (utils/confirm.ts). */
  questions: number;
  /** A dialog, menu or list popup in the page. */
  layer: boolean;
  /** Notices that the next page could not make again, such as an Undo offer (toastComesBack in utils/toast.ts). */
  toasts: number;
  /** Games whose removal or uninstall still waits for its Undo time. */
  pendingUndo: number;
  /** User work that runs in the page (utils/uiBusy.ts). */
  busy: boolean;
  /** Calls to the backend that have no answer yet. */
  calls: number;
  /** A form field that the user changed and that nothing has saved. */
  typed: boolean;
  /** What the views themselves name: a selection, a draft, a running action. */
  holds: readonly string[];
}

/** The first answer of each page. */
export const PAGE_STARTS = "the page still starts";
/** core/page_unload.py knows this text: the page may answer again later. */
export const REQUEST_OPEN = "a request has no answer yet";

/** Why the page must stay loaded, or "". */
export const unloadBlocker = (facts: PageFacts): string => {
  if (!facts.started) return PAGE_STARTS;
  if (!facts.view) return "the view does not say that it can come back";
  if (facts.setup) return "the setup is open";
  if (facts.dialogs > 0 || facts.questions > 0 || facts.layer) return "a dialog or menu is open";
  if (facts.toasts > 0) return "a notice is open";
  if (facts.pendingUndo > 0) return "an Undo offer is open";
  if (facts.busy) return "the page works on the library";
  if (facts.typed) return "a field has unsaved input";
  if (facts.holds.length) return facts.holds[0] ?? "";
  if (facts.calls > 0) return REQUEST_OPEN;
  return "";
};

// --- the form fields --------------------------------------------------------

const FIELDS = "input, textarea, select, [contenteditable]:not([contenteditable='false'])";
/** Marks a field whose value the view keeps itself, such as a search. */
export const KEPT_FIELD = "data-page-kept";
/** Marks a field in a row that saves by itself, but whose own text needs a button. */
export const DRAFT_FIELD = "data-draft";

/** Marks a field, or a group of them, that saves on change without a row state. */
export const SAVES_FIELD = "data-saves-itself";

interface FieldLike {
  isConnected: boolean;
  value?: unknown;
  closest(selector: string): { getAttribute(name: string): string | null } | null;
}

/** Whether a changed field holds nothing that would be lost. */
export const fieldSettled = (field: FieldLike): boolean => {
  if (!field.isConnected || field.closest(`[${KEPT_FIELD}]`)) return true;
  if (field.closest(`[${DRAFT_FIELD}]`)) return !field.value;
  if (field.closest(`[${SAVES_FIELD}]`)) return true;
  // A Settings row saves on change or when the field loses the focus, see
  // commitTypedField(). Then only a failed or running save counts.
  const row = field.closest("[data-save-state]")?.getAttribute("data-save-state");
  return row === "idle" || row === "saved";
};

const changedFields = new Set<Element & FieldLike>();
const rememberField = (event: Event) => {
  const field = event.target;
  if (field instanceof Element && field.matches(FIELDS)) changedFields.add(field as Element & FieldLike);
};
export const watchFields = (target: Pick<Document, "addEventListener">): void => {
  target.addEventListener("input", rememberField, true);
  target.addEventListener("change", rememberField, true);
};
const hasUnsavedField = (page: Pick<Document, "querySelector">): boolean => {
  // Text that is not valid was never saved, and neither was a failed field.
  if (page.querySelector("[data-save-state='error'], [data-save-state='saving'], [aria-invalid='true']")) return true;
  for (const field of [...changedFields]) if (!field.isConnected) changedFields.delete(field);
  return [...changedFields].some((field) => !fieldSettled(field));
};

/** Text saves when its field loses the focus. A window that hides can leave it
 *  there, so the page takes it away. */
let settling = false;
export const commitTypedField = (page: Pick<Document, "activeElement">): void => {
  const field = page.activeElement;
  if (!(field instanceof HTMLElement) || !changedFields.has(field)) return;
  if (field.closest(`[${DRAFT_FIELD}], [${KEPT_FIELD}]`)) return;
  if (field.closest(`[data-save-state], [${SAVES_FIELD}]`)) {
    field.blur();
    // The page shows a moment later whether the text was valid.
    settling = true;
    setTimeout(() => { settling = false; }, 100);
  }
};

const LAYERS = "dialog[open], [aria-modal='true'], [role='dialog'], [role='alertdialog'], [role='menu'], [role='listbox']";
/** An open layer. A closed drawer stays in the page, but hidden from everyone. */
export const layerOpen = (page: Pick<Document, "querySelectorAll">): boolean =>
  [...page.querySelectorAll(LAYERS)].some((element) => !element.closest("[aria-hidden='true'], [inert]"));

// --- what the views register ------------------------------------------------

export interface KeptValue {
  key: string;
  read: () => unknown;
  /** Gets only what `read` of the page before gave, but check its shape. */
  write: (value: unknown) => void;
}
export interface KeptScroll {
  key: string;
  element: () => HTMLElement | null | undefined;
}
type Hold = () => string;

const views: string[] = [];
const holds = new Set<Hold>();
const values = new Set<KeptValue>();
const scrolls = new Set<KeptScroll>();
const remover = <T>(set: Set<T>, entry: T) => () => { set.delete(entry); };

/** The view can be unloaded and come back. */
export const registerView = (name: string): (() => void) => {
  views.push(name);
  return () => {
    const index = views.lastIndexOf(name);
    if (index !== -1) views.splice(index, 1);
  };
};
/** `hold` gives the reason why the page must stay, or "". */
export const holdPage = (hold: Hold): (() => void) => {
  holds.add(hold);
  return remover(holds, hold);
};
export const keepValue = (entry: KeptValue): (() => void) => {
  values.add(entry);
  applyValue(entry);
  return remover(values, entry);
};
export const keepScroll = (entry: KeptScroll): (() => void) => {
  scrolls.add(entry);
  applyScroll(entry);
  return remover(scrolls, entry);
};

/** The parts of PageFacts that this module knows. */
export const registeredFacts = (page: Document): Pick<PageFacts, "view" | "layer" | "typed" | "holds"> => ({
  // While one view leaves and the next one comes, both are there.
  view: views.length === 1 ? views[0] ?? "" : "",
  layer: layerOpen(page),
  typed: hasUnsavedField(page),
  holds: [...(settling ? [REQUEST_OPEN] : []), ...[...holds].map((hold) => hold()).filter(Boolean)],
});

// --- the state --------------------------------------------------------------

export interface PageState {
  path: string;
  values: Record<string, unknown>;
  scroll: Record<string, number>;
}

/** Values with this prefix belong to the app, not to the view that is shown. */
export const APP_VALUE = "app.";

export const collectPageState = (path: string): PageState => ({
  path,
  values: Object.fromEntries([...values].map((entry) => [entry.key, entry.read()])),
  scroll: Object.fromEntries([...scrolls].flatMap((entry) => {
    const top = entry.element()?.scrollTop ?? 0;
    return top > 0 ? [[entry.key, top]] : [];
  })),
});

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const waitingValues = new Map<string, unknown>();
const waitingScrolls = new Map<string, number>();
let resumed = false;
// Another number ends the scrolling that still waits for its list.
let scrollRun = 0;

/** Whether this page continues one that was unloaded, so it is no new start. */
export const pageResumed = (): boolean => resumed;

let settleResume = (): void => {};
/**
 * Settles once it is known whether this page continues an unloaded one. The
 * values of that page are back by then.
 */
export const resumeKnown = new Promise<void>((resolve) => { settleResume = resolve; });

/** Takes the answer of `take_page_resume`. `path` is where this page is now. */
export const resumePage = (answer: { resumed?: unknown; state?: unknown } | null | undefined, path: string): boolean => {
  if (answer?.resumed !== true) {
    settleResume();
    return false;
  }
  resumed = true;
  const state = isRecord(answer.state) ? answer.state : {};
  // A notification or the extension can have opened another page meanwhile.
  const samePage = state.path === path;
  if (isRecord(state.values)) {
    for (const [key, value] of Object.entries(state.values)) {
      if (samePage || key.startsWith(APP_VALUE)) waitingValues.set(key, value);
    }
  }
  if (samePage && isRecord(state.scroll)) {
    for (const [key, top] of Object.entries(state.scroll)) if (typeof top === "number") waitingScrolls.set(key, top);
  }
  for (const entry of values) applyValue(entry);
  for (const entry of scrolls) applyScroll(entry);
  settleResume();
  return true;
};

/** The user goes on to another page: what still waits belongs to the old one. */
export const forgetViewState = (): void => {
  for (const key of [...waitingValues.keys()]) if (!key.startsWith(APP_VALUE)) waitingValues.delete(key);
  waitingScrolls.clear();
  scrollRun++;
};

function applyValue(entry: KeptValue): void {
  if (!waitingValues.has(entry.key)) return;
  const value = waitingValues.get(entry.key);
  waitingValues.delete(entry.key);
  try {
    entry.write(value);
  } catch (error) {
    console.error(`Could not restore ${entry.key}`, error);
  }
}

function applyScroll(entry: KeptScroll): void {
  const top = waitingScrolls.get(entry.key);
  if (top === undefined) return;
  waitingScrolls.delete(entry.key);
  void restoreScroll(entry.element, top);
}

export const SCROLL_LIMIT_MS = 10_000;
const SCROLL_STEP_MS = 40;
// A list that renders only its visible rows measures them after the first jump.
const SCROLL_SETTLE_MS = 600;
const USER_MOVES = ["wheel", "pointerdown", "keydown", "touchstart", "wlib-controller-action"] as const;

/** Scrolls to `top` once the list is long enough, and holds it until the rows
 *  have their size. The user's own move ends it. */
export const restoreScroll = async (
  element: KeptScroll["element"],
  top: number,
  target: Pick<Window, "addEventListener" | "removeEventListener"> = window,
): Promise<void> => {
  let moved = false;
  const onMove = () => { moved = true; };
  for (const name of USER_MOVES) target.addEventListener(name, onMove, { capture: true });
  const started = Date.now();
  const run = scrollRun;
  let reached = 0;
  try {
    while (!moved && run === scrollRun) {
      const box = element();
      const now = Date.now();
      const room = box ? box.scrollHeight - box.clientHeight : 0;
      const late = now - started > SCROLL_LIMIT_MS;
      if (box && (room >= top - 1 || late)) {
        if (Math.abs(box.scrollTop - top) > 1) box.scrollTop = top;
        reached ||= now;
      }
      if (late || (reached && now - reached > SCROLL_SETTLE_MS)) return;
      await new Promise((resolve) => setTimeout(resolve, SCROLL_STEP_MS));
    }
  } finally {
    for (const name of USER_MOVES) target.removeEventListener(name, onMove, { capture: true });
  }
};

// --- the page right now ------------------------------------------------------

let page: { facts: () => PageFacts; state: () => PageState } | null = null;
/** App.vue says how to read the page, for a visible page that wants to load again. */
export const describePage = (facts: () => PageFacts, state: () => PageState): void => { page = { facts, state }; };
export const pageBlocker = (): string => (page ? unloadBlocker(page.facts()) : PAGE_STARTS);
export const currentPageState = (): PageState => page?.state() ?? { path: "", values: {}, scroll: {} };

// --- the reports ------------------------------------------------------------

export const REPORT_MS = 3000;
// The status polls ask often; an answer is a matter of milliseconds.
const REQUEST_WAIT_MS = 300;

/**
 * Says while the page is hidden whether it may be unloaded. Again each few
 * seconds, because a request can still have been on its way; the backend
 * freezes a hidden page after a minute, and then the last answer counts.
 */
export const startPageReports = (
  page: Pick<Document, "addEventListener" | "removeEventListener" | "visibilityState">,
  facts: () => PageFacts,
  state: () => PageState,
  send: (mayUnload: boolean, reason: string, state: PageState) => Promise<unknown>,
): (() => void) => {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const report = () => {
    clearTimeout(timer);
    timer = undefined;
    if (page.visibilityState !== "hidden") return;
    let blocker: string;
    let current: PageState = { path: "", values: {}, scroll: {} };
    try {
      blocker = unloadBlocker(facts());
      if (!blocker) current = state();
    } catch (error) {
      console.error("Could not read the state of the page", error);
      blocker = "the state of the page is unknown";
    }
    send(!blocker, blocker, current).catch((error: unknown) => {
      console.error("Could not report the state of the page", error);
    });
    timer = setTimeout(report, blocker === REQUEST_OPEN ? REQUEST_WAIT_MS : REPORT_MS);
  };
  // "freeze" comes right before the page stops: the answer that counts.
  const events = ["visibilitychange", "freeze"];
  for (const name of events) page.addEventListener(name, report);
  report();
  return () => {
    clearTimeout(timer);
    for (const name of events) page.removeEventListener(name, report);
  };
};
