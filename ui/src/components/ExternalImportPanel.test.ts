// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import vue from "@vitejs/plugin-vue";
import { createServer, type Plugin } from "vite";
import { createRenderer, defineComponent, h, nextTick } from "vue";
import { createMemoryHistory, createRouter } from "vue-router";

interface NodeStub {
  type: string;
  tagName: string;
  props: Record<string, unknown>;
  children: NodeStub[];
  parent: NodeStub | null;
  value: string;
  text?: string;
  listeners: Record<string, Array<(e: unknown) => void>>;
  addEventListener: (name: string, fn: (e: unknown) => void) => void;
  removeEventListener: (name: string, fn: (e: unknown) => void) => void;
  dispatch: (name: string, event: unknown) => void;
  getRootNode: () => { activeElement: null };
}

function makeNoopRenderer() {
  const createNode = (type: string): NodeStub => {
    const node: NodeStub = {
      type,
      tagName: type.toUpperCase(),
      props: {},
      children: [],
      parent: null,
      value: "",
      listeners: {},
      addEventListener(name, fn) {
        (node.listeners[name] ||= []).push(fn);
      },
      removeEventListener(name, fn) {
        node.listeners[name] = (node.listeners[name] || []).filter((f) => f !== fn);
      },
      dispatch(name, event) {
        for (const fn of node.listeners[name] || []) fn(event);
      },
      getRootNode() {
        return { activeElement: null };
      },
    };
    return node;
  };
  return createRenderer<NodeStub, NodeStub>({
    patchProp(el, key, _prev, next) {
      if (key === "value") el.value = String(next ?? "");
      if (key.startsWith("on") && typeof next === "function") {
        const eventName = key.slice(2).toLowerCase();
        el.listeners[eventName] = [next as (e: unknown) => void];
      }
      if (next == null) delete el.props[key];
      else el.props[key] = next;
    },
    insert(child, parent, anchor) {
      if (child.parent) {
        const oldIdx = child.parent.children.indexOf(child);
        if (oldIdx >= 0) child.parent.children.splice(oldIdx, 1);
      }
      child.parent = parent;
      const idx = anchor ? parent.children.indexOf(anchor) : -1;
      if (idx >= 0) parent.children.splice(idx, 0, child);
      else parent.children.push(child);
    },
    remove(child) {
      if (!child.parent) return;
      const idx = child.parent.children.indexOf(child);
      if (idx >= 0) child.parent.children.splice(idx, 1);
      child.parent = null;
    },
    createElement(type) {
      return createNode(type);
    },
    createText(text) {
      return { ...createNode("#text"), text };
    },
    createComment(text) {
      return { ...createNode("#comment"), text };
    },
    setText(node, text) {
      node.text = text;
    },
    setElementText(el, text) {
      el.children = [{ ...createNode("#text"), parent: el, text }];
    },
    parentNode(node) {
      return node.parent;
    },
    nextSibling(node) {
      if (!node.parent) return null;
      const idx = node.parent.children.indexOf(node);
      return idx >= 0 ? (node.parent.children[idx + 1] ?? null) : null;
    },
  });
}

function walkNodes(node: NodeStub, out: NodeStub[] = []): NodeStub[] {
  out.push(node);
  for (const child of node.children) walkNodes(child, out);
  return out;
}

function textOf(node: NodeStub): string {
  if (node.text) return node.text;
  return node.children.map(textOf).join("");
}

function makeClientVuePlugin(): Plugin {
  const vuePlugin = vue() as Plugin;
  const origTransform = vuePlugin.transform;
  return {
    ...vuePlugin,
    transform:
      origTransform && typeof origTransform === "object" && "handler" in origTransform
        ? {
            ...origTransform,
            handler(code, id, options) {
              return origTransform.handler.call(this, code, id, { ...options, ssr: false });
            },
          }
        : typeof origTransform === "function"
          ? function (code, id, options) {
              return origTransform.call(this, code, id, { ...options, ssr: false });
            }
          : origTransform,
  };
}

test("ExternalImportPanel emits busy true/false and imported result, and hides page heading in embedded mode", async () => {
  let resolveImport: ((value: unknown) => void) | undefined;
  const importResult = {
    success: true,
    created: 3,
    updated: 1,
    skipped: 0,
    metadata_check: "none",
  };
  globalThis.Document = class {} as unknown as typeof Document;
  globalThis.ShadowRoot = class {} as unknown as typeof ShadowRoot;
  globalThis.window = {
    pywebview: {
      api: {
        detect_external_library: async () => ({
          success: true,
          path: "/mock/f95checker.db",
          checked: ["/mock/f95checker.db"],
        }),
        check_path: async () => ({ ok: true, reason: "" }),
        inspect_external_library: async () => ({
          success: true,
          available_sections: ["user_state", "executable_paths"],
          counts: {
            total_games: 4,
            matched_games: 1,
            new_games: 3,
            ambiguous_games: 0,
            skipped_no_identity: 0,
            dropped_paths: 0,
            covers_to_copy: 0,
          },
          warnings: [],
        }),
        import_external_library: () =>
          new Promise((resolve) => {
            resolveImport = resolve;
          }),
      },
    },
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent() {},
  } as unknown as Window & typeof globalThis;

  const server = await createServer({
    configFile: false,
    optimizeDeps: { noDiscovery: true },
    plugins: [makeClientVuePlugin()],
    server: { middlewareMode: true, watch: null, hmr: false },
    appType: "custom",
  });

  try {
    const ExternalImportPanel = (
      await server.ssrLoadModule("/src/components/ExternalImportPanel.vue")
    ).default;

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: "/", component: defineComponent({ render: () => h("div") }) },
        { path: "/updates", component: defineComponent({ render: () => h("div") }) },
      ],
    });
    await router.push("/");
    await router.isReady();

    // 1. Page variant renders the heading.
    const pageRenderer = makeNoopRenderer();
    const pageRoot = pageRenderer.createApp(
      defineComponent({
        render: () => h(ExternalImportPanel, { variant: "page" }),
      }),
    );
    pageRoot.use(router);
    const pageContainer = {
      type: "div",
      tagName: "DIV",
      props: {},
      children: [],
      parent: null,
      value: "",
      listeners: {},
      addEventListener() {},
      removeEventListener() {},
      dispatch() {},
      getRootNode: () => ({ activeElement: null }),
    };
    pageRoot.mount(pageContainer);
    await nextTick();
    assert.ok(
      walkNodes(pageContainer).some((node) => node.type === "h3" && textOf(node).includes("From another app")),
      "page variant should include the page-level heading",
    );
    assert.ok(
      walkNodes(pageContainer).some((node) => node.type === "button" && textOf(node).includes("Import Selected")),
      "page variant keeps its own Import Selected button",
    );
    pageRoot.unmount();

    // 2. Embedded variant hides the page heading, and emits busy true -> false + imported.
    const busyEvents: boolean[] = [];
    const importedEvents: unknown[] = [];
    const pendingEvents: Array<{ count: number; run: () => Promise<boolean> } | null> = [];
    const embeddedRenderer = makeNoopRenderer();
    const embeddedApp = embeddedRenderer.createApp(
      defineComponent({
        render: () =>
          h(ExternalImportPanel, {
            variant: "embedded",
            onBusy: (value: boolean) => busyEvents.push(value),
            onImported: (res: unknown) => importedEvents.push(res),
            onPendingImport: (req: { count: number; run: () => Promise<boolean> } | null) =>
              pendingEvents.push(req),
          }),
      }),
    );
    embeddedApp.use(router);
    const embeddedContainer: NodeStub = {
      type: "div",
      tagName: "DIV",
      props: {},
      children: [],
      parent: null,
      value: "",
      listeners: {},
      addEventListener() {},
      removeEventListener() {},
      dispatch() {},
      getRootNode: () => ({ activeElement: null }),
    };
    embeddedApp.mount(embeddedContainer);

    // Wait for auto-detection on mount.
    for (let i = 0; i < 6; i++) {
      await new Promise((r) => setTimeout(r, 10));
      await nextTick();
    }

    assert.equal(
      walkNodes(embeddedContainer).some((node) => node.type === "h3"),
      false,
      "embedded variant must hide the page-level heading",
    );

    const findButton = (label: string) =>
      walkNodes(embeddedContainer).find(
        (node) => node.type === "button" && textOf(node).includes(label),
      );

    const inspectBtn = findButton("Inspect Library");
    assert.ok(inspectBtn, "Inspect Library button should exist");
    inspectBtn.dispatch("click", {});
    for (let i = 0; i < 6; i++) {
      await new Promise((r) => setTimeout(r, 10));
      await nextTick();
    }

    assert.equal(
      findButton("Import Selected"),
      undefined,
      "embedded variant must hide its own Import Selected button",
    );
    const pending = pendingEvents[pendingEvents.length - 1];
    assert.ok(pending, "embedded variant should emit a pending import after inspect");
    assert.equal(pending.count, 4, "count is new plus matched games");
    const runResult = pending.run();
    await nextTick();

    assert.deepEqual(busyEvents, [true], "busy should emit true while import is running");
    assert.equal(importedEvents.length, 0);

    assert.ok(resolveImport, "import_external_library should have been called");
    resolveImport(importResult);
    for (let i = 0; i < 6; i++) {
      await new Promise((r) => setTimeout(r, 10));
      await nextTick();
    }

    assert.deepEqual(busyEvents, [true, false], "busy should emit false after import finishes");
    assert.deepEqual(importedEvents, [importResult], "imported should emit the backend result");
    assert.equal(await runResult, true, "run resolves true on success");
    assert.equal(pendingEvents[pendingEvents.length - 1], null, "pending import clears after success");
    embeddedApp.unmount();
  } finally {
    await server.close();
  }
});

test("ExternalImportPanel lists F95zone Library, scopes wishlist switch, sends option, and toggles counts", async () => {
  let inspectCounts = {
    total_games: 26,
    matched_games: 0,
    new_games: 26,
    wishlist_games: 25,
    ambiguous_games: 0,
    skipped_no_identity: 0,
    skipped_unreadable: 0,
    unusable_folders: 2,
    dropped_paths: 0,
    warnings: 0,
  };
  const importCalls: Array<{ source: unknown; path: unknown; options: unknown }> = [];
  globalThis.Document = class {} as unknown as typeof Document;
  globalThis.ShadowRoot = class {} as unknown as typeof ShadowRoot;
  globalThis.window = {
    pywebview: {
      api: {
        detect_external_library: async (source: string) => ({
          success: true,
          source,
          path:
            source === "f95zone_library"
              ? "/home/user/Downloads/f95zone-library.json"
              : source === "lewdcorner_launcher"
                ? "/home/user/.local/share/com.lewdcorner.checker/library.json"
                : "/mock/f95checker.db",
          checked:
            source === "f95zone_library"
              ? [
                  "/home/user/Downloads/f95zone-library.json",
                  "/home/user/Documents/f95zone-library.json",
                ]
              : source === "lewdcorner_launcher"
                ? ["/home/user/.local/share/com.lewdcorner.checker/library.json"]
                : ["/mock/f95checker.db"],
        }),
        check_path: async () => ({ ok: true, reason: "" }),
        inspect_external_library: async (source: string) => ({
          success: true,
          source,
          available_sections: ["metadata", "user_state", "executable_paths"],
          counts: { ...inspectCounts },
          warnings: [],
        }),
        import_external_library: async (source: string, path: string, options: Record<string, unknown>) => {
          importCalls.push({ source, path, options });
          const include = options.include_not_installed !== false;
          return {
            success: true,
            created: include ? 26 : 1,
            updated: 0,
            skipped: include ? 0 : 25,
            wishlist_games: include ? 25 : 0,
            skipped_not_installed: include ? 0 : 25,
            unusable_folders: inspectCounts.unusable_folders,
            metadata_check: "none",
          };
        },
      },
    },
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent() {},
  } as unknown as Window & typeof globalThis;

  const server = await createServer({
    configFile: false,
    optimizeDeps: { noDiscovery: true },
    plugins: [makeClientVuePlugin()],
    server: { middlewareMode: true, watch: null, hmr: false },
    appType: "custom",
  });

  const flush = async () => {
    for (let i = 0; i < 6; i++) {
      await new Promise((r) => setTimeout(r, 10));
      await nextTick();
    }
  };

  try {
    const ExternalImportPanel = (
      await server.ssrLoadModule("/src/components/ExternalImportPanel.vue")
    ).default;

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: "/", component: defineComponent({ render: () => h("div") }) },
        { path: "/updates", component: defineComponent({ render: () => h("div") }) },
      ],
    });
    await router.push("/");
    await router.isReady();

    const renderer = makeNoopRenderer();
    const app = renderer.createApp(
      defineComponent({
        render: () => h(ExternalImportPanel, { variant: "page" }),
      }),
    );
    app.use(router);
    const container: NodeStub = {
      type: "div",
      tagName: "DIV",
      props: {},
      children: [],
      parent: null,
      value: "",
      listeners: {},
      addEventListener() {},
      removeEventListener() {},
      dispatch() {},
      getRootNode: () => ({ activeElement: null }),
    };
    app.mount(container);
    await flush();

    const findButton = (label: string) =>
      walkNodes(container).find((node) => node.type === "button" && textOf(node).includes(label));
    const findSwitch = () =>
      walkNodes(container).find(
        (node) => node.type === "input" && node.props["data-testid"] === "external-include-not-installed",
      );

    // Source is listed, switch is hidden for default source (f95checker).
    const f95LibBtn = findButton("F95zone Library");
    assert.ok(f95LibBtn, "F95zone Library source button should be listed");
    assert.equal(findSwitch(), undefined, "wishlist switch must not render for other sources");

    // Select F95zone Library -> switch appears and is on by default.
    f95LibBtn.dispatch("click", {});
    await flush();
    const toggle = findSwitch();
    assert.ok(toggle, "wishlist switch should render for F95zone Library");
    assert.equal(toggle.props.checked, true, "wishlist switch should be on by default");

    // Inspect -> wishlist and unusable folder counts show when > 0.
    const inspectBtn = findButton("Inspect Library");
    assert.ok(inspectBtn);
    inspectBtn.dispatch("click", {});
    await flush();
    const previewText = textOf(container);
    assert.ok(previewText.includes("25") && previewText.includes("would be added as wishlist games"));
    assert.ok(previewText.includes("2") && previewText.includes("folders could not be used"));

    // Turn switch off, import -> include_not_installed: false is sent and result shows skipped count.
    toggle.dispatch("change", {});
    await nextTick();
    assert.equal(findSwitch()?.props.checked, false);

    const importBtn = findButton("Import Selected");
    assert.ok(importBtn);
    importBtn.dispatch("click", {});
    await flush();
    assert.equal(importCalls.length, 1);
    assert.equal(importCalls[0]?.source, "f95zone_library");
    assert.equal((importCalls[0]?.options as Record<string, unknown>).include_not_installed, false);
    const resultText = textOf(container);
    assert.ok(resultText.includes("Skipped (not on this PC): 25"));
    assert.ok(resultText.includes("2") && resultText.includes("folders could not be used"));

    // Zero counts stay hidden.
    inspectCounts = {
      ...inspectCounts,
      wishlist_games: 0,
      unusable_folders: 0,
    };
    findSwitch()?.dispatch("change", {});
    await nextTick();
    findButton("Inspect Library")?.dispatch("click", {});
    await flush();
    const zeroPreviewText = textOf(container);
    assert.equal(zeroPreviewText.includes("would be added as wishlist"), false);
    assert.equal(zeroPreviewText.includes("could not be used"), false);

    // Import with switch back on -> include_not_installed: true is sent.
    findButton("Import Selected")?.dispatch("click", {});
    await flush();
    assert.equal(importCalls.length, 2);
    assert.equal((importCalls[1]?.options as Record<string, unknown>).include_not_installed, true);

    // Select LewdCorner Launcher -> option listed, placeholder set, wishlist switch shown and sent.
    inspectCounts = {
      ...inspectCounts,
      total_games: 6,
      matched_games: 1,
      new_games: 5,
      wishlist_games: 3,
      unusable_folders: 1,
    };
    const lcBtn = findButton("LewdCorner Launcher");
    assert.ok(lcBtn, "LewdCorner Launcher source button should be listed");
    lcBtn.dispatch("click", {});
    await flush();
    const pathInput = walkNodes(container).find(
      (node) => node.type === "input" && node.props.type === "text",
    );
    assert.equal(pathInput?.props.placeholder, "Path to library.json");
    const lcToggle = findSwitch();
    assert.ok(lcToggle, "wishlist switch should render for LewdCorner Launcher");
    assert.equal(lcToggle.props.checked, true, "wishlist switch should start on for LewdCorner Launcher");

    findButton("Inspect Library")?.dispatch("click", {});
    await flush();
    const lcPreviewText = textOf(container);
    assert.ok(lcPreviewText.includes("3") && lcPreviewText.includes("would be added as wishlist games"));
    assert.ok(lcPreviewText.includes("1") && lcPreviewText.includes("folder could not be used"));

    lcToggle.dispatch("change", {});
    await nextTick();
    assert.ok(textOf(container).includes("3") && textOf(container).includes("not on this PC (will be skipped)"));

    findButton("Import Selected")?.dispatch("click", {});
    await flush();
    assert.equal(importCalls.length, 3);
    assert.equal(importCalls[2]?.source, "lewdcorner_launcher");
    assert.equal((importCalls[2]?.options as Record<string, unknown>).include_not_installed, false);

    app.unmount();
  } finally {
    await server.close();
  }
});
