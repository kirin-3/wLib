// SPDX-License-Identifier: GPL-3.0-or-later
// The built-in player's video dialog: state, texts, and the conversion status poll.
import { t, tCountPlain } from "../i18n/index.ts";
import type { FfmpegInfo, WebMediaStatus } from "../services/api.ts";
import type { ToastType } from "./toast.ts";

export const WEB_MEDIA_UNSUPPORTED = "web_media_unsupported";
export const WEB_MEDIA_CONVERTING = "web_media_converting";
export const WEB_MEDIA_POLL_MS = 500;

/** "choices": the three actions (with the ffmpeg hint when it cannot convert); "confirm": the "cannot be undone" step. */
export type WebMediaStep = "choices" | "confirm" | "progress";

export const initialStep = (code: string): WebMediaStep => (code === WEB_MEDIA_CONVERTING ? "progress" : "choices");

export const canConvert = (info: FfmpegInfo | null | undefined): boolean => Boolean(info?.available);

/** Why "Convert videos" is not available, or "". */
export const ffmpegProblem = (info: FfmpegInfo | null | undefined): string => {
  if (!info || info.available) return "";
  if (info.reason === "no_video_encoder") return t("tools.videos.no_video_encoder");
  if (info.reason === "no_audio_encoder") return t("tools.videos.no_audio_encoder");
  return t("tools.videos.needs_ffmpeg");
};

/** How to install ffmpeg here: a short note and the command to copy ("" when unknown). */
export const ffmpegInstallHint = (info: FfmpegInfo | null | undefined): { note: string; command: string } => {
  const install = info?.install;
  if (!install) return { note: t("tools.videos.install_ffmpeg"), command: "" };
  if (install.platform === "windows") return { note: t("tools.videos.install_windows"), command: install.command };
  if (install.package_manager === "nixos") return { note: t("tools.videos.install_nixos"), command: install.command };
  if (!install.command) {
    return {
      note: install.host
        ? t("tools.videos.install_package_host")
        : t("tools.videos.install_package"),
      command: "",
    };
  }
  return {
    note: install.host ? t("tools.videos.install_command_host") : t("tools.videos.install_command"),
    command: install.command,
  };
};

export const unsupportedText = (count: number): string =>
  tCountPlain("tools.videos.cannot_play", count);

export const progressText = (status: WebMediaStatus | null | undefined): string => {
  if (!status || !status.total) return t("tools.videos.checking");
  return t("tools.videos.progress", { done: status.done, total: status.total });
};

export const progressPercent = (status: WebMediaStatus | null | undefined): number =>
  status && status.total ? Math.min(100, Math.round((status.done / status.total) * 100)) : 0;

/** The end notification for a finished job. */
export const summaryText = (status: WebMediaStatus): { text: string; type: ToastType } => {
  const result = status.failed
    ? tCountPlain("tools.videos.converted_some", status.converted, { failed: status.failed })
    : tCountPlain("tools.videos.converted", status.converted);
  if (status.error) return { text: `${status.error} ${result}`, type: "error" };
  if (status.cancelled) return { text: `${t("tools.videos.stopped")} ${result}`, type: "info" };
  return { text: result, type: status.failed ? "error" : "success" };
};

export interface WebMediaWatcherDeps {
  getStatus: (gameId: number) => Promise<WebMediaStatus>;
  onUpdate: (gameId: number, status: WebMediaStatus) => void;
  onFinish: (gameId: number, status: WebMediaStatus) => void;
  intervalMs?: number;
}

/** Polls each watched game's job until it ends, also when no dialog is open. */
export function createWebMediaWatcher(deps: WebMediaWatcherDeps) {
  const timers = new Map<number, ReturnType<typeof setTimeout>>();
  const interval = deps.intervalMs ?? WEB_MEDIA_POLL_MS;

  const poll = async (gameId: number): Promise<void> => {
    timers.delete(gameId);
    let status: WebMediaStatus | null = null;
    try {
      status = await deps.getStatus(gameId);
    } catch (error) {
      console.error("Video conversion status failed", error);
    }
    if (status && status.success !== false) {
      deps.onUpdate(gameId, status);
      if (!status.running) {
        if (status.finished) deps.onFinish(gameId, status);
        return;
      }
    }
    if (!stopped.has(gameId)) timers.set(gameId, setTimeout(() => void poll(gameId), interval));
  };

  const stopped = new Set<number>();
  return {
    /** Start polling a game now (no-op while it is already polled). */
    watch(gameId: number): void {
      stopped.delete(gameId);
      const pending = timers.get(gameId);
      if (pending !== undefined) clearTimeout(pending);
      void poll(gameId);
    },
    stop(gameId: number): void {
      stopped.add(gameId);
      const pending = timers.get(gameId);
      if (pending !== undefined) clearTimeout(pending);
      timers.delete(gameId);
    },
    watching: (gameId: number): boolean => timers.has(gameId),
  };
}
