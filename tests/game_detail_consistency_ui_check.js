// SPDX-License-Identifier: GPL-3.0-or-later
// Game Detail keeps one look and one behavior: every button and field has its edge in
// every tab, the engine picker is a real select, versions are monospace, prose lines are
// short, a downloaded update is installed, and focus stays in the list after a removal.
// With the Vite app open in an isolated playwright-cli browser session:
// playwright-cli run-code --filename tests/game_detail_consistency_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const previousViewport = page.viewportSize();
  const previous = await page.evaluate(() => Object.entries(localStorage));
  const errors = [];
  const onError = (error) => errors.push(String(error));
  page.on("pageerror", onError);
  const dialog = page.getByRole("dialog").filter({ has: page.locator("#game-detail-title") });
  const footer = dialog.locator(".detail-footer");
  const load = async (settings = {}) => {
    await page.evaluate((settings) => {
      delete window.pywebview;
      localStorage.clear();
      const prose = "The harbor town is quiet until the lights go out, and the keeper walks home alone. ".repeat(12);
      const game = (id, title, fields) => ({
        id, title, exe_path: `/games/${id}/game.exe`, f95_url: `https://f95zone.to/threads/${id}/`, engine: "Ren'Py",
        version: "0.6", latest_version: "0.6", rating: "4.6", rating_count: 312, rating_site: "f95", ...fields,
      });
      const update = (version) => ({ latest_version: version, f95_latest_version: version, latest_site: "f95" });
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        game(1, "Full", {
          is_favorite: 1, overview: prose, progress: prose, tags: "Drama, Harem",
          note_links: [{ url: "https://example.com/a", label: "Guide A" }, { url: "https://example.com/b", label: "Guide B" }],
          personal_bookmarks: [{ url: "https://example.com/1", label: "Mark 1" }, { url: "https://example.com/2", label: "Mark 2" }],
        }),
        game(2, "Unity game", { engine: "Unity" }), game(3, "Third", {}), game(4, "Fourth", {}), game(5, "Fifth", {}), game(6, "Sixth", {}),
        // The demo queue has a finished download of 0.7 for the seventh game.
        game(7, "Ready", update("0.7")),
        game(8, "Eighth", {}), game(9, "Ninth", {}),
      ]));
      const target = (id, label, fields) => ({ id, game_id: 1, label, exe_path: `/games/1-${id}/game.exe`, sort_order: id, ...fields });
      localStorage.setItem("wlib-mock-launch-targets", JSON.stringify([
        target(1, "v0.5", { version: "0.5", version_kind: "kept", install_root: "/games/1-1" }), target(2, "Config tool", {}), target(3, "Bonus", {}),
      ]));
      localStorage.setItem("wlib-mock-platform", "linux");
      localStorage.setItem("wlib-ui-motion", "off");
      for (const [key, value] of Object.entries(settings)) localStorage.setItem(key, value);
      const latest = settings["test-latest"];
      if (latest) localStorage.setItem("wlib-mock-games", localStorage.getItem("wlib-mock-games").replaceAll('"0.7"', `"${latest}"`));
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
  const tab = (id) => dialog.locator(`#game-detail-tab-${id}`).click();
  const focused = () => page.evaluate(() => {
    const el = document.activeElement;
    return el === document.body ? "(page)" : (el.getAttribute("aria-label") || el.innerText || el.id).trim();
  });
  const mono = (locator) => locator.evaluate((el) => getComputedStyle(el).fontFamily.toLowerCase().includes("mono"));
  // Buttons and fields that show no edge and no fill, and prose lines that are too long.
  const audit = () => dialog.evaluate(async (root) => {
    const seen = (el) => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== "hidden";
    for (let round = 0; round < 4; round += 1) {
      for (const el of root.querySelectorAll('.detail-panels [aria-expanded="false"]:not([aria-haspopup])')) if (seen(el)) el.click();
      for (const el of root.querySelectorAll(".detail-panels details:not([open])")) el.open = true;
      await new Promise((done) => setTimeout(done, 200));
    }
    const clear = (value) => value === "transparent" || /, 0\)$|\/ 0\)$/.test(value);
    // Tabs, links, tag names and text rows are meant to be plain; so is a button with only an icon.
    const plain = ".detail-tab, .tag-name-button, .compact-identity, .source-link-btn, .settings-help-link, .ui-card-btn--link, .text-left, [type=checkbox], [type=radio], .sr-only";
    const bare = [...root.querySelectorAll("button, select, input, textarea")].filter((el) => {
      const style = getComputedStyle(el);
      if (!seen(el) || el.matches(plain) || (el.tagName === "BUTTON" && !el.innerText.trim())) return false;
      const edge = ["Top", "Bottom"].some((side) => parseFloat(style[`border${side}Width`]) > 0 && !clear(style[`border${side}Color`]));
      return !edge && clear(style.backgroundColor) && style.boxShadow === "none" && style.textDecorationLine === "none";
    }).map((el) => `${el.tagName} ${el.innerText || el.id || el.className}`.slice(0, 60));
    const long = [...root.querySelectorAll(".detail-panels p, .detail-prose")].filter(seen).flatMap((el) => {
      if (el.matches(".source-observations, .truncate") || el.querySelector("button, input")) return [];
      const range = document.createRange(); range.selectNodeContents(el);
      const lines = new Set([...range.getClientRects()].map((box) => Math.round(box.top))).size;
      const text = el.innerText.trim();
      return lines > 1 && text.length / lines > 80 ? [`${Math.round(text.length / lines)}: ${text.slice(0, 40)}`] : [];
    });
    return { bare, long };
  });
  try {
    await page.setViewportSize({ width: 1280, height: 800 });
    await load();
    await open("Full");
    for (const id of await dialog.getByRole("tab").evaluateAll((tabs) => tabs.map((el) => el.id.replace("game-detail-tab-", "")))) {
      await tab(id);
      await page.waitForTimeout(300);
      const { bare, long } = await audit();
      check(!bare.length, `${id}: controls with no edge and no fill: ${bare.join(" | ")}`);
      check(!long.length, `${id}: prose lines over 80 characters: ${long.join(" | ")}`);
    }

    // The heart has the accent, not the gold of the ratings.
    const colors = await dialog.evaluate((root) => {
      const probe = root.appendChild(Object.assign(document.createElement("i"), { style: "color: var(--rating-accent)" }));
      const gold = getComputedStyle(probe).color; probe.remove();
      return { gold, heart: getComputedStyle(root.querySelector(".favorite-toggle--on")).color };
    });
    check(colors.heart !== colors.gold, "The favorite heart must not have the rating gold");

    // The engine picker is a native select: it says its value, and the keyboard changes and saves it.
    await tab("Info");
    const engine = dialog.getByRole("combobox", { name: "Engine", exact: true });
    check(await engine.evaluate((el) => el.tagName) === "SELECT" && await engine.inputValue() === "Ren'Py", "The engine picker must show the engine");
    await engine.focus();
    await page.keyboard.type("Uni");
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-games"))[0].engine === "Unity");
    check(await engine.inputValue() === "Unity", "Type-ahead must choose the engine");
    await engine.selectOption("Ren'Py");

    // Focus after a removal: the next row, then the row before, then the field that adds one.
    await dialog.getByRole("button", { name: "Remove bookmark Mark 1", exact: true }).click();
    await page.waitForTimeout(100);
    check(await focused() === "Remove bookmark Mark 2", `After the first bookmark: ${await focused()}`);
    await page.keyboard.press("Enter");
    await page.waitForTimeout(100);
    check(await page.evaluate(() => document.activeElement.id) === "detail-bookmark-url", `After the last bookmark: ${await focused()}`);
    await tab("Notes");
    await dialog.getByRole("button", { name: "Remove guide Guide B", exact: true }).click();
    await page.waitForTimeout(100);
    check(await focused() === "Remove guide Guide A", `After the last guide in the list: ${await focused()}`);
    await tab("Launch");
    const row = (name) => dialog.locator(".launch-target-row").filter({ hasText: name });
    check(await mono(row("v0.5").locator(".launch-target-name .font-mono")), "A version name must be monospace");
    check(await row("Config tool").locator(".launch-target-name .font-mono").count() === 0, "A plain name must not be monospace");
    await row("Config tool").getByRole("button", { name: "Remove from list", exact: true }).click();
    await page.getByRole("dialog", { name: /^Remove "Config tool"/ }).getByRole("button", { name: "Remove from list", exact: true }).click();
    await row("Config tool").waitFor({ state: "detached" });
    await page.waitForTimeout(200);
    check(await page.evaluate(() => document.activeElement.closest(".launch-target-row")?.innerText.includes("Bonus")), `After a launch target: ${await focused()}`);

    // No sandbox tool: no button that opens a folder nobody has.
    await tab("Compatibility");
    check(await dialog.getByRole("button", { name: "Open sandbox folder" }).count() === 0, "Open sandbox folder needs the sandbox tool");
    await close();

    // A Unity game without BepInEx has nothing to uninstall or restore.
    await load({ "wlib-mock-platform": "windows" });
    await open("Unity game");
    await tab("Tools");
    await dialog.getByRole("button", { name: /^Install/ }).first().waitFor();
    check(await dialog.locator("[data-unity-manage]").count() === 0 && await dialog.getByText("Also remove plugins and config").count() === 0, "BepInEx: nothing to manage yet");
    await close();

    // The update is downloaded: every way to start it installs that download.
    await load({ "wlib-mock-download-demo": "1" });
    await open("Ready");
    const install = page.getByRole("dialog", { name: /^Install update for Ready/ });
    const main = footer.getByRole("button", { name: "Install update", exact: true });
    const isOpen = async (how) => {
      await install.waitFor({ timeout: 5000 }).catch(() => { throw new Error(`${how} did not open the install dialog`); });
      check((await install.getByLabel("Archive or game file").inputValue()).endsWith("Demo-0.7.zip"), `${how} must use the downloaded file`);
      await install.getByRole("button", { name: "Close", exact: true }).first().click();
      await install.waitFor({ state: "detached" });
    };
    await main.waitFor();
    check(await main.locator(".tabler-icon-package").count() === 1, "Install update needs the package icon");
    check(await footer.getByTestId("game-download-status").count() === 0, "The button already says that the download is ready");
    await main.click();
    await isOpen("The button");
    await page.keyboard.press("Alt+u");
    await isOpen("Alt+U");
    await dialog.getByRole("button", { name: "More actions", exact: true }).click();
    await page.getByRole("menuitem", { name: "Install update 0.7", exact: true }).click();
    await isOpen("The More menu");
    await footer.getByRole("button", { name: "More update actions", exact: true }).click();
    const names = (await page.getByRole("menu", { name: "More update actions" }).getByRole("menuitem").allInnerTexts()).map((text) => text.trim());
    check(names.join("|") === "Changelog|Download again|Install update from archive…|Skip version 0.7", `Update menu: ${names.join("|")}`);
    await page.keyboard.press("Escape");
    await close();
    // An older download is not the update.
    await load({ "wlib-mock-download-demo": "1", "test-latest": "0.8" });
    await open("Ready");
    await footer.getByRole("button", { name: "Download update", exact: true }).waitFor();
    check(await footer.getByTestId("game-download-status").innerText() === "Ready to install", "An older ready download keeps its status");
    await close();
    check(!errors.length, `Page errors: ${errors.join("; ")}`);
    return "PASS: control styles, prose, engine picker, removal focus, versions, sandbox, BepInEx, ready update";
  } finally {
    page.off("pageerror", onError);
    if (previousViewport) await page.setViewportSize(previousViewport);
    await page.evaluate((entries) => { localStorage.clear(); for (const [key, value] of entries) localStorage.setItem(key, value); }, previous);
    await page.goto(previousUrl);
  }
}
