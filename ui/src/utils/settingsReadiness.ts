// SPDX-License-Identifier: GPL-3.0-or-later
// The "what do I need" summary at the top of Settings > Running games (Linux).
// It mirrors how the launcher picks the default runner: an empty runner is
// system Wine when Wine is installed, else UMU-Proton (core/umu.py
// resolve_runner). Wine runs Windows games directly; any Proton build runs
// through umu-launcher and needs a prepared Steam Linux Runtime
// (core/launcher.py refuses the launch otherwise). Everything else is optional.
import { formatFixed, t } from "../i18n/index.ts";

export interface RunnerOption { name: string; path: string }

export interface UmuReadiness {
  installed: boolean;
  /** umu needs Python 3 on the host; false only when the backend says it is missing. */
  python3: boolean;
  runtimeReady: boolean;
  /** A umu download or a runtime preparation is running. */
  busy: boolean;
}

export interface WindowsReadinessInput {
  /** The saved global runner ("" = the default). */
  runner: string;
  /** The runners the backend found; null while they load. "wine" in the list means system Wine. */
  runners: RunnerOption[] | null;
  /** For a typed path: whether it exists. null while unknown or for a named runner. */
  runnerPathOk: boolean | null;
  /** null while the umu status loads. */
  umu: UmuReadiness | null;
}

export type ReadinessTone = "ready" | "action" | "checking";
export type ReadinessTarget = "umu" | "wine-proton" | "launch-commands";

export interface WindowsReadiness {
  tone: ReadinessTone;
  text: string;
  action: { label: string; target: ReadinessTarget } | null;
  /** true when the default runner is a Proton build, so umu is required; null while unknown. */
  usesProton: boolean | null;
}

const NAMED_RUNNERS = new Set(["wine", "GE-Proton", "UMU-Proton"]);

const basename = (path: string): string => {
  const parts = path.replace(/[\\/]+$/, "").split(/[\\/]/);
  return parts[parts.length - 1] || "";
};

/** Same rule as core/umu.py proton_path_value and the launcher's is_proton. */
export function isProtonRunner(runner: string): boolean {
  if (runner === "GE-Proton" || runner === "UMU-Proton") return true;
  return basename(runner).toLowerCase().includes("proton");
}

/** Whether the runner is a typed path that the page should check on disk. */
export function isRunnerPath(runner: string): boolean {
  const value = runner.trim();
  return !!value && !NAMED_RUNNERS.has(value);
}

/** A short name for a runner: its name from the list, else its folder or file name. */
export function runnerLabel(runner: string, runners: RunnerOption[]): string {
  const known = runners.find(option => option.path === runner);
  if (known) return known.name;
  if (runner === "wine") return t("settings.readiness.system_wine");
  const file = basename(runner);
  // ".../GE-Proton9-20/proton" and ".../wine-ge/bin/wine" name the build by a folder.
  if (file === "proton" || file === "wine" || file === "wine64") {
    const parts = runner.replace(/[\\/]+$/, "").split(/[\\/]/).filter(Boolean);
    const folder = parts[parts.length - (parts[parts.length - 2] === "bin" ? 3 : 2)];
    if (folder) return folder;
  }
  return file || runner;
}

/** The "Custom path…" choice of the runner select. It is never saved. */
export const CUSTOM_RUNNER = "custom:";

/** What the default runner select shows for a saved value. A path that is not in the list is Custom. */
export function runnerChoiceOf(saved: string, runners: RunnerOption[] | null): string {
  if (!isRunnerPath(saved)) return saved.trim();
  // While the list loads, the path has its own option (runnerChoices): it may be a detected build.
  return !runners || runners.some(option => option.path === saved) ? saved : CUSTOM_RUNNER;
}

/** The options of the default runner select. The values are the stored `proton_path` values; "" is automatic. */
export function runnerChoices(saved: string, runners: RunnerOption[] | null): { value: string; label: string }[] {
  const systemWine = runners?.some(option => option.path === "wine");
  const choices = [{ value: "", label: runners ? (systemWine ? t("settings.readiness.automatic_system_wine") : t("settings.readiness.automatic_umu_proton")) : t("settings.readiness.automatic") }];
  if (systemWine || saved.trim() === "wine") choices.push({ value: "wine", label: runners && !systemWine ? t("settings.readiness.system_wine_not_installed") : t("settings.readiness.system_wine") });
  choices.push({ value: "UMU-Proton", label: "UMU-Proton" }, { value: "GE-Proton", label: t("settings.readiness.ge_proton_latest") });
  for (const option of runners ?? []) if (!NAMED_RUNNERS.has(option.path)) choices.push({ value: option.path, label: option.name });
  if (!runners && isRunnerPath(saved)) choices.push({ value: saved, label: runnerLabel(saved, []) });
  choices.push({ value: CUSTOM_RUNNER, label: t("settings.readiness.custom_path") });
  return choices;
}

export function windowsReadiness(input: WindowsReadinessInput): WindowsReadiness {
  const typed = input.runner.trim();
  if (!input.runners) return { tone: "checking", text: t("settings.readiness.windows_games_checking"), action: null, usesProton: null };
  const systemWine = input.runners.some(option => option.path === "wine");
  const runner = typed || (systemWine ? "wine" : "UMU-Proton");
  const usesProton = isProtonRunner(runner);
  if (typed === "wine" && !systemWine) {
    return { tone: "action", text: t("settings.readiness.windows_games_system_wine"), action: { label: t("settings.readiness.choose_a_runner"), target: "wine-proton" }, usesProton };
  }
  if (isRunnerPath(runner)) {
    if (input.runnerPathOk === null) return { tone: "checking", text: t("settings.readiness.windows_games_checking"), action: null, usesProton };
    if (!input.runnerPathOk) {
      return { tone: "action", text: t("settings.readiness.windows_games_the_proton_wine"), action: { label: t("settings.readiness.check_the_path"), target: "wine-proton" }, usesProton };
    }
  }
  const label = runnerLabel(runner, input.runners);
  // "UMU-Proton" with nothing typed: say why wLib picked Proton.
  const why = !typed && !systemWine ? t("settings.readiness.why_proton") : "";
  const needs = (text: string) => (why ? `${text} ${why}` : text);
  if (!usesProton) return { tone: "ready", text: t("settings.readiness.windows_games_ready_they_run", { label }), action: null, usesProton };
  const umu = input.umu;
  if (!umu) return { tone: "checking", text: t("settings.readiness.windows_games_checking"), action: null, usesProton };
  if (umu.busy) return { tone: "checking", text: t("settings.readiness.windows_games_proton_setup"), action: null, usesProton };
  const setUp = { label: t("settings.readiness.set_up_proton"), target: "umu" as const };
  if (!umu.python3) return { tone: "action", text: needs(t("settings.readiness.windows_games_needs_python", { label })), action: setUp, usesProton };
  if (!umu.installed) return { tone: "action", text: needs(t("settings.readiness.windows_games_needs_umu_launcher", { label })), action: setUp, usesProton };
  if (!umu.runtimeReady) return { tone: "action", text: needs(t("settings.readiness.windows_games_needs_the_steam", { label })), action: setUp, usesProton };
  return { tone: "ready", text: t("settings.readiness.windows_games_ready_they_run_in_through", { label }), action: null, usesProton };
}

export interface OptionalTool {
  name: string;
  /** null while its status loads. */
  installed: boolean | null;
}

export interface OptionalToolsSummary {
  tone: "ready" | "checking";
  text: string;
  missing: string[];
}

export function optionalToolsSummary(tools: OptionalTool[]): OptionalToolsSummary {
  if (tools.some(tool => tool.installed === null)) return { tone: "checking", text: t("settings.readiness.optional_tools_checking"), missing: [] };
  const installed = tools.filter(tool => tool.installed).length;
  const missing = tools.filter(tool => !tool.installed).map(tool => tool.name);
  return { tone: "ready", text: t("settings.readiness.optional_tools_of_installed", { installed, number: formatFixed(tools.length) }), missing };
}
