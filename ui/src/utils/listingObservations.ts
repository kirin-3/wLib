// SPDX-License-Identifier: GPL-3.0-or-later
import type { ListingObservations } from "../services/api";

/**
 * Short labels for one listing's community evidence (enrich-community-provider-metadata).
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
  if (released) labels.push(`Released ${released}`);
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
