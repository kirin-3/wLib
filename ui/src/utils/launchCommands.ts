// SPDX-License-Identifier: GPL-3.0-or-later
// Launch command checks, the same rules as core/launch_commands.py.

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
      if (i + 1 >= line.length) throw new Error("The line ends with a backslash");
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
  if (quote) throw new Error("A quote is not closed");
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
  if (quoted) throw new Error("A quote is not closed");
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
    if (quoted) throw new Error("A quote is not closed");
    args.push(current);
  }
};

/** Why a command line cannot be saved, or "" when it can (an empty line can). */
export const launchCommandError = (value: string, windows: boolean): string => {
  const line = value.trim();
  if (!line) return "";
  if (/[\r\n]/.test(line)) return "Write the command on one line";
  if (line.length > LAUNCH_COMMAND_MAX) return `The command is too long (${LAUNCH_COMMAND_MAX} characters at most)`;
  let args: string[];
  try {
    args = windows ? splitWindows(line) : splitPosix(line);
  } catch (error) {
    return error instanceof Error ? error.message : String(error);
  }
  const program = args.filter((arg) => !ENV_ASSIGNMENT.test(arg));
  return program.length && program[0]?.trim() ? "" : "The command names no program";
};

/** The help line under each command field. */
export const LAUNCH_COMMAND_HELP =
  "Runs on this computer, not in the sandbox or Wine, without a shell. %game_dir% and %game_exe% are replaced; WLIB_GAME_ID, WLIB_GAME_TITLE, WLIB_GAME_VERSION, WLIB_GAME_DIR and WLIB_GAME_EXE are set (After exit also WLIB_PLAY_SECONDS).";

export interface LaunchCommandFailure {
  message: string;
  /** "game": open the game's Launch tab; "settings": open Settings → Launch commands. */
  open: "game" | "settings" | null;
}

/** A launch refused by launch commands (review or a failed Before command), or null. */
export const launchCommandLaunchError = (code: string | undefined, message: string | undefined): LaunchCommandFailure | null => {
  if (code === "launch_command_failed") return { message: message || "Before launch command failed", open: null };
  if (code !== "launch_commands_review") return null;
  const text = message || "Launch commands from a backup wait for review.";
  return { message: text, open: /Settings/.test(text) ? "settings" : "game" };
};
