// SPDX-License-Identifier: GPL-3.0-or-later
import { versionFromNotesPath, type BundledReleaseNotes } from "./releaseNotes";

// release-notes/<version>.md from the repo root, bundled into the build so
// installed and older versions show offline. Loaded only when needed.
const loaders = import.meta.glob<string>("@release-notes/*.md", {
  query: "?raw",
  import: "default",
});

/** Versions that have a bundled notes file; no file is loaded. */
export const bundledNoteVersions = (): string[] => Object.keys(loaders).map(versionFromNotesPath);

export const loadBundledReleaseNotes = async (): Promise<BundledReleaseNotes[]> =>
  Promise.all(
    Object.entries(loaders).map(async ([path, load]) => ({
      version: versionFromNotesPath(path),
      raw: await load(),
    })),
  );
