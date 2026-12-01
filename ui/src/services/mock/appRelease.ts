// SPDX-License-Identifier: GPL-3.0-or-later
import type { AppReleaseNotes, AppUpdateResponse, AppVersionResponse } from "../api";
import { mockReleaseUpdateFields } from "./appUpdate";

/**
 * Mock cases for UI checks:
 * - "wlib-mock-app-version" = "1.0.0": the running app version (default "", as
 *   a browser has no app version).
 * - "wlib-mock-app-release" = "newer": GitHub has 1.2.0 and 1.1.0 with notes;
 *   "patch": only a newer 1.0.1 without notes; "current": the running version
 *   is the newest; anything else: the check fails as it does in a browser.
 */
export const mockAppVersion = (): AppVersionResponse => {
  const version = (localStorage.getItem("wlib-mock-app-version") || "").trim().replace(/^v/, "");
  return { version: version ? `v${version}` : "" };
};

const RELEASE_URL = "https://github.com/kirin-3/wLib/releases/tag/";

const MOCK_NEWER_RELEASES: AppReleaseNotes[] = [
  {
    version: "v1.2.0",
    date: "2027-01-20",
    url: `${RELEASE_URL}v1.2.0`,
    notes: [
      "## New",
      "",
      "### Collections sidebar",
      "- Pin your **collections** to the sidebar and open them with one click.",
      "- Read more in the [user guide](https://github.com/kirin-3/wLib/wiki).",
      "",
      "## Fixes",
      "- **Sync:** large libraries upload faster.",
      "- The `Game_v0.5` folder name gives the correct version.",
      "",
      "## Updating",
      "- Your library carries over as is.",
    ].join("\n"),
  },
  {
    version: "v1.1.0",
    date: "2027-01-05",
    url: `${RELEASE_URL}v1.1.0`,
    notes: [
      "## New",
      "",
      "### What's new page",
      "- See the release notes of every version in the app.",
      "",
      "## Performance",
      "- The library opens **twice as fast**.",
    ].join("\n"),
  },
];

export const mockCheckAppUpdates = (): AppUpdateResponse => {
  const mode = localStorage.getItem("wlib-mock-app-release");
  const current = mockAppVersion().version || "v1.0.0";
  if (mode === "newer") {
    const newest = MOCK_NEWER_RELEASES[0];
    return {
      success: true,
      version: newest?.version ?? current,
      current_version: current,
      notes: newest?.notes ?? "",
      newer_releases: MOCK_NEWER_RELEASES,
      url: newest?.url ?? "",
      assets: [],
      ...mockReleaseUpdateFields(),
    };
  }
  if (mode === "patch") {
    return {
      success: true,
      version: "v1.0.1",
      current_version: current,
      notes: "",
      newer_releases: [],
      url: `${RELEASE_URL}v1.0.1`,
      assets: [],
      ...mockReleaseUpdateFields(),
    };
  }
  if (mode === "current") {
    return {
      success: true,
      version: current,
      current_version: current,
      notes: "",
      newer_releases: [],
      url: `${RELEASE_URL}${current}`,
      assets: [],
    };
  }
  return { success: false, error: "Release checks require the desktop app runtime." };
};
