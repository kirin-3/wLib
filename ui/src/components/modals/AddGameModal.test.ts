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

async function checkAddGameModal(scenario: "save" | "archive") {
  const addGameCalls: unknown[][] = [];
  const archiveRequests: CustomEvent<InstallArchiveRequest>[] = [];
  globalThis.window = {
    pywebview: {
      api: {
        get_settings: async () => ({ lc_enabled: false }),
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
        add_game: async (...args: unknown[]) => {
          addGameCalls.push(args);
          return { success: true, id: addGameCalls.length };
        },
      },
    },
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent(event: Event) {
      if (event.type === "wlib-install-archive") archiveRequests.push(event as CustomEvent<InstallArchiveRequest>);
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
    server: { middlewareMode: true, hmr: false, ws: false },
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
    assert.ok(
      !inputs.some((input) => input.value.includes("なつまじょ")),
      "original_title should not be rendered in a visible input",
    );

    if (scenario === "archive") {
      const sitePages = nodes.find((node) => node.props.id === "add-game-site-page");
      assert.ok(sitePages);
      sitePages.value = "  https://f95zone.to/threads/123/  \r\n\n https://vndb.org/v17 \n";
      sitePages.dispatch("input", { target: sitePages });
      await nextTick();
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
      assert.deepEqual(seed.links, [
        dlsiteLink, "https://f95zone.to/threads/123/", "https://vndb.org/v17",
      ]);
      assert.equal(seed.title, "Summer Witches!");
      assert.equal(addGameCalls.length, 0);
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
    server: { middlewareMode: true, hmr: false, ws: false },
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
        const f95Input = findById("add-game-f95-url");
        assert.ok(f95Input);
        setInput(f95Input, options.initialF95);
        await nextTick();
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
    assert.equal(ctx.findById("add-game-f95-url")?.value, "https://f95zone.to/threads/94189/");
    assert.equal(ctx.findById("add-game-lc-url")?.value ?? "", "");
    assert.equal(ctx.findById("add-game-site-page")?.value ?? "", "");
    assert.deepEqual(ctx.lookupCalls, ["https://f95zone.to/threads/94189/"]);
    await ctx.changeExe("");
    assert.equal(ctx.findById("add-game-f95-url")?.value ?? "", "");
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
    assert.equal(ctx.findById("add-game-f95-url")?.value, "https://f95zone.to/threads/77777/");
    assert.equal(ctx.findById("add-game-lc-url")?.value ?? "", "");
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
    assert.equal(ctx.findById("add-game-f95-url")?.value, "https://f95zone.to/threads/210001/");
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
    assert.equal(ctx.findById("add-game-f95-url")?.value, "");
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
    server: { middlewareMode: true, hmr: false, ws: false },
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
    const siteInput = findById("add-game-site-page");
    assert.ok(titleInput2 && siteInput);
    setInput(titleInput2, "Completely Different Title");
    setInput(siteInput, "https://www.dlsite.com/maniax/work/=/product_id/RJ01609862.html");
    await nextTick();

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
    server: { middlewareMode: true, hmr: false, ws: false },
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
    const siteInput = findById("add-game-site-page");
    assert.ok(titleInput && siteInput);
    siteInput.focus = () => {
      focusedIds.push("add-game-site-page");
    };
    setInput(titleInput, "Indie Title");
    setInput(siteInput, "https://indie.example/game#devlog");
    await nextTick();

    // 1. Trigger unknown-host bookmark confirmation without saving.
    const saveButton = walkNodes(root).find(
      (node) => node.type === "button" && textOf(node).includes("Save to library"),
    );
    assert.ok(saveButton);
    (saveButton.props.onClick as () => void)();
    await nextTick();
    await nextTick();
    assert.equal(savedPayloads.length, 0, "Unknown host must not save without confirmation");
    assert.ok(walkNodes(root).find((node) => "data-bookmark-confirm" in node.props));

    // 2. Cancel confirmation: nothing added, focus returns to site input.
    const cancelBtn = walkNodes(root).find((node) => "data-cancel-bookmark" in node.props);
    assert.ok(cancelBtn);
    await (cancelBtn.props.onClick as () => Promise<void>)();
    await nextTick();
    assert.equal(walkNodes(root).find((node) => "data-bookmark-confirm" in node.props), undefined);
    assert.equal(focusedIds.at(-1), "add-game-site-page");
    assert.equal(savedPayloads.length, 0);

    // 3. Trigger again, enter a label, and confirm.
    modalError.value = null;
    await nextTick();
    (saveButton.props.onClick as () => void)();
    await nextTick();
    await nextTick();
    const labelInput = findById("add-game-bookmark-confirm-label");
    assert.ok(labelInput);
    setInput(labelInput, "Devlog");
    await nextTick();
    const confirmBtn = walkNodes(root).find((node) => "data-confirm-bookmark" in node.props);
    assert.ok(confirmBtn);
    await (confirmBtn.props.onClick as () => Promise<void>)();
    await nextTick();
    assert.equal(siteInput.value, "", "Confirmed bookmark URL is removed from Other site pages");
    assert.equal(focusedIds.at(-1), "add-game-site-page");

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
    assert.equal(ctx.findById("add-game-f95-url")?.value ?? "", "");
    assert.equal(
      ctx.findById("add-game-site-page")?.value,
      "https://store.steampowered.com/app/2901100/",
    );

    // Clear the last one: no link from the match is left.
    await click("steam:2901100");
    assert.equal(ctx.findById("add-game-f95-url")?.value ?? "", "");
    assert.equal(ctx.findById("add-game-site-page")?.value ?? "", "");

    // Only the preview URL is removed when another page was typed after it.
    await click("steam:2901100");
    const pages = ctx.findById("add-game-site-page");
    assert.ok(pages);
    const typed = "https://vndb.org/v17";
    pages.value += "\n" + typed;
    pages.dispatch("input", { target: pages });
    await nextTick();
    await click("steam:2901100");
    assert.equal(pages.value, typed);
    await click("steam:2901100");
    assert.equal(pages.value, typed + "\nhttps://store.steampowered.com/app/2901100/");
    await ctx.changeExe("");
    assert.equal(pages.value, typed);
  } finally {
    await ctx.cleanup();
  }
});
