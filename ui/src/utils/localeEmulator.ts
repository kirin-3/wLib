// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from '../i18n/index.ts';
import type { ApiBasicResponse, LocaleEmulatorStatus } from '../services/api';

export const LOCALE_EMULATOR_RELEASES_URL = 'https://github.com/xupefei/Locale-Emulator/releases';
export const WINDOWS_TOOLS_ROUTE = '/settings#windows-tools';

export const localeEmulatorStatusMessage = (status: LocaleEmulatorStatus | null): string => {
  if (!status) return t('settings.locale_emulator.checking_locale_emulator');
  if (status.status === 'ready') return t('settings.locale_emulator.detected', { path: status.path });
  return t('settings.locale_emulator.not_detected', { reason: status.reason });
};

/**
 * The per-game Japanese locale toggle. On Windows it needs Locale Emulator:
 * while it is missing the toggle cannot be turned on, but a game that already
 * has it on (for example from a Linux device) can still turn it off.
 */
export const japaneseLocaleSwitchState = (
  platform: string,
  status: LocaleEmulatorStatus | null,
  enabled: boolean,
) => {
  if (platform !== 'windows') {
    return { label: t('settings.locale_emulator.run_with_japanese_locale'), disabled: false, needsSettings: false, note: '' };
  }
  const ready = status?.status === 'ready';
  return {
    label: t('settings.locale_emulator.run_with_locale_emulator'),
    disabled: !ready && !enabled,
    needsSettings: status !== null && !ready,
    note: status === null ? t('settings.locale_emulator.checking_locale_emulator')
      : ready ? t('settings.locale_emulator.starts_the_game')
      : t('settings.locale_emulator.locale_emulator_is_not_detected'),
  };
};

export const localeEmulatorLaunchError = (code: string | undefined, message: string | undefined) => {
  if (code !== 'locale_emulator_missing') return null;
  return {
    message: message || t('settings.locale_emulator.locale_emulator_is_not_set'),
    action: t('settings.locale_emulator.open_locale_emulator_settings'),
    route: WINDOWS_TOOLS_ROUTE,
  };
};

export interface LocaleEmulatorPathDeps {
  saveSettings: (payload: { locale_emulator_path: string }) => Promise<ApiBasicResponse>;
  recheck: () => Promise<LocaleEmulatorStatus>;
}

/** Save the LEProc.exe path, then look for Locale Emulator again. */
export const saveLocaleEmulatorPath = async (
  deps: LocaleEmulatorPathDeps,
  path: string,
): Promise<{ ok: true; status: LocaleEmulatorStatus } | { ok: false; error: string }> => {
  const result = await deps.saveSettings({ locale_emulator_path: path });
  if (!result.success) return { ok: false, error: result.error || t('settings.locale_emulator.could_not_save_the_locale') };
  return { ok: true, status: await deps.recheck() };
};
