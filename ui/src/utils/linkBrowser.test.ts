// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  buildLinkBrowserOptions,
  missingBrowserLabel,
  privateWindowAvailability,
  systemDefaultBrowserLabel,
  type LinkBrowserItem,
} from "./linkBrowser.ts";

const BROWSERS: LinkBrowserItem[] = [
  { id: "librewolf.desktop", name: "LibreWolf", supports_private: true },
  { id: "vivaldi-stable.desktop", name: "Vivaldi", supports_private: true },
  { id: "epiphany.desktop", name: "GNOME Web", supports_private: false },
];

describe("linkBrowser helpers", () => {
  it("formats system default and missing browser labels", () => {
    assert.equal(systemDefaultBrowserLabel("LibreWolf"), "System default (LibreWolf)");
    assert.equal(systemDefaultBrowserLabel(""), "System default");
    assert.equal(missingBrowserLabel("zen.desktop", "Zen"), "Zen (not installed)");
    assert.equal(missingBrowserLabel("zen.desktop", ""), "zen.desktop (not installed)");
  });

  it("builds options with system default, missing saved browser and installed list", () => {
    const withInstalled = buildLinkBrowserOptions(BROWSERS, "LibreWolf", "vivaldi-stable.desktop", "Vivaldi");
    assert.deepEqual(
      withInstalled.map((opt) => [opt.value, opt.label, opt.missing]),
      [
        ["", "System default (LibreWolf)", false],
        ["librewolf.desktop", "LibreWolf", false],
        ["vivaldi-stable.desktop", "Vivaldi", false],
        ["epiphany.desktop", "GNOME Web", false],
      ],
    );

    const withMissing = buildLinkBrowserOptions(BROWSERS, "LibreWolf", "zen.desktop", "Zen Browser");
    assert.deepEqual(
      withMissing.map((opt) => [opt.value, opt.label, opt.missing]),
      [
        ["", "System default (LibreWolf)", false],
        ["zen.desktop", "Zen Browser (not installed)", true],
        ["librewolf.desktop", "LibreWolf", false],
        ["vivaldi-stable.desktop", "Vivaldi", false],
        ["epiphany.desktop", "GNOME Web", false],
      ],
    );

    const beforeLoad = buildLinkBrowserOptions([], "", "zen.desktop", "Zen Browser", false);
    assert.deepEqual(
      beforeLoad.map((opt) => [opt.value, opt.label, opt.missing]),
      [
        ["", "System default", false],
        ["zen.desktop", "Zen Browser", false],
      ],
    );
  });

  it("computes private window availability for chosen and system default browsers", () => {
    // Chosen browser supports private
    assert.deepEqual(
      privateWindowAvailability("vivaldi-stable.desktop", BROWSERS, "librewolf.desktop", "LibreWolf"),
      { available: true, reason: "" },
    );

    // Chosen browser has no private mode
    assert.deepEqual(
      privateWindowAvailability("epiphany.desktop", BROWSERS, "librewolf.desktop", "LibreWolf"),
      { available: false, reason: "GNOME Web has no private window option." },
    );

    // Chosen browser is missing
    assert.deepEqual(
      privateWindowAvailability("zen.desktop", BROWSERS, "librewolf.desktop", "LibreWolf", "Zen"),
      { available: false, reason: "Zen is not installed. Choose another browser above." },
    );

    // System default supports private
    assert.deepEqual(
      privateWindowAvailability("", BROWSERS, "librewolf.desktop", "LibreWolf"),
      { available: true, reason: "" },
    );

    // System default has no private mode
    assert.deepEqual(
      privateWindowAvailability("", BROWSERS, "epiphany.desktop", "GNOME Web"),
      { available: false, reason: "GNOME Web has no private window option." },
    );

    // System default could not be identified
    const unknownDefault = privateWindowAvailability("", BROWSERS, "", "");
    assert.equal(unknownDefault.available, false);
    assert.match(unknownDefault.reason, /Choose a browser/);
  });
});
