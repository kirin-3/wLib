// SPDX-License-Identifier: GPL-3.0-or-later
// Settings that live on other pages. Settings search shows them as links, so a
// search such as "check interval" or "dropbox" does not end in nothing. They show
// only in search results. Each one names a control that exists on that page.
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
  /** The page that opens, for "Open …". */
  page: string;
  /** Only on this system. */
  platform?: "linux" | "windows";
}

export const SETTINGS_POINTERS: readonly SettingsPointer[] = [
  {
    id: "update-checks", title: "Automatic update checks", line: "How often wLib checks your games: weekly, monthly or off.",
    keywords: "automatic update updates check checks interval frequency schedule how often weekly monthly",
    route: `/updates${UPDATE_SETTINGS_HASH}`, page: "Update settings",
  },
  {
    // The dialog has the switch on Linux only (UpdatesView.vue, notificationsAvailable).
    id: "update-notifications", title: "Desktop notifications", line: "A desktop message when an update check finds something.",
    keywords: "desktop notification notifications notify alert alerts message popup update updates",
    route: `/updates${UPDATE_SETTINGS_HASH}`, page: "Update settings", platform: "linux",
  },
  {
    id: "sync", title: "Library sync", line: "Share your library and the Synced settings through a folder, Dropbox or Google Drive.",
    keywords: "library sync synced synchronize synchronise dropbox google drive gdrive cloud devices share encrypt encryption passphrase",
    route: "/sync", page: "Sync",
  },
  {
    id: "export", title: "Export the library", line: "Save your library and settings to a backup file, with a passphrase if you want.",
    keywords: "export library backup back up file json encrypt passphrase save settings",
    route: "/import-export#export", page: "Import / Export",
  },
  {
    id: "import", title: "Import a backup", line: "Read a backup file into this library.",
    keywords: "import library backup restore file json",
    route: "/import-export#import", page: "Import / Export",
  },
  {
    id: "import-app", title: "Import from another app", line: "Bring in games from another game manager.",
    keywords: "import another app manager migrate move f95checker atlas",
    route: "/import-export#external", page: "Import / Export",
  },
  {
    id: "extension", title: "Browser extension", line: "Install it, see its connection and remove allowed browsers.",
    keywords: "browser extension addon add-on pairing pair port connection firefox chrome allowed",
    route: "/extension", page: "Extension",
  },
  {
    id: "extension-sites", title: "Sites in the browser extension", line: "How to turn on LewdCorner, DLsite, Steam and other sites in the extension.",
    keywords: "extension sites permission permissions",
    route: SITE_SETTINGS_ROUTE, page: "Extension",
  },
  {
    id: "storage", title: "Storage and cleanup", line: "See what uses disk space, and delete files that you do not need.",
    keywords: "storage disk space usage free cleanup clean up size scan",
    route: "/storage", page: "Storage",
  },
  {
    id: "tag-colors", title: "Tag colors", line: "In the library filters, right-click a tag. In a game's details, select a tag.",
    keywords: "tag tags color colors colour colours",
    route: "/", page: "Library",
  },
  {
    id: "library-view", title: "Library layout and card size", line: "Use the View menu at the top of the library.",
    keywords: "library layout view grid list compact banner card cards size sort order",
    route: "/", page: "Library",
  },
];

/** The pointers for a search, in list order. Every word must match; one or two letters are too few. */
export const matchPointers = (query: string, platform: string): SettingsPointer[] => {
  const terms = settingsSearchTerms(query);
  if (terms.join("").length < 3) return [];
  return SETTINGS_POINTERS.filter((pointer) => {
    if (pointer.platform && pointer.platform !== platform) return false;
    const words = pointer.keywords.split(" ");
    return terms.every((term) => words.some((word) => word.startsWith(term)));
  });
};
