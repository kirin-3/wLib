// SPDX-License-Identifier: GPL-3.0-or-later
// The game details window saves every field on its own: text fields on blur
// (or Enter), switches and selects on change. A close first saves the field
// that still has focus. This file names each field, so when one could not be
// saved (its value is not valid, or the save failed) the close prompt can say
// which one.
import { t } from "../i18n/index.ts";

/** The label of each field that the window saves to the game record. */
export const DETAIL_FIELD_LABELS = {
  gamemode: "GameMode",
  mangohud: "MangoHud",
  gamescope: "Gamescope",
  gamescope_resolution: t("game.pending.game_resolution"),
  gamescope_scaler: t("game.pending.scaler"),
  gamescope_filter: t("game.pending.filter"),
  gamescope_args: t("game.pending.extra_arguments"),
  html_player: t("game.pending.opens"),
  sandbox_enabled: t("game.pending.run_in_sandbox"),
  block_network: t("game.pending.no_internet"),
  exe_path: t("game.pending.executable_path"),
  command_line_args: t("game.pending.command_line_arguments"),
  run_japanese_locale: t("game.pending.japanese_locale"),
  run_wayland: t("game.pending.xwayland_fixes"),
  display_server: t("game.pending.display_server"),
  auto_inject_ce: t("game.pending.cheat_engine"),
  custom_prefix: t("game.pending.custom_prefix_path"),
  proton_version: t("game.pending.runner"),
  launch_mode: t("game.pending.runtime_mode"),
  easyrpg_mode: t("game.pending.easy_rpg_player"),
  runner_scripts: t("game.pending.scripts_at_start"),
  nwjs_version: t("game.pending.nwjs_version"),
  title: t("game.pending.title"),
  f95_url: t("game.pending.f95zone_thread_url"),
  lc_url: t("game.pending.lewdcorner_thread_url"),
  links: t("game.pending.other_site_pages"),
  personal_bookmarks: t("game.pending.personal_bookmarks"),
  version: t("game.pending.version"),
  developer: t("game.pending.developer"),
  publisher: t("game.pending.publisher"),
  release_date: t("game.pending.release_date"),
  translation_status: t("game.pending.translation_status"),
  development_status: t("game.pending.development_status"),
  user_screenshots: t("game.pending.screenshot_urls"),
  overview: t("game.pending.description"),
  original_title: t("game.pending.original_title"),
  aliases: t("game.pending.aliases"),
  language: t("game.pending.languages"),
  external_links: t("game.pending.developer_links"),
  finished_version: t("game.pending.finished_version"),
  cover_image: t("game.pending.cover_image_url"),
  engine: t("game.pending.engine"),
  progress: t("game.pending.notes"),
  note_links: t("game.pending.guides"),
  collections: t("game.pending.collections"),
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
      ? t("game.pending.is_not_valid_close_without", { label })
      : t("game.pending.could_not_be_saved_close", { label });
  }
  const labels = fields.map((item) => DETAIL_FIELD_LABELS[item.field]).join(t("common.list_separator"));
  return t("game.pending.these_fields_are_not_saved", { labels });
}

/** The result line of Ctrl+S: what is not saved, or "" when all fields are saved. */
export function unsavedFieldsMessage(fields: readonly UnsavedField[]): string {
  const [first] = fields;
  if (!first) return "";
  if (fields.length === 1) {
    const label = DETAIL_FIELD_LABELS[first.field];
    return first.invalid ? t("game.pending.is_not_valid", { label }) : t("game.pending.could_not_be_saved", { label });
  }
  return t("game.pending.not_saved", { labels: fields.map((item) => DETAIL_FIELD_LABELS[item.field]).join(t("common.list_separator")) });
}

/** Ctrl+S (or Cmd+S): save the open fields now. Alt or Shift makes it another shortcut. */
export function isSaveShortcut(event: Pick<KeyboardEvent, "key" | "ctrlKey" | "metaKey" | "altKey" | "shiftKey">): boolean {
  return (event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "s";
}
