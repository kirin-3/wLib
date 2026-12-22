// SPDX-License-Identifier: GPL-3.0-or-later
// Game details → Info → "Where tags come from" (customize-game-artwork-and-tags).
// Run on the Vite dev server in an isolated playwright-cli session:
// playwright-cli run-code --filename tests/tag_sources_ui_check.js
// Checks keyboard mode and source changes, origins, Undo, a normalized
// exclusion, a personal removal that survives Reset and comes back with
// Restore, the locked note, controller reach, and light / 150 % / TV layouts.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const keys = ["wlib-mock-games", "wlib-mock-settings", "wlib-mock-tag-lists", "wlib-mock-tag-state", "wlib-theme", "wlib-tv-mode", "wlib-interface-scale", "wlib-ui-motion"];
  const previous = await page.evaluate((keys) => keys.map((key) => [key, localStorage.getItem(key)]), keys);
  const previousUrl = page.url();
  const pageErrors = [];
  const onError = (error) => pageErrors.push(error.message);
  page.on("pageerror", onError);
  const dispatch = (action) => page.evaluate(async (act) => {
    const modUrl = performance.getEntriesByType("resource").map((x) => x.name).find((x) => /\/src\/utils\/controllerActions\.ts/.test(x));
    (await import(modUrl)).dispatchController(act, () => {});
  }, action);
  const lists = {
    951: {
      f95: ["3dcg", "male protagonist"],
      dlsite: ["netorare", "pure love", "heartwarming"],
      vndb: ["male protagonist", "married heroine"],
    },
  };
  const start = async (opts = {}) => {
    await page.evaluate(({ opts, lists }) => {
      localStorage.setItem("wlib-theme", opts.theme || "dark");
      localStorage.setItem("wlib-tv-mode", opts.tv || "off");
      localStorage.setItem("wlib-interface-scale", String(opts.scale || 100));
      localStorage.setItem("wlib-ui-motion", "off");
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ source_tags_enabled: opts.othersOff ? false : true }));
      localStorage.setItem("wlib-mock-tag-lists", JSON.stringify(lists));
      localStorage.removeItem("wlib-mock-tag-state");
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        {
          id: 951,
          title: "Tag game",
          exe_path: "/g/951/game.exe",
          ownership: "owned",
          f95_url: "https://f95zone.to/threads/tag-game.951/",
          tags: "3dcg, male protagonist, netorare, pure love, heartwarming, married heroine, my pick",
          locked_fields: opts.locked ? ["tags"] : [],
        },
      ]));
    }, { opts, lists });
    await page.goto(new URL("/#/", previousUrl).toString());
    await page.reload();
    await page.getByRole("heading", { name: "Your library" }).waitFor();
    const card = page.locator('[data-game-id="951"]').first();
    await card.waitFor();
    await card.getByText("Tag game", { exact: true }).first().click();
    const detail = page.getByRole("dialog");
    await detail.waitFor();
    await detail.getByRole("tab", { name: "Info" }).click();
    return detail;
  };
  const origins = (detail) => detail.locator(".tag-sources-origin").evaluateAll((items) =>
    Object.fromEntries(items.map((item) => [item.dataset.tag, item.querySelector(".tag-sources-detail")?.textContent?.trim() || ""])));
  const storedTags = () => page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-games") || "[]")[0]?.tags || "");
  let phase = "start";
  try {
    phase = "open with the keyboard";
    let detail = await start();
    const toggle = detail.getByTestId("tag-sources-toggle");
    await toggle.focus();
    await page.keyboard.press("Enter");
    check(await toggle.getAttribute("aria-expanded") === "true", "Enter opens the section");
    await detail.locator(".tag-sources-origin").first().waitFor();
    let seen = await origins(detail);
    check(seen["male protagonist"] === "From F95Zone and VNDB", `one tag, two origins: ${seen["male protagonist"]}`);
    check(seen["my pick"] === "Yours", `a tag no source gives is the user's: ${seen["my pick"]}`);

    phase = "selected sources by keyboard";
    await detail.getByTestId("tag-mode-selected").focus();
    await page.keyboard.press("Space");
    await detail.getByTestId("tag-source-vndb").waitFor();
    const vndb = detail.getByTestId("tag-source-vndb");
    check(await vndb.isChecked(), "every contributing source starts selected");
    await vndb.focus();
    await page.keyboard.press("Space");
    await page.waitForFunction(() => !/married heroine/.test(JSON.parse(localStorage.getItem("wlib-mock-games") || "[]")[0]?.tags || ""));
    seen = await origins(detail);
    check(seen["male protagonist"] === "From F95Zone", `the left-out source no longer counts: ${seen["male protagonist"]}`);
    check(seen["my pick"] === "Yours", "the personal addition stays");
    check(await detail.locator(".tag-sources-row[data-site=\"vndb\"]").getAttribute("data-status") === "left-out", "VNDB is marked as left out");

    phase = "undo";
    await page.getByRole("button", { name: "Undo" }).last().click();
    await page.waitForFunction(() => /married heroine/.test(JSON.parse(localStorage.getItem("wlib-mock-games") || "[]")[0]?.tags || ""));
    check(await detail.getByTestId("tag-source-vndb").isChecked(), "Undo selects VNDB again");

    phase = "exclusion";
    const input = detail.getByTestId("tag-exclude-input");
    await input.focus();
    await page.keyboard.type("Pure-Love");
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => !/pure love/.test(JSON.parse(localStorage.getItem("wlib-mock-games") || "[]")[0]?.tags || ""));
    check(await detail.locator(".tag-sources-chip").filter({ hasText: "Pure-Love" }).count() === 1, "the exclusion shows as a chip");

    phase = "personal removal survives reset";
    await detail.getByRole("tab", { name: "Overview" }).click();
    await detail.getByTestId("tags-edit-toggle").click();
    await detail.getByRole("button", { name: "Remove tag netorare" }).click();
    await page.waitForFunction(() => !/netorare/.test(JSON.parse(localStorage.getItem("wlib-mock-games") || "[]")[0]?.tags || ""));
    await detail.getByRole("tab", { name: "Info" }).click();
    await detail.getByTestId("tag-sources-reset").waitFor();
    await detail.getByTestId("tag-sources-reset").click();
    await page.waitForFunction(() => /pure love/.test(JSON.parse(localStorage.getItem("wlib-mock-games") || "[]")[0]?.tags || ""));
    check(!/netorare/.test(await storedTags()), "Reset keeps the tag the user removed");
    const restore = detail.getByTestId("tag-restore-netorare");
    await restore.waitFor();
    await restore.focus();
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => /netorare/.test(JSON.parse(localStorage.getItem("wlib-mock-games") || "[]")[0]?.tags || ""));

    phase = "locked and gated notes";
    detail = await start({ locked: true, othersOff: true });
    await detail.getByTestId("tag-sources-toggle").click();
    await detail.getByTestId("tag-sources-locked").waitFor();
    await detail.getByTestId("tag-sources-gated").waitFor();
    check(await detail.locator(".tag-sources-row[data-site=\"dlsite\"]").getAttribute("data-status") === "gated", "the switch gates DLsite");

    phase = "controller reach";
    detail = await start();
    await detail.getByTestId("tag-sources-toggle").focus();
    await dispatch({ type: "activate" });
    check(await detail.getByTestId("tag-sources-toggle").getAttribute("aria-expanded") === "true", "A opens the section");
    const reached = [];
    for (let i = 0; i < 6; i++) {
      await dispatch({ type: "move", direction: "down" });
      reached.push(await page.evaluate(() => document.activeElement?.getAttribute("data-testid") || document.activeElement?.textContent?.trim() || ""));
    }
    check(reached.some((item) => /^tag-mode-/.test(item)), `controller reaches the mode choices: ${reached.join(" | ")}`);

    phase = "layouts";
    for (const cfg of [{ theme: "light" }, { scale: 150 }, { tv: "on" }]) {
      detail = await start(cfg);
      await detail.getByTestId("tag-sources-toggle").click();
      await detail.locator(".tag-sources-origin").first().waitFor();
      const layout = await detail.getByTestId("tag-sources").evaluate((el) => ({
        overflow: el.scrollWidth - el.clientWidth,
        color: getComputedStyle(el.querySelector(".tag-sources-name")).color,
        page: document.documentElement.scrollWidth - window.innerWidth,
      }));
      check(layout.overflow <= 1 && layout.page <= 1, `no side scroll at ${JSON.stringify(cfg)}: ${JSON.stringify(layout)}`);
      check(layout.color !== "rgba(0, 0, 0, 0)", `source names are visible at ${JSON.stringify(cfg)}`);
    }

    check(pageErrors.length === 0, `page errors: ${pageErrors.join("; ")}`);
    return "PASS: keyboard open, origins, selected sources, undo, normalized exclusion, removal kept by reset, restore, locked and gated notes, controller reach, light / 150 % / TV";
  } catch (error) {
    throw new Error(`${phase}: ${error.message}`);
  } finally {
    page.off("pageerror", onError);
    await page.evaluate((previous) => {
      for (const [key, value] of previous) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
    await page.goto(previousUrl);
  }
}
