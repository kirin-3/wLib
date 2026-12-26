// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code against an isolated Vite mock session.
// Library grid cards and banner tiles: the frame around the cover, the state
// rings, the developer line with the play status, the facts line, Play and the
// launch-target chooser on the cover (pointer, keyboard, controller, touch),
// every card size, the loading shape, the banner title on a white cover, and
// scrolling 1000 games without a gap or an overlap.
async (page) => {
  const previousUrl = page.url();
  const previousSize = page.viewportSize();
  const home = new URL("/", previousUrl).href;
  const keys = ["wlib-mock-settings", "wlib-library-view-state", "wlib-mock-games", "wlib-theme", "wlib-ui-motion", "wlib-interface-scale", "wlib-tv-mode"];
  const previous = await page.evaluate((keys) => keys.map((key) => [key, localStorage.getItem(key)]), keys);
  const assert = (ok, message) => { if (!ok) throw new Error(message); };
  const target = (id, label) => ({ id, label, exe_path: `/t${id}`, sort_order: id });
  const cover = { cover_image_path: "/__cards/white.svg" };
  const games = [
    { id: 1, title: "Facts game", exe_path: "/a", developer: "A studio", version: "1.0.7", thread_completed: true, playtime_seconds: 138240, play_status: "Playing", ...cover },
    { id: 2, title: "Long version game", exe_path: "/b", developer: "A developer with a very long name that never fits on the line", play_status: "Waiting For Update", version: "Chapter 4 Update 12 Final Extended Supporter Build v2.10.4b" },
    { id: 3, title: "No developer game", exe_path: "/c", version: "1", play_status: "Not Started" },
    { id: 4, title: "Rated targets game", exe_path: "/d", developer: "B", version: "1", rating: "4.6", rating_count: 40, rating_site: "f95", launch_targets: [target(1, "Mod"), target(2, "Old"), target(3, "Config")], ...cover },
    { id: 5, title: "Missing files game", exe_path: "", developer: "C", version: "1", ownership: "owned", rating: "4.1", rating_count: 9, rating_site: "f95" },
    { id: 6, title: "Wishlist game", exe_path: "", developer: "D", version: "1", ownership: "wishlisted" },
    { id: 7, title: "Custom status game", exe_path: "/g", developer: "E", version: "1", latest_version: "2", f95_url: "https://f95zone.to/threads/7/", play_status: "Replaying soon" },
    // The user and the developer are both done with it.
    { id: 8, title: "Yearly both done game", exe_path: "/h", developer: "F", version: "1.0", thread_completed: true, play_status: "Completed" },
  ].map((game, index) => ({ created_at: `2026-01-${10 + index}`, ...game }));
  const card = (title) => page.getByRole("row", { name: title, exact: true });
  const route = "**/__cards/*.svg";
  await page.route(route, (handler) => handler.fulfill({ contentType: "image/svg+xml", body: '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"><rect width="640" height="360" fill="#fff"/></svg>' }));
  // The loading shape is on the screen only for a moment: note where it stands.
  const init = await page.addInitScript(() => {
    const note = () => {
      const items = document.querySelectorAll(".library-skeleton");
      if (items.length < 5 || !items[0].offsetWidth) return;
      const box = (node) => { const { x, y, width, height } = node.getBoundingClientRect(); return { x, y, width, height }; };
      window.__skeleton = [...items].map(box);
    };
    new MutationObserver(note).observe(document, { childList: true, subtree: true });
  });
  const load = async ({ theme = "dark", layout = "grid", size = 2, scale = "100", list = games } = {}) => {
    await page.evaluate(({ theme, layout, size, scale, list }) => {
      const entries = {
        "wlib-mock-settings": JSON.stringify({ onboarding: "done" }), "wlib-library-view-state": JSON.stringify({ layoutMode: layout, cardSize: size }),
        "wlib-mock-games": JSON.stringify(list), "wlib-theme": theme, "wlib-ui-motion": "off", "wlib-interface-scale": scale, "wlib-tv-mode": "off",
      };
      for (const [key, value] of Object.entries(entries)) localStorage.setItem(key, value);
    }, { theme, layout, size, scale, list });
    await page.goto(home);
    await page.reload();
    await page.locator("[data-game-id]").first().waitFor();
    await page.mouse.move(0, 0);
    await page.evaluate(() => document.activeElement?.blur());
  };
  // What one card looks like now.
  const look = (title) => card(title).evaluate((node) => {
    const probe = document.createElement("i");
    document.body.append(probe);
    const color = (value) => { probe.style.color = value; return getComputedStyle(probe).color; };
    const style = getComputedStyle(node), frame = node.querySelector(".card-cover"), frameStyle = getComputedStyle(frame);
    const box = (item) => { if (!item) return null; const { left, right, top, bottom, width, height } = item.getBoundingClientRect(); return { left, right, top, bottom, width, height }; };
    const controls = node.querySelector(".cover-controls"), status = node.querySelector(".card-status"), developer = node.querySelector(".card-developer");
    const ring = getComputedStyle(frame, "::after");
    const result = {
      brand: color("var(--brand)"), fill: style.backgroundColor, border: style.borderTopWidth, shadow: style.boxShadow, outline: `${style.outlineStyle} ${style.outlineWidth}`,
      frameShadow: frameStyle.boxShadow, radius: [frameStyle.borderTopLeftRadius, frameStyle.borderTopRightRadius, frameStyle.borderBottomLeftRadius, frameStyle.borderBottomRightRadius],
      selected: ring.content === "none" ? "" : ring.boxShadow, mark: !!node.querySelector(".selection-mark svg"),
      shown: controls && getComputedStyle(controls).opacity === "1",
      play: box(controls?.querySelector(".cover-play-btn")), playName: controls?.querySelector(".cover-play-btn")?.getAttribute("aria-label"), playText: controls?.querySelector(".cover-play-btn")?.innerText.trim(),
      playFill: controls && getComputedStyle(controls.querySelector(".cover-play-btn")).backgroundColor, green: color("var(--play)"),
      chooser: box(controls?.querySelector(".cover-target-toggle")), rating: box(node.querySelector(".rating-badge")), ratingCut: (() => { const item = node.querySelector(".rating-badge-value"); return item ? item.getBoundingClientRect().right > node.querySelector(".rating-badge").getBoundingClientRect().right : false; })(),
      cover: box(frame), card: box(node), status: status?.innerText.trim() ?? "", statusIcon: !!status?.querySelector("svg"), statusBox: box(status), statusWhole: !status || [...status.querySelectorAll("span")].every((item) => item.scrollWidth <= item.clientWidth),
      statusFill: status && getComputedStyle(status).backgroundColor, statusColor: status && getComputedStyle(status).color, byline: box(node.querySelector(".card-byline")), developer: box(developer), developerCut: developer && developer.scrollWidth > developer.clientWidth,
      title: box(node.querySelector("h3")), facts: [...node.querySelectorAll(".card-fact")].map((item) => item.innerText.trim()), text: node.innerText,
    };
    probe.remove();
    return result;
  });
  const setState = (path, name, value) => page.evaluate(async ({ path, name, value }) => { (await import(path))[name].value = Array.isArray(value) ? new Set(value) : value; }, { path, name, value });
  const clear = "rgba(0, 0, 0, 0)";
  const inside = (item, frame) => item.left >= frame.left - 0.5 && item.right <= frame.right + 0.5 && item.top >= frame.top - 0.5 && item.bottom <= frame.bottom + 0.5;
  const apart = (a, b) => a.right <= b.left + 0.5 || b.right <= a.left + 0.5;

  try {
    await page.setViewportSize({ width: 1200, height: 800 });
    for (const theme of ["dark", "light"]) {
      await load({ theme });
      // The frame: no box around the text, four round cover corners, and nothing but the cover art at rest.
      for (const { title } of games) {
        const item = await look(title);
        assert(item.fill === clear && item.border === "0px" && item.shadow === "none", `${theme}: ${title} has a box around its text (${item.fill}, ${item.border}, ${item.shadow})`);
        assert(new Set(item.radius).size === 1 && item.radius[0] === "12px", `${theme}: ${title} cover corners ${item.radius}`);
        assert(item.shown === false, `${theme}: ${title} shows its controls at rest`);
        assert(!item.text.includes("Not started"), `${theme}: ${title} says Not started`);
        assert(item.play && inside(item.play, item.cover) && item.cover.right - item.play.right <= 9 || item.chooser, `${theme}: ${title} Play is not in the corner of the cover`);
      }
      const byline = await Promise.all(["Facts game", "Long version game", "No developer game", "Custom status game"].map(look));
      const [facts, long, none, custom] = byline;
      assert(facts.status === "Playing" && facts.statusIcon && facts.statusFill === clear, `${theme}: status "${facts.status}" (${facts.statusFill})`);
      assert(Math.abs(facts.statusBox.top + facts.statusBox.height / 2 - (facts.developer.top + facts.developer.height / 2)) < 2, `${theme}: the status is not on the developer line`);
      assert(long.developerCut && long.statusWhole && apart(long.developer, long.statusBox), `${theme}: a long developer does not give way to the status`);
      assert(none.status === "" && Math.abs(none.byline.height - facts.byline.height) < 0.5 && Math.abs(none.title.top - none.card.top - (facts.title.top - facts.card.top)) < 0.5, `${theme}: a card without a developer has another height`);
      assert(custom.status === "Replaying soon" && custom.statusIcon, `${theme}: custom status "${custom.status}"`);
      assert((await look("Missing files game")).facts.join() === "Not installed", `${theme}: a game without files does not say Not installed`);
      assert((await look("Wishlist game")).facts.join() === "Wishlist", `${theme}: a wishlist game does not say Wishlist`);
      const done = await look("Yearly both done game");
      assert(done.status === "Finished" && done.statusIcon && done.facts.join() === "Completed", `${theme}: both done, card "${done.status}" and "${done.facts}"`);

      // Pointer: a green Play, and the hover ring around the cover.
      await card("Facts game").hover();
      await page.waitForTimeout(250);
      let item = await look("Facts game");
      assert(item.shown && item.playFill === item.green && item.playText === "Play" && item.playName === "Play Facts game", `${theme}: Play on hover (${item.shown}, ${item.playFill}, "${item.playText}")`);
      assert(item.frameShadow.includes(item.brand) && item.shadow === "none", `${theme}: the hover ring is not around the cover (${item.frameShadow})`);
      assert(!(await look("Rated targets game")).shown, `${theme}: another card shows its controls`);
      await card("Missing files game").hover();
      await page.waitForTimeout(250);
      item = await look("Missing files game");
      assert(item.shown && item.playText === "Set up" && apart(item.rating, item.play), `${theme}: Set up on hover`);

      // Keyboard: focus is around the whole card, then Tab reaches a control that shows.
      await page.mouse.move(0, 0);
      await card("Facts game").focus();
      await page.keyboard.press("ArrowRight");
      await page.keyboard.press("ArrowLeft");
      item = await look("Facts game");
      assert(/^solid [23]px$/.test(item.outline) && item.shown, `${theme}: focus ring "${item.outline}", controls ${item.shown}`);
      await page.keyboard.press("Tab");
      await page.waitForTimeout(250);
      const control = await page.evaluate(() => { const node = document.activeElement; return { inside: node.closest("[data-game-id]")?.getAttribute("aria-label"), opacity: Number(getComputedStyle(node).opacity) * Number(getComputedStyle(node.parentElement).opacity), name: node.getAttribute("aria-label") }; });
      assert(control.inside === "Facts game" && control.opacity === 1, `${theme}: Tab went to ${JSON.stringify(control)}`);

      // The chooser: its menu keeps the controls, stands over the neighbors and stays in the window.
      await page.evaluate(() => document.activeElement.blur());
      await card("Rated targets game").hover();
      await card("Rated targets game").locator(".cover-target-toggle").click();
      await page.mouse.move(0, 0);
      await page.waitForTimeout(250);
      item = await look("Rated targets game");
      assert(item.shown && inside(item.chooser, item.cover) && apart(item.play, item.chooser) && apart(item.rating, item.play), `${theme}: controls with an open menu`);
      const menu = await page.locator(".launch-target-menu").evaluate((node) => {
        const box = node.getBoundingClientRect();
        const points = [[box.left + 6, box.top + 6], [box.right - 6, box.top + 6], [box.left + 6, box.bottom - 6], [box.right - 6, box.bottom - 6]];
        return { hits: points.map(([x, y]) => node.contains(document.elementFromPoint(x, y))), items: node.querySelectorAll(".launch-target-menu-item").length };
      });
      assert(menu.items === 4 && menu.hits.every(Boolean), `${theme}: the launch-target menu is covered or cut (${JSON.stringify(menu)})`);
      await page.keyboard.press("Escape");
      await page.mouse.click(5, 790);

      // Running, backing up, moving and selected, all at rest.
      await setState("/src/composables/useRunningGames.ts", "runningGameIds", [4]);
      await page.waitForTimeout(250);
      item = await look("Rated targets game");
      assert(item.shown && item.playText === "Stop" && !item.chooser && item.text.includes("Running") && item.frameShadow.startsWith(item.brand) && item.shadow === "none", `${theme}: running card (${item.playText}, ${item.frameShadow})`);
      await setState("/src/composables/useRunningGames.ts", "runningGameIds", []);
      await page.evaluate(() => window.dispatchEvent(new CustomEvent("wlib-launch-stage", { detail: { gameId: 4, stage: "backing_up_saves" } })));
      await page.waitForTimeout(250);
      item = await look("Rated targets game");
      assert(item.shown && item.text.includes("Backing up saves…") && item.playName.startsWith("Backing up saves") && apart(item.rating, item.play), `${theme}: a card that backs up saves (${item.playName})`);
      await page.evaluate(() => window.dispatchEvent(new CustomEvent("wlib-launch-stage", { detail: { gameId: 4, stage: "started" } })));
      await setState("/src/composables/useGameMoves.ts", "moveStatus", { success: true, running: true, current: { game_id: 3, title: "x", percent: 40, done: 4, total: 10 }, waiting: [1], position: 1, total: 2 });
      await page.waitForTimeout(100);
      assert(/Moving|Waiting/.test((await look("No developer game")).text) && (await look("Facts game")).text.includes("Waiting"), `${theme}: moving cards have no label`);
      await setState("/src/composables/useGameMoves.ts", "moveStatus", null);
      await page.getByRole("button", { name: "Select", exact: true }).click();
      await card("Facts game").click();
      await page.mouse.move(0, 0);
      await page.waitForTimeout(100);
      item = await look("Facts game");
      assert(item.mark && item.selected.includes(item.brand) && item.selected.includes("inset"), `${theme}: selected ring "${item.selected}"`);
    }

    // One separator between each two facts, none before the version.
    await load();
    const facts = await card("Facts game").locator(".card-meta > *").evaluateAll((nodes) => nodes.map((node) => ({
      text: node.textContent.trim(), separator: getComputedStyle(node, "::before").content,
    })));
    assert(facts.length === 3, `Expected 3 facts, got ${JSON.stringify(facts)}`);
    assert(facts[0].separator === "none", `The version has a separator: ${facts[0].separator}`);
    assert(facts.slice(1).every((fact) => fact.separator.startsWith('"·"')), `A fact has no separator: ${JSON.stringify(facts)}`);

    // A long version loses its start and keeps its end.
    const version = await card("Long version game").locator(".card-version").evaluate((node) => {
      const box = node.getBoundingClientRect();
      const text = node.querySelector("bdi").getBoundingClientRect();
      return { overflow: node.scrollWidth > node.clientWidth, endGap: Math.abs(box.right - text.right), before: getComputedStyle(node, "::before").content };
    });
    assert(version.overflow && version.endGap <= 1.5 && version.before === "none", `The long version lost its end: ${JSON.stringify(version)}`);

    // A click on Play starts the game, a click on the facts opens it, controller X starts the focused one.
    await card("Facts game").hover();
    await card("Facts game").getByRole("button", { name: "Play Facts game", exact: true }).click();
    await card("Facts game").getByRole("button", { name: "Stop Facts game", exact: true }).waitFor();
    assert(await page.locator(".detail-modal").count() === 0, "Play also opened the game");
    await card("Long version game").focus();
    await page.evaluate(async () => (await import("/src/utils/controllerActions.ts")).dispatchController({ type: "play" }, () => {}));
    await card("Long version game").getByRole("button", { name: "Stop Long version game", exact: true }).waitFor();
    await card("Facts game").locator(".card-meta").click();
    await page.locator('.detail-modal [role="dialog"]').waitFor();

    // Selecting a game renders its card, not the others.
    await load();
    await page.getByRole("button", { name: "Select", exact: true }).click();
    await page.waitForTimeout(100);
    await page.evaluate(() => {
      window.__renders = [];
      for (const node of document.querySelectorAll("[data-game-id]")) {
        const instance = node.__vueParentComponent, render = instance.render;
        instance.render = function (...rest) { window.__renders.push(node.dataset.gameId); return render.apply(this, rest); };
      }
    });
    await card("Facts game").click();
    await page.waitForTimeout(150);
    const renders = await page.evaluate(() => window.__renders.join());
    assert(renders === "1", `Selecting one game rendered the cards "${renders}"`);

    // A long launch-target menu in the first row stays in the window.
    for (const layout of ["grid", "compact"]) {
      await load({ layout, size: 0, list: [{ ...games[3], launch_targets: Array.from({ length: 7 }, (_, index) => target(index + 1, `Target ${index + 1}`)) }, ...games.slice(4, 7)] });
      await card("Rated targets game").hover();
      const all = await page.locator("[data-game-id]").evaluateAll((nodes) => nodes.map((node) => node.dataset.gameId));
      const wanted = page.locator('[data-game-id="4"] .cover-target-toggle');
      await wanted.click();
      const box = await page.locator(".launch-target-menu").boundingBox();
      const hits = await page.locator(".launch-target-menu-item").evaluateAll((nodes) => nodes.map((node) => { const item = node.getBoundingClientRect(); return node.contains(document.elementFromPoint(item.x + item.width / 2, item.y + item.height / 2)); }));
      assert(all.length === 4 && hits.length === 8 && hits.every(Boolean) && box.y >= 0 && box.y + box.height <= 800, `${layout}: the first-row menu leaves the window (${JSON.stringify(box)}, ${hits})`);
    }

    // Every size and a scaled interface: the rating, Play and the chooser stay apart, also with a touch screen.
    const session = await page.context().newCDPSession(page);
    const widths = [];
    try {
      for (const touch of [false, true]) {
        await session.send("Emulation.setTouchEmulationEnabled", { enabled: touch, maxTouchPoints: touch ? 5 : 1 });
        for (const [size, scale] of [[0, "100"], [1, "100"], [2, "100"], [3, "100"], [4, "100"], [0, "150"], [2, "150"]]) {
          await load({ size, scale });
          const state = await page.evaluate(() => matchMedia("(any-pointer: coarse)").matches || matchMedia("(hover: none)").matches);
          assert(state === touch, `touch emulation ${touch}: the page sees ${state}`);
          for (const title of ["Rated targets game", "Missing files game"]) {
            const item = await look(title);
            const tag = `${title}, size ${size}, ${scale}%, touch ${touch}`;
            widths.push(Math.round(item.cover.width));
            assert(item.shown === touch, `${tag}: controls at rest ${item.shown}`);
            const parts = [item.rating, item.play, item.chooser].filter(Boolean);
            assert(parts.every((part) => inside(part, item.cover)), `${tag}: a part leaves the cover`);
            assert(parts.every((part, index) => parts.slice(index + 1).every((other) => apart(part, other))), `${tag}: parts overlap ${JSON.stringify(parts)}`);
            assert(!item.ratingCut, `${tag}: the score is cut`);
            assert(item.playName.endsWith(title), `${tag}: name "${item.playName}"`);
          }
        }
      }
    } finally {
      await session.send("Emulation.setTouchEmulationEnabled", { enabled: false });
      await session.detach();
    }

    // Both done: whole words at the smallest card size, and the same words in a row.
    for (const theme of ["dark", "light"]) {
      await load({ theme, size: 0 });
      const words = await card("Yearly both done game").evaluate((node) => [...node.querySelectorAll(".card-status span, .card-fact--finished")].map((item) => [item.innerText.trim(), item.scrollWidth <= item.clientWidth + 1 || getComputedStyle(item).display === "inline"]));
      const box = await look("Yearly both done game");
      assert(words.map(([word]) => word).filter(Boolean).join() === "Finished,Completed" && words.every(([, whole]) => whole) && box.statusWhole && box.statusBox.right <= box.card.right + 0.5, `${theme}: smallest card ${JSON.stringify(words)}`);
      const fact = await card("Yearly both done game").locator(".card-fact--finished").boundingBox();
      assert(fact.x + fact.width <= box.card.right + 0.5, `${theme}: Completed leaves the smallest card`);
      await load({ theme, layout: "list" });
      const row = page.locator('[data-game-id="8"]');
      assert(await row.locator(".finished-pill").innerText() === "Completed" && await row.getByText("Finished", { exact: true }).count() === 1, `${theme}: the row of a game that both finished`);
    }

    // The loading shape has the size of a card, so the page does not jump.
    for (const size of [0, 2, 4]) {
      await load({ size, list: games.map((game) => ({ ...game, version: "1.0", thread_completed: false, playtime_seconds: 0 })) });
      const { skeleton, cards } = await page.evaluate(() => ({
        skeleton: window.__skeleton, cards: [...document.querySelectorAll("[data-game-id]")].map((node) => { const { x, y, width, height } = node.getBoundingClientRect(); return { x, y, width, height }; }),
      }));
      assert(skeleton?.length === 12, "the loading shape never showed");
      cards.forEach((box, index) => assert(["x", "y", "width", "height"].every((key) => Math.abs(box[key] - skeleton[index][key]) <= 2), `size ${size}: card ${index} ${JSON.stringify(box)} was ${JSON.stringify(skeleton[index])} while loading`));
    }

    // Banner: the title on a fade over a white cover, and room for Play.
    for (const theme of ["dark", "light"]) {
      await load({ theme, layout: "banner", list: games.map((game) => ({ ...game, ...cover, title: `${game.title} with a title that is far too long for one line of a banner tile in any window` })) });
      await page.waitForFunction(() => [...document.querySelectorAll(".card-cover img")].every((image) => image.complete && image.naturalWidth));
      const tile = page.locator(`[data-game-id="1"]`);
      const title = tile.locator("h3");
      const box = await title.boundingBox();
      assert(await tile.locator(".cover-controls").evaluate((node) => getComputedStyle(node).opacity) === "0", `${theme} banner: Play at rest`);
      const hide = await page.addStyleTag({ content: ".compact-title { visibility: hidden !important; }" });
      const area = await tile.boundingBox();
      const shot = (await page.screenshot({ clip: { x: Math.ceil(area.x) + 20, y: Math.ceil(area.y) + 1, width: 40, height: Math.floor(area.height) - 3 } })).toString("base64");
      await hide.evaluate((node) => node.remove());
      const paint = await page.evaluate(async ({ shot, from, to }) => {
        const image = new Image();
        image.src = `data:image/png;base64,${shot}`;
        await image.decode();
        const context = new OffscreenCanvas(image.width, image.height).getContext("2d");
        context.drawImage(image, 0, 0);
        const rows = Array.from({ length: image.height }, (_, y) => context.getImageData(20, y, 1, 1).data[0]);
        const linear = (value) => value / 255 <= 0.04045 ? value / 255 / 12.92 : ((value / 255 + 0.055) / 1.055) ** 2.4;
        const text = 0.2126 * linear(248) + 0.7152 * linear(250) + 0.0722 * linear(252);
        const contrast = Math.min(...rows.slice(from, to).map((value) => (text + 0.05) / (linear(value) + 0.05)));
        return { contrast, step: Math.max(...rows.slice(1).map((value, index) => Math.abs(value - rows[index]))), top: rows[2] };
      }, { shot, from: Math.floor(box.y - area.y) - 1, to: Math.ceil(box.y - area.y + box.height) });
      assert(paint.contrast >= 4.5, `${theme} banner: title contrast ${paint.contrast.toFixed(2)}`);
      assert(paint.step <= 12 && paint.top > 240, `${theme} banner: a hard edge of ${paint.step}, top ${paint.top}`);
      const targets = page.locator("[data-game-id]").nth(await page.locator("[data-game-id]").evaluateAll((nodes) => nodes.findIndex((node) => node.querySelector(".cover-target-toggle"))));
      for (const item of [tile, targets]) {
        await item.hover();
        await page.waitForTimeout(250);
        const [text, controls] = [await item.locator("h3").boundingBox(), await item.locator(".cover-controls").boundingBox()];
        assert(text.x + text.width <= controls.x, `${theme} banner: the title runs under Play (${text.x + text.width} > ${controls.x})`);
        assert(await item.locator(".cover-controls").evaluate((node) => getComputedStyle(node).opacity) === "1", `${theme} banner: Play on hover`);
      }
    }

    // 1000 games: rows of different heights, no overlap and no empty screen while scrolling.
    const many = Array.from({ length: 1000 }, (_, index) => ({ ...games[index % games.length], id: index + 1, title: `Game ${String(index + 1).padStart(4, "0")}`, cover_image_path: "", launch_targets: [] }));
    for (const [scale, size] of [["100", 2], ["150", 2], ["100", 0]]) {
      await load({ scale, size, list: many });
      const problem = await page.evaluate(async () => {
        let scroller = document.querySelector(".library-window");
        while (scroller && !(scroller.scrollHeight > scroller.clientHeight + 10 && /auto|scroll/.test(getComputedStyle(scroller).overflowY))) scroller = scroller.parentElement;
        const frame = () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        const view = scroller.getBoundingClientRect();
        const end = scroller.scrollHeight - scroller.clientHeight;
        let seen = 0;
        for (let step = 0; step <= 60; step++) {
          scroller.scrollTop = step < 40 ? step * 233 : end * (step - 39) / 21;
          await frame();
          const boxes = [...document.querySelectorAll("[data-game-id]")].map((node) => ({ id: Number(node.dataset.gameId), ...JSON.parse(JSON.stringify(node.getBoundingClientRect())) }));
          const rows = [...new Set(boxes.map((box) => Math.round(box.top)))].sort((a, b) => a - b).map((top) => boxes.filter((box) => Math.round(box.top) === top));
          for (let index = 1; index < rows.length; index++) {
            const gap = Math.min(...rows[index].map((box) => box.top)) - Math.max(...rows[index - 1].map((box) => box.bottom));
            if (gap < 10 || gap > 60) return `step ${step}: ${gap}px between two rows`;
          }
          const last = boxes.some((box) => box.id === 1000);
          if (rows.at(-1)[0].bottom < view.bottom && !last) return `step ${step}: empty below ${rows.at(-1)[0].bottom}`;
          if (rows[0][0].top > view.bottom - 40) return `step ${step}: empty screen`;
          seen = Math.max(seen, ...boxes.map((box) => box.id));
        }
        return seen === 1000 ? "" : `only game ${seen} came up`;
      });
      assert(!problem, `1000 games at ${scale}%, size ${size}: ${problem}`);
    }

    return `Grid cards, banner tiles, loading shape and scrolling pass (covers from ${Math.min(...widths)} to ${Math.max(...widths)} px).`;
  } finally {
    await init.dispose();
    await page.unroute(route);
    await page.evaluate((entries) => {
      for (const [key, value] of entries) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    if (previousSize) await page.setViewportSize(previousSize);
    await page.goto(previousUrl);
    await page.reload();
  }
}
