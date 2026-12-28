// SPDX-License-Identifier: GPL-3.0-or-later
// style.css names good fonts for Japanese, Chinese and Korean text (--font-system). Japanese fonts come first, but they
// draw some shared characters in another way than Chinese readers know, so a computer set to Chinese gets its own list.

export type ChineseScript = "simplified" | "traditional";

/** The script of a computer set to Chinese, or null when Japanese, Korean or none of the three comes first. */
export const chineseScript = (languages: readonly string[]): ChineseScript | null => {
  const first = languages.map((language) => language.toLowerCase().split("-")).find(([name]) => name === "zh" || name === "ja" || name === "ko");
  if (first?.[0] !== "zh") return null;
  if (first.includes("hans")) return "simplified";
  return ["hant", "tw", "hk", "mo"].some((part) => first.includes(part)) ? "traditional" : "simplified";
};

export const isWindows = (userAgent: string): boolean => userAgent.includes("Windows NT");

/** Runs before the app mounts. A page in Chinese has the script of its language, else the one of the computer. */
export const applySystemFonts = (language = "en"): void => {
  document.documentElement.toggleAttribute("data-windows", isWindows(navigator.userAgent));
  const script = chineseScript([language]) ?? chineseScript(navigator.languages ?? []);
  if (script) document.documentElement.dataset.chinese = script;
};
