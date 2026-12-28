// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from '../i18n/index.ts';
import type { SandboxStatus } from '../services/api';
import type { WebPlayer } from './webPlayer';

export const sandboxStatusMessage = (status: SandboxStatus | null): string => {
  if (!status) return t('game.sandbox.checking_sandbox_tool');
  if (status.status === 'ready') return status.version ? t('game.sandbox.ready', { path: status.path, version: status.version }) : t('game.sandbox.ready_at', { path: status.path });
  if (status.status === 'missing') return t('game.sandbox.not_installed', { reason: status.reason });
  return t('game.sandbox.unusable', { reason: status.reason });
};

export const sandboxSwitchState = (player: WebPlayer, status: SandboxStatus | null) => {
  const browser = player === 'browser';
  return {
    disabled: browser,
    needsSettings: !browser && status !== null && status.status !== 'ready',
    note: browser ? t('game.sandbox.games_that_open')
      : status === null ? t('game.sandbox.checking_sandbox_tool')
      : status.status !== 'ready' ? t('game.sandbox.sandbox_tool_not_installed')
      : t('game.sandbox.each_game_has_separate_sandbox'),
  };
};

export const networkSwitchState = (player: WebPlayer, platform: string, sandboxEnabled: boolean, blockNetwork: boolean) => {
  if (player === 'browser') return { disabled: true, note: t('game.sandbox.games_that_open_in_your_system') };
  if (platform === 'windows' && !sandboxEnabled) return { disabled: !blockNetwork, note: t('game.sandbox.no_internet_needs_run') };
  return { disabled: false, note: t('game.sandbox.in_game_online_features_including') };
};

export const networkDefaultSwitchState = (platform: string, sandboxNewGames: boolean, blockNetworkNewGames: boolean) => {
  if (platform === 'windows' && !sandboxNewGames) {
    return { disabled: !blockNetworkNewGames, help: t('game.sandbox.network_default_switch_state.help') };
  }
  return {
    disabled: false,
    help: platform === 'linux'
      ? t('game.sandbox.network_default_switch_state.games_you_add_from_now')
      : t('game.sandbox.network_default_switch_state.games_you_add_from_now_on_start'),
  };
};

const SANDBOX_SETTINGS_CODES = ['sandbox_missing', 'sandbox_unusable', 'network_block_unavailable', 'network_block_needs_sandbox', 'proton_missing_offline'];
const SANDBOX_INFO_CODES = ['prefix_in_use', 'rpgmaker_cicpoffs_sandbox', 'rpgmaker_mkxpz_sandbox'];

export const sandboxLaunchError = (code: string | undefined, message: string | undefined) => {
  if (!code || (!SANDBOX_SETTINGS_CODES.includes(code) && !SANDBOX_INFO_CODES.includes(code))) return null;
  return { message: message || t('game.sandbox.game_could_not_be_launched'), openSettings: SANDBOX_SETTINGS_CODES.includes(code) };
};
