// SPDX-License-Identifier: GPL-3.0-or-later
// Graphics rendering: the setting (Automatic or Software), the record of an
// automatic switch after a GPU failure, and the Diagnostics rows that show the
// rendering decision of this start (core/render_mode.py).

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
  { value: "auto", label: "Automatic" },
  { value: "software", label: "Software" },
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
  return date.toLocaleDateString(locale, { year: "numeric", month: "long", day: "numeric", ...(timeZone ? { timeZone } : {}) });
};

/** The note under the Graphics rendering row after an automatic switch. */
export const fallbackNote = (fallback: GraphicsFallback, locale?: string, timeZone?: string): string =>
  `wLib switched to software rendering after a GPU failure on ${formatFallbackDate(fallback.at, locale, timeZone)}. `
  + "Choose Automatic to try the GPU again.";

const reasonText = (rendering: Partial<DiagnosticsRendering>, locale?: string, timeZone?: string): string => {
  const reason = rendering.reason ?? "";
  const detail = rendering.detail ?? "";
  if (reason === "automatic") return "Automatic: Qt uses the GPU";
  if (reason === "setting") return "Graphics rendering setting is Software";
  if (reason === "fallback") {
    const when = rendering.fallback_at ? ` on ${formatFallbackDate(rendering.fallback_at, locale, timeZone)}` : "";
    return `Switched to software after a GPU failure${when}${detail ? `: ${detail}` : ""}`;
  }
  if (reason === "environment") return `Your environment asks for software rendering${detail ? ` (${detail})` : ""}`;
  if (reason.startsWith("launcher:")) return `The wLib launcher chose software rendering${detail ? ` (${detail})` : ""}`;
  return reason || "Not available";
};

/** The "Rendering" and "Rendering reason" rows of the Diagnostics page. */
export const renderingRows = (
  rendering: Partial<DiagnosticsRendering> | null | undefined,
  locale?: string,
  timeZone?: string,
): [string, string][] => {
  if (!rendering?.mode) return [["Rendering", "Not available"], ["Rendering reason", "Not available"]];
  const mode = rendering.mode === "software" ? "Software" : rendering.mode === "gpu" ? "GPU" : rendering.mode;
  return [["Rendering", mode], ["Rendering reason", reasonText(rendering, locale, timeZone)]];
};
