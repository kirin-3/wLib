// SPDX-License-Identifier: GPL-3.0-or-later
import { ref, shallowRef } from "vue";
import type {
  ApiBasicResponse,
  CatalogStatusResponse,
  OnboardingFinishResponse,
  OnboardingFinishStatus,
  OnboardingReleaseHoldResponse,
  OnboardingStateResponse,
  OnboardingStepId,
  OnboardingStepResponse,
  SettingsResponse,
} from "../services/api";

export interface OnboardingStepMeta {
  id: OnboardingStepId;
  label: string;
}

// The ids are the ones the six-step setup (wLib 1.1 to 1.3) used for the
// nearest step, so an older wLib resumes there.
export const ONBOARDING_STEPS: readonly OnboardingStepMeta[] = [
  { id: "welcome", label: "Welcome" },
  { id: "catalog", label: "Information sources" },
  { id: "import", label: "Build your library" },
] as const;

// Every step id ever saved, mapped to its step now.
const LEGACY_STEPS: Readonly<Record<string, OnboardingStepId>> = {
  welcome: "welcome",
  catalog: "catalog",
  lc: "catalog",
  import: "import",
  extension: "import",
  done: "import",
};

export function normalizeStep(value: unknown): OnboardingStepId {
  if (typeof value === "string") {
    const normalized = value.trim().toLowerCase();
    if (Object.hasOwn(LEGACY_STEPS, normalized)) return LEGACY_STEPS[normalized] ?? "welcome";
  }
  return "welcome";
}

export function stepIndex(step: OnboardingStepId): number {
  const index = ONBOARDING_STEPS.findIndex((item) => item.id === step);
  return index >= 0 ? index : 0;
}

export function stepNumber(step: OnboardingStepId): number {
  return stepIndex(step) + 1;
}

export function stepMeta(step: OnboardingStepId): OnboardingStepMeta {
  return ONBOARDING_STEPS[stepIndex(step)] ?? ONBOARDING_STEPS[0]!;
}

export function nextStep(step: OnboardingStepId): OnboardingStepId | null {
  return ONBOARDING_STEPS[stepIndex(step) + 1]?.id ?? null;
}

export function prevStep(step: OnboardingStepId): OnboardingStepId | null {
  const idx = stepIndex(step);
  return idx > 0 ? (ONBOARDING_STEPS[idx - 1]?.id ?? null) : null;
}

export function stepAnnouncement(step: OnboardingStepId): string {
  return `Step ${stepNumber(step)} of ${ONBOARDING_STEPS.length}, ${stepMeta(step).label}`;
}

export type OnboardingRailState = "done" | "current" | "upcoming";

export interface OnboardingRailItem {
  id: OnboardingStepId;
  label: string;
  state: OnboardingRailState;
  /** Screen reader name, for example "Welcome, done". */
  srLabel: string;
}

export function railStepStates(current: OnboardingStepId): OnboardingRailItem[] {
  const currentIdx = stepIndex(current);
  return ONBOARDING_STEPS.map((meta, idx) => {
    const state: OnboardingRailState = idx === currentIdx ? "current" : idx < currentIdx ? "done" : "upcoming";
    // The current step needs no suffix: aria-current already names it.
    const suffix = state === "done" ? ", done" : state === "upcoming" ? ", not started" : "";
    return { id: meta.id, label: meta.label, state, srLabel: `${meta.label}${suffix}` };
  });
}

/**
 * True when the step rail becomes the compact top bar: under 56rem of CSS
 * width (64rem in TV mode). Larger text sizes raise the root font size, so
 * the same window reaches the compact layout sooner.
 */
export function compactRailFor(windowCssWidth: number, rootFontPx: number, tvMode: boolean): boolean {
  const rem = rootFontPx > 0 ? rootFontPx : 16;
  return windowCssWidth < 56 * rem || (tvMode && windowCssWidth < 64 * rem);
}

// ---------------------------------------------------------------------------
// Information sources

/** Where a setting applies: every synced device, or only this one. */
export type SettingScope = "shared" | "device";

export const SCOPE_LABEL: Readonly<Record<SettingScope, string>> = {
  shared: "All your devices",
  device: "This device",
};

/** The site switches edit the synced list, or the device list while the override is on. */
export function sitesScope(overrideEnabled: boolean): SettingScope {
  return overrideEnabled ? "device" : "shared";
}

export interface LcThreadsState {
  /** Off while LewdCorner itself is off; only this switch depends on it. */
  disabled: boolean;
  help: string;
  /** Shown while the catalog is off: threads are not suggested from it. */
  catalogNote: string;
}

export function lcThreadsState(lcSiteOn: boolean, catalogEnabled: boolean): LcThreadsState {
  return {
    disabled: !lcSiteOn,
    help: lcSiteOn
      ? "Find LewdCorner threads for your games and show the LewdCorner thread field. Games that already have an LC thread use it either way."
      : "Turn on LewdCorner to use this.",
    catalogNote: catalogEnabled ? "" : "With the catalog off, wLib does not suggest LewdCorner threads from it.",
  };
}

export interface CatalogStepCopy {
  /** Help text under the catalog switch: what On and Off do, said before the user acts. */
  help: string;
  /** The card: what the catalog gives when on, or what is missing when off. */
  heading: string;
  tone: "brand" | "muted";
  items: readonly string[];
}

const CATALOG_ON_ITEMS = [
  "Browse and search games in Discover",
  "Filled-in game details, covers, tags and ratings",
  "Matching LewdCorner threads when Find LewdCorner threads is on",
  "Linked DLsite, VNDB, Steam and Ryuugames pages",
] as const;

const CATALOG_OFF_ITEMS = [
  "No games to browse in Discover",
  "No catalog details, covers, tags or ratings",
  "No automatic LewdCorner thread matching",
  "No automatic DLsite, VNDB, Steam or Ryuugames links",
] as const;

export const CATALOG_SENDS = [
  "Only requests for the shared catalog files",
  "No library list, game titles or play history",
  "No account data and no user identifier",
] as const;

/**
 * Copy for the catalog switch. Turning the catalog off deletes catalog.db and
 * discover-index.db, so the help names the deletion only when a local copy
 * exists (a new install holds the download until the user leaves the step).
 */
export function catalogStepCopy(enabled: boolean, installed: boolean): CatalogStepCopy {
  const off = installed ? "When off, wLib deletes its local catalog copy." : "When off, wLib does not download it.";
  return {
    help: `When on, wLib checks for a new catalog at most every 6 hours. ${off}`,
    heading: enabled ? "What you get" : "Without the catalog",
    tone: enabled ? "brand" : "muted",
    items: enabled ? CATALOG_ON_ITEMS : CATALOG_OFF_ITEMS,
  };
}

// ---------------------------------------------------------------------------
// Build your library

export type LibraryActionId = "scan" | "add" | "external" | "discover" | "empty";

/**
 * When queued browser extension requests may run after the hand-off: once
 * the opened dialog closes, once the user leaves the opened page, or at once.
 */
export type LibraryActionRelease = "dialog" | "route" | "none";

export interface LibraryActionTarget {
  path: string;
  query?: Record<string, string>;
  hash?: string;
}

export interface LibraryAction {
  id: LibraryActionId;
  label: string;
  detail: string;
  /** False: shown, but cannot be chosen (Browse catalog with the catalog off). */
  available: boolean;
  /** Why it is not available. */
  note: string;
  target: LibraryActionTarget;
  release: LibraryActionRelease;
}

export function libraryActions(input: { catalogEnabled: boolean }): LibraryAction[] {
  return [
    {
      id: "scan",
      label: "Scan a folder",
      detail: "Find the games in a folder on this computer.",
      available: true,
      note: "",
      target: { path: "/", query: { action: "scan" } },
      release: "dialog",
    },
    {
      id: "add",
      label: "Add a game",
      detail: "Enter a title, an executable or a thread link.",
      available: true,
      note: "",
      target: { path: "/", query: { action: "add" } },
      release: "dialog",
    },
    {
      id: "external",
      label: "Import from another app",
      detail: "F95Checker, Atlas, Playnite and more. You see a preview first.",
      available: true,
      note: "",
      target: { path: "/import-export", query: { from: "setup" }, hash: "#external" },
      release: "route",
    },
    {
      id: "discover",
      label: "Browse the catalog",
      detail: "Find games in Discover and add them.",
      available: input.catalogEnabled,
      note: input.catalogEnabled ? "" : "Turn on the game catalog to browse it.",
      target: { path: "/discover" },
      release: "route",
    },
    {
      id: "empty",
      label: "Start with an empty library",
      detail: "Add games later from the Library.",
      available: true,
      note: "",
      target: { path: "/" },
      release: "none",
    },
  ];
}

// ---------------------------------------------------------------------------
// Queued browser extension requests

export interface PendingExtensionRequest {
  /** The game's name for the notice. */
  title: string;
  /** Provider ids the request needs; none means any device policy is fine. */
  sites: readonly string[];
  run: () => void | Promise<void>;
}

/** True when the request may still run with the sites turned off now. */
export function extensionRequestAllowed(request: PendingExtensionRequest, sitesOff: readonly string[]): boolean {
  if (!request.sites.length) return true;
  return request.sites.some((site) => !sitesOff.includes(site));
}

// ---------------------------------------------------------------------------
// Controller

export type OnboardingMode = "first-run" | "replay";
export type OnboardingDirection = "forward" | "backward";

export interface OnboardingApiClient {
  getOnboardingState(): Promise<OnboardingStateResponse>;
  setOnboardingStep(step: OnboardingStepId): Promise<OnboardingStepResponse>;
  finishOnboarding(status: OnboardingFinishStatus): Promise<OnboardingFinishResponse>;
  releaseCatalogHold(): Promise<OnboardingReleaseHoldResponse>;
  dismissOnboardingIntro(): Promise<ApiBasicResponse>;
  getSettings(): Promise<Partial<SettingsResponse>>;
  getCatalogStatus(): Promise<CatalogStatusResponse>;
}

/** A setting save that failed; `retry` runs the same change again. */
export interface FailedSave {
  label: string;
  retry: () => Promise<boolean>;
}

/** What the footer retries after a failure. */
export type BlockedAction = { kind: "next" } | { kind: "back" } | { kind: "skip" } | { kind: "library"; action: LibraryAction };

export interface OnboardingClosed {
  /** The library action to open now, or null (Skip, replay without action). */
  action: LibraryAction | null;
}

export function createOnboardingController(client: OnboardingApiClient) {
  const open = ref(false);
  const mode = ref<OnboardingMode>("first-run");
  const step = ref<OnboardingStepId>("welcome");
  const direction = ref<OnboardingDirection>("forward");
  const busy = ref(false);
  const introVisible = ref(false);
  const introError = ref("");
  const handoffPending = ref(false);
  const setupHeld = ref(true);

  const catalogEnabled = ref(true);
  const catalogInstalled = ref(false);
  const lcEnabled = ref(false);
  /** The synced `sources_off` list. */
  const sitesOff = ref<string[]>([]);
  const overrideEnabled = ref(false);
  /** The device list, used while the override is on. */
  const sitesOffOverride = ref<string[]>([]);
  const localOnly = ref(false);
  const providers = ref<{ id: string; display_name: string }[]>([]);

  /** A save failed and blocks leaving the step until a retry works. */
  const failedSave = shallowRef<FailedSave | null>(null);
  /** The footer message after a failed Next, Skip or library action. */
  const actionError = ref("");
  const blockedAction = shallowRef<BlockedAction | null>(null);

  let pendingSave: Promise<boolean> | null = null;
  const failures = new Map<string, FailedSave>();
  const pendingExtensionRequests: PendingExtensionRequest[] = [];

  const effectiveSitesOff = (): string[] =>
    overrideEnabled.value ? sitesOffOverride.value : sitesOff.value;

  const hydrateCurrentState = async (): Promise<void> => {
    const [settingsRes, catalogRes] = await Promise.allSettled([client.getSettings(), client.getCatalogStatus()]);
    if (settingsRes.status === "fulfilled" && settingsRes.value) {
      const settings = settingsRes.value;
      catalogEnabled.value = settings.catalog_enabled !== false;
      lcEnabled.value = settings.lc_enabled === true;
      sitesOff.value = [...(settings.sources_off ?? [])];
      overrideEnabled.value = settings.sources_override_enabled === true;
      sitesOffOverride.value = [...(settings.sources_off_override ?? [])];
      localOnly.value = settings.local_only === true;
      providers.value = [...(settings.providers ?? [])];
    }
    if (catalogRes.status === "fulfilled" && catalogRes.value?.success !== false) {
      if (typeof catalogRes.value.enabled === "boolean") catalogEnabled.value = catalogRes.value.enabled;
      catalogInstalled.value = catalogRes.value.installed === true;
    }
  };

  const resetRun = (): void => {
    direction.value = "forward";
    busy.value = false;
    failures.clear();
    failedSave.value = null;
    actionError.value = "";
    blockedAction.value = null;
  };

  /**
   * Run a setting save and keep track of it: Next and Skip wait for every
   * save, and a failed one blocks them until a retry works. `run` applies the
   * change on success and reverts the control on failure.
   */
  const trackSave = (label: string, run: () => Promise<boolean>): Promise<boolean> => {
    // Provider switches write a whole list. Build each new list only after
    // the previous write has applied its result.
    const attempt = (pendingSave ? pendingSave.then(run) : run())
      .catch((error: unknown) => {
        console.error(`Could not save ${label}`, error);
        return false;
      })
      .then((ok) => {
        if (ok) failures.delete(label);
        else failures.set(label, { label, retry: () => trackSave(label, run) });
        failedSave.value = failures.values().next().value ?? null;
        if (pendingSave === attempt) pendingSave = null;
        return ok;
      });
    pendingSave = attempt;
    return attempt;
  };

  /** Wait for every save; true when none failed. */
  const settleSaves = async (): Promise<boolean> => {
    while (pendingSave) await pendingSave;
    return failedSave.value === null;
  };

  const block = (action: BlockedAction, message: string): false => {
    blockedAction.value = action;
    actionError.value = message;
    return false;
  };

  const clearBlock = (): void => {
    blockedAction.value = null;
    actionError.value = "";
  };

  const savesFailedMessage = (): string =>
    `${failedSave.value?.label ?? "A choice"} was not saved. Retry, or change it again.`;

  const start = async (initialState?: OnboardingStateResponse): Promise<boolean> => {
    let state = initialState;
    if (!state) {
      try {
        state = await client.getOnboardingState();
      } catch (error) {
        console.error("Could not read onboarding state", error);
        return false;
      }
    }
    if (!state || state.success === false) return false;
    const profile = state.profile ?? (state.status ? "finished" : "fresh");
    setupHeld.value = state.catalog_held ?? (profile === "fresh" || (profile === "pending" && normalizeStep(state.step) !== "import"));
    if (profile === "existing" || profile === "finished" || state.status === "done" || state.status === "skipped") {
      introVisible.value = state.intro === true;
      return false;
    }

    await hydrateCurrentState();
    mode.value = "first-run";
    step.value = normalizeStep(state.step);
    resetRun();
    // Never let a slow Welcome write overwrite a later step.
    if (!state.step) await saveStep(step.value);
    open.value = true;
    return true;
  };

  const replay = async (): Promise<void> => {
    await hydrateCurrentState();
    mode.value = "replay";
    step.value = "welcome";
    resetRun();
    open.value = true;
  };

  const saveStep = async (target: OnboardingStepId): Promise<boolean> => {
    if (mode.value !== "first-run") return true;
    try {
      return (await client.setOnboardingStep(target))?.success === true;
    } catch (error) {
      console.error("Could not save onboarding step", error);
      return false;
    }
  };

  const move = async (kind: "next" | "back"): Promise<boolean> => {
    if (busy.value || !open.value) return false;
    const current = step.value;
    const target = kind === "next" ? nextStep(current) : prevStep(current);
    if (!target) return false;
    busy.value = true;
    try {
      if (!(await settleSaves())) return block({ kind }, savesFailedMessage());
      if (!(await saveStep(target))) return block({ kind }, "Setup progress could not be saved. Retry.");
      if (target === "import" && mode.value === "first-run" && setupHeld.value) {
        let released = false;
        try {
          released = (await client.releaseCatalogHold())?.success === true;
        } catch (error) {
          console.error("Could not release catalog hold", error);
        }
        if (!released) {
          await saveStep(current);
          return block({ kind }, "wLib could not continue. Retry.");
        }
        setupHeld.value = false;
      }
      clearBlock();
      direction.value = kind === "next" ? "forward" : "backward";
      step.value = target;
      return true;
    } finally {
      busy.value = false;
    }
  };

  const next = () => move("next");
  const back = () => move("back");

  // Store the end of setup, then close. A failure keeps setup open with the
  // message; nothing is handed off, so a retry cannot open anything twice.
  const closeWithStatus = async (
    status: OnboardingFinishStatus,
    blocked: BlockedAction,
  ): Promise<boolean> => {
    if (!(await settleSaves())) return block(blocked, savesFailedMessage());
    if (mode.value === "first-run") {
      let saved = false;
      try {
        saved = (await client.finishOnboarding(status))?.success === true;
      } catch (error) {
        console.error("Could not finish onboarding", error);
      }
      if (!saved) return block(blocked, "Setup could not be saved. Retry.");
    }
    clearBlock();
    introVisible.value = false;
    handoffPending.value = true;
    setupHeld.value = false;
    open.value = false;
    return true;
  };

  const skip = async (): Promise<boolean> => {
    if (busy.value || !open.value) return false;
    busy.value = true;
    try {
      return await closeWithStatus("skipped", { kind: "skip" });
    } finally {
      busy.value = false;
    }
  };

  /** End setup with a library action. Resolves the action to open, or null. */
  const chooseLibraryAction = async (action: LibraryAction): Promise<LibraryAction | null> => {
    if (busy.value || !open.value || !action.available) return null;
    busy.value = true;
    try {
      return (await closeWithStatus("done", { kind: "library", action })) ? action : null;
    } finally {
      busy.value = false;
    }
  };

  /** Retry the failed save, then the blocked action. */
  const retry = async (): Promise<OnboardingClosed | null> => {
    if (busy.value || !open.value) return null;
    busy.value = true;
    try {
      await settleSaves();
      for (const failure of [...failures.values()]) await failure.retry();
      if (failedSave.value) {
        actionError.value = savesFailedMessage();
        return null;
      }
    } finally {
      busy.value = false;
    }
    const blocked = blockedAction.value;
    if (!blocked) {
      clearBlock();
      return null;
    }
    if (blocked.kind === "next" || blocked.kind === "back") {
      await move(blocked.kind);
      return null;
    }
    if (blocked.kind === "skip") return (await skip()) ? { action: null } : null;
    const action = await chooseLibraryAction(blocked.action);
    return action ? { action } : null;
  };

  const dismissIntro = async (): Promise<boolean> => {
    try {
      if ((await client.dismissOnboardingIntro())?.success === true) {
        introVisible.value = false;
        introError.value = "";
        return true;
      }
    } catch (error) {
      console.error("Could not save the introduction state", error);
    }
    introError.value = "Could not save your choice. Try dismissing this message again.";
    return false;
  };

  const enqueueExtensionRequest = (request: PendingExtensionRequest): void => {
    pendingExtensionRequests.push(request);
  };

  /**
   * Run queued extension requests in arrival order, one at a time. Each one
   * reads the settings again first and is dropped (`onDropped`) when every
   * site it needs is off now.
   */
  const drainExtensionRequests = async (
    onDropped?: (request: PendingExtensionRequest) => void,
    waitForDialog?: () => Promise<void>,
  ): Promise<void> => {
    while (pendingExtensionRequests.length) {
      const request = pendingExtensionRequests.shift()!;
      try {
        let off = effectiveSitesOff();
        try {
          const settings = await client.getSettings();
          off = [...(settings.effective_sources_off ?? settings.sources_off ?? off)];
        } catch (error) {
          console.error("Could not read settings for a queued extension request", error);
        }
        if (!extensionRequestAllowed(request, off)) {
          onDropped?.(request);
          continue;
        }
        await request.run();
        await waitForDialog?.();
      } catch (error) {
        console.error("Failed to run queued extension request", error);
      }
    }
    handoffPending.value = false;
  };

  const setBusy = (value: boolean): void => {
    busy.value = value;
  };

  return {
    open,
    mode,
    step,
    direction,
    busy,
    introVisible,
    introError,
    handoffPending,
    setupHeld,
    catalogEnabled,
    catalogInstalled,
    lcEnabled,
    sitesOff,
    overrideEnabled,
    sitesOffOverride,
    localOnly,
    providers,
    failedSave,
    actionError,
    blockedAction,
    pendingExtensionRequests,
    effectiveSitesOff,
    start,
    replay,
    next,
    back,
    skip,
    chooseLibraryAction,
    retry,
    trackSave,
    settleSaves,
    dismissIntro,
    setBusy,
    enqueueExtensionRequest,
    drainExtensionRequests,
  };
}

export type OnboardingController = ReturnType<typeof createOnboardingController>;
