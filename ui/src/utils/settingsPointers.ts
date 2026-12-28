// SPDX-License-Identifier: GPL-3.0-or-later
// Settings that live on other pages. Settings search shows them as links, so a
// search such as "check interval" or "dropbox" does not end in nothing. They show
// only in search results. Each one names a control that exists on that page.
import { foldForSearch, searchWords, t } from "../i18n/index.ts";
import { settingsSearchTerms } from "./settingsSearch.ts";
import { SITE_SETTINGS_ROUTE } from "./extensionSiteSettings.ts";

/** `/updates#settings` opens the Update settings dialog. */
export const UPDATE_SETTINGS_HASH = "#settings";

export interface SettingsPointer {
  id: string;
  title: string;
  /** One line: what you can set there. */
  line: string;
  /** The words that find it. A search word matches the start of a keyword. */
  keywords: string;
  route: string;
  /** "Open …" with the name of the page. */
  open: string;
}

const POINTERS = [
  { id: "update-checks", name: "update_checks", route: `/updates${UPDATE_SETTINGS_HASH}`, open: "update_settings" },
  { id: "update-notifications", name: "update_notifications", route: `/updates${UPDATE_SETTINGS_HASH}`, open: "update_settings" },
  { id: "sync", name: "sync", route: "/sync", open: "sync" },
  { id: "export", name: "export", route: "/import-export#export", open: "import_export" },
  { id: "import", name: "import", route: "/import-export#import", open: "import_export" },
  { id: "import-app", name: "import_app", route: "/import-export#external", open: "import_export" },
  { id: "extension", name: "extension", route: "/extension", open: "extension" },
  { id: "extension-sites", name: "extension_sites", route: SITE_SETTINGS_ROUTE, open: "extension" },
  { id: "storage", name: "storage", route: "/storage", open: "storage" },
  { id: "tag-colors", name: "tag_colors", route: "/", open: "library" },
  { id: "library-view", name: "library_view", route: "/", open: "library" },
] as const;
export const SETTINGS_POINTERS: readonly SettingsPointer[] = POINTERS.map(({ id, name, route, open }) => ({
  id,
  route,
  title: t(`settings.elsewhere.${name}.title`),
  line: t(`settings.elsewhere.${name}.line`),
  keywords: searchWords(`settings.elsewhere.${name}.keywords`, `settings.elsewhere.${name}.title`),
  open: t(`settings.elsewhere.open_${open}`),
}));

/** The pointers for a search, in list order. Every word must match; one or two letters are too few. */
export const matchPointers = (query: string): SettingsPointer[] => {
  const terms = settingsSearchTerms(query);
  if (terms.join("").length < 3) return [];
  return SETTINGS_POINTERS.filter((pointer) => {
    const words = foldForSearch(pointer.keywords).split(" ");
    return terms.every((term) => words.some((word) => word.startsWith(term)));
  });
};
