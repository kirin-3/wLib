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

/** What is wrong with the pattern and which tokens it can have, or "". `inUse`: also what installs do with it. */
export const folderPatternError = (pattern: string, inUse = false): string => {
  const unknown = unknownFolderTokens(pattern);
  if (!unknown.length) return "";
  const names = unknown.length === 1 ? unknown[0] : `${unknown.slice(0, -1).join(", ")} and ${unknown[unknown.length - 1]}`;
  const valid = FOLDER_TOKENS.map((token) => `{${token}}`);
  return `wLib does not know ${names}${inUse ? ", so new installs leave it out" : ""}. Use only ${valid.slice(0, -1).join(", ")} and ${valid[valid.length - 1]}.`;
};

/** Where a sample game would go. */
export const folderPatternExample = (pattern: string, folder: string): string => {
  const samples = { creator: "Caribdis", title: "Eternum", version: "0.8", engine: "Ren'Py" };
  const clean = (segment: string) => segment.replace(/[<>:"/\\|?*]/g, "_").replace(/[. ]+$/, "").trim();
  const segments = pattern.split(/[/\\]+/).map((part) => clean(
    FOLDER_TOKENS.reduce((text, token) => text.split(`{${token}}`).join(samples[token]), part).replace(/\{[^{}]*\}/g, ""),
  )).filter(Boolean);
  return `${(folder || "~/games").replace(/[/\\]+$/, "")}/${segments.length ? segments.join("/") : samples.title}`;
};
