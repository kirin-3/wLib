// SPDX-License-Identifier: GPL-3.0-or-later
import { isNewerVersion } from "./appVersion.ts";

/** Sections a notes file may have, in file order (see scripts/release_notes.py). */
export const RELEASE_NOTES_SECTIONS = ["New", "Performance", "Fixes", "Updating"] as const;
export type ReleaseNotesSectionName = (typeof RELEASE_NOTES_SECTIONS)[number];

export interface ReleaseNotesSection {
  name: ReleaseNotesSectionName;
  /** Markdown of the section body, without its `##` heading. */
  markdown: string;
}

export interface ParsedReleaseNotes {
  /** YYYY-MM-DD from the front matter, "" when there is none. */
  date: string;
  sections: ReleaseNotesSection[];
}

/** "installed": the running version. "newer": on GitHub, not installed yet. */
export type ReleaseEntryStatus = "installed" | "newer" | "older";

export interface ReleaseEntry {
  /** Version without a leading "v". */
  version: string;
  date: string;
  url: string;
  sections: ReleaseNotesSection[];
  status: ReleaseEntryStatus;
}

export interface BundledReleaseNotes {
  version: string;
  raw: string;
}

export interface RemoteReleaseNotes {
  version: string;
  date: string;
  url: string;
  notes: string;
}

const RELEASE_URL = "https://github.com/kirin-3/wLib/releases/tag/v";

export const plainVersion = (version: string): string => version.trim().replace(/^v/i, "");

/** "../../release-notes/1.1.0.md" -> "1.1.0". */
export const versionFromNotesPath = (path: string): string =>
  (path.split("/").pop() ?? "").replace(/\.md$/i, "");

const isSectionName = (value: string): value is ReleaseNotesSectionName =>
  (RELEASE_NOTES_SECTIONS as readonly string[]).includes(value);

/**
 * Split a notes file (or the notes part of a GitHub release) into its front
 * matter date and its `##` sections. Unknown sections are dropped; the release
 * workflow rejects them, so they only appear in hand-edited text.
 */
export const parseReleaseNotes = (raw: string): ParsedReleaseNotes => {
  let body = raw.replace(/\r\n/g, "\n");
  let date = "";
  const front = /^---\n([\s\S]*?)\n---\n?/.exec(body);
  if (front) {
    body = body.slice(front[0].length);
    const dateLine = /^date:\s*["']?(\d{4}-\d{2}-\d{2})["']?\s*$/m.exec(front[1] ?? "");
    date = dateLine?.[1] ?? "";
  }

  const sections: ReleaseNotesSection[] = [];
  let current: { name: ReleaseNotesSectionName | null; lines: string[] } | null = null;
  const flush = () => {
    if (current?.name) {
      const markdown = current.lines.join("\n").trim();
      if (markdown) sections.push({ name: current.name, markdown });
    }
  };
  for (const line of body.split("\n")) {
    const heading = /^## (.+?)\s*$/.exec(line);
    if (heading) {
      flush();
      const name = heading[1] ?? "";
      current = { name: isSectionName(name) ? name : null, lines: [] };
      continue;
    }
    current?.lines.push(line);
  }
  flush();
  return { date, sections };
};

/** Newest first; ties keep their order. */
export const compareVersionsDesc = (a: string, b: string): number =>
  isNewerVersion(a, b) ? -1 : isNewerVersion(b, a) ? 1 : 0;

/**
 * Bundled notes plus notes of newer GitHub releases, newest first. A GitHub
 * entry is used only for a version with no bundled file. `running` marks the
 * installed entry; entries above it are "newer".
 */
export const buildReleaseEntries = (
  bundled: readonly BundledReleaseNotes[],
  remote: readonly RemoteReleaseNotes[],
  running: string,
): ReleaseEntry[] => {
  const runningVersion = plainVersion(running);
  const status = (version: string): ReleaseEntryStatus => {
    if (!runningVersion) return "older";
    if (version === runningVersion) return "installed";
    return isNewerVersion(version, runningVersion) ? "newer" : "older";
  };

  const entries = new Map<string, ReleaseEntry>();
  for (const file of bundled) {
    const version = plainVersion(file.version);
    if (!version) continue;
    const parsed = parseReleaseNotes(file.raw);
    if (!parsed.sections.length) continue;
    entries.set(version, {
      version,
      date: parsed.date,
      url: `${RELEASE_URL}${version}`,
      sections: parsed.sections,
      status: status(version),
    });
  }
  for (const release of remote) {
    const version = plainVersion(release.version);
    if (!version || entries.has(version)) continue;
    const parsed = parseReleaseNotes(release.notes);
    if (!parsed.sections.length) continue;
    entries.set(version, {
      version,
      date: release.date,
      url: release.url || `${RELEASE_URL}${version}`,
      sections: parsed.sections,
      status: status(version),
    });
  }
  return [...entries.values()].sort((a, b) => compareVersionsDesc(a.version, b.version));
};
