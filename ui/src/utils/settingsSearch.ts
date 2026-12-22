// SPDX-License-Identifier: GPL-3.0-or-later
export interface SettingsSearchSection {
  id: string;
  title: string;
  rows: { id: string; label: string; keywords: string; context?: string }[];
}

export function settingsSearchTerms(query: string) {
  return query.trim().toLowerCase().split(/\s+/).filter(Boolean);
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
    const title = section.title.toLowerCase();
    // A section name (including "download" for Downloads) beats an incidental
    // label such as "Download the game catalog". Short fragments still favor labels.
    const namedSection = title === phrase || title === phrase + "s";
    const wholeSection = terms.every(term => title.includes(term));
    for (const row of section.rows) {
      if (wholeSection) {
        matches.push({ id: row.id, score: namedSection ? 4 : 1 });
        continue;
      }
      const label = row.label.toLowerCase();
      const direct = label + " " + row.keywords.toLowerCase();
      const all = direct + " " + title + " " + (row.context || "").toLowerCase();
      if (!terms.every(term => all.includes(term))) continue;
      // A phrase in the keywords ("wine path") was put there for this row, so it counts like the label.
      const score = terms.every(term => label.includes(term)) || (terms.length > 1 && row.keywords.toLowerCase().includes(phrase)) ? 3 :
        terms.every(term => direct.includes(term)) ? 2 : 0;
      matches.push({ id: row.id, score });
    }
    if (matches.length > before) sectionIds.push(section.id);
  }
  matches.sort((a, b) => b.score - a.score);
  return { sectionIds, rowIds: matches.map(row => row.id) };
}
