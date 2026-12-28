// SPDX-License-Identifier: GPL-3.0-or-later
// The ways to add games that the empty Library offers after "Import a folder of games".
// Local ways come first. Site integrations are optional and come last, so a user
// with every provider off and no paired extension can still start.
import { formatList, t } from "../i18n/index.ts";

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
  t("library.first_run.wlib_manages_and_launches");
export const LIBRARY_FIRST_RUN_LOCAL_NOTE =
  t("library.first_run.you_can_start");
export const LIBRARY_FIRST_RUN_OPTIONAL_HEADING = t("library.first_run.optional_site_integrations");

// Sites where the browser extension shows its add button (extension/manifest.json).
export const EXTENSION_SITE_NAMES = ["F95Zone", "LewdCorner", "DLsite", "VNDB", "Ryuugames", "Steam"] as const;

export function libraryFirstRunActions(input: { catalogEnabled: boolean }): LibraryFirstRunGroups {
  const optional: LibraryFirstRunAction[] = [
    {
      id: "extension",
      label: t("library.first_run.browser_extension"),
      detail: t("library.first_run.add_games_from_pages", { list_names: formatList(EXTENSION_SITE_NAMES) }),
    },
  ];
  if (input.catalogEnabled) {
    optional.push({
      id: "discover",
      label: t("library.first_run.browse_the_catalog"),
      detail: t("library.first_run.find_games_from_the_sites"),
    });
  }
  return {
    local: [
      {
        id: "add",
        label: t("library.first_run.add_one_game"),
        detail: t("library.first_run.type_a_title_choose"),
      },
      {
        id: "external",
        label: t("library.first_run.import_from_another_app"),
        detail: t("library.first_run.f95_checker_atlas_playnite"),
      },
    ],
    optional,
  };
}
