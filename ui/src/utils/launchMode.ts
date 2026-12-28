// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from "../i18n/index.ts";

export const DEFAULT_LAUNCH_MODE = "auto";

export const LAUNCH_MODE_OPTIONS = [
  { value: "auto", label: t("game.launch_mode.auto_detect") },
  { value: "native", label: t("game.launch_mode.linux_native") },
  { value: "wine_proton", label: "Wine / Proton" },
  { value: "rpgmaker_linux", label: t("game.launch_mode.rpgmaker_linux_runner") },
  { value: "custom", label: t("game.launch_mode.custom_command") },
] as const;

export type LaunchMode = (typeof LAUNCH_MODE_OPTIONS)[number]["value"];

export const normalizeLaunchMode = (value: unknown): LaunchMode => {
  return value === "native" ||
    value === "wine_proton" ||
    value === "rpgmaker_linux" || value === "custom"
    ? value
    : DEFAULT_LAUNCH_MODE;
};

/** A launch target's own mode. "" follows the game; a custom command is for the whole game. */
export type TargetLaunchMode = "" | Exclude<LaunchMode, "custom">;

export const normalizeTargetLaunchMode = (value: unknown): TargetLaunchMode => {
  const mode = LAUNCH_MODE_OPTIONS.find((option) => option.value === value)?.value;
  return mode && mode !== "custom" ? mode : "";
};

export const launchModeLabel = (mode: LaunchMode): string =>
  LAUNCH_MODE_OPTIONS.find((option) => option.value === mode)?.label ?? mode;

/** The mode a target starts with. Own modes count only on Linux (core/database.py target_launch_mode). */
export const effectiveLaunchMode = (gameMode: unknown, ownMode: unknown, platform: string): LaunchMode =>
  (platform === "linux" && normalizeTargetLaunchMode(ownMode)) || normalizeLaunchMode(gameMode);

export const usesWineProtonControls = (value: unknown): boolean => {
  const mode = normalizeLaunchMode(value);
  return mode === "auto" || mode === "wine_proton";
};

const NATIVE_EXTENSIONS = [".sh", ".jar", ".html", ".htm", ".swf"];

// Mirrors launcher.execute_host_native for the cases decidable by extension alone.
export const isClearlyNativeTarget = (path: string): boolean => {
  const lower = (path || "").trim().toLowerCase();
  return NATIVE_EXTENSIONS.some((ext) => lower.endsWith(ext));
};

export interface LaunchModeCapabilities {
  launch_modes: readonly LaunchMode[];
  rpgmaker_linux: boolean;
}

export interface LaunchRuntimeOverrideInput {
  wineProtonSupported: boolean;
  usesWineProtonRuntime: boolean;
  useCustomPrefix: boolean;
  customPrefix: string;
  protonVersion: string;
  storedCustomPrefix: string;
  storedProtonVersion: string;
}

export interface LaunchRuntimeOverrides {
  custom_prefix: string;
  proton_version: string;
}

export const resolveLaunchRuntimeOverrides = (
  input: LaunchRuntimeOverrideInput,
): LaunchRuntimeOverrides => {
  if (!input.wineProtonSupported) {
    return {
      custom_prefix: input.storedCustomPrefix,
      proton_version: input.storedProtonVersion,
    };
  }
  if (!input.usesWineProtonRuntime) {
    return { custom_prefix: "", proton_version: "" };
  }
  return {
    custom_prefix: input.useCustomPrefix ? input.customPrefix : "",
    proton_version: input.protonVersion,
  };
};

export interface AutoWineControlsVisibility {
  showWineControls: boolean;
  showRtpInstaller: boolean;
}

/** An executable of the game with the mode it starts with. */
export interface WineControlsTarget {
  path: string;
  launchMode: LaunchMode;
}

/** Shown when at least one target can start with Wine or Proton. */
export const getAutoWineControlsVisibility = (input: {
  wineProtonSupported: boolean;
  /** The default target first. */
  targets: readonly WineControlsTarget[];
  /** Auto detect starts the default target with the runner. */
  resolvedToRpgmakerLinux: boolean;
  /** The game is an RPG Maker game: only those use RPG Maker runtime files (RTP). */
  rpgMaker: boolean;
}): AutoWineControlsVisibility => {
  const wineTargets = input.targets.filter(
    ({ path, launchMode }) =>
      launchMode === "wine_proton" || (launchMode === "auto" && !isClearlyNativeTarget(path)),
  );
  if (!input.wineProtonSupported || wineTargets.length === 0) {
    return { showWineControls: false, showRtpInstaller: false };
  }
  return {
    showWineControls: true,
    showRtpInstaller:
      input.rpgMaker &&
      !(input.resolvedToRpgmakerLinux && wineTargets.every((target) => target.launchMode === "auto")),
  };
};

export const getLaunchModeOptions = (
  capabilities: LaunchModeCapabilities,
  rpgmakerLinuxRunnerAvailable: boolean,
  currentMode?: unknown,
  autoResolvedToRpgmakerLinux = false,
) => {
  const current = normalizeLaunchMode(currentMode);
  const supported = new Set(capabilities.launch_modes);
  return LAUNCH_MODE_OPTIONS.filter((option) => {
    if (option.value === current && !supported.has(option.value)) return true;
    if (!supported.has(option.value)) return false;
    return (
      option.value !== "rpgmaker_linux" ||
      (capabilities.rpgmaker_linux && rpgmakerLinuxRunnerAvailable)
    );
  }).map((option) => ({
    ...option,
    label:
      option.value === current && !supported.has(option.value)
        ? t("game.launch_mode.unavailable_on_this_platform", { option: option.label })
        : option.value === "auto" && autoResolvedToRpgmakerLinux
          ? t("game.launch_mode.auto_detect_rpgmaker_linux_runner")
          : option.label,
  }));
};

/** The choices of one launch target. The runner stays listed for a target that is set to it. */
export const getTargetLaunchModeOptions = (
  capabilities: LaunchModeCapabilities,
  rpgmakerLinuxRunnerAvailable: boolean,
  gameMode: unknown,
  ownMode: unknown,
): { value: TargetLaunchMode; label: string }[] => {
  const own = normalizeTargetLaunchMode(ownMode);
  const available = getLaunchModeOptions(capabilities, rpgmakerLinuxRunnerAvailable).map((option) => option.value);
  return [
    { value: "", label: t("game.launch_mode.same_as_game", { mode: launchModeLabel(normalizeLaunchMode(gameMode)) }) },
    ...LAUNCH_MODE_OPTIONS.flatMap(({ value, label }) => {
      if (value === "custom" || (value !== own && !available.includes(value))) return [];
      return [{ value, label: available.includes(value) ? label : t("game.launch_mode.not_available", { label }) }];
    }),
  ];
};

const LAUNCH_MODE_HELP: Record<LaunchMode, string> = {
  auto: t("game.launch_mode.auto_detect_picks_how"),
  native: t("game.launch_mode.linux_native_runs_a_linux"),
  wine_proton: t("game.launch_mode.wine_proton_runs_a_windows"),
  rpgmaker_linux: t("game.launch_mode.rpgmaker_linux_runner_runs"),
  custom: t("game.launch_mode.custom_command_runs_your_command"),
};

/** One sentence for each launch mode the select offers, in the select's order. */
export const launchModeHelp = (options: readonly { value: LaunchMode }[]): string =>
  options.map((option) => LAUNCH_MODE_HELP[option.value]).join(" ");

/** An example for the command-line arguments field; `gamemoderun` exists only on Linux. */
export const commandLineArgsPlaceholder = (mode: LaunchMode, platform: string): string => {
  if (mode === "custom") return t("game.launch_tab.example_custom_command");
  return platform === "windows" ? t("game.launch_tab.example_arguments") : t("game.launch_tab.e_g_gamemoderun_command_fullscreen");
};
