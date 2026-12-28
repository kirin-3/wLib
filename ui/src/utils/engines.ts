// SPDX-License-Identifier: GPL-3.0-or-later
// The engines Game Detail offers. Bulk "Set engine" uses the same list so a
// bulk edit never stores a value Game Detail would rewrite to "Others".
import { t } from "../i18n/index.ts";

export const ENGINE_OPTIONS = [ // i18n-ignore: saved values
  "ADRIFT",
  "Flash",
  "Godot",
  "HTML",
  "Java",
  "Others",
  "QSP",
  "RAGS",
  "RPGM",
  "Ren'Py",
  "Tads",
  "Unity",
  "Unreal Engine",
  "WebGL",
  "Wolf RPG",
] as const;

export type EngineOption = (typeof ENGINE_OPTIONS)[number];

/** An engine as shown. The names are the same in every language; "Others" is not a name. */
export const engineLabel = (engine: string): string => (engine === "Others" ? t("common.engine.others") : engine);

/**
 * The engine part of a Game Detail save. The picker shows a stored engine it
 * does not list (an empty one, or a thread prefix such as "Video") as
 * "Others", so a save sends the engine only when the user picked another one
 * than `saved`, the picker value the form loaded. Otherwise an unrelated edit
 * would write "Others" over the source value and mark the engine user-set.
 */
export const engineSaveFields = (picked: EngineOption, saved: unknown): { engine?: EngineOption } =>
  picked === saved ? {} : { engine: picked };

/** True when `engine` already names `option`, ignoring case and spacing. */
export const isEngine = (engine: string | null | undefined, option: string): boolean =>
  String(engine || "").trim().toLowerCase() === option.trim().toLowerCase();

// Engines the auto-detect pass reports for RPG Maker games (see
// `core/rpgmaker_runner.py` AutoEngine).
const RPG_MAKER_DETECTED = new Set(["mv", "mz", "mkxpz", "rm2k"]);

/**
 * True for an RPG Maker game: the engine name is "RPGM" or names RPG Maker
 * ("RPG Maker VX Ace", "RPGMaker MV"), or auto detect found an RPG Maker
 * build. Other engines ("Wolf RPG", "Unity") are false.
 */
export const isRpgMakerEngine = (engine: string | null | undefined, detected = ""): boolean => {
  if (RPG_MAKER_DETECTED.has(detected.trim().toLowerCase())) return true;
  const compact = String(engine || "").toLowerCase().replace(/[\s_-]+/g, "");
  return compact === "rpgm" || compact.startsWith("rpgmaker");
};
