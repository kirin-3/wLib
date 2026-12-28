// SPDX-License-Identifier: GPL-3.0-or-later
import { computed, ref } from "vue";
import { t } from "../i18n/index.ts";

type Style = "xbox" | "playstation";
type Preference = Style | "auto";
const preferenceKey = "wlib-controller-buttons";
const seenKey = "wlib-controller-buttons-seen";
export const buttonPreference = ref<Preference>("auto");
const seen = ref<Style>("xbox");
export const buttonStyle = computed(() => buttonPreference.value === "auto" ? seen.value : buttonPreference.value);

export function styleForPad(id = ""): Style {
  return /vendor:\s*054c\b|^054c-|dualsense|dualshock|playstation/i.test(id) ? "playstation" : "xbox";
}

function preference(value: unknown): Preference {
  return value === "playstation" || value === "xbox" ? value : "auto";
}

export function loadControllerButtons(): void {
  try {
    buttonPreference.value = preference(localStorage.getItem(preferenceKey));
    seen.value = localStorage.getItem(seenKey) === "playstation" ? "playstation" : "xbox";
  } catch { /* Keep the in-memory defaults when storage is unavailable. */ }
}

function save(key: string, value: Preference): void {
  try { localStorage.setItem(key, value); } catch { /* Session only. */ }
}

export function setButtonPreference(value: unknown): void {
  buttonPreference.value = preference(value);
  save(preferenceKey, buttonPreference.value);
}

export function noteController(id?: string): void {
  const style = styleForPad(id);
  if (style === seen.value) return;
  seen.value = style;
  save(seenKey, style);
}

type Part = string | { symbol: "Cross" | "Circle" | "Square" | "Triangle" | "Options" };
const playstation = new Map<string, Part>([ // i18n-ignore: ids of the symbols that are drawn
  ["A", { symbol: "Cross" }], ["B", { symbol: "Circle" }],
  ["X", { symbol: "Square" }], ["Y", { symbol: "Triangle" }],
  ["LB", "L1"], ["RB", "R1"], ["LT", "L2"], ["RT", "R2"],
  ["Menu", { symbol: "Options" }],
]);

export function buttonParts(button: string, style: Style): Part[] {
  if (style === "xbox") return [button];
  return button.split(/(\s*\/\s*)/).map(name => name === "RS" ? t("frame.controller.right_stick") : playstation.get(name) ?? name);
}
