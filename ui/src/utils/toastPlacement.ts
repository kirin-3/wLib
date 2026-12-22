// SPDX-License-Identifier: GPL-3.0-or-later
// Where the toast stack sits (App.vue): in the lower right corner, above the
// things it must not cover. A dialog marks its footer with `data-toast-floor`
// and its Close button (or the toolbar around it) with `data-toast-ceiling`;
// the controller hints bar is always a floor. All values are viewport pixels.

export interface EdgeBox {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

export interface ToastPlacementInput {
  viewportHeight: number;
  /** The toast stack's left and right edges. */
  stack: { left: number; right: number };
  /** The bars the stack stays above. */
  floors: EdgeBox[];
  /** The controls the stack stays below. */
  ceilings: EdgeBox[];
  /** Distance to the window edge. */
  margin: number;
  /** Distance to a floor or a ceiling. */
  gap: number;
}

export interface ToastPlacement {
  bottom: number;
  maxHeight: number;
}

export function toastPlacement(input: ToastPlacementInput): ToastPlacement {
  const { viewportHeight, stack, margin, gap } = input;
  // A bar beside the stack (a wide window) or without a box is no obstacle.
  const inTheWay = (box: EdgeBox) =>
    box.bottom > box.top && box.right > stack.left && box.left < stack.right;
  const bottom = input.floors
    .filter(inTheWay)
    .reduce((room, box) => Math.max(room, viewportHeight - box.top + gap), margin);
  const top = input.ceilings
    .filter(inTheWay)
    .reduce((room, box) => Math.max(room, box.bottom + gap), margin);
  return { bottom, maxHeight: Math.max(0, viewportHeight - bottom - top) };
}
