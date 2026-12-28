// SPDX-License-Identifier: GPL-3.0-or-later
// Names of the parts of one game (seasons, episodes, chapters). The backend
// decides what a download or a file is (core/game_parts.py); the UI compares
// names only to sort the launch selector and to warn before a replacement.

const WORDS: Record<string, string> = {
  season: "season", seasons: "season", s: "season",
  episode: "episode", episodes: "episode", eps: "episode", ep: "episode", e: "episode",
  chapter: "chapter", chapters: "chapter", chap: "chapter", ch: "chapter",
  part: "part", parts: "part", pt: "part", p: "part",
};
const PART_NAME = /^(seasons?|episodes?|eps?|chapters?|chap|ch|parts?|pt|[spe])[\s._#:-]*(\d{1,3})$/i;

/** The word and number of a part name: "S3" and "Season 3" give the same; null for "Kollege Days". */
export const partRef = (name: string | null | undefined): { word: string; number: number } | null => {
  const match = PART_NAME.exec(name?.trim() ?? "");
  const word = WORDS[match?.[1]?.toLowerCase() ?? ""];
  return match && word ? { word, number: Number(match[2]) } : null;
};

const partKey = (name: string | null | undefined): string => {
  const ref = partRef(name);
  return ref ? `${ref.word} ${ref.number}` : `text ${(name ?? "").trim().toLowerCase()}`; // i18n-ignore: a key
};

export const samePart = (a: string | null | undefined, b: string | null | undefined): boolean =>
  !!a?.trim() && !!b?.trim() && partKey(a) === partKey(b);

/** Parts with a number first, by that number; then the other names. */
export const comparePartNames = (a: string, b: string): number => {
  const left = partRef(a);
  const right = partRef(b);
  if (left && right && left.number !== right.number) return left.number - right.number;
  if (!left !== !right) return left ? -1 : 1;
  return a.localeCompare(b, undefined, { sensitivity: "base", numeric: true });
};
