// SPDX-License-Identifier: GPL-3.0-or-later
import { reactive } from "vue";
import { t } from "../i18n/index.ts";

export interface NetworkPolicyState {
  setupHold: boolean;
  localOnly: boolean;
  sitesOff: string[];
}

export const networkPolicyState: NetworkPolicyState = reactive({
  setupHold: false,
  localOnly: false,
  sitesOff: [],
});

const PROVIDER_HOST_SUFFIXES: ReadonlyArray<readonly [string, string]> = [
  ["f95zone.to", "f95"],
  ["lewdcorner.com", "lc"],
  ["dlsite.com", "dlsite"],
  ["dlsite.jp", "dlsite"],
  ["vndb.org", "vndb"],
  ["ryuugames.com", "ryuugames"],
  ["steampowered.com", "steam"],
  ["steamstatic.com", "steam"],
  ["steamcommunity.com", "steam"],
  ["itch.io", "itch"],
  ["itch.zone", "itch"],
  ["anime-sharing.com", "animesharing"],
];

const LOCAL_HOSTS = new Set(["127.0.0.1", "localhost", "::1", "[::1]"]);

export function setNetworkPolicyState(next: {
  setupHold?: boolean;
  localOnly?: boolean | undefined;
  sitesOff?: readonly string[] | undefined;
}): void {
  if (typeof next.setupHold === "boolean") networkPolicyState.setupHold = next.setupHold;
  if (typeof next.localOnly === "boolean") {
    networkPolicyState.localOnly = next.localOnly;
  }
  if (next.sitesOff !== undefined) {
    networkPolicyState.sitesOff = [...next.sitesOff];
  }
}

export function isLocalOnly(): boolean {
  return networkPolicyState.localOnly;
}

export function effectiveSitesOff(): readonly string[] {
  return networkPolicyState.sitesOff;
}

export function isSiteEnabled(site: string): boolean {
  const key = site.trim().toLowerCase();
  return !!key && !networkPolicyState.sitesOff.includes(key);
}

export function effectiveSourcesOff(
  sharedOff: readonly string[],
  overrideEnabled: boolean,
  overrideOff: readonly string[],
): string[] {
  return overrideEnabled ? [...overrideOff] : [...sharedOff];
}

export function isLocalMediaUrl(url: string): boolean {
  const text = url.trim();
  if (!text) return false;
  try {
    // Resolve relative paths as the loopback page does, including backslashes
    // and scheme-relative URLs that the browser treats as a remote host.
    const parsed = new URL(text, "http://127.0.0.1/");
    if (["data:", "blob:", "about:"].includes(parsed.protocol)) return true;
    if (parsed.protocol === "file:" && !parsed.hostname) return true;
    return LOCAL_HOSTS.has(parsed.hostname.replace(/\.+$/, ""));
  } catch {
    return false;
  }
}

export function providerForMediaUrl(url: string): string {
  try {
    const host = new URL(url, "http://127.0.0.1/").hostname.replace(/\.+$/, "");
    for (const [suffix, provider] of PROVIDER_HOST_SUFFIXES) {
      if (host === suffix || host.endsWith(`.${suffix}`)) return provider;
    }
  } catch {
    return "";
  }
  return "";
}

export function isRemoteMediaAllowed(url: string): boolean {
  const text = url.trim();
  if (!text) return false;
  if (isLocalMediaUrl(text)) return true;
  if (networkPolicyState.setupHold || networkPolicyState.localOnly) return false;
  const provider = providerForMediaUrl(text);
  if (provider && !isSiteEnabled(provider)) return false;
  return true;
}

export interface LocalOnlyConfirmPrompt {
  title: string;
  message: string;
  confirmLabel: string;
  cancelLabel: string;
}

export const LOCAL_ONLY_CONFIRM_CODE = "local_only_confirm";
export const LOCAL_ONLY_DECLINED_CODE = "local_only_declined";

function recordOf(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" ? (value as Record<string, unknown>) : null;
}

/** True when the backend held an explicit action until the user allows one-time network use. */
export function needsNetworkConfirm(result: unknown): boolean {
  const record = recordOf(result);
  return record !== null && record.success === false && record.error_code === LOCAL_ONLY_CONFIRM_CODE;
}

/** The action name the backend gave for the prompt, else `fallback`. */
export function networkConfirmAction(result: unknown, fallback: string): string {
  const action = recordOf(result)?.network_action;
  return typeof action === "string" && action.trim() ? action.trim() : fallback;
}

/** The result a caller gets when the user cancels the one-time prompt: nothing started. */
export function declinedNetworkResult<T>(result: T): T {
  const record = recordOf(result);
  return {
    ...(record ?? {}),
    success: false,
    error: t("frame.network.declined"),
    error_code: LOCAL_ONLY_DECLINED_CODE,
    error_hint: "complete",
  } as T;
}

export function localOnlyConfirmPrompt(action: string, detail = ""): LocalOnlyConfirmPrompt {
  const question = t("frame.network.question", { action });
  const rest = t("frame.network.stays_on");
  return {
    title: t("frame.network.title"),
    message: [question, detail.trim(), rest].filter(Boolean).join(" "),
    confirmLabel: t("settings.network.local_only_confirm_prompt.confirm_button"),
    cancelLabel: t("common.button.cancel"),
  };
}
