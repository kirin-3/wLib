// SPDX-License-Identifier: GPL-3.0-or-later
import { ref } from "vue";
import { t } from "../i18n/index.ts";

/** The look of the app: "ink" is shown as New, "classic" is the look before it. Light and dark work in both. */
export type StylePreference = "ink" | "classic";

export const STYLE_STORAGE_KEY = "wlib-style";
export const STYLE_ATTRIBUTE = "data-style";

export const stylePreference = ref<StylePreference>("ink");

export const STYLE_OPTIONS: readonly { value: StylePreference; label: string }[] = [
  { value: "ink", label: t("settings.appearance.new") },
  { value: "classic", label: t("settings.appearance.classic") },
];

// No saved choice, or one this version does not know = New.
export const normalizeStylePreference = (value: string | null | undefined): StylePreference =>
  value === "classic" ? "classic" : "ink";

// style.css holds the Classic values; styleInk.css replaces them while this attribute is "ink".
const applyStyle = (): void => {
  if (typeof document === "undefined") return;
  document.documentElement.setAttribute(STYLE_ATTRIBUTE, stylePreference.value);
};

export const setStylePreference = (value: StylePreference): void => {
  stylePreference.value = value;
  applyStyle();
  try {
    localStorage.setItem(STYLE_STORAGE_KEY, value);
  } catch (error) {
    console.warn("Failed to write style preference", error);
  }
};

/** Whether the user has picked a style on this device. */
export const styleWasChosen = (): boolean => {
  try {
    return localStorage.getItem(STYLE_STORAGE_KEY) !== null;
  } catch {
    return false;
  }
};

// Reads the saved choice and applies it before the app mounts.
export const loadStylePreference = (): void => {
  try {
    stylePreference.value = normalizeStylePreference(localStorage.getItem(STYLE_STORAGE_KEY));
  } catch (error) {
    console.warn("Failed to read style preference", error);
  }
  applyStyle();
};
