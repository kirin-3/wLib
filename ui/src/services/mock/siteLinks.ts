// SPDX-License-Identifier: GPL-3.0-or-later
import type { BookmarkCandidate, ManualLinkClassificationResponse, StoreLink } from "../api";
import { normalizeLcThreadUrl } from "../../utils/lewdcorner.ts";
import { readStoreLinks } from "../../utils/storeLinks.ts";
import { validateBookmarkUrl } from "../../utils/personalBookmarks.ts";

type ParsedPages =
  | { success: true; links: StoreLink[]; f95Url: string; lcUrl: string }
  | {
    success: false;
    error: string;
    error_code: "unknown_site" | "thread_conflict" | "malformed_known_site" | "invalid_site_url";
    bookmark_candidate?: BookmarkCandidate | undefined;
  };

const KNOWN_SITE_LABELS: Record<string, string> = {
  f95: "F95Zone",
  lc: "LewdCorner",
  dlsite: "DLsite",
  steam: "Steam",
  itch: "itch.io",
  fanza: "FANZA / DMM",
  vndb: "VNDB",
  ryuugames: "Ryuugames",
  animesharing: "Anime-Sharing",
  patreon: "Patreon",
  subscribestar: "SubscribeStar",
  gumroad: "Gumroad",
};

function knownSiteForHost(host: string): string | null {
  const normalized = host.trim().toLowerCase();
  if (!normalized) return null;
  if (normalized === "f95zone.to" || normalized === "www.f95zone.to") return "f95";
  if (normalized === "lewdcorner.com" || normalized === "www.lewdcorner.com") return "lc";
  if (normalized === "dlsite.com" || normalized === "www.dlsite.com") return "dlsite";
  if (normalized === "store.steampowered.com") return "steam";
  if (normalized === "itch.io" || normalized === "www.itch.io" || normalized.endsWith(".itch.io")) return "itch";
  if (/(^|\.)(dmm\.co\.jp|dmm\.com|fanza\.com)$/.test(normalized)) return "fanza";
  if (normalized === "vndb.org" || normalized === "www.vndb.org") return "vndb";
  if (normalized === "ryuugames.com" || normalized === "www.ryuugames.com") return "ryuugames";
  if (normalized === "anime-sharing.com" || normalized === "www.anime-sharing.com") return "animesharing";
  if (normalized === "patreon.com" || normalized === "www.patreon.com") return "patreon";
  if (
    normalized === "subscribestar.com" ||
    normalized === "www.subscribestar.com" ||
    normalized === "subscribestar.adult" ||
    normalized === "www.subscribestar.adult"
  ) {
    return "subscribestar";
  }
  if (normalized === "gumroad.com" || normalized === "www.gumroad.com" || normalized.endsWith(".gumroad.com")) {
    return "gumroad";
  }
  return null;
}

const storePage = (url: URL): StoreLink | undefined => {
  const host = url.hostname.toLowerCase();
  const bare = host.replace(/^www\./, "");
  const path = url.pathname || "/";
  const clean = `${url.protocol}//${url.host}${path}`;
  const page = (source: string, id?: string, href = clean): StoreLink | undefined =>
    id ? { source, id, url: href } : undefined;
  if (bare === "dlsite.com") {
    return page("dlsite", /\/product_id\/((?:RJ|VJ|BJ)\d+)(?:\.html)?(?:\/|$)/i.exec(path)?.[1]?.toUpperCase());
  }
  if (bare === "vndb.org") return page("vndb", /^\/(v\d+)\/?$/i.exec(path)?.[1]?.toLowerCase());
  if (host === "store.steampowered.com") return page("steam", /^\/app\/(\d+)(?:\/|$)/.exec(path)?.[1]);
  if (bare === "ryuugames.com") {
    const id = url.searchParams.get("p");
    if (id && /^[1-9]\d*$/.test(id)) return { source: "ryuugames", id, url: `https://www.ryuugames.com/?p=${id}` };
    return undefined;
  }
  if (bare === "anime-sharing.com") {
    const id = /^\/threads\/(?:[^/]*\.)?([1-9]\d*)(?:\/|$)/.exec(path)?.[1];
    return id ? { source: "animesharing", id, url: `https://www.anime-sharing.com/threads/${id}/` } : undefined;
  }
  if (host === "itch.io" || host === "www.itch.io") return undefined;
  if (host.endsWith(".itch.io")) {
    const creator = host.slice(0, -8);
    const slug = /^\/([^/]+)(?:\/|$)/.exec(path)?.[1];
    if (!slug || creator.includes(".")) return undefined;
    return page("itch", `${creator}/${slug.toLowerCase()}`);
  }
  if (host.endsWith(".gumroad.com") && host !== "www.gumroad.com") {
    return page("gumroad", host.slice(0, -12));
  }
  if (["patreon.com", "subscribestar.com", "subscribestar.adult", "gumroad.com"].includes(bare)) {
    const source = bare.split(".")[0] || bare;
    const post = /^\/(posts|l)\/([^/]+)\/?$/i.exec(path);
    const userId = url.searchParams.get("u") || "";
    if (post && (post[1]!.toLowerCase() === "posts") === (source !== "gumroad")) {
      return page(source, `${post[1]!.toLowerCase()}/${post[2]!.toLowerCase()}`);
    }
    if (source === "patreon" && /^\/user(?:\/posts)?\/?$/i.test(path)) {
      if (!/^[1-9]\d*$/.test(userId)) return undefined;
      return page("patreon", `u:${userId}`, `${clean}?u=${userId}`);
    }
    const creator = /^\/(?:c\/|cw\/|join\/)?([^/]+)(?:\/|$)/.exec(path)?.[1];
    if (!creator || ["posts", "user", "l"].includes(creator.toLowerCase())) return undefined;
    return page(source, creator.toLowerCase());
  }
  if (/(^|\.)(dmm\.co\.jp|dmm\.com|fanza\.com)$/.test(host) && /\/detail(?:\/|$)/i.test(path)) {
    const cidQuery = url.searchParams.get("cid");
    if (cidQuery && /^[a-z0-9_]+$/i.test(cidQuery)) {
      return page("fanza", cidQuery.toLowerCase(), `${clean}?cid=${cidQuery.toLowerCase()}`);
    }
    const cid = /\/cid=([a-z0-9_]+)(?:\/|$)/i.exec(path)?.[1] || /\/detail\/([a-z0-9_]+)(?:\/|$)/i.exec(path)?.[1];
    return page("fanza", cid?.toLowerCase());
  }
  return undefined;
};

const f95Id = (url: string) =>
  /^(?:https?:\/\/)?(?:www\.)?f95zone\.to\/threads\/(?:[^/]*\.)?(\d+)(?:[/?#]|$)/i.exec(url)?.[1];

export function classifyMockManualLink(
  raw: unknown,
  f95Url = "",
  lcUrl = "",
): ManualLinkClassificationResponse {
  if (typeof raw !== "string" || !raw.trim()) {
    return { success: false, kind: "invalid", error_code: "invalid_site_url", error: "Enter a web address." };
  }
  const text = raw.replace(/^ +| +$/g, "");
  const candidate = /^(www\.)?f95zone\.to\//i.test(text) ? `https://${text}` : text;
  const checked = validateBookmarkUrl(candidate);
  if (!checked.ok) {
    return { success: false, kind: "invalid", error_code: "invalid_site_url", error: checked.error };
  }
  const { url: normalizedUrl, host } = checked;
  const knownSite = knownSiteForHost(host);
  if (knownSite === "f95") {
    const id = f95Id(normalizedUrl);
    if (!id) {
      return {
        success: false,
        kind: "malformed_known_site",
        site: "f95",
        error_code: "malformed_known_site",
        error: "This is not a valid F95Zone thread URL.",
      };
    }
    const existingId = f95Id(f95Url);
    if (f95Url.trim() && existingId !== id) {
      return {
        success: false,
        kind: "thread_conflict",
        site: "f95",
        error_code: "thread_conflict",
        error: "This game already has a different F95Zone thread.",
      };
    }
    return { success: true, kind: "thread", site: "f95", id, url: `https://f95zone.to/threads/${id}/` };
  }
  if (knownSite === "lc") {
    const lc = normalizeLcThreadUrl(normalizedUrl);
    if (!lc) {
      return {
        success: false,
        kind: "malformed_known_site",
        site: "lc",
        error_code: "malformed_known_site",
        error: "This is not a valid LewdCorner thread URL.",
      };
    }
    if (lcUrl.trim() && normalizeLcThreadUrl(lcUrl) !== lc) {
      return {
        success: false,
        kind: "thread_conflict",
        site: "lc",
        error_code: "thread_conflict",
        error: "This game already has a different LewdCorner thread.",
      };
    }
    const id = /\/threads\/(\d+)\//.exec(lc)?.[1] || "";
    return { success: true, kind: "thread", site: "lc", id, url: lc };
  }
  if (knownSite) {
    const link = storePage(new URL(normalizedUrl));
    if (link) {
      return { success: true, kind: "store_link", site: link.source, id: link.id, url: link.url, link };
    }
    return {
      success: false,
      kind: "malformed_known_site",
      site: knownSite,
      error_code: "malformed_known_site",
      error: `This is not a supported ${KNOWN_SITE_LABELS[knownSite] || knownSite} page URL.`,
    };
  }
  return {
    success: true,
    kind: "unknown_host",
    url: normalizedUrl,
    host,
    error_code: "unknown_site",
    error: "wLib does not know this site. Save it as a personal bookmark instead.",
  };
}

export function parseMockSiteLinks(raw: unknown, f95Url: string, lcUrl: string): ParsedPages {
  const links = readStoreLinks(raw);
  for (const value of Array.isArray(raw) ? raw : []) {
    if (typeof value !== "string") continue;
    const text = value.trim();
    if (!text) continue;
    const classified = classifyMockManualLink(text, f95Url, lcUrl);
    if (classified.kind === "thread") {
      if (classified.site === "f95") f95Url ||= classified.url || "";
      if (classified.site === "lc") lcUrl ||= classified.url || "";
      continue;
    }
    if (classified.kind === "store_link" && classified.link) {
      const link = classified.link;
      if (!links.some((entry) => entry.source === link.source && entry.id === link.id)) links.push(link);
      continue;
    }
    if (classified.kind === "unknown_host") {
      return {
        success: false,
        error_code: "unknown_site",
        error: classified.error || "wLib does not know this site. Save it as a personal bookmark instead.",
        bookmark_candidate: { url: classified.url || text, host: classified.host || "" },
      };
    }
    return {
      success: false,
      error_code: (classified.error_code as "thread_conflict" | "malformed_known_site" | "invalid_site_url") || "invalid_site_url",
      error: classified.error || "Enter a valid http:// or https:// web address.",
    };
  }
  return { success: true, links, f95Url, lcUrl };
}
