// SPDX-License-Identifier: GPL-3.0-or-later
// The texts of the page. They come from locales/ (docs/localization.md), which
// Python reads too (core/i18n.py). The language is known before any other module
// runs (main.ts) and never changes in an open page, so a constant may call `t()`
// when its module loads.
//
// A text without a translation shows in English. No call throws in a release.
import en from "../../../locales/en.json" with { type: "json" };
import { chineseScript } from "../utils/systemFonts.ts";

type Name = keyof typeof en;
/** The name of a text with a number, without its ending. */
export type CountName = Name extends infer Each ? (Each extends `${infer Base}_other` ? Base : never) : never;
export type TextName = Exclude<Name, `${CountName}_one` | `${CountName}_other`>;
export type Texts = Readonly<Record<string, string>>;
export type Values = Readonly<Record<string, string | number>>;

const ENGLISH = "en";
const english: Texts = en;
const englishForms = new Intl.PluralRules(ENGLISH);

let code = ENGLISH;
let texts: Texts = {};
let forms = englishForms;
let locale: string | undefined;

/**
 * The locale for numbers and dates. English keeps the format of the computer, as
 * before languages existed. Another language takes the region of the computer when
 * that is one of its own: German on an Austrian computer has Austrian dates.
 */
export const formatLocaleFor = (language: string, computer: readonly string[]): string | undefined => {
  const base = (tag: string) => tag.toLowerCase().split("-")[0];
  if (base(language) === ENGLISH) return undefined;
  const same = (tag: string) => base(tag) === base(language) && chineseScript([tag]) === chineseScript([language]);
  return computer.find(same) ?? language;
};

/** Before any other module runs. */
export const useLanguage = (language: string, translated: Texts, computer: readonly string[] = globalThis.navigator?.languages ?? []): void => {
  code = language;
  texts = translated;
  forms = new Intl.PluralRules(language);
  locale = formatLocaleFor(language, computer);
};

/** The code of the language that the page shows. */
export const pageLanguage = (): string => code;
export const formatLocale = (): string | undefined => locale;

// --- the texts --------------------------------------------------------------

const reported = new Set<string>();
const unknown = (message: string): void => {
  // Plain Node, so a unit test: nothing may ask for a text that is not there.
  if (!import.meta.env) throw new Error(message);
  if (!import.meta.env.DEV || reported.has(message)) return;
  reported.add(message);
  console.error(message);
};

/** Puts the values in, in one pass: braces inside a value stay. */
export const fillText = (name: string, text: string, values: Values): string =>
  text.replace(/\{\{([a-z][a-z0-9_]*)\}\}/g, (written, key: string) => {
    const value = Object.hasOwn(values, key) ? values[key] : undefined;
    if (value !== undefined) return String(value);
    unknown(`The text "${name}" got no value for "${key}".`);
    return written;
  });

const read = (from: Texts, name: string): string => (Object.hasOwn(from, name) ? from[name] ?? "" : "");

/** The text without its values, for TText.vue. */
export const rawText = (name: TextName): string => {
  const text = read(texts, name) || read(english, name);
  if (!text) unknown(`locales/en.json has no text "${name}".`);
  return text || name;
};

export const t = (name: TextName, values: Values = {}): string => fillText(name, rawText(name), values);

/** The form of the text for `count`, which is also its {{count}}. */
export const tCount = (name: CountName, count: number, values: Values = {}): string => {
  const text = read(texts, `${name}_${forms.select(count)}`) || read(english, `${name}_${englishForms.select(count)}`);
  if (!text) {
    unknown(`locales/en.json has no text "${name}" with plural forms.`);
    return name;
  }
  return fillText(name, text, { count: formatNumber(count), ...values });
};

// --- numbers and dates ------------------------------------------------------

export const formatNumber = (value: number, options?: Intl.NumberFormatOptions): string => value.toLocaleString(locale, options);
export const formatDate = (date: Date, options: Intl.DateTimeFormatOptions, wanted = locale): string => date.toLocaleDateString(wanted, options);
