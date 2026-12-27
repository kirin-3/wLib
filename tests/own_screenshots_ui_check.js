// SPDX-License-Identifier: GPL-3.0-or-later
// The user's own screenshots in the game details (add-custom-screenshots):
// - Add: several files, partly refused, more than fit, cancelled; a game without a thread.
// - Edit: move by pointer, keyboard and controller, the focus after a move and after a removal.
// - Remove with Undo: a file and a link, the offer that ends, closed details, a failed delete, the Info field.
// - Paste: one image, two files, a text field, text only, another dialog on top, another game during the save.
// - Light, 150 %, TV mode and a narrow window.
// Run on the Vite dev server in an isolated playwright-cli session:
// playwright-cli run-code --filename tests/own_screenshots_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previous = await page.evaluate(() => Object.entries(localStorage));
  const previousUrl = page.url();
  const previousViewport = page.viewportSize();
  const base = new URL("/#/", previousUrl).toString();
  const errors = [];
  const onError = (error) => errors.push(error.message);
  page.on("pageerror", onError);
  const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180"><rect width="320" height="180" fill="#357"/></svg>';
  const hosts = /^https:\/\/img\.example\//;
  // The name after the last "/" or "#" tells the images apart; "broken" never loads.
  await page.route(hosts, (route) => /broken/.test(route.request().url())
    ? route.fulfill({ status: 404, body: "" })
    : route.fulfill({ contentType: "image/svg+xml", body: svg }));
  const link = (name) => `https://img.example/${name}`;
  const file = (name) => ({ name: `${name}.png`, url: `data:image/svg+xml,${encodeURIComponent(svg)}#${name}` });
  const PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==";
  const detail = page.getByRole("dialog").filter({ has: page.locator("#game-detail-title") });
  const section = detail.getByTestId("overview-screenshots");
  const add = section.getByTestId("screenshots-add");
  const edit = section.getByTestId("screenshots-edit");
  const toast = (text) => page.locator(".toast").filter({ hasText: text });
  const undo = page.getByTestId("toast-stack").getByRole("button", { name: "Undo", exact: true }).last();
  const names = () => section.locator(".shot-tile").evaluateAll((tiles) => tiles
    .filter((tile) => tile.getClientRects().length)
    .map((tile) => {
      const src = tile.querySelector("img")?.getAttribute("src") ?? "";
      return !src ? "broken" : src.startsWith("data:image/png") ? "pasted" : src.split(/[/#]/).pop();
    }).join(" "));
  const waitNames = async (expected, message) => {
    for (let index = 0; index < 60; index++) {
      if (await names() === expected) return;
      await page.waitForTimeout(50);
    }
    throw new Error(`${message}: "${await names()}", expected "${expected}"`);
  };
  const focusLabel = () => page.evaluate(() => document.activeElement?.getAttribute("aria-label") ?? document.activeElement?.textContent?.trim() ?? "");
  const waitFocus = async (expected, message) => {
    await page.waitForFunction((label) => document.activeElement?.getAttribute("aria-label") === label, expected, { timeout: 3000 })
      .catch(async () => { throw new Error(`${message}: focus is on "${await focusLabel()}"`); });
  };
  const button = (name) => section.getByRole("button", { name, exact: true });
  const picker = (images) => page.evaluate((images) => localStorage.setItem("wlib-mock-choose-screenshots", JSON.stringify(images)), images);
  const storedLinks = (id) => page.evaluate((id) => JSON.parse(localStorage.getItem("wlib-mock-games")).find((game) => game.id === id).user_screenshots ?? [], id);
  const storedFiles = (id) => page.evaluate((id) => Object.keys(JSON.parse(localStorage.getItem("wlib-mock-own-screenshots") || "{}")[id]?.files ?? {}).length, id);
  const clearToasts = async () => {
    // Click in the page: a toast can time out between finding and clicking it.
    for (let index = 0; index < 8 && await page.locator(".toast").count(); index++) {
      await page.evaluate(() => document.querySelectorAll('.toast button[aria-label="Dismiss notification"]').forEach((button) => button.click()));
      await page.waitForTimeout(30);
    }
  };
  const start = async (opts = {}) => {
    await page.evaluate(({ opts, links }) => {
      localStorage.clear();
      const game = (id, title, extra = {}) => ({ id, title, exe_path: `/games/${id}/game.exe`, version: "1.0", ...extra });
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        game(1, "Thread game", { f95_url: "https://f95zone.to/threads/1/", screenshots: [links.site], user_screenshots: [links.a, links.b] }),
        game(2, "Bare game"),
        game(3, "Third game", { f95_url: "https://f95zone.to/threads/3/" }),
        game(4, "Full game", { user_screenshots: Array.from({ length: 48 }, (_, index) => `${links.a}${index}`) }),
        game(5, "Broken game", { user_screenshots: [links.a, links.broken, links.b] }),
      ]));
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ onboarding: "done", sources_off: [] }));
      localStorage.setItem("wlib-library-view-state", JSON.stringify({ layoutMode: "list", isFiltersCollapsed: true }));
      localStorage.setItem("wlib-ui-motion", "off");
      for (const [key, value] of Object.entries(opts)) localStorage.setItem(key, value);
    }, { opts, links: { a: link("a"), b: link("b"), site: link("site"), broken: link("broken") } });
    await page.goto(base);
    await page.reload();
  };
  const open = async (title) => {
    await page.getByRole("row", { name: title, exact: true }).press("Enter");
    await detail.getByRole("heading", { name: title, exact: true }).waitFor();
    await add.waitFor();
  };
  const close = async () => {
    await detail.getByRole("button", { name: "Close", exact: true }).click();
    await detail.waitFor({ state: "hidden" });
  };
  // A paste as the browser sends it: images are files of the clipboard data.
  const paste = (items, selector = "") => page.evaluate(({ items, selector }) => {
    const data = new DataTransfer();
    for (const item of items) {
      if (item.text) { data.setData("text/plain", item.text); continue; }
      const bytes = item.size ? new Uint8Array(item.size) : Uint8Array.from(atob(item.data), (char) => char.charCodeAt(0));
      data.items.add(new File([bytes], item.name, { type: item.type }));
    }
    const target = selector ? document.querySelector(selector) : document.activeElement ?? document.body;
    target.dispatchEvent(new ClipboardEvent("paste", { clipboardData: data, bubbles: true, cancelable: true }));
  }, { items, selector });
  const image = { name: "image.png", type: "image/png", data: PNG };
  const controller = (action) => page.evaluate(async (action) => {
    const modality = "/src/utils/inputModality.ts";
    const actions = "/src/utils/controllerActions.ts";
    (await import(modality)).setInputModality("controller");
    (await import(actions)).dispatchController(action, () => {});
  }, action);

  let phase = "start";
  try {
    await page.setViewportSize({ width: 1280, height: 800 });
    await start();
    await open("Thread game");
    await waitNames("a b site", "own links come first");

    phase = "add";
    await add.click(); // the picker is cancelled
    await page.waitForTimeout(100);
    check(await page.locator(".toast").count() === 0 && await names() === "a b site", "a cancelled picker changes nothing");
    const height = await detail.evaluate((element) => element.getBoundingClientRect().height);
    await picker([file("one"), { name: "bad.png", refuse: "The file is not a supported image." }, file("two")]);
    await add.click();
    await waitNames("a b one two site", "new files go behind the own ones, in the picker's order");
    await toast("2 screenshots added. “bad.png” was not added: The file is not a supported image.").waitFor();
    check(await detail.evaluate((element) => element.getBoundingClientRect().height) === height, "the strip does not change the dialog's height");
    await clearToasts();
    await section.locator(".screenshot-thumb-button").nth(2).click();
    const lightbox = page.getByRole("dialog").last();
    await lightbox.locator("img").first().waitFor();
    check(((await lightbox.locator("img").first().getAttribute("src")) ?? "").endsWith("#one"), "a thumbnail opens its own image");
    await page.keyboard.press("Escape");
    await page.waitForFunction(() => document.querySelectorAll('[aria-modal="true"]').length === 1);
    await page.evaluate(() => localStorage.setItem("wlib-mock-screenshot-delay", "400"));
    await picker([file("three")]);
    await add.click();
    await section.getByText("Adding…", { exact: true }).waitFor();
    await add.click({ force: true }); // refused while the first add runs
    await waitNames("a b one two three site", "one slow add");
    await page.waitForTimeout(500);
    check(await names() === "a b one two three site", "a second add during the first one is refused");
    await page.evaluate(() => localStorage.removeItem("wlib-mock-screenshot-delay"));
    await clearToasts();

    phase = "move";
    check(await section.locator("[data-move]").count() === 0, "no move buttons outside edit mode");
    await edit.click();
    check(await section.locator("[data-remove-shot]").count() === 5, "only own images have buttons");
    check(await section.locator(".shot-tile--site [data-move], .shot-tile--site [data-remove-shot]").count() === 0, "site images have none");
    await button("Move screenshot 2 left").focus();
    await page.keyboard.press("Enter");
    await waitNames("b a one two three site", "move by keyboard");
    // The first image cannot go further left, so its other button has the focus.
    await waitFocus("Move screenshot 1 right", "focus after a move to the start");
    await page.keyboard.press("Enter");
    await waitNames("a b one two three site", "move back");
    await waitFocus("Move screenshot 2 right", "focus follows the moved image");
    await page.keyboard.press("Enter");
    await page.keyboard.press("Enter");
    await waitNames("a one two b three site", "two quick moves");
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-own-screenshots"))[1].places.map((place) => place.after).join() === "1,1,2");
    // A real pointer drag: the third one goes in front of the first.
    const box = async (index) => section.locator(".shot-tile").nth(index).boundingBox();
    const from = await box(2);
    const to = await box(0);
    await page.mouse.move(from.x + from.width / 2, from.y + 20);
    await page.mouse.down();
    await page.mouse.move(from.x + from.width / 2 - 12, from.y + 22, { steps: 3 });
    await page.mouse.move(to.x + to.width / 2, to.y + 20, { steps: 8 });
    await page.mouse.up();
    await waitNames("two a one b three site", "move by pointer");
    await button("Move screenshot 1 right").focus();
    await controller({ type: "activate" });
    await waitNames("a two one b three site", "move by controller");
    await waitFocus("Move screenshot 2 right", "focus after a controller move");
    await controller({ type: "move", direction: "left" });
    await waitFocus("Remove screenshot 2", "the controller reaches every button");
    await page.reload();
    await open("Thread game");
    await waitNames("a two one b three site", "the order stays after a restart");
    await edit.click();
    await page.evaluate(() => localStorage.setItem("wlib-mock-screenshot-fail", "arrange"));
    await button("Move screenshot 1 right").click();
    await toast("The order could not be saved.").waitFor();
    await waitNames("a two one b three site", "a failed move shows the saved order again");
    await page.evaluate(() => localStorage.removeItem("wlib-mock-screenshot-fail"));
    await clearToasts();

    phase = "remove a file";
    await button("Remove screenshot 2").focus();
    await page.keyboard.press("Enter");
    await waitNames("a one b three site", "a removed file leaves at once");
    await waitFocus("Remove screenshot 2", "focus after a removal");
    check(await storedFiles(1) === 3, "the file stays during the offer");
    // A move during the offer keeps the place of the hidden file.
    await button("Move screenshot 1 right").click();
    await waitNames("one a b three site", "a move during the offer");
    await undo.click();
    await waitNames("one two a b three site", "Undo of a file");
    await button("Remove screenshot 1").click();
    await waitNames("two a b three site", "removed again");
    await close();
    await undo.waitFor(); // the offer outlives the details
    await page.mouse.move(5, 5);
    await page.waitForFunction(() => Object.keys(JSON.parse(localStorage.getItem("wlib-mock-own-screenshots"))[1].files).length === 2, null, { timeout: 12000 });
    await open("Thread game");
    await waitNames("two a b three site", "the file is gone after the offer");
    await edit.click();
    await page.evaluate(() => localStorage.setItem("wlib-mock-screenshot-fail", "remove"));
    await button("Remove screenshot 1").click();
    await waitNames("a b three site", "hidden before the delete");
    await toast("Screenshot removed.").getByRole("button", { name: /dismiss|close/i }).click(); // ends the offer
    await toast("The screenshot was not removed. Access is denied.").waitFor();
    await waitNames("two a b three site", "a failed delete brings the file back");
    await page.evaluate(() => localStorage.removeItem("wlib-mock-screenshot-fail"));
    await clearToasts();

    phase = "remove a link";
    await button("Remove screenshot 2").click();
    await waitNames("two b three site", "a removed link leaves");
    await page.waitForFunction((b) => JSON.stringify(JSON.parse(localStorage.getItem("wlib-mock-games"))[0].user_screenshots) === JSON.stringify([b]), link("b"));
    await detail.getByRole("tab", { name: "Info" }).click();
    const field = detail.locator("#detail-user-screenshots");
    await page.waitForFunction((b) => document.querySelector("#detail-user-screenshots")?.value === b, link("b"), { timeout: 4000 })
      .catch(async () => { throw new Error(`the Info field follows a removal: ${await field.inputValue()}`); });
    await undo.click();
    await page.waitForFunction((both) => document.querySelector("#detail-user-screenshots")?.value === both, `${link("a")}\n${link("b")}`, { timeout: 4000 })
      .catch(async () => { throw new Error(`the Info field follows Undo: ${await field.inputValue()}`); });
    await detail.getByRole("tab", { name: "Overview" }).click();
    await waitNames("two a b three site", "Undo of a link");
    await close();
    await clearToasts();

    phase = "games without screenshots";
    await open("Bare game");
    check(await section.locator(".screenshot-empty, .screenshot-strip").count() === 0, "a game without a thread shows only the heading");
    check(await edit.count() === 0, "nothing to edit yet");
    await picker([file("solo")]);
    await add.focus();
    await controller({ type: "activate" });
    await waitNames("solo", "add by controller to a game without a thread");
    await edit.click();
    await button("Remove screenshot 1").click();
    await waitFocus("Add screenshots", "focus after the last removal");
    await undo.click();
    await waitNames("solo", "Undo of the only one");
    await close();
    await open("Third game");
    await section.getByText("This thread has no screenshots.").waitFor();
    await picker([file("own")]);
    await add.click();
    await waitNames("own", "own only");
    check(await section.locator(".screenshot-empty").count() === 0, "no hint beside own screenshots");
    await close();
    await clearToasts();
    await open("Full game");
    await picker(["1", "2", "3", "4", "5"].map(file));
    await add.click();
    await toast("2 screenshots added. 3 did not fit. A game can have at most 50 of your own screenshots.").waitFor();
    await close();
    await clearToasts();
    await open("Broken game");
    await waitNames("a b", "a broken image is hidden");
    await edit.click();
    await waitNames("a broken b", "a broken own image can be removed in edit mode");
    await button("Remove screenshot 2").click();
    await waitNames("a b", "the broken one is gone");
    await close();
    await clearToasts();

    phase = "paste";
    await open("Bare game");
    await paste([image]);
    await waitNames("solo pasted", "paste of a captured image");
    await toast("1 screenshot added.").waitFor();
    await paste([{ ...image, name: "a.png" }, { ...image, name: "b.png" }, { name: "Game.zip", type: "application/zip", data: PNG }]);
    await waitNames("solo pasted pasted pasted", "paste of two copied files");
    await clearToasts();
    await paste([{ text: "https://img.example/x.png" }]);
    await paste([{ name: "Game.zip", type: "application/zip", data: PNG }]);
    await page.waitForTimeout(150);
    check(await names() === "solo pasted pasted pasted" && await page.locator(".toast").count() === 0, "text and other files change nothing");
    await paste([{ name: "photo.bmp", type: "image/bmp", data: "Qk0AAAAA" }, { name: "huge.png", type: "image/png", size: 20 * 1024 * 1024 + 1 }]);
    await toast("“photo.bmp” was not added: The file is not a supported image").waitFor();
    await toast("“huge.png” was not added: The image is larger than 20 MiB.").waitFor();
    await clearToasts();
    await detail.getByRole("tab", { name: "Info" }).click();
    await paste([image], "#detail-user-screenshots");
    await page.waitForTimeout(150);
    check(await storedFiles(2) === 4, "a paste into a text field adds nothing");
    await paste([image], "#game-detail-title");
    await toast("1 screenshot added.").waitFor(); // on any tab
    await detail.getByRole("tab", { name: "Overview" }).click();
    await clearToasts();
    await section.locator(".screenshot-thumb-button").first().click();
    await page.waitForFunction(() => document.querySelectorAll('[aria-modal="true"]').length === 2);
    await paste([image]);
    await page.waitForTimeout(150);
    check(await storedFiles(2) === 5, "nothing is added while another dialog is on top");
    await page.keyboard.press("Escape");
    await page.waitForFunction(() => document.querySelectorAll('[aria-modal="true"]').length === 1);
    // Another game opens before the image is saved.
    await page.evaluate(() => localStorage.setItem("wlib-mock-screenshot-delay", "900"));
    await paste([image]);
    await close();
    await open("Third game");
    await toast("1 screenshot added.").waitFor();
    check(await storedFiles(2) === 6 && await storedFiles(3) === 1 && await names() === "own", "the image goes to the game that was open at the paste");
    await page.evaluate(() => localStorage.removeItem("wlib-mock-screenshot-delay"));
    await close();

    phase = "layouts";
    for (const [label, size, settings] of [
      ["dark", [1280, 800], {}],
      ["light", [1280, 800], { "wlib-theme": "light" }],
      ["150%", [1280, 800], { "wlib-interface-scale": "150" }],
      ["TV", [1280, 800], { "wlib-tv-mode": "on" }],
      ["narrow", [420, 900], {}],
    ]) {
      await page.setViewportSize({ width: size[0], height: size[1] });
      await start({ ...settings, "wlib-mock-choose-screenshots": JSON.stringify([{ ...file("tall"), url: `data:image/svg+xml,${encodeURIComponent(svg.replace('width="320"', 'width="40"'))}#tall` }]) });
      await open("Thread game");
      await add.click();
      await waitNames("a b tall site", `${label}: add`);
      await edit.click();
      const layout = await section.evaluate((element) => {
        const strip = element.querySelector(".screenshot-strip").getBoundingClientRect();
        const buttons = [...element.querySelectorAll("[data-own-item]")].map((tile) => {
          const outer = tile.getBoundingClientRect();
          return [...tile.querySelectorAll(".shot-action")].every((item) => {
            const inner = item.getBoundingClientRect();
            return inner.left >= outer.left - 1 && inner.right <= outer.right + 1 && inner.top >= strip.top && inner.bottom <= strip.bottom;
          });
        });
        const action = element.querySelector(".shot-action:not(:disabled)");
        const style = getComputedStyle(action);
        return {
          inside: buttons.every(Boolean),
          size: action.offsetHeight,
          contrast: style.color !== style.backgroundColor,
          overflow: element.scrollWidth - element.clientWidth,
          page: document.documentElement.scrollWidth - window.innerWidth,
        };
      });
      check(layout.inside && layout.contrast && layout.overflow <= 1 && layout.page <= 1, `${label}: ${JSON.stringify(layout)}`);
      check(layout.size >= (label === "TV" ? 44 : 36), `${label}: target size ${layout.size}`);
      if (globalThis.__ownShots) await globalThis.__ownShots(page, label);
      await close();
    }
    check(!errors.length, `page errors: ${errors.join(" | ")}`);
    return "PASS: add, partly refused, limit, cancel, slow add, move by keyboard, pointer and controller, focus, restart, failed move, remove and Undo of a file and a link, ended offer, closed details, failed delete, Info field, no thread, broken image, paste cases, light / 150 % / TV / narrow";
  } catch (error) {
    throw new Error(`${phase}: ${error.message}`);
  } finally {
    page.off("pageerror", onError);
    await page.unroute(hosts);
    await page.evaluate((entries) => {
      localStorage.clear();
      for (const [key, value] of entries) localStorage.setItem(key, value);
    }, previous);
    if (previousViewport) await page.setViewportSize(previousViewport);
    await page.goto(previousUrl);
  }
}
