// SPDX-License-Identifier: GPL-3.0-or-later
// Where each Settings row is kept: "synced" (library sync carries it) or "device"
// (sync never touches it; a backup file can still hold it). settingsScope.json
// holds the truth for every row, and tests/test_settings_scope.py compares it
// with the backend key lists. The page marks a section, then only the groups and
// rows that differ from what is around them.
import { t } from "../i18n/index.ts";
import scopeData from "./settingsScope.json" with { type: "json" };

export type SettingsScope = "synced" | "device";

export const SETTINGS_SCOPE_LABEL: Readonly<Record<SettingsScope, string>> = {
  synced: t("settings.scope.synced"),
  device: t("settings.scope.this_device"),
};

export interface ScopedRow {
  scope: string;
  /** Keys of the `settings` table that the row writes. */
  keys?: readonly string[];
  /** Where the row is kept when it writes no settings key. */
  kept?: string;
}
interface ScopedGroup {
  scope: string;
  rows: Record<string, ScopedRow>;
}
interface ScopedSection extends ScopedGroup {
  groups?: Record<string, ScopedGroup>;
}

export const SETTINGS_SCOPES: Record<string, ScopedSection> = scopeData;

const asScope = (value: string | undefined): SettingsScope | null =>
  value === "synced" || value === "device" ? value : null;
const differs = (own: string, around: string) => (own === around ? null : asScope(own));

const groupMarks = new Map<string, SettingsScope | null>();
const rowMarks = new Map<string, SettingsScope | null>();
for (const section of Object.values(SETTINGS_SCOPES)) {
  for (const [id, row] of Object.entries(section.rows)) rowMarks.set(id, differs(row.scope, section.scope));
  for (const [id, group] of Object.entries(section.groups ?? {})) {
    groupMarks.set(id, differs(group.scope, section.scope));
    for (const [rowId, row] of Object.entries(group.rows)) rowMarks.set(rowId, differs(row.scope, group.scope));
  }
}

/** Every section heading shows its scope: it stays on screen while the section scrolls. */
export const sectionScope = (id: string): SettingsScope => asScope(SETTINGS_SCOPES[id]?.scope) ?? "device";
/** The marker of a group, or null when it has the scope of its section. */
export const groupScopeMark = (id: string): SettingsScope | null => groupMarks.get(id) ?? null;
/** The marker of a row, or null when it has the scope of its group or section. */
export const rowScopeMark = (id: string): SettingsScope | null => rowMarks.get(id) ?? null;
