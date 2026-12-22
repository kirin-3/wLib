// SPDX-License-Identifier: GPL-3.0-or-later
// The main button of the Game Detail footer in every state, with controller X,
// and the actions of kept versions: "Remove from list" deletes nothing.
// With the Vite app open in an isolated playwright-cli browser session:
// playwright-cli run-code --filename tests/game_detail_footer_ui_check.js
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
  const button = (name) => footer.getByRole("button", { name, exact: true });
  const more = button("More ways to install");
  const load = async (settings = {}) => {
    await page.evaluate((settings) => {
      delete window.pywebview;
      localStorage.clear();
      const game = (id, title, fields) => ({
        id, title, exe_path: `/games/${id}/game.exe`, f95_url: `https://f95zone.to/threads/${id}/`,
        version: "0.8.2", latest_version: "0.8.2", release_date: "2024-02-29", last_played: "2026-12-20T18:05:09",
        language: "English", rating: "4.6", rating_count: 312, rating_site: "f95", ...fields,
      });
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        game(1, "Downloadable", { exe_path: "" }),
        game(2, "Title only", { exe_path: "", f95_url: "", version: "", latest_version: "" }),
        game(3, "Missing file", { exe_path: "/games/missing/game.exe" }),
        game(4, "Missing file, no site", { exe_path: "/games/missing/game.exe", f95_url: "" }),
        game(5, "Missing file, other part", { exe_path: "/games/missing/game.exe" }),
        game(6, "Missing file, kept version", { exe_path: "/games/missing/game.exe" }),
        game(7, "Installed", { latest_version: "0.9.1", f95_latest_version: "0.9.1", latest_site: "f95" }),
        game(8, "Versions", {}),
      ]));
      const target = (id, game_id, label, fields) => ({ id, game_id, label, exe_path: `/games/${game_id}-${id}/game.exe`, sort_order: id, ...fields });
      const kept = (version) => ({ version, version_kind: "kept", install_root: `/games/kept-${version}` });
      localStorage.setItem("wlib-mock-launch-targets", JSON.stringify([
        target(1, 5, "Part 2", {}),
        target(2, 6, "v0.7", kept("0.7")),
        target(3, 8, "v0.7.5", kept("0.7.5")),
        target(4, 8, "Japanese build", kept("0.7.6")),
        target(5, 8, "Config tool", {}),
      ]));
      localStorage.setItem("wlib-mock-game-saves", JSON.stringify({ 8: {
        override: "", backups: ["2026-10-01_09-15-00", "2026-12-10_21-30-05"],
        reasons: { "2026-12-10_21-30-05": { kind: "version_switch", version: "0.8.2", next_version: "v0.7.5" } },
      } }));
      localStorage.setItem("wlib-mock-platform", "linux");
      localStorage.setItem("wlib-ui-motion", "off");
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
  const menu = async () => {
    await more.click();
    const items = page.getByRole("menu", { name: "More ways to install" }).getByRole("menuitem");
    await items.first().waitFor();
    const names = (await items.allInnerTexts()).map((text) => text.trim()).join("|");
    await page.keyboard.press("Escape");
    return names;
  };
  const green = (locator) => locator.evaluate((el) => {
    const probe = document.body.appendChild(Object.assign(document.createElement("i"), { style: "background: var(--play)" }));
    const same = getComputedStyle(el).backgroundColor === getComputedStyle(probe).backgroundColor;
    probe.remove();
    return same;
  });
  const focusId = (id) => page.waitForFunction((id) => document.activeElement?.id === id, id);
  // The page's own copy of the module: Vite serves an edited one with ?t=.
  const pressX = () => page.evaluate(async () => {
    const own = (path) => import(performance.getEntriesByType("resource").map((entry) => entry.name).filter((name) => name.includes(path)).at(-1) ?? path);
    (await own("/src/utils/inputModality.ts")).setInputModality("controller");
    (await own("/src/utils/controllerActions.ts")).dispatchController({ type: "play" }, () => {});
  });
  try {
    await page.setViewportSize({ width: 1280, height: 800 });
    await load();

    // Not installed, a site to download from: one Download game, in the footer only.
    await open("Downloadable");
    await button("Download game").waitFor();
    check(await dialog.getByRole("button", { name: "Download game", exact: true }).count() === 1, "Download game must show once");
    check(await green(button("Download game")), "Download game must have the Play green");
    check(await menu() === "Install from archive…|Choose executable…", "Download game: wrong menu");
    await more.click();
    await page.getByRole("menuitem", { name: "Choose executable…", exact: true }).click();
    await focusId("detail-exe");
    await button("Download game").click();
    const picker = page.getByRole("dialog", { name: "Download game", exact: true });
    await picker.waitFor();
    await page.keyboard.press("Escape");
    await picker.waitFor({ state: "detached" });
    // Its facts: one date format, no day shift, no unexplained score.
    await dialog.getByRole("tab", { name: "Overview", exact: true }).click();
    const facts = await dialog.locator("#game-detail-panel-Overview").innerText();
    check(facts.includes("Feb 29, 2024") && facts.includes("Dec 20, 2026"), `Dates: ${facts}`);
    check(facts.includes("312 reviews") && !facts.includes("adjusted"), `Rating note: ${facts}`);
    await close();

    // Nothing to download: no download icon, no download word.
    await open("Title only");
    await button("Install from archive…").waitFor();
    check(await footer.locator(".tabler-icon-download").count() === 0, "Install from archive must not have a download icon");
    check(await menu() === "Choose executable…", "Title only: wrong menu");
    await button("Install from archive…").click();
    const install = page.getByRole("dialog", { name: "Install Title only", exact: true });
    await install.waitFor();
    await page.keyboard.press("Escape");
    await install.waitFor({ state: "detached" });
    await close();

    // The file is gone: Play cannot start it, so the button leads to the path, and says why.
    await open("Missing file");
    await button("Choose executable…").waitFor();
    check(await button("Play").count() === 0, "A missing file must not offer Play");
    check(!await green(button("Choose executable…")), "Choose executable must be neutral");
    const hint = footer.getByTestId("game-detail-main-hint");
    check(await hint.innerText() === "The game file was not found", "The footer must say why");
    check(await button("Choose executable…").getAttribute("aria-describedby") === await hint.getAttribute("id"), "The reason must describe the button");
    check(await menu() === "Download again|Install from archive…", "Missing file: wrong menu");
    await pressX();
    await focusId("detail-exe");
    // A good path brings Play back without closing the dialog.
    await dialog.locator("#detail-exe").fill("/games/3/game.exe");
    await dialog.locator("#detail-exe").blur();
    await button("Play").waitFor();
    check(await hint.count() === 0, "The reason must leave with the state");
    await close();
    await open("Missing file, no site");
    await button("Choose executable…").waitFor();
    check(await menu() === "Install from archive…", "Missing file, no site: wrong menu");
    await close();
    // Play starts the other part then, but never a kept version.
    await open("Missing file, other part");
    await page.waitForTimeout(500);
    check(await button("Play").isVisible(), "Another launch target can start: Play stays");
    await close();
    await open("Missing file, kept version");
    await button("Choose executable…").waitFor();
    await close();

    await open("Installed");
    check(await button("Download update").isVisible() && await button("Play").isVisible(), "An installed game keeps Update and Play");
    check(await more.count() === 0, "Play is a plain button");
    await close();

    // Kept versions: the version once, one red action, and a removal that deletes nothing.
    await open("Versions");
    await dialog.getByRole("tab", { name: "Launch", exact: true }).click();
    const row = (label) => dialog.locator(".launch-target-row").filter({ hasText: label });
    await row("Config tool").waitFor();
    check(await row("v0.7.5").locator(".launch-target-version-badge").count() === 0, "v0.7.5 must show once");
    check(await row("Japanese build").locator(".launch-target-version-badge").innerText() === "v0.7.6", "A version with its own name shows its version");
    const color = (locator) => locator.evaluate((el) => getComputedStyle(el).color);
    const names = (await row("v0.7.5").getByRole("button").allInnerTexts()).map((text) => text.trim()).filter(Boolean);
    check(names.join("|") === "Play|Make default|Edit|Remove from list|Uninstall this version…", `Kept version: ${names.join("|")}`);
    const remove = row("v0.7.5").getByRole("button", { name: "Remove from list", exact: true });
    const uninstall = row("v0.7.5").getByRole("button", { name: "Uninstall this version…", exact: true });
    const edit = await color(row("v0.7.5").getByRole("button", { name: "Edit", exact: true }));
    check(await color(remove) === edit && await color(uninstall) !== edit, "Only the uninstall has the danger color");
    check(await row("Config tool").getByRole("button", { name: "Uninstall this version…" }).count() === 0, "A plain target has no uninstall");
    await remove.click();
    const confirm = page.getByRole("dialog", { name: 'Remove "v0.7.5" from the list?', exact: true });
    await confirm.waitFor();
    const text = await confirm.innerText();
    check(text.includes("deletes no files") && text.includes("/games/kept-0.7.5") && text.includes("Uninstall this version…"), `Confirm: ${text}`);
    await confirm.getByRole("button", { name: "Remove from list", exact: true }).click();
    await row("v0.7.5").waitFor({ state: "detached" });

    // Saves: no "Use this" on the folder in use, and each backup says what it is.
    await dialog.getByRole("tab", { name: "Saves", exact: true }).click();
    const inUse = dialog.locator("li").filter({ hasText: "In use" }).filter({ has: page.getByRole("button", { name: /^Open folder/ }) });
    await inUse.waitFor();
    check(await inUse.getByRole("button", { name: "Use this" }).count() === 0, "The folder in use must not offer Use this");
    const reasons = dialog.getByTestId("save-backup-reason");
    await reasons.first().waitFor();
    check((await reasons.allInnerTexts()).join("|") === "Before the switch from version 0.8.2 to 0.7.5", `Backup reasons: ${await reasons.allInnerTexts()}`);
    await dialog.getByText("Dec 10, 2026, 9:30:05").waitFor();
    // An old backup has no note: only its date shows.
    await dialog.getByText("Oct 1, 2026, 9:15:00").waitFor();
    await close();

    // The states of a running download of this game.
    await load({ "wlib-mock-download-demo": "1" });
    await open("Title only");
    await footer.getByTestId("game-download-status").waitFor();
    check(await button("Install from archive…").isEnabled(), "Install from archive stays on");
    await close();
    check(!errors.length, `Page errors: ${errors.join("; ")}`);
    return "PASS: footer states, controller X, missing file, kept versions, save backups";
  } finally {
    page.off("pageerror", onError);
    if (previousViewport) await page.setViewportSize(previousViewport);
    await page.evaluate((entries) => { localStorage.clear(); for (const [key, value] of entries) localStorage.setItem(key, value); }, previous);
    await page.goto(previousUrl);
  }
}
