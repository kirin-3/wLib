// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { after, test } from "node:test";
import vue from "@vitejs/plugin-vue";
import { createServer, type Plugin } from "vite";
import { createRenderer, h, markRaw, nextTick, shallowRef, type Component } from "vue";

// Canvas stubs that count what is drawn.
interface Stub { type: string; children: Stub[]; parent: Stub | null; images: unknown[]; getContext: () => unknown }
const element = (type: string): Stub => {
  const node: Stub = markRaw({
    type, children: [], parent: null, images: [],
    getContext: () => ({ canvas: node, fillRect() {}, drawImage: (image: unknown) => node.images.push(image) }),
  });
  return node;
};
// Frames run at once, idle work runs by hand.
const idle: Array<() => void> = [];
Object.assign(globalThis, {
  requestAnimationFrame: (run: () => void) => { run(); return 0; },
  requestIdleCallback: (run: () => void) => idle.push(run),
});
const settle = async () => {
  await nextTick();
  for (const run of idle.splice(0)) run();
  await nextTick();
};
const detach = (child: Stub) => {
  if (child.parent) child.parent.children = child.parent.children.filter((node) => node !== child);
  child.parent = null;
};
const { createApp } = createRenderer<Stub, Stub>({
  patchProp() {},
  insert(child, parent, anchor) {
    detach(child);
    const index = anchor ? parent.children.indexOf(anchor) : parent.children.length;
    parent.children.splice(index, 0, child);
    child.parent = parent;
  },
  remove: detach,
  createElement: element,
  createText: () => element("#text"),
  createComment: () => element("#comment"),
  setText() {},
  setElementText() {},
  parentNode: (node) => node.parent,
  nextSibling: (node) => node.parent?.children[node.parent.children.indexOf(node) + 1] ?? null,
});
const canvases = (node: Stub): Stub[] => [...(node.type === "canvas" ? [node] : []), ...node.children.flatMap(canvases)];

// Client render functions, not the SSR ones that ssrLoadModule asks for.
const plugin = vue() as Plugin;
const transform = plugin.transform as { handler: (this: unknown, code: string, id: string, options?: object) => unknown };
const clientVue = {
  ...plugin,
  transform: { ...transform, handler(this: unknown, code: string, id: string, options?: object) { return transform.handler.call(this, code, id, { ...options, ssr: false }); } },
} as Plugin;
const server = await createServer({ configFile: false, plugins: [clientVue], server: { middlewareMode: true, watch: null, hmr: false }, optimizeDeps: { noDiscovery: true }, appType: "custom" });
after(() => server.close());
const { default: CoverBackdrop } = await server.ssrLoadModule("/src/components/CoverBackdrop.vue") as { default: Component };

test("the backdrop is drawn once per cover and goes away with it", async () => {
  const image = (name: string) => ({ name }) as unknown as HTMLImageElement;
  const cover = shallowRef<{ image: HTMLImageElement; src: string } | null>(null);
  const root = element("root");
  const app = createApp({ render: () => h(CoverBackdrop, { cover: cover.value }) });
  app.mount(root);
  assert.equal(canvases(root).length, 0, "no cover, no backdrop");

  const first = image("first");
  cover.value = { image: first, src: "/a.png" };
  await settle();
  const [dark, light] = canvases(root);
  assert.ok(dark && light);
  assert.deepEqual(dark.images, [first], "the cover is drawn once");
  assert.deepEqual(light.images, [dark], "the light copy comes from the first canvas, not from the cover");

  // The same cover loads again, for example in another element.
  cover.value = { image: image("first again"), src: "/a.png" };
  await settle();
  assert.equal(dark.images.length, 1, "the same cover is not drawn again");

  const second = image("second");
  cover.value = { image: second, src: "/b.png" };
  await settle();
  assert.deepEqual(dark.images, [first, second], "a new cover is drawn");

  // A cover that goes away before the window is idle is not drawn.
  cover.value = { image: image("third"), src: "/c.png" };
  await nextTick();
  cover.value = { image: second, src: "/b.png" };
  await settle();
  assert.deepEqual(dark.images, [first, second, second], "only the last cover is drawn");

  // The cover fails to load, or the game has none.
  cover.value = null;
  await settle();
  assert.equal(canvases(root).length, 0, "a failed cover leaves no backdrop");
  cover.value = { image: second, src: "/b.png" };
  await settle();
  assert.deepEqual(canvases(root)[0]?.images, [second], "it is drawn again when the cover comes back");
  app.unmount();
});
