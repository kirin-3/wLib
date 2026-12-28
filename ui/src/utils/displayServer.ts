// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from "../i18n/index.ts";
import type { DisplayServer, GameDisplayServer } from "../services/api";

const DISPLAY_LABELS = { auto: t("settings.display_server.auto"), x11: "X11", wayland: "Wayland" } satisfies Record<DisplayServer, string>;

export const DISPLAY_SERVER_OPTIONS = (["auto", "x11", "wayland"] as const).map(value => ({
  value,
  label: DISPLAY_LABELS[value],
}));

export function normalizeDisplayServer(value: unknown): DisplayServer {
  return value === "x11" || value === "wayland" ? value : "auto";
}

export function normalizeGameDisplayServer(value: unknown): GameDisplayServer {
  return value === "auto" || value === "x11" || value === "wayland" ? value : "default";
}

export function gameDisplayServerOptions(globalMode: DisplayServer): ReadonlyArray<{ value: GameDisplayServer; label: string }> {
  return [{ value: "default", label: t("settings.display_server.default", { global_mode: DISPLAY_LABELS[globalMode] }) }, ...DISPLAY_SERVER_OPTIONS];
}

export function displayServerChip(gameMode: GameDisplayServer, globalMode: DisplayServer): string {
  const mode = gameMode === "default" ? globalMode : gameMode;
  return mode === "auto" ? "" : DISPLAY_LABELS[mode];
}
