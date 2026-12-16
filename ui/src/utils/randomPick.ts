// SPDX-License-Identifier: GPL-3.0-or-later
// Random game pick: a shuffle bag. The pool is shuffled once and picks come
// from the bag in order, so no game comes twice until every game was shown.
// A new pool (other filters, a game added or removed) or a used-up bag makes
// a new bag, and the game shown now never comes first unless it is alone.

export type RandomSource = () => number;

/** Fisher–Yates shuffle of a copy. `random` returns a number in [0, 1). */
export const shuffle = <T>(items: readonly T[], random: RandomSource = Math.random): T[] => {
  const result = [...items];
  for (let i = result.length - 1; i > 0; i -= 1) {
    const j = Math.min(i, Math.floor(random() * (i + 1)));
    [result[i], result[j]] = [result[j] as T, result[i] as T];
  }
  return result;
};

const poolKey = (pool: readonly number[]): string => [...new Set(pool)].sort((a, b) => a - b).join(",");

export interface RandomPicker {
  /** The next game of the pool, or null for an empty pool. */
  next(pool: readonly number[]): number | null;
  /** The game shown now, or null. */
  readonly current: number | null;
  /** Games left in the bag before it is made again. */
  readonly left: number;
}

export const createRandomPicker = (random: RandomSource = Math.random): RandomPicker => {
  let key = "";
  let bag: number[] = [];
  let current: number | null = null;

  const fill = (pool: readonly number[]) => {
    bag = shuffle([...new Set(pool)], random);
    // The bag is used from the end; the game shown now must not come first.
    if (bag.length > 1 && bag[bag.length - 1] === current) {
      const swap = Math.floor(random() * (bag.length - 1));
      [bag[bag.length - 1], bag[swap]] = [bag[swap] as number, bag[bag.length - 1] as number];
    }
  };

  return {
    next(pool) {
      if (!pool.length) {
        key = "";
        bag = [];
        current = null;
        return null;
      }
      const nextKey = poolKey(pool);
      if (nextKey !== key || !bag.length) {
        key = nextKey;
        fill(pool);
      }
      current = bag.pop() ?? null;
      return current;
    },
    get current() {
      return current;
    },
    get left() {
      return bag.length;
    },
  };
};

/** Games in the pool: installed games shown in the library now, regardless of ownership. */
export const randomPickPool = <T extends { id: number; exe_path?: string | null }>(shown: readonly T[]): T[] =>
  shown.filter((game) => !!(game.exe_path || "").trim());
