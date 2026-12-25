// SPDX-License-Identifier: GPL-3.0-or-later
import type { GameRecord } from "../api";
import { resolveOwnership } from "../../utils/ownership";
import { coerceMetadataLocked, normalizeLockedFields } from "../../utils/metadataLocks";

export const RECENT_ACTIVITY_MOCK_GAMES: GameRecord[] = [
  {
    id: 1, title: "Alpha", exe_path: "/games/alpha/game.exe",
    display_server: "default",
    rating: "4.5/5", rating_site: "f95",
    date_added: "2026-11-01T12:00:00Z", last_played: "2026-11-12T12:00:00Z",
  },
  {
    id: 2, title: "Beta", exe_path: "/games/beta/game.exe",
    display_server: "default",
    date_added: "2026-11-02T12:00:00Z", last_installed_at: "2026-11-25T12:00:00Z",
    completed_at: "2026-11-10T12:00:00Z",
  },
  {
    id: 3, title: "Gamma", exe_path: "/games/gamma/game.exe",
    display_server: "default",
    date_added: "2026-11-03T12:00:00Z", latest_site: "f95",
    f95_latest_at: "2026-11-20T12:00:00Z",
  },
];

export const SOURCE_ISSUE_MOCK_GAMES: GameRecord[] = [
  {
    id: 101,
    title: "Ryuugames With Better Source",
    exe_path: "/games/ryuu-better/game.exe",
    version: "1.02",
    links: [{ source: "ryuugames", id: "4201", url: "https://www.ryuugames.com/?p=4201" }],
    source_issues: ["better_source"],
    source_suggestions: [{ site: "f95", external_id: "990101", benefits: ["status"], observed: [] }],
  },
  {
    id: 102,
    title: "Removed Thread Game",
    exe_path: "/games/removed-thread/game.exe",
    version: "1.02",
    f95_url: "https://f95zone.to/threads/990102/",
    links: [{ source: "ryuugames", id: "4202", url: "https://www.ryuugames.com/?p=4202" }],
    source_issues: ["source_gone"],
  },
  {
    id: 103,
    title: "Turned Off Site Game",
    exe_path: "/games/off-site/game.exe",
    version: "0.9",
    links: [{ source: "ryuugames", id: "4203", url: "https://www.ryuugames.com/?p=4203" }],
    source_issues: ["source_off"],
  },
  {
    id: 104,
    title: "Healthy Thread Game",
    exe_path: "/games/healthy/game.exe",
    version: "2.0",
    f95_url: "https://f95zone.to/threads/550104/",
  },
];

export const isRecord = (value: unknown): value is Record<string, unknown> => {
  return typeof value === "object" && value !== null;
};

export const readMockGames = (): GameRecord[] => {
  try {
    const games: unknown = JSON.parse(localStorage.getItem("wlib-mock-games") || "[]");
    return Array.isArray(games)
      ? games
          .filter((game): game is GameRecord => isRecord(game) && typeof game.id === "number" && typeof game.title === "string" && typeof game.exe_path === "string")
          .map((game) => ({
            ...game,
            ownership: resolveOwnership(game.ownership, game.exe_path),
            publisher: typeof game.publisher === "string" ? game.publisher : "",
            release_date: typeof game.release_date === "string" ? game.release_date : "",
            translation_status: typeof game.translation_status === "string" ? game.translation_status : "",
            development_status: typeof game.development_status === "string" ? game.development_status : "",
            user_screenshots: Array.isArray(game.user_screenshots)
              ? game.user_screenshots.filter((item): item is string => typeof item === "string")
              : [],
            personal_bookmarks: Array.isArray(game.personal_bookmarks)
              ? game.personal_bookmarks
                  .filter(
                    (item): item is { label: string; url: string } =>
                      isRecord(item) && typeof item.url === "string",
                  )
                  .map((item) => ({
                    label: typeof item.label === "string" ? item.label : "",
                    url: item.url,
                  }))
              : [],
            source_listings: isRecord(game.source_listings)
              ? Object.fromEntries(
                  Object.entries(game.source_listings).filter(
                    (entry): entry is [string, string] => typeof entry[1] === "string" && entry[1] !== "",
                  ),
                )
              : null,
            metadata_field_choices: isRecord(game.metadata_field_choices)
              ? Object.fromEntries(
                  Object.entries(game.metadata_field_choices).filter(
                    (entry): entry is [string, string] => typeof entry[1] === "string" && entry[1] !== "",
                  ),
                )
              : null,
            metadata_personal_fields: Array.isArray(game.metadata_personal_fields)
              ? game.metadata_personal_fields.filter((item): item is string => typeof item === "string")
              : null,
            match_excluded: game.match_excluded === true,
            update_checks_off: game.update_checks_off === true,
            match_rejections: Array.isArray(game.match_rejections)
              ? game.match_rejections.filter((item): item is string => typeof item === "string")
              : [],
            metadata_locked: coerceMetadataLocked(game.metadata_locked),
            locked_fields: normalizeLockedFields(game.locked_fields),
          }))
      : [];
  } catch {
    return [];
  }
};
