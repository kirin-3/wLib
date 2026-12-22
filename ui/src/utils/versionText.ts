// SPDX-License-Identifier: GPL-3.0-or-later
// Versions inside a sentence ("Made for 0.7, game is 0.8.2"): DESIGN.md shows each
// version in monospace, also when it stands in text (components/VersionText.vue).

export interface TextSegment {
  text: string;
  version: boolean;
}

const plain = (version: string): string => version.replace(/^v(?=\d)/i, "");

/** Splits `text` at each of `versions`. A part of a longer version or number never counts. */
export function versionSegments(text: string, versions: readonly (string | null | undefined)[]): TextSegment[] {
  const known = [...new Set(versions.map((version) => (version ?? "").trim()).filter(Boolean).flatMap((version) => [version, plain(version)]))]
    .sort((a, b) => b.length - a.length)
    .map((version) => version.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (!known.length) return text ? [{ text, version: false }] : [];
  const pattern = new RegExp(`((?<![\\w.])(?:${known.join("|")})(?![\\w]|\\.\\w))`, "g");
  // split() with one group gives text and matches in turn.
  return text.split(pattern).map((part, index) => ({ text: part, version: index % 2 === 1 })).filter((part) => part.text);
}
