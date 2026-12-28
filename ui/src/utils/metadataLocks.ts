// SPDX-License-Identifier: GPL-3.0-or-later
/** Per-game and per-field metadata lock helpers (mirrors core/metadata_locks.py). */

import { t, tCountPlain } from "../i18n/index.ts";

export const LOCKABLE_FIELDS = [
  "title",
  "original_title",
  "developer",
  "engine",
  "cover_image_path",
  "overview",
  "language",
  "tags",
  "screenshots",
  "rating",
  "aliases",
  "external_links",
] as const;

export type LockableField = (typeof LOCKABLE_FIELDS)[number];

const LOCKABLE_FIELD_SET: ReadonlySet<string> = new Set(LOCKABLE_FIELDS);

export const LOCK_FIELD_LABELS = Object.fromEntries(LOCKABLE_FIELDS.map((field) => [field, t(`common.field.${field}`)])) as Record<LockableField, string>;

export interface FieldLockState {
  /** Effective protection (true if locked individually or by Lock all metadata). */
  locked: boolean;
  /** True when this field is in `locked_fields`. */
  direct: boolean;
  /** True when the whole-game `metadata_locked` switch is active. */
  byGame: boolean;
}

export const isLockableField = (value: unknown): value is LockableField =>
  typeof value === "string" && LOCKABLE_FIELD_SET.has(value);

export const coerceMetadataLocked = (value: unknown): boolean => {
  if (typeof value === "boolean") return value;
  if (typeof value === "number") return value !== 0;
  if (typeof value === "string") {
    return ["1", "true", "yes", "on"].includes(value.trim().toLowerCase());
  }
  return false;
};

export const normalizeLockedFields = (value: unknown): LockableField[] => {
  let raw: unknown = value;
  if (typeof value === "string") {
    const trimmed = value.trim();
    if (!trimmed) return [];
    try {
      raw = JSON.parse(trimmed);
    } catch {
      return [];
    }
  }
  if (!Array.isArray(raw)) return [];
  const present = new Set<string>();
  for (const item of raw) {
    if (typeof item !== "string") continue;
    const key = item.trim().toLowerCase();
    if (LOCKABLE_FIELD_SET.has(key)) present.add(key);
  }
  return LOCKABLE_FIELDS.filter((field) => present.has(field));
};

export const validateLockedFieldsInput = (
  value: unknown,
): { ok: true; fields: LockableField[] } | { ok: false; error: string } => {
  if (!Array.isArray(value)) {
    return { ok: false, error: "Locked fields must be a list of field names." }; // i18n-ignore: for developers
  }
  const present = new Set<string>();
  for (const item of value) {
    if (typeof item !== "string") {
      return { ok: false, error: "Locked field IDs must be text." }; // i18n-ignore: for developers
    }
    const key = item.trim().toLowerCase();
    if (!LOCKABLE_FIELD_SET.has(key)) {
      return { ok: false, error: `Unknown lockable field: ${item.trim() || item}` }; // i18n-ignore: for developers
    }
    present.add(key);
  }
  return { ok: true, fields: LOCKABLE_FIELDS.filter((field) => present.has(field)) };
};

export const fieldLockState = (
  metadataLocked: unknown,
  lockedFields: unknown,
  field: LockableField,
): FieldLockState => {
  const byGame = coerceMetadataLocked(metadataLocked);
  const direct = normalizeLockedFields(lockedFields).includes(field);
  return {
    locked: byGame || direct,
    direct,
    byGame,
  };
};

export const isFieldLocked = (
  metadataLocked: unknown,
  lockedFields: unknown,
  field: LockableField,
): boolean => fieldLockState(metadataLocked, lockedFields, field).locked;

export const toggleLockedField = (
  lockedFields: readonly LockableField[],
  field: LockableField,
): LockableField[] => {
  const present = new Set<string>(lockedFields);
  if (present.has(field)) present.delete(field);
  else present.add(field);
  return LOCKABLE_FIELDS.filter((item) => present.has(item));
};

export const lockFieldLabel = (field: LockableField): string => LOCK_FIELD_LABELS[field];

export const fieldLockButtonLabel = (
  field: LockableField,
  state: FieldLockState,
): string => {
  if (state.byGame) return state.direct ? t(`game.locks.by_game_and_field.${field}`) : t(`game.locks.by_game.${field}`);
  return state.direct ? t(`game.locks.unlock.${field}`) : t(`game.locks.lock.${field}`);
};

export const fieldLockDescription = (
  field: LockableField,
  state: FieldLockState,
): string => {
  if (state.byGame) return state.direct ? t(`game.locks.by_game_and_field_note.${field}`) : t(`game.locks.by_game_note.${field}`);
  return state.direct ? t(`game.locks.is_locked.${field}`) : t(`game.locks.not_locked.${field}`);
};

export const resetDisabledReason = (
  field: LockableField,
  state: FieldLockState,
): string => {
  if (state.byGame) return state.direct ? t(`game.locks.reset_by_game_and_field.${field}`) : t(`game.locks.reset_by_game.${field}`);
  return state.direct ? t(`game.locks.reset_by_field.${field}`) : "";
};

export const lockAllDescription = (
  metadataLocked: boolean,
  savedFieldCount: number,
): string => {
  if (metadataLocked && savedFieldCount > 0) {
    return tCountPlain("game.locks.all_on_with_fields", savedFieldCount);
  }
  if (metadataLocked) {
    return t("game.locks.all_on");
  }
  return t("game.locks.all_off");
};

/** One line for the closed "Metadata protection" group. */
export const lockListSummary = (
  metadataLocked: boolean,
  lockedFields: readonly LockableField[],
): string => {
  if (metadataLocked) return t("game.locks.summary_all");
  if (!lockedFields.length) return t("game.locks.summary_none");
  const fields = lockedFields.slice(0, 3).map(lockFieldLabel).join(t("common.list_separator"));
  const more = lockedFields.length - 3;
  return more > 0 ? t("game.locks.summary_more", { fields, number: more }) : t("game.locks.summary", { fields });
};

/** What a lock means for someone who edits the field: the lock stops sources, not the user. */
export const LOCKED_EDIT_NOTE = t("game.locks.edit_note");
