// SPDX-License-Identifier: GPL-3.0-or-later
export const DEFAULT_LAUNCH_MODE = "auto";

export const LAUNCH_MODE_OPTIONS = [
  { value: "auto", label: "Auto Detect" },
  { value: "native", label: "Linux Native" },
  { value: "wine_proton", label: "Wine / Proton" },
  { value: "rpgmaker_linux", label: "RPGMaker Linux" },
  { value: "custom", label: "Custom Command" },
] as const;

export type LaunchMode = (typeof LAUNCH_MODE_OPTIONS)[number]["value"];

export const normalizeLaunchMode = (value: unknown): LaunchMode => {
  return value === "native" ||
    value === "wine_proton" ||
    value === "rpgmaker_linux" || value === "custom"
    ? value
    : DEFAULT_LAUNCH_MODE;
};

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

export const getAutoWineControlsVisibility = (input: {
  wineProtonSupported: boolean;
  launchMode: unknown;
  targets: readonly string[];
  resolvedToRpgmakerLinux: boolean;
  /** The game is an RPG Maker game: only those use RPG Maker runtime files (RTP). */
  rpgMaker: boolean;
}): AutoWineControlsVisibility => {
  if (!input.wineProtonSupported || !usesWineProtonControls(input.launchMode)) {
    return { showWineControls: false, showRtpInstaller: false };
  }
  const mode = normalizeLaunchMode(input.launchMode);
  if (
    mode === "auto" &&
    input.targets.length > 0 &&
    input.targets.every(isClearlyNativeTarget)
  ) {
    return { showWineControls: false, showRtpInstaller: false };
  }
  return {
    showWineControls: true,
    showRtpInstaller: input.rpgMaker && !(mode === "auto" && input.resolvedToRpgmakerLinux),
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
        ? `${option.label} (Unavailable on this platform)`
        : option.value === "auto" && autoResolvedToRpgmakerLinux
          ? "Auto Detect → RPGMaker Linux"
          : option.label,
  }));
};
