// SPDX-License-Identifier: GPL-3.0-or-later
import type { ListingObservations, SteamLanguageSupport, VndbContent, VndbRelease } from "../services/api";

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

// VNDB (enrich-vndb-metadata). Release facts name their release; a value
// for the game comes only from a release a linked store listing names.

const LENGTH_LABELS: Record<number, string> = {
  1: "very short",
  2: "short",
  3: "medium",
  4: "long",
  5: "very long",
};

const RELATION_LABELS: Record<string, string> = {
  seq: "sequel",
  preq: "prequel",
  set: "same setting",
  alt: "alternative version",
  char: "shares characters",
  side: "side story",
  par: "parent story",
  ser: "same series",
  fan: "fandisc",
  orig: "original game",
};

const CONTENT_LABELS: Record<VndbContent, string> = {
  safe: "safe",
  suggestive: "suggestive",
  explicit: "explicit",
  violent: "violent",
  unclassified: "not classified",
};

const CONTENT_ORDER: VndbContent[] = ["safe", "suggestive", "explicit", "violent", "unclassified"];

const RELEASE_TYPE_ORDER = ["complete", "partial", "trial"] as const;

const MAX_RELEASE_LANGUAGES = 6;

const formatMinutes = (minutes: number): string => {
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.round(minutes / 6) / 10;
  return `${Number.isInteger(hours) ? hours.toFixed(0) : hours.toFixed(1)} h`;
};

/** "en (machine, unofficial, patch, partial)": a language as one release states it. */
const releaseLanguage = (release: VndbRelease, lang: string, mtl: boolean | undefined): string => {
  const notes: string[] = [];
  if (mtl) notes.push("machine");
  if (release.official === false) notes.push("unofficial");
  if (release.patch) notes.push("patch");
  if (release.rtype === "partial") notes.push("partial");
  if (release.rtype === "trial") notes.push("trial");
  return notes.length ? `${lang} (${notes.join(", ")})` : lang;
};

/** Labels for VNDB work and release evidence, in a fixed order. */
function vndbLabels(observations: ListingObservations): string[] {
  const labels: string[] = [];
  const titles = (observations.titles ?? []).filter((title) => title.lang?.trim() && title.title?.trim());
  if (titles.length > 1) {
    const langs = titles.map((title) => {
      const lang = title.lang.trim();
      if (title.main) return `${lang} (original)`;
      return title.official === false ? `${lang} (unofficial)` : lang;
    });
    labels.push(`Titles: ${listWithMore(langs, MAX_LANGUAGES)}`);
  }
  const named = new Set(["win", "lin", "mac", "and", "ios", "web"]);
  const other = names(observations.platform_codes).filter((code) => !named.has(code));
  if (other.length) labels.push(`Also on: ${listWithMore(other, 4)}`);
  const length = observations.length;
  if (typeof length?.minutes === "number" && length.minutes > 0) {
    const votes = typeof length.votes === "number" ? ` (${length.votes.toLocaleString("en-US")} votes)` : "";
    labels.push(`Length: about ${formatMinutes(length.minutes)}${votes}`);
  } else if (length?.category && LENGTH_LABELS[length.category]) {
    labels.push(`Length: ${LENGTH_LABELS[length.category]}`);
  }
  const relations = observations.relations ?? [];
  if (relations.length) {
    const kinds = [...new Set(relations.map((item) => RELATION_LABELS[item.relation] ?? item.relation))];
    labels.push(`Related: ${relations.length} (${listWithMore(kinds, 3)})`);
  }
  if (observations.cover?.content) labels.push(`Cover: ${CONTENT_LABELS[observations.cover.content]}`);
  const shots = observations.screenshot_content ?? {};
  const shotParts = CONTENT_ORDER.filter((key) => (shots[key] ?? 0) > 0).map(
    (key) => `${shots[key]} ${CONTENT_LABELS[key]}`,
  );
  if (shotParts.length) labels.push(`Screenshots: ${shotParts.join(", ")}`);
  labels.push(...releaseLabels(observations));
  return labels;
}

function releaseLabels(observations: ListingObservations): string[] {
  const releases = (observations.releases ?? []).filter((release) => release.release_id?.trim());
  if (!releases.length) return [];
  const labels: string[] = [];
  const types = RELEASE_TYPE_ORDER.map((type) => [type, releases.filter((r) => r.rtype === type).length] as const)
    .filter(([, count]) => count > 0)
    .map(([type, count]) => `${count} ${type}`);
  const patches = releases.filter((release) => release.patch).length;
  if (patches) types.push(`${patches} patch${patches === 1 ? "" : "es"}`);
  labels.push(`Releases: ${releases.length}${types.length ? ` (${types.join(", ")})` : ""}`);
  const edition = observations.edition;
  if (edition?.release_ids?.length) {
    const ids = listWithMore(edition.release_ids, 3);
    labels.push(edition.engine ? `Linked release ${ids}: ${edition.engine}` : `Linked release ${ids}`);
  }
  const engines = observations.release_conflicts?.engine ?? [];
  if (engines.length > 1) {
    const values = engines.map((entry) => `${entry.value} (${listWithMore(entry.release_ids, 3)})`);
    labels.push(`Engines differ: ${listWithMore(values, 3)}`);
  } else if (!edition?.engine) {
    const known = [...new Set(releases.map((release) => release.engine?.trim() ?? "").filter(Boolean))];
    const only = known[0];
    if (known.length === 1 && only) {
      const ids = releases.filter((release) => release.engine?.trim() === only).map((r) => r.release_id);
      labels.push(`Engine: ${only} (${listWithMore(ids, 3)})`);
    }
  }
  // Credits stay with their release: a publisher of one edition is not the game's.
  const publishers = new Map<string, string[]>();
  for (const release of releases) {
    for (const name of names(release.publishers)) {
      publishers.set(name, [...(publishers.get(name) ?? []), release.release_id]);
    }
  }
  if (publishers.size) {
    const credits = [...publishers].map(([name, ids]) => `${name} (${listWithMore(ids, 2)})`);
    labels.push(`Release publishers: ${listWithMore(credits, 3)}`);
  }
  const byLanguage = new Map<string, Set<string>>();
  for (const release of releases) {
    for (const language of release.languages ?? []) {
      const lang = language.lang?.trim();
      if (!lang) continue;
      const label = releaseLanguage(release, lang, language.mtl);
      const ids = byLanguage.get(label) ?? new Set<string>();
      ids.add(release.release_id);
      byLanguage.set(label, ids);
    }
  }
  // Languages of full releases first, then those with notes (trial, patch, ...).
  const languages = [...byLanguage.keys()];
  languages.sort((a, b) => Number(a.includes("(")) - Number(b.includes("(")));
  const scoped = languages.map(label => `${label} [${listWithMore([...(byLanguage.get(label) ?? [])], 2)}]`);
  if (scoped.length) labels.push(`Release languages: ${listWithMore(scoped, MAX_RELEASE_LANGUAGES)}`);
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
  labels.push(...vndbLabels(observations));
  // The data's license travels with its values, in view (not only on hover).
  const attribution = observations.attribution?.trim();
  if (attribution && labels.length) labels.push(`Data: ${attribution}`);
  return labels;
}

/** "From the catalog, read 2026-12-02", or "" without a read time. */
export function observationSource(observations: ListingObservations | undefined): string {
  const day = isoDay(observations?.observed_at);
  if (!day) return "";
  const attribution = observations?.attribution?.trim();
  const from = attribution ? `From ${attribution}, via the wLib catalog` : "From the wLib catalog";
  const releases = isoDay(observations?.releases_observed_at);
  return `${from}, read ${day}${releases ? `; releases read ${releases}` : ""}`;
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
