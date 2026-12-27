// SPDX-License-Identifier: GPL-3.0-or-later
// Desktop drops (core/native_drop.py): choose where a `wlib-native-drop`
// event goes. The event carries a single-use token and name-only hints; the
// bridge checks the files again when the page uses the token.

export const NATIVE_DROP_EVENT = "wlib-native-drop";

export type NativeDropKind = "game" | "folder" | "archive" | "image" | "missing" | "unsupported" | "";
export type NativeDropTarget = "library" | "add_game" | "import_folder" | "install_archive" | "cover";

export interface NativeDropItem {
  name: string;
  kind: NativeDropKind;
}

export interface NativeDropDetail {
  token: string;
  dropped_at?: number;
  items: NativeDropItem[];
  count?: number | undefined;
  rejected: number;
  error_code: string;
  error: string;
}

/** What the page shows when the drop arrives. */
export type DropSurface =
  | { kind: "library" }
  | { kind: "add_game"; hasFile: boolean }
  | { kind: "import_folder"; idle: boolean }
  | { kind: "install_archive"; idle: boolean }
  | { kind: "game_editor"; gameId: number }
  // Another dialog or step is open; its draft stays as it is.
  | { kind: "busy" }
  // Not on Library.
  | { kind: "elsewhere" };

export type DropRoute =
  | { use: NativeDropTarget; gameId?: number | undefined }
  | { reject: string };

export const MAX_DROP_ITEMS = 64;

export const DROP_MESSAGES = {
  notLocal: "Only files and folders on this computer can be dropped.",
  mixed: "Drop one type of item at a time: a game file, a folder, an archive or an image.",
  multiple: "Drop one item at a time.",
  multipleFolders: "Drop one folder at a time. Import folder finds every game inside it.",
  imageTarget: "To use images, open the game and drop them there: one image as the cover or a screenshot, several as screenshots. You can also use Choose image file… in its Info tab, or Add beside Screenshots.",
  elsewhere: "Open Library, then drop the item again.",
  busy: "Finish or close the open dialog first, then drop the item again.",
  addGameHasFile: "Add game already has a game file. Clear the file field first, or close Add game.",
  addGameWrong: "Add game takes a game file or a cover image. Close Add game first to use this item.",
  importWrong: "Import folder takes a folder. Close it first to use this item.",
  importBusy: "Import folder already shows a folder. Close it first, then drop the folder again.",
  archiveWrong: "Install from archive takes an archive or one game file (.exe, .swf, .jar, .AppImage or .html). Close it first to use this item.",
  archiveBusy: "Install from archive already has a file. Close it first, then drop the file again.",
  editorWrong: "The game editor takes images. Close it first to add this item.",
} as const;

/** A game that is one file, by name; the bridge also checks the system (.AppImage). */
export const isSingleGameFile = (name: string) => /.\.(?:exe|swf|jar|appimage|html?)$/i.test(name) && !/\.part\d+\.exe$/i.test(name);

const unreadable = (name: string) =>
  `wLib cannot read “${name}”. Check that it still exists and that wLib has access to its folder.`;
const unsupported = (name: string) =>
  `“${name}” is not a game file, folder, archive or image that wLib can use.`;

/**
 * The kind the items stand for, or why they stand for none (from the hints).
 * Several images are valid only on an open game (the target `cover`).
 */
export function planDropItems(items: readonly NativeDropItem[], target: NativeDropTarget | "" = ""): { kind: NativeDropKind } | { reject: string } {
  if (!items.length) return { reject: DROP_MESSAGES.notLocal };
  if (items.length > MAX_DROP_ITEMS) return { reject: DROP_MESSAGES.multiple };
  for (const item of items) {
    if (item.kind === "missing") return { reject: unreadable(item.name) };
    if (item.kind === "unsupported") return { reject: unsupported(item.name) };
  }
  const kinds = new Set(items.map((item) => item.kind));
  const [first] = items;
  if (!first) return { reject: DROP_MESSAGES.notLocal };
  if (items.length === 1) return { kind: first.kind };
  if (kinds.size > 1) return { reject: DROP_MESSAGES.mixed };
  // Parts of one multi-part archive count as one; the bridge checks the set.
  if (first.kind === "archive") return { kind: "archive" };
  if (first.kind === "image") return target === "cover" ? { kind: "image" } : { reject: DROP_MESSAGES.imageTarget };
  return { reject: first.kind === "folder" ? DROP_MESSAGES.multipleFolders : DROP_MESSAGES.multiple };
}

/** Where a drop goes on the current surface, or the message that refuses it. */
export function routeDrop(detail: NativeDropDetail, surface: DropSurface): DropRoute {
  if (!detail.token) return { reject: detail.error || DROP_MESSAGES.notLocal };
  if (detail.rejected) return { reject: DROP_MESSAGES.notLocal };
  if ((detail.count ?? 0) > MAX_DROP_ITEMS) return { reject: DROP_MESSAGES.multiple };
  if (surface.kind === "elsewhere") return { reject: DROP_MESSAGES.elsewhere };
  if (surface.kind === "busy") return { reject: DROP_MESSAGES.busy };
  // Qt sends names immediately, before any potentially slow filesystem
  // probes. The bridge validates the complete batch for this exact target.
  if (detail.items.length && detail.items.every(item => !item.kind)) {
    switch (surface.kind) {
      case "game_editor": return { use: "cover", gameId: surface.gameId };
      case "import_folder": return surface.idle ? { use: "import_folder" } : { reject: DROP_MESSAGES.importBusy };
      case "install_archive": return surface.idle ? { use: "install_archive" } : { reject: DROP_MESSAGES.archiveBusy };
      default: return { use: surface.kind };
    }
  }
  const plan = planDropItems(detail.items, surface.kind === "game_editor" ? "cover" : "");
  if ("reject" in plan) return plan;
  const { kind } = plan;
  switch (surface.kind) {
    case "library":
      if (kind === "image") return { reject: DROP_MESSAGES.imageTarget };
      return { use: "library" };
    case "add_game":
      if (kind === "image") return { use: "add_game" };
      if (kind === "game") return surface.hasFile ? { reject: DROP_MESSAGES.addGameHasFile } : { use: "add_game" };
      return { reject: DROP_MESSAGES.addGameWrong };
    case "import_folder":
      if (kind !== "folder") return { reject: DROP_MESSAGES.importWrong };
      return surface.idle ? { use: "import_folder" } : { reject: DROP_MESSAGES.importBusy };
    case "install_archive":
      if (kind !== "archive" && !(kind === "game" && isSingleGameFile(detail.items[0]?.name ?? ""))) {
        return { reject: DROP_MESSAGES.archiveWrong };
      }
      return surface.idle ? { use: "install_archive" } : { reject: DROP_MESSAGES.archiveBusy };
    case "game_editor":
      if (kind !== "image") return { reject: DROP_MESSAGES.editorWrong };
      return { use: "cover", gameId: surface.gameId };
  }
}

/** True the first time a token is seen: a drop delivered twice is used once. */
export function createTokenGuard(limit = 64): (token: string) => boolean {
  const seen: string[] = [];
  return (token: string) => {
    if (!token) return true;
    if (seen.includes(token)) return false;
    seen.push(token);
    if (seen.length > limit) seen.shift();
    return true;
  };
}

const KINDS: ReadonlySet<string> = new Set(["game", "folder", "archive", "image", "missing", "unsupported", ""]);

/** The event detail, checked: anything else on the event is ignored. */
export function readDropDetail(value: unknown): NativeDropDetail | null {
  if (!value || typeof value !== "object") return null;
  const raw = value as Record<string, unknown>;
  const items = Array.isArray(raw.items)
    ? raw.items.flatMap((item): NativeDropItem[] => {
      if (!item || typeof item !== "object") return [];
      const entry = item as Record<string, unknown>;
      const kind = typeof entry.kind === "string" && KINDS.has(entry.kind) ? (entry.kind as NativeDropKind) : "";
      return [{ name: typeof entry.name === "string" ? entry.name : "", kind }];
    })
    : [];
  return {
    ...(typeof raw.dropped_at === "number" && { dropped_at: raw.dropped_at }),
    token: typeof raw.token === "string" ? raw.token : "",
    items,
    count: typeof raw.count === "number" ? raw.count : items.length,
    rejected: typeof raw.rejected === "number" ? raw.rejected : 0,
    error_code: typeof raw.error_code === "string" ? raw.error_code : "",
    error: typeof raw.error === "string" ? raw.error : "",
  };
}

/** A browser drag that carries files (the page then stops the browser opening them). */
export function carriesFiles(types: readonly string[] | null | undefined): boolean {
  return !!types && Array.from(types).includes("Files");
}
