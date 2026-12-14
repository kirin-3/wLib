// SPDX-License-Identifier: GPL-3.0-or-later

export interface SharedRequest<T> {
  /** Join the in-flight read when no invalidation started after it began; otherwise start a new read. */
  run(load: () => Promise<T>): Promise<T>;
  /** Mark any in-flight read as stale so later callers start a fresh read. */
  invalidate(): void;
}

/** Bridge calls whose names do not start with `get_` may change settings. */
export const shouldInvalidateSharedSettings = (method: string): boolean => !method.startsWith("get_");

/** Share one in-flight read across concurrent callers, cloning the result for each caller. */
export const createSharedRequest = <T>(): SharedRequest<T> => {
  let generation = 0;
  let inFlight: { promise: Promise<T>; generation: number } | null = null;

  return {
    invalidate() {
      generation += 1;
    },
    run(load: () => Promise<T>): Promise<T> {
      if (inFlight && inFlight.generation === generation) {
        return inFlight.promise.then((value) => structuredClone(value));
      }
      const entryGeneration = generation;
      let promise: Promise<T>;
      try {
        promise = Promise.resolve(load());
      } catch (error) {
        return Promise.reject(error);
      }
      const entry = { promise, generation: entryGeneration };
      inFlight = entry;
      const clear = () => {
        if (inFlight === entry) {
          inFlight = null;
        }
      };
      promise.then(clear, clear);
      return promise.then((value) => structuredClone(value));
    },
  };
};
