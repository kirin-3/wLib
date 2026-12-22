// SPDX-License-Identifier: GPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";

import {
  LAUNCH_MODE_OPTIONS,
  commandLineArgsPlaceholder,
  getAutoWineControlsVisibility,
  getLaunchModeOptions,
  isClearlyNativeTarget,
  launchModeHelp,
  normalizeLaunchMode,
  resolveLaunchRuntimeOverrides,
  usesWineProtonControls,
} from "./launchMode.ts";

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
  const resolved = getAutoWineControlsVisibility({
    wineProtonSupported: true,
    launchMode: "auto",
    targets: ["/games/mv/Game.exe"],
    resolvedToRpgmakerLinux: true,
    rpgMaker: true,
  });
  assert.deepEqual(resolved, { showWineControls: true, showRtpInstaller: false });

  const wineDefault = getAutoWineControlsVisibility({
    wineProtonSupported: true,
    launchMode: "auto",
    targets: ["/games/mv/Game.exe"],
    resolvedToRpgmakerLinux: false,
    rpgMaker: true,
  });
  assert.deepEqual(wineDefault, { showWineControls: true, showRtpInstaller: true });

  const explicitWine = getAutoWineControlsVisibility({
    wineProtonSupported: true,
    launchMode: "wine_proton",
    targets: ["/games/mv/Game.exe"],
    resolvedToRpgmakerLinux: true,
    rpgMaker: true,
  });
  assert.deepEqual(explicitWine, { showWineControls: true, showRtpInstaller: true });

  const nativeAuto = getAutoWineControlsVisibility({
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
    getAutoWineControlsVisibility({ ...base, launchMode: "wine_proton", rpgMaker: false }),
    { showWineControls: true, showRtpInstaller: false },
  );
  assert.deepEqual(
    getAutoWineControlsVisibility({ ...base, launchMode: "auto", rpgMaker: false }),
    { showWineControls: true, showRtpInstaller: false },
  );
  assert.deepEqual(
    getAutoWineControlsVisibility({ ...base, launchMode: "wine_proton", rpgMaker: true }),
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
