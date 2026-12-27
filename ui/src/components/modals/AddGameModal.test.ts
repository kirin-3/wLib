// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import vue from "@vitejs/plugin-vue";
import { createServer, type Plugin } from "vite";
import { createRenderer, defineComponent, h, nextTick, ref } from "vue";
import { createMemoryHistory, createRouter } from "vue-router";
import type { InstallArchiveRequest } from "../../utils/installArchive";

interface NodeStub {
  type: string;
  tagName: string;
  props: Record<string, unknown>;
  children: NodeStub[];
  parent: NodeStub | null;
  value: string;
  text?: string;
  options: NodeStub[];
  selectedIndex: number;
  listeners: Record<string, Array<(e: unknown) => void>>;
  addEventListener: (name: string, fn: (e: unknown) => void) => void;
  removeEventListener: (name: string, fn: (e: unknown) => void) => void;
  dispatch: (name: string, event: unknown) => void;
  focus: () => void;
  querySelectorAll: () => NodeStub[];
  getRootNode?: () => { activeElement: null };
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
      options: [],
      selectedIndex: -1,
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
      focus() {},
      querySelectorAll() {
        return [];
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


const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

// The answer of `lookup_add_game_input` for the links these tests type.
function lookupStub(query: string): Record<string, unknown> {
  const identity = (site: string, id: string, url: string, label: string) => ({
    success: true,
    catalog: "ready",
    kind: "identity",
    identity: { key: `${site}:${id}`, site, id, url, label, enabled: true },
    existing: null,
    candidate: null,
  });
  const f95 = /f95zone\.to\/threads\/(?:[^/]*\.)?(\d+)/.exec(query);
  if (f95) return identity("f95", f95[1]!, `https://f95zone.to/threads/${f95[1]}/`, "F95Zone");
  const vndb = /vndb\.org\/(v\d+)/.exec(query);
  if (vndb) return identity("vndb", vndb[1]!, `https://vndb.org/${vndb[1]}`, "VNDB");
  const dlsite = /product_id\/(RJ\d+)/.exec(query);
  if (dlsite) return identity("dlsite", dlsite[1]!, `https://www.dlsite.com/maniax/work/=/product_id/${dlsite[1]}.html`, "DLsite");
  if (/^https?:\/\//.test(query)) {
    const url = new URL(query);
    return { success: true, catalog: "ready", kind: "bookmark", bookmark: { url: url.href, host: url.host } };
  }
  return { success: true, catalog: "ready", kind: "text", results: [] };
}

// Type in the shared input and wait for its lookup.
async function enterLookup(root: NodeStub, text: string) {
  const input = walkNodes(root).find((node) => node.props.id === "add-game-lookup");
  assert.ok(input, "shared input");
  input.value = text;
  (input.props.onInput as (event: unknown) => void)({ target: input });
  await sleep(260);
  await nextTick();
}

// Choose the first suggestion of `kind`.
async function chooseLookup(root: NodeStub, kind: string) {
  const option = walkNodes(root).find((node) => node.props["data-lookup-option"] === kind);
  assert.ok(option, `suggestion ${kind}`);
  await (option.props.onClick as () => Promise<void> | void)();
  await nextTick();
  await sleep(15);
}

// The URL of a selected item ("" when not selected) and the selected page URLs.
function selectedUrl(root: NodeStub, key: string): string {
  const item = walkNodes(root).find((node) => node.props["data-selected-item"] === key);
  if (!item) return "";
  const span = item.children.find((child) => typeof child.props.title === "string");
  return String(span?.props.title ?? "");
}
function selectedPages(root: NodeStub): string {
  return walkNodes(root)
    .map((node) => String(node.props["data-selected-item"] ?? ""))
    .filter((key) => key.startsWith("page:"))
    .map((key) => key.slice(5))
    .join("\n");
}

async function checkAddGameModal(scenario: "save" | "archive") {
  const globals = globalThis as Record<string, unknown>;
  globals.Document = class {};
  globals.ShadowRoot = class {};
  const addGameCalls: unknown[][] = [];
  const archiveRequests: CustomEvent<InstallArchiveRequest>[] = [];
  const windowListeners: Record<string, Array<(event: Event) => void>> = {};
  globalThis.window = {
    pywebview: {
      api: {
        get_settings: async () => ({ lc_enabled: false }),
        get_add_game_values: async () => ({ success: true, values: { title: "Store", tags: "store", coverImage: "https://store/cover" } }),
        lookup_add_game_input: async (query: string) => lookupStub(query),
        get_platform_capabilities: async () => ({
          os: "linux",
          rpgmaker_linux: false,
          sandbox: "bwrap",
          steam: false,
          locale_emulator: false,
          gamemode: false,
          mangohud: false,
          gamescope: false,
        }),
        // No catalog entry: the thread adds no values of its own here.
        lookup_lc_partner: async () => ({}),
        add_game: async (...args: unknown[]) => {
          addGameCalls.push(args);
          return { success: true, id: addGameCalls.length };
        },
      },
    },
    addEventListener(type: string, listener: (event: Event) => void) {
      (windowListeners[type] ||= []).push(listener);
    },
    removeEventListener(type: string, listener: (event: Event) => void) {
      windowListeners[type] = (windowListeners[type] || []).filter((item) => item !== listener);
    },
    dispatchEvent(event: Event) {
      if (event.type === "wlib-install-archive") archiveRequests.push(event as CustomEvent<InstallArchiveRequest>);
      for (const listener of windowListeners[event.type] || []) listener(event);
    },
  } as unknown as Window & typeof globalThis;

  const vuePlugin = vue() as Plugin;
  const origTransform = vuePlugin.transform;
  const clientVuePlugin: Plugin = {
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
  const server = await createServer({
    configFile: false,
    optimizeDeps: { noDiscovery: true },
    plugins: [clientVuePlugin],
    server: { middlewareMode: true, watch: null, hmr: false, ws: false },
    appType: "custom",
  });
  try {
    const { extensionAddQuery } = await server.ssrLoadModule("/src/utils/storeLinks.ts");
    const { api } = await server.ssrLoadModule("/src/services/api.ts");
    const AddGameModal = (await server.ssrLoadModule("/src/components/modals/AddGameModal.vue")).default;

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: "/", component: { template: "<div />" } }],
    });
    const dlsiteLink = {
      source: "dlsite" as const,
      id: "RJ01609862",
      url: "https://www.dlsite.com/maniax/work/=/product_id/RJ01609862.html",
    };
    await router.push({
      path: "/",
      query: extensionAddQuery({
        title: "Summer Witches!",
        original_title: "なつまじょ！ -二人の魔女と真夏の田舎生活-",
        developer: "Yumiyanomori",
        tags: ["Married Person", "Married Woman"],
        links: [dlsiteLink],
        // A catalog-only partner: offered, never saved unless selected.
        suggested_links: [{ source: "vndb", id: "v99", url: "https://vndb.org/v99" }],
      }),
    });
    await router.isReady();

    const isOpen = ref(true);
    const savedPayloads: Record<string, unknown>[] = [];
    const Host = defineComponent({
      setup() {
        return () =>
          h(AddGameModal, {
            modelValue: isOpen.value,
            "onUpdate:modelValue": (value: boolean) => {
              isOpen.value = value;
            },
            onSave: async (payload: Record<string, unknown>) => {
              savedPayloads.push(payload);
              await api.addGame(
                String(payload.title || ""),
                String(payload.exe_path || ""),
                String(payload.f95_url || ""),
                String(payload.version || ""),
                String(payload.cover_image || ""),
                String(payload.tags || ""),
                String(payload.rating || ""),
                String(payload.developer || ""),
                String(payload.engine || ""),
                false,
                false,
                false,
                "",
                "",
                (payload.launch_mode as "auto") || "auto",
                String(payload.command_line_args || ""),
                (payload.links as typeof dlsiteLink[]) || [],
                String(payload.lc_url || ""),
                "",
                String(payload.lc_dismissed || ""),
                payload.thread_completed as boolean | undefined,
                (payload.screenshots as string[]) || [],
                payload.thread_onhold as boolean | undefined,
                payload.thread_abandoned as boolean | undefined,
                String(payload.thread_states_seen_at || ""),
                String(payload.original_title || ""),
              );
            },
          });
      },
    });

    const container: NodeStub = {
      type: "root",
      tagName: "ROOT",
      props: {},
      children: [],
      parent: null,
      value: "",
      options: [],
      selectedIndex: -1,
      listeners: {},
      addEventListener() {},
      removeEventListener() {},
      dispatch() {},
      focus() {},
      querySelectorAll() {
        return [];
      },
      getRootNode() {
        return { activeElement: null };
      },
    };
    const app = makeNoopRenderer().createApp(Host);
    app.use(router);
    app.mount(container);
    await nextTick();
    await new Promise((resolve) => setTimeout(resolve, 10));

    // original_title is hidden: no input shows or edits it.
    const nodes = walkNodes(container);
    const inputs = nodes.filter((node) => node.type === "input");
    assert.ok(inputs.some((input) => input.value === "Summer Witches!"));
    assert.ok(inputs.some(input => input.value === "https://store/cover"));
    assert.ok(inputs.some(input => input.value.includes("Married Person")));
    assert.ok(
      !inputs.some((input) => input.value.includes("なつまじょ")),
      "original_title should not be rendered in a visible input",
    );

    if (scenario === "archive") {
      await enterLookup(container, "  https://f95zone.to/threads/123/ ");
      await chooseLookup(container, "identity");
      await enterLookup(container, "https://vndb.org/v17");
      await chooseLookup(container, "identity");
      const installButton = walkNodes(container).find(
        (node) => node.type === "button" && textOf(node).includes("Install from archive"),
      );
      assert.ok(installButton && typeof installButton.props.onClick === "function");
      await (installButton.props.onClick as () => Promise<void>)();
      await nextTick();

      assert.equal(isOpen.value, false);
      assert.deepEqual(router.currentRoute.value.query, {});
      assert.equal(archiveRequests.length, 1);
      const seed = archiveRequests[0]!.detail.seed;
      assert.ok(seed);
      assert.deepEqual(seed.links, [dlsiteLink, "https://vndb.org/v17"]);
      assert.equal(seed.f95Url, "https://f95zone.to/threads/123/");
      assert.equal(seed.title, "Summer Witches!");
      assert.equal(archiveRequests[0]!.detail.returnToAddGame, true);
      assert.equal(addGameCalls.length, 0);

      // Cancel in the installer: the dialog opens again with the same edits, and nothing was added.
      const handoff = (installed: boolean) => {
        const event = { type: "wlib-add-game-handoff", detail: { installed } } as unknown as Event;
        (window as unknown as { dispatchEvent: (e: Event) => void }).dispatchEvent(event);
      };
      handoff(false);
      await nextTick();
      await sleep(5);
      assert.equal(isOpen.value, true);
      assert.equal(selectedUrl(container, "f95"), "https://f95zone.to/threads/123/");
      assert.equal(selectedPages(container), "https://vndb.org/v17");
      assert.ok(walkNodes(container).some((node) => node.type === "input" && node.value === "Summer Witches!"));
      assert.equal(addGameCalls.length, 0);

      // Hand it over again; this time the install adds the game: the draft is gone.
      const installAgain = walkNodes(container).find(
        (node) => node.type === "button" && textOf(node).includes("Install from archive"),
      )!;
      await (installAgain.props.onClick as () => Promise<void>)();
      await nextTick();
      assert.equal(isOpen.value, false);
      assert.equal(archiveRequests.length, 2);
      handoff(true);
      await nextTick();
      assert.equal(isOpen.value, false);
      isOpen.value = true;
      await nextTick();
      assert.equal(selectedUrl(container, "f95"), "");
      app.unmount();
      return;
    }

    const suggestion = nodes.find((node) => node.props["data-identity"] === "vndb:v99");
    assert.ok(suggestion, "catalog suggestion shown");
    assert.equal(suggestion.props["aria-pressed"], false);

    // Click "Save to library" and verify original_title reaches add_game.
    const saveButton = nodes.find(
      (node) => node.type === "button" && textOf(node).includes("Save to library"),
    );
    assert.ok(saveButton && typeof saveButton.props.onClick === "function");
    (saveButton.props.onClick as () => void)();
    await nextTick();
    await new Promise((resolve) => setTimeout(resolve, 10));

    assert.equal(savedPayloads.length, 1);
    assert.equal(savedPayloads[0]!.title, "Summer Witches!");
    // Only the page's own link is saved.
    assert.deepEqual(savedPayloads[0]!.links, [dlsiteLink]);
    assert.equal(savedPayloads[0]!.original_title, "なつまじょ！ -二人の魔女と真夏の田舎生活-");
    assert.equal(addGameCalls.length, 1);
    assert.equal(addGameCalls[0]![0], "Summer Witches!");
    assert.equal(addGameCalls[0]![25], "なつまじょ！ -二人の魔女と真夏の田舎生活-");

    // Closing resets original_title; reopening for a manual add emits "".
    isOpen.value = false;
    await nextTick();
    await router.replace({ path: "/", query: {} });
    isOpen.value = true;
    await nextTick();

    const reopenedNodes = walkNodes(container);
    const titleInput = reopenedNodes.find(
      (node) => node.type === "input" && node.props.id === "add-game-title",
    );
    const exeInput = reopenedNodes.find(
      (node) => node.type === "input" && node.props.placeholder === "/path/to/game.exe",
    );
    assert.ok(titleInput);
    assert.ok(exeInput);
    const setInputValue = (input: NodeStub, value: string) => {
      input.value = value;
      input.dispatch("input", { target: input });
      const handler = input.props["onUpdate:modelValue"];
      if (typeof handler === "function") (handler as (v: string) => void)(value);
    };
    setInputValue(titleInput, "Manual Game");
    setInputValue(exeInput, "/games/manual.sh");
    await nextTick();

    const reopenedSave = walkNodes(container).find(
      (node) => node.type === "button" && textOf(node).includes("Save to library"),
    );
    assert.ok(reopenedSave && typeof reopenedSave.props.onClick === "function");
    (reopenedSave.props.onClick as () => void)();
    await nextTick();
    await new Promise((resolve) => setTimeout(resolve, 10));

    assert.equal(savedPayloads.length, 2);
    assert.equal(savedPayloads[1]!.original_title, "");
    assert.equal(addGameCalls.length, 2);
    assert.equal(addGameCalls[1]![25], "");

    app.unmount();
  } finally {
    await server.close();
    delete (globalThis as { window?: unknown }).window;
    delete globals.Document;
    delete globals.ShadowRoot;
  }
}

test("AddGameModal carries hidden original_title from query to addGame and clears it on reset", () =>
  checkAddGameModal("save"));

test("AddGameModal carries typed site pages into the archive seed after closing", () =>
  checkAddGameModal("archive"));

async function runMatchScenario(options: {
  initialF95?: string;
  exePath: string;
  guessTitle: string;
  matchResponse: Record<string, unknown>;
}) {
  const lookupCalls: string[] = [];
  const matchCalls: unknown[][] = [];
  const g = globalThis as Record<string, unknown>;
  g.Document = class {};
  g.ShadowRoot = class {};
  globalThis.window = {
    pywebview: {
      api: {
        get_settings: async () => ({ lc_enabled: true }),
        lookup_add_game_input: async (query: string) => lookupStub(query),
        get_platform_capabilities: async () => ({
          os: "linux",
          rpgmaker_linux: false,
          sandbox: "bwrap",
          steam: false,
          locale_emulator: false,
          gamemode: false,
          mangohud: false,
          gamescope: false,
        }),
        check_path: async () => ({ exists: true, is_file: true }),
        inspect_game_path: async (path: string) => ({
          success: true,
          title: options.guessTitle,
          version: "0.8",
          engine: "Ren'Py",
          exe_path: path,
        }),
        match_game_names: async (items: unknown[]) => {
          matchCalls.push(items);
          return options.matchResponse;
        },
        lookup_lc_partner: async (url: string) => {
          lookupCalls.push(url);
          return { success: true, f95_url: url, lc_url: "" };
        },
      },
    },
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent() {},
  } as unknown as Window & typeof globalThis;

  const vuePlugin = vue() as Plugin;
  const origTransform = vuePlugin.transform;
  const clientVuePlugin: Plugin = {
    ...vuePlugin,
    transform:
      origTransform && typeof origTransform === "object" && "handler" in origTransform
        ? {
            ...origTransform,
            handler(code, id, opts) {
              return origTransform.handler.call(this, code, id, { ...opts, ssr: false });
            },
          }
        : typeof origTransform === "function"
          ? function (code, id, opts) {
              return origTransform.call(this, code, id, { ...opts, ssr: false });
            }
          : origTransform,
  };
  const server = await createServer({
    configFile: false,
    optimizeDeps: { noDiscovery: true },
    plugins: [clientVuePlugin],
    server: { middlewareMode: true, watch: null, hmr: false, ws: false },
    appType: "custom",
  });
  try {
    const AddGameModal = (await server.ssrLoadModule("/src/components/modals/AddGameModal.vue")).default;
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: "/", component: { template: "<div />" } }],
    });
    await router.push("/");
    await router.isReady();

    const isOpen = ref(true);
    const Host = defineComponent({
      setup() {
        return () => h(AddGameModal, { modelValue: isOpen.value });
      },
    });
    const renderer = makeNoopRenderer();
    const container = renderer.createApp(Host);
    container.use(router);
    const root: NodeStub = {
      type: "div",
      tagName: "DIV",
      props: {},
      children: [],
      parent: null,
      value: "",
      options: [],
      selectedIndex: -1,
      listeners: {},
      addEventListener() {},
      removeEventListener() {},
      dispatch() {},
      focus() {},
      querySelectorAll: () => [],
    };
    container.mount(root);
    await nextTick();
    await new Promise((resolve) => setTimeout(resolve, 15));

    try {
      const setInput = (input: NodeStub, value: string) => {
        input.value = value;
        input.dispatch("input", { target: input });
      };

      const findById = (id: string) =>
        walkNodes(root).find((node) => node.props.id === id);

      if (options.initialF95) {
        await enterLookup(root, options.initialF95);
        await chooseLookup(root, "identity");
      }

      const exeInput = walkNodes(root).find(
        (node) => node.type === "input" && node.props.placeholder === "/path/to/game.exe",
      );
      assert.ok(exeInput);
      setInput(exeInput, options.exePath);
      const onChange = exeInput.props.onChange;
      assert.equal(typeof onChange, "function");
      (onChange as (e: unknown) => void)({ target: exeInput });
      await nextTick();
      await new Promise((resolve) => setTimeout(resolve, 25));

      return {
        root,
        findById,
        lookupCalls,
        matchCalls,
        changeExe: async (path: string) => {
          setInput(exeInput, path);
          (onChange as (e: unknown) => void)({ target: exeInput });
          await nextTick();
        },
        cleanup: async () => {
          container.unmount();
          await server.close();
          delete g.window;
          delete g.Document;
          delete g.ShadowRoot;
        },
      };
    } catch (innerError) {
      container.unmount();
      throw innerError;
    }
  } catch (error) {
    await server.close();
    delete g.window;
    delete g.Document;
    delete g.ShadowRoot;
    throw error;
  }
}

test("AddGameModal fills only the selected identity from a sure match and starts catalog lookup", async () => {
  const ctx = await runMatchScenario({
    exePath: "/games/Eternum-0.8-pc/Eternum.exe",
    guessTitle: "Eternum",
    matchResponse: {
      success: true,
      results: [
        {
          status: "sure",
          version: "0.8",
          conflict: null,
          match: {
            key: "g:eternum",
            title: "Eternum",
            sites: ["f95", "lc", "steam"],
            score: 1,
            f95_url: "https://f95zone.to/threads/94189/",
            lc_url: "https://lewdcorner.com/threads/12004/",
            links: [
              { source: "steam", id: "2901100", url: "https://store.steampowered.com/app/2901100/" },
            ],
            conflict: null,
          },
          candidates: [],
        },
      ],
    },
  });
  try {
    // One selected identity; the LC thread and Steam stay catalog partners.
    assert.equal(selectedUrl(ctx.root, "f95"), "https://f95zone.to/threads/94189/");
    assert.equal(selectedUrl(ctx.root, "lc"), "");
    assert.equal(selectedPages(ctx.root), "");
    assert.deepEqual(ctx.lookupCalls, ["https://f95zone.to/threads/94189/"]);
    await ctx.changeExe("");
    assert.equal(selectedUrl(ctx.root, "f95"), "");
  } finally {
    await ctx.cleanup();
  }
});

test("AddGameModal keeps a typed F95 URL when a sure match arrives", async () => {
  const ctx = await runMatchScenario({
    initialF95: "https://f95zone.to/threads/77777/",
    exePath: "/games/Eternum-0.8-pc/Eternum.exe",
    guessTitle: "Eternum",
    matchResponse: {
      success: true,
      results: [
        {
          status: "sure",
          version: "0.8",
          conflict: null,
          match: {
            key: "g:eternum",
            title: "Eternum",
            sites: ["f95", "lc"],
            score: 1,
            f95_url: "https://f95zone.to/threads/94189/",
            lc_url: "https://lewdcorner.com/threads/12004/",
            links: [],
            conflict: null,
          },
          candidates: [],
        },
      ],
    },
  });
  try {
    // The typed URL stays selected; the match fills nothing else by default.
    assert.equal(selectedUrl(ctx.root, "f95"), "https://f95zone.to/threads/77777/");
    assert.equal(selectedUrl(ctx.root, "lc"), "");
  } finally {
    await ctx.cleanup();
  }
});

test("AddGameModal shows candidate buttons for unsure matches and fills fields on click", async () => {
  const ctx = await runMatchScenario({
    exePath: "/games/Quest-1.2/Game.exe",
    guessTitle: "Quest",
    matchResponse: {
      success: true,
      results: [
        {
          status: "unsure",
          version: "1.2",
          conflict: null,
          match: null,
          candidates: [
            {
              key: "g:q1",
              title: "Quest of Shadows",
              sites: ["f95"],
              score: 0.85,
              f95_url: "https://f95zone.to/threads/210001/",
              lc_url: "",
              links: [],
              conflict: null,
            },
            {
              key: "g:q2",
              title: "Quest for Glory",
              sites: ["f95", "lc"],
              score: 0.82,
              f95_url: "https://f95zone.to/threads/210002/",
              lc_url: "https://lewdcorner.com/threads/31002/",
              links: [],
              conflict: null,
            },
          ],
        },
      ],
    },
  });
  try {
    const buttons = walkNodes(ctx.root).filter(
      (node) => node.type === "button" && textOf(node).includes("Quest of Shadows"),
    );
    assert.equal(buttons.length, 1);
    const click = buttons[0]!.props.onClick;
    assert.equal(typeof click, "function");
    (click as () => void)();
    await nextTick();
    await new Promise((resolve) => setTimeout(resolve, 15));
    assert.equal(selectedUrl(ctx.root, "f95"), "https://f95zone.to/threads/210001/");
  } finally {
    await ctx.cleanup();
  }
});

test("AddGameModal shows a conflict note and leaves fields empty when match is already in library", async () => {
  const ctx = await runMatchScenario({
    exePath: "/games/Eternum-0.8-pc/Eternum.exe",
    guessTitle: "Eternum",
    matchResponse: {
      success: true,
      results: [
        {
          status: "sure",
          version: "0.8",
          conflict: { id: 42, title: "Eternum" },
          match: {
            key: "g:eternum",
            title: "Eternum",
            sites: ["f95"],
            score: 1,
            f95_url: "https://f95zone.to/threads/94189/",
            lc_url: "",
            links: [],
            conflict: { id: 42, title: "Eternum" },
          },
          candidates: [],
        },
      ],
    },
  });
  try {
    assert.equal(selectedUrl(ctx.root, "f95"), "");
    const conflictNode = walkNodes(ctx.root).find(
      (node) => "data-match-conflict" in node.props,
    );
    assert.ok(conflictNode);
    assert.ok(textOf(conflictNode).includes("Already in your library as Eternum"));
  } finally {
    await ctx.cleanup();
  }
});

test("AddGameModal allows title-only saves, shows ownership state, warns without blocking same titles, and rejects exact DLsite duplicates", async () => {
  const g = globalThis as Record<string, unknown>;
  g.Document = class {};
  g.ShadowRoot = class {};
  const existingGames = [
    {
      id: 7,
      title: "Nightfall",
      f95_url: "",
      lc_url: "",
      links: [{ source: "dlsite" as const, id: "RJ01609862", url: "https://www.dlsite.com/maniax/work/=/product_id/RJ01609862.html" }],
    },
  ];
  const savedPayloads: Record<string, unknown>[] = [];
  const openedIds: number[] = [];

  globalThis.window = {
    pywebview: {
      api: {
        get_settings: async () => ({ lc_enabled: false }),
        lookup_add_game_input: async (query: string) => lookupStub(query),
        get_platform_capabilities: async () => ({
          os: "linux",
          rpgmaker_linux: false,
          sandbox: "bwrap",
          steam: false,
          locale_emulator: false,
          gamemode: false,
          mangohud: false,
          gamescope: false,
        }),
      },
    },
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent() {},
  } as unknown as Window & typeof globalThis;

  const vuePlugin = vue() as Plugin;
  const origTransform = vuePlugin.transform;
  const clientVuePlugin: Plugin = {
    ...vuePlugin,
    transform:
      origTransform && typeof origTransform === "object" && "handler" in origTransform
        ? {
            ...origTransform,
            handler(code, id, opts) {
              return origTransform.handler.call(this, code, id, { ...opts, ssr: false });
            },
          }
        : typeof origTransform === "function"
          ? function (code, id, opts) {
              return origTransform.call(this, code, id, { ...opts, ssr: false });
            }
          : origTransform,
  };
  const server = await createServer({
    configFile: false,
    optimizeDeps: { noDiscovery: true },
    plugins: [clientVuePlugin],
    server: { middlewareMode: true, watch: null, hmr: false, ws: false },
    appType: "custom",
  });
  try {
    const AddGameModal = (await server.ssrLoadModule("/src/components/modals/AddGameModal.vue")).default;
    const { addGameErrorFromResult } = await server.ssrLoadModule("/src/utils/addGameForm.ts");
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: "/", component: { template: "<div />" } }],
    });
    await router.push("/");
    await router.isReady();

    const isOpen = ref(true);
    const modalError = ref<Record<string, unknown> | null>(null);
    const Host = defineComponent({
      setup() {
        return () =>
          h(AddGameModal, {
            modelValue: isOpen.value,
            error: modalError.value,
            existingGames,
            "onUpdate:modelValue": (value: boolean) => {
              isOpen.value = value;
            },
            onOpenGame: (gameId: number) => {
              openedIds.push(gameId);
            },
            onSave: (payload: Record<string, unknown>) => {
              const links = (payload.links as unknown[]) ?? [];
              const hasDuplicateDlsite = links.some(
                (item) => typeof item === "string" && item.includes("RJ01609862"),
              );
              if (hasDuplicateDlsite) {
                modalError.value = addGameErrorFromResult(
                  {
                    error_code: "duplicate_url",
                    existing_game_id: 7,
                    existing_title: "Nightfall",
                  },
                  payload,
                  existingGames,
                );
                return;
              }
              savedPayloads.push(payload);
              isOpen.value = false;
            },
          });
      },
    });
    const root: NodeStub = {
      type: "div",
      tagName: "DIV",
      props: {},
      children: [],
      parent: null,
      value: "",
      options: [],
      selectedIndex: -1,
      listeners: {},
      addEventListener() {},
      removeEventListener() {},
      dispatch() {},
      focus() {},
      querySelectorAll: () => [],
    };
    const app = makeNoopRenderer().createApp(Host);
    app.use(router);
    app.mount(root);
    await nextTick();
    await new Promise((resolve) => setTimeout(resolve, 15));

    const findById = (id: string) => walkNodes(root).find((node) => node.props.id === id);
    const setInput = (input: NodeStub, value: string) => {
      input.value = value;
      input.dispatch("input", { target: input });
    };

    // Visible ownership choice and resulting state before saving.
    const summary = walkNodes(root).find((node) => "data-ownership-summary" in node.props);
    assert.ok(summary);
    assert.ok(textOf(summary).includes("Wishlist and not installed"));

    const ownershipSelect = findById("add-game-ownership");
    assert.ok(ownershipSelect && typeof ownershipSelect.props.onChange === "function");
    ownershipSelect.value = "owned";
    (ownershipSelect.props.onChange as (e: unknown) => void)({ target: ownershipSelect });
    await nextTick();
    assert.ok(textOf(walkNodes(root).find((node) => "data-ownership-summary" in node.props)!).includes("Owned and not installed"));

    // Same title triggers a non-blocking warning with Open existing + Continue.
    const titleInput = findById("add-game-title");
    assert.ok(titleInput);
    setInput(titleInput, "  nightfall ");
    await nextTick();

    const warning = walkNodes(root).find((node) => "data-title-warning" in node.props);
    assert.ok(warning);
    assert.ok(textOf(warning).includes("Nightfall"));
    const openBtn = walkNodes(warning).find((node) => node.type === "button" && textOf(node).includes("Open existing"));
    const continueBtn = walkNodes(warning).find((node) => node.type === "button" && textOf(node).includes("Continue"));
    assert.ok(openBtn && continueBtn);
    (openBtn.props.onClick as () => void)();
    assert.deepEqual(openedIds, [7]);

    (continueBtn.props.onClick as () => void)();
    await nextTick();
    assert.equal(walkNodes(root).find((node) => "data-title-warning" in node.props), undefined);

    // Save succeeds with empty exe_path and explicit ownership.
    const saveButton = walkNodes(root).find(
      (node) => node.type === "button" && textOf(node).includes("Save to library"),
    );
    assert.ok(saveButton);
    (saveButton.props.onClick as () => void)();
    await nextTick();
    assert.equal(savedPayloads.length, 1);
    assert.equal(savedPayloads[0]!.title, "nightfall");
    assert.equal(savedPayloads[0]!.exe_path, "");
    assert.equal(savedPayloads[0]!.ownership, "owned");

    // Reopen and attempt a different title with the existing DLsite work ID.
    isOpen.value = true;
    await nextTick();
    const titleInput2 = findById("add-game-title");
    assert.ok(titleInput2);
    setInput(titleInput2, "Completely Different Title");
    await enterLookup(root, "https://www.dlsite.com/maniax/work/=/product_id/RJ01609862.html");
    await chooseLookup(root, "identity");

    const saveButton2 = walkNodes(root).find(
      (node) => node.type === "button" && textOf(node).includes("Save to library"),
    );
    assert.ok(saveButton2);
    (saveButton2.props.onClick as () => void)();
    await nextTick();

    assert.equal(savedPayloads.length, 1, "Exact DLsite duplicate must not save");
    const siteError = findById("add-game-site-error");
    assert.ok(siteError);
    assert.ok(textOf(siteError).includes("Already in your library as “Nightfall”"));
    const openDupBtn = walkNodes(siteError).find(
      (node) => node.type === "button" && textOf(node).includes("Open the game"),
    );
    assert.ok(openDupBtn);
    (openDupBtn.props.onClick as () => void)();
    assert.deepEqual(openedIds, [7, 7]);

    app.unmount();
  } finally {
    await server.close();
    delete g.window;
    delete g.Document;
    delete g.ShadowRoot;
  }
});


test("AddGameModal confirms unknown hosts as bookmarks, cancels cleanly with focus return, and supports label/edit/open/remove", async () => {
  const g = globalThis as Record<string, unknown>;
  g.Document = class {};
  g.ShadowRoot = class {};
  const openedUrls: string[] = [];
  const savedPayloads: Record<string, unknown>[] = [];
  const focusedIds: string[] = [];

  globalThis.window = {
    pywebview: {
      api: {
        get_settings: async () => ({ lc_enabled: false }),
        lookup_add_game_input: async (query: string) => lookupStub(query),
        get_platform_capabilities: async () => ({
          os: "linux",
          rpgmaker_linux: false,
          sandbox: "bwrap",
          steam: false,
          locale_emulator: false,
          gamemode: false,
          mangohud: false,
          gamescope: false,
        }),
        classify_manual_link: async (url: string) => {
          if (url.includes("product_id/BAD")) {
            return {
              success: false,
              kind: "malformed_known_site",
              site: "dlsite",
              error_code: "malformed_known_site",
              error: "This is not a supported DLsite page URL.",
            };
          }
          return {
            success: true,
            kind: "unknown_host",
            url,
            host: "indie.example",
            error_code: "unknown_site",
          };
        },
        open_in_browser: async (url: string) => {
          openedUrls.push(url);
          return { success: true };
        },
      },
    },
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent() {},
  } as unknown as Window & typeof globalThis;

  const vuePlugin = vue() as Plugin;
  const origTransform = vuePlugin.transform;
  const clientVuePlugin: Plugin = {
    ...vuePlugin,
    transform:
      origTransform && typeof origTransform === "object" && "handler" in origTransform
        ? {
            ...origTransform,
            handler(code, id, opts) {
              return origTransform.handler.call(this, code, id, { ...opts, ssr: false });
            },
          }
        : typeof origTransform === "function"
          ? function (code, id, opts) {
              return origTransform.call(this, code, id, { ...opts, ssr: false });
            }
          : origTransform,
  };
  const server = await createServer({
    configFile: false,
    optimizeDeps: { noDiscovery: true },
    plugins: [clientVuePlugin],
    server: { middlewareMode: true, watch: null, hmr: false, ws: false },
    appType: "custom",
  });
  try {
    const AddGameModal = (await server.ssrLoadModule("/src/components/modals/AddGameModal.vue")).default;
    const { addGameErrorFromResult } = await server.ssrLoadModule("/src/utils/addGameForm.ts");
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: "/", component: { template: "<div />" } }],
    });
    await router.push("/");
    await router.isReady();

    const isOpen = ref(true);
    const modalError = ref<Record<string, unknown> | null>(null);
    const Host = defineComponent({
      setup() {
        return () =>
          h(AddGameModal, {
            modelValue: isOpen.value,
            error: modalError.value,
            "onUpdate:modelValue": (value: boolean) => {
              isOpen.value = value;
            },
            onSave: (payload: Record<string, unknown>) => {
              const links = (payload.links as unknown[]) ?? [];
              const unknownLine = links.find(
                (item) => typeof item === "string" && item.includes("indie.example"),
              );
              if (unknownLine) {
                modalError.value = addGameErrorFromResult(
                  {
                    error_code: "unknown_site",
                    error: "wLib does not know this site. Save it as a personal bookmark instead.",
                    bookmark_candidate: {
                      url: "https://indie.example/game#devlog",
                      host: "indie.example",
                    },
                  },
                  payload,
                  [],
                );
                return;
              }
              modalError.value = null;
              savedPayloads.push(payload);
            },
          });
      },
    });

    const renderer = makeNoopRenderer();
    const app = renderer.createApp(Host);
    app.use(router);
    const root: NodeStub = {
      type: "div",
      tagName: "DIV",
      props: {},
      children: [],
      parent: null,
      value: "",
      options: [],
      selectedIndex: -1,
      listeners: {},
      addEventListener() {},
      removeEventListener() {},
      dispatch() {},
      focus() {},
      querySelectorAll: () => [],
      getRootNode: () => ({ activeElement: null }),
    };
    app.mount(root);
    await nextTick();
    await new Promise((resolve) => setTimeout(resolve, 10));

    const findById = (id: string) => walkNodes(root).find((node) => node.props.id === id);
    const setInput = (input: NodeStub, value: string) => {
      input.value = value;
      input.dispatch("input", { target: input });
      const handler = input.props["onUpdate:modelValue"];
      if (typeof handler === "function") (handler as (v: string) => void)(value);
    };

    const titleInput = findById("add-game-title");
    const lookupInput = findById("add-game-lookup");
    assert.ok(titleInput && lookupInput);
    lookupInput.focus = () => {
      focusedIds.push("add-game-lookup");
    };
    setInput(titleInput, "Indie Title");
    const saveButton = walkNodes(root).find(
      (node) => node.type === "button" && textOf(node).includes("Save to library"),
    );
    assert.ok(saveButton);

    // 1. An unknown host is offered as a bookmark; nothing saves without confirmation.
    await enterLookup(root, "https://indie.example/game#devlog");
    await chooseLookup(root, "bookmark");
    assert.equal(savedPayloads.length, 0, "Unknown host must not save without confirmation");
    assert.ok(walkNodes(root).find((node) => "data-bookmark-confirm" in node.props));

    // 2. Cancel confirmation: nothing added, focus returns to the shared input.
    const cancelBtn = walkNodes(root).find((node) => "data-cancel-bookmark" in node.props);
    assert.ok(cancelBtn);
    await (cancelBtn.props.onClick as () => Promise<void>)();
    await nextTick();
    assert.equal(walkNodes(root).find((node) => "data-bookmark-confirm" in node.props), undefined);
    assert.equal(focusedIds.at(-1), "add-game-lookup");
    assert.equal(savedPayloads.length, 0);

    // 3. Offer it again, enter a label, and confirm.
    await enterLookup(root, "https://indie.example/game#devlog");
    await chooseLookup(root, "bookmark");
    const labelInput = findById("add-game-bookmark-confirm-label");
    assert.ok(labelInput);
    setInput(labelInput, "Devlog");
    await nextTick();
    const confirmBtn = walkNodes(root).find((node) => "data-confirm-bookmark" in node.props);
    assert.ok(confirmBtn);
    await (confirmBtn.props.onClick as () => Promise<void>)();
    await nextTick();
    assert.equal(findById("add-game-lookup")?.value, "", "Confirmed bookmark URL leaves the shared input");
    assert.equal(selectedPages(root), "");
    assert.equal(focusedIds.at(-1), "add-game-lookup");

    // 4. Reject invalid credential URL and malformed known site in direct Add bookmark input.
    const bmUrlInput = findById("add-game-bookmark-url");
    assert.ok(bmUrlInput);
    const addBmBtn = walkNodes(root).find(
      (node) => node.type === "button" && textOf(node).trim() === "Add",
    );
    assert.ok(addBmBtn);

    setInput(bmUrlInput, "https://user:pass@indie.example/secret");
    await nextTick();
    await (addBmBtn.props.onClick as () => Promise<void>)();
    await nextTick();
    assert.ok(textOf(root).includes("username or password"));

    setInput(bmUrlInput, "https://www.dlsite.com/maniax/work/=/product_id/BAD.html");
    await nextTick();
    await (addBmBtn.props.onClick as () => Promise<void>)();
    await nextTick();
    assert.ok(textOf(root).includes("not a supported DLsite page URL"));

    // Saving the game must not silently discard an invalid bookmark draft.
    (saveButton.props.onClick as () => void)();
    await nextTick();
    assert.equal(savedPayloads.length, 0);
    setInput(bmUrlInput, "");
    await nextTick();

    // 5. Explicit external open calls open_in_browser only on click.
    assert.deepEqual(openedUrls, []);
    const openBtn = walkNodes(root).find(
      (node) => node.type === "button" && node.props["aria-label"] === "Open bookmark Devlog",
    );
    assert.ok(openBtn);
    (openBtn.props.onClick as () => void)();
    await nextTick();
    assert.deepEqual(openedUrls, ["https://indie.example/game#devlog"]);

    // 6. Save emits confirmed personal_bookmarks cleanly.
    (saveButton.props.onClick as () => void)();
    await nextTick();
    assert.equal(savedPayloads.length, 1);
    assert.deepEqual(savedPayloads[0]!.personal_bookmarks, [
      { label: "Devlog", url: "https://indie.example/game#devlog" },
    ]);

    app.unmount();
  } finally {
    await server.close();
    delete g.window;
    delete g.Document;
    delete g.ShadowRoot;
  }
});

test("AddGameModal lets the user change and clear the selected identity", async () => {
  const ctx = await runMatchScenario({
    exePath: "/games/Eternum-0.8-pc/Eternum.exe",
    guessTitle: "Eternum",
    matchResponse: {
      success: true,
      results: [
        {
          status: "sure",
          version: "0.8",
          conflict: null,
          match: {
            key: "g:eternum",
            title: "Eternum",
            sites: ["f95", "lc", "steam"],
            score: 1,
            f95_url: "https://f95zone.to/threads/94189/",
            lc_url: "https://lewdcorner.com/threads/12004/",
            links: [
              { source: "steam", id: "2901100", url: "https://store.steampowered.com/app/2901100/" },
            ],
            identities: [
              { key: "f95:94189", site: "f95", id: "94189", url: "https://f95zone.to/threads/94189/" },
              { key: "lc:12004", site: "lc", id: "12004", url: "https://lewdcorner.com/threads/12004/" },
              { key: "steam:2901100", site: "steam", id: "2901100", url: "https://store.steampowered.com/app/2901100/" },
            ],
            selected: "f95:94189",
            conflict: null,
          },
          candidates: [],
        },
      ],
    },
  });
  const chip = (key: string) => {
    const node = walkNodes(ctx.root).find((item) => item.props["data-identity"] === key);
    assert.ok(node, `chip ${key}`);
    return node;
  };
  const click = async (key: string) => {
    (chip(key).props.onClick as () => void)();
    await nextTick();
  };
  try {
    assert.equal(chip("f95:94189").props["aria-pressed"], true);
    assert.equal(chip("steam:2901100").props["aria-pressed"], false);

    // Swap F95 for Steam: the match's F95 fill is undone, Steam is filled.
    await click("steam:2901100");
    await click("f95:94189");
    assert.equal(selectedUrl(ctx.root, "f95"), "");
    assert.equal(selectedPages(ctx.root), "https://store.steampowered.com/app/2901100/");

    // Clear the last one: no link from the match is left.
    await click("steam:2901100");
    assert.equal(selectedUrl(ctx.root, "f95"), "");
    assert.equal(selectedPages(ctx.root), "");

    // Only the preview URL is removed when another page was added after it.
    await click("steam:2901100");
    const typed = "https://vndb.org/v17";
    await enterLookup(ctx.root, typed);
    await chooseLookup(ctx.root, "identity");
    await click("steam:2901100");
    assert.equal(selectedPages(ctx.root), typed);
    await click("steam:2901100");
    assert.equal(selectedPages(ctx.root), typed + "\nhttps://store.steampowered.com/app/2901100/");
    await ctx.changeExe("");
    assert.equal(selectedPages(ctx.root), typed);
  } finally {
    await ctx.cleanup();
  }
});

// --- The shared input and pasted links (unify-add-game) -----------------------

type StubApi = Record<string, (...args: never[]) => unknown>;

async function mountModal(stubs: StubApi) {
  const listeners: Record<string, Array<(event: Event) => void>> = {};
  const events: Event[] = [];
  const g = globalThis as Record<string, unknown>;
  g.Document = class {};
  g.ShadowRoot = class {};
  globalThis.window = {
    pywebview: {
      api: {
        get_settings: async () => ({ lc_enabled: false }),
        get_platform_capabilities: async () => ({
          os: "linux", rpgmaker_linux: false, sandbox: "bwrap", steam: false,
          locale_emulator: false, gamemode: false, mangohud: false, gamescope: false,
        }),
        lookup_lc_partner: async () => ({}),
        check_path: async () => ({ ok: true, reason: "" }),
        ...stubs,
      },
    },
    addEventListener(type: string, listener: (event: Event) => void) {
      (listeners[type] ||= []).push(listener);
    },
    removeEventListener(type: string, listener: (event: Event) => void) {
      listeners[type] = (listeners[type] || []).filter((item) => item !== listener);
    },
    dispatchEvent(event: Event) {
      events.push(event);
      for (const listener of listeners[event.type] || []) listener(event);
    },
    matchMedia: () => ({ matches: true }),
  } as unknown as Window & typeof globalThis;
  const vuePlugin = vue() as Plugin;
  const origTransform = vuePlugin.transform;
  const clientVuePlugin: Plugin = {
    ...vuePlugin,
    transform:
      origTransform && typeof origTransform === "object" && "handler" in origTransform
        ? { ...origTransform, handler(code, id, opts) { return origTransform.handler.call(this, code, id, { ...opts, ssr: false }); } }
        : origTransform,
  };
  const server = await createServer({
    configFile: false,
    optimizeDeps: { noDiscovery: true },
    plugins: [clientVuePlugin],
    server: { middlewareMode: true, watch: null, hmr: false, ws: false },
    appType: "custom",
  });
  const AddGameModal = (await server.ssrLoadModule("/src/components/modals/AddGameModal.vue")).default;
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: "/", component: { template: "<div />" } }] });
  await router.push("/");
  await router.isReady();
  const isOpen = ref(true);
  const error = ref<Record<string, unknown> | null>(null);
  const saved: Record<string, unknown>[] = [];
  const Host = defineComponent({
    setup() {
      return () => h(AddGameModal, {
        modelValue: isOpen.value,
        error: error.value,
        "onUpdate:modelValue": (value: boolean) => { isOpen.value = value; },
        onSave: (payload: Record<string, unknown>) => { saved.push(payload); },
      });
    },
  });
  const app = makeNoopRenderer().createApp(Host);
  app.use(router);
  const root: NodeStub = {
    type: "div", tagName: "DIV", props: {}, children: [], parent: null, value: "", options: [], selectedIndex: -1,
    listeners: {}, addEventListener() {}, removeEventListener() {}, dispatch() {}, focus() {},
    querySelectorAll: () => [], getRootNode: () => ({ activeElement: null }),
  };
  app.mount(root);
  await nextTick();
  await sleep(10);
  const findById = (id: string) => walkNodes(root).find((node) => node.props.id === id);
  const setInput = (input: NodeStub, value: string) => {
    input.value = value;
    input.dispatch("input", { target: input });
  };
  const key = (target: NodeStub, name: string) => {
    const event = { key: name, defaultPrevented: false, propagationStopped: false, preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.propagationStopped = true; } };
    (target.props.onKeydown as (e: unknown) => void)(event);
    return event;
  };
  const optionLabels = () => walkNodes(root).filter((node) => "data-lookup-option" in node.props).map((node) => textOf(node).trim());
  const save = async () => {
    const button = walkNodes(root).find((node) => node.type === "button" && textOf(node).includes("Save to library"));
    assert.ok(button);
    (button.props.onClick as () => void)();
    await nextTick();
  };
  const handoff = (installed: boolean) => {
    (window as unknown as { dispatchEvent: (e: Event) => void }).dispatchEvent(
      { type: "wlib-add-game-handoff", detail: { installed } } as unknown as Event,
    );
  };
  const archiveRequests = () => events.filter((event) => event.type === "wlib-install-archive") as CustomEvent<InstallArchiveRequest>[];
  return {
    router,
    root, findById, setInput, key, optionLabels, save, saved, isOpen, error, handoff, archiveRequests,
    cleanup: async () => {
      app.unmount();
      await server.close();
      delete g.window;
      delete g.Document;
      delete g.ShadowRoot;
    },
  };
}

const textReply = (...results: Array<{ key: string; title: string; developer?: string; version?: string; ids: string[] }>) => ({
  success: true,
  catalog: "ready",
  kind: "text",
  results: results.map((item) => ({
    key: item.key,
    title: item.title,
    developer: item.developer ?? "",
    version: item.version ?? "",
    sites: item.ids.map((id) => id.split(":")[0]),
    score: 1,
    f95_url: "",
    lc_url: "",
    links: item.ids.map((id) => ({ source: id.split(":")[0], id: id.split(":")[1], url: `https://store.example/${id}` })),
    identities: item.ids.map((id) => ({ key: id, site: id.split(":")[0], id: id.split(":")[1], url: `https://store.example/${id}` })),
    selected: item.ids[0],
    conflict: null,
    library: null,
  })),
});

test("AddGameModal shared input: arrows, Enter, Esc and controller Back keep the draft", async () => {
  const ctx = await mountModal({
    lookup_add_game_input: async () => textReply({ key: "g:a", title: "Alpha", ids: ["steam:1", "vndb:v2"] }),
  });
  try {
    const title = ctx.findById("add-game-title");
    assert.ok(title);
    ctx.setInput(title, "Partial");
    await enterLookup(ctx.root, "Alp");
    const input = ctx.findById("add-game-lookup")!;
    let focused = 0;
    input.focus = () => { focused++; };
    const labels = ctx.optionLabels();
    assert.equal(labels.length, 3);
    assert.match(labels[0]!, /Alpha.*Steam/);
    assert.match(labels[1]!, /Alpha.*VNDB/);
    assert.match(labels[2]!, /Use “Alp” as the title/);
    assert.equal(input.props["aria-expanded"], true);
    assert.match(String(input.props["aria-activedescendant"]), /steam/);
    ctx.key(input, "ArrowDown");
    await nextTick();
    assert.match(String(input.props["aria-activedescendant"]), /vndb/);
    // Esc (controller Back sends it too) closes the list, not the dialog.
    const esc = ctx.key(input, "Escape");
    await nextTick();
    assert.equal(esc.propagationStopped, true);
    assert.equal(input.props["aria-expanded"], false);
    assert.ok(focused > 0, "focus returns to the shared input");
    assert.equal(ctx.findById("add-game-title")?.value, "Partial");
    assert.equal(ctx.isOpen.value, true);
    // With the list closed, Esc is left to the dialog.
    assert.equal(ctx.key(input, "Escape").propagationStopped, false);
    // ArrowDown opens it again; Enter chooses the active option.
    ctx.key(input, "ArrowDown");
    await nextTick();
    ctx.key(input, "Enter");
    await nextTick();
    await sleep(15);
    assert.equal(selectedPages(ctx.root), "https://store.example/steam:1");
    assert.equal(ctx.findById("add-game-title")?.value, "Partial", "the typed title wins over the selection");
  } finally {
    await ctx.cleanup();
  }
});

test("AddGameModal shared input: a late reply never replaces a newer one", async () => {
  const pending = new Map<string, (value: unknown) => void>();
  const ctx = await mountModal({
    lookup_add_game_input: (query: string) => new Promise((resolve) => { pending.set(query, resolve); }),
  });
  try {
    await enterLookup(ctx.root, "Eter");
    await enterLookup(ctx.root, "Cels");
    pending.get("Cels")?.(textReply({ key: "g:c", title: "CelSector", ids: ["steam:5"] }));
    await sleep(5);
    pending.get("Eter")?.(textReply({ key: "g:e", title: "Eternum", ids: ["f95:9"] }));
    await sleep(5);
    await nextTick();
    const labels = ctx.optionLabels().join("|");
    assert.match(labels, /CelSector/);
    assert.doesNotMatch(labels, /Eternum/);
  } finally {
    await ctx.cleanup();
  }
});

test("AddGameModal shared input: a new selection replaces untouched values and keeps typed ones", async () => {
  const ctx = await mountModal({
    lookup_add_game_input: async (query: string) => query.startsWith("A")
      ? textReply({ key: "g:a", title: "Alpha", developer: "Dev A", version: "0.9", ids: ["steam:1"] })
      : textReply({ key: "g:b", title: "Beta", developer: "Dev B", ids: ["steam:2"] }),
    inspect_game_path: async () => ({ success: true, title: "alpha_v0.7", version: "0.7", engine: "Ren'Py" }),
    match_game_names: async () => ({ success: true, results: [] }),
  });
  try {
    await enterLookup(ctx.root, "Alpha");
    await chooseLookup(ctx.root, "result");
    assert.equal(ctx.findById("add-game-title")?.value, "Alpha");
    assert.equal(ctx.findById("add-game-developer")?.value, "Dev A");
    // A file chosen later keeps its version as the installed one.
    const exe = walkNodes(ctx.root).find((node) => node.props.id === "add-game-exe")!;
    ctx.setInput(exe, "/games/alpha/game.sh");
    await (exe.props.onChange as () => Promise<void>)();
    await sleep(15);
    assert.equal(ctx.findById("add-game-title")?.value, "Alpha", "the selection wins over the file guess");
    // Remove Alpha's Steam link and pick Beta after typing a developer.
    const developer = ctx.findById("add-game-developer")!;
    ctx.setInput(developer, "My Dev");
    const remove = walkNodes(ctx.root).find((node) => node.props["data-remove-item"] === "page:https://store.example/steam:1");
    assert.ok(remove);
    await (remove.props.onClick as () => Promise<void>)();
    await sleep(5);
    assert.equal(ctx.findById("add-game-title")?.value, "alpha_v0.7", "the file guess shows again");
    await enterLookup(ctx.root, "Beta");
    await chooseLookup(ctx.root, "result");
    assert.equal(ctx.findById("add-game-title")?.value, "Beta");
    assert.equal(ctx.findById("add-game-developer")?.value, "My Dev");
    // Clear the developer on purpose: it is sent as a deliberate blank.
    ctx.setInput(developer, "");
    await ctx.save();
    assert.equal(ctx.saved.length, 1);
    assert.equal(ctx.saved[0]!.version, "0.7");
    assert.equal(ctx.saved[0]!.developer, "");
    assert.deepEqual(ctx.saved[0]!.cleared_fields, { developer: "Dev B" });
    assert.equal(typeof ctx.saved[0]!.request_id, "string");
    assert.deepEqual(ctx.saved[0]!.catalog_match, { key: "g:b", selected: ["steam:2"] });
  } finally {
    await ctx.cleanup();
  }
});

const pasteRowsReply = {
  success: true,
  catalog: "ready",
  kind: "multi",
  truncated: false,
  rows: [
    { index: 0, text: "https://store.steampowered.com/app/1/", kind: "identity", existing: null, candidate: null,
      identity: { key: "steam:1", site: "steam", id: "1", url: "https://store.steampowered.com/app/1/", label: "Steam", enabled: true } },
    { index: 1, text: "https://vndb.org/v2", kind: "identity", existing: null, candidate: null,
      identity: { key: "vndb:v2", site: "vndb", id: "v2", url: "https://vndb.org/v2", label: "VNDB", enabled: true } },
    { index: 2, text: "https://store.steampowered.com/app/1", kind: "repeat", repeat_of: 0, error: "This link is already in the list." },
    { index: 3, text: "https://indie.example/x", kind: "bookmark", bookmark: { url: "https://indie.example/x", host: "indie.example" } },
  ],
};

async function openPaste(ctx: Awaited<ReturnType<typeof mountModal>>) {
  await enterLookup(ctx.root, "https://store.steampowered.com/app/1/\nhttps://vndb.org/v2");
  await chooseLookup(ctx.root, "multi");
  assert.ok(walkNodes(ctx.root).find((node) => "data-paste-preview" in node.props));
}
const pasteMode = async (root: NodeStub, mode: "one" | "separate") => {
  const radio = walkNodes(root).find((node) => node.props["data-paste-mode"] === mode)!;
  (radio as NodeStub & { checked?: boolean }).checked = true;
  radio.dispatch("change", { target: radio });
  await nextTick();
};
const pasteConfirm = async (root: NodeStub) => {
  const button = walkNodes(root).find((node) => "data-paste-confirm" in node.props)!;
  await (button.props.onClick as () => Promise<void>)();
  await nextTick();
};
const rowStatus = (root: NodeStub) => walkNodes(root)
  .filter((node) => "data-paste-row" in node.props)
  .map((node) => String(node.props["data-paste-status"]));

test("AddGameModal paste: one game gets both links; cancel writes nothing", async () => {
  const calls: unknown[][] = [];
  const ctx = await mountModal({
    get_add_game_values: async (keys: string[]) => ({ success: true, values: { tags: keys.join(", ") } }),
    lookup_add_game_input: async () => pasteRowsReply,
    add_game: async (...args: unknown[]) => { calls.push(args); return { success: true, id: 1 }; },
  });
  try {
    await openPaste(ctx);
    const cancel = walkNodes(ctx.root).find((node) => "data-paste-cancel" in node.props)!;
    await (cancel.props.onClick as () => Promise<void>)();
    await nextTick();
    assert.equal(walkNodes(ctx.root).find((node) => "data-paste-preview" in node.props), undefined);
    assert.equal(calls.length, 0);
    assert.equal(selectedPages(ctx.root), "");

    await openPaste(ctx);
    // No grouping chosen yet: nothing happens.
    await pasteConfirm(ctx.root);
    assert.ok(walkNodes(ctx.root).find((node) => "data-paste-preview" in node.props));
    await pasteMode(ctx.root, "one");
    // The unknown site is saved only as a confirmed bookmark.
    const bookmarkRow = walkNodes(ctx.root).find((node) => node.props["data-paste-row"] === 3)!;
    const bookmarkCheck = walkNodes(bookmarkRow).find((node) => node.type === "input" && node.props.type === "checkbox")!;
    assert.equal(bookmarkCheck.props.checked, false);
    (bookmarkCheck.props.onChange as () => void)();
    await nextTick();
    await pasteConfirm(ctx.root);
    assert.equal(selectedPages(ctx.root), "https://store.steampowered.com/app/1/\nhttps://vndb.org/v2");
    await sleep(10);
    assert.equal(ctx.findById("add-game-tags")?.value, "steam:1, vndb:v2");
    assert.equal(calls.length, 0, "one game is saved with the draft, not at once");
    assert.ok(walkNodes(ctx.root).some((node) => String(node.props["aria-label"] ?? "").startsWith("Open bookmark")));
    ctx.setInput(ctx.findById("add-game-title")!, "Pasted game");
    await ctx.save();
    assert.deepEqual(ctx.saved[0]!.personal_bookmarks, [{ label: "", url: "https://indie.example/x" }]);
    assert.deepEqual(ctx.saved[0]!.entered_identities, ["steam:1", "vndb:v2"]);
  } finally {
    await ctx.cleanup();
  }
});

test("AddGameModal paste: separate games report each row and retry only the failed one", async () => {
  const calls: unknown[][] = [];
  let failVndb = true;
  const ctx = await mountModal({
    lookup_add_game_input: async () => pasteRowsReply,
    add_game: async (...args: unknown[]) => {
      calls.push(args);
      const links = args[16] as string[];
      if (links.includes("https://vndb.org/v2") && failVndb) {
        failVndb = false;
        return { success: false, error: "Game title is required", error_code: "invalid_title" };
      }
      return { success: true, id: calls.length };
    },
  });
  try {
    await openPaste(ctx);
    await pasteMode(ctx.root, "separate");
    const titles = walkNodes(ctx.root).filter((node) => node.type === "input" && String(node.props["aria-label"] ?? "").startsWith("Title for"));
    assert.equal(titles.length, 2);
    for (const [n, input] of titles.entries()) ctx.setInput(input, `Game ${n}`);
    await nextTick();
    await pasteConfirm(ctx.root);
    await sleep(10);
    assert.deepEqual(rowStatus(ctx.root), ["added", "failed", "idle", "idle"]);
    assert.equal(calls.length, 2);
    assert.equal(calls[0]![26], "wishlist");
    // Retry sends only the failed row, with the same request ID.
    await pasteConfirm(ctx.root);
    await sleep(10);
    assert.equal(calls.length, 3);
    assert.deepEqual(calls[2]![16], ["https://vndb.org/v2"]);
    assert.equal(calls[2]![30], calls[1]![30]);
    assert.notEqual(calls[0]![30], calls[1]![30]);
    assert.deepEqual(rowStatus(ctx.root), ["added", "added", "idle", "idle"]);
    // Nothing is left to add; a further confirm sends nothing.
    assert.equal(walkNodes(ctx.root).find((node) => "data-paste-confirm" in node.props), undefined);
  } finally {
    await ctx.cleanup();
  }
});

test("AddGameModal archive hand-off: a cleared inferred link stays out and Cancel adds nothing", async () => {
  const calls: unknown[][] = [];
  const ctx = await mountModal({
    lookup_add_game_input: async (query: string) => lookupStub(query),
    lookup_lc_partner: async () => ({ lc_url: "https://lewdcorner.com/threads/55/" }),
    add_game: async (...args: unknown[]) => { calls.push(args); return { success: true, id: 1 }; },
  });
  try {
    await enterLookup(ctx.root, "https://f95zone.to/threads/10/");
    await chooseLookup(ctx.root, "identity");
    const accept = walkNodes(ctx.root).find((node) => "data-partner-accept" in node.props);
    assert.ok(accept, "the catalog partner is offered");
    (accept.props.onClick as () => void)();
    await nextTick();
    assert.equal(selectedUrl(ctx.root, "lc"), "https://lewdcorner.com/threads/55/");
    // Remove the accepted partner again.
    const remove = walkNodes(ctx.root).find((node) => node.props["data-remove-item"] === "lc")!;
    await (remove.props.onClick as () => Promise<void>)();
    await sleep(10);
    assert.equal(selectedUrl(ctx.root, "lc"), "");
    ctx.setInput(ctx.findById("add-game-title")!, "Typed title");
    await nextTick();

    const install = walkNodes(ctx.root).find((node) => node.type === "button" && textOf(node).includes("Install from archive"))!;
    await (install.props.onClick as () => Promise<void>)();
    await nextTick();
    const seed = ctx.archiveRequests()[0]?.detail.seed;
    assert.ok(seed);
    assert.equal(seed.f95Url, "https://f95zone.to/threads/10/");
    assert.equal(seed.lcUrl, "", "the cleared partner is not sent");
    assert.equal(seed.lcDismissed, "55", "the cleared partner is recorded as dismissed");
    assert.equal(ctx.isOpen.value, false);

    // Cancel the install: the dialog returns with the edits; nothing was added.
    ctx.handoff(false);
    await nextTick();
    await sleep(5);
    assert.equal(ctx.isOpen.value, true);
    assert.equal(ctx.findById("add-game-title")?.value, "Typed title");
    assert.equal(selectedUrl(ctx.root, "f95"), "https://f95zone.to/threads/10/");
    assert.equal(selectedUrl(ctx.root, "lc"), "");
    assert.equal(calls.length, 0);
  } finally {
    await ctx.cleanup();
  }
});

test("AddGameModal keeps a manual selection made while the file match was pending", async () => {
  let finish!: (reply: unknown) => void;
  const ctx = await mountModal({
    inspect_game_path: async () => ({ success: true, title: "File", version: "0.7" }),
    match_game_names: () => new Promise(resolve => { finish = resolve; }),
    lookup_add_game_input: async () => textReply({ key: "g:b", title: "Chosen", ids: ["steam:2"] }),
  });
  try {
    const exe = ctx.findById("add-game-exe")!;
    ctx.setInput(exe, "/games/file/game.exe");
    const matching = (exe.props.onChange as () => Promise<void>)();
    await enterLookup(ctx.root, "Chosen");
    await chooseLookup(ctx.root, "result");
    finish({ success: true, results: [{ status: "sure", match: textReply({ key: "g:a", title: "File", ids: ["steam:1"] }).results[0] }] });
    await matching;
    await nextTick();
    assert.equal(ctx.findById("add-game-title")?.value, "Chosen");
    assert.equal(ctx.findById("add-game-version")?.value, "0.7");
    assert.equal(selectedPages(ctx.root), "https://store.example/steam:2");
  } finally {
    await ctx.cleanup();
  }
});

test("AddGameModal discards replaced thread details and removed catalog versions", async () => {
  const url = "https://f95zone.to/threads/77/";
  const thread = { key: "f95:77", site: "f95", id: "77", url, label: "F95Zone", enabled: true };
  const ctx = await mountModal({
    lookup_add_game_input: async (text: string) => text === url
      ? { success: true, kind: "identity", identity: thread, candidate: {
        ...textReply({ key: "g:77", title: "Alpha", ids: ["f95:77"] }).results[0], f95_url: url, identities: [thread], links: [],
      } }
      : textReply({ key: "g:b", title: "Beta", version: "1.2", ids: ["steam:2"] }),
    lookup_lc_partner: async () => ({ catalog_entry: { title: "Alpha", developer: "Old", version: "0.5", thread_completed: true } }),
  });
  try {
    await enterLookup(ctx.root, url);
    await chooseLookup(ctx.root, "identity");
    assert.equal(ctx.findById("add-game-developer")?.value, "Old");
    await enterLookup(ctx.root, "Beta");
    await chooseLookup(ctx.root, "result");
    assert.equal(ctx.findById("add-game-title")?.value, "Beta");
    assert.equal(ctx.findById("add-game-developer")?.value, "");
    ctx.setInput(ctx.findById("add-game-title")!, "Keep");
    const remove = walkNodes(ctx.root).find(node => node.props["data-remove-item"] === "page:https://store.example/steam:2")!;
    await (remove.props.onClick as () => Promise<void>)();
    await ctx.save();
    assert.equal(ctx.saved[0]?.version, "");
    assert.equal(ctx.saved[0]?.thread_completed, undefined);
  } finally {
    await ctx.cleanup();
  }
});

test("AddGameModal blocks normal Save during a paste and lets the user repair one failed URL", async () => {
  const sent: string[][] = [];
  const ctx = await mountModal({
    lookup_add_game_input: async (text: string) => text === "v3"
      ? { success: true, kind: "identity", identity: { key: "vndb:v3", site: "vndb", id: "v3", url: "https://vndb.org/v3", label: "VNDB", enabled: true } }
      : pasteRowsReply,
    add_game: async (...args: unknown[]) => {
      sent.push(args[16] as string[]);
      return sent.length === 2 ? { success: false, error: "Stale link" } : { success: true, id: sent.length };
    },
  });
  try {
    ctx.setInput(ctx.findById("add-game-title")!, "Draft");
    await openPaste(ctx);
    await ctx.save();
    assert.equal(ctx.saved.length, 0);
    await pasteMode(ctx.root, "separate");
    for (const input of walkNodes(ctx.root).filter(n => String(n.props["aria-label"]).startsWith("Title for"))) ctx.setInput(input, "Game");
    await nextTick();
    await pasteConfirm(ctx.root);
    const click = async (key: string) => {
      const button = walkNodes(ctx.root).find(n => n.props[key] === 1)!;
      await (button.props.onClick as () => void)();
      await nextTick();
    };
    await click("data-paste-edit");
    ctx.setInput(ctx.findById("add-game-paste-link-1")!, "v3");
    await nextTick();
    await click("data-paste-check");
    await pasteConfirm(ctx.root);
    assert.deepEqual(sent, [["https://store.steampowered.com/app/1/"], ["https://vndb.org/v2"], ["https://vndb.org/v3"]]);
    assert.deepEqual(rowStatus(ctx.root), ["added", "added", "idle", "idle"]);
  } finally {
    await ctx.cleanup();
  }
});

// --- Collections ---------------------------------------------------------------

const collectionSettings = {
  lc_enabled: false,
  collections: ["Inbox", "Backlog", "Best of"],
  new_game_collection: "Inbox",
  library_filter_presets: [],
};

// The form reads the collections when it opens, so open it again after the mount.
async function reopen(ctx: Awaited<ReturnType<typeof mountModal>>) {
  ctx.isOpen.value = false;
  await nextTick();
  ctx.isOpen.value = true;
  await nextTick();
  await sleep(10);
}
const collectionGroup = (root: NodeStub) => walkNodes(root).find((node) => "data-add-game-collections" in node.props)!;
const collectionToggle = (root: NodeStub) => walkNodes(collectionGroup(root)).find((node) => "aria-expanded" in node.props)!;
const collectionChips = (root: NodeStub) => walkNodes(collectionGroup(root)).filter((node) => "aria-pressed" in node.props);
// The name is the last child; before it stands the check mark or its empty placeholder.
const chipName = (chip: NodeStub) => textOf(chip.children.at(-1)!).trim();
const ticked = (root: NodeStub) =>
  collectionChips(root).filter((node) => node.props["aria-pressed"] === true).map(chipName);
const clickChip = async (root: NodeStub, name: string) => {
  const chip = collectionChips(root).find((node) => chipName(node) === name);
  assert.ok(chip, `collection ${name}`);
  (chip.props.onClick as () => void)();
  await nextTick();
};

test("AddGameModal ticks the collection for new games and sends only a changed choice", async () => {
  const ctx = await mountModal({ get_settings: async () => collectionSettings });
  try {
    await reopen(ctx);
    assert.equal(collectionToggle(ctx.root).props["aria-expanded"], false);
    assert.equal(textOf(collectionToggle(ctx.root)).trim(), "CollectionsInbox");
    assert.deepEqual(ticked(ctx.root), ["Inbox"]);

    const saveAs = async (title: string) => {
      ctx.setInput(ctx.findById("add-game-title")!, title);
      await nextTick();
      await ctx.save();
      const payload = ctx.saved.at(-1)!;
      assert.equal(payload.title, title);
      // LibraryView closes the form after a successful add.
      await reopen(ctx);
      assert.deepEqual(ticked(ctx.root), ["Inbox"], "each new draft starts with the default");
      return payload;
    };
    assert.equal("collections" in (await saveAs("Unchanged")), false);

    await clickChip(ctx.root, "Inbox");
    assert.equal(textOf(collectionToggle(ctx.root)).trim(), "CollectionsNone");
    assert.deepEqual((await saveAs("Unticked")).collections, []);

    await clickChip(ctx.root, "Best of");
    await clickChip(ctx.root, "Backlog");
    assert.deepEqual((await saveAs("Three")).collections, ["Inbox", "Backlog", "Best of"]);

    // Ticked and unticked again: nothing to send.
    await clickChip(ctx.root, "Backlog");
    await clickChip(ctx.root, "Backlog");
    assert.equal("collections" in (await saveAs("Back to the default")), false);
  } finally {
    await ctx.cleanup();
  }
});

test("AddGameModal sends the ticked collections with each pasted row", async () => {
  const sent: unknown[][] = [];
  const ctx = await mountModal({
    get_settings: async () => collectionSettings,
    lookup_add_game_input: async () => pasteRowsReply,
    add_game: async (...args: unknown[]) => { sent.push(args); return { success: true, id: sent.length }; },
  });
  try {
    await reopen(ctx);
    await clickChip(ctx.root, "Backlog");
    await openPaste(ctx);
    await pasteMode(ctx.root, "separate");
    for (const input of walkNodes(ctx.root).filter((n) => String(n.props["aria-label"]).startsWith("Title for"))) ctx.setInput(input, "Game");
    await nextTick();
    await pasteConfirm(ctx.root);
    assert.equal(sent.length, 2);
    for (const args of sent) assert.deepEqual(args[33], ["Inbox", "Backlog"]);
  } finally {
    await ctx.cleanup();
  }
});

test("AddGameModal gives the ticks to the archive installer and gets them back", async () => {
  let settings = collectionSettings;
  const ctx = await mountModal({ get_settings: async () => settings });
  const install = async () => {
    const button = walkNodes(ctx.root).find((node) => node.type === "button" && textOf(node).includes("Install from archive"))!;
    await (button.props.onClick as () => Promise<void>)();
    await nextTick();
    return ctx.archiveRequests().at(-1)!.detail.seed;
  };
  try {
    await reopen(ctx);
    ctx.setInput(ctx.findById("add-game-title")!, "Game");
    await nextTick();
    const unchanged = await install();
    assert.ok(unchanged && !("collections" in unchanged), "the default is left to the backend");
    ctx.handoff(false);
    await sleep(10);

    await clickChip(ctx.root, "Inbox");
    await clickChip(ctx.root, "Backlog");
    assert.deepEqual((await install())?.collections, ["Backlog"]);
    ctx.handoff(false);
    await sleep(10);
    assert.equal(ctx.isOpen.value, true);
    assert.deepEqual(ticked(ctx.root), ["Backlog"]);
    assert.equal(ctx.findById("add-game-title")?.value, "Game");

    // A collection that was deleted during the install is not ticked any more.
    await clickChip(ctx.root, "Best of");
    await install();
    settings = { ...collectionSettings, collections: ["Inbox", "Best of"] };
    ctx.handoff(false);
    await sleep(10);
    assert.deepEqual(ticked(ctx.root), ["Best of"]);
  } finally {
    await ctx.cleanup();
  }
});

test("AddGameModal can save when the collections do not load, and never sends a list then", async () => {
  let fails = true;
  const ctx = await mountModal({
    get_settings: async () => {
      if (fails) throw new Error("bridge");
      return collectionSettings;
    },
  });
  try {
    await reopen(ctx);
    assert.match(textOf(collectionGroup(ctx.root)), /Could not load the collections/);
    ctx.setInput(ctx.findById("add-game-title")!, "Game");
    await nextTick();
    await ctx.save();
    assert.equal(ctx.saved.length, 1);
    assert.equal("collections" in ctx.saved[0]!, false);

    fails = false;
    const retry = walkNodes(collectionGroup(ctx.root)).find((node) => textOf(node) === "Try again")!;
    (retry.props.onClick as () => void)();
    await sleep(10);
    assert.deepEqual(ticked(ctx.root), ["Inbox"]);
  } finally {
    await ctx.cleanup();
  }
});

test("AddGameModal creates and ticks a collection, and keeps an unfinished name", async () => {
  const created: unknown[] = [];
  const ctx = await mountModal({
    get_settings: async () => ({ ...collectionSettings, library_filter_presets: [{ name: "Ren'Py now" }] }),
    create_collection: async (name: string) => {
      created.push(name);
      return name === "backlog"
        ? { success: false, error: "A collection named 'backlog' already exists" }
        : { success: true, collections: [...collectionSettings.collections, name] };
    },
  });
  try {
    await reopen(ctx);
    assert.match(textOf(collectionGroup(ctx.root)), /Smart collections are not listed/);
    ctx.setInput(ctx.findById("add-game-title")!, "Game");
    const add = async (name: string) => {
      ctx.setInput(ctx.findById("add-game-new-collection")!, name);
      await nextTick();
      ctx.key(ctx.findById("add-game-new-collection")!, "Enter");
      await sleep(5);
    };
    await add("backlog");
    assert.match(textOf(ctx.findById("add-game-new-collection-error")!), /already exists/);
    assert.equal(ctx.findById("add-game-title")?.value, "Game");
    // Save does not drop the typed name.
    await ctx.save();
    assert.equal(ctx.saved.length, 0);

    await add("To translate");
    assert.deepEqual(created, ["backlog", "To translate"]);
    assert.deepEqual(ticked(ctx.root), ["Inbox", "To translate"]);
    assert.equal(ctx.findById("add-game-new-collection")?.value, "");
    await ctx.save();
    assert.deepEqual(ctx.saved[0]!.collections, ["Inbox", "To translate"]);
  } finally {
    await ctx.cleanup();
  }
});

test("AddGameModal shows a missing collection, unticks it and saves without it", async () => {
  let settings = collectionSettings;
  const ctx = await mountModal({ get_settings: async () => settings });
  try {
    await reopen(ctx);
    ctx.setInput(ctx.findById("add-game-title")!, "Game");
    await clickChip(ctx.root, "Backlog");
    await clickChip(ctx.root, "Best of");
    await ctx.save();
    settings = { ...collectionSettings, collections: ["Inbox", "Best of", "Fresh"] };
    ctx.error.value = { field: "collections", message: "The collection 'Backlog' does not exist.", collection: "Backlog" };
    await nextTick();
    await sleep(10);
    assert.equal(collectionToggle(ctx.root).props["aria-expanded"], true);
    assert.match(textOf(collectionGroup(ctx.root)), /The collection 'Backlog' does not exist\./);
    assert.deepEqual(collectionChips(ctx.root).map(chipName), ["Inbox", "Best of", "Fresh"]);
    assert.equal(ctx.findById("add-game-title")?.value, "Game");
    await ctx.save();
    assert.deepEqual(ctx.saved.at(-1)!.collections, ["Inbox", "Best of"]);
  } finally {
    await ctx.cleanup();
  }
});

const siteReply = { success: true, values: { title: "Store", developer: "Studio", tags: "one, two", rating: "4", coverImage: "https://store/cover" } };

test("store fill keeps typed values and edited tags through a cancelled install", async () => {
  const ctx = await mountModal({ lookup_add_game_input: lookupStub, get_add_game_values: async () => siteReply });
  try {
    ctx.setInput(ctx.findById("add-game-developer")!, "Typed");
    await enterLookup(ctx.root, "https://vndb.org/v17");
    await chooseLookup(ctx.root, "identity");
    assert.equal(ctx.findById("add-game-developer")?.value, "Typed");
    assert.equal(ctx.findById("add-game-cover")?.value, "https://store/cover");
    assert.equal(ctx.findById("add-game-tags")?.value, "one, two");
    ctx.setInput(ctx.findById("add-game-tags")!, "two");
    const install = walkNodes(ctx.root).find(node => node.type === "button" && textOf(node).includes("Install from archive"))!;
    await (install.props.onClick as () => Promise<void>)();
    const seed = ctx.archiveRequests()[0]!.detail.seed!;
    assert.deepEqual(seed.siteTags, ["one", "two"]);
    assert.equal(seed.tags, "two");
    assert.equal(seed.coverImage, "");
    ctx.handoff(false);
    await sleep(15);
    await ctx.save();
    assert.deepEqual(ctx.saved[0]?.site_tags, ["one", "two"]);
    assert.equal(ctx.saved[0]?.tags, "two");
    assert.equal(ctx.saved[0]?.rating, "");
  } finally { await ctx.cleanup(); }
});

test("removed store links take their values with them and cannot fill late", async () => {
  let finish!: (reply: typeof siteReply) => void;
  const ctx = await mountModal({
    lookup_add_game_input: lookupStub,
    get_add_game_values: (keys: string[]) => keys.includes("vndb:v1") ? new Promise(resolve => { finish = resolve; }) : siteReply,
  });
  try {
    for (const id of ["v1", "v2"]) {
      const url = "https://vndb.org/" + id;
      await enterLookup(ctx.root, url);
      await chooseLookup(ctx.root, "identity");
      if (id === "v2") {
        finish({ success: true, values: { ...siteReply.values, title: "Late" } });
        await sleep(10);
        assert.equal(ctx.findById("add-game-title")?.value, "Store");
      }
      const remove = walkNodes(ctx.root).find(node => node.props["data-remove-item"] === "page:" + url)!;
      await (remove.props.onClick as () => Promise<void>)();
      assert.equal(ctx.findById("add-game-title")?.value, "");
      assert.equal(ctx.findById("add-game-tags")?.value, "");
    }
  } finally { await ctx.cleanup(); }
});

test("a selected thread overrides store tags and cover", async () => {
  const ctx = await mountModal({
    lookup_add_game_input: lookupStub, get_add_game_values: async () => siteReply,
    lookup_lc_partner: async () => ({ catalog_entry: { title: "Thread", tags: "thread", coverImage: "https://thread/cover" } }),
  });
  try {
    for (const url of ["https://vndb.org/v2", "https://f95zone.to/threads/123/"]) {
      await enterLookup(ctx.root, url);
      await chooseLookup(ctx.root, "identity");
    }
    assert.equal(ctx.findById("add-game-tags")?.value, "thread");
    assert.equal(ctx.findById("add-game-cover")?.value, "https://thread/cover");
  } finally { await ctx.cleanup(); }
});

test("a match keeps its title when the catalog has no values for the link", async () => {
  const candidate = {
    key: "vndb:v17", title: "Match Title", developer: "Match Studio", sites: ["vndb"], score: 1, f95_url: "", lc_url: "", conflict: null,
    links: [{ source: "vndb", id: "v17", url: "https://vndb.org/v17" }],
    identities: [{ key: "vndb:v17", site: "vndb", id: "v17", url: "https://vndb.org/v17" }], selected: "vndb:v17",
  };
  const ctx = await mountModal({
    lookup_add_game_input: async (query: string) => ({ ...(await lookupStub(query)), candidate }),
    get_add_game_values: async () => ({ success: true, values: {} }),
  });
  try {
    await enterLookup(ctx.root, "https://vndb.org/v17");
    await chooseLookup(ctx.root, "identity");
    await sleep(10);
    assert.equal(ctx.findById("add-game-title")?.value, "Match Title");
    assert.equal(ctx.findById("add-game-developer")?.value, "Match Studio");
  } finally { await ctx.cleanup(); }
});

test("sending the same page again from the extension keeps the store fill", async () => {
  const ctx = await mountModal({ get_add_game_values: async () => siteReply });
  try {
    const links = JSON.stringify([{ source: "vndb", id: "v17", url: "https://vndb.org/v17" }]);
    for (const n of ["1", "2"]) {
      await ctx.router.push({ path: "/", query: { action: "import", title: "Page", links, n } });
      await sleep(15);
      assert.equal(ctx.findById("add-game-title")?.value, "Page");
      assert.equal(ctx.findById("add-game-tags")?.value, "one, two", `import ${n}`);
    }
  } finally { await ctx.cleanup(); }
});
