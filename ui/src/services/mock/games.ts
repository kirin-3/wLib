// SPDX-License-Identifier: GPL-3.0-or-later
import type { GameRecord } from "../api";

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
  },
  {
    id: 3, title: "Gamma", exe_path: "/games/gamma/game.exe",
    display_server: "default",
    date_added: "2026-11-03T12:00:00Z", latest_site: "f95",
    f95_latest_at: "2026-11-20T12:00:00Z",
  },
];

export const isRecord = (value: unknown): value is Record<string, unknown> => {
  return typeof value === "object" && value !== null;
};

export const readMockGames = (): GameRecord[] => {
  try {
    const games: unknown = JSON.parse(localStorage.getItem("wlib-mock-games") || "[]");
    return Array.isArray(games) ? games.filter((game): game is GameRecord => isRecord(game) && typeof game.id === "number" && typeof game.title === "string" && typeof game.exe_path === "string") : [];
  } catch {
    return [];
  }
};
