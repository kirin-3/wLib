// SPDX-License-Identifier: GPL-3.0-or-later
// Graphics rendering: the setting (Automatic or Software), the record of an
// automatic switch after a GPU failure, and the Diagnostics rows that show the
// rendering decision of this start (core/render_mode.py).
import { formatDate, t } from "../i18n/index.ts";

export type GraphicsRendering = "auto" | "software";

/** Set by wLib at start after a GPU failure; cleared by choosing Automatic. */
export interface GraphicsFallback {
  /** ISO time (UTC) of the switch. */
  at: string;
  /** "crash" (the window renderer stopped) or "qt-message" (Qt reported a GPU failure). */
  reason: string;
  /** The first Qt GPU failure message, or "". */
  message: string;
}

/** The rendering decision of this start, as the Diagnostics payload gives it. */
export interface DiagnosticsRendering {
  mode: "gpu" | "software" | string;
  reason: string;
  detail: string;
  fallback_at: string;
}

export const GRAPHICS_RENDERING_OPTIONS: ReadonlyArray<{ value: GraphicsRendering; label: string }> = [
  { value: "auto", label: t("settings.rendering.automatic") },
  { value: "software", label: t("settings.rendering.software") },
];

export const normalizeGraphicsRendering = (value: unknown): GraphicsRendering =>
  value === "software" ? "software" : "auto";

export const normalizeGraphicsFallback = (value: unknown): GraphicsFallback | null => {
  if (!value || typeof value !== "object") return null;
  const source = value as Record<string, unknown>;
  const at = typeof source.at === "string" ? source.at.trim() : "";
  if (!at) return null;
  return {
    at,
    reason: typeof source.reason === "string" && source.reason ? source.reason : "crash",
    message: typeof source.message === "string" ? source.message : "",
  };
};

/** The date of a switch, as "December 14, 2026" in the user's locale. */
export const formatFallbackDate = (at: string, locale?: string, timeZone?: string): string => {
  const date = new Date(at);
  if (Number.isNaN(date.getTime())) return at;
  return formatDate(date, { year: "numeric", month: "long", day: "numeric", ...(timeZone ? { timeZone } : {}) }, locale);
};

/** The note under the Graphics rendering row after an automatic switch. */
export const fallbackNote = (fallback: GraphicsFallback, locale?: string, timeZone?: string): string =>
  t("settings.rendering.fallback_note", { date: formatFallbackDate(fallback.at, locale, timeZone) });

const reasonText = (rendering: Partial<DiagnosticsRendering>, locale?: string, timeZone?: string): string => {
  const reason = rendering.reason ?? "";
  const detail = rendering.detail ?? "";
  if (reason === "automatic") return t("settings.rendering.automatic_qt_uses_the_gpu");
  if (reason === "setting") return t("settings.rendering.graphics_rendering_setting_is_software");
  if (reason === "fallback") {
    const date = rendering.fallback_at && formatFallbackDate(rendering.fallback_at, locale, timeZone);
    if (date) return detail ? t("settings.rendering.fallback_date_detail", { date, detail }) : t("settings.rendering.fallback_date", { date });
    return detail ? t("settings.rendering.fallback_detail", { detail }) : t("settings.rendering.fallback");
  }
  if (reason === "environment") return detail ? t("settings.rendering.environment_asks_detail", { detail }) : t("settings.rendering.environment_asks");
  if (reason.startsWith("launcher:")) return detail ? t("settings.rendering.launcher_chose_detail", { detail }) : t("settings.rendering.launcher_chose");
  return reason || t("settings.rendering.not_available");
};

/** The "Rendering" and "Rendering reason" rows of the Diagnostics page. */
export const renderingRows = (
  rendering: Partial<DiagnosticsRendering> | null | undefined,
  locale?: string,
  timeZone?: string,
): [string, string][] => {
  if (!rendering?.mode) return [[t("settings.rendering.rendering"), t("settings.rendering.not_available")], [t("settings.rendering.rendering_reason"), t("settings.rendering.not_available")]];
  const mode = rendering.mode === "software" ? t("settings.rendering.software") : rendering.mode === "gpu" ? "GPU" : rendering.mode;
  return [[t("settings.rendering.rendering"), mode], [t("settings.rendering.rendering_reason"), reasonText(rendering, locale, timeZone)]];
};
