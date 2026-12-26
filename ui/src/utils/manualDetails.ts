// SPDX-License-Identifier: GPL-3.0-or-later
// Portable user-authored game details, validation and attribution helpers.

export const TRANSLATION_STATUS_VALUES = [
  "original",
  "official",
  "fan",
  "machine",
  "partial",
  "untranslated",
] as const;

export type TranslationStatus = (typeof TRANSLATION_STATUS_VALUES)[number];

export const TRANSLATION_STATUS_LABELS: Readonly<Record<TranslationStatus, string>> = {
  original: "Original",
  official: "Official translation",
  fan: "Fan translation",
  machine: "Machine translation",
  partial: "Partial translation",
  untranslated: "Untranslated",
};

export const DEVELOPMENT_STATUS_VALUES = [
  "ongoing",
  "completed",
  "on_hold",
  "abandoned",
] as const;

export type DevelopmentStatus = (typeof DEVELOPMENT_STATUS_VALUES)[number];

export const DEVELOPMENT_STATUS_LABELS: Readonly<Record<DevelopmentStatus, string>> = {
  ongoing: "Ongoing",
  completed: "Completed",
  on_hold: "On hold",
  abandoned: "Abandoned",
};

const TRANSLATION_SET = new Set<string>(TRANSLATION_STATUS_VALUES);
const DEVELOPMENT_SET = new Set<string>(DEVELOPMENT_STATUS_VALUES);
const ISO_DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
const MAX_USER_SCREENSHOTS = 50;
const MAX_URL_CHARS = 2048;

export function parseTranslationStatus(value: unknown): TranslationStatus | "" {
  if (typeof value !== "string") return "";
  const normalized = value.trim().toLowerCase();
  return TRANSLATION_SET.has(normalized) ? (normalized as TranslationStatus) : "";
}

export function parseDevelopmentStatus(value: unknown): DevelopmentStatus | "" {
  if (typeof value !== "string") return "";
  const normalized = value.trim().toLowerCase();
  return DEVELOPMENT_SET.has(normalized) ? (normalized as DevelopmentStatus) : "";
}

export function publisherError(value: string): string {
  return [...value.trim()].length > 200 ? "Publisher must be at most 200 characters." : "";
}

/** Validate an optional YYYY-MM-DD release date; returns "" when valid or blank. */
export function releaseDateError(value: string): string {
  const text = value.trim();
  if (!text) return "";
  const match = ISO_DATE_RE.exec(text);
  if (!match) return "Enter a valid date as YYYY-MM-DD.";
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  if (year < 1 || month < 1 || month > 12 || day < 1 || day > 31) {
    return "Enter a real calendar date as YYYY-MM-DD.";
  }
  // Date.UTC maps years 0–99 into the twentieth century.
  const date = new Date(0);
  date.setUTCFullYear(year, month - 1, day);
  if (
    date.getUTCFullYear() !== year
    || date.getUTCMonth() !== month - 1
    || date.getUTCDate() !== day
  ) {
    return "Enter a real calendar date as YYYY-MM-DD.";
  }
  return "";
}

export function isValidWebScreenshotUrl(url: string): boolean {
  if (!/^https?:\/\/[^/]/i.test(url) || [...url].length > MAX_URL_CHARS || /[\s\\\x00-\x1f]/.test(url)) return false;
  try {
    const parsed = new URL(url);
    return (parsed.protocol === "http:" || parsed.protocol === "https:") && !!parsed.hostname;
  } catch {
    return false;
  }
}

export function parseUserScreenshotLines(text: string): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const rawLine of text.split(/\r?\n/)) {
    const url = rawLine.trim();
    if (!url || seen.has(url)) continue;
    seen.add(url);
    out.push(url);
  }
  return out;
}

/** Validate newline-separated screenshot web URLs; returns "" when all non-empty lines are valid. */
export function userScreenshotLinesError(text: string): string {
  const urls = parseUserScreenshotLines(text);
  if (urls.length > MAX_USER_SCREENSHOTS) return `Enter at most ${MAX_USER_SCREENSHOTS} screenshot links.`;
  for (const url of urls) {
    if (!isValidWebScreenshotUrl(url)) {
      return "Screenshot links must be http:// or https:// web URLs.";
    }
  }
  return "";
}

export interface DisplayedDevelopmentStatus {
  status: DevelopmentStatus;
  label: string;
  tone: "ongoing" | "finished" | "onhold" | "abandoned";
  /** "manual": user-authored development_status; "observed": source/thread flag. */
  origin: "manual" | "observed";
  attribution: string;
}

const TONE_BY_DEV_STATUS: Readonly<Record<DevelopmentStatus, DisplayedDevelopmentStatus["tone"]>> = {
  ongoing: "ongoing",
  completed: "finished",
  on_hold: "onhold",
  abandoned: "abandoned",
};

/**
 * Resolve the displayed development status without forging a thread flag.
 * User-authored `development_status` takes precedence over source observations
 * with explicit attribution.
 */
export function resolveDisplayedDevelopmentStatus(game: {
  development_status?: string | undefined;
  thread_completed?: boolean | number | undefined;
  thread_onhold?: number | null | undefined;
  thread_abandoned?: number | null | undefined;
}): DisplayedDevelopmentStatus | null {
  const manual = parseDevelopmentStatus(game.development_status);
  if (manual) {
    return {
      status: manual,
      label: DEVELOPMENT_STATUS_LABELS[manual],
      tone: TONE_BY_DEV_STATUS[manual],
      origin: "manual",
      attribution: "Your status",
    };
  }
  if (game.thread_abandoned === 1) {
    return {
      status: "abandoned",
      label: "Abandoned",
      tone: "abandoned",
      origin: "observed",
      attribution: "Observed from source",
    };
  }
  if (game.thread_onhold === 1) {
    return {
      status: "on_hold",
      label: "On hold",
      tone: "onhold",
      origin: "observed",
      attribution: "Observed from source",
    };
  }
  if (game.thread_completed) {
    return {
      status: "completed",
      label: "Completed",
      tone: "finished",
      origin: "observed",
      attribution: "Observed from source",
    };
  }
  return null;
}

export interface PersonalRatingSummary {
  average: string;
  ratedCount: number;
}

/** Average of the user's personal category ratings (0 = unrated), separate from site ratings. */
export function summarizePersonalRating(ratings: {
  rating_graphics?: number | undefined;
  rating_story?: number | undefined;
  rating_fappability?: number | undefined;
  rating_gameplay?: number | undefined;
}): PersonalRatingSummary | null {
  const values = [
    ratings.rating_graphics,
    ratings.rating_story,
    ratings.rating_fappability,
    ratings.rating_gameplay,
  ].filter((v): v is number => typeof v === "number" && Number.isFinite(v) && v > 0);
  if (!values.length) return null;
  const mean = values.reduce((sum, n) => sum + n, 0) / values.length;
  return {
    average: `${(Math.round(mean * 10) / 10).toFixed(1)}/5`,
    ratedCount: values.length,
  };
}
