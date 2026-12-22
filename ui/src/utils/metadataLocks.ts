// SPDX-License-Identifier: GPL-3.0-or-later
/** Per-game and per-field metadata lock helpers (mirrors core/metadata_locks.py). */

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

export const LOCK_FIELD_LABELS: Record<LockableField, string> = {
  title: "Title",
  original_title: "Original title",
  developer: "Developer",
  engine: "Engine",
  cover_image_path: "Cover image",
  overview: "Description",
  language: "Languages",
  tags: "Tags",
  screenshots: "Screenshots",
  rating: "Site rating",
  aliases: "Aliases",
  external_links: "Developer links",
};

export interface FieldLockState {
  /** Effective protection (true if locked individually or by Lock all metadata). */
  locked: boolean;
  /** True when this field is in `locked_fields`. */
  direct: boolean;
  /** True when the whole-game `metadata_locked` switch is active. */
  byGame: boolean;
}

/** "Tags are locked", "Title is locked". */
const areOrIs = (label: string): string => (label.endsWith("s") ? "are" : "is");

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
    return { ok: false, error: "Locked fields must be a list of field names." };
  }
  const present = new Set<string>();
  for (const item of value) {
    if (typeof item !== "string") {
      return { ok: false, error: "Locked field IDs must be text." };
    }
    const key = item.trim().toLowerCase();
    if (!LOCKABLE_FIELD_SET.has(key)) {
      return { ok: false, error: `Unknown lockable field: ${item.trim() || item}` };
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
  const label = lockFieldLabel(field);
  if (state.byGame) {
    return state.direct
      ? `${label} ${areOrIs(label)} protected by Lock all metadata (field lock saved)`
      : `${label} ${areOrIs(label)} protected by Lock all metadata`;
  }
  return state.direct ? `Unlock ${label.toLowerCase()}` : `Lock ${label.toLowerCase()}`;
};

export const fieldLockDescription = (
  field: LockableField,
  state: FieldLockState,
): string => {
  const label = lockFieldLabel(field);
  if (state.byGame && state.direct) {
    return `${label} ${areOrIs(label)} protected by Lock all metadata. Its individual lock stays saved when you turn off Lock all metadata.`;
  }
  if (state.byGame) {
    return `${label} ${areOrIs(label)} protected by Lock all metadata. Turn off Lock all metadata to change individual field locks.`;
  }
  if (state.direct) {
    return `${label} ${areOrIs(label)} locked against automatic refreshes, catalog fills, and source changes.`;
  }
  return `Automatic refreshes can update ${label.toLowerCase()} unless you edit or lock the field.`;
};

export const resetDisabledReason = (
  field: LockableField,
  state: FieldLockState,
): string => {
  const label = lockFieldLabel(field).toLowerCase();
  if (state.byGame && state.direct) {
    return `Turn off Lock all metadata and unlock ${label} before resetting to source value.`;
  }
  if (state.byGame) {
    return `Turn off Lock all metadata before resetting ${label} to source value.`;
  }
  if (state.direct) {
    return `Unlock ${label} before resetting to source value.`;
  }
  return "";
};

export const lockAllDescription = (
  metadataLocked: boolean,
  savedFieldCount: number,
): string => {
  if (metadataLocked && savedFieldCount > 0) {
    const noun = savedFieldCount === 1 ? "individual field lock" : "individual field locks";
    return `All descriptive metadata is locked against automatic updates. ${savedFieldCount} ${noun} will stay active if you turn this off. Manual edits, update checks, and play history still work.`;
  }
  if (metadataLocked) {
    return "All descriptive metadata is locked against automatic refreshes, catalog fills, and source changes. Manual edits, update checks, and play history still work.";
  }
  return "Stops automatic refreshes, catalog fills, and source changes from overwriting descriptive metadata. Manual edits, update checks, and play history still work.";
};

/** One line for the closed "Metadata protection" group. */
export const lockListSummary = (
  metadataLocked: boolean,
  lockedFields: readonly LockableField[],
): string => {
  if (metadataLocked) return "All metadata is locked";
  if (!lockedFields.length) return "Nothing is locked";
  const names = lockedFields.slice(0, 3).map(lockFieldLabel).join(", ");
  const more = lockedFields.length - 3;
  return `Locked: ${names}${more > 0 ? ` and ${more} more` : ""}`;
};

/** What a lock means for someone who edits the field: the lock stops sources, not the user. */
export const LOCKED_EDIT_NOTE = "Locked for sources. Your own edits still save.";
