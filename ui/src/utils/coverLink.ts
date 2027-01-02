// SPDX-License-Identifier: GPL-3.0-or-later
// What the user typed in the field for the cover link of a game.
// core/cover_links.py checks the links again, because it does not trust the page.

export type CoverText =
  | { kind: "empty" }
  | { kind: "link"; link: string }
  /** The full path of a file on this computer or in its network. */
  | { kind: "path"; path: string }
  /** Neither a web link nor a full path. */
  | { kind: "other" };

const OTHER: CoverText = { kind: "other" };

function webLink(text: string): CoverText {
  const link = text.replace(/^https?/i, (scheme) => scheme.toLowerCase());
  try {
    return new URL(link).hostname ? { kind: "link", link } : OTHER;
  } catch {
    return OTHER;
  }
}

function isFullPath(text: string, windows: boolean): boolean {
  if (windows) return /^[a-z]:[\\/]/i.test(text) || /^(?:\\\\|\/\/)[^\\/]/.test(text);
  return text.startsWith("/") || text.startsWith("~/");
}

/** A `file://` address as a path, or "" when it does not fit this system. */
function filePath(address: string, windows: boolean): string {
  const match = /^file:\/\/([^/\\]*)([/\\].*)$/i.exec(address);
  if (!match) return "";
  const host = match[1] ?? "";
  let path: string;
  try {
    path = decodeURIComponent(match[2] ?? "");
  } catch {
    return "";
  }
  const local = !host || host.toLowerCase() === "localhost";
  if (!windows) return local ? path : "";
  const text = path.replaceAll("/", "\\");
  // file:///Z:/covers/a.png is a drive, file://NAS/covers/a.png a network path.
  return local ? text.replace(/^\\(?=[a-z]:)/i, "") : `\\\\${host}${text}`;
}

export function readCoverText(value: string, windows: boolean): CoverText {
  const text = value.trim();
  if (!text) return { kind: "empty" };
  if (/^https?:\/\//i.test(text)) return webLink(text);
  const path = /^file:/i.test(text) ? filePath(text, windows) : text;
  return isFullPath(path, windows) ? { kind: "path", path } : OTHER;
}
