// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from "../i18n/index.ts";
import type { BepInExBuild, UnityToolsState } from "../services/api";

export const unityActions = (state: UnityToolsState, selected: BepInExBuild | null, busy: boolean) => {
  let reason = "";
  if (state.platform === "linux") reason = t("tools.unity.not_on_linux");
  else if (!state.build.backend) reason = t("tools.unity.no_backend");
  else if (!state.build.arch) reason = t("tools.unity.no_architecture");
  else if (!selected) reason = t("tools.unity.choose_version");
  return {
    install: { enabled: !busy && !reason, message: reason },
    // The card shows these two only when there is something to uninstall or restore.
    uninstall: !busy && state.platform === "windows" && !!state.installed,
    restore: !busy && state.platform === "windows" && state.has_backup,
  };
};

export const switchWarning = (state: UnityToolsState, selected: BepInExBuild | null): string =>
  state.installed && selected && (state.installed.major !== selected.major || state.installed.backend !== selected.backend)
    ? t("tools.unity.switch_warning") : "";

export const unityWarnings = (state: UnityToolsState): string[] => state.build.backend === "il2cpp"
  ? [t("tools.unity.il2cpp_slow"), ...(!state.unity_libs ? [t("tools.unity.no_base_libraries")] : [])]
  : [];

const BACKEND_LABELS: Record<string, string> = {
  mono: t("tools.unity.backend_mono"),
  il2cpp: t("tools.unity.backend_il2cpp"),
};

/** The scripting backend with a short plain explanation; "Unknown" when not detected. */
export const unityBackendLabel = (backend: string | null | undefined): string =>
  backend ? BACKEND_LABELS[backend.toLowerCase()] ?? backend : t("game.overview.unknown");
