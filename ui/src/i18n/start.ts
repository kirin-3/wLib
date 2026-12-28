// SPDX-License-Identifier: GPL-3.0-or-later
// Finds the language of the page before the app loads. Python decides it and says
// it in the address: `lang` for a language other than English, and `langFile=1` when
// the texts come from a tried file, which only the backend can read (core/i18n.py).
import { useLanguage, type Texts } from "./index.ts";

export const BACKEND_WAIT_MS = 5000;
const CODE = /^[a-z]{2,3}(-[A-Z][a-z]{3})?(-[A-Z]{2})?$/;

export interface StartSources {
  /** wLib's own texts of a language; null when there are none. */
  own: (code: string) => Promise<Texts> | null;
  /** The texts of the tried file. */
  tried: () => Promise<Texts>;
  report: (error: unknown) => void;
  waitMs?: number;
}

export interface AddressLanguage { code: string; fromFile: boolean }
export const readAddress = (search: string): AddressLanguage => {
  const query = new URLSearchParams(search);
  const code = query.get("lang") ?? "";
  return { code: CODE.test(code) ? code : "en", fromFile: query.get("langFile") === "1" };
};

const inTime = <T>(work: Promise<T>, milliseconds: number): Promise<T> => new Promise((resolve, reject) => {
  const timer = setTimeout(() => reject(new Error("The backend did not send the texts of the translation file in time")), milliseconds);
  work.then(resolve, reject).finally(() => clearTimeout(timer));
});

/** Never fails: without its texts the page starts in English. Returns the language. */
export const startLanguage = async (search: string, { own, tried, report, waitMs = BACKEND_WAIT_MS }: StartSources): Promise<string> => {
  const { code, fromFile } = readAddress(search);
  if (fromFile) {
    try {
      useLanguage(code, await inTime(tried(), waitMs));
      return code;
    } catch (error) {
      report(error);
    }
  }
  if (code === "en") return code;
  try {
    const texts = own(code);
    if (!texts) throw new Error(`This page has no texts for the language "${code}"`);
    useLanguage(code, await texts);
    return code;
  } catch (error) {
    report(error);
    return "en";
  }
};
