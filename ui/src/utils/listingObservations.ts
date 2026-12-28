// SPDX-License-Identifier: GPL-3.0-or-later
import { formatFixed, formatNumber, t, tCountPlain } from "../i18n/index.ts";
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

const PLATFORM_LABELS: Record<string, string> = { // i18n-ignore: names of systems
  windows: "Windows",
  linux: "Linux",
  mac: "Mac",
  android: "Android",
  ios: "iOS",
  web: "Web",
};

const TRANSLATION_LABELS: Record<string, string> = {
  machine: t("updates.listing.machine_translation_as_stated"),
  fan: t("updates.listing.fan_translation_as_stated"),
  official: t("updates.listing.official_translation_as_stated"),
};

const MAX_ALIASES = 2;
const MAX_LANGUAGES = 6;

const CREDIT_LABELS: Record<string, string> = {
  scenario: t("updates.listing.scenario"),
  illust: t("updates.listing.illustration"),
  voice: t("updates.listing.voice"),
  music: t("updates.listing.music"),
  created: t("updates.listing.created"),
  others: t("updates.listing.other"),
};

const listWithMore = (values: string[], max: number): string => {
  const list = values.slice(0, max).join(t("common.list_separator"));
  return values.length > max ? `${list} +${values.length - max}` : list;
};

const languageSupport = (entries: readonly SteamLanguageSupport[] | undefined): string[] =>
  (entries ?? [])
    .filter((entry) => entry.language?.trim())
    .map((entry) => {
      const name = entry.language.trim();
      // A subtitle-only language is never shown as full audio.
      if (entry.audio) return t("updates.listing.full_audio", { language: name });
      if (entry.subtitles && !entry.interface) return t("updates.listing.subtitles_only", { language: name });
      return name;
    });

const formatBytes = (bytes: number): string => {
  const units = ["b", "kb", "mb", "gb", "tb"] as const;
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return t(`common.units.${units[unit]!}`, { number: unit === 0 ? formatFixed(value) : formatFixed(value, 1) });
};

/** Labels for DLsite and Steam store facts, in a fixed order. */
function storeLabels(observations: ListingObservations): string[] {
  const labels: string[] = [];
  const languages = names(observations.languages);
  const support = languageSupport(observations.language_support);
  if (support.length) labels.push(t("updates.listing.languages", { languages: listWithMore(support, MAX_LANGUAGES) }));
  else if (languages.length) labels.push(t("updates.listing.languages", { languages: listWithMore(languages, MAX_LANGUAGES) }));
  if (observations.coming_soon) {
    const planned = isoDay(observations.release_date) || observations.release_planned?.trim();
    labels.push(planned ? t("updates.listing.planned", { date: planned }) : observations.coming_soon_text?.trim() || t("updates.listing.coming_soon"));
  }
  if (observations.early_access) labels.push(t("updates.listing.early_access"));
  const original = isoDay(observations.original_release_date);
  if (original) labels.push(t("updates.listing.first_released", { date: original }));
  const publishers = names(observations.publishers);
  if (publishers.length) labels.push(t("updates.listing.publisher", { names: publishers.join(t("common.list_separator")) }));
  const series = names(observations.series);
  if (series.length) labels.push(t("updates.listing.store_series", { names: series.join(t("common.list_separator")) }));
  const percent = observations.review_percent;
  const count = observations.review_count;
  if (typeof percent === "number" && typeof count === "number" && count > 0) {
    const scale = tCountPlain("updates.listing.reviews", count, { percent, number: formatNumber(count, undefined, "en-US") });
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
  if (editions.length > 1) labels.push(t("updates.listing.editions", { names: listWithMore(editions, 4) }));
  if (observations.translation_role === "translation" && observations.translation_of?.trim()) {
    const language = observations.translation_language?.trim();
    const original = observations.translation_of.trim();
    labels.push(language ? t("updates.listing.translation_of_language", { original, language }) : t("updates.listing.translation_of", { original }));
  }
  const translations = names(observations.translations);
  if (translations.length) labels.push(t("updates.listing.translations", { names: listWithMore(translations, 3) }));
  const listingUpdated = isoDay(observations.listing_updated);
  if (listingUpdated) labels.push(t("updates.listing.listing_edited", { date: listingUpdated }));
  const fileDate = isoDay(observations.file_date);
  if (fileDate) labels.push(t("updates.listing.file_date", { date: fileDate }));
  const size = observations.file_size;
  if (typeof size === "number" && size > 0) {
    const type = observations.file_type?.trim();
    labels.push(type ? t("updates.listing.file_type", { type, size: formatBytes(size) }) : t("updates.listing.file", { size: formatBytes(size) }));
  }
  return labels;
}

// VNDB (enrich-vndb-metadata). Release facts name their release; a value
// for the game comes only from a release a linked store listing names.

const LENGTH_LABELS: Record<number, string> = {
  1: t("updates.listing.very_short"),
  2: t("updates.listing.length_of.short"),
  3: t("updates.listing.length_of.medium"),
  4: t("updates.listing.length_of.long"),
  5: t("updates.listing.very_long"),
};

const RELATION_LABELS: Record<string, string> = {
  seq: t("updates.listing.relation.sequel"),
  preq: t("updates.listing.relation.prequel"),
  set: t("updates.listing.same_setting"),
  alt: t("updates.listing.alternative_version"),
  char: t("updates.listing.shares_characters"),
  side: t("updates.listing.side_story"),
  par: t("updates.listing.parent_story"),
  ser: t("updates.listing.same_series"),
  fan: t("updates.listing.relation.fandisc"),
  orig: t("updates.listing.original_game"),
};

const CONTENT_LABELS: Record<VndbContent, string> = {
  safe: t("updates.listing.content.safe"),
  suggestive: t("updates.listing.content.suggestive"),
  explicit: t("updates.listing.content.explicit"),
  violent: t("updates.listing.content.violent"),
  unclassified: t("updates.listing.not_classified"),
};

const CONTENT_ORDER: VndbContent[] = ["safe", "suggestive", "explicit", "violent", "unclassified"];

const RELEASE_TYPE_ORDER = ["complete", "partial", "trial"] as const;
const RELEASE_TYPE_LABELS: Record<(typeof RELEASE_TYPE_ORDER)[number], string> = {
  complete: t("updates.listing.release_type.complete"),
  partial: t("updates.listing.release_type.partial"),
  trial: t("updates.listing.release_type.trial"),
};

const MAX_RELEASE_LANGUAGES = 6;

const formatMinutes = (minutes: number): string => {
  if (minutes < 60) return t("stats.time.minutes", { minutes });
  const hours = Math.round(minutes / 6) / 10;
  return t("stats.time.hours", { hours: formatFixed(hours, Number.isInteger(hours) ? 0 : 1) });
};

/** "en (machine, unofficial, patch, partial)": a language as one release states it. */
const releaseLanguage = (release: VndbRelease, lang: string, mtl: boolean | undefined): { label: string; noted: boolean } => {
  const notes: string[] = [];
  if (mtl) notes.push(t("updates.listing.note.machine"));
  if (release.official === false) notes.push(t("updates.listing.note.unofficial"));
  if (release.patch) notes.push(t("updates.listing.note.patch"));
  if (release.rtype === "partial") notes.push(t("updates.listing.note.partial"));
  if (release.rtype === "trial") notes.push(t("updates.listing.note.trial"));
  return { label: notes.length ? `${lang} (${notes.join(t("common.list_separator"))})` : lang, noted: !!notes.length };
};

/** Labels for VNDB work and release evidence, in a fixed order. */
function vndbLabels(observations: ListingObservations): string[] {
  const labels: string[] = [];
  const titles = (observations.titles ?? []).filter((title) => title.lang?.trim() && title.title?.trim());
  if (titles.length > 1) {
    const langs = titles.map((title) => {
      const lang = title.lang.trim();
      if (title.main) return t("updates.listing.original_title", { language: lang });
      return title.official === false ? t("updates.listing.unofficial_title", { language: lang }) : lang;
    });
    labels.push(t("updates.listing.titles", { languages: listWithMore(langs, MAX_LANGUAGES) }));
  }
  const named = new Set(["win", "lin", "mac", "and", "ios", "web"]);
  const other = names(observations.platform_codes).filter((code) => !named.has(code));
  if (other.length) labels.push(t("updates.listing.also_on", { systems: listWithMore(other, 4) }));
  const length = observations.length;
  if (typeof length?.minutes === "number" && length.minutes > 0) {
    const time = formatMinutes(length.minutes);
    labels.push(typeof length.votes === "number"
      ? tCountPlain("updates.listing.length_votes", length.votes, { time, number: formatNumber(length.votes, undefined, "en-US") })
      : t("updates.listing.length_about", { time }));
  } else if (length?.category && LENGTH_LABELS[length.category]) {
    labels.push(t("updates.listing.length", { length: LENGTH_LABELS[length.category] }));
  }
  const relations = observations.relations ?? [];
  if (relations.length) {
    const kinds = [...new Set(relations.map((item) => RELATION_LABELS[item.relation] ?? item.relation))];
    labels.push(t("updates.listing.related", { number: relations.length, kinds: listWithMore(kinds, 3) }));
  }
  if (observations.cover?.content) labels.push(t("updates.listing.cover", { content: CONTENT_LABELS[observations.cover.content] }));
  const shots = observations.screenshot_content ?? {};
  const shotParts = CONTENT_ORDER.filter((key) => (shots[key] ?? 0) > 0).map(
    (key) => `${shots[key]} ${CONTENT_LABELS[key]}`,
  );
  if (shotParts.length) labels.push(t("updates.listing.screenshots", { contents: shotParts.join(t("common.list_separator")) }));
  labels.push(...releaseLabels(observations));
  return labels;
}

function releaseLabels(observations: ListingObservations): string[] {
  const releases = (observations.releases ?? []).filter((release) => release.release_id?.trim());
  if (!releases.length) return [];
  const labels: string[] = [];
  const types = RELEASE_TYPE_ORDER.map((type) => [type, releases.filter((r) => r.rtype === type).length] as const)
    .filter(([, count]) => count > 0)
    .map(([type, count]) => `${count} ${RELEASE_TYPE_LABELS[type]}`);
  const patches = releases.filter((release) => release.patch).length;
  if (patches) types.push(tCountPlain("updates.listing.patches", patches));
  labels.push(types.length
    ? t("updates.listing.releases_types", { number: releases.length, types: types.join(t("common.list_separator")) })
    : t("updates.listing.releases", { number: releases.length }));
  const edition = observations.edition;
  if (edition?.release_ids?.length) {
    const ids = listWithMore(edition.release_ids, 3);
    labels.push(edition.engine ? t("updates.listing.linked_release_engine", { ids, engine: edition.engine }) : t("updates.listing.linked_release", { ids }));
  }
  const engines = observations.release_conflicts?.engine ?? [];
  if (engines.length > 1) {
    const values = engines.map((entry) => `${entry.value} (${listWithMore(entry.release_ids, 3)})`);
    labels.push(t("updates.listing.engines_differ", { engines: listWithMore(values, 3) }));
  } else if (!edition?.engine) {
    const known = [...new Set(releases.map((release) => release.engine?.trim() ?? "").filter(Boolean))];
    const only = known[0];
    if (known.length === 1 && only) {
      const ids = releases.filter((release) => release.engine?.trim() === only).map((r) => r.release_id);
      labels.push(t("updates.listing.engine", { engine: only, ids: listWithMore(ids, 3) }));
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
    labels.push(t("updates.listing.release_publishers", { names: listWithMore(credits, 3) }));
  }
  const byLanguage = new Map<string, Set<string>>();
  const noted = new Set<string>();
  for (const release of releases) {
    for (const language of release.languages ?? []) {
      const lang = language.lang?.trim();
      if (!lang) continue;
      const { label, noted: hasNotes } = releaseLanguage(release, lang, language.mtl);
      if (hasNotes) noted.add(label);
      const ids = byLanguage.get(label) ?? new Set<string>();
      ids.add(release.release_id);
      byLanguage.set(label, ids);
    }
  }
  // Languages of full releases first, then those with notes (trial, patch, ...).
  const languages = [...byLanguage.keys()];
  languages.sort((a, b) => Number(noted.has(a)) - Number(noted.has(b)));
  const scoped = languages.map(label => `${label} [${listWithMore([...(byLanguage.get(label) ?? [])], 2)}]`);
  if (scoped.length) labels.push(t("updates.listing.release_languages", { languages: listWithMore(scoped, MAX_RELEASE_LANGUAGES) }));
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
  if (platforms.length) labels.push(platforms.join(t("common.list_separator")));
  else if (observations.platform_text?.trim()) labels.push(observations.platform_text.trim());
  if (observations.version?.trim()) labels.push(t("updates.listing.version", { version: observations.version.trim() }));
  const released = isoDay(observations.release_date);
  if (released && !observations.coming_soon) labels.push(t("updates.listing.released", { date: released }));
  const versionDate = isoDay(observations.version_date);
  if (versionDate) labels.push(t("updates.listing.latest_update", { date: versionDate }));
  const threadUpdated = isoDay(observations.thread_updated);
  if (threadUpdated) labels.push(t("updates.listing.thread_updated", { date: threadUpdated }));
  if (observations.censored === "yes") labels.push(t("updates.listing.censored"));
  else if (observations.censored === "no") labels.push(t("updates.listing.uncensored"));
  const translation = TRANSLATION_LABELS[observations.translation ?? ""];
  if (translation) labels.push(translation);
  if (observations.translator?.trim()) labels.push(t("updates.listing.translator", { name: observations.translator.trim() }));
  if (observations.original_language?.trim()) labels.push(t("updates.listing.original_language", { language: observations.original_language.trim() }));
  const official = names(observations.official_languages);
  if (official.length) labels.push(t("updates.listing.official_languages", { languages: official.join(t("common.list_separator")) }));
  if (observations.upload_language?.trim()) labels.push(t("updates.listing.uploader_label", { language: observations.upload_language.trim() }));
  const titleLanguages = names(observations.title_languages);
  if (titleLanguages.length) labels.push(t("updates.listing.title_languages", { languages: titleLanguages.join(t("common.list_separator")) }));
  const aliases = names(observations.aliases);
  if (aliases.length) {
    const more = aliases.length > MAX_ALIASES ? ` +${aliases.length - MAX_ALIASES}` : "";
    labels.push(t("updates.listing.also_known_as", { names: `${aliases.slice(0, MAX_ALIASES).join("; ")}${more}` }));
  }
  labels.push(...storeLabels(observations));
  labels.push(...vndbLabels(observations));
  // The data's license travels with its values, in view (not only on hover).
  const attribution = observations.attribution?.trim();
  if (attribution && labels.length) labels.push(t("updates.listing.data", { source: attribution }));
  return labels;
}

/** "From the catalog, read 2026-12-02", or "" without a read time. */
export function observationSource(observations: ListingObservations | undefined): string {
  const day = isoDay(observations?.observed_at);
  if (!day) return "";
  const attribution = observations?.attribution?.trim();
  const releases = isoDay(observations?.releases_observed_at);
  if (attribution) {
    return releases
      ? t("updates.listing.source.attributed_releases", { source: attribution, day, releases })
      : t("updates.listing.source.attributed", { source: attribution, day });
  }
  return releases
    ? t("updates.listing.source.catalog_releases", { day, releases })
    : t("updates.listing.source.catalog", { day });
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
