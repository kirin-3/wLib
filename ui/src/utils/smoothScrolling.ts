// SPDX-License-Identifier: GPL-3.0-or-later

// Qt reads once, at the start of wLib, whether scrolling glides
// (core/smooth_scrolling.py). It follows the Animations setting, which only the
// page knows, so the page saves what it wants for the next start. The backend
// itself asks the system for reduced motion.

export interface SmoothScrollingSetting {
  /** What the backend has saved. */
  load(): Promise<boolean>;
  /** Resolves to false when it could not be saved. */
  save(on: boolean): Promise<boolean>;
  wanted(): boolean;
}

/** Returns a function that saves the wanted value when it differs from the saved one. */
export const createSmoothScrollingKeeper = (setting: SmoothScrollingSetting): (() => Promise<void>) => {
  let saved: boolean | null = null;
  let running = false;
  return async () => {
    if (running) return; // The running call reads the newest choice before it ends.
    running = true;
    try {
      saved ??= await setting.load();
      while (setting.wanted() !== saved) {
        const wanted = setting.wanted();
        // The next start compares again, so a failure needs no message.
        if (!(await setting.save(wanted))) return;
        saved = wanted;
      }
    } catch (error) {
      console.warn("Could not save the scrolling choice", error);
    } finally {
      running = false;
    }
  };
};
