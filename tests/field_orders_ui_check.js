// SPDX-License-Identifier: GPL-3.0-or-later
// Settings → Sources → Field sources (configure-metadata-preferences).
// Run on the Vite dev server in an isolated playwright-cli session:
// playwright-cli run-code --filename tests/field_orders_ui_check.js
// Checks keyboard ordering with focus kept on the moved site, "To top", one
// preview for several fast presses, one order for all fields with Undo, preview
// before Apply, Undo, an inline save error, Reset all, settings search, controller
// reach, and light / 150 % / TV layouts.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const keys = ["wlib-mock-games", "wlib-mock-settings", "wlib-mock-field-orders", "wlib-theme", "wlib-tv-mode", "wlib-interface-scale", "wlib-ui-motion"];
  const previous = await page.evaluate((keys) => keys.map((key) => [key, localStorage.getItem(key)]), keys);
  const previousUrl = page.url();
  const pageErrors = [];
  const onError = (error) => pageErrors.push(error.message);
  page.on("pageerror", onError);
  const dispatch = (action) => page.evaluate(async (act) => {
    const modUrl = performance.getEntriesByType("resource").map((x) => x.name).find((x) => /\/src\/utils\/controllerActions\.ts/.test(x));
    (await import(modUrl)).dispatchController(act, () => {});
  }, action);
  const start = async (opts = {}) => {
    await page.evaluate((opts) => {
      localStorage.setItem("wlib-theme", opts.theme || "dark");
      localStorage.setItem("wlib-tv-mode", opts.tv || "off");
      localStorage.setItem("wlib-interface-scale", String(opts.scale || 100));
      localStorage.setItem("wlib-ui-motion", "off");
      localStorage.setItem("wlib-mock-field-orders", JSON.stringify(opts.orders || {}));
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ sources_off: opts.off || [] }));
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        { id: 1, title: "Locked game", exe_path: "/g/1", f95_url: "https://f95zone.to/threads/1/", overview: "Mine", locked_fields: ["overview"] },
        { id: 2, title: "Plain game", exe_path: "/g/2", f95_url: "https://f95zone.to/threads/2/", overview: "Text" },
      ]));
    }, opts);
    const url = new URL(previousUrl);
    url.hash = "/settings#field-sources";
    await page.goto(url.toString());
    await page.reload();
    await page.getByTestId("field-order-overview").waitFor();
  };
  const row = (field) => page.getByTestId(`field-order-${field}`);
  const summary = (field) => page.locator(`#field-order-${field}-summary`).innerText();
  const focusedMove = () => page.evaluate(() => document.activeElement?.getAttribute("data-move") || "");
  let phase = "start";
  try {
    phase = "keyboard ordering";
    await start({ off: ["vndb"] });
    check(await summary("overview") === "Automatic", "starts automatic");
    const toggle = page.getByTestId("field-order-overview-toggle");
    await toggle.focus();
    await page.keyboard.press("Enter");
    check(await toggle.getAttribute("aria-expanded") === "true", "Enter opens the order");
    const panel = page.locator("#field-order-overview-panel");
    check(await panel.getByRole("list").getAttribute("aria-labelledby") === "field-order-overview-label", "the list is named by its field");
    check((await panel.locator('[data-site="vndb"]').innerText()).includes("Off on this device"), "a site off on this device is marked");
    const vndbUp = panel.locator('[data-move="vndb-up"]');
    await vndbUp.focus();
    for (let i = 0; i < 3; i++) await page.keyboard.press("Enter");
    const order = await panel.locator("ol > li").evaluateAll((items) => items.map((item) => item.dataset.site));
    check(order[0] === "vndb", `VNDB moved to the top: ${order.join()}`);
    check(await focusedMove() === "vndb-down", `focus stays on the moved site: ${await focusedMove()}`);
    await page.waitForFunction(() => /game/.test(document.querySelector('[data-testid="field-order-overview-preview"]')?.textContent || ""));
    const previewText = await page.getByTestId("field-order-overview-preview").innerText();
    check(/keeps? your own value/.test(previewText), `preview counts kept values: ${previewText}`);

    phase = "apply and undo";
    await page.getByTestId("field-order-overview-apply").click();
    await page.waitForFunction(() => document.querySelector("#field-order-overview-summary")?.textContent?.startsWith("VNDB"));
    check(await page.getByTestId("field-orders-reset-all").isVisible(), "Reset all shows once a field has an order");
    await page.getByRole("button", { name: "Undo" }).last().click();
    await page.waitForFunction(() => document.querySelector("#field-order-overview-summary")?.textContent === "Automatic");

    phase = "failed preview";
    await page.evaluate(() => {
      window.pywebview = { api: { preview_metadata_field_order: async () => ({ success: false, error: "Cannot preview" }) } };
    });
    await page.getByTestId("field-order-engine-toggle").click();
    await page.locator('[data-move="lc-up"]').click();
    await row("engine").locator("[data-save-error]").waitFor();
    check(await page.getByTestId("field-order-engine-apply").isDisabled(), "failed previews cannot be applied");
    await page.getByTestId("field-order-engine-toggle").click();

    phase = "inline error";
    await page.evaluate(() => {
      window.pywebview = { api: { set_metadata_field_order: async () => ({ success: false, error: "Disk is full" }) } };
    });
    await page.getByTestId("field-order-engine-toggle").click();
    await page.locator('[data-move="lc-up"]').click();
    await page.getByTestId("field-order-engine-apply").click();
    const error = row("engine").locator("[data-save-error]");
    await error.waitFor();
    check(/disk is full.*try again/i.test(await error.innerText()), "the error shows in the row");
    check(await page.locator("#field-order-engine-panel").isVisible(), "the panel stays open after an error");
    await page.evaluate(() => { delete window.pywebview; });
    await page.getByTestId("field-order-engine-apply").click();
    await page.waitForFunction(() => document.querySelector("#field-order-engine-summary")?.textContent?.startsWith("LewdCorner"));

    phase = "to top";
    await start({ orders: { rating: ["steam"], title: ["itch", "f95"] } });
    await page.evaluate(() => {
      window.__previews = [];
      window.pywebview = { api: { preview_metadata_field_order: async (field, order) => {
        window.__previews.push(order);
        return { success: true, changed: 1, kept: 0 };
      } } };
    });
    await page.getByTestId("field-order-overview-toggle").click();
    const names = () => panel.locator("ol > li").evaluateAll((items) => items.map((item) => item.dataset.site));
    const count = (await names()).length;
    const last = (await names()).at(-1);
    const lastName = (await panel.locator(`[data-site="${last}"] .source-order-name`).innerText()).trim();
    await panel.locator(`[data-move="${last}-top"]`).focus();
    await page.keyboard.press("Enter");
    check((await names())[0] === last, "To top moves the last site to rank 1 in one press");
    check(await focusedMove() === `${last}-down`, `To top keeps focus on the moved site: ${await focusedMove()}`);
    check(await panel.locator("[data-order-announcement]").innerText() === `${lastName} is now 1 of ${count}.`, "the new rank is announced");
    // Four fast presses (To top, then Down three times) ask for one preview, of the last order.
    for (let i = 0; i < 3; i++) await page.keyboard.press("Enter");
    check((await names())[3] === last, "Down moves the same site again");
    check(await page.getByTestId("field-order-overview-apply").isDisabled(), "Apply waits for the preview");
    await page.waitForFunction(() => window.__previews.length > 0);
    await page.waitForTimeout(600);
    const previews = await page.evaluate(() => window.__previews);
    check(previews.length === 1 && previews[0][3] === last, `one preview for four presses: ${JSON.stringify(previews)}`);
    await page.evaluate(() => { delete window.pywebview; });

    phase = "one order for all fields";
    const stored = () => page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-field-orders") || "{}"));
    const earlier = await stored();
    await panel.locator('[data-move="lc-top"]').click();
    await page.getByTestId("field-order-overview-apply-all").click();
    await page.waitForFunction(() => document.querySelector("#field-order-engine-summary")?.textContent?.startsWith("LewdCorner"));
    const all = await stored();
    check(Object.keys(all).length >= 7 && Object.values(all).every((order) => order[0] === "lc"), `every field starts with LewdCorner: ${JSON.stringify(all)}`);
    check(JSON.stringify(all.engine) === '["lc","f95"]', "a field keeps only the sites that can give it");
    check(await page.evaluate(() => document.activeElement?.getAttribute("data-testid")) === "field-order-overview-toggle", "focus goes back to the row");
    await page.getByRole("button", { name: "Undo" }).last().click();
    await page.waitForFunction(() => document.querySelector("#field-order-engine-summary")?.textContent === "Automatic");
    check(JSON.stringify(await stored()) === JSON.stringify(earlier), `Undo restores every earlier order: ${JSON.stringify(await stored())}`);

    phase = "a failed order does not stay when another field opens";
    await start();
    await page.getByTestId("field-order-title-toggle").click();
    await page.locator('#field-sources [data-move]:not(:disabled)').first().click();
    await page.evaluate(() => { window.pywebview = { api: { set_metadata_field_orders: () => ({ success: false, error: "database is locked" }), set_metadata_field_order: () => ({ success: false, error: "database is locked" }) } }; });
    await page.waitForFunction(() => !document.querySelector('[data-testid="field-order-title-apply"]').disabled);
    await page.getByTestId("field-order-title-apply").click();
    await page.locator("#field-sources").getByRole("button", { name: "Try again" }).waitFor();
    await page.getByTestId("field-order-engine-toggle").click();
    check(await page.locator("#field-sources").getByRole("button", { name: "Try again" }).count() === 0, "Try again of the first field would save the draft of the second one");
    await page.evaluate(() => { delete window.pywebview; });

    phase = "reset all";
    await start({ orders: { engine: ["lc", "f95"] } });
    await page.getByTestId("field-orders-reset-all").click();
    await page.waitForFunction(() => document.querySelector("#field-order-engine-summary")?.textContent === "Automatic");

    phase = "search";
    const search = page.locator("#settings-search-desktop");
    await search.fill("site rating");
    await page.waitForTimeout(400);
    const shown = await page.locator('[data-settings-row^="field-order-"]').evaluateAll((rows) => rows.filter((el) => el.offsetParent).map((el) => el.dataset.settingsRow));
    check(JSON.stringify(shown) === JSON.stringify(["field-order-rating"]), `search finds the rating row: ${shown}`);
    await search.fill("");

    phase = "controller reach";
    await start();
    await page.getByTestId("field-order-title-toggle").focus();
    await dispatch({ type: "activate" });
    check(await page.getByTestId("field-order-title-toggle").getAttribute("aria-expanded") === "true", "A opens the order");
    const reached = [];
    for (let i = 0; i < 4; i++) {
      await dispatch({ type: "move", direction: "down" });
      reached.push(await page.evaluate(() => document.activeElement?.getAttribute("data-move") || document.activeElement?.textContent?.trim() || ""));
    }
    check(reached.some((item) => /-(up|down)$/.test(item)), `controller reaches the move buttons: ${reached.join(" | ")}`);

    phase = "layouts";
    for (const cfg of [{ theme: "light" }, { scale: 150 }, { tv: "on" }]) {
      await start(cfg);
      await page.getByTestId("field-order-overview-toggle").click();
      const layout = await page.locator("#field-sources").evaluate((el) => ({
        overflow: el.scrollWidth - el.clientWidth,
        color: getComputedStyle(el.querySelector(".source-order-name")).color,
        page: document.documentElement.scrollWidth - window.innerWidth,
      }));
      check(layout.overflow <= 1 && layout.page <= 1, `no side scroll at ${JSON.stringify(cfg)}: ${JSON.stringify(layout)}`);
      check(layout.color !== "rgba(0, 0, 0, 0)", `site names are visible at ${JSON.stringify(cfg)}`);
    }

    check(pageErrors.length === 0, `page errors: ${pageErrors.join("; ")}`);
    return "PASS: keyboard ordering with focus kept, To top, one preview for fast presses, one order for all fields with undo, site off marked, preview with kept count, apply and undo, inline error, reset all, search, controller reach, light / 150 % / TV";
  } catch (error) {
    throw new Error(`${phase}: ${error.message}`);
  } finally {
    page.off("pageerror", onError);
    await page.evaluate((previous) => {
      delete window.pywebview;
      for (const [key, value] of previous) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
    await page.goto(previousUrl);
  }
}
