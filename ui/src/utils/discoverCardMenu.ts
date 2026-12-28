// SPDX-License-Identifier: GPL-3.0-or-later
// The items of a Discover card's actions menu, in order. Thread items show
// only for a game with that thread. An LC Plus thread still gets them: anyone
// can open the link, and the site shows the Plus wall. The hide or unhide
// items (utils/discoverHidden.ts) come last.
import { t } from "../i18n/index.ts";
import { discoverHideItems, type HideAction, type HideableCard } from "./discoverHidden.ts";
import { f95ThreadUrl, lcThreadUrl } from "./threadLinks.ts";

export type DiscoverMenuAction = "preview" | "wishlist" | "library" | "open-f95" | "copy-f95" | "open-lc" | "copy-lc" | HideAction;

export interface DiscoverMenuItem {
  id: DiscoverMenuAction;
  label: string;
  separatorBefore?: boolean;
}

export interface DiscoverMenuCard extends HideableCard {
  f95_id: number | null;
  lc_id: number | null;
  library: unknown;
}

export function discoverCardMenuItems(card: DiscoverMenuCard): DiscoverMenuItem[] {
  const items: DiscoverMenuItem[] = [
    { id: "preview", label: t("discover.card.preview") },
    card.library ? { id: "library", label: t("discover.card.open_in_library") } : { id: "wishlist", label: t("discover.card.add_to_wishlist") },
  ];
  const links: DiscoverMenuItem[] = [];
  if (f95ThreadUrl(card.f95_id)) links.push({ id: "open-f95", label: t("common.game_page.open.f95") }, { id: "copy-f95", label: t("common.game_page.copy_link.f95") });
  if (lcThreadUrl(card.lc_id)) links.push({ id: "open-lc", label: t("common.game_page.open.lc") }, { id: "copy-lc", label: t("common.game_page.copy_link.lc") });
  if (links[0]) links[0].separatorBefore = true;
  const hide: DiscoverMenuItem[] = discoverHideItems(card);
  if (hide[0]) hide[0].separatorBefore = true;
  return [...items, ...links, ...hide];
}
