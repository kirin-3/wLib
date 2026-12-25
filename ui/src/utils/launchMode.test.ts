// SPDX-License-Identifier: GPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";

import {
  LAUNCH_MODE_OPTIONS,
  commandLineArgsPlaceholder,
  effectiveLaunchMode,
  getAutoWineControlsVisibility,
  getLaunchModeOptions,
  getTargetLaunchModeOptions,
  isClearlyNativeTarget,
  launchModeHelp,
  normalizeLaunchMode,
  normalizeTargetLaunchMode,
  resolveLaunchRuntimeOverrides,
  usesWineProtonControls,
} from "./launchMode.ts";
import type { LaunchMode } from "./launchMode.ts";

/** The visibility for a game mode and its targets: a path, or a path with its own mode. */
const visibility = (input: {
  wineProtonSupported: boolean;
  launchMode: LaunchMode;
  targets: (string | [path: string, ownMode: string])[];
  resolvedToRpgmakerLinux: boolean;
  rpgMaker: boolean;
}) => {
  const { launchMode, targets, ...rest } = input;
  return getAutoWineControlsVisibility({
    ...rest,
    targets: targets.map((target) => {
      const [path, own] = typeof target === "string" ? [target, ""] : target;
      return { path, launchMode: effectiveLaunchMode(launchMode, own, "linux") };
    }),
  });
};

test("only unambiguous host-native extensions count as clearly native", () => {
  for (const path of ["a/game.sh", "g.jar", "i.html", "i.htm", "G.SH", "  game.sh \n", "flash/game.swf", "G.SWF"])
    assert.equal(isClearlyNativeTarget(path), true, path);
  for (const path of ["Game.exe", "run.bat", "game.x86_64", "game", "", null as unknown as string, undefined as unknown as string])
    assert.equal(isClearlyNativeTarget(path), false, String(path));
});

test("launch mode options include user-facing runtime choices", () => {
  assert.deepEqual(
    LAUNCH_MODE_OPTIONS.map((option) => option.value),
    ["auto", "native", "wine_proton", "rpgmaker_linux", "custom"],
  );
});

test("normalizeLaunchMode defaults unsupported values to auto", () => {
  assert.equal(normalizeLaunchMode("native"), "native");
  assert.equal(normalizeLaunchMode("wine_proton"), "wine_proton");
  assert.equal(normalizeLaunchMode("rpgmaker_linux"), "rpgmaker_linux");
  assert.equal(normalizeLaunchMode("custom"), "custom");
  assert.equal(normalizeLaunchMode(""), "auto");
  assert.equal(normalizeLaunchMode("unknown"), "auto");
  assert.equal(normalizeLaunchMode(null), "auto");
});

test("host-native modes hide Wine and Proton controls", () => {
  assert.equal(usesWineProtonControls("native"), false);
  assert.equal(usesWineProtonControls("rpgmaker_linux"), false);
  assert.equal(usesWineProtonControls("custom"), false);
  assert.equal(usesWineProtonControls("auto"), true);
  assert.equal(usesWineProtonControls("wine_proton"), true);
  assert.equal(usesWineProtonControls("unsupported"), true);
});

test("Windows only offers auto detect", () => {
  const options = getLaunchModeOptions(
    { launch_modes: ["auto"], rpgmaker_linux: false },
    false,
  );

  assert.deepEqual(options.map((option) => option.value), ["auto"]);
});

test("an imported unsupported mode remains visible and unavailable", () => {
  const options = getLaunchModeOptions(
    { launch_modes: ["auto"], rpgmaker_linux: false },
    false,
    "wine_proton",
  );

  assert.deepEqual(options.map((option) => option.value), ["auto", "wine_proton"]);
  assert.match(options[1]?.label ?? "", /Unavailable on this platform/);
});

test("Linux runner mode requires an available runner", () => {
  const capabilities = {
    launch_modes: ["auto", "native", "wine_proton", "rpgmaker_linux"] as const,
    rpgmaker_linux: true,
  };

  assert.equal(
    getLaunchModeOptions(capabilities, false).some(
      (option) => option.value === "rpgmaker_linux",
    ),
    false,
  );
  assert.equal(
    getLaunchModeOptions(capabilities, true).some(
      (option) => option.value === "rpgmaker_linux",
    ),
    true,
  );
});

test("custom prefix toggle gates only the prefix, preserving the runner", () => {
  const overrides = resolveLaunchRuntimeOverrides({
    wineProtonSupported: true,
    usesWineProtonRuntime: true,
    useCustomPrefix: false,
    customPrefix: "/new/prefix",
    protonVersion: "/new/proton",
    storedCustomPrefix: "/old/prefix",
    storedProtonVersion: "/old/proton",
  });

  assert.deepEqual(overrides, { custom_prefix: "", proton_version: "/new/proton" });
});

test("unsupported hosts preserve stored Wine and Proton overrides", () => {
  const overrides = resolveLaunchRuntimeOverrides({
    wineProtonSupported: false,
    usesWineProtonRuntime: false,
    useCustomPrefix: false,
    customPrefix: "",
    protonVersion: "",
    storedCustomPrefix: "/old/prefix",
    storedProtonVersion: "/old/proton",
  });

  assert.deepEqual(overrides, {
    custom_prefix: "/old/prefix",
    proton_version: "/old/proton",
  });
});

test("Auto detect resolved to the RPG Maker Linux runner hides only the RTP installer and labels the option", () => {
  const resolved = visibility({
    wineProtonSupported: true,
    launchMode: "auto",
    targets: ["/games/mv/Game.exe"],
    resolvedToRpgmakerLinux: true,
    rpgMaker: true,
  });
  assert.deepEqual(resolved, { showWineControls: true, showRtpInstaller: false });

  const wineDefault = visibility({
    wineProtonSupported: true,
    launchMode: "auto",
    targets: ["/games/mv/Game.exe"],
    resolvedToRpgmakerLinux: false,
    rpgMaker: true,
  });
  assert.deepEqual(wineDefault, { showWineControls: true, showRtpInstaller: true });

  const explicitWine = visibility({
    wineProtonSupported: true,
    launchMode: "wine_proton",
    targets: ["/games/mv/Game.exe"],
    resolvedToRpgmakerLinux: true,
    rpgMaker: true,
  });
  assert.deepEqual(explicitWine, { showWineControls: true, showRtpInstaller: true });

  const nativeAuto = visibility({
    wineProtonSupported: true,
    launchMode: "auto",
    targets: ["/games/renpy/game.sh"],
    resolvedToRpgmakerLinux: false,
    rpgMaker: true,
  });
  assert.deepEqual(nativeAuto, { showWineControls: false, showRtpInstaller: false });

  const options = getLaunchModeOptions(
    { launch_modes: ["auto", "native", "wine_proton", "rpgmaker_linux"], rpgmaker_linux: true },
    true,
    "auto",
    true,
  );
  assert.equal(options[0]?.label, "Auto detect → RPG Maker Linux runner");
});

test("the RTP installer shows only for RPG Maker games", () => {
  const base = { wineProtonSupported: true, targets: ["/games/x/Game.exe"], resolvedToRpgmakerLinux: false };
  // A Unity game under Wine keeps the Wine controls but has no RTP installer.
  assert.deepEqual(
    visibility({ ...base, launchMode: "wine_proton", rpgMaker: false }),
    { showWineControls: true, showRtpInstaller: false },
  );
  assert.deepEqual(
    visibility({ ...base, launchMode: "auto", rpgMaker: false }),
    { showWineControls: true, showRtpInstaller: false },
  );
  assert.deepEqual(
    visibility({ ...base, launchMode: "wine_proton", rpgMaker: true }),
    { showWineControls: true, showRtpInstaller: true },
  );
});

test("launch mode help names only the offered modes", () => {
  const linux = getLaunchModeOptions(
    { launch_modes: ["auto", "native", "wine_proton", "custom"], rpgmaker_linux: true },
    false,
  );
  const help = launchModeHelp(linux);
  assert.match(help, /^Auto detect/);
  assert.match(help, /Linux native/);
  assert.match(help, /Custom command/);
  assert.doesNotMatch(help, /RPGMaker Linux/);
  assert.equal(launchModeHelp([{ value: "auto" }]), "Auto detect picks how to run the game.");
});

test("the arguments example fits the platform and mode", () => {
  assert.match(commandLineArgsPlaceholder("auto", "linux"), /gamemoderun/);
  assert.doesNotMatch(commandLineArgsPlaceholder("auto", "windows"), /gamemoderun/);
  assert.match(commandLineArgsPlaceholder("custom", "linux"), /onscripter/);
});

const SHOWN = { showWineControls: true, showRtpInstaller: false };
const HIDDEN = { showWineControls: false, showRtpInstaller: false };
const plain = { wineProtonSupported: true, resolvedToRpgmakerLinux: false, rpgMaker: false };

test("games without own modes show the Wine controls as before", () => {
  const cases: [LaunchMode, string[], typeof SHOWN][] = [
    ["auto", ["game.sh"], HIDDEN],
    ["auto", ["game.swf"], HIDDEN],
    ["auto", ["Game.exe"], SHOWN],
    ["auto", ["game.sh", "Game.exe"], SHOWN],
    ["auto", ["game.x86_64"], SHOWN],
    ["auto", ["game"], SHOWN],
    ["auto", [""], SHOWN],
    ["wine_proton", ["game.sh"], SHOWN],
    ["native", ["Game.exe"], HIDDEN],
    ["rpgmaker_linux", ["Game.exe"], HIDDEN],
    ["custom", ["Game.exe"], HIDDEN],
  ];
  for (const [launchMode, targets, expected] of cases) {
    assert.deepEqual(visibility({ ...plain, launchMode, targets }), expected, `${launchMode} ${targets.join()}`);
  }
  assert.deepEqual(visibility({ ...plain, wineProtonSupported: false, launchMode: "auto", targets: ["Game.exe"] }), HIDDEN);
});

test("one target that can use Wine shows the Wine controls", () => {
  for (const launchMode of ["native", "custom", "rpgmaker_linux"] as const) {
    assert.deepEqual(visibility({ ...plain, launchMode, targets: ["game.sh", ["old/Game.exe", "wine_proton"]] }), SHOWN);
    assert.deepEqual(visibility({ ...plain, launchMode, targets: ["game.sh", ["old/Game.exe", "auto"]] }), SHOWN);
    assert.deepEqual(visibility({ ...plain, launchMode, targets: ["game.sh", ["old/game.sh", "auto"]] }), HIDDEN);
    assert.deepEqual(visibility({ ...plain, launchMode, targets: ["game.sh", ["old/Game.exe", "native"]] }), HIDDEN);
  }
  // A Windows version with a native mode needs none.
  assert.deepEqual(visibility({ ...plain, launchMode: "auto", targets: ["game.sh", ["Game.exe", "rpgmaker_linux"]] }), HIDDEN);
  assert.deepEqual(visibility({ ...plain, launchMode: "wine_proton", targets: [["Game.exe", "native"]] }), HIDDEN);
});

test("a Wine version keeps the RTP installer when the default uses the runner", () => {
  const game = { ...plain, rpgMaker: true, resolvedToRpgmakerLinux: true, launchMode: "auto" as const };
  assert.deepEqual(visibility({ ...game, targets: ["Game.exe", "old/Game.exe"] }), SHOWN);
  assert.deepEqual(
    visibility({ ...game, targets: ["Game.exe", ["old/Game.exe", "wine_proton"]] }),
    { showWineControls: true, showRtpInstaller: true },
  );
});

test("a target uses its own mode only on Linux", () => {
  assert.equal(effectiveLaunchMode("native", "wine_proton", "linux"), "wine_proton");
  assert.equal(effectiveLaunchMode("native", "auto", "linux"), "auto");
  assert.equal(effectiveLaunchMode("native", "", "linux"), "native");
  assert.equal(effectiveLaunchMode("custom", undefined, "linux"), "custom");
  assert.equal(effectiveLaunchMode("native", "custom", "linux"), "native");
  assert.equal(effectiveLaunchMode("auto", "wine_proton", "windows"), "auto");
  for (const bad of ["custom", "future", 5, null, undefined, ""]) assert.equal(normalizeTargetLaunchMode(bad), "");
});

test("a target can follow the game or have a mode of its own, never a custom command", () => {
  const linux = {
    launch_modes: ["auto", "native", "wine_proton", "rpgmaker_linux", "custom"] as const,
    rpgmaker_linux: true,
  };
  assert.deepEqual(getTargetLaunchModeOptions(linux, true, "custom", ""), [
    { value: "", label: "Same as game (Custom command)" },
    { value: "auto", label: "Auto detect" },
    { value: "native", label: "Linux native" },
    { value: "wine_proton", label: "Wine / Proton" },
    { value: "rpgmaker_linux", label: "RPG Maker Linux runner" },
  ]);
  const values = (own: string) => getTargetLaunchModeOptions(linux, false, "auto", own).map((option) => option.value);
  assert.deepEqual(values(""), ["", "auto", "native", "wine_proton"]);
  // The runner is gone, but this target is set to it: the select still shows its value.
  assert.deepEqual(values("rpgmaker_linux"), ["", "auto", "native", "wine_proton", "rpgmaker_linux"]);
  assert.equal(
    getTargetLaunchModeOptions(linux, false, "auto", "rpgmaker_linux").at(-1)?.label,
    "RPG Maker Linux runner (not available)",
  );
});
