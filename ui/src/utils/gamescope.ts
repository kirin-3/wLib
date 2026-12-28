// SPDX-License-Identifier: GPL-3.0-or-later
// Field rules match core/gamescope.py; the backend checks again on save.
import { t } from "../i18n/index.ts";
import type { GamescopeFilter, GamescopeScaler, GamescopeWindowMode } from "../services/api";

export const MAX_RESOLUTION_SIDE = 16384;
export const MAX_FPS_LIMIT = 1000;

export const WINDOW_MODE_OPTIONS: ReadonlyArray<{ value: GamescopeWindowMode; label: string }> = [
  { value: "fullscreen", label: t("game.gamescope.fullscreen") },
  { value: "borderless", label: t("game.gamescope.borderless") },
  { value: "windowed", label: t("game.gamescope.window") },
];

export const SCALER_OPTIONS: ReadonlyArray<{ value: GamescopeScaler; label: string }> = [
  { value: "auto", label: t("game.gamescope.auto") },
  { value: "integer", label: t("game.gamescope.integer") },
  { value: "fit", label: t("game.gamescope.fit") },
  { value: "fill", label: t("game.gamescope.fill") },
  { value: "stretch", label: t("game.gamescope.stretch") },
];

export const FILTER_OPTIONS: ReadonlyArray<{ value: GamescopeFilter; label: string }> = [
  { value: "linear", label: t("game.gamescope.linear") },
  { value: "nearest", label: t("game.gamescope.nearest") },
  { value: "fsr", label: t("game.gamescope.fsr") },
  { value: "nis", label: t("game.gamescope.nis") },
  { value: "pixel", label: t("game.gamescope.pixel") },
];

const RESOLUTION_RE = /^\s*(\d+)\s*[xX×]\s*(\d+)\s*$/;

export function parseResolution(value: string): [number, number] | null {
  const match = RESOLUTION_RE.exec(value);
  if (!match) return null;
  const width = Number(match[1]);
  const height = Number(match[2]);
  if (width < 1 || height < 1 || width > MAX_RESOLUTION_SIDE || height > MAX_RESOLUTION_SIDE) return null;
  return [width, height];
}

/** "" for an empty value (Auto) or a valid `WxH`; otherwise why it is not valid. */
export function resolutionError(value: string): string {
  if (!value.trim()) return "";
  return parseResolution(value)
    ? ""
    : t("game.gamescope.enter_the_resolution_as_width", { max: MAX_RESOLUTION_SIDE });
}

export function normalizeResolution(value: string): string {
  const parsed = parseResolution(value);
  return parsed ? `${parsed[0]}x${parsed[1]}` : "";
}

export function fpsLimitError(value: string | number): string {
  const text = String(value ?? "").trim();
  if (!text) return "";
  if (!/^\d+$/.test(text) || Number(text) < 1 || Number(text) > MAX_FPS_LIMIT) {
    return t("game.gamescope.enter_the_fps_limit", { max: MAX_FPS_LIMIT });
  }
  return "";
}

/** Split like Python's `shlex.split(posix=True)`; throws on unclosed quoting. */
export function splitArgs(value: string): string[] {
  const parts: string[] = [];
  let current = "";
  let started = false;
  let quote: "'" | '"' | null = null;
  for (let index = 0; index < value.length; index += 1) {
    const char = value.charAt(index);
    if (quote === "'") {
      if (char === "'") quote = null;
      else current += char;
      continue;
    }
    if (quote === '"') {
      if (char === '"') {
        quote = null;
      } else if (char === "\\" && index + 1 < value.length && (value[index + 1] === '"' || value[index + 1] === "\\")) {
        index += 1;
        current += value.charAt(index);
      } else if (char === "\\" && index + 1 >= value.length) {
        throw new Error(t("game.gamescope.quoting_is_not_closed"));
      } else {
        current += char;
      }
      continue;
    }
    if (char === "'" || char === '"') {
      quote = char;
      started = true;
    } else if (char === "\\") {
      if (index + 1 >= value.length) throw new Error(t("game.gamescope.quoting_is_not_closed"));
      index += 1;
      current += value.charAt(index);
      started = true;
    } else if (/\s/.test(char)) {
      if (started) parts.push(current);
      current = "";
      started = false;
    } else {
      current += char;
      started = true;
    }
  }
  if (quote) throw new Error(t("game.gamescope.quoting_is_not_closed"));
  if (started) parts.push(current);
  return parts;
}

/** "" when the extra arguments can be saved; otherwise why not. */
export function argsError(value: string): string {
  let parts: string[];
  try {
    parts = splitArgs(value);
  } catch (error) {
    return error instanceof Error ? error.message : t("game.gamescope.quoting_is_not_closed");
  }
  return parts.includes("--") ? t("game.gamescope.dashes_not_allowed") : "";
}

export function windowModeLabel(value: string): string {
  return WINDOW_MODE_OPTIONS.find((option) => option.value === value)?.label ?? t("game.gamescope.fullscreen");
}

export function scalerLabel(value: string): string {
  return SCALER_OPTIONS.find((option) => option.value === value)?.label ?? t("game.gamescope.auto");
}

export function filterLabel(value: string): string {
  return FILTER_OPTIONS.find((option) => option.value === value)?.label ?? t("game.gamescope.linear");
}

/** The per-game select label for Default, which names what Default means now. */
export function defaultOverrideLabel(globalEnabled: boolean): string {
  return globalEnabled ? t("game.gamescope.default") : t("game.gamescope.default_off");
}

/** Whether a launch of this game uses gamescope (before host skip rules). */
export function gamescopeEnabledForGame(override: string | undefined | null, globalEnabled: boolean): boolean {
  const value = String(override ?? "default").trim().toLowerCase();
  if (value === "on") return true;
  if (value === "off") return false;
  return globalEnabled;
}
