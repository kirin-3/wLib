// SPDX-License-Identifier: GPL-3.0-or-later
// Launch command checks, the same rules as core/launch_commands.py.
import { t } from "../i18n/index.ts";

export const LAUNCH_COMMAND_MAX = 2000;
const ENV_ASSIGNMENT = /^[A-Za-z_][A-Za-z0-9_]*=/;

/** POSIX shell-style split (shlex), enough to find the errors it reports. */
export const splitPosix = (line: string): string[] => {
  const args: string[] = [];
  let current = "";
  let started = false;
  let quote: "" | "'" | '"' = "";
  for (let i = 0; i < line.length; i += 1) {
    const char = line[i] as string;
    if (quote === "'") {
      if (char === "'") quote = "";
      else current += char;
      continue;
    }
    if (quote === '"') {
      if (char === '"') quote = "";
      else if (char === "\\" && i + 1 < line.length && '"\\$`\n'.includes(line[i + 1] as string)) current += line[++i];
      else current += char;
      continue;
    }
    if (char === "\\") {
      if (i + 1 >= line.length) throw new Error(t("game.commands.line_ends_with_backslash"));
      current += line[++i];
      started = true;
    } else if (char === "'" || char === '"') {
      quote = char;
      started = true;
    } else if (/\s/.test(char)) {
      if (started) args.push(current);
      current = "";
      started = false;
    } else {
      current += char;
      started = true;
    }
  }
  if (quote) throw new Error(t("game.commands.quote_is_not_closed"));
  if (started) args.push(current);
  return args;
};

/** Windows command-line split (CommandLineToArgvW rules); an unclosed quote is refused. */
export const splitWindows = (line: string): string[] => {
  const args: string[] = [];
  let i = 0;
  const blank = (char: string | undefined) => char === " " || char === "\t";
  while (blank(line[i])) i += 1;
  if (i >= line.length) return args;
  let current = "";
  let quoted = false;
  while (i < line.length && (quoted || !blank(line[i]))) {
    if (line[i] === '"') quoted = !quoted;
    else current += line[i];
    i += 1;
  }
  if (quoted) throw new Error(t("game.commands.quote_is_not_closed"));
  args.push(current);
  for (;;) {
    while (blank(line[i])) i += 1;
    if (i >= line.length) return args;
    current = "";
    quoted = false;
    while (i < line.length && (quoted || !blank(line[i]))) {
      const char = line[i] as string;
      if (char === "\\") {
        const start = i;
        while (line[i] === "\\") i += 1;
        const count = i - start;
        if (line[i] === '"') {
          current += "\\".repeat(Math.floor(count / 2));
          if (count % 2) {
            current += '"';
            i += 1;
          }
          continue;
        }
        current += "\\".repeat(count);
        continue;
      }
      if (char === '"') {
        if (quoted && line[i + 1] === '"') {
          current += '"';
          i += 2;
          continue;
        }
        quoted = !quoted;
        i += 1;
        continue;
      }
      current += char;
      i += 1;
    }
    if (quoted) throw new Error(t("game.commands.quote_is_not_closed"));
    args.push(current);
  }
};

/** Why a command line cannot be saved, or "" when it can (an empty line can). */
export const launchCommandError = (value: string, windows: boolean): string => {
  const line = value.trim();
  if (!line) return "";
  if (/[\r\n]/.test(line)) return t("game.commands.write_the_command");
  if (line.length > LAUNCH_COMMAND_MAX) return t("game.commands.command_is_too_long_characters", { max: LAUNCH_COMMAND_MAX });
  let args: string[];
  try {
    args = windows ? splitWindows(line) : splitPosix(line);
  } catch (error) {
    return error instanceof Error ? error.message : String(error);
  }
  const program = args.filter((arg) => !ENV_ASSIGNMENT.test(arg));
  return program.length && program[0]?.trim() ? "" : t("game.commands.command_names_no_program");
};

/** The help line of the command fields, in Settings (every game) and in Game Detail (one game). */
export const LAUNCH_COMMAND_HELP = {
  everyGame: t("game.commands.start_a_program_or_script"),
  oneGame: t("game.commands.start_a_program_or_script_on_this"),
} as const;

/** Replaced in the command line; the same names as build_invocation() in core/launch_commands.py. */
export const LAUNCH_COMMAND_PLACEHOLDERS = [
  { name: "%game_dir%", text: t("game.commands.folder_of_the_game") },
  { name: "%game_exe%", text: t("game.commands.program_file_of_the_game") },
] as const;

/** Set in the environment of the started program; the same names as build_invocation(). */
export const LAUNCH_COMMAND_ENVIRONMENT = [
  { name: "WLIB_GAME_ID", text: t("game.commands.number_of_the_game") },
  { name: "WLIB_GAME_TITLE", text: t("game.commands.its_title") },
  { name: "WLIB_GAME_VERSION", text: t("game.commands.version_that_you_play") },
  { name: "WLIB_GAME_DIR", text: t("game.commands.same_as_game_dir") },
  { name: "WLIB_GAME_EXE", text: t("game.commands.same_as_game_exe") },
  { name: "WLIB_PLAY_SECONDS", text: t("game.commands.how_long_you_played") },
] as const;

/** So that Settings search finds the command fields by a variable name. */
export const LAUNCH_COMMAND_VARIABLE_KEYWORDS =
  `${t("game.commands.variables_keywords")} ${[...LAUNCH_COMMAND_PLACEHOLDERS, ...LAUNCH_COMMAND_ENVIRONMENT].map((item) => item.name.toLowerCase()).join(" ")}`;

/** An example command, shown in an empty field. */
export const launchCommandExample = (field: "pre_launch_command" | "post_exit_command", windows: boolean): string => {
  if (field === "pre_launch_command") return windows ? "C:\\Scripts\\mount-saves.bat" : "/home/me/mount-saves.sh";
  return windows ? t("game.commands.c_scripts_backup_bat_game") : '/home/me/backup.sh "%game_dir%"';
};

export interface LaunchCommandFailure {
  message: string;
  /** "game": open the game's Launch tab; "settings": open Settings → Running games → Launch commands. */
  open: "game" | "settings" | null;
}

/** A launch refused by launch commands (review or a failed Before command), or null. */
export const launchCommandLaunchError = (code: string | undefined, message: string | undefined): LaunchCommandFailure | null => {
  if (code === "launch_command_failed") return { message: message || t("game.commands.before_launch_command_failed"), open: null };
  if (code !== "launch_commands_review") return null;
  const text = message || t("game.commands.launch_commands_from_a_backup");
  // python-text: the message of core/game_launch.py says "Settings" when a command for every game waits for a review.
  return { message: text, open: /Settings/.test(text) ? "settings" : "game" };
};
