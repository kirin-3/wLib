// SPDX-License-Identifier: GPL-3.0-or-later
// What the app itself keeps when its page is unloaded in the tray
// (utils/pageResume.ts): what it has already told the user, so the next page
// does not say it again, the search of Discover, the period of Stats, and the
// notices that nobody has read yet.
import { APP_VALUE, keepValue } from "./pageResume.ts";
import { dataFolderFailure, restoreDataFolderFailure } from "./dataFolder.ts";
import { discoverSession } from "./discoverView.ts";
import { restoreStatsPeriod, statsPeriod } from "./playStats.ts";
import { notify, toastComesBack, toasts, type ToastType } from "./toast.ts";

interface PollMemory {
  lastUpdateProgress: string;
  firstUpdatePollDone: boolean;
  wasUpdateRunning: boolean;
  lastInfoRefreshToast: string;
  lastSyncProblem: string;
}

export interface AppMemory {
  notifiedFinishedIds: Set<number>;
  notifiedAbandonedIds: Set<number>;
  shownOfferKeys: Set<string>;
  poll: { read: () => PollMemory; write: (kept: PollMemory) => unknown };
  /** Opens a page for the button of a notice that comes back. */
  /** The notices that are made again from their name (`Toast.again`). */
  notices: Record<string, (value: string) => void>;
  downloads: { offeredIds: () => string[] | null; restoreOffered: (ids: string[]) => void };
}

const list = <T>(value: unknown, kind: "string" | "number"): T[] =>
  Array.isArray(value) ? value.filter((item) => typeof item === kind) as T[] : [];
const record = (value: unknown): Record<string, unknown> =>
  typeof value === "object" && value !== null ? value as Record<string, unknown> : {};
const text = (value: unknown): string => (typeof value === "string" ? value : "");

const TYPES: readonly ToastType[] = ["info", "success", "error"];

export const keepAppState = (memory: AppMemory): void => {
  const keepSet = <T extends string | number>(key: string, set: Set<T>, kind: "string" | "number") => keepValue({
    key: APP_VALUE + key,
    read: () => [...set],
    write: (value) => { for (const item of list<T>(value, kind)) set.add(item); },
  });
  keepSet("finished", memory.notifiedFinishedIds, "number");
  keepSet("abandoned", memory.notifiedAbandonedIds, "number");
  keepSet("offers", memory.shownOfferKeys, "string");
  keepValue({
    key: `${APP_VALUE}poll`,
    read: memory.poll.read,
    write: (value) => {
      const kept = record(value);
      memory.poll.write({
        lastUpdateProgress: text(kept.lastUpdateProgress),
        firstUpdatePollDone: kept.firstUpdatePollDone === true,
        wasUpdateRunning: kept.wasUpdateRunning === true,
        lastInfoRefreshToast: text(kept.lastInfoRefreshToast),
        lastSyncProblem: text(kept.lastSyncProblem),
      });
    },
  });
  keepValue({
    key: `${APP_VALUE}downloads`,
    read: memory.downloads.offeredIds,
    write: (value) => { if (Array.isArray(value)) memory.downloads.restoreOffered(list<string>(value, "string")); },
  });
  // For the app, not for the Discover page: the user can be on another page when
  // this one is unloaded, and the default saved search must not load again.
  keepValue({
    key: `${APP_VALUE}discover`,
    read: () => ({ opened: discoverSession.opened, search: discoverSession.search, activeSearch: discoverSession.activeSearch }),
    write: (value) => {
      const kept = record(value);
      discoverSession.opened = kept.opened === true;
      discoverSession.search = text(kept.search);
      discoverSession.activeSearch = text(kept.activeSearch);
    },
  });
  keepValue({ key: `${APP_VALUE}stats`, read: () => ({ kind: statsPeriod.kind, year: statsPeriod.year, month: statsPeriod.month }), write: restoreStatsPeriod });
  keepValue({ key: `${APP_VALUE}dataFolder`, read: dataFolderFailure, write: restoreDataFolderFailure });
  keepValue({
    key: `${APP_VALUE}notices`,
    read: () => toasts
      .filter(toastComesBack)
      .map(({ message, type, title, key, again }) => (again
        ? { again: again.name, value: again.value ?? "" }
        : { message, type, title, key: key ?? "" })),
    write: (value) => {
      for (const item of Array.isArray(value) ? value : []) {
        const kept = record(item);
        const name = text(kept.again);
        if (name) {
          if (Object.hasOwn(memory.notices, name)) memory.notices[name]?.(text(kept.value));
          continue;
        }
        const type = TYPES.find((name) => name === kept.type);
        if (type && text(kept.message)) notify(text(kept.message), type, text(kept.title), undefined, text(kept.key) ? { key: text(kept.key) } : {});
      }
    },
  });
};
