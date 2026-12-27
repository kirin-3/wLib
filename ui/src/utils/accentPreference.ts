// SPDX-License-Identifier: GPL-3.0-or-later
import { computed, ref, watch } from "vue";
import { stylePreference, type StylePreference } from "./stylePreference.ts";

export const ACCENT_PRESETS = ["pink", "magenta", "violet", "blue", "cyan", "rose", "orange"] as const;
export type AccentPreset = (typeof ACCENT_PRESETS)[number];
export type AccentPreference = AccentPreset | `#${string}`;

export const ACCENT_STORAGE_KEY = "wlib-accent";

/** The accent of each style while the user has chosen none. */
export const DEFAULT_ACCENTS: Record<StylePreference, AccentPreset> = { ink: "pink", classic: "magenta" };

// null = no choice, so the accent follows the style.
const chosenAccent = ref<AccentPreference | null>(null);
export const accentPreference = computed<AccentPreference>(
  () => chosenAccent.value ?? DEFAULT_ACCENTS[stylePreference.value],
);

const HEX_RE = /^#[0-9a-f]{6}$/i;
const DARK_LABEL = "#0f0f14";
const LIGHT_LABEL = "#ffffff";

// Unknown or malformed values count as no choice.
export const normalizeAccentPreference = (raw: string | null | undefined): AccentPreference | null => {
  const value = (raw ?? "").trim();
  if ((ACCENT_PRESETS as readonly string[]).includes(value)) return value as AccentPreset;
  return HEX_RE.test(value) ? (value.toLowerCase() as AccentPreference) : null;
};

const luminance = (hex: string): number => {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};

// Label color (dark or white) with the higher WCAG contrast against the accent fill.
export const onAccentColor = (hex: string): string => {
  const fill = luminance(hex);
  const contrastWhite = 1.05 / (fill + 0.05);
  const contrastDark = (fill + 0.05) / (luminance(DARK_LABEL) + 0.05);
  return contrastDark >= contrastWhite ? DARK_LABEL : LIGHT_LABEL;
};

const applyAccent = (): void => {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  const value = accentPreference.value;
  root.style.removeProperty("--brand");
  root.style.removeProperty("--on-brand");
  if (value === DEFAULT_ACCENTS[stylePreference.value]) {
    root.removeAttribute("data-accent");
  } else if (value.startsWith("#")) {
    root.setAttribute("data-accent", "custom");
    root.style.setProperty("--brand", value);
    root.style.setProperty("--on-brand", onAccentColor(value));
  } else {
    root.setAttribute("data-accent", value);
  }
};

// Applies without saving (live preview while a color picker is being dragged).
export const previewAccentPreference = (value: AccentPreference): void => {
  const accent = normalizeAccentPreference(value);
  // The default of this style is stored as no choice, so the other style shows its own default.
  chosenAccent.value = accent === DEFAULT_ACCENTS[stylePreference.value] ? null : accent;
  applyAccent();
};

export const setAccentPreference = (value: AccentPreference): void => {
  previewAccentPreference(value);
  try {
    if (chosenAccent.value) localStorage.setItem(ACCENT_STORAGE_KEY, chosenAccent.value);
    else localStorage.removeItem(ACCENT_STORAGE_KEY);
  } catch (error) {
    console.warn("Failed to write accent preference", error);
  }
};

// Reads the saved choice and applies it before the app mounts. Call it after loadStylePreference().
export const loadAccentPreference = (): void => {
  try {
    chosenAccent.value = normalizeAccentPreference(localStorage.getItem(ACCENT_STORAGE_KEY));
  } catch (error) {
    console.warn("Failed to read accent preference", error);
  }
  watch(stylePreference, applyAccent, { flush: "sync" });
  applyAccent();
};
