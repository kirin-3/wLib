// SPDX-License-Identifier: GPL-3.0-or-later
import type { StoreLink } from "../api";
import { normalizeLcThreadUrl } from "../../utils/lewdcorner.ts";
import { readStoreLinks } from "../../utils/storeLinks.ts";

type ParsedPages =
  | { success: true; links: StoreLink[]; f95Url: string; lcUrl: string }
  | { success: false; error: string; error_code: "unknown_site" | "thread_conflict" };

const storePage = (url: URL): StoreLink | undefined => {
  const host = url.hostname.replace(/^www\./, "").toLowerCase();
  const path = url.pathname;
  const page = (source: string, id?: string): StoreLink | undefined =>
    id ? { source, id, url: url.href } : undefined;
  if (host === "dlsite.com") return page("dlsite", /\/product_id\/((?:RJ|VJ|BJ)\d+)(?:\.html)?(?:\/|$)/i.exec(path)?.[1]?.toUpperCase());
  if (host === "vndb.org") return page("vndb", /^\/(v\d+)\/?$/i.exec(path)?.[1]?.toLowerCase());
  if (host === "store.steampowered.com") return page("steam", /^\/app\/(\d+)(?:\/|$)/.exec(path)?.[1]);
  if (host === "ryuugames.com") {
    const id = url.searchParams.get("p");
    if (id && /^[1-9]\d*$/.test(id)) return { source: "ryuugames", id, url: `https://www.ryuugames.com/?p=${id}` };
    return undefined;
  }
  if (host.endsWith(".itch.io")) return page("itch", `${host.slice(0, -8)}/${path.split("/")[1] || ""}`);
  if (["patreon.com", "subscribestar.com", "subscribestar.adult", "gumroad.com"].includes(host)) {
    return page(host.split(".")[0] || host, path.split("/").filter(Boolean).join("/"));
  }
  if (/(^|\.)(dmm\.co\.jp|dmm\.com|fanza\.com)$/.test(host) && /\/detail(?:\/|$)/.test(path)) {
    return page("fanza", url.searchParams.get("cid") || /\/cid=([a-z0-9_]+)/i.exec(path)?.[1]);
  }
  return undefined;
};

const f95Id = (url: string) =>
  /^(?:https?:\/\/)?(?:www\.)?f95zone\.to\/threads\/(?:[^/]*\.)?(\d+)(?:[/?#]|$)/i.exec(url)?.[1];

export function parseMockSiteLinks(raw: unknown, f95Url: string, lcUrl: string): ParsedPages {
  const links = readStoreLinks(raw);
  const conflict = (site: string): ParsedPages => ({
    success: false, error_code: "thread_conflict", error: `This game already has a different ${site} thread.`,
  });
  const unknown: ParsedPages = { success: false, error_code: "unknown_site", error: "wLib does not know this site or page." };
  for (const value of Array.isArray(raw) ? raw : []) {
    if (typeof value !== "string") continue;
    const text = value.trim();
    if (!text) continue;
    const lc = normalizeLcThreadUrl(text);
    const f95 = f95Id(text);
    if (lc) {
      if (lcUrl && normalizeLcThreadUrl(lcUrl) !== lc) return conflict("LewdCorner");
      lcUrl ||= lc;
    } else if (f95) {
      if (f95Url && f95Id(f95Url) !== f95) return conflict("F95Zone");
      f95Url ||= `https://f95zone.to/threads/${f95}/`;
    } else {
      let url: URL;
      try { url = new URL(text); } catch { return unknown; }
      if (!["https:", "http:"].includes(url.protocol) || url.username || url.password) return unknown;
      const link = storePage(url);
      if (!link) return unknown;
      if (!links.some(entry => entry.source === link.source && entry.id === link.id)) links.push(link);
    }
  }
  return { success: true, links, f95Url, lcUrl };
}
