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
export type Values = Readonly<Record<string, string | number | null | undefined>>;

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

/** Puts the values in, in one pass: braces inside a value stay. As in a template, null shows nothing. */
export const fillText = (name: string, text: string, values: Values): string =>
  text.replace(/\{\{([a-z][a-z0-9_]*)\}\}/g, (written, key: string) => {
    const value = Object.hasOwn(values, key) ? values[key] ?? "" : undefined;
    if (value !== undefined) return String(value);
    unknown(`The text "${name}" got no value for "${key}".`); // i18n-ignore: for developers
    return written;
  });

const read = (from: Texts, name: string): string => (Object.hasOwn(from, name) ? from[name] ?? "" : "");

/** The text without its values, for TText.vue. */
export const rawText = (name: TextName): string => {
  const text = read(texts, name) || read(english, name);
  if (!text) unknown(`locales/en.json has no text "${name}".`); // i18n-ignore: for developers
  return text || name;
};

export const t = (name: TextName, values: Values = {}): string => fillText(name, rawText(name), values);

/** The form of the text for `count`, which is also its {{count}}. */
export const tCount = (name: CountName, count: number, values: Values = {}): string => {
  const text = read(texts, `${name}_${forms.select(count)}`) || read(english, `${name}_${englishForms.select(count)}`);
  if (!text) {
    unknown(`locales/en.json has no text "${name}" with plural forms.`); // i18n-ignore: for developers
    return name;
  }
  return fillText(name, text, { count: formatNumber(count), ...values });
};

/** `tCount()` for a number that the page shows without a mark between thousands in English ("1234 games"). */
export const tCountPlain = (name: CountName, count: number, values: Values = {}): string =>
  tCount(name, count, { count: formatFixed(count), ...values });

// --- numbers, dates and lists -----------------------------------------------
//
// In English each of these gives exactly what the plain call in its comment gives.

// Making a formatter costs more than using it, and a library draws thousands of numbers.
const numberFormats = new Map<string, Intl.NumberFormat>();
const numberFormat = (wanted: string | undefined, options: Intl.NumberFormatOptions | undefined): Intl.NumberFormat => {
  const key = `${wanted ?? ""}|${options ? JSON.stringify(options) : ""}`;
  let format = numberFormats.get(key);
  if (!format) numberFormats.set(key, format = new Intl.NumberFormat(wanted, options));
  return format;
};

/** `value.toLocaleString(english, options)`. `english` is the locale for English; without it that is the computer's. */
export const formatNumber = (value: number, options?: Intl.NumberFormatOptions, english?: string): string => numberFormat(locale ?? english, options).format(value);
/** `value.toFixed(digits)`; another language gets its own marks. Not for CSS and SVG. */
export const formatFixed = (value: number, digits = 0): string =>
  locale === undefined ? value.toFixed(digits) : numberFormat(locale, { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(value);

/** `date.toLocaleDateString(undefined, options)` */
export const formatDate = (date: Date, options?: Intl.DateTimeFormatOptions, wanted = locale): string => date.toLocaleDateString(wanted, options);
/** `date.toLocaleTimeString(undefined, options)` */
export const formatTime = (date: Date, options?: Intl.DateTimeFormatOptions): string => date.toLocaleTimeString(locale, options);
/** `date.toLocaleString(undefined, options)` */
export const formatDateTime = (date: Date, options?: Intl.DateTimeFormatOptions): string => date.toLocaleString(locale, options);

/** "A, B and C". `english` is "en" for a comma before the last "and", as the text had it before. */
export const formatList = (items: readonly string[], type: "conjunction" | "disjunction" = "conjunction", english = "en-GB"): string =>
  new Intl.ListFormat(locale ?? english, { type }).format(items);

// --- search in Settings -----------------------------------------------------

/**
 * The search words of a row: its keywords, and in another language also the English
 * ones and the English titles (the row's label, or the title of a group), so that
 * English words still find it. The titles of the chosen language are on the page.
 */
export const searchWords = (keywords: TextName | "", ...titles: TextName[]): string => {
  const own = keywords ? t(keywords) : "";
  if (code === ENGLISH) return own;
  return [own, ...[keywords, ...titles].map((name) => (name ? read(english, name) : ""))].filter(Boolean).join(" ");
};

/** The English text of a name, for what is recognized in every language. */
export const tEnglish = (name: TextName): string => read(english, name);

/** An English reason of the backend with a full stop after it. A translated one has its own marks, so it stays. */
export const addFullStop = (text: string): string => (code === ENGLISH ? `${text}.` : text);

/** `addFullStop()`, but not after a mark that already ends the sentence. */
export const endSentence = (text: string): string =>
  /[.!?…]$/.test(text) ? text : addFullStop(text);

/** A label inside an English sentence is in lower case. Other languages have rules of their own (German nouns), so there it stays. */
export const lowerInEnglish = (label: string): string => (code === ENGLISH ? label.toLowerCase() : label);

/** Lower case, without accents, and with the Turkish "ı" as "i", to compare what a user typed. */
export const foldForSearch = (text: string): string =>
  text.toLowerCase().normalize("NFD").replace(/\p{M}/gu, "").replaceAll("ı", "i").normalize("NFC");
