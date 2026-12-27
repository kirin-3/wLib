// SPDX-License-Identifier: GPL-3.0-or-later
/**
 * Browser mock of the user's own screenshots (core/user_screenshots.py).
 *
 * - `wlib-mock-own-screenshots`: `{gameId: {files: {name: url}, places: [{name, after}]}}`,
 *   the added files. Own links stay in the mock game's `user_screenshots`.
 * - `wlib-mock-choose-screenshots`: `[{name, url}]`, what the picker gives (without it
 *   the picker is cancelled); `{name, refuse: "reason"}` is a refused image.
 * - `wlib-mock-screenshot-delay`: milliseconds before an add answers.
 * - `wlib-mock-screenshot-fail`: `remove` or `arrange` fails.
 */
import type { GameRecord, GameScreenshot, GameScreenshotsResponse } from "../api";
import { readMockGames } from "./games";

const STORE_KEY = "wlib-mock-own-screenshots";
const LIMIT = 50;
const LIMIT_REASON = `A game can have at most ${LIMIT} of your own screenshots.`;

interface Place { name: string; after: number }
interface OwnFiles { files: Record<string, string>; places: Place[] }
type OwnItem = { file: string } | { link: string };
interface Refused { name: string; reason: string; code: string }
export interface MockPickedImage { name: string; url?: string; refuse?: string }

const readStore = (): Record<string, OwnFiles> => {
  try { return JSON.parse(localStorage.getItem(STORE_KEY) || "{}") as Record<string, OwnFiles>; }
  catch { return {}; }
};
const readOwn = (gameId: number): OwnFiles => readStore()[gameId] ?? { files: {}, places: [] };
const writeOwn = (gameId: number, own: OwnFiles) => {
  localStorage.setItem(STORE_KEY, JSON.stringify({ ...readStore(), [gameId]: own }));
};
const itemId = (item: OwnItem) => ("file" in item ? `file:${item.file}` : item.link);

/** Same merge as merge_own_items(): the links keep their order, the files their places. */
function mergedItems(game: GameRecord): OwnItem[] {
  const own = readOwn(game.id);
  const links = [...new Set(game.user_screenshots ?? [])];
  const known = own.places.filter((place) => place.name in own.files);
  const behind = (index: number) =>
    known.filter((place) => Math.min(place.after, links.length) === index).map((place) => ({ file: place.name }));
  const placed = new Set(known.map((place) => place.name));
  return [
    ...behind(0),
    ...links.flatMap((link, index) => [{ link }, ...behind(index + 1)]),
    ...Object.keys(own.files).filter((name) => !placed.has(name)).map((file) => ({ file })),
  ];
}

function saveItems(gameId: number, items: OwnItem[]): void {
  const links: string[] = [];
  const places: Place[] = [];
  for (const item of items) {
    if ("file" in item) places.push({ name: item.file, after: links.length });
    else links.push(item.link);
  }
  const own = readOwn(gameId);
  writeOwn(gameId, { files: Object.fromEntries(places.map(({ name }) => [name, own.files[name] ?? ""])), places });
  const games = readMockGames();
  const game = games.find((entry) => entry.id === gameId);
  if (!game || JSON.stringify(game.user_screenshots ?? []) === JSON.stringify(links)) return;
  game.user_screenshots = links;
  localStorage.setItem("wlib-mock-games", JSON.stringify(games));
}

/** The own entries of the gallery answer; `allowed` leaves out links of turned-off sites. */
export function mockOwnEntries(
  game: GameRecord,
  allowed: (url: string) => boolean,
  urls: (url: string) => { thumb: string; full: string },
): GameScreenshot[] {
  const { files } = readOwn(game.id);
  return mergedItems(game)
    .filter((item) => "file" in item || allowed(item.link))
    .map((item) => {
      const full = "file" in item ? files[item.file] ?? "" : "";
      return {
        ...("file" in item ? { thumb: full, full } : urls(item.link)),
        source: "personal" as const, credits: [], content: "" as const, personal: true, item: itemId(item),
      };
    });
}

let sequence = 0;

/** Add images to a mock game; also for several dropped images. */
export function mockAddScreenshots(gameId: number, images: MockPickedImage[]): { added: string[]; refused: Refused[] } {
  const added: string[] = [];
  const refused: Refused[] = [];
  for (const image of images) {
    const game = readMockGames().find((entry) => entry.id === gameId);
    if (!game) break;
    const items = mergedItems(game);
    if (items.length >= LIMIT) refused.push({ name: image.name, reason: LIMIT_REASON, code: "limit" });
    else if (image.refuse) refused.push({ name: image.name, reason: image.refuse, code: "failed" });
    else {
      const name = `mock${++sequence}-${Date.now()}.png`;
      const own = readOwn(gameId);
      writeOwn(gameId, { ...own, files: { ...own.files, [name]: image.url ?? "" } });
      saveItems(gameId, [...items, { file: name }]);
      added.push(`file:${name}`);
    }
  }
  return { added, refused };
}

const METHODS = new Set([
  "choose_game_screenshots",
  "add_game_screenshot",
  "arrange_game_screenshots",
  "remove_game_screenshot",
  "restore_game_screenshot",
]);

/** Answer after `wlib-mock-screenshot-delay`, or at once without it. */
export function mockScreenshotDelay(work: () => unknown): unknown {
  const delay = Number(localStorage.getItem("wlib-mock-screenshot-delay") || 0);
  return delay ? new Promise((resolve) => setTimeout(() => resolve(work()), delay)) : work();
}

/** The mock answer of an own-screenshot method, or undefined for other methods. */
export function respondMockOwnScreenshots(
  method: string,
  args: unknown[],
  gallery: (gameId: number) => GameScreenshotsResponse,
): unknown {
  if (!METHODS.has(method)) return undefined;
  const gameId = Number(args[0]);
  const game = readMockGames().find((entry) => entry.id === gameId);
  if (!game) return { success: false, mock: true, error: "Game was not found", error_code: "game_not_found" };
  const answer = (extra: Record<string, unknown>) =>
    ({ ...gallery(gameId), mock: true, added: [], refused: [], changed_game_ids: [gameId], ...extra });
  const fails = localStorage.getItem("wlib-mock-screenshot-fail");
  const items = mergedItems(game);
  switch (method) {
    case "choose_game_screenshots": {
      const picked = JSON.parse(localStorage.getItem("wlib-mock-choose-screenshots") || "[]") as MockPickedImage[];
      if (!picked.length) return { success: true, mock: true, cancelled: true, changed_game_ids: [] };
      return mockScreenshotDelay(() => {
        const result = mockAddScreenshots(gameId, picked);
        return answer({ ...result });
      });
    }
    case "add_game_screenshot": {
      const data = String(args[1] || "");
      const type = data.startsWith("iVBOR") ? "image/png" : data.startsWith("R0lGOD") ? "image/gif" : "";
      return mockScreenshotDelay(() => {
        const result = mockAddScreenshots(gameId, [type
          ? { name: "Pasted image", url: `data:${type};base64,${data}` }
          : { name: "Pasted image", refuse: "The file is not a supported image (JPEG, PNG, WebP, GIF or AVIF)." }]);
        return answer({ ...result });
      });
    }
    case "arrange_game_screenshots": {
      if (fails === "arrange") return { success: false, mock: true, error: "The order could not be saved." };
      const order = Array.isArray(args[1]) ? args[1].map(String) : [];
      const visible = new Set(gallery(gameId).screenshots.flatMap((image) => image.item ?? []));
      if (order.length !== visible.size || order.some((id) => !visible.has(id))) {
        return { success: false, mock: true, error: "Your screenshots changed in the meantime. Try again.", error_code: "screenshots_changed" };
      }
      const byId = new Map(items.map((item) => [itemId(item), item]));
      let next = 0;
      saveItems(gameId, items.map((item) => (visible.has(itemId(item)) ? byId.get(order[next++] ?? "") ?? item : item)));
      return answer({});
    }
    case "remove_game_screenshot": {
      if (fails === "remove") return { success: false, mock: true, error: "Access is denied" };
      const position = items.findIndex((item) => itemId(item) === args[1]);
      if (position < 0) return { success: false, mock: true, error: "This screenshot is no longer there.", error_code: "screenshot_not_found" };
      saveItems(gameId, items.filter((_, index) => index !== position));
      return answer({ position });
    }
    default: {
      const link = String(args[1] || "");
      if (!items.some((item) => itemId(item) === link)) {
        const index = Math.min(Number(args[2]) || 0, items.length);
        saveItems(gameId, [...items.slice(0, index), { link }, ...items.slice(index)]);
      }
      return answer({});
    }
  }
}
