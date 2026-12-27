// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { accentPreference, normalizeAccentPreference, onAccentColor, setAccentPreference } from "./accentPreference.ts";
import { stylePreference } from "./stylePreference.ts";

test("normalizeAccentPreference keeps presets and valid hex colors", () => {
  for (const preset of ["pink", "magenta", "violet", "blue", "cyan", "rose", "orange"]) {
    assert.equal(normalizeAccentPreference(preset), preset);
  }
  assert.equal(normalizeAccentPreference("#1e3a8a"), "#1e3a8a");
  assert.equal(normalizeAccentPreference("#FFFF66"), "#ffff66");
});

test("normalizeAccentPreference counts anything else as no choice", () => {
  for (const bad of [null, undefined, "", "green", "#fff", "#12345g", "red; x", "#1e3a8a00"]) {
    assert.equal(normalizeAccentPreference(bad), null);
  }
});

test("onAccentColor picks the higher-contrast label", () => {
  assert.equal(onAccentColor("#ffff66"), "#0f0f14");
  assert.equal(onAccentColor("#1e3a8a"), "#ffffff");
  assert.equal(onAccentColor("#d152d1"), "#0f0f14");
  assert.equal(onAccentColor("#b93ab9"), "#ffffff");
});

test("without a choice the accent follows the style", () => {
  const saved = new Map<string, string>();
  const storage = { getItem: (key: string) => saved.get(key) ?? null, setItem: (key: string, value: string) => void saved.set(key, value), removeItem: (key: string) => void saved.delete(key) };
  const original = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: storage });
  try {
    stylePreference.value = "ink";
    assert.equal(accentPreference.value, "pink");
    stylePreference.value = "classic";
    assert.equal(accentPreference.value, "magenta");

    // A chosen accent stays in both styles.
    setAccentPreference("blue");
    stylePreference.value = "ink";
    assert.equal(accentPreference.value, "blue");
    assert.equal(saved.get("wlib-accent"), "blue");

    // Going back to the default of this style is no choice: Classic gets its own default again.
    setAccentPreference("pink");
    assert.equal(saved.has("wlib-accent"), false);
    stylePreference.value = "classic";
    assert.equal(accentPreference.value, "magenta");
  } finally {
    stylePreference.value = "ink";
    if (original) Object.defineProperty(globalThis, "localStorage", original);
    else Reflect.deleteProperty(globalThis, "localStorage");
  }
});
