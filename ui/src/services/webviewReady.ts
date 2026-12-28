// SPDX-License-Identifier: GPL-3.0-or-later
// Whether the backend can be called. In its own file, because main.ts needs it before
// services/api.ts may load: that one already needs the texts of the page.

export type ApiInvoker = (...args: unknown[]) => unknown;
export interface PyWebViewBridge {
  api?: Record<string, ApiInvoker>;
}

declare global {
  interface Window {
    pywebview?: PyWebViewBridge;
  }
}

// pywebview creates window.pywebview with an empty api object before
// `_createApi` runs, so the object alone does not mean the bridge is ready.
const bridgeIsReady = (): boolean => {
  const api = window.pywebview?.api;
  return !!api && Object.keys(api).length > 0;
};

// Let PyWebview inject before we consider it fully ready, though in Vue we usually just call it on mount
export function onWebviewReady(callback: () => void): void {
  if (bridgeIsReady()) {
    callback();
  } else if (window.pywebview || /QtWebEngine\//.test(window.navigator?.userAgent ?? "")) {
    // Desktop shell (always gui="qt"): the API is injected after load, so wait
    // instead of running once against mocks and again for real.
    window.addEventListener("pywebviewready", () => callback(), { once: true });
  } else {
    // Plain browser (UI-only dev): pywebviewready never fires, so use mocks now.
    callback();
  }
}

/** Only for main.ts; everything else goes through services/api.ts. */
export const callBridge = async (method: "log_ui_error" | "get_translation_texts", ...args: unknown[]): Promise<unknown> =>
  window.pywebview?.api?.[method]?.(...args);
