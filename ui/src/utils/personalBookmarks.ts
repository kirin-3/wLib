// SPDX-License-Identifier: GPL-3.0-or-later
/** Pure personal bookmark validation, deduplication and formatting helpers. */

import { t } from "../i18n/index.ts";
import type { PersonalBookmark } from "../services/api";

export const MAX_PERSONAL_BOOKMARKS = 50;
export const MAX_BOOKMARK_URL_CHARS = 2048;
export const MAX_BOOKMARK_LABEL_CHARS = 200;

export type ValidatedBookmarkUrl =
  | { ok: true; url: string; host: string }
  | { ok: false; error: string };

export type ValidatedBookmarkLabel =
  | { ok: true; label: string }
  | { ok: false; error: string };

function hasControlChars(text: string): boolean {
  for (let i = 0; i < text.length; i += 1) {
    const code = text.charCodeAt(i);
    if (code < 32 || code === 127) return true;
  }
  return false;
}

function hasAuthorityCredentials(rawUrl: string): boolean {
  const schemeEnd = rawUrl.indexOf("://");
  if (schemeEnd < 0) return false;
  const rest = rawUrl.slice(schemeEnd + 3);
  const slash = rest.search(/[/?#]/);
  const authority = slash >= 0 ? rest.slice(0, slash) : rest;
  return authority.includes("@");
}

function rawHasExplicitPath(rawUrl: string): boolean {
  const schemeEnd = rawUrl.indexOf("://");
  if (schemeEnd < 0) return false;
  const rest = rawUrl.slice(schemeEnd + 3);
  const firstDelim = rest.search(/[/?#]/);
  return firstDelim >= 0 && rest[firstDelim] === "/";
}

/**
 * Validate an http(s) bookmark URL without making network requests.
 * Normalizes scheme and host casing and strips default ports while keeping
 * path, query and fragment intact.
 */
export function validateBookmarkUrl(raw: string): ValidatedBookmarkUrl {
  const text = raw.trim();
  if (!text) {
    return { ok: false, error: t("game.links.enter_a_web_address") };
  }
  if (text.length > MAX_BOOKMARK_URL_CHARS) {
    return {
      ok: false,
      error: t("game.links.web_addresses", { max_bookmark_url_chars: MAX_BOOKMARK_URL_CHARS }),
    };
  }
  if (text.includes("\\") || /\s/.test(text) || hasControlChars(raw)) {
    return { ok: false, error: t("game.links.enter_a_valid_http") };
  }
  if (!/^https?:/i.test(text)) {
    return { ok: false, error: t("game.links.only_http_and_https_web") };
  }
  // URL() repairs missing slashes and decodes escaped hostnames. Require an
  // explicit authority so a malformed link cannot change sites during validation.
  const authority = /^https?:\/\/([^/?#]+)/i.exec(text)?.[1];
  if (!authority || authority.includes("%")) {
    return { ok: false, error: t("game.links.enter_a_valid_http") };
  }
  let parsed: URL;
  try {
    parsed = new URL(text);
  } catch {
    return { ok: false, error: t("game.links.enter_a_valid_http") };
  }
  const scheme = parsed.protocol.toLowerCase();
  if (scheme !== "http:" && scheme !== "https:") {
    return { ok: false, error: t("game.links.only_http_and_https_web") };
  }
  if (parsed.username || parsed.password || hasAuthorityCredentials(text)) {
    return { ok: false, error: t("game.links.web_links_cannot_contain") };
  }
  const host = parsed.hostname.toLowerCase().replace(/\.$/, "");
  if (!host || host.startsWith(".") || host.includes("..")) {
    return { ok: false, error: t("game.links.enter_a_valid_http") };
  }
  const port = parsed.port;
  const defaultPort =
    (scheme === "http:" && port === "80") || (scheme === "https:" && port === "443");
  const netlocHost = host.includes(":") && !host.startsWith("[") ? `[${host}]` : host;
  const netloc = !port || defaultPort ? netlocHost : `${netlocHost}:${port}`;
  const path = parsed.pathname === "/" && !rawHasExplicitPath(text) ? "" : parsed.pathname;
  const normalized = `${scheme}//${netloc}${path}${parsed.search}${parsed.hash}`;
  return { ok: true, url: normalized, host: host.replace(/^\[|\]$/g, "") };
}

export function validateBookmarkLabel(raw: string): ValidatedBookmarkLabel {
  if (hasControlChars(raw)) {
    return { ok: false, error: t("game.links.bookmark_labels_cannot_contain_control") };
  }
  const label = raw.trim();
  if (label.length > MAX_BOOKMARK_LABEL_CHARS) {
    return {
      ok: false,
      error: t("game.links.bookmark_labels", { max_bookmark_label_chars: MAX_BOOKMARK_LABEL_CHARS }),
    };
  }
  return { ok: true, label };
}

/** Deduplication key using normalized scheme, host, port, path (`/` if empty), query and fragment. */
export function bookmarkDedupKey(rawUrl: string): string {
  const checked = validateBookmarkUrl(rawUrl);
  if (!checked.ok) return rawUrl.trim();
  const parsed = new URL(checked.url);
  const path = parsed.pathname || "/";
  return `${parsed.protocol}//${parsed.host}${path}${parsed.search}${parsed.hash}`;
}

export function validatePersonalBookmarksList(
  items: unknown,
): { ok: true; bookmarks: PersonalBookmark[] } | { ok: false; error: string } {
  if (!Array.isArray(items)) {
    return { ok: false, error: t("game.links.personal_bookmarks_must") };
  }
  const cleaned: PersonalBookmark[] = [];
  const seen = new Set<string>();
  for (const item of items) {
    if (!item || typeof item !== "object") {
      return { ok: false, error: t("game.links.each_personal_bookmark_must") };
    }
    const record = item as Record<string, unknown>;
    if (typeof record.url !== "string") {
      return { ok: false, error: t("game.links.enter_a_web_address") };
    }
    const urlRes = validateBookmarkUrl(record.url);
    if (!urlRes.ok) return urlRes;
    const rawLabel = record.label ?? "";
    if (typeof rawLabel !== "string") {
      return { ok: false, error: t("game.links.bookmark_labels_must_be_text") };
    }
    const labelRes = validateBookmarkLabel(rawLabel);
    if (!labelRes.ok) return labelRes;
    const key = bookmarkDedupKey(urlRes.url);
    if (seen.has(key)) continue;
    seen.add(key);
    cleaned.push({ label: labelRes.label, url: urlRes.url });
    if (cleaned.length > MAX_PERSONAL_BOOKMARKS) {
      return {
        ok: false,
        error: t("game.links.save_at_most_personal_bookmarks", { max_personal_bookmarks: MAX_PERSONAL_BOOKMARKS }),
      };
    }
  }
  return { ok: true, bookmarks: cleaned };
}

export function addPersonalBookmark(
  list: readonly PersonalBookmark[],
  draft: { label: string; url: string },
): { ok: true; bookmarks: PersonalBookmark[]; duplicate: boolean } | { ok: false; error: string } {
  const urlRes = validateBookmarkUrl(draft.url);
  if (!urlRes.ok) return urlRes;
  const labelRes = validateBookmarkLabel(draft.label);
  if (!labelRes.ok) return labelRes;
  const key = bookmarkDedupKey(urlRes.url);
  if (list.some((item) => bookmarkDedupKey(item.url) === key)) {
    return { ok: true, bookmarks: list.map((item) => ({ ...item })), duplicate: true };
  }
  if (list.length >= MAX_PERSONAL_BOOKMARKS) {
    return {
      ok: false,
      error: t("game.links.save_at_most_personal_bookmarks", { max_personal_bookmarks: MAX_PERSONAL_BOOKMARKS }),
    };
  }
  return {
    ok: true,
    bookmarks: [...list.map((item) => ({ ...item })), { label: labelRes.label, url: urlRes.url }],
    duplicate: false,
  };
}

export function updatePersonalBookmark(
  list: readonly PersonalBookmark[],
  index: number,
  draft: { label: string; url: string },
): { ok: true; bookmarks: PersonalBookmark[] } | { ok: false; error: string } {
  if (index < 0 || index >= list.length) {
    return { ok: false, error: t("game.links.bookmark_was_not_found") };
  }
  const urlRes = validateBookmarkUrl(draft.url);
  if (!urlRes.ok) return urlRes;
  const labelRes = validateBookmarkLabel(draft.label);
  if (!labelRes.ok) return labelRes;
  const key = bookmarkDedupKey(urlRes.url);
  if (list.some((item, pos) => pos !== index && bookmarkDedupKey(item.url) === key)) {
    return { ok: false, error: t("game.links.this_bookmark_address_is_already") };
  }
  const next = list.map((item, pos) =>
    pos === index ? { label: labelRes.label, url: urlRes.url } : { ...item },
  );
  return { ok: true, bookmarks: next };
}

export function removePersonalBookmark(
  list: readonly PersonalBookmark[],
  index: number,
): PersonalBookmark[] {
  return list.filter((_, pos) => pos !== index).map((item) => ({ ...item }));
}

export function bookmarkDisplayLabel(bookmark: PersonalBookmark): string {
  const label = bookmark.label.trim();
  if (label) return label;
  try {
    const parsed = new URL(bookmark.url);
    const host = parsed.hostname.replace(/^www\./, "");
    const tail = `${parsed.pathname === "/" ? "" : parsed.pathname}${parsed.hash}`;
    return tail ? `${host}${tail}` : host;
  } catch {
    return bookmark.url;
  }
}

export function bookmarkDisplayHost(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

/** Remove one matching URL line from a newline-separated textarea string. */
export function removeSiteLineMatching(text: string, targetUrl: string): string {
  const targetKey = bookmarkDedupKey(targetUrl);
  return text
    .split(/\r?\n/)
    .filter((line) => {
      const trimmed = line.trim();
      if (!trimmed) return false;
      if (trimmed === targetUrl) return false;
      const checked = validateBookmarkUrl(trimmed);
      return !checked.ok || bookmarkDedupKey(checked.url) !== targetKey;
    })
    .join("\n");
}
