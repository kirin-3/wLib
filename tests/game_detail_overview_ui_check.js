// SPDX-License-Identifier: GPL-3.0-or-later
// Game details, Overview and Info layout:
// - Overview: facts, About, Screenshots, Tags, Your ratings, Series, then Sources as one closed line.
// - Tags: plain, one Tab stop, colors by mouse, keyboard and controller, "Edit tags", Undo in place
//   (several tags, dialog closed, another game open, a failed save).
// - Sources: notices for a gone source and a missing chosen listing stay in view while it is closed.
// - Cover: one 16:9 frame for every image shape and title length, in the full, compact and low header.
// - Info: Version first, the lock list last.
// playwright-cli run-code --filename tests/game_detail_overview_ui_check.js
async page => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previous = await page.evaluate(() => Object.entries(localStorage));
  const previousUrl = page.url();
  const previousViewport = page.viewportSize();
  const base = new URL("/#/", previousUrl).toString();
  const errors = [];
  const onError = (error) => errors.push(error.message);
  page.on("pageerror", onError);
  const dialog = page.getByRole("dialog").filter({ has: page.locator("#game-detail-title") });
  const image = (width, height) => "data:image/svg+xml," + encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}"><rect width="${width}" height="${height}" fill="#345"/></svg>`);
  const TAGS = Array.from({ length: 24 }, (_, index) => `Tag ${String(index + 1).padStart(2, "0")}`);
  const LONG = "The Extraordinarily Long Chronicle of the Harbor Town Lighthouse Keepers and Their Seven Wandering Companions, Season Two";
  const seed = async (settings = {}) => {
    await page.evaluate(({ settings, TAGS, LONG, wide, box, square, shot }) => {
      localStorage.clear();
      const game = (id, title, extra) => ({ id, title, exe_path: `/games/${id}/game.exe`, f95_url: `https://f95zone.to/threads/${id}/`, version: "1.0", ...extra });
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        game(1, "Full", { tags: TAGS.join(", "), overview: "A quiet harbor town.", screenshots: [shot, shot], cover_image_path: wide, publisher: "Harbor Press", developer: "Studio", release_date: "2024-05-17", playtime_seconds: 7200, last_played: "2026-12-01T10:00:00Z", series: "Harbor", series_order: "1" }),
        game(2, "Second", { tags: "A, B, C", series: "Harbor", series_order: "2", cover_image_path: box }),
        game(3, "Alone", { series: "Solo", cover_image_path: square, tags: "" }),
        game(4, "Gone", { source_issues: ["source_gone"] }),
        { id: 5, title: "Title only", exe_path: "/games/5/game.exe" },
        game(6, "Lost listing", { source_listings: { dlsite: "RJ09999999" }, links: [{ source: "dlsite", id: "RJ01000000", url: "https://www.dlsite.com/maniax/work/=/product_id/RJ01000000.html" }] }),
        game(7, LONG, { cover_image_path: box }),
      ]));
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ onboarding: "done", sources_off: [] }));
      localStorage.setItem("wlib-library-view-state", JSON.stringify({ layoutMode: "list", isFiltersCollapsed: true }));
      localStorage.setItem("wlib-ui-motion", "off");
      for (const [key, value] of Object.entries(settings)) localStorage.setItem(key, value);
    }, { settings, TAGS, LONG, wide: image(1600, 900), box: image(600, 800), square: image(500, 500), shot: image(1280, 720) });
    await page.goto(base);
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
  const storedTags = (id) => page.evaluate((id) => JSON.parse(localStorage.getItem("wlib-mock-games")).find((game) => game.id === id).tags, id);
  const waitTags = async (id, expected, message) => {
    await page.waitForFunction(([id, expected]) => JSON.parse(localStorage.getItem("wlib-mock-games")).find((game) => game.id === id).tags === expected, [id, expected], { timeout: 5000 })
      .catch(async () => { throw new Error(`${message}: ${await storedTags(id)}`); });
  };
  const undo = page.getByTestId("toast-stack").getByRole("button", { name: "Undo", exact: true }).last();
  const remove = (tag) => dialog.getByRole("button", { name: `Remove tag ${tag}`, exact: true });
  const controller = (action) => page.evaluate(async (action) => {
    (await import("/src/utils/inputModality.ts")).setInputModality("controller");
    (await import("/src/utils/controllerActions.ts")).dispatchController(action, () => {});
  }, action);
  const focusName = () => page.evaluate(() => document.activeElement?.getAttribute("aria-label") || document.activeElement?.textContent?.trim() || "");
  try {
    await page.setViewportSize({ width: 1280, height: 800 });
    await seed();
    await open("Full");
    await dialog.getByTestId("game-sources-section").waitFor();

    // Order: what the game is comes before where its data is from.
    const order = await dialog.locator("#game-detail-panel-Overview h3").allInnerTexts();
    check(order.map((text) => text.trim().split(/\s*[(\n]/)[0]).join("|") === "Description|Screenshots|Tags|Your ratings|In this series|Sources", `Overview order: ${order.join(" | ")}`);
    check(await dialog.locator("#game-detail-panel-Overview").getByText("Harbor Press").count() === 0, "The publisher must show only in the header");

    // Manage at the bottom edge brings what it opened into view, and Close returns to the line.
    const manage = dialog.getByTestId("sources-manage-toggle");
    await manage.scrollIntoViewIfNeeded();
    await manage.click();
    await page.waitForFunction(() => {
      const row = document.querySelector("#detail-sources-manage .source-row")?.getBoundingClientRect();
      const footer = document.querySelector(".detail-footer").getBoundingClientRect();
      return row && row.top > 0 && row.bottom <= footer.top;
    }, null, { timeout: 5000 }).catch(() => { throw new Error("Opening Sources must show its first row"); });
    await dialog.getByTestId("sources-manage-done").click();
    await page.waitForFunction(() => document.activeElement?.getAttribute("data-testid") === "sources-manage-toggle");

    // Tags: 24 tags are one Tab stop. Arrow keys move; the menu of a tag opens the colors.
    const tagArea = dialog.getByTestId("overview-tags");
    const stops = () => tagArea.locator("button, input").evaluateAll((items) => items.filter((item) => item.tabIndex >= 0).length);
    check(await stops() === 3, `Plain tags must be one Tab stop beside the two heading buttons: ${await stops()}`);
    await dialog.getByRole("button", { name: "Tag 01, show games with this tag" }).focus();
    await page.keyboard.press("ArrowRight");
    check(await focusName() === "Tag 02, show games with this tag", `ArrowRight in the tags: ${await focusName()}`);
    await page.keyboard.press("End");
    check(await focusName() === "Tag 24, show games with this tag", `End in the tags: ${await focusName()}`);
    await page.keyboard.press("Shift+F10");
    const colors = page.locator(".tag-color-picker");
    const setColor = page.getByRole("menuitem", { name: "Set color…", exact: true });
    await setColor.click();
    await colors.waitFor();
    await page.keyboard.press("Escape");
    await colors.waitFor({ state: "hidden" });
    await dialog.getByRole("button", { name: "Tag 03, show games with this tag" }).click({ button: "right" });
    await setColor.click();
    await colors.waitFor();
    await page.keyboard.press("Escape");
    await colors.waitFor({ state: "hidden" });
    await dialog.getByRole("button", { name: "Tag 01, show games with this tag" }).focus();
    await controller({ type: "move", direction: "right" });
    check(await focusName() === "Tag 02, show games with this tag", `The controller must reach every plain tag: ${await focusName()}`);
    await controller({ type: "menu" });
    await setColor.waitFor();
    while (await page.evaluate(() => document.activeElement?.textContent.trim()) !== "Set color…") await controller({ type: "move", direction: "down" });
    await controller({ type: "activate" });
    await colors.waitFor();
    await controller({ type: "back" });
    await colors.waitFor({ state: "hidden" });
    check(await dialog.isVisible(), "Back must close only the colors");
    await page.evaluate(async () => (await import("/src/utils/inputModality.ts")).setInputModality("pointer"));

    // Remove several tags quickly: one toast, and each Undo brings back the last one in its place.
    await dialog.getByTestId("tags-edit-toggle").click();
    check(await stops() === 5, `Edit mode must add only the field and its button: ${await stops()}`);
    await remove("Tag 05").focus();
    for (const next of ["Tag 06", "Tag 07", "Tag 08"]) {
      await page.keyboard.press("Enter");
      await page.waitForFunction((name) => document.activeElement?.getAttribute("aria-label") === `Remove tag ${name}`, next);
    }
    await waitTags(1, TAGS.filter((tag) => !["Tag 05", "Tag 06", "Tag 07"].includes(tag)).join(", "), "Three tags must go");
    await page.getByText("Removed 3 tags. Undo brings back “Tag 07” first.").waitFor();
    await page.waitForFunction(() => document.querySelectorAll('[data-testid="toast-stack"] [data-undo-id]').length === 1, null, { timeout: 3000 })
      .catch(() => { throw new Error("Several removals must show one toast"); });
    await undo.click();
    await waitTags(1, TAGS.filter((tag) => !["Tag 05", "Tag 06"].includes(tag)).join(", "), "The first Undo must bring back the last tag in its place");
    await page.getByText("Removed 2 tags. Undo brings back “Tag 06” first.").waitFor();
    await undo.click();
    await waitTags(1, TAGS.filter((tag) => tag !== "Tag 05").join(", "), "The second Undo must bring back the one before");

    // The dialog shows another game: Undo changes the first game only.
    await page.getByText("Removed the tag “Tag 05”.").waitFor();
    await close();
    await open("Second");
    await undo.click();
    await waitTags(1, TAGS.join(", "), "Undo must reach the game of the toast");
    check(await storedTags(2) === "A, B, C" && await dialog.getByRole("button", { name: "Tag 05, show games with this tag" }).count() === 0, "Undo must not touch the open game");
    // The dialog is closed: the same.
    await dialog.getByTestId("tags-edit-toggle").click();
    await remove("B").click();
    await waitTags(2, "A, C", "B must go");
    await close();
    await undo.click();
    await waitTags(2, "A, B, C", "Undo after closing must restore the tag in its place");
    await open("Second");
    check((await dialog.locator(".detail-tag-pill").allInnerTexts()).map((text) => text.trim()).join() === "A,B,C", "The reopened dialog must show the restored tag");
    // A save that fails puts the tag back and offers no Undo.
    await dialog.getByTestId("tags-edit-toggle").click();
    await page.evaluate(() => { window.pywebview = { api: { update_game: () => ({ success: false, error: "Simulated failure" }) } }; });
    await remove("C").click();
    await dialog.getByTestId("tags-save-status").getByText(/Simulated failure/).or(tagArea.getByText(/Simulated failure/)).first().waitFor();
    await page.evaluate(() => { delete window.pywebview; });
    check(await undo.count() === 0 && await remove("C").count() === 1, "A removal that did not save must offer no Undo");
    check((await dialog.getByTestId("game-series-list").getByRole("listitem").count()) === 2, "A series of two shows as a list");
    await close();

    // A series with only this game, no tags, no description, no playtime.
    await open("Alone");
    check(await dialog.getByTestId("game-series-list").count() === 0 && await dialog.getByTestId("game-series-chip").isVisible(), "A series of one shows only in the header");
    check(!/Never|0\.0 hrs/.test(await dialog.locator("#game-detail-panel-Overview").innerText()), "Empty facts must not show");
    check(await dialog.getByRole("button", { name: "Add tags", exact: true }).isVisible(), "A game without tags offers to add some");
    await close();

    // What needs the user shows while Sources is closed.
    await open("Gone");
    const toggle = dialog.getByTestId("sources-manage-toggle");
    check(await dialog.getByTestId("source-needed").getByText("A source page of this game was removed from its site.").isVisible() && await toggle.getAttribute("aria-expanded") === "false", "A gone source must show without opening Sources");
    check(await dialog.getByTestId("migrate-source-btn").count() === 1, "The way to a new source must be beside the notice, once");
    await toggle.click();
    check(await dialog.getByTestId("migrate-source-btn").count() === 1, "Opening Sources must not repeat the button");
    await close();
    await open("Lost listing");
    await dialog.getByTestId("source-listing-note").getByRole("button", { name: "Show listings" }).click();
    await page.waitForFunction(() => document.activeElement?.matches('[data-testid="source-listings"] > summary'));
    await close();
    await open("Title only");
    check(await dialog.getByTestId("detail-facts").count() === 0 && await dialog.getByTestId("sources-line").innerText() === "None", "A title-only game shows no facts and no source");
    check(await dialog.getByTestId("source-needed").getByRole("button", { name: "Find sources…" }).isVisible(), "A game without a source must offer to find one");
    await close();

    // Info: Version is in view at once, and the lock list is the last group.
    await open("Full");
    await dialog.getByRole("tab", { name: "Info", exact: true }).click();
    const info = dialog.locator("#game-detail-panel-Info");
    check(await info.locator("#detail-version").evaluate((el) => el.getBoundingClientRect().bottom < el.closest(".detail-scroller").getBoundingClientRect().bottom), "Version must be in view when Info opens");
    const fields = await info.locator('input[id^="detail-"], textarea[id^="detail-"], select#detail-engine').evaluateAll((items) => items.map((item) => item.id.replace("detail-", "")));
    check(fields.slice(0, 5).join() === "version,finished-version,engine,title,developer", `First Info fields: ${fields.slice(0, 5)}`);
    const groups = await info.locator("h3").allInnerTexts();
    check(groups.map((text) => text.split("\n")[0].trim()).join("|") === "Main details|More details|Artwork|Links|Where data comes from|Where fields come from|Where tags come from|Where screenshots come from|Where updates and status come from|Where downloads come from|Metadata protection", `Info groups: ${groups.join(" | ")}`);
    await close();

    // The cover frame: 16:9 everywhere, and it never follows the text.
    const frame = (selector) => dialog.evaluate((root, selector) => {
      const box = root.querySelector(selector).getBoundingClientRect();
      const img = root.querySelector(`${selector} img`);
      return { width: box.width, height: box.height, fit: img && getComputedStyle(img).objectFit };
    }, selector);
    for (const [label, size, settings] of [["1280x800", [1280, 800], {}], ["1920x1080", [1920, 1080], {}], ["800x600", [800, 600], {}], ["narrow", [420, 900], {}], ["TV", [1280, 800], { "wlib-tv-mode": "on" }], ["150%", [1280, 800], { "wlib-interface-scale": "150" }]]) {
      await page.setViewportSize({ width: size[0], height: size[1] });
      await seed(settings);
      const widths = new Set();
      for (const [title, fit] of [["Full", "cover"], ["Second", "contain"], ["Alone", "contain"], [LONG, "contain"]]) {
        await open(title);
        await page.waitForFunction((fit) => { const img = document.querySelector(".game-cover img"); return img?.complete && getComputedStyle(img).objectFit === fit; }, fit, { timeout: 5000 })
          .catch(() => { throw new Error(`${label}: ${title} must use ${fit}`); });
        const now = await frame(".game-cover");
        widths.add(Math.round(now.width));
        check(Math.abs(now.width / now.height - 16 / 9) < 0.03, `${label} ${title}: cover ${now.width}x${now.height}`);
        const inside = await dialog.evaluate((root) => root.scrollWidth <= root.clientWidth + 1 && root.querySelector(".game-cover").getBoundingClientRect().bottom <= root.querySelector(".detail-tabs").getBoundingClientRect().top);
        check(inside, `${label} ${title}: the header must hold the cover`);
        await close();
      }
      check(widths.size === 1, `${label}: the cover must keep one size: ${[...widths]}`);
    }
    await page.setViewportSize({ width: 1280, height: 800 });
    await seed();
    await open("Full");
    await dialog.locator(".detail-scroller").evaluate((el) => { el.scrollTop = el.scrollHeight; });
    await dialog.locator(".detail-compact-bar.is-visible").waitFor();
    const compact = await frame(".compact-cover");
    check(Math.abs(compact.width / compact.height - 16 / 9) < 0.03 && compact.fit === "cover", `Compact cover: ${JSON.stringify(compact)}`);
    check(!errors.length, `Page errors: ${errors.join("; ")}`);
    return "PASS: Overview order, plain tags and Undo, source notices, facts, series, Info order, the cover frame in 6 layouts";
  } finally {
    page.off("pageerror", onError);
    await page.evaluate((entries) => {
      delete window.pywebview;
      localStorage.clear();
      for (const [key, value] of entries) localStorage.setItem(key, value);
    }, previous);
    if (previousViewport) await page.setViewportSize(previousViewport);
    await page.goto(previousUrl);
    await page.reload();
  }
}
