// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from "../i18n/index.ts";
import type {
  RpgmakerLinuxRunnerStatus,
  RpgmakerRunnerInstallStatus,
} from "../services/api";
import { formatSize } from "./torrentDownloads.ts";

export interface RpgmakerRunnerUiState {
  showRunnerInstall: boolean;
  showRunnerMissingToolsNote: boolean;
  runnerMissingToolsReason: string;
  mkxpzInstalled: boolean;
  mkxpzPath: string;
  mkxpzStatusText: string;
  showMkxpzInstall: boolean;
  installing: boolean;
  installTarget: "runner" | "mkxpz" | "";
  installDisabled: boolean;
  stageText: string;
  errorText: string;
}


export const formatRpgmakerInstallStage = (
  installStatus: RpgmakerRunnerInstallStatus | null | undefined,
): string => {
  if (!installStatus || !installStatus.running) return "";
  const base = installStatus.stage || t("settings.rpgmaker_runner.installing");
  if (installStatus.total > 0 && installStatus.done > 0) {
    return `${base} (${formatSize(installStatus.done)} / ${formatSize(installStatus.total)})`;
  }
  return base;
};

export const getRpgmakerRunnerUiState = (
  status: RpgmakerLinuxRunnerStatus,
  installStatus: RpgmakerRunnerInstallStatus | null | undefined,
): RpgmakerRunnerUiState => {
  const supported = Boolean(status.installable?.supported);
  const canInstall = supported && Boolean(status.installable?.can_install);
  const mkxpzInstalled = Boolean(status.mkxpz?.installed);
  const mkxpzPath = status.mkxpz?.path || "";
  const installing = Boolean(installStatus?.running);

  return {
    showRunnerInstall: !status.available && canInstall,
    showRunnerMissingToolsNote: !status.available && supported && !canInstall,
    runnerMissingToolsReason: status.installable?.reason || "",
    mkxpzInstalled,
    mkxpzPath,
    mkxpzStatusText: mkxpzInstalled
      ? t("settings.rpgmaker_runner.installed", { mkxpz_path: mkxpzPath })
      : t("settings.rpgmaker_runner.optional_not_installed"),
    showMkxpzInstall: status.available && !mkxpzInstalled && supported,
    installing,
    installTarget: installStatus?.target || "",
    installDisabled: installing,
    stageText: formatRpgmakerInstallStage(installStatus),
    errorText: !installing && installStatus?.error ? installStatus.error : "",
  };
};
