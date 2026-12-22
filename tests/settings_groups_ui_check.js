// SPDX-License-Identifier: GPL-3.0-or-later
// Run on the Vite dev server: playwright-cli run-code --filename tests/settings_groups_ui_check.js
// Closed groups say their real state, open for deep links, search and errors;
// "Synced" / "This device" markers read in both themes; settings on other pages
// show as links in search results, by keyboard and controller, per platform.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const url = page.url(), viewport = page.viewportSize();
  const keys = ["wlib-mock-platform", "wlib-mock-settings", "wlib-mock-source-health", "wlib-theme", "wlib-ui-motion", "wlib-tv-mode", "wlib-interface-scale"];
  const old = await page.evaluate((keys) => keys.map((key) => localStorage.getItem(key)), keys);
  const pageErrors = [];
  const onError = (error) => pageErrors.push(error.message);
  page.on("pageerror", onError);
  const start = async (opts = {}, hash = "") => {
    await page.evaluate(([keys, opts]) => {
      delete window.pywebview;
      for (const key of keys) localStorage.removeItem(key);
      localStorage.setItem("wlib-mock-platform", opts.platform || "linux");
      localStorage.setItem("wlib-mock-settings", JSON.stringify(opts.settings || {}));
      localStorage.setItem("wlib-theme", opts.theme || "dark");
      localStorage.setItem("wlib-ui-motion", "off");
    }, [keys, opts]);
    await page.goto(new URL(`/#/settings${hash}`, url).toString());
    await page.reload();
    await page.locator("#source-sites").waitFor();
  };
  const summary = (id, text) => page.locator(`#${id}-summary`).getByText(text, { exact: true }).waitFor({ timeout: 6000 });
  const isOpen = async (id) => await page.locator(`#${id} .settings-group-toggle`).getAttribute("aria-expanded") === "true";
  const search = page.locator("#settings-search-desktop");
  const pointers = () => page.locator("[data-settings-pointer]").evaluateAll((links) => links.map((link) => link.dataset.settingsPointer));
  const dispatch = (action) => page.evaluate(async (action) => {
    const url = "/src/utils/controllerActions.ts";
    (await import(url)).dispatchController(action, () => {});
  }, action);
  let phase = "closed summaries";
  try {
    await page.setViewportSize({ width: 1280, height: 800 });
    await start();
    await summary("file-hosts", "No accounts connected");
    await summary("torrents", "Ask each time");
    await summary("source-sites", "8 of 8 on");
    await summary("catalog", "On");
    // The rows stay in the page: autosave and search need them.
    check(await page.locator("#torrent-seed-mode").count() === 1 && !await page.locator("#torrent-seed-mode").isVisible(), "closed rows stay mounted and hidden");

    phase = "summaries follow a change";
    await page.locator("#torrents .settings-group-toggle").click();
    await page.locator("#torrent-seed-mode").selectOption("never");
    await page.locator("#torrents .settings-group-toggle").click();
    await summary("torrents", "Never seed");
    await page.locator("#source-sites .settings-group-toggle").click();
    await page.locator("#settings-site-vndb").click({ force: true });
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-settings") || "{}").sources_off?.includes("vndb"));
    await page.locator("#source-sites .settings-group-toggle").click();
    await summary("source-sites", "7 of 8 on");

    phase = "an unfinished sign-in shows on the closed group";
    await page.locator("#file-hosts .settings-group-toggle").click();
    const rpdl = page.locator("#file-hosts-rpdl, [data-settings-row='file-hosts-rpdl']").first();
    await rpdl.locator('input[type="password"]').fill("fixture");
    await page.locator("#file-hosts .settings-group-toggle").click();
    await summary("file-hosts", "RPDL is not connected yet");
    check(await page.locator("#file-hosts-summary svg").count() === 1, "attention has an icon, not only a colour");

    phase = "deep links and search open closed groups";
    for (const [hash, id] of [["#file-hosts-rpdl", "file-hosts"], ["#file-hosts-dlsite", "file-hosts"], ["#torrents", "torrents"], ["#source-sites", "source-sites"], ["#catalog", "catalog"]]) {
      await start({}, hash);
      await page.waitForFunction((id) => document.querySelector(`#${id} .settings-group-toggle`)?.ariaExpanded === "true", id);
    }
    await start();
    await search.fill("seed");
    await page.locator("#torrent-seed-mode").waitFor();
    await search.fill("");
    await page.locator("#torrent-seed-mode").waitFor({ state: "hidden" });

    phase = "a failed save keeps its group open";
    await page.locator("#torrents .settings-group-toggle").click();
    await page.evaluate(() => { window.pywebview = { api: { save_settings: async () => ({ success: false, error: "Disk is full" }) } }; });
    await page.locator("#torrent-seed-mode").selectOption("always");
    await page.locator("#torrents [data-save-error]").waitFor();
    await page.locator('#torrents .settings-group-toggle[aria-disabled="true"]').click({ force: true });
    check(await isOpen("torrents"), "a group with a failed save cannot close");

    phase = "a failed load";
    await page.evaluate(() => { location.hash = "#/"; });
    await page.locator(".settings-page").waitFor({ state: "detached" });
    await page.evaluate(() => {
      window.__up = false;
      const accounts = { success: true, pixeldrain: { connected: true, username: "a" }, mega: { connected: true, email: "b" }, rpdl: { connected: false, username: "" }, dlsite: { connected: false, expired: true, purchases: 0, read_at: "" } };
      window.pywebview = { api: { get_download_accounts: async () => { if (!window.__up) throw new Error("no answer"); return accounts; } } };
      location.hash = "#/settings";
    });
    await summary("file-hosts", "Could not load");
    await page.evaluate(() => { window.__up = true; });
    await page.getByRole("button", { name: "Retry", exact: true }).click();
    await summary("file-hosts", "DLsite sign-in expired · 2 accounts connected");

    phase = "scope markers";
    for (const theme of ["dark", "light"]) {
      await start({ theme });
      const marks = await page.evaluate(() => {
        const canvas = document.createElement("canvas");
        canvas.width = canvas.height = 1;
        const context = canvas.getContext("2d", { willReadFrequently: true });
        const over = (colors) => { // paint from the page up, read the result
          context.fillStyle = "#fff"; context.fillRect(0, 0, 1, 1);
          for (const color of colors) { context.fillStyle = color; context.fillRect(0, 0, 1, 1); }
          return [...context.getImageData(0, 0, 1, 1).data].slice(0, 3).map((c) => c / 255)
            .map((c) => c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)
            .reduce((sum, c, i) => sum + c * [0.2126, 0.7152, 0.0722][i], 0);
        };
        return [...document.querySelectorAll("[data-settings-scope]")].filter((el) => el.getClientRects().length).map((el) => {
          const layers = [];
          for (let node = el; node; node = node.parentElement) layers.unshift(getComputedStyle(node).backgroundColor);
          const back = over(layers), front = over([...layers, getComputedStyle(el).color]);
          return { text: el.textContent.trim(), hidden: !!el.closest('[aria-hidden="true"]'), ratio: (Math.max(back, front) + 0.05) / (Math.min(back, front) + 0.05) };
        });
      });
      check(marks.length >= 12, `${theme}: ${marks.length} markers`);
      check(marks.every((mark) => /^(Synced|This device)$/.test(mark.text) && !mark.hidden), `${theme}: every marker is readable text`);
      const low = marks.filter((mark) => mark.ratio < 4.5);
      check(!low.length, `${theme}: marker contrast ${JSON.stringify(low)}`);
    }
    // One marker per place: each section heading has it, a row only when it differs.
    const heads = await page.locator(".settings-sections > section > :first-child").evaluateAll((els) => els.map((el) => el.querySelectorAll("[data-settings-scope]").length));
    check(heads.every((count) => count === 1), `each section heading has one marker: ${heads}`);

    phase = "links to other pages";
    check((await pointers()).length === 0, "no links to other pages without a search");
    for (const [query, id] of [["update frequency", "update-checks"], ["check interval", "update-checks"], ["notification", "update-notifications"], ["sync", "sync"], ["dropbox", "sync"], ["extension", "extension"], ["export", "export"], ["tag color", "tag-colors"], ["disk space", "storage"]]) {
      await search.fill(query);
      await page.locator(`[data-settings-pointer="${id}"]`).waitFor({ timeout: 4000 });
      check((await pointers())[0] === id, `${query}: ${await pointers()}`);
      const inView = await page.locator(`[data-settings-pointer="${id}"]`).evaluate((el) => { const box = el.getBoundingClientRect(); return box.top >= 0 && box.bottom <= innerHeight; });
      check(inView, `${query}: the link is out of view`);
    }
    await search.fill("notification");
    check(await page.locator("#update-tracking").isVisible() === false, "notification still finds the update tracking rows");
    // "sync" must not find every row that has a Synced marker.
    await search.fill("sync");
    check(!await page.getByText("Folder pattern", { exact: true }).isVisible() && !await page.locator("#performance").isVisible(), "sync matches the markers");
    for (const [query, name] of [["controller", "TV mode"], ["gamepad", "TV mode"], ["privacy", "Local only"]]) {
      await search.fill(query);
      await page.getByText(name, { exact: true }).first().waitFor();
      check((await pointers()).length === 0, `${query} shows a link`);
    }

    phase = "keyboard and controller";
    await search.fill("dropbox");
    await search.press("Tab");
    for (let i = 0; i < 12 && await page.evaluate(() => document.activeElement?.dataset.settingsPointer) !== "sync"; i++) await page.keyboard.press("Tab");
    check(await page.evaluate(() => document.activeElement?.dataset.settingsPointer) === "sync", "Tab reaches the link");
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => location.hash === "#/sync");
    await start();
    await search.fill("check interval");
    await page.locator('[data-settings-pointer="update-checks"]').waitFor();
    await search.focus();
    await dispatch({ type: "move", direction: "right" });
    check(await page.evaluate(() => document.activeElement?.dataset.settingsPointer) === "update-checks", "the controller reaches the link");
    await dispatch({ type: "activate" });
    const dialog = page.getByRole("dialog", { name: /update settings/i });
    await dialog.waitFor();
    check(await page.evaluate(() => location.hash) === "#/updates", "the dialog's hash stays in the address");
    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "hidden" });

    phase = "Windows";
    await start({ platform: "windows" });
    await search.fill("notification");
    await page.getByText("No settings match “notification”.").waitFor();
    check((await pointers()).length === 0, "Windows shows the Linux notification link");
    await search.fill("check interval");
    await page.locator('[data-settings-pointer="update-checks"]').waitFor();
    check(!pageErrors.length, `page errors: ${pageErrors.join("; ")}`);
    return "PASS: closed summaries, changes, unfinished sign-in, deep links, search, failed save and load, scope markers in both themes, links to other pages by keyboard and controller, Windows";
  } catch (error) {
    throw new Error(`${phase}: ${error.message}`);
  } finally {
    page.off("pageerror", onError);
    await page.evaluate(([keys, old]) => {
      delete window.pywebview;
      keys.forEach((key, i) => old[i] === null ? localStorage.removeItem(key) : localStorage.setItem(key, old[i]));
    }, [keys, old]);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url);
  }
}
