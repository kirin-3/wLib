// SPDX-License-Identifier: GPL-3.0-or-later
import { foldForSearch } from "../i18n/index.ts";

export interface SettingsSearchSection {
  id: string;
  title: string;
  /** Other names of the section, such as the English one. */
  words?: string;
  rows: { id: string; label: string; keywords: string; context?: string }[];
}

export function settingsSearchTerms(query: string) {
  return foldForSearch(query.trim()).split(/\s+/).filter(Boolean);
}

/** Keep sections in page order. Return the strongest row first for scrolling,
 * preserving DOM order among equally good matches. */
export function matchSettings(sections: SettingsSearchSection[], query: string) {
  const terms = settingsSearchTerms(query);
  const phrase = terms.join(" ");
  const sectionIds: string[] = [];
  const matches: { id: string; score: number }[] = [];
  for (const section of sections) {
    const before = matches.length;
    const title = foldForSearch(section.title);
    const titles = `${title} ${foldForSearch(section.words ?? "")}`.trim();
    // A section name (including "download" for Downloads) beats an incidental
    // label such as "Download the game catalog". Short fragments still favor labels.
    const namedSection = title === phrase || title === phrase + "s";
    const wholeSection = terms.every(term => titles.includes(term));
    for (const row of section.rows) {
      if (wholeSection) {
        matches.push({ id: row.id, score: namedSection ? 4 : 1 });
        continue;
      }
      const label = foldForSearch(row.label);
      const keywords = foldForSearch(row.keywords);
      const direct = label + " " + keywords;
      const all = direct + " " + titles + " " + foldForSearch(row.context || "");
      if (!terms.every(term => all.includes(term))) continue;
      // A phrase in the keywords ("wine path") was put there for this row, so it counts like the label.
      const score = terms.every(term => label.includes(term)) || (terms.length > 1 && keywords.includes(phrase)) ? 3 :
        terms.every(term => direct.includes(term)) ? 2 : 0;
      matches.push({ id: row.id, score });
    }
    if (matches.length > before) sectionIds.push(section.id);
  }
  matches.sort((a, b) => b.score - a.score);
  return { sectionIds, rowIds: matches.map(row => row.id) };
}
