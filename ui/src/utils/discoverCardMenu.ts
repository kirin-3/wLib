// SPDX-License-Identifier: GPL-3.0-or-later
// The items of a Discover card's actions menu, in order. Thread items show
// only for a game with that thread. An LC Plus thread still gets them: anyone
// can open the link, and the site shows the Plus wall.
import { f95ThreadUrl, lcThreadUrl } from "./threadLinks.ts";

export type DiscoverMenuAction = "preview" | "wishlist" | "library" | "open-f95" | "copy-f95" | "open-lc" | "copy-lc";

export interface DiscoverMenuItem {
  id: DiscoverMenuAction;
  label: string;
  separatorBefore?: boolean;
}

export interface DiscoverMenuCard {
  f95_id: number | null;
  lc_id: number | null;
  library: unknown;
}

export function discoverCardMenuItems(card: DiscoverMenuCard): DiscoverMenuItem[] {
  const items: DiscoverMenuItem[] = [
    { id: "preview", label: "Preview" },
    card.library ? { id: "library", label: "Open in library" } : { id: "wishlist", label: "Add to wishlist" },
  ];
  const links: DiscoverMenuItem[] = [];
  if (f95ThreadUrl(card.f95_id)) links.push({ id: "open-f95", label: "Open F95 thread" }, { id: "copy-f95", label: "Copy F95 thread link" });
  if (lcThreadUrl(card.lc_id)) links.push({ id: "open-lc", label: "Open LC thread" }, { id: "copy-lc", label: "Copy LC thread link" });
  if (links[0]) links[0].separatorBefore = true;
  return [...items, ...links];
}
