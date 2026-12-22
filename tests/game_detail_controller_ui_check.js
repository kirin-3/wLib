// SPDX-License-Identifier: GPL-3.0-or-later
// Game Detail with a controller and at each screen size: Y then A opens the update,
// Alt+U too, X does what the main footer button does and the hints say it, a low
// dialog (TV mode) gives its room to the content with every header control in
// reach, the header popovers stay in view, and a wide window gets a wider dialog
// with the facts in a side column.
// With the Vite app open in an isolated playwright-cli browser session:
// playwright-cli run-code --filename tests/game_detail_controller_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const previousViewport = page.viewportSize();
  const previous = await page.evaluate(() => Object.entries(localStorage));
  const errors = [];
  const onError = (error) => errors.push(String(error));
  page.on("pageerror", onError);
  const LONG = "The Extraordinarily Long Chronicle of the Harbor Town Lighthouse Keepers and Their Seven Wandering Companions, Definitive Edition";
  const dialog = page.getByRole("dialog").filter({ has: page.locator("#game-detail-title") });
  const footer = dialog.locator(".detail-footer");
  const menu = dialog.getByRole("menu", { name: "Game actions" });
  const picker = page.getByRole("dialog", { name: "Download update" });
  const collections = dialog.locator(".game-actions").getByRole("button", { name: /^(\+ Collection|Collections \()/ });
  // The app's own controller module: Vite adds a time to its URL after an edit.
  const controller = (type, direction) => page.evaluate(async ({ type, direction }) => {
    const loaded = performance.getEntriesByType("resource").map((entry) => entry.name).filter((name) => /\/src\/utils\/controllerActions\.ts/.test(name)).at(-1);
    (await import(loaded ?? "/src/utils/controllerActions.ts")).dispatchController({ type, direction }, () => {});
  }, { type, direction });
  const hints = () => page.locator(".controller-hints span").allInnerTexts().then((items) => Object.fromEntries(items.map((item) => {
    const [button, ...label] = item.trim().split(/\s+/);
    return [button, label.join(" ")];
  })));
  const hint = (button, label) => page.waitForFunction(({ button, label }) =>
    [...document.querySelectorAll(".controller-hints span")].some((item) => item.textContent.trim().replace(/\s+/g, " ") === `${button} ${label}`), { button, label }, { timeout: 4000 })
    .catch(async () => { throw new Error(`The hints must say "${button} ${label}": ${JSON.stringify(await hints())}`); });
  const focused = () => page.evaluate(() => {
    const el = document.activeElement;
    return el?.id || el?.getAttribute("aria-label") || el?.textContent.trim().replace(/\s+/g, " ") || "";
  });
  // `only`: a small window draws only the cards near the view.
  const load = async (settings = {}, only = null) => {
    await page.evaluate(({ settings, only, LONG }) => {
      delete window.pywebview;
      localStorage.clear();
      const game = (id, title, fields) => ({
        id, title, developer: "Example Studio", exe_path: `/games/${id}/game.sh`, f95_url: `https://f95zone.to/threads/${id}/`,
        engine: "Ren'Py", version: "0.8.2", latest_version: "0.8.2", tags: "Adventure", rating: "4.2",
        overview: "The harbor town is quiet until the lights go out. ".repeat(40), ...fields,
      });
      const names = Array.from({ length: 14 }, (_, index) => `Shelf ${index + 1}`);
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        game(1, "Has update", { latest_version: "0.9.1", f95_latest_version: "0.9.1", latest_site: "f95" }),
        game(2, "No thread", { latest_version: "0.9.1", f95_url: "" }),
        game(3, "Current", { update_checked_at: new Date().toISOString(), collections: names.slice(0, 2) }),
        game(4, "Not installed", { exe_path: "" }),
        game(5, LONG, {
          latest_version: "Season 2 Episode 14 Hotfix 3", version: "Season 2 Episode 13 Public Release", series: "Harbor Chronicles", series_order: "2", collections: names.slice(0, 6),
          developer: "A Very Long Developer Name Collective and Friends International Studio", publisher: "The Publishing House of Unreasonably Long Company Names and Partners",
        }),
      ].filter((item) => !only || item.title === only)));
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ collections: names }));
      localStorage.setItem("wlib-mock-platform", "linux");
      for (const [key, value] of Object.entries(settings)) localStorage.setItem(key, value);
    }, { settings, only, LONG });
    await page.goto(new URL("/#/", previousUrl).toString());
    await page.reload();
  };
  const open = async (title) => {
    await page.getByRole("row", { name: title, exact: true }).press("Enter");
    await dialog.getByRole("heading", { name: title, exact: true }).waitFor();
    await page.waitForFunction(() => document.activeElement?.getAttribute("role") === "tab");
  };
  const close = async () => {
    await dialog.getByRole("button", { name: "Close", exact: true }).click();
    await dialog.waitFor({ state: "hidden" });
  };
  const tv = { "wlib-tv-mode": "on" };
  try {
    // The update: Y, then A. The first item only opens the picker.
    await page.setViewportSize({ width: 1280, height: 800 });
    await load(tv);
    await open("Has update");
    await hint("Y", "Update and more");
    await controller("search");
    await menu.waitFor();
    check(await focused() === "Download update 0.9.1", `Y must focus the update, got ${await focused()}`);
    check((await menu.getByRole("menuitem").first().innerText()).trim() === "Download update 0.9.1", "The update must be the first item");
    await controller("activate");
    await picker.waitFor();
    check(await menu.count() === 0, "The menu must close when the picker opens");
    await controller("activate"); // A third A press in a row starts nothing.
    await page.waitForTimeout(300);
    check(await picker.isVisible() && await dialog.getByTestId("game-download-status").count() === 0, "Y, A, A must not start a download");
    await controller("back");
    await picker.waitFor({ state: "hidden" });
    check(await focused() === "More actions", `Closing the picker must give focus back to More, got ${await focused()}`);

    // Alt+U, also from a text field. AltGr+U and Ctrl+Alt+U type a letter on some keyboards.
    const main = footer.getByRole("button", { name: "Download update", exact: true });
    check(await main.getAttribute("aria-keyshortcuts") === "Alt+U" && (await main.getAttribute("title")).includes("(Alt+U)"), "The update button must name its shortcut");
    await page.keyboard.press("Alt+u");
    await picker.waitFor();
    await page.keyboard.press("Escape");
    await picker.waitFor({ state: "hidden" });
    await dialog.getByRole("tab", { name: "Info", exact: true }).click();
    const developer = dialog.locator("#detail-developer");
    await developer.fill("Typed Studio");
    await page.keyboard.press("Control+Alt+u");
    check(await picker.count() === 0, "Ctrl+Alt+U must stay with the text field");
    await page.keyboard.press("Alt+u");
    await picker.waitFor();
    check(await developer.inputValue() === "Typed Studio", "Alt+U must not type into the field");
    await page.keyboard.press("Escape");
    await picker.waitFor({ state: "hidden" });
    check(await focused() === "detail-developer", "The field must get its focus back");
    await close();

    // An update from an archive opens the install dialog.
    await open("No thread");
    await controller("search");
    check(await focused() === "Install update 0.9.1", `With no thread the first item installs, got ${await focused()}`);
    await controller("activate");
    const install = page.getByRole("dialog", { name: /^Install/ });
    await install.waitFor();
    await page.keyboard.press("Escape");
    await install.waitFor({ state: "hidden" });
    await close();

    // X follows the footer. A running game: Stop, no update item, and Alt+U says why.
    await open("Has update");
    await hint("X", "Play");
    await controller("play");
    await footer.getByRole("button", { name: "Stop", exact: true }).waitFor();
    await hint("X", "Stop");
    await hint("Y", "More");
    await controller("search");
    check(!(await menu.getByRole("menuitem").allInnerTexts()).some((text) => /update 0\.9\.1/.test(text)) && await focused() === "Check for updates", `A blocked update must not be in the menu, got focus on ${await focused()}`);
    await controller("back");
    await page.keyboard.press("Alt+u");
    await page.getByTestId("toast-stack").getByText("Stop the game to update").waitFor();
    check(await picker.count() === 0, "Alt+U must not open the picker for a running game");
    // Stop ignores presses in the first 1.5 s after a launch, then asks to confirm.
    await page.waitForTimeout(1600);
    await controller("play");
    await page.getByRole("dialog", { name: "Stop game?" }).getByRole("button", { name: "Stop game", exact: true }).click();
    await footer.getByRole("button", { name: "Play", exact: true }).waitFor();
    await hint("X", "Play");
    await close();

    // No update: the menu starts with the check.
    await open("Current");
    await hint("Y", "More");
    await controller("search");
    check(await focused() === "Check for updates", "Without an update the menu starts with the check");
    await controller("back");
    await page.keyboard.press("Alt+u");
    check(await picker.count() === 0, "Alt+U does nothing without an update");
    await close();

    // Not installed: X does what the footer button says, from each tab.
    await open("Not installed");
    const setUp = (await footer.locator(".footer-launch-btn").innerText()).trim();
    await hint("X", setUp);
    for (const start of ["Overview", "Launch"]) {
      await dialog.getByRole("tab", { name: start, exact: true }).click();
      await controller("play");
      await page.waitForFunction(() => document.activeElement?.id === "detail-exe");
      check(await dialog.getByRole("tab", { name: "Launch", exact: true }).getAttribute("aria-selected") === "true", `X from ${start} must open Launch`);
    }
    await close();

    // Blocked: X says why. The mock backs up the saves before the launch.
    await load({ ...tv, "wlib-mock-switch-backup-delay": "2500" });
    await open("Has update");
    await controller("play");
    await footer.getByRole("button", { name: "Backing up saves…", exact: true }).waitFor();
    await hint("X", "Backing up saves…");
    await controller("play");
    await page.getByTestId("toast-stack").getByText(/^wLib is backing up the saves/).waitFor();

    // A low dialog: the content gets the room, also with a very long title.
    const room = () => page.evaluate(() => {
      const root = document.querySelector('[aria-labelledby="game-detail-title"]');
      const box = (selector) => root.querySelector(selector).getBoundingClientRect();
      const credit = root.querySelector(".game-developer");
      return {
        dialog: root.getBoundingClientRect().width,
        content: Math.round(box(".detail-scroller").bottom - box(".detail-tabs").bottom),
        header: Math.round(box(".detail-tabs").top - box(".detail-scroller").top),
        creditLines: Math.round(credit.getBoundingClientRect().height / credit.parentElement.querySelector(".game-developer").getClientRects().length / parseFloat(getComputedStyle(credit).lineHeight)),
        creditTitle: credit.title,
      };
    });
    const measured = [];
    for (const [label, size, settings, least] of [
      ["TV 1280x800", [1280, 800], tv, 320],
      ["1280x800", [1280, 800], {}, 335],
      ["1280x800 at 150%", [1280, 800], { "wlib-interface-scale": "150", "wlib-theme": "light" }, 260],
      ["800x600", [800, 600], {}, 220],
    ]) {
      await page.setViewportSize({ width: size[0], height: size[1] });
      await load(settings);
      for (const title of ["Has update", "Current", LONG]) {
        await open(title);
        const now = await room();
        measured.push(`${label} ${title.slice(0, 10)}: ${now.content}`);
        check(now.content >= least, `${label}, ${title}: the content must have ${least}px or more: ${JSON.stringify(now)}`);
        if (title === LONG) {
          check(/^by A Very Long.*Published by The Publishing House/.test(now.creditTitle), "The developer line must have its full text as a title");
          check(await dialog.locator(".game-developer").evaluate((el) => el.scrollWidth > el.clientWidth && el.getClientRects().length === 1 && getComputedStyle(el).whiteSpace === "nowrap"), "The developer line must stay on one line");
        }
        await close();
      }
    }

    // Every header control is in reach of the D-pad in TV mode.
    await page.setViewportSize({ width: 1280, height: 800 });
    await load(tv);
    await open("Has update");
    const wanted = ["Favorite", "More actions", "Close", "Play status: Not started", "Ownership: Owned", "+ Collection", "Open F95 thread"];
    // Walk from the selected tab over every move, and count the moves to each control.
    const moves = await page.evaluate(async () => {
      const loaded = performance.getEntriesByType("resource").map((entry) => entry.name).filter((name) => /\/src\/utils\/controllerActions\.ts/.test(name)).at(-1);
      const { dispatchController } = await import(loaded ?? "/src/utils/controllerActions.ts");
      const root = document.querySelector('[aria-labelledby="game-detail-title"]');
      const start = document.activeElement;
      const steps = new Map([[start, 0]]);
      const queue = [start];
      while (queue.length) {
        const from = queue.shift();
        for (const direction of ["up", "left", "right", "down"]) {
          from.focus();
          root.querySelector(".detail-scroller").scrollTop = 0;
          dispatchController({ type: "move", direction }, () => {});
          const to = document.activeElement;
          if (steps.has(to) || !to.closest(".detail-header, .detail-toolbar, .detail-tabs")) continue;
          steps.set(to, steps.get(from) + 1);
          queue.push(to);
        }
      }
      start.focus();
      return Object.fromEntries([...steps].map(([el, count]) => [el.getAttribute("aria-label") || el.textContent.trim().replace(/\s+/g, " "), count]));
    });
    const missed = wanted.filter((name) => !(name in moves) || moves[name] > 7);
    check(!missed.length, `The D-pad must reach ${missed.join(", ")} in 7 moves: ${JSON.stringify(moves)}`);
    await close();

    // The header popovers stay inside the dialog and the scroll area.
    for (const [label, size, settings] of [
      ["TV 1280x800", [1280, 800], tv],
      ["TV 1024x768", [1024, 768], tv],
      ["TV 1920x1080", [1920, 1080], tv],
      ["800x600", [800, 600], {}],
      ["800x600 at 150%", [800, 600], { "wlib-interface-scale": "150" }],
      ["640x480", [640, 480], {}],
      ["1280x800 at 150%", [1280, 800], { "wlib-interface-scale": "150", "wlib-theme": "light" }],
      ["1920x1080", [1920, 1080], {}],
    ]) {
      await page.setViewportSize({ width: size[0], height: size[1] });
      for (const title of ["Has update", LONG]) {
        await load(settings, title);
        await open(title);
        await collections.click();
        const inside = await page.waitForFunction(() => document.querySelector(".collection-popover [role=menuitemcheckbox]")).then(() => page.evaluate(() => {
          const popover = document.querySelector(".collection-popover");
          const box = popover.getBoundingClientRect();
          const area = popover.closest(".detail-scroller").getBoundingClientRect();
          const whole = (el) => {
            const own = el.getBoundingClientRect();
            const points = [[own.left + 2, own.top + 2], [own.right - 2, own.top + 2], [own.left + 2, own.bottom - 2], [own.right - 2, own.bottom - 2]];
            return points.every(([x, y]) => { const hit = document.elementFromPoint(x, y); return hit === el || el.contains(hit) || (!!hit && popover.contains(hit)); });
          };
          return {
            box: [box.left, box.top, box.right, box.bottom].map(Math.round), area: [area.left, area.top, area.right, area.bottom].map(Math.round),
            fits: box.left >= area.left && box.right <= area.right && box.top >= area.top && box.bottom <= area.bottom,
            first: whole(popover.querySelector("[role=menuitemcheckbox]")), field: whole(popover.querySelector("input")), add: whole([...popover.querySelectorAll("button")].find((button) => button.textContent.trim() === "Add")),
          };
        }));
        check(inside.fits && inside.first && inside.field && inside.add, `${label}, ${title.slice(0, 12)}: the collection popover must be in view: ${JSON.stringify(inside)}`);
        await page.keyboard.press("Escape");
        await dialog.locator(".collection-popover").waitFor({ state: "detached" });
        await dialog.getByRole("button", { name: "More actions" }).click();
        await menu.waitFor();
        const more = await menu.evaluate((el) => {
          const box = el.getBoundingClientRect();
          const area = el.closest(".modal-content").getBoundingClientRect();
          const hintsTop = document.querySelector(".controller-hints")?.getBoundingClientRect().top ?? innerHeight;
          return box.left >= area.left && box.right <= area.right && box.bottom <= Math.min(area.bottom, hintsTop);
        });
        check(more, `${label}: the More menu must be in view`);
        await page.keyboard.press("Escape");
        await close();
      }
    }

    // A wide window: a wider dialog, the facts in a side column, text lines as before.
    const wide = () => page.evaluate(() => {
      const root = document.querySelector('[aria-labelledby="game-detail-title"]');
      const box = (selector) => root.querySelector(selector).getBoundingClientRect();
      const facts = box(".detail-facts");
      const about = box(".detail-synopsis");
      const text = root.querySelector(".detail-synopsis-text");
      return { width: Math.round(root.getBoundingClientRect().width), side: facts.left >= about.right && Math.abs(facts.top - about.top) < 2, stacked: about.top >= facts.bottom, line: text.getBoundingClientRect().width / parseFloat(getComputedStyle(text).fontSize) };
    });
    for (const [size, expected, side] of [[[1440, 900], 896, false], [[1600, 900], 1088, true], [[1920, 1080], 1184, true], [[2560, 1440], 1184, true]]) {
      await page.setViewportSize({ width: size[0], height: size[1] });
      await load();
      await open("Has update");
      const now = await wide();
      check(Math.abs(now.width - expected) <= 1 && now.side === side && now.stacked === !side && now.line < 50, `${size.join("x")}: ${JSON.stringify(now)}`);
      await close();
    }
    check(!errors.length, `Page errors: ${errors.join("; ")}`);
    return `PASS: Y and A or Alt+U open the update, X follows the footer, header popovers fit at 8 sizes, wide layout. Moves in TV mode: ${wanted.map((name) => `${name} ${moves[name]}`).join(", ")}. Content px: ${measured.join(", ")}`;
  } finally {
    page.off("pageerror", onError);
    await page.evaluate((entries) => {
      localStorage.clear();
      for (const [key, value] of entries) localStorage.setItem(key, value);
    }, previous);
    if (previousViewport) await page.setViewportSize(previousViewport);
    await page.goto(previousUrl);
    await page.reload();
  }
}
