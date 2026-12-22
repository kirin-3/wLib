// SPDX-License-Identifier: GPL-3.0-or-later
import { gamePage } from "./storeLinks.ts";
import type { ChangelogSite, GameRecord } from "../services/api";

export type ChangelogGame = Pick<
  GameRecord,
  "f95_url" | "lc_url" | "lc_mode" | "links" | "primary_source" | "latest_site"
>;

export interface ChangelogTarget {
  site: ChangelogSite;
  siteName: string;
  url: string;
  pageLabel: string;
}

export function changelogSiteName(site: ChangelogSite): string {
  return site === "lc" ? "LewdCorner" : "F95Zone";
}

/**
 * Which thread offers a changelog for a game's available update.
 * Uses `gamePage(game, game.latest_site)` so the Changelog action and
 * "Open <page>" always agree on the source thread.
 */
export function changelogTarget(game: ChangelogGame): ChangelogTarget | null {
  const page = gamePage(game, game.latest_site);
  if (!page || (page.site !== "f95" && page.site !== "lc")) {
    return null;
  }
  const site: ChangelogSite = page.site;
  return {
    site,
    siteName: changelogSiteName(site),
    url: page.url,
    pageLabel: page.label,
  };
}

export function changelogNoteSentence(
  code: string,
  installed: string,
  latest: string,
): string | null {
  if (code === "latest_missing") {
    const target = latest.trim();
    return target
      ? `The changelog has no entry for ${target}.`
      : "The changelog has no entry for the latest version.";
  }
  if (code === "installed_missing") {
    const current = installed.trim();
    return current
      ? `The changelog does not name version ${current}. Showing the newest entry.`
      : "The changelog does not name the installed version. Showing the newest entry.";
  }
  if (code === "unsplit") {
    return "Could not tell which changes belong to the update. Showing the changelog as written.";
  }
  return null;
}

export function changelogNoteSentences(
  notes: readonly string[],
  installed: string,
  latest: string,
): string[] {
  const sentences: string[] = [];
  for (const code of notes) {
    const sentence = changelogNoteSentence(code, installed, latest);
    if (sentence && !sentences.includes(sentence)) {
      sentences.push(sentence);
    }
  }
  return sentences;
}

export const CHANGELOG_TRUNCATED_NOTE =
  "This changelog was longer than 200,000 characters, so the rest was left out.";

/** The changelog names both versions and lists nothing between them. */
export const CHANGELOG_NOTHING_NEWER = "The changelog lists nothing newer than your version.";

export function olderEntriesLabel(count: number): string {
  return `Show older entries (${count})`;
}

export function changelogFailureMessage(
  site: ChangelogSite,
  code?: string | null,
  error?: string | null,
): string {
  if (code === "login_required") {
    return "Sign in to F95Zone in your browser to view this changelog.";
  }
  if (code === "lc_login_required") {
    return "Sign in to LewdCorner in your browser to view this changelog.";
  }
  if (code === "extension_unavailable") {
    return "Open a browser with the wLib extension to view this changelog.";
  }
  if (code === "lc_extension_unavailable") {
    return "Open a browser with the wLib extension and turn on its LewdCorner switch to view this changelog.";
  }
  if (code === "local_only_declined") {
    return "Network access was declined while Local only is on.";
  }
  const fallback = (error || "").trim();
  if (fallback) return fallback;
  return `Could not load the changelog from ${changelogSiteName(site)}.`;
}
