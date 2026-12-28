// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from "../i18n/index.ts";

/** Option labels and private-window availability for Settings -> Open links in. */

export interface LinkBrowserItem {
  id: string;
  name: string;
  supports_private: boolean;
}

export interface LinkBrowserOption {
  value: string;
  label: string;
  name: string;
  missing: boolean;
}

export interface PrivateWindowState {
  available: boolean;
  reason: string;
}

export const systemDefaultBrowserLabel = (defaultName: string): string => {
  const cleaned = defaultName.trim();
  return cleaned ? t("settings.link_browser.system_default_named", { cleaned }) : t("settings.link_browser.system_default");
};

export const missingBrowserLabel = (savedId: string, savedName: string): string => {
  const label = savedName.trim() || savedId.trim();
  return t("settings.link_browser.not_installed", { label });
};

export const buildLinkBrowserOptions = (
  browsers: readonly LinkBrowserItem[],
  defaultName: string,
  savedId: string,
  savedName: string,
  loaded = true,
): LinkBrowserOption[] => {
  const options: LinkBrowserOption[] = [
    {
      value: "",
      label: systemDefaultBrowserLabel(defaultName),
      name: "",
      missing: false,
    },
  ];
  const trimmedId = savedId.trim();
  if (trimmedId && !browsers.some((item) => item.id === trimmedId)) {
    const fallbackName = savedName.trim() || trimmedId;
    // Before the list loads, the saved browser is unknown, not missing.
    options.push({
      value: trimmedId,
      label: loaded ? missingBrowserLabel(trimmedId, savedName) : fallbackName,
      name: fallbackName,
      missing: loaded,
    });
  }
  for (const item of browsers) {
    options.push({
      value: item.id,
      label: item.name,
      name: item.name,
      missing: false,
    });
  }
  return options;
};

export const privateWindowAvailability = (
  selectedId: string,
  browsers: readonly LinkBrowserItem[],
  defaultId: string,
  defaultName: string,
  savedName = "",
): PrivateWindowState => {
  const trimmedSelected = selectedId.trim();
  if (!trimmedSelected) {
    const trimmedDefault = defaultId.trim();
    const defaultBrowser = trimmedDefault
      ? browsers.find((item) => item.id === trimmedDefault)
      : undefined;
    if (!defaultBrowser) {
      return {
        available: false,
        reason: t("settings.link_browser.system_default_browser_could"),
      };
    }
    if (!defaultBrowser.supports_private) {
      const label = defaultBrowser.name || defaultName.trim() || t("settings.link_browser.this_browser");
      return {
        available: false,
        reason: t("settings.link_browser.has_no_private_window_option", { label }),
      };
    }
    return { available: true, reason: "" };
  }

  const chosen = browsers.find((item) => item.id === trimmedSelected);
  if (!chosen) {
    const label = savedName.trim() || trimmedSelected;
    return {
      available: false,
      reason: t("settings.link_browser.is_not_installed_choose_another", { label }),
    };
  }
  if (!chosen.supports_private) {
    return {
      available: false,
      reason: t("settings.link_browser.has_no_private_window_option", { label: chosen.name }),
    };
  }
  return { available: true, reason: "" };
};
