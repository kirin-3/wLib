// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { copyLink } from "./copyLink.ts";
import { dismissToast, toasts } from "./toast.ts";

test("copyLink copies, shows feedback, and skips an empty URL", async () => {
  const originalNavigator = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  const originalDocument = Object.getOwnPropertyDescriptor(globalThis, "document");
  const written: string[] = [];
  let fails = false;
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { clipboard: { writeText: async (text: string) => { if (fails) throw new Error("denied"); written.push(text); } } } });
  Object.defineProperty(globalThis, "document", { configurable: true, value: {
    activeElement: null,
    createElement: () => ({ value: "", readOnly: false, style: { cssText: "" }, select() {}, remove() {} }),
    body: { appendChild() {} },
    execCommand: () => false,
  } });
  const clear = () => { for (const toast of [...toasts]) dismissToast(toast.id); };
  try {
    clear();
    assert.equal(await copyLink("https://f95zone.to/threads/223393/"), true);
    assert.deepEqual(written, ["https://f95zone.to/threads/223393/"]);
    assert.deepEqual(toasts.map((toast) => [toast.type, toast.message]), [["success", "Link copied."]]);

    clear();
    fails = true;
    assert.equal(await copyLink("https://lewdcorner.com/threads/1/"), false);
    assert.deepEqual(toasts.map((toast) => [toast.type, toast.message]), [["error", "Could not copy the link."]]);

    clear();
    fails = false;
    written.length = 0;
    assert.equal(await copyLink(""), false);
    assert.deepEqual(written, []);
    assert.equal(toasts.length, 0);
  } finally {
    clear();
    if (originalNavigator) Object.defineProperty(globalThis, "navigator", originalNavigator);
    else Reflect.deleteProperty(globalThis, "navigator");
    if (originalDocument) Object.defineProperty(globalThis, "document", originalDocument);
    else Reflect.deleteProperty(globalThis, "document");
  }
});
