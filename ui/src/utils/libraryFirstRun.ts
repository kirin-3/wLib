// SPDX-License-Identifier: GPL-3.0-or-later
// The ways to add games that the empty Library offers after "Import a folder of games".
// Local ways come first. Site integrations are optional and come last, so a user
// with every provider off and no paired extension can still start.

export type LibraryFirstRunActionId = "add" | "external" | "extension" | "discover";

export interface LibraryFirstRunAction {
  id: LibraryFirstRunActionId;
  label: string;
  detail: string;
}

export interface LibraryFirstRunGroups {
  local: LibraryFirstRunAction[];
  optional: LibraryFirstRunAction[];
}

export const LIBRARY_FIRST_RUN_LEAD =
  "wLib manages and launches your adult games. Any other game is welcome too.";
export const LIBRARY_FIRST_RUN_LOCAL_NOTE =
  "You can start on this computer. You do not need a site account or the browser extension.";
export const LIBRARY_FIRST_RUN_OPTIONAL_HEADING = "Optional site integrations";

// Sites where the browser extension shows its add button (extension/manifest.json).
export const EXTENSION_SITE_NAMES = ["F95Zone", "LewdCorner", "DLsite", "VNDB", "Ryuugames", "Steam"] as const;

function listNames(names: readonly string[]): string {
  if (names.length < 2) return names.join("");
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

export function libraryFirstRunActions(input: { catalogEnabled: boolean }): LibraryFirstRunGroups {
  const optional: LibraryFirstRunAction[] = [
    {
      id: "extension",
      label: "Browser extension",
      detail: `Add games from ${listNames(EXTENSION_SITE_NAMES)} pages.`,
    },
  ];
  if (input.catalogEnabled) {
    optional.push({
      id: "discover",
      label: "Browse the catalog",
      detail: "Find games from the sites you turned on.",
    });
  }
  return {
    local: [
      {
        id: "add",
        label: "Add one game",
        detail: "Type a title, choose its game file or paste a link.",
      },
      {
        id: "external",
        label: "Import from another app",
        detail: "F95Checker, Atlas, Playnite and more.",
      },
    ],
    optional,
  };
}
