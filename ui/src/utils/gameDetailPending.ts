// SPDX-License-Identifier: GPL-3.0-or-later
// The game details window saves every field on its own: text fields on blur
// (or Enter), switches and selects on change. A close first saves the field
// that still has focus. This file names each field, so when one could not be
// saved (its value is not valid, or the save failed) the close prompt can say
// which one.

/** The label of each field that the window saves to the game record. */
export const DETAIL_FIELD_LABELS = {
  gamemode: "GameMode",
  mangohud: "MangoHud",
  gamescope: "Gamescope",
  gamescope_resolution: "Game resolution",
  gamescope_scaler: "Scaler",
  gamescope_filter: "Filter",
  gamescope_args: "Extra arguments",
  html_player: "Opens in",
  sandbox_enabled: "Run in sandbox",
  block_network: "No internet",
  exe_path: "Executable path",
  command_line_args: "Command-line arguments",
  run_japanese_locale: "Japanese locale",
  run_wayland: "Xwayland fixes",
  display_server: "Display server",
  auto_inject_ce: "Cheat Engine",
  custom_prefix: "Custom prefix path",
  proton_version: "Runner",
  launch_mode: "Runtime mode",
  easyrpg_mode: "EasyRPG Player",
  runner_scripts: "Scripts at start",
  nwjs_version: "NW.js version",
  title: "Title",
  f95_url: "F95Zone thread URL",
  lc_url: "LewdCorner thread URL",
  links: "Other site pages",
  personal_bookmarks: "Personal bookmarks",
  version: "Version",
  developer: "Developer",
  publisher: "Publisher",
  release_date: "Release date",
  translation_status: "Translation status",
  development_status: "Development status",
  user_screenshots: "Screenshot URLs",
  overview: "Description",
  original_title: "Original title",
  aliases: "Aliases",
  language: "Languages",
  external_links: "Developer links",
  finished_version: "Finished version",
  cover_image: "Cover image URL",
  engine: "Engine",
  progress: "Notes",
  note_links: "Guides",
  collections: "Collections",
} as const satisfies Record<string, string>;

export type PendingField = keyof typeof DETAIL_FIELD_LABELS;

/** Fields that save on blur or Enter. The others save as soon as they change. */
export const TEXT_FIELDS = [
  "title",
  "exe_path",
  "command_line_args",
  "custom_prefix",
  "gamescope_resolution",
  "gamescope_args",
  "version",
  "finished_version",
  "developer",
  "publisher",
  "release_date",
  "user_screenshots",
  "overview",
  "original_title",
  "aliases",
  "language",
  "external_links",
  "f95_url",
  "lc_url",
  "cover_image",
  "progress",
] as const satisfies readonly PendingField[];

export type TextField = (typeof TEXT_FIELDS)[number];
export type InstantField = Exclude<PendingField, TextField>;

export const isTextField = (field: string): field is TextField => (TEXT_FIELDS as readonly string[]).includes(field);
export const isDetailField = (field: string): field is PendingField => field in DETAIL_FIELD_LABELS;

/** Switches, selects and lists: they save as soon as they change. */
export const INSTANT_FIELDS = (Object.keys(DETAIL_FIELD_LABELS) as PendingField[]).filter(
  (field): field is InstantField => !isTextField(field),
);

/** A field that a close found not saved. */
export interface UnsavedField {
  field: PendingField;
  /** True when the value is not valid; false when the save failed. */
  invalid: boolean;
}

/** The question a close asks when fields are not saved, or "" when all are saved. */
export function closePromptMessage(fields: readonly UnsavedField[]): string {
  const [first] = fields;
  if (!first) return "";
  if (fields.length === 1) {
    const label = DETAIL_FIELD_LABELS[first.field];
    return first.invalid
      ? `${label} is not valid. Close without saving it?`
      : `${label} could not be saved. Close without saving it?`;
  }
  const labels = fields.map((item) => DETAIL_FIELD_LABELS[item.field]).join(", ");
  return `These fields are not saved: ${labels}. Close without saving them?`;
}

/** The result line of Ctrl+S: what is not saved, or "" when all fields are saved. */
export function unsavedFieldsMessage(fields: readonly UnsavedField[]): string {
  const [first] = fields;
  if (!first) return "";
  if (fields.length === 1) {
    const label = DETAIL_FIELD_LABELS[first.field];
    return first.invalid ? `${label} is not valid, so it is not saved.` : `${label} could not be saved.`;
  }
  return `These fields are not saved: ${fields.map((item) => DETAIL_FIELD_LABELS[item.field]).join(", ")}.`;
}

/** Ctrl+S (or Cmd+S): save the open fields now. Alt or Shift makes it another shortcut. */
export function isSaveShortcut(event: Pick<KeyboardEvent, "key" | "ctrlKey" | "metaKey" | "altKey" | "shiftKey">): boolean {
  return (event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "s";
}
