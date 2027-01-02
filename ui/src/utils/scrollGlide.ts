// SPDX-License-Identifier: GPL-3.0-or-later

// With smooth scrolling the page still moves for about 0.15 s after the last
// wheel notch. Menus close on a scroll; one that the user opened in that time
// must not close because of the rest of the old scroll.

/** Scroll events of one glide come with each frame. A longer pause ends it. */
const GLIDE_GAP_MS = 150;

let lastMove = -Infinity;
let inputs = 0;

const noteScroll = (): void => { lastMove = performance.now(); };
const noteWheel = (): void => { inputs++; lastMove = performance.now(); };
const noteInput = (): void => { inputs++; };

let listening = false;

/** Called once at startup, before views add their own scroll listeners. */
export const startScrollGlideTracking = (target: Pick<Window, "addEventListener"> = window): void => {
  if (listening) return;
  listening = true;
  const options = { capture: true, passive: true };
  target.addEventListener("scroll", noteScroll, options);
  target.addEventListener("wheel", noteWheel, options);
  // Anything else that can start a new scroll: keys, the scroll bar, a finger.
  for (const name of ["keydown", "pointerdown", "touchmove"]) target.addEventListener(name, noteInput, options);
};

/**
 * Call it when a menu opens. The returned function tells for each later scroll
 * event whether it is only the rest of the scroll from before.
 */
export const followGlide = (): (() => boolean) => {
  let last = performance.now();
  let gliding = last - lastMove <= GLIDE_GAP_MS;
  const inputsAtOpen = inputs;
  return () => {
    const now = performance.now();
    if (inputs !== inputsAtOpen || now - last > GLIDE_GAP_MS) gliding = false;
    last = now;
    return gliding;
  };
};
