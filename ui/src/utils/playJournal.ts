// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from "../i18n/index.ts";
import type { LaunchTarget, PlaySession, VersionEvent } from "../services/api.ts";
import { normalizeVersion } from "./versionOrder.ts";

export interface JournalGameContext {
  exe_path?: string | null | undefined;
  version?: string | null | undefined;
  launch_targets?: readonly Pick<LaunchTarget, "version" | "version_kind">[] | null | undefined;
}

export interface JournalVersionGroup {
  key: string;
  version: string;
  sessions: PlaySession[];
  events: VersionEvent[];
  duration: number;
  lastPlayed: string;
  isDefault: boolean;
  isOnDisk: boolean;
  notPlayed: boolean;
}

const EVENT_KIND_LABELS: Record<string, string> = {
  installed: t("game.journal.installed"),
  kept: t("game.journal.kept"),
  added: t("game.journal.added"),
  made_default: t("game.journal.made_default"),
  removed: t("game.journal.removed"),
};

export const versionEventLabel = (kind: string): string =>
  EVENT_KIND_LABELS[kind] ?? t("game.journal.changed");

// Synced sessions and local events can carry time-zone offsets, so compare moments.
export const timestampMs = (value: string | null | undefined): number => {
  if (!value) return 0;
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? 0 : parsed;
};

export const compareSessionsNewestFirst = (a: PlaySession, b: PlaySession): number =>
  timestampMs(b.started_at) - timestampMs(a.started_at) || b.id - a.id;

export const compareEventsOldestFirst = (a: VersionEvent, b: VersionEvent): number =>
  timestampMs(a.at) - timestampMs(b.at) || a.id - b.id;

export const journalDuration = (seconds: number): string => {
  const safe = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(safe / 3600);
  const minutes = Math.floor((safe % 3600) / 60);
  return hours ? `${hours}h ${minutes}m` : minutes ? `${minutes}m ${safe % 60}s` : `${safe}s`;
};

interface MutableGroup {
  key: string;
  version: string;
  sessions: PlaySession[];
  events: VersionEvent[];
  duration: number;
  lastPlayed: string;
  latestMs: number;
  latestId: number;
}

export const buildJournalGroups = (
  sessions: readonly PlaySession[],
  events: readonly VersionEvent[],
  game?: JournalGameContext | null,
): JournalVersionGroup[] => {
  const groups = new Map<string, MutableGroup>();

  const ensureGroup = (rawVersion: string): MutableGroup => {
    const key = normalizeVersion(rawVersion);
    let group = groups.get(key);
    if (!group) {
      group = {
        key,
        version: rawVersion.trim(),
        sessions: [],
        events: [],
        duration: 0,
        lastPlayed: "",
        latestMs: -1,
        latestId: -1,
      };
      groups.set(key, group);
    } else if (!group.version && rawVersion.trim()) {
      group.version = rawVersion.trim();
    }
    return group;
  };

  const bumpLatest = (group: MutableGroup, ms: number, id: number): void => {
    if (ms > group.latestMs || (ms === group.latestMs && id > group.latestId)) {
      group.latestMs = ms;
      group.latestId = id;
    }
  };

  const newestSessions = [...sessions].sort(compareSessionsNewestFirst);
  for (const session of newestSessions) {
    const group = ensureGroup(session.version || "");
    if (!group.sessions.length) {
      group.lastPlayed = session.started_at;
      if (session.version?.trim()) group.version = session.version.trim();
    }
    group.sessions.push(session);
    group.duration += session.duration_seconds;
    bumpLatest(group, timestampMs(session.started_at), session.id);
  }

  const orderedEvents = [...events].sort(compareEventsOldestFirst);
  for (const event of orderedEvents) {
    const group = ensureGroup(event.version || "");
    group.events.push(event);
    bumpLatest(group, timestampMs(event.at), event.id);
  }

  const isInstalled = Boolean(game?.exe_path && game.exe_path.trim());
  const defaultKey = isInstalled ? normalizeVersion(game?.version) : "";
  const onDiskTargetKeys = new Set<string>();
  for (const target of game?.launch_targets ?? []) {
    if (!target.version_kind) continue;
    const key = normalizeVersion(target.version);
    if (key) onDiskTargetKeys.add(key);
  }

  return [...groups.values()]
    .sort((a, b) => b.latestMs - a.latestMs || b.latestId - a.latestId)
    .map((group) => {
      const isDefault = Boolean(group.key && defaultKey && group.key === defaultKey);
      const isOnDisk = !isDefault && Boolean(group.key && onDiskTargetKeys.has(group.key));
      return {
        key: group.key,
        version: group.version,
        sessions: group.sessions,
        events: group.events,
        duration: group.duration,
        lastPlayed: group.lastPlayed,
        isDefault,
        isOnDisk,
        notPlayed: group.sessions.length === 0,
      };
    });
};
