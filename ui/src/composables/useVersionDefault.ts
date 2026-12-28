// SPDX-License-Identifier: GPL-3.0-or-later
import { ref } from "vue";
import { t } from "../i18n/index.ts";
import { api, type LaunchTarget, type LaunchTargetVersionKind, type MakeVersionDefaultResponse } from "../services/api";
import { isPartLaunchTarget, launchTargetDisplayLabel } from "../utils/libraryGames";
import { notifyError, notifyUndo, type ToastAction } from "../utils/toast";
import { gamesStore } from "./useGamesStore";
import { useEventListener } from "./useEventListener";

const changed = "wlib-default-version-changed";
const makingDefaultTargetId = ref<number | null>(null);

/** What the two targets were before the swap: Undo sends it back. */
type PreviousDefault = { kind: LaunchTargetVersionKind; defaultLabel: string };

export interface MakeVersionDefaultOptions {
  action?: ToastAction | undefined;
}

export function useVersionDefault(onChange?: (gameId: number, result: MakeVersionDefaultResponse) => void) {
  if (onChange) {
    useEventListener(window, changed, (event) => {
      const { gameId, result } = (event as CustomEvent<{ gameId: number; result: MakeVersionDefaultResponse }>).detail;
      onChange(gameId, result);
    });
  }
  return { makingDefaultTargetId, makeVersionTargetDefault };
}

async function makeVersionTargetDefault(
  target: LaunchTarget,
  previous: PreviousDefault | null = null,
  options?: MakeVersionDefaultOptions,
): Promise<void> {
  if (makingDefaultTargetId.value !== null) return;
  const gameId = target.game_id;
  makingDefaultTargetId.value = target.id;
  try {
    const result = await api.makeVersionDefault(gameId, target.id, previous);
    if (!result?.success) {
      notifyError(result?.error || t("game.version.could_not_change_the_default"));
      return;
    }
    const game = result.game;
    gamesStore.patch(gameId, {
      ...(typeof game?.exe_path === "string" ? { exe_path: game.exe_path } : {}),
      ...(typeof game?.version === "string" ? { version: game.version } : {}),
      ...(typeof game?.default_target_version === "string" ? { default_target_version: game.default_target_version } : {}),
      ...(typeof game?.default_target_label === "string" ? { default_target_label: game.default_target_label } : {}),
      ...(typeof game?.default_launch_mode === "string" ? { default_launch_mode: game.default_launch_mode } : {}),
      ...(game && "update_trial" in game ? { update_trial: game.update_trial ?? null } : {}),
      launch_targets: result.targets || [],
    });
    window.dispatchEvent(new CustomEvent(changed, { detail: { gameId, result } }));
    if (!previous) {
      const before: PreviousDefault = { kind: result.previous_kind ?? "", defaultLabel: result.previous_default_label ?? "" };
      notifyUndo(
        isPartLaunchTarget(target)
          ? t("game.version.play_now_starts", { launch_target_display: launchTargetDisplayLabel(target) })
          : t("game.version.default_version_switched", { launch_target_display: launchTargetDisplayLabel(target) }),
        () => makeVersionTargetDefault(target, before),
        options?.action ? { action: options.action } : {},
      );
    }
  } catch (error) {
    notifyError(t("game.version.default_failed", { reason: String(error) }));
  } finally {
    makingDefaultTargetId.value = null;
  }
}
