// SPDX-License-Identifier: GPL-3.0-or-later
// The backend sends its events once the page has loaded (core/ui_events.py). The
// app starts a moment later, because it waits for the texts of its language, so
// nobody would hear the events of that moment. They wait here.

type Target = Pick<Window, "dispatchEvent">;

/** Keeps the events of the backend until the returned function runs. It then sends them in order. */
export const holdBackendEvents = (target: Target): (() => void) => {
  const send = target.dispatchEvent;
  const held: Event[] = [];
  const hold = (event: Event): boolean => {
    if (!event.type.startsWith("wlib-")) return send.call(target, event);
    held.push(event);
    return true;
  };
  target.dispatchEvent = hold;
  return () => {
    if (target.dispatchEvent !== hold) return;
    // The own property goes, and the one of the prototype is back.
    Reflect.deleteProperty(target, "dispatchEvent");
    if (target.dispatchEvent !== send) target.dispatchEvent = send;
    for (const event of held.splice(0)) target.dispatchEvent(event);
  };
};
