// SPDX-License-Identifier: GPL-3.0-or-later
// Portable user-authored game details, validation and attribution helpers.
import { formatFixed, t } from "../i18n/index.ts";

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
  original: t("game.details.original"),
  official: t("game.details.official_translation"),
  fan: t("game.details.fan_translation"),
  machine: t("game.details.machine_translation"),
  partial: t("game.details.partial_translation"),
  untranslated: t("game.details.untranslated"),
};

export const DEVELOPMENT_STATUS_VALUES = [
  "ongoing",
  "completed",
  "on_hold",
  "abandoned",
] as const;

export type DevelopmentStatus = (typeof DEVELOPMENT_STATUS_VALUES)[number];

export const DEVELOPMENT_STATUS_LABELS: Readonly<Record<DevelopmentStatus, string>> = {
  ongoing: t("game.details.ongoing"),
  completed: t("game.details.completed"),
  on_hold: t("game.details.on_hold"),
  abandoned: t("game.details.abandoned"),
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
  return [...value.trim()].length > 200 ? t("game.details.publisher_must_be_at_most") : "";
}

/** Validate an optional YYYY-MM-DD release date; returns "" when valid or blank. */
export function releaseDateError(value: string): string {
  const text = value.trim();
  if (!text) return "";
  const match = ISO_DATE_RE.exec(text);
  if (!match) return t("game.details.enter_a_valid_date");
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  if (year < 1 || month < 1 || month > 12 || day < 1 || day > 31) {
    return t("game.details.enter_a_real_calendar_date");
  }
  // Date.UTC maps years 0–99 into the twentieth century.
  const date = new Date(0);
  date.setUTCFullYear(year, month - 1, day);
  if (
    date.getUTCFullYear() !== year
    || date.getUTCMonth() !== month - 1
    || date.getUTCDate() !== day
  ) {
    return t("game.details.enter_a_real_calendar_date");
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
  if (urls.length > MAX_USER_SCREENSHOTS) return t("game.details.enter_at_most_screenshot_links", { max: MAX_USER_SCREENSHOTS });
  for (const url of urls) {
    if (!isValidWebScreenshotUrl(url)) {
      return t("game.details.screenshot_links_must_be_http");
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
      attribution: t("game.details.your_status"),
    };
  }
  if (game.thread_abandoned === 1) {
    return {
      status: "abandoned",
      label: t("game.details.abandoned"),
      tone: "abandoned",
      origin: "observed",
      attribution: t("game.details.observed_from_source"),
    };
  }
  if (game.thread_onhold === 1) {
    return {
      status: "on_hold",
      label: t("game.details.on_hold"),
      tone: "onhold",
      origin: "observed",
      attribution: t("game.details.observed_from_source"),
    };
  }
  if (game.thread_completed) {
    return {
      status: "completed",
      label: t("game.details.completed"),
      tone: "finished",
      origin: "observed",
      attribution: t("game.details.observed_from_source"),
    };
  }
  return null;
}

export interface PersonalRatingSummary {
  average: string;
  ratedCount: number;
}

export interface PersonalRatings {
  rating_graphics?: number | undefined;
  rating_story?: number | undefined;
  rating_fappability?: number | undefined;
  rating_gameplay?: number | undefined;
}

const ratedCategories = (ratings: PersonalRatings): number[] =>
  [
    ratings.rating_graphics,
    ratings.rating_story,
    ratings.rating_fappability,
    ratings.rating_gameplay,
  ].filter((v): v is number => typeof v === "number" && Number.isFinite(v) && v > 0);

/** Mean of the categories the user rated (0 = unrated), or null when none is rated. */
export function personalRatingMean(ratings: PersonalRatings): number | null {
  const values = ratedCategories(ratings);
  return values.length ? values.reduce((sum, n) => sum + n, 0) / values.length : null;
}

/** Average of the user's personal category ratings, separate from site ratings. */
export function summarizePersonalRating(ratings: PersonalRatings): PersonalRatingSummary | null {
  const mean = personalRatingMean(ratings);
  if (mean === null) return null;
  return {
    average: `${formatFixed(Math.round(mean * 10) / 10, 1)}/5`,
    ratedCount: ratedCategories(ratings).length,
  };
}
