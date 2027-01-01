// SPDX-License-Identifier: GPL-3.0-or-later
// Shows a language that the backend already uses, for the rows in Settings and the
// notice about the language. The rule is in languageChange.ts.
import { nextTick } from "vue";
import { pageLanguage } from "../i18n/index.ts";
import { readAddress } from "../i18n/start.ts";
import { api, type PageLanguage } from "../services/api.ts";
import { changePageLanguage } from "./languageChange.ts";
import { currentPageState, pageBlocker } from "./pageResume.ts";
import { closeToastsWithKey } from "./toast.ts";

/** The key and the name of the notice in languageNotice.ts. */
export const LANGUAGE_NOTICE = "language";
/** A language was saved outside of Settings: `{ language, waits }`, where `waits` means until the next start. */
export const LANGUAGE_SAVED_EVENT = "wlib-language-saved";
export interface SavedLanguage { language: string; waits: boolean }

// This page never changes its own language, so what it showed at its start still holds. The address can name the
// language of the next page.
const shown: PageLanguage = { language: pageLanguage(), from_file: readAddress(typeof location === "undefined" ? "" : location.search).fromFile };
/** Whether the texts of this page come from a tried file. */
export const textsFromFile = shown.from_file;

/** `newTexts`: the texts changed even when the language did not. `beforeLoad` runs right before the page loads again.
    True when the page stays as it is and the next one has the language. */
export const showLanguage = async (next: PageLanguage, newTexts: boolean, beforeLoad?: () => void): Promise<boolean> => {
  // Its question has its answer now.
  closeToastsWithKey(LANGUAGE_NOTICE);
  // A row must show that it is saved, or the page counts it as unsaved input.
  await nextTick();
  return await changePageLanguage(next, newTexts, {
    shown,
    blocker: pageBlocker,
    load: async () => {
      beforeLoad?.();
      const result = await api.loadPageAgain(currentPageState()).catch(() => null);
      return result?.success === true;
    },
    search: () => location.search,
    replaceSearch: (search) => history.replaceState(history.state, "", `${location.pathname}${search}${location.hash}`),
  }) === "later";
};
