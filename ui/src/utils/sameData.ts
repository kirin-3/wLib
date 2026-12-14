// SPDX-License-Identifier: GPL-3.0-or-later
// Status polls get new objects from the bridge every time. Assigning one to a
// ref renders every view that reads it again, even when nothing changed. With
// a big library one Library render makes about 1 MiB of garbage, so polls
// keep the old value when the data is the same.

/** True when two JSON-like values (bridge payloads) hold the same data. */
export function sameJsonData(a: unknown, b: unknown): boolean {
  return a === b || JSON.stringify(a) === JSON.stringify(b);
}

/** True when the set holds exactly the given IDs. */
export function sameIdSet(current: ReadonlySet<number>, ids: Iterable<number>): boolean {
  const next = new Set(ids);
  if (next.size !== current.size) return false;
  for (const id of next) if (!current.has(id)) return false;
  return true;
}
