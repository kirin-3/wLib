// SPDX-License-Identifier: GPL-3.0-or-later
// A page cannot change its language: constants already hold their texts. So it loads
// again, by the same rule as a page in the tray (utils/pageResume.ts): only when
// nothing would be lost. Else the new language waits in the address of the page, and
// the next page has it, after a restart or after the tray.
import type { PageLanguage } from "../services/api.ts";
import { REQUEST_OPEN, PAGE_STARTS } from "./pageResume.ts";

/** "same": the page shows this language already. "later": at the next start. */
export type LanguageChange = "same" | "loads" | "later";

export interface PageAccess {
  /** What the page shows now. */
  shown: PageLanguage;
  /** Why the page must stay as it is, or "". */
  blocker: () => string;
  /** Loads the page again; false when that is not possible. */
  load: () => Promise<boolean>;
  search: () => string;
  replaceSearch: (search: string) => void;
  wait?: (milliseconds: number) => Promise<unknown>;
}

export const searchWithLanguage = (search: string, { language, from_file }: PageLanguage): string => {
  const query = new URLSearchParams(search);
  query.delete("lang");
  query.delete("langFile");
  if (language !== "en") query.set("lang", language);
  if (from_file) query.set("langFile", "1");
  const text = query.toString();
  return text ? `?${text}` : "";
};

// These end by themselves within a moment: a status poll that has no answer yet.
const PASSING: readonly string[] = [REQUEST_OPEN, PAGE_STARTS];
const PASSING_WAIT_MS = 2000;
const STEP_MS = 50;

/** `newTexts`: the texts changed even when the language did not, as for a corrected file. */
export const changePageLanguage = async (next: PageLanguage, newTexts: boolean, page: PageAccess): Promise<LanguageChange> => {
  const wait = page.wait ?? ((milliseconds: number) => new Promise((resolve) => setTimeout(resolve, milliseconds)));
  const keepForNextPage = () => {
    const search = searchWithLanguage(page.search(), next);
    if (search !== page.search()) page.replaceSearch(search);
  };
  if (!newTexts && next.language === page.shown.language && next.from_file === page.shown.from_file) {
    keepForNextPage();
    return "same";
  }
  let blocker = page.blocker();
  for (let waited = 0; PASSING.includes(blocker) && waited < PASSING_WAIT_MS; waited += STEP_MS) {
    await wait(STEP_MS);
    blocker = page.blocker();
  }
  if (!blocker && await page.load()) return "loads";
  keepForNextPage();
  return "later";
};
