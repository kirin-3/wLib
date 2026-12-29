// SPDX-License-Identifier: GPL-3.0-or-later
// Tells once that wLib took the language of the computer, and offers English. An
// update can change the language of somebody who never asked for it.
import { t } from "../i18n/index.ts";
import { api } from "../services/api.ts";
import { closeForController } from "./controllerNotice.ts";
import { LANGUAGE_NOTICE, LANGUAGE_SAVED_EVENT, showLanguage, type SavedLanguage } from "./showLanguage.ts";
import { errorReason, notify, notifyError } from "./toast.ts";

export interface LanguageNoticeInput {
  /** The language of the page. */
  shown: string;
  /** Its texts come from "Try a translation file". */
  fromFile: boolean;
  /** The saved choice, "" for "Same as computer". */
  chosen: string;
  /** The notice has shown on this device, or the user chose a language. */
  seen: boolean;
}

export const decideLanguageNotice = ({ shown, fromFile, chosen, seen }: LanguageNoticeInput): boolean =>
  shown !== "en" && !fromFile && !chosen && !seen;

const useEnglish = async (): Promise<void> => {
  try {
    const result = await api.saveSettings({ language: "en" });
    if (!result.success || !result.page_language) throw new Error(result.error || "");
    const waits = await showLanguage(result.page_language, false);
    window.dispatchEvent(new CustomEvent<SavedLanguage>(LANGUAGE_SAVED_EVENT, { detail: { language: "en", waits } }));
    if (waits) notify(t("frame.language_notice.next_start"));
  } catch (error) {
    notifyError(t("frame.language_notice.not_saved", { reason: errorReason(error) }));
  }
};

/** It stays until the user closes it or a language is chosen. */
export const showLanguageNotice = (): void => {
  closeForController(notify(
    t("frame.language_notice.you_can_change_it"),
    "info",
    t("frame.language_notice.wlib_uses_the_language"),
    { label: t("frame.language_notice.use_english"), run: () => void useEnglish() },
    { key: LANGUAGE_NOTICE, stays: true, again: { name: LANGUAGE_NOTICE } },
  ));
};
