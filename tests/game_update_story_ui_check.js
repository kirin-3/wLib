// SPDX-License-Identifier: GPL-3.0-or-later
// The update story in Game Detail: the "Up to date" line and Check now, the
// "0.8.2 → 0.9.1" text, the footer's reason, download status and mod note, and
// toasts that keep clear of the footer, the Close button and the hints bar.
// With the Vite app open in an isolated playwright-cli browser session:
// playwright-cli run-code --filename tests/game_update_story_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const previousViewport = page.viewportSize();
  const previous = await page.evaluate(() => Object.entries(localStorage));
  const errors = [];
  const onError = (error) => errors.push(String(error));
  page.on("pageerror", onError);
  const dialog = page.getByRole("dialog").filter({ has: page.locator("#game-detail-title") });
  const line = dialog.getByTestId("detail-check-line");
  const checkNow = dialog.getByRole("button", { name: "Check for updates now", exact: true });
  const change = dialog.getByTestId("detail-version-change");
  const footer = dialog.locator(".detail-footer");
  const main = footer.getByRole("button", { name: "Download update", exact: true });
  const status = footer.getByTestId("game-download-status");
  const stack = page.getByTestId("toast-stack");
  const text = async (locator) => (await locator.innerText()).replace(/\s+/g, " ").trim();
  // What a screen reader says after the button's name.
  const description = (locator) => locator.evaluate((el) =>
    (el.getAttribute("aria-describedby") || "").split(" ").filter(Boolean).map((id) => document.getElementById(id)?.textContent?.trim()).join(" "));
  const load = async (settings = {}) => {
    await page.evaluate((settings) => {
      delete window.pywebview;
      localStorage.clear();
      const iso = (hours) => new Date(Date.now() - hours * 3600e3).toISOString();
      const long = "Season 2 - Episode 10 - Remastered Definitive Edition v1.0.3-hotfix-patreon-build-20261201";
      const game = (id, title, fields) => ({
        id, title, developer: "Example Studio", exe_path: `/games/${id}/game.exe`, f95_url: `https://f95zone.to/threads/${id}/`,
        engine: "Ren'Py", version: "0.8.2", latest_version: "0.8.2", overview: "A long description. ".repeat(200), ...fields,
      });
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        game(1, "Has update", { latest_version: "0.9.1", f95_latest_version: "0.9.1", latest_site: "f95" }),
        game(2, "Current", { update_checked_at: iso(2) }),
        game(3, "Never checked", {}),
        game(4, "Failed", { update_checked_at: iso(50), update_check_failed_at: iso(3), f95_url: "https://f95zone.to/threads/mock-login.4/" }),
        game(5, "No version", { version: "", latest_version: "0.9.1" }),
        game(6, "Long version", { version: long, latest_version: `${long}-${"x".repeat(120)}` }),
        game(7, "Archived", { latest_version: "0.9.1", play_status: "Archived", update_checked_at: iso(2) }),
        game(8, "No source", { f95_url: "", latest_version: "" }),
        game(9, "Checks off", { update_checks_off: true, update_checked_at: iso(2) }),
        game(10, "Not installed", { exe_path: "", update_checked_at: iso(2) }),
      ]));
      localStorage.setItem("wlib-mock-platform", "linux");
      localStorage.setItem("wlib-mock-mods", "demo");
      for (const [key, value] of Object.entries(settings)) localStorage.setItem(key, value);
    }, settings);
    await page.goto(new URL("/#/", previousUrl).toString());
    await page.reload();
  };
  const open = async (title) => {
    await page.getByRole("row", { name: title, exact: true }).press("Enter");
    await dialog.getByRole("heading", { name: title, exact: true }).waitFor();
  };
  const close = async () => {
    await dialog.getByRole("button", { name: "Close", exact: true }).click();
    await dialog.waitFor({ state: "hidden" });
  };
  const collapse = async () => {
    await dialog.locator(".detail-scroller").evaluate((el) => { el.scrollTop = 600; });
    await dialog.locator(".detail-compact-bar.is-visible").waitFor();
  };
  try {
    await page.setViewportSize({ width: 1280, height: 800 });
    await load();

    // F8: what the last check really found.
    await open("Current");
    check(await text(line) === "Up to date · checked 2 hours ago", `Current: ${await text(line)}`);
    check((await line.locator("span[title]").getAttribute("title")).includes("The latest version is 0.8.2."), "The line must give the full time and version as its title");
    check(await change.count() === 0, "A game with no update shows no version change");
    await checkNow.focus();
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => /checked just now/.test(document.querySelector('[data-testid="detail-check-line"]')?.textContent || ""));
    const box = dialog.getByTestId("update-check-status");
    await page.waitForFunction(() => /no new update found/.test(document.querySelector('[data-testid="update-check-status"]')?.textContent || ""));
    check(await box.evaluate((el) => el.classList.contains("sr-only")), "The result box must not repeat the line, only announce it");
    check(await checkNow.evaluate((el) => el === document.activeElement), "Check now must keep focus");
    await close();

    await open("Never checked");
    check(await text(line) === "No update check yet", `Never checked: ${await text(line)}`);
    await checkNow.click();
    await page.waitForFunction(() => /Up to date · checked just now/.test(document.querySelector('[data-testid="detail-check-line"]')?.textContent || ""));
    await close();

    await open("Failed");
    check(await text(line) === "Last check failed 3 hours ago", `Failed: ${await text(line)}`);
    await checkNow.click();
    await page.waitForFunction(() => /Last check failed just now/.test(document.querySelector('[data-testid="detail-check-line"]')?.textContent || ""));
    await dialog.getByTestId("update-check-status").filter({ hasText: "login" }).waitFor();
    check(await box.evaluate((el) => !el.classList.contains("sr-only")), "A failed check must show its reason");
    await close();

    await open("Archived");
    check(await text(line) === "Updates hidden while archived", `Archived: ${await text(line)}`);
    await close();
    for (const title of ["No source", "Checks off", "Not installed", "Has update"]) {
      await open(title);
      check(await line.count() === 0, `${title}: no update line`);
      await close();
    }

    // A check that finds an update replaces the line, and focus stays in the dialog.
    await open("Current");
    await page.evaluate(() => localStorage.setItem("wlib-mock-games", JSON.stringify(
      JSON.parse(localStorage.getItem("wlib-mock-games")).map((game) => game.id === 2 ? { ...game, latest_version: "0.9.0" } : game))));
    await checkNow.focus();
    await page.keyboard.press("Enter");
    await change.waitFor();
    check(await line.count() === 0, "A new version replaces the Up to date line");
    await page.waitForFunction(() => document.activeElement?.getAttribute("aria-label") === "More update actions");
    await close();

    // F24: the change of version is text, not a button.
    await open("Has update");
    check(await change.locator("[aria-hidden]").allInnerTexts().then((parts) => parts.join(" ")) === "0.8.2 → 0.9.1", "The header must show the change of version");
    check((await change.locator(".sr-only").textContent()) === "Update available: version 0.8.2 is installed, version 0.9.1 is new", "Screen readers must hear the change in words");
    check(await dialog.locator(".version-badge").count() === 0, "The installed version must not show twice");
    const look = await change.evaluate((el) => {
      const style = getComputedStyle(el);
      const values = [...el.querySelectorAll(".version-change-value")].map((value) => getComputedStyle(value));
      const probe = document.createElement("i");
      probe.style.color = "var(--success-text)";
      el.append(probe);
      const green = getComputedStyle(probe).color;
      probe.remove();
      return { border: style.borderTopWidth, background: style.backgroundColor, mono: values.every((value) => value.fontFamily.includes("monospace")), green: values[1].color === green };
    });
    check(look.border === "0px" && look.background === "rgba(0, 0, 0, 0)" && look.mono && look.green, `Version change style: ${JSON.stringify(look)}`);

    // F14: the update turns the mods off that are on.
    const hint = footer.locator("#game-detail-update-hint");
    await page.waitForFunction(() => /mods/.test(document.querySelector("#game-detail-update-hint")?.textContent || ""));
    check(await text(hint) === "Saves are kept. 2 mods will be turned off.", `Mod note: ${await text(hint)}`);
    check(await description(main) === "Saves are kept. 2 mods will be turned off.", "The button must be described by the hint");
    await main.click();
    const picker = page.getByRole("dialog", { name: "Download update" });
    check(await text(picker.getByTestId("picker-mods-note")) === "Saves are kept. The update turns off 2 mods. You can turn them on again in the Mods tab.", "The picker must say it too");
    await picker.getByTestId("update-download-footer").getByRole("button", { name: "Download", exact: true }).click();
    await picker.waitFor({ state: "hidden" });

    // F7 and F9: the download is the reason, in the footer, in both header states.
    await status.filter({ hasText: /^Downloading \d+%$/ }).waitFor({ timeout: 15000 });
    check(await main.getAttribute("aria-disabled") === "true", "A running download must turn the update button off");
    check(/^Downloading \d+%$/.test(await main.getAttribute("title")) && /^Downloading \d+%$/.test(await description(main)), `The tooltip and the description must say why: ${await main.getAttribute("title")} / ${await description(main)}`);
    check(await hint.count() === 0, "The status takes the place of the hint");
    check(await dialog.locator(":not(.sr-only)").getByText(/^Downloading \d+%$/).evaluateAll((els) => els.filter((el) => !el.classList.contains("sr-only")).length) === 1, "The status must show once");
    await collapse();
    check(await status.isVisible(), "The status must stay when the header collapses");
    await status.click();
    await page.waitForURL(/#\/downloads/);
    await page.goto(new URL("/#/", previousUrl).toString());

    await load();
    await open("Has update");
    await footer.getByRole("button", { name: "Play", exact: true }).click();
    await footer.getByRole("button", { name: "Stop", exact: true }).waitFor();
    check(await text(hint) === "Stop the game to update", "A running game must say why the button is off");
    check(await main.getAttribute("title") === "Stop the game to update" && await description(main) === "Stop the game to update", "The tooltip and the description must match the hint");
    await main.focus();
    check(await main.evaluate((el) => el === document.activeElement), "The button must keep focus so its reason can be read");
    // A reload ends the mock game.
    await load();

    await open("No version");
    check(await change.locator("[aria-hidden]").allInnerTexts().then((parts) => parts.join(" ")) === "New version 0.9.1", "A missing installed version must not leave a loose arrow");
    await close();
    await open("Long version");
    check(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth) && await change.evaluate((el) => {
      const info = el.closest(".game-header").getBoundingClientRect();
      return el.getBoundingClientRect().right <= info.right + 1 && el.getBoundingClientRect().height < 100;
    }), "Long versions must wrap inside the header");
    await close();

    // F41 and F22: opposite toasts replace each other, and no toast covers the actions.
    const overlaps = () => page.evaluate(() => {
      const rects = (selector) => [...document.querySelectorAll(selector)].map((el) => ({ name: el.getAttribute("aria-label") || el.textContent.trim().slice(0, 20) || selector, rect: el.getBoundingClientRect() }));
      const toasts = rects('[data-testid="toast-stack"] > .toast');
      const clip = document.querySelector('[data-testid="toast-stack"]').getBoundingClientRect();
      const targets = [...rects(".detail-footer"), ...rects(".footer-launch-btn"), ...rects(".update-menu--primary button"), ...rects(".detail-toolbar button"), ...rects(".controller-hints")];
      const hits = [];
      for (const { rect: raw } of toasts) {
        const toast = { left: raw.left, right: raw.right, top: Math.max(raw.top, clip.top), bottom: Math.min(raw.bottom, clip.bottom) };
        for (const { name, rect } of targets) {
          const width = Math.min(toast.right, rect.right) - Math.max(toast.left, rect.left);
          const height = Math.min(toast.bottom, rect.bottom) - Math.max(toast.top, rect.top);
          if (width > 0 && height > 0) hits.push(`${name}: ${Math.round(width * height)}`);
        }
      }
      const last = toasts.at(-1)?.rect;
      return { count: toasts.length, hits, lastShown: !!last && last.top >= clip.top - 1 && last.bottom <= clip.bottom + 1 && last.top >= 0 && last.bottom <= innerHeight };
    });
    const toggleChecks = async (name) => {
      await dialog.getByRole("button", { name: "More actions", exact: true }).click();
      await dialog.getByRole("menuitem", { name, exact: true }).click();
    };
    for (const [label, size, settings] of [
      ["1280x800", { width: 1280, height: 800 }, {}],
      ["1280x800 light at 150%", { width: 1280, height: 800 }, { "wlib-interface-scale": "150", "wlib-theme": "light" }],
      ["800x600", { width: 800, height: 600 }, {}],
      ["TV mode", { width: 1280, height: 800 }, { "wlib-tv-mode": "on" }],
      ["1920x1080", { width: 1920, height: 1080 }, {}],
    ]) {
      await page.setViewportSize(size);
      await load(settings);
      await open("Has update");
      await toggleChecks("Stop checking for updates");
      await stack.getByText("Has update: update checks stopped.").waitFor();
      await page.waitForTimeout(250);
      let result = await overlaps();
      check(result.count === 1 && !result.hits.length && result.lastShown, `${label}, Undo toast: ${JSON.stringify(result)}`);
      await toggleChecks("Resume update checks");
      await stack.getByText("Has update: update checks resumed.").waitFor();
      await page.waitForTimeout(250);
      result = await overlaps();
      check(result.count === 1 && !result.hits.length, `${label}, the opposite toast must replace the first: ${JSON.stringify(result)}`);
      await page.evaluate(async () => {
        // The module the app loaded: Vite adds a time to its URL after an edit.
        const loaded = performance.getEntriesByType("resource").map((entry) => entry.name).filter((name) => /\/src\/utils\/toast\.ts/.test(name)).at(-1);
        const { notify, notifyUndo } = await import(loaded ?? "/src/utils/toast.ts");
        notify("Saved the current state of the game to the save backups folder.", "success");
        notifyUndo("Tag removed.", async () => {});
        notify("The mod could not be read. Choose another file and try again.", "error", "Could not add the mod");
        notify("Added to Downloads.", "success", "", { label: "Open Downloads", run: () => {} });
      });
      await page.waitForTimeout(250);
      result = await overlaps();
      check(result.count === 5 && !result.hits.length && result.lastShown, `${label}, five toasts: ${JSON.stringify(result)}`);
      await collapse();
      await page.waitForTimeout(300);
      check(!(await overlaps()).hits.length, `${label}, compact header: ${JSON.stringify(await overlaps())}`);
    }
    // Without a dialog the stack goes back to the window corner.
    await close();
    await page.waitForTimeout(250);
    const corner = await stack.evaluate((el) => innerHeight - el.getBoundingClientRect().bottom);
    check(Math.round(corner) === 20, `Toasts must return to the corner: ${corner}`);
    check(!errors.length, `Page errors: ${errors.join("; ")}`);
    return "PASS update line, version change, footer reasons, downloads, mods and toasts";
  } finally {
    page.off("pageerror", onError);
    await page.evaluate((entries) => { localStorage.clear(); for (const [key, value] of entries) localStorage.setItem(key, value); }, previous);
    if (previousViewport) await page.setViewportSize(previousViewport);
    await page.goto(previousUrl);
    await page.reload();
  }
}
