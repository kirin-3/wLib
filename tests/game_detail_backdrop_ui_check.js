// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code against an isolated Vite mock session.
// The cover backdrop of the Game Detail header: real pixel contrast on the worst covers, cost, and the header sizes.
async (page) => {
  const previousUrl = page.url();
  const home = new URL("/", previousUrl).href;
  const viewport = page.viewportSize();
  const assert = (ok, message) => { if (!ok) throw new Error(message); };
  const keys = ["wlib-mock-games", "wlib-mock-settings", "wlib-mock-platform", "wlib-theme", "wlib-library-view-state", "wlib-tv-mode"];
  const previous = await page.evaluate((keys) => keys.map((key) => [key, localStorage.getItem(key)]), keys);
  const covers = { white: "#ffffff", black: "#000000", magenta: "#ff00ff", yellow: "#ffff00", blue: "#0000ff", green: "#00ff00" };
  const requests = {};
  let init;
  const route = "**/__backdrop/*";
  const files = await page.evaluate((covers) => Object.fromEntries(Object.entries(covers).map(([name, color]) => {
    const canvas = document.createElement("canvas");
    canvas.width = 640;
    canvas.height = 360;
    const context = canvas.getContext("2d");
    context.fillStyle = color;
    context.fillRect(0, 0, 640, 360);
    return [name, canvas.toDataURL("image/png").split(",")[1]];
  })), covers);
  await page.route(route, (handler) => {
    const name = handler.request().url().split("/").pop().replace(".png", "");
    requests[name] = (requests[name] ?? 0) + 1;
    return files[name]
      ? handler.fulfill({ status: 200, contentType: "image/png", headers: { "Cache-Control": "max-age=600" }, body: Buffer.from(files[name], "base64") })
      : handler.fulfill({ status: 404, body: "" });
  });
  const dialog = page.getByRole("dialog");
  const backdrop = page.getByTestId("cover-backdrop");
  const openGame = async (title) => {
    if (await dialog.count()) { await page.keyboard.press("Escape"); await dialog.waitFor({ state: "detached" }); }
    await page.getByRole("row", { name: title, exact: true }).locator("h3").click();
    await dialog.waitFor();
    await page.waitForTimeout(350);
  };
  // Contrast from the pixels on the screen: the text goes clear, and each text line is compared with what is behind it.
  const measure = async () => {
    const items = await page.evaluate(() => {
      const found = [];
      const seen = (node) => node.getClientRects().length && getComputedStyle(node).visibility !== "hidden" && !node.closest(".sr-only, .game-cover, [role=menu]");
      for (const root of document.querySelectorAll(".detail-header, .detail-toolbar")) {
        const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
          if (!node.textContent.trim() || !seen(node.parentElement)) continue;
          const range = document.createRange();
          range.selectNodeContents(node);
          for (const box of range.getClientRects()) if (box.width > 2) found.push({ kind: "text", name: node.textContent.trim().slice(0, 40), color: getComputedStyle(node.parentElement).color, box: [box.x, box.y, box.width, box.height] });
        }
        // The engine is a badge that filters: its text names it, so its soft border does not count as an edge.
        for (const node of root.querySelectorAll("button:not(.game-cover-button, .check-now, [data-filter-link=engine])")) {
          if (!seen(node)) continue;
          const box = node.getBoundingClientRect();
          found.push({ kind: "edge", name: node.getAttribute("aria-label") || node.textContent.trim().slice(0, 40), color: getComputedStyle(node).borderTopColor, box: [box.x, box.y, box.width, box.height] });
        }
      }
      return found;
    });
    const hide = await page.addStyleTag({ content: ".detail-header *, .detail-toolbar * { color: transparent !important; transition: none !important; } .detail-header svg, .detail-toolbar svg { visibility: hidden !important; }" });
    const shot = (await page.screenshot()).toString("base64");
    await hide.evaluate((node) => node.remove());
    return page.evaluate(async ({ items, shot }) => {
      const image = new Image();
      image.src = `data:image/png;base64,${shot}`;
      await image.decode();
      const canvas = new OffscreenCanvas(image.width, image.height);
      const context = canvas.getContext("2d", { willReadFrequently: true });
      context.drawImage(image, 0, 0);
      const probe = new OffscreenCanvas(1, 1).getContext("2d", { willReadFrequently: true });
      const rgb = (color) => { probe.clearRect(0, 0, 1, 1); probe.fillStyle = color; probe.fillRect(0, 0, 1, 1); return [...probe.getImageData(0, 0, 1, 1).data]; };
      const luminance = ([r, g, b]) => [r, g, b].map((value) => value / 255).map((value) => value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4)
        .reduce((sum, value, index) => sum + value * [0.2126, 0.7152, 0.0722][index], 0);
      const contrast = (a, b) => (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
      return items.map(({ kind, name, color, box: [x, y, width, height] }) => {
        const front = rgb(color);
        const color1 = luminance(front);
        let worst = Infinity;
        const at = (px, py) => {
          if (px < 0 || py < 0 || px >= image.width || py >= image.height) return;
          worst = Math.min(worst, contrast(color1, luminance(context.getImageData(Math.round(px), Math.round(py), 1, 1).data)));
        };
        if (kind === "text") for (let px = x + 1; px < x + width - 1; px += 4) for (let py = y + 2; py < y + height - 2; py += 4) at(px, py);
        // Outside the edge, between the rounded corners.
        else for (let px = x + 10; px < x + width - 10; px += 6) { at(px, y - 3); at(px, y + height + 3); }
        return { kind, name, solid: front[3] === 255, worst: Math.round(worst * 100) / 100 };
      });
    }, { items, shot });
  };
  try {
    init = await page.addInitScript(() => {
      window.__draws = 0;
      const draw = CanvasRenderingContext2D.prototype.drawImage;
      CanvasRenderingContext2D.prototype.drawImage = function (...rest) { window.__draws++; return draw.apply(this, rest); };
    });
    await page.setViewportSize({ width: 1200, height: 800 });
    await page.evaluate((names) => {
      const base = { exe_path: "/g/game.exe", folder_path: "/g", version: "1.0.7", developer: "A developer", engine: "Unity", overview: "A description. ".repeat(40), series: "A series", series_order: 2, collections: ["Backlog"], f95_url: "https://f95zone.to/threads/1/", thread_completed: true };
      const games = names.map((name, index) => ({ ...base, id: index + 1, title: `Cover ${name}`, cover_image_path: `/__backdrop/${name}.png`,
        ...(index % 2 ? {} : { latest_version: "1.1.0", is_favorite: true, play_status: "Playing" }) }));
      games.push({ ...base, id: 90, title: "No cover" }, { ...base, id: 91, title: "Broken cover", cover_image_path: "/__backdrop/missing.png" },
        { ...base, id: 92, title: "A very long title that does not fit on one line beside the corner buttons of the game window at any size", cover_image_path: "/__backdrop/blue.png" });
      localStorage.setItem("wlib-mock-platform", "linux");
      localStorage.setItem("wlib-theme", "dark");
      localStorage.setItem("wlib-library-view-state", JSON.stringify({ layoutMode: "grid" }));
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ onboarding: "done", collections: ["Backlog"] }));
      localStorage.setItem("wlib-mock-games", JSON.stringify(games));
      localStorage.removeItem("wlib-tv-mode");
    }, Object.keys(covers));
    await page.goto(home);
    await page.reload();
    await page.getByRole("row", { name: "Cover white", exact: true }).waitFor();

    const failures = [];
    let texts = 0;
    let edges = 0;
    for (const theme of ["dark", "light"]) {
      await page.evaluate((theme) => { document.documentElement.classList.toggle("light", theme === "light"); document.documentElement.classList.add("motion-off"); }, theme);
      for (const name of Object.keys(covers)) {
        await openGame(`Cover ${name}`);
        await page.locator(".cover-backdrop[data-ready]").waitFor({ state: "attached" });
        for (const item of await measure()) {
          item.kind === "text" ? texts++ : edges++;
          if (!item.solid || !(item.worst >= (item.kind === "text" ? 4.5 : 3))) failures.push(`${theme} ${name}: ${item.kind} "${item.name}" ${item.worst}`);
        }
      }
    }
    assert(texts > 80 && edges > 60, `Too little measured: ${texts} texts, ${edges} edges`);
    assert(!failures.length, `Contrast too low on the backdrop:\n${failures.join("\n")}`);

    // Hidden from assistive technology and the pointer, no page blur, faded out above the tabs.
    const box = await backdrop.evaluate((node) => ({
      hidden: node.getAttribute("aria-hidden"), pointer: getComputedStyle(node).pointerEvents,
      filters: [node, ...node.children].map((part) => getComputedStyle(part).filter + getComputedStyle(part).backdropFilter).join(),
      gap: document.querySelector(".detail-tabs").getBoundingClientRect().top - node.getBoundingClientRect().bottom,
    }));
    assert(box.hidden === "true" && box.pointer === "none" && /^(none)+(,(none)+)*$/.test(box.filters) && Math.abs(box.gap) < 1, `Backdrop: ${JSON.stringify(box)}`);

    // One request and one drawing per cover: scrolling, tabs and the theme do not make it again.
    assert(Object.keys(covers).every((name) => requests[name] === 1), `Cover requests: ${JSON.stringify(requests)}`);
    await openGame("Cover magenta");
    await page.locator(".cover-backdrop[data-ready]").waitFor({ state: "attached" });
    const draws = () => page.evaluate(() => window.__draws);
    const before = await draws();
    await dialog.locator(".modal-scroll-body").evaluate((node) => { node.scrollTop = 200; });
    await dialog.getByRole("tab", { name: "Info", exact: true }).click();
    await dialog.getByRole("tab", { name: "Overview", exact: true }).click();
    await page.evaluate(() => document.documentElement.classList.remove("light"));
    await page.waitForTimeout(200);
    assert(await draws() === before, "The backdrop was drawn again without a new cover");

    // Another cover for the open game.
    const pixel = () => backdrop.locator("canvas").first().evaluate((canvas) => [...canvas.getContext("2d").getImageData(32, 18, 1, 1).data].join());
    const old = await pixel();
    // What the cover picker does after "Use this cover".
    await page.evaluate(() => {
      const walk = (vnode) => {
        if (!vnode) return null;
        if (vnode.component) return vnode.component.type.__name === "GameDetailModal" ? vnode.component : walk(vnode.component.subTree);
        if (vnode.suspense) return walk(vnode.suspense.activeBranch);
        for (const child of Array.isArray(vnode.children) ? vnode.children : []) { const found = child && typeof child === "object" && walk(child); if (found) return found; }
        return null;
      };
      walk(document.querySelector("#app").__vue_app__._instance.subTree).setupState.coverImage = "/__backdrop/green.png";
    });
    await page.waitForTimeout(800);
    assert(await pixel() !== old, "The backdrop kept the old cover");

    // No cover and a broken cover: the plain window background.
    for (const title of ["No cover", "Broken cover"]) {
      await openGame(title);
      assert(await backdrop.count() === 0, `${title} shows a backdrop`);
    }

    // Header sizes: the tabs and the first Overview heading are on the screen, and the title leads.
    const layout = () => page.evaluate(() => {
      const modal = document.querySelector('.detail-modal [role="dialog"]');
      const title = modal.querySelector(".game-title");
      const size = (node) => parseFloat(getComputedStyle(node).fontSize);
      const texts = [...modal.querySelectorAll("*")].filter((node) => node !== title && node.getClientRects().length && !node.closest(".sr-only, .cover-placeholder")
        && [...node.childNodes].some((child) => child.nodeType === 3 && child.textContent.trim()));
      const heading = modal.querySelector("#game-detail-panel-Overview .detail-group-heading").getBoundingClientRect();
      return {
        title: size(title), largest: Math.max(...texts.map(size)), cover: modal.querySelector(".game-cover").getBoundingClientRect().width,
        titleRight: Math.max(...[...title.getClientRects()].map((rect) => rect.right)), titleText: (() => { const range = document.createRange(); range.selectNodeContents(title); return Math.max(...[...range.getClientRects()].filter((rect) => rect.top < modal.querySelector(".detail-toolbar").getBoundingClientRect().bottom).map((rect) => rect.right)); })(),
        toolbar: modal.querySelector(".detail-toolbar").getBoundingClientRect().left,
        tabs: modal.querySelector(".detail-tabs").getBoundingClientRect().bottom, heading: heading.bottom,
        footer: modal.querySelector(".detail-footer").getBoundingClientRect().top, scroll: modal.querySelector(".modal-scroll-body").scrollTop,
      };
    });
    const long = "A very long title that does not fit on one line beside the corner buttons of the game window at any size";
    const sizes = {};
    for (const [label, size, tv] of [["default", { width: 1200, height: 800 }, false], ["wide", { width: 1600, height: 900 }, false], ["tv", { width: 1280, height: 800 }, true]]) {
      await page.setViewportSize(size);
      await page.evaluate((tv) => tv ? localStorage.setItem("wlib-tv-mode", "on") : localStorage.removeItem("wlib-tv-mode"), tv);
      await page.reload();
      await page.locator(".game-card h3").first().waitFor();
      await page.locator(".game-card h3", { hasText: long }).first().click();
      await dialog.waitFor();
      await dialog.locator("#game-detail-panel-Overview .detail-group-heading").first().waitFor();
      await page.waitForTimeout(400);
      const state = sizes[label] = await layout();
      assert(state.scroll === 0 && state.tabs < state.footer && state.heading < state.footer, `${label}: tabs or the first heading are not visible: ${JSON.stringify(state)}`);
      assert(state.title > state.largest, `${label}: the title (${state.title}px) is not the largest text (${state.largest}px)`);
      assert(state.titleText <= state.toolbar, `${label}: the title runs under the corner buttons: ${state.titleText} and ${state.toolbar}`);
    }
    assert(sizes.wide.cover > sizes.default.cover, `The cover is not larger on a wide window: ${sizes.wide.cover} and ${sizes.default.cover}`);

    return `The backdrop keeps ${texts} texts at 4.5:1 and ${edges} edges at 3:1, is drawn once per cover, and the title leads the header.`;
  } finally {
    await init?.dispose?.();
    await page.unroute(route);
    await page.evaluate((entries) => {
      for (const [key, value] of entries) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(previousUrl);
    await page.reload();
  }
}
