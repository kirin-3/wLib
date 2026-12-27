// SPDX-License-Identifier: GPL-3.0-or-later
// The folder pattern for installed games. Same rules as build_destination() in
// core/archive_install.py: a token that wLib does not know is left out of the path.

export const DEFAULT_FOLDER_PATTERN = "{creator}/{title}/{version}";
export const FOLDER_TOKENS = ["creator", "title", "version", "engine"] as const;

const withoutKnownTokens = (part: string): string =>
  FOLDER_TOKENS.reduce((text, token) => text.split(`{${token}}`).join(""), part);

/** The `{…}` parts that an install would leave out, each one once. */
export const unknownFolderTokens = (pattern: string): string[] =>
  [...new Set(pattern.split(/[/\\]+/).flatMap((part) => withoutKnownTokens(part).match(/\{[^{}]*\}/g) ?? []))];

const joinNames = (names: readonly string[]): string =>
  names.length === 1 ? names[0]! : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;

/** What is wrong with the pattern and which tokens it can have, or "". `inUse`: also what installs do with it. */
export const folderPatternError = (pattern: string, inUse = false): string => {
  const unknown = unknownFolderTokens(pattern);
  if (!unknown.length) return "";
  const valid = joinNames(FOLDER_TOKENS.map((token) => `{${token}}`));
  return `wLib does not know ${joinNames(unknown)}${inUse ? ", so new installs leave it out" : ""}. Use only ${valid}.`;
};

const SAMPLES = { creator: "Caribdis", title: "Eternum", version: "0.8", engine: "Ren'Py" };
const MAX_IMPORT_LEVELS = 6;
const MAX_TOKEN_USES = 2;

const importLevels = (pattern: string): string[] => pattern.split(/[/\\]+/).map((part) => part.trim()).filter(Boolean);

/**
 * Why Import folder cannot read folders with this pattern, or "". Same rules and messages as
 * parse_folder_pattern() in core/folder_pattern.py; tests/fixtures/import_patterns.json has the shared cases.
 */
export const importPatternError = (pattern: string): string => {
  const unknown = folderPatternError(pattern);
  if (unknown) return unknown;
  const levels = importLevels(pattern);
  const used = levels.flatMap((level) => level.match(/\{(?:creator|title|version|engine)\}/g) ?? []);
  if (!used.includes("{title}")) return "The pattern needs {title}.";
  for (const token of FOLDER_TOKENS) {
    if (used.filter((name) => name === `{${token}}`).length > MAX_TOKEN_USES) return `Use {${token}} at most twice.`;
  }
  if (levels.length > MAX_IMPORT_LEVELS) return `The pattern can have at most ${MAX_IMPORT_LEVELS} folder levels.`;
  for (const level of levels) {
    const pair = /(\{(?:creator|title|version|engine)\})(\{(?:creator|title|version|engine)\})/.exec(level);
    if (pair) return `Put text between ${pair[1]} and ${pair[2]}, so wLib can tell them apart.`;
  }
  return "";
};

/** The folders of a sample game that a readable pattern fits. */
export const importPatternExample = (pattern: string): string =>
  importLevels(pattern).map((level) => FOLDER_TOKENS.reduce((text, token) => text.split(`{${token}}`).join(SAMPLES[token]), level)).join("/");

/** Where a sample game would go. */
export const folderPatternExample = (pattern: string, folder: string): string => {
  const clean = (segment: string) => segment.replace(/[<>:"/\\|?*]/g, "_").replace(/[. ]+$/, "").trim();
  const segments = pattern.split(/[/\\]+/).map((part) => clean(
    FOLDER_TOKENS.reduce((text, token) => text.split(`{${token}}`).join(SAMPLES[token]), part).replace(/\{[^{}]*\}/g, ""),
  )).filter(Boolean);
  return `${(folder || "~/games").replace(/[/\\]+$/, "")}/${segments.length ? segments.join("/") : SAMPLES.title}`;
};
