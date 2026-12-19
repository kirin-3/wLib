// SPDX-License-Identifier: GPL-3.0-or-later
import type { ListingObservations, SteamLanguageSupport } from "../services/api";

/**
 * Short labels for one listing's community evidence (enrich-community-provider-metadata)
 * and store facts (enrich-store-provider-metadata).
 *
 * Every value comes from the local catalog and belongs to that listing only.
 * A missing value gives no label: absent means unknown, never "no". Dates keep
 * their meaning: a release date, an uploader's update label or an LC "Latest
 * Update" date is never shown as a new version.
 */

const PLATFORM_LABELS: Record<string, string> = {
  windows: "Windows",
  linux: "Linux",
  mac: "Mac",
  android: "Android",
  ios: "iOS",
  web: "Web",
};

const TRANSLATION_LABELS: Record<string, string> = {
  machine: "Machine translation (as stated)",
  fan: "Fan translation (as stated)",
  official: "Official translation (as stated)",
};

const MAX_ALIASES = 2;
const MAX_LANGUAGES = 6;

const CREDIT_LABELS: Record<string, string> = {
  scenario: "Scenario",
  illust: "Illustration",
  voice: "Voice",
  music: "Music",
  created: "Created by",
  others: "Other",
};

const listWithMore = (values: string[], max: number): string => {
  const more = values.length > max ? ` +${values.length - max}` : "";
  return `${values.slice(0, max).join(", ")}${more}`;
};

const languageSupport = (entries: readonly SteamLanguageSupport[] | undefined): string[] =>
  (entries ?? [])
    .filter((entry) => entry.language?.trim())
    .map((entry) => {
      const name = entry.language.trim();
      // A subtitle-only language is never shown as full audio.
      if (entry.audio) return `${name} (full audio)`;
      if (entry.subtitles && !entry.interface) return `${name} (subtitles only)`;
      return name;
    });

const formatBytes = (bytes: number): string => {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${unit === 0 ? value : value.toFixed(1)} ${units[unit]}`;
};

/** Labels for DLsite and Steam store facts, in a fixed order. */
function storeLabels(observations: ListingObservations): string[] {
  const labels: string[] = [];
  const languages = names(observations.languages);
  const support = languageSupport(observations.language_support);
  if (support.length) labels.push(`Languages: ${listWithMore(support, MAX_LANGUAGES)}`);
  else if (languages.length) labels.push(`Languages: ${listWithMore(languages, MAX_LANGUAGES)}`);
  if (observations.coming_soon) {
    const planned = isoDay(observations.release_date) || observations.release_planned?.trim();
    labels.push(planned ? `Planned ${planned}` : observations.coming_soon_text?.trim() || "Coming soon");
  }
  if (observations.early_access) labels.push("Early access");
  const original = isoDay(observations.original_release_date);
  if (original) labels.push(`First released ${original}`);
  const publishers = names(observations.publishers);
  if (publishers.length) labels.push(`Publisher: ${publishers.join(", ")}`);
  const series = names(observations.series);
  if (series.length) labels.push(`Store series: ${series.join(", ")}`);
  const percent = observations.review_percent;
  const count = observations.review_count;
  if (typeof percent === "number" && typeof count === "number" && count > 0) {
    const scale = `${percent}% of ${count.toLocaleString("en-US")} reviews`;
    const label = observations.review_label?.trim();
    labels.push(label ? `${label} (${scale})` : scale);
  }
  const credits = Object.entries(observations.creators ?? {})
    .map(([role, people]) => [CREDIT_LABELS[role] ?? role, names(people)] as const)
    .filter(([, people]) => people.length)
    .map(([role, people]) => `${role}: ${listWithMore(people, 3)}`);
  if (credits.length) labels.push(credits.join("; "));
  const editions = (observations.editions ?? [])
    .map((edition) => edition.label?.trim() || edition.product_id?.trim() || "")
    .filter(Boolean);
  if (editions.length > 1) labels.push(`Editions: ${listWithMore(editions, 4)}`);
  if (observations.translation_role === "translation" && observations.translation_of?.trim()) {
    const language = observations.translation_language?.trim();
    labels.push(`Translation of ${observations.translation_of.trim()}${language ? ` (${language})` : ""}`);
  }
  const translations = names(observations.translations);
  if (translations.length) labels.push(`Translations: ${listWithMore(translations, 3)}`);
  const listingUpdated = isoDay(observations.listing_updated);
  if (listingUpdated) labels.push(`Listing edited ${listingUpdated}`);
  const fileDate = isoDay(observations.file_date);
  if (fileDate) labels.push(`File date ${fileDate}`);
  const size = observations.file_size;
  if (typeof size === "number" && size > 0) {
    const type = observations.file_type?.trim();
    labels.push(`File: ${type ? `${type}, ` : ""}${formatBytes(size)}`);
  }
  return labels;
}

const isoDay = (value: string | undefined): string => {
  const match = /^(\d{4}-\d{2}-\d{2})/.exec(value ?? "");
  return match?.[1] ?? "";
};

const names = (values: readonly string[] | undefined): string[] =>
  (values ?? []).map((value) => value.trim()).filter(Boolean);

export function observationLabels(observations: ListingObservations | undefined): string[] {
  if (!observations) return [];
  const labels: string[] = [];
  const platforms = names(observations.platforms).map((name) => PLATFORM_LABELS[name] ?? "").filter(Boolean);
  if (platforms.length) labels.push(platforms.join(", "));
  else if (observations.platform_text?.trim()) labels.push(observations.platform_text.trim());
  if (observations.version?.trim()) labels.push(`Ver. ${observations.version.trim()}`);
  const released = isoDay(observations.release_date);
  if (released && !observations.coming_soon) labels.push(`Released ${released}`);
  const versionDate = isoDay(observations.version_date);
  if (versionDate) labels.push(`Latest update ${versionDate}`);
  const threadUpdated = isoDay(observations.thread_updated);
  if (threadUpdated) labels.push(`Thread updated ${threadUpdated}`);
  if (observations.censored === "yes") labels.push("Censored");
  else if (observations.censored === "no") labels.push("Uncensored");
  const translation = TRANSLATION_LABELS[observations.translation ?? ""];
  if (translation) labels.push(translation);
  if (observations.translator?.trim()) labels.push(`Translator: ${observations.translator.trim()}`);
  if (observations.original_language?.trim()) labels.push(`Original language: ${observations.original_language.trim()}`);
  const official = names(observations.official_languages);
  if (official.length) labels.push(`Official languages: ${official.join(", ")}`);
  if (observations.upload_language?.trim()) labels.push(`Uploader label: ${observations.upload_language.trim()}`);
  const titleLanguages = names(observations.title_languages);
  if (titleLanguages.length) labels.push(`Title languages: ${titleLanguages.join(", ")}`);
  const aliases = names(observations.aliases);
  if (aliases.length) {
    const more = aliases.length > MAX_ALIASES ? ` +${aliases.length - MAX_ALIASES}` : "";
    labels.push(`Also known as: ${aliases.slice(0, MAX_ALIASES).join("; ")}${more}`);
  }
  labels.push(...storeLabels(observations));
  return labels;
}

/** "From the catalog, read 2026-12-02", or "" without a read time. */
export function observationSource(observations: ListingObservations | undefined): string {
  const day = isoDay(observations?.observed_at);
  return day ? `From the wLib catalog, read ${day}` : "";
}

/**
 * The qualified preview to show, or "". The backend already checked every
 * hop and Local only; this only refuses anything that is not plain https.
 */
export function observationPreview(observations: ListingObservations | undefined): string {
  const url = observations?.preview_url?.trim() ?? "";
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" && !parsed.username && !parsed.password ? url : "";
  } catch {
    return "";
  }
}

/** Never hand the remote URL to an img element, which follows redirects.
 * A host must serve a readable image directly or the preview stays hidden. */
export async function loadListingPreview(url: string, signal: AbortSignal): Promise<Blob | null> {
  if (!observationPreview({ preview_url: url })) return null;
  try {
    const response = await fetch(url, {
      credentials: "omit",
      referrerPolicy: "no-referrer",
      redirect: "error",
      signal,
    });
    if (!response.ok || response.redirected) return null;
    const blob = await response.blob();
    return /^image\/(?:jpeg|png|webp|gif|avif)$/i.test(blob.type) ? blob : null;
  } catch {
    return null;
  }
}
