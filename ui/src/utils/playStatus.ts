// SPDX-License-Identifier: GPL-3.0-or-later
import type { Component } from "vue";
import { foldForSearch, pageLanguage, t, tEnglish, type TextName } from "../i18n/index.ts";
import {
  IconArchive,
  IconCalendarTime,
  IconCircleCheck,
  IconClockPause,
  IconDeviceGamepad2,
  IconForbid2,
  IconPlayerPause,
  IconTag,
} from "@tabler/icons-vue";

export const PLAY_STATUSES = [ // i18n-ignore: saved values
  "Not Started",
  "Plan to Play",
  "Playing",
  "Waiting For Update",
  "On Hold",
  "Completed",
  "Archived",
] as const;

export type PlayStatus = string;

export interface PlayStatusOption {
  value: PlayStatus;
  label: string;
  icon: Component;
  toneClass: string;
}

export const DEFAULT_PLAY_STATUS: PlayStatus = PLAY_STATUSES[0];

const CANONICAL_PLAY_STATUS_MAP: Record<string, PlayStatus> = PLAY_STATUSES.reduce(
  (acc, status) => {
    acc[status.toLowerCase()] = status;
    return acc;
  },
  {} as Record<string, PlayStatus>,
);

const LEGACY_PLAY_STATUS_MAP: Record<string, PlayStatus> = { // i18n-ignore: saved values
  completed: "Completed",
  in_progress: "Playing",
  replaying: "Playing",
  waiting_update: "Waiting For Update",
  // The play status "Abandoned" was renamed to "Archived".
  abandoned: "Archived",
};

const LEGACY_RECOVERABLE_PLAY_STATUSES = new Set<string>([ // i18n-ignore: saved values
  "",
  DEFAULT_PLAY_STATUS.toLowerCase(),
  "on hold",
  "waiting_update",
  "abandoned",
]);

const normalizeStatusKey = (value: unknown): string => String(value || "").trim().toLowerCase();

const PLAY_STATUS_ICON_MAP: Record<PlayStatus, Component> = {
  "Not Started": IconForbid2,
  "Plan to Play": IconCalendarTime,
  Playing: IconDeviceGamepad2,
  "Waiting For Update": IconClockPause,
  "On Hold": IconPlayerPause,
  Completed: IconCircleCheck,
  Archived: IconArchive,
};

// Stored values stay Title Case (database, backup, sync and smart-collection
// rules use them). The UI shows these labels in its language. "Completed" is
// shown as "Finished" on purpose: the user finished the game, while "Completed"
// on screen is the thread state that the developer set (THREAD_STATE_FILTER_LABELS).
// core/database.py has the same names for the browser extension.
const PLAY_STATUS_TEXTS = {
  "Not Started": "common.play_status.not_started",
  "Plan to Play": "common.play_status.plan_to_play",
  Playing: "common.play_status.playing",
  "Waiting For Update": "common.play_status.waiting_for_update",
  "On Hold": "common.play_status.on_hold",
  Completed: "common.play_status.finished",
  Archived: "common.play_status.archived",
} as const satisfies Record<(typeof PLAY_STATUSES)[number], TextName>;

export const PLAY_STATUS_LABELS: Record<PlayStatus, string> =
  Object.fromEntries(PLAY_STATUSES.map((status) => [status, t(PLAY_STATUS_TEXTS[status])]));

const PLAY_STATUS_TONE_CLASS_MAP: Record<PlayStatus, string> = {
  "Not Started": "ui-status-tone-not-started",
  "Plan to Play": "ui-status-tone-plan-to-play",
  Playing: "ui-status-tone-playing",
  "Waiting For Update": "ui-status-tone-waiting",
  "On Hold": "ui-status-tone-on-hold",
  Completed: "ui-status-tone-completed",
  Archived: "ui-status-tone-archived",
};

export const PLAY_STATUS_META: Record<PlayStatus, PlayStatusOption> = PLAY_STATUSES.reduce(
  (acc, status) => {
    acc[status] = {
      value: status,
      label: PLAY_STATUS_LABELS[status]!,
      icon: PLAY_STATUS_ICON_MAP[status]!,
      toneClass: PLAY_STATUS_TONE_CLASS_MAP[status]!,
    };
    return acc;
  },
  {} as Record<PlayStatus, PlayStatusOption>,
);

export const isPlayStatus = (value: unknown): value is PlayStatus => {
  return typeof value === "string" && !!value.trim() && value.trim().length <= 40;
};

export const normalizePlayStatus = (value: unknown, legacyStatus?: unknown): PlayStatus => {
  const normalizedValue = normalizeStatusKey(value);
  const normalizedLegacyStatus = normalizeStatusKey(legacyStatus);

  const recoveredStatus = Object.prototype.hasOwnProperty.call(LEGACY_PLAY_STATUS_MAP, normalizedLegacyStatus) ? LEGACY_PLAY_STATUS_MAP[normalizedLegacyStatus] : undefined;
  if (recoveredStatus && LEGACY_RECOVERABLE_PLAY_STATUSES.has(normalizedValue)) {
    return recoveredStatus;
  }

  const canonicalStatus = Object.prototype.hasOwnProperty.call(CANONICAL_PLAY_STATUS_MAP, normalizedValue) ? CANONICAL_PLAY_STATUS_MAP[normalizedValue] : undefined;
  if (canonicalStatus) {
    return canonicalStatus;
  }

  const legacyStatusFromValue = Object.prototype.hasOwnProperty.call(LEGACY_PLAY_STATUS_MAP, normalizedValue) ? LEGACY_PLAY_STATUS_MAP[normalizedValue] : undefined;
  if (legacyStatusFromValue) {
    return legacyStatusFromValue;
  }

  if (normalizedValue) return String(value).trim().slice(0, 40);

  if (recoveredStatus) {
    return recoveredStatus;
  }

  return DEFAULT_PLAY_STATUS;
};

export const getPlayStatusMeta = (value: unknown, legacyStatus?: unknown): PlayStatusOption => {
  const normalized = normalizePlayStatus(value, legacyStatus);
  return (Object.prototype.hasOwnProperty.call(PLAY_STATUS_META, normalized) ? PLAY_STATUS_META[normalized] : undefined) || {
    value: normalized, label: normalized, icon: IconTag, toneClass: "ui-status-tone-custom",
  };
};

export const PLAY_STATUS_OPTIONS: PlayStatusOption[] = PLAY_STATUSES.map(
  (status) => PLAY_STATUS_META[status]!,
);

export const getPlayStatusOptions = (customStatuses: readonly string[]): PlayStatusOption[] => {
  const seen = new Set(PLAY_STATUSES.map((status) => status.toLowerCase()));
  const statuses = Array.isArray(customStatuses) ? customStatuses : [];
  return [...PLAY_STATUS_OPTIONS, ...statuses.flatMap((status) => {
    const meta = getPlayStatusMeta(status);
    const key = meta.value.toLowerCase();
    if (seen.has(key)) return [];
    seen.add(key);
    return [meta];
  })];
};

// The English names are taken in every language: another computer can show them.
const ENGLISH_PLAY_STATUS_NAMES = new Set(PLAY_STATUSES.map((status) => tEnglish(PLAY_STATUS_TEXTS[status]).toLowerCase()));
const SHOWN_PLAY_STATUS_NAMES = new Set(pageLanguage() === "en" ? [] : Object.values(PLAY_STATUS_LABELS).map(foldForSearch));

/**
 * Checks the whole list of custom statuses. `stored` is the list saved now: a
 * custom status from before a built-in one got its shown name ("Finished"), or from
 * before the language changed, stays.
 */
export const validateCustomPlayStatuses = (statuses: readonly string[], stored: readonly string[] = []): string => {
  const canonical = new Set(PLAY_STATUSES.map((status) => status.toLowerCase()));
  const kept = new Set((Array.isArray(stored) ? stored : []).map((status) => String(status).trim().toLowerCase()));
  const seen = new Set([...ENGLISH_PLAY_STATUS_NAMES].filter((name) => canonical.has(name) || !kept.has(name)));
  const list = Array.isArray(statuses) ? statuses : [];
  for (const status of list) {
    const name = typeof status === "string" ? status.trim() : "";
    if (!name || name.length > 40) return t("common.play_status.wrong_length");
    const isShown = SHOWN_PLAY_STATUS_NAMES.has(foldForSearch(name)) && !kept.has(name.toLowerCase());
    if (seen.has(name.toLowerCase()) || isShown) return t("common.play_status.exists", { name });
    // No menu shows this name ("Completed" is shown as "Finished").
    if (canonical.has(name.toLowerCase())) return t("common.play_status.reserved", { name });
    // Legacy aliases (e.g. "Replaying") would be rewritten to a built-in status on save.
    if (normalizePlayStatus(name) !== name) return t("common.play_status.reserved", { name });
    seen.add(name.toLowerCase());
  }
  return "";
};
