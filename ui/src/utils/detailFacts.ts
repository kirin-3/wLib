// SPDX-License-Identifier: GPL-3.0-or-later
import { formatPlaytime } from "./libraryGames.ts";

/** The short facts at the top of a game's Overview. A fact without a value is left out. */

export type DetailFactId =
  | "rating" | "playtime" | "last-played" | "release-date" | "languages"
  | "translation" | "development" | "exe-modified" | "thread-updated";

export interface DetailFact {
  id: DetailFactId;
  label: string;
  value: string;
  /** Muted text after the value: the review count, where a status comes from. */
  note?: string;
  /** Shown here only in a wide dialog, where the facts have their own column. */
  wideOnly?: boolean;
}

export interface DetailFactValues {
  rating: { label: string; value: string; note: string };
  playtimeSeconds: number | null | undefined;
  lastPlayed: string;
  releaseDate: string;
  languages: string;
  translation: string;
  development: { value: string; note: string };
  exeModified: string;
  threadUpdated: string;
}

/** "2.5 hrs" as in the library; "" for a game that was never played, never "0.0 hrs". */
export const playtimeText = (seconds: number | null | undefined): string => {
  if (!seconds || seconds < 0) return "";
  return seconds < 180 ? "Under 0.1 hrs" : formatPlaytime(seconds);
};

export const detailFacts = (values: DetailFactValues): DetailFact[] => {
  const facts: DetailFact[] = [
    { id: "rating", label: values.rating.label, value: values.rating.value, note: values.rating.note },
    { id: "playtime", label: "Playtime", value: playtimeText(values.playtimeSeconds) },
    { id: "last-played", label: "Last played", value: values.lastPlayed },
    { id: "release-date", label: "Release date", value: values.releaseDate },
    { id: "languages", label: "Languages", value: values.languages },
    { id: "translation", label: "Translation", value: values.translation },
    { id: "development", label: "Development", value: values.development.value, note: values.development.note },
    { id: "exe-modified", label: "Exe modified", value: values.exeModified, wideOnly: true },
    { id: "thread-updated", label: "Thread updated", value: values.threadUpdated, wideOnly: true },
  ];
  return facts.filter((fact) => fact.value.trim());
};
