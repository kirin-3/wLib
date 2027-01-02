// SPDX-License-Identifier: GPL-3.0-or-later
// Browser mock of desktop drops (core/native_drop.py). A normal browser
// never gives a page the host path of a dropped file, so UI checks start a
// drop with `window.__wlibMockNativeDrop([{ path, kind }])`: it keeps the
// paths behind a single-use token and dispatches `wlib-native-drop` as the
// desktop app does. Only this mock backend reads the token; the real bridge
// does not know it.
import { DROP_MESSAGES, NATIVE_DROP_EVENT, isSingleGameFile, planDropItems, type NativeDropKind, type NativeDropTarget } from "../../utils/nativeDrop.ts";
import type { GameScreenshotsResponse } from "../api";
import { readMockGames } from "./games";
import { mockAddScreenshots, mockScreenshotDelay } from "./ownScreenshots";

export interface MockDropItem {
  path: string;
  kind: NativeDropKind;
  /** A preview for an image (a data: or http URL); a small one is made otherwise. */
  preview?: string;
  /** Several images on an open game: why this one is refused. */
  refuse?: string;
}

interface StagedMockCover {
  name: string;
  gameId: number | null;
  preview: string;
}

const pending = new Map<string, MockDropItem[]>();
const staged = new Map<string, StagedMockCover>();
let sequence = 0;

const TARGET_KINDS: Record<NativeDropTarget, readonly NativeDropKind[]> = {
  library: ["game", "folder", "archive"],
  add_game: ["game", "image"],
  import_folder: ["folder"],
  install_archive: ["archive", "game"],
  cover: ["image"],
};
const TARGET_WANTS: Partial<Record<NativeDropTarget, string>> = {
  add_game: "a game file or a cover image",
  import_folder: "a folder",
  install_archive: "an archive or a single game file",
  cover: "an image",
};

const baseName = (path: string) => path.split(/[\\/]/).filter(Boolean).pop() || path;
const failure = (error_code: string, error: string) => ({ success: false, mock: true, error, error_code });
export const MOCK_COVER =
  "data:image/svg+xml;utf8," +
  encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="300" height="400"><rect width="300" height="400" fill="#6d28d9"/><text x="150" y="210" font-size="28" text-anchor="middle" fill="#fff">Dropped cover</text></svg>');

/** Why a typed cover path cannot be used: a name with "missing" has no file. */
export function mockCoverFileProblem(path: string): string {
  if (/missing/i.test(path)) return "The file was not found.";
  if (!/\.(?:jpe?g|png|webp|gif|avif)$/i.test(path)) return "The file is not a supported image (JPEG, PNG, WebP, GIF or AVIF).";
  return "";
}

/** Start a mock drop; returns its token ("" when nothing was local). */
export function mockNativeDrop(items: MockDropItem[], rejected = 0): string {
  const local = items.filter((item) => item.path);
  if (!local.length || rejected || local.length !== items.length) {
    window.dispatchEvent(new CustomEvent(NATIVE_DROP_EVENT, {
      detail: { token: "", items: [], rejected: rejected || items.length, error_code: "drop_not_local", error: DROP_MESSAGES.notLocal },
    }));
    return "";
  }
  const token = `mock-drop-${++sequence}`;
  pending.set(token, local);
  window.dispatchEvent(new CustomEvent(NATIVE_DROP_EVENT, {
    detail: {
      token,
      items: local.map((item) => ({ name: baseName(item.path), kind: "" })),
      count: local.length,
      rejected,
      error_code: "",
      error: "",
    },
  }));
  return token;
}

/** The mock answer of a drop method, or undefined for other methods. */
export function respondMockNativeDrop(
  method: string,
  args: unknown[],
  gallery: (gameId: number) => GameScreenshotsResponse,
): unknown {
  switch (method) {
    case "choose_draft_cover": {
      const stageId = `mock-cover-${++sequence}`;
      staged.set(stageId, { name: "picked.png", gameId: null, preview: MOCK_COVER });
      return { success: true, mock: true, kind: "image", stage_id: stageId, preview_url: MOCK_COVER, name: "picked.png", game_id: null };
    }
    case "stage_draft_cover": {
      const path = String(args[0] || "");
      const problem = mockCoverFileProblem(path);
      if (problem) return failure("drop_bad_image", problem);
      const stageId = `mock-cover-${++sequence}`;
      staged.set(stageId, { name: baseName(path), gameId: null, preview: MOCK_COVER });
      return { success: true, mock: true, kind: "image", stage_id: stageId, preview_url: MOCK_COVER, name: baseName(path), game_id: null };
    }
    case "use_native_drop": {
      const token = typeof args[0] === "string" ? args[0] : "";
      const items = pending.get(token);
      pending.delete(token);
      if (!items) return failure("drop_expired", "This drop is no longer valid. Drop the item again.");
      const target = String(args[1] || "") as NativeDropTarget;
      const gameId = typeof args[2] === "number" ? args[2] : null;
      if (target === "cover" && (gameId === null || !readMockGames().some((game) => game.id === gameId))) {
        return failure("game_not_found", "Game not found");
      }
      const plan = planDropItems(items.map((item) => ({ name: baseName(item.path), kind: item.kind })), target);
      if ("reject" in plan) {
        const code = plan.reject === DROP_MESSAGES.mixed ? "drop_mixed" : plan.reject.startsWith("Drop one") ? "drop_multiple" : "drop_unsupported";
        return failure(code, plan.reject);
      }
      const allowed = TARGET_KINDS[target];
      if (!allowed) return failure("drop_bad_target", "This drop cannot be used here.");
      if (!allowed.includes(plan.kind)) {
        if (plan.kind === "image") return failure("drop_needs_cover_target", DROP_MESSAGES.imageTarget);
        const wants = TARGET_WANTS[target] || "another item";
        return failure("drop_wrong_target", `This dialog takes ${wants}. Close it first, or drop ${wants}.`);
      }
      const [first] = items;
      if (!first) return failure("drop_expired", "This drop is no longer valid. Drop the item again.");
      if (target === "install_archive" && plan.kind === "game" && !isSingleGameFile(baseName(first.path))) {
        return failure("drop_wrong_target", "wLib cannot install this file type. Choose an archive (.zip, .7z, .rar or tar) or a single game file (.exe, .swf, .jar, .AppImage, .html or .htm).");
      }
      if (plan.kind === "image" && items.length > 1 && gameId !== null) {
        return mockScreenshotDelay(() => {
          const result = mockAddScreenshots(gameId, items.map((item) => ({
            name: baseName(item.path), url: item.preview || MOCK_COVER, ...(item.refuse ? { refuse: item.refuse } : {}),
          })));
          return { ...gallery(gameId), mock: true, kind: "screenshots", changed_game_ids: [gameId], ...result };
        });
      }
      if (plan.kind !== "image") {
        return { success: true, mock: true, kind: plan.kind, path: first.path, name: baseName(first.path) };
      }
      const stageId = `mock-cover-${++sequence}`;
      const preview = first.preview || MOCK_COVER;
      staged.set(stageId, { name: baseName(first.path), gameId: target === "cover" ? gameId : null, preview });
      return { success: true, mock: true, kind: "image", stage_id: stageId, preview_url: preview, name: baseName(first.path), game_id: target === "cover" ? gameId : null };
    }
    case "discard_native_drop":
      pending.delete(String(args[0] || ""));
      return { success: true, mock: true };
    case "apply_dropped_cover": {
      const stageId = String(args[0] || "");
      const cover = staged.get(stageId);
      staged.delete(stageId);
      if (!cover) return failure("drop_expired", "This drop is no longer valid. Drop the item again.");
      const gameId = Number(args[1]);
      const games = readMockGames();
      const game = games.find((entry) => entry.id === gameId);
      if (!game) return failure("game_not_found", "Game not found");
      if (cover.gameId !== gameId) {
        return failure("drop_wrong_target", "The editor changed after the drop. Nothing was changed. Drop the image again.");
      }
      game.cover_local = "mock-dropped-cover.png";
      game.cover_local_url = cover.preview;
      delete game.cover_card_still_url;
      delete game.cover_card_anim_url;
      delete game.cover_animated;
      localStorage.setItem("wlib-mock-games", JSON.stringify(games));
      return { success: true, mock: true, game, changed_game_ids: [gameId] };
    }
    case "add_dropped_screenshot": {
      const stageId = String(args[0] || "");
      const image = staged.get(stageId);
      staged.delete(stageId);
      if (!image) return failure("drop_expired", "This drop is no longer valid. Drop the item again.");
      const gameId = Number(args[1]);
      if (image.gameId !== gameId) {
        return failure("drop_wrong_target", "The editor changed after the drop. Nothing was changed. Drop the image again.");
      }
      const result = mockAddScreenshots(gameId, [{ name: image.name, url: image.preview }]);
      return { ...gallery(gameId), mock: true, changed_game_ids: [gameId], ...result };
    }
    case "discard_dropped_cover":
      staged.delete(String(args[0] || ""));
      return { success: true, mock: true };
    default:
      return undefined;
  }
}

/** A draft stage can only be attached as part of creating a game. */
export function saveMockDraftCover(stageId: unknown, id: number, attached: boolean): string {
  if (typeof stageId !== "string") return "";
  const cover = staged.get(stageId);
  staged.delete(stageId);
  if (attached) return "The game already exists. Its cover was kept.";
  if (!cover || cover.gameId !== null) return "This cover is no longer valid.";
  const games = readMockGames();
  const game = games.find(entry => entry.id === id);
  if (!game) return "Game not found";
  game.cover_local = "mock-dropped-cover.png";
  game.cover_local_url = cover.preview;
  localStorage.setItem("wlib-mock-games", JSON.stringify(games));
  return "";
}

declare global {
  interface Window {
    __wlibMockNativeDrop?: (items: MockDropItem[], rejected?: number) => string;
  }
}

/** Expose the mock drop to UI checks (browser mock mode only). */
export function installMockNativeDrop(): void {
  window.__wlibMockNativeDrop = mockNativeDrop;
}
