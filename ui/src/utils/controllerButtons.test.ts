// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test, { after } from "node:test";
import { createServer } from "vite";

const server = await createServer({ server: { middlewareMode: true, watch: null, hmr: false }, appType: "custom" });
const { styleForPad, buttonParts, buttonPreference, buttonStyle, noteController, setButtonPreference, loadControllerButtons } =
  await server.ssrLoadModule("/src/utils/controllerButtons.ts");
after(() => server.close());

test("recognizes Sony by vendor or name", () => {
  for (const id of ["Wireless Controller (STANDARD GAMEPAD Vendor: 054c Product: 09cc)",
    "054C-0ce6-Wireless Controller", "DualSense", "DUALSHOCK 4", "PlayStation Controller"]) {
    assert.equal(styleForPad(id), "playstation");
  }
  for (const id of [undefined, "Wireless Controller", "Xbox (STANDARD GAMEPAD Vendor: 045e Product: 054c)"]) {
    assert.equal(styleForPad(id), "xbox");
  }
});

test("maps positions and preserves separators and unknown labels", () => {
  for (const [name, part] of Object.entries({
    A: { symbol: "Cross" }, B: { symbol: "Circle" }, X: { symbol: "Square" },
    Y: { symbol: "Triangle" }, Menu: { symbol: "Options" }, LB: "L1", RB: "R1",
    LT: "L2", RT: "R2", RS: "Right stick", Extra: "Extra",
  })) {
    assert.deepEqual(buttonParts(name, "xbox"), [name]);
    assert.deepEqual(buttonParts(name, "playstation"), [part]);
  }
  for (const sep of ["/", " / "]) {
    assert.deepEqual(buttonParts(`LB${sep}RB`, "playstation"), ["L1", sep, "R1"]);
    assert.deepEqual(buttonParts(`LB${sep}RB`, "xbox"), [`LB${sep}RB`]);
  }
});

test("Auto remembers changes even during a fixed override and tolerates unavailable storage", t => {
  const saved = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  t.after(() => saved ? Object.defineProperty(globalThis, "localStorage", saved) : Reflect.deleteProperty(globalThis, "localStorage"));
  const writes: string[][] = [];
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: {
    getItem: () => "bad", setItem: (...args: string[]) => writes.push(args),
  } });
  loadControllerButtons();
  assert.equal(buttonPreference.value, "auto");
  assert.equal(buttonStyle.value, "xbox");
  setButtonPreference("xbox");
  noteController("DualSense");
  noteController("DualSense");
  assert.equal(buttonStyle.value, "xbox");
  assert.deepEqual(writes, [["wlib-controller-buttons", "xbox"], ["wlib-controller-buttons-seen", "playstation"]]);
  setButtonPreference("auto");
  assert.equal(buttonStyle.value, "playstation");
  loadControllerButtons();
  assert.equal(buttonStyle.value, "xbox");
  Object.defineProperty(globalThis, "localStorage", { configurable: true, get() { throw Error("blocked"); } });
  loadControllerButtons();
  noteController("DualShock");
  assert.equal(buttonStyle.value, "playstation");
  setButtonPreference("xbox");
  assert.equal(buttonStyle.value, "xbox");
});
