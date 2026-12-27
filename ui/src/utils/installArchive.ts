// SPDX-License-Identifier: GPL-3.0-or-later
/** Opens the global install-from-archive dialog (hosted in App.vue). */
import type { AddGameExtra, GameOwnership, InstallSourceKind, OldVersionChoice, PartInstallPlan, PersonalBookmark, SourceHint, StoreLink, UpdateOldVersionSetting } from "../services/api";

export interface InstallArchiveSeed {
  droppedCoverStage?: string;
  ownership?: GameOwnership;
  /** Set only when they differ from the collection for new games. */
  collections?: string[];
  links?: (StoreLink | string)[];
  personalBookmarks?: PersonalBookmark[];
  title: string;
  version: string;
  creator: string;
  engine: string;
  f95Url: string;
  lcUrl?: string;
  lcDismissed?: string;
  screenshots?: string[];
  threadCompleted?: boolean;
  threadOnhold?: boolean;
  threadAbandoned?: boolean;
  threadStatesSeenAt?: string;
  coverImage: string;
  tags: string | string[];
  siteTags?: string[] | undefined;
  clearedFields?: AddGameExtra["cleared_fields"];
  rating: string;
}

export interface InstallArchiveRequest {
  anotherVersion?: boolean;
  seed?: InstallArchiveSeed | undefined;
  gameId?: number | undefined;
  archivePath?: string | undefined;
  archivePassword?: string | undefined;
  /** The version a queued download fetched; it labels the install unless the user edits it. */
  version?: string | undefined;
  /** The part of the game (season, episode) that the download is, and whether it has the thread's current release. */
  part?: string | undefined;
  partCurrent?: boolean | undefined;
  /** The Add Game dialog handed its draft over: it gets the draft back when the install is cancelled. */
  returnToAddGame?: boolean | undefined;
}

/**
 * The version an install for a library game starts with: the version the download
 * fetched, else the game's latest version (manual installs and old jobs).
 */
export const knownInstallVersion = (downloadVersion: string | undefined, latestVersion: string | null | undefined): string =>
  downloadVersion?.trim() || latestVersion?.trim() || "";

/** What an install does with an installed game; "" while the user still has to choose. */
export type InstallChoice = "update" | "part" | "version" | "";

/** The choice that a file preselects. */
export const plannedChoice = (plan: PartInstallPlan | undefined): InstallChoice =>
  plan?.mode === "ask" ? "" : plan?.mode === "part" ? "part" : "update";

/** Why nothing is preselected. */
export const planReasonText = (plan: PartInstallPlan | undefined): string => {
  if (plan?.mode !== "ask") return "";
  return plan.reason === "file_unnamed"
    ? "The file names no part of this game, so wLib does not know what it replaces. Choose what to do with it."
    : `wLib does not know which part is installed. Choose whether ${plan.name || "the new part"} replaces it or goes beside it.`;
};

/**
 * The version the field starts with. The thread's version belongs to its current
 * part, so any other part starts with the version in the file name, or empty.
 */
export const installVersionDefault = (state: {
  choice: InstallChoice;
  /** The download or the file name names a part, and whether it is the current one. */
  part: string;
  partCurrent: boolean;
  /** The target that an update replaces has the game's installed release. */
  replacesRelease: boolean;
  fileVersion: string;
  /** The download's version, else the game's latest version. */
  threadVersion: string;
}): string => {
  const current = state.part
    ? state.partCurrent
    : state.choice === "part" ? false : state.choice === "version" || state.replacesRelease;
  return current ? state.threadVersion || state.fileVersion : state.fileVersion;
};

export function formatInstallError(res: { error?: string | undefined; error_code?: string | undefined } | null | undefined): string {
  if (res?.error_code === "install_cancelled") return "Install cancelled. Nothing was changed.";
  if (res?.error_code === "archive_password_required") {
    return "This archive needs a password. Enter it in the Archive password field and install again.";
  }
  if (res?.error_code === "archive_password_wrong") {
    return "The archive password is wrong. Check the password and install again.";
  }
  // The draft has the ticks, so only Add game can change them.
  if (res?.error_code === "unknown_collection") return `${res.error} Close this window to choose the collections again.`;
  return res?.error || "Install failed.";
}

export const INSTALL_ARCHIVE_EVENT = "wlib-install-archive";
/**
 * Tells the Add Game dialog how its archive hand-off ended: `installed` false
 * (closed or replaced without an install) gives the dialog its draft back.
 */
export const ADD_GAME_HANDOFF_EVENT = "wlib-add-game-handoff";
export interface AddGameHandoffDetail {
  installed: boolean;
}
export const endAddGameHandoff = (installed: boolean): void => {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new CustomEvent<AddGameHandoffDetail>(ADD_GAME_HANDOFF_EVENT, { detail: { installed } }));
};

export const openInstallArchive = (request: InstallArchiveRequest = {}): void => {
  if (typeof window === "undefined") return;
  window.dispatchEvent(
    new CustomEvent<InstallArchiveRequest>(INSTALL_ARCHIVE_EVENT, { detail: request }),
  );
};

/** Select deletion only for archives staged by wLib. */
export const defaultDeleteArchive = (downloadedByWlib: boolean | undefined): boolean => downloadedByWlib === true;

/** wLib copies nothing beside a single game file. */
export const SINGLE_FILE_NOTE = "wLib copies only this one file into your library.";

const SINGLE_FILE_HINTS: Record<SourceHint, (newGame: boolean) => string> = {
  installer: () => "This file looks like an installer, not the game itself. Run it once, then choose the game's real file.",
  self_extractor: () => "This file looks like a self-extracting archive. Run it once to unpack the game, then choose the game's real file.",
  needs_files: (newGame) =>
    "This file needs the other files in its folder, so the game will probably not start on its own. " +
    (newGame ? "To add the whole folder, use Import folder." : "Use the archive of the new version, if there is one."),
};

/** The warnings for a single game file; a code from a newer backend shows nothing. */
export const singleFileWarnings = (hints: readonly SourceHint[] | undefined, newGame: boolean): string[] =>
  (hints ?? []).flatMap((hint) => (Object.hasOwn(SINGLE_FILE_HINTS, hint) ? [SINGLE_FILE_HINTS[hint](newGame)] : []));

export const deleteSourceLabel = (kind: InstallSourceKind): string =>
  kind === "file" ? "Delete the file after install" : "Delete archive after install";

/** The "Remove old version", "Keep until I've tried the new version", "Keep as previous version" and "Delete archive after install" choices. */
export interface ArchiveInstallChoices {
  removeOld: boolean;
  oldVersionChoice: UpdateOldVersionSetting;
  deleteArchive: boolean;
}

/**
 * The choices after an inspection. Defaults apply only to a source that was not
 * inspected before; inspecting the same source again (a new library folder or
 * launch target) keeps what the user chose. `removeOld` is the user's choice,
 * not the checkbox: the old folder is removed only while it is also removable.
 *
 * `doubtful` is a file with a warning, which may not be the game: the update then
 * starts with a choice that keeps the old version, whatever Settings says.
 */
export const choicesAfterInspect = (
  previous: ArchiveInstallChoices | null,
  downloadedByWlib: boolean | undefined,
  torrentSource: boolean,
  oldVersionDefault?: UpdateOldVersionSetting,
  doubtful = false,
): ArchiveInstallChoices =>
  previous
    ? { ...previous }
    : {
        removeOld: !doubtful,
        oldVersionChoice:
          oldVersionDefault === "try" || oldVersionDefault === "keep"
            ? oldVersionDefault
            : doubtful ? "try" : "remove",
        deleteArchive: torrentSource ? false : defaultDeleteArchive(downloadedByWlib),
      };

/**
 * The `old_version` an update sends. With keep offered, "try" requires a removable
 * folder and falls back to "keep" when the folder cannot be removed; "remove"
 * falls back to "leave" so a keep is never chosen silently.
 */
export const resolveOldVersionChoice = (state: {
  canKeep: boolean;
  choice: UpdateOldVersionSetting;
  removable: boolean;
  removeOld: boolean;
}): OldVersionChoice => {
  if (state.canKeep) {
    if (state.choice === "keep") return "keep";
    if (state.choice === "try") return state.removable ? "try" : "keep";
    return state.removable ? "remove" : "leave";
  }
  if (!state.removable) return "leave";
  return state.removeOld ? "remove" : "leave";
};

/** Apply automatic fills only to fields the user has left untouched. */
export function mergeArchiveFields<T extends Record<string, string>>(
  current: T, incoming: Partial<T>, edited: ReadonlySet<keyof T>,
): T {
  const merged = { ...current };
  for (const key of Object.keys(incoming) as Array<keyof T>) {
    const value = incoming[key];
    if (!edited.has(key) && value) merged[key] = value;
  }
  return merged;
}

/** Invalidate in-flight responses immediately, including during the debounce. */
export function createInstallPreview<T, R>(
  request: (input: T) => Promise<R>,
  apply: (result: R) => void,
  onError: (error: unknown) => void,
  delay = 250,
) {
  let generation = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const cancel = () => {
    generation++;
    clearTimeout(timer);
    timer = undefined;
  };
  return {
    cancel,
    schedule(input: T) {
      cancel();
      const id = generation;
      timer = setTimeout(async () => {
        timer = undefined;
        try {
          const result = await request(input);
          if (id === generation) apply(result);
        } catch (error) {
          if (id === generation) onError(error);
        }
      }, delay);
    },
  };
}

/** Preserve the user's disk choice when later inspections suggest a folder. */
export function preselectLibraryFolder(current: string, suggested: string | undefined, edited: boolean): string {
  return edited ? current : suggested || current;
}

/** The free space line of a library folder in Settings. `pending`: its answer can still come. */
export function folderSpaceText(folder: { available: boolean; free_bytes: number | null } | undefined, pending: boolean): string {
  if (!folder) return pending ? "Checking free space…" : "Free space unknown";
  return folder.available && folder.free_bytes !== null ? formatLibraryFreeSpace(folder.free_bytes) : "Free space unknown";
}

export function formatLibraryFreeSpace(bytes: number | null): string {
  if (bytes === null) return "Unavailable";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  const power = Math.min(4, Math.floor(Math.log(Math.max(1, bytes)) / Math.log(1024)));
  return `${(bytes / 1024 ** power).toFixed(1)} ${units[power]} free`;
}
