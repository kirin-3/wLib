// SPDX-License-Identifier: GPL-3.0-or-later
// The engines Game Detail offers. Bulk "Set engine" uses the same list so a
// bulk edit never stores a value Game Detail would rewrite to "Others".
export const ENGINE_OPTIONS = [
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
