// SPDX-License-Identifier: GPL-3.0-or-later
// Decensor card in the Tools tab of a Windows Unity game, against the browser mocks.
// Run with the Vite dev server: playwright-cli run-code --filename tests/unity_decensor_ui_check.js
async (page) => {
  const check = (value, message) => { if (!value) throw new Error(message); };
  const origin = new URL(page.url()).origin;
  const keys = ["wlib-mock-games", "wlib-mock-platform", "wlib-mock-decensor", "wlib-theme", "wlib-ui-motion"];
  const saved = await page.evaluate((keys) => keys.map((key) => [key, localStorage.getItem(key)]), keys);
  const game = { id: 501, title: "Decensor fixture", exe_path: "/games/decensor/Game.exe", engine: "Unity" };
  const native = [];
  const onDialog = (dialog) => { native.push(dialog.message()); void dialog.dismiss(); };
  page.on("dialog", onDialog);

  const open = async (kind, theme = "dark") => {
    await page.goto(`${origin}/#/`);
    await page.evaluate(({ kind, theme, game }) => {
      delete window.pywebview;
      localStorage.setItem("wlib-mock-platform", "windows");
      localStorage.setItem("wlib-mock-games", JSON.stringify([game]));
      localStorage.setItem("wlib-mock-decensor", kind);
      localStorage.setItem("wlib-theme", theme);
      localStorage.setItem("wlib-ui-motion", "off");
    }, { kind, theme, game });
    await page.reload();
    await page.locator(`[data-game-id="${game.id}"]`).first().click();
    const detail = page.getByRole("dialog").filter({ has: page.getByRole("tablist", { name: "Game details" }) });
    await detail.getByRole("tab", { name: "Saves & tools", exact: true }).click();
    const card = detail.locator("[data-decensor-card]");
    await card.waitFor();
    return { detail, card };
  };
  const pack = (card, id) => card.locator(`[data-decensor-pack="${id}"]`);
  const scanned = async (card) => {
    await card.getByRole("button", { name: "Scan again", exact: true }).waitFor({ timeout: 10000 });
  };
  const text = async (locator) => (await locator.allInnerTexts()).join(" | ");

  try {
    // Mono game with names, dark and light theme: auto scan, badge, reasons, install, next, remove.
    for (const theme of ["dark", "light"]) {
      const { card } = await open("mono", theme);
      check(await card.getByText("Decensor (best effort)", { exact: true }).isVisible(), `${theme}: card title`);
      check((await card.innerText()).includes("A mosaic drawn into the images cannot be removed"), `${theme}: best-effort note`);
      await card.locator("[data-decensor-progress]").waitFor({ timeout: 5000 });
      await scanned(card);
      check((await card.locator("[data-decensor-scan]").innerText()).includes("2 in asset files"), `${theme}: scan result`);
      const uud = pack(card, "uud");
      const sw = pack(card, "sw");
      check(await uud.locator("[data-decensor-badge]").isVisible(), `${theme}: UUD is most likely`);
      check(await sw.locator("[data-decensor-badge]").count() === 0, `${theme}: one badge only`);
      const reasons = await text(uud.getByRole("list", { name: "Why this pack" }).locator("li"));
      check(reasons.includes("Its log shows what it changed") && reasons.includes("MosaicField"), `${theme}: UUD reasons: ${reasons}`);
      check(await sw.getByRole("button", { name: "Install", exact: true }).isEnabled(), `${theme}: SW install enabled`);
      check((await text(uud)).includes("v1.7") && (await text(sw)).includes("v0.7.4.2"), `${theme}: versions`);
      const link = uud.getByRole("button", { name: "UniversalUnityDemosaics on GitHub. Opens in your browser.", exact: true });
      check((await link.innerText()) === "ManlyMarco/UniversalUnityDemosaics", `${theme}: repo link`);
      const badge = uud.locator("[data-decensor-badge]");
      const colors = await badge.evaluate((el) => { const style = getComputedStyle(el); return [style.color, style.backgroundColor]; });
      check(colors[0] !== colors[1], `${theme}: badge text is readable`);
      const isLight = await page.evaluate(() => document.documentElement.classList.contains("light"));
      check(isLight === (theme === "light"), `${theme}: theme applied`);
      if (theme === "light") break;

      // Keyboard: Tab from "Scan again" reaches the UUD Install button; Enter installs.
      await card.getByRole("button", { name: "Scan again", exact: true }).focus();
      let reached = false;
      for (let step = 0; step < 12 && !reached; step++) {
        await page.keyboard.press("Tab");
        reached = await uud.getByRole("button", { name: "Install", exact: true }).evaluate((el) => document.activeElement === el);
      }
      check(reached, "keyboard: Tab does not reach the Install button");
      await page.keyboard.press("Enter");
      const installed = card.locator("[data-decensor-installed]");
      await installed.waitFor({ timeout: 10000 });
      check((await installed.innerText()).includes("Option 1 of 6: DumbRenderer"), "installed: option label");
      check((await text(card.locator("[data-decensor-log]"))).includes("Start the game"), "installed: not played");
      check(await sw.getByRole("button", { name: "Switch to this pack", exact: true }).isEnabled(), "installed: other pack can be picked");
      await installed.getByRole("button", { name: "Didn't work", exact: true }).click();
      await installed.getByText(/Option 2 of 6: CombinedMesh \+ DumbRenderer/).waitFor();
      await installed.getByRole("button", { name: "Remove decensor", exact: true }).click();
      const confirm = page.getByRole("dialog", { name: "Remove decensor", exact: true });
      await confirm.waitFor();
      await confirm.getByRole("button", { name: "Remove", exact: true }).click();
      await installed.waitFor({ state: "detached" });
      check((await card.innerText()).includes("The decensor pack is removed."), "removed: notice");
    }

    // IL2CPP: SW is most likely with "IL2CPP" and the found shader; UUD stays installable.
    {
      const { card } = await open("il2cpp");
      await scanned(card);
      const reasons = await text(pack(card, "sw").getByRole("list", { name: "Why this pack" }).locator("li"));
      check(reasons.includes("IL2CPP") && reasons.includes("FX/Censor"), `il2cpp reasons: ${reasons}`);
      check(await pack(card, "uud").getByRole("button", { name: "Install", exact: true }).isEnabled(), "il2cpp: UUD install enabled");
      // Cancel a new scan: no reasons stay from it.
      await card.getByRole("button", { name: "Scan again", exact: true }).click();
      await card.getByRole("button", { name: "Cancel", exact: true }).click();
      await card.getByText("The scan was cancelled.", { exact: true }).waitFor({ timeout: 10000 });
      check(await card.getByRole("list", { name: "Why this pack" }).count() === 0, "cancelled scan left reasons");
      check(await card.getByRole("button", { name: "Scan", exact: true }).isEnabled(), "cancelled scan: Scan offered");
    }

    // Nothing found: low-chance warning, both installs enabled.
    {
      const { card } = await open("nothing");
      await scanned(card);
      check((await text(card.locator("[data-decensor-note]"))).includes("drawn into the images"), "nothing: low-chance warning");
      check(await pack(card, "sw").getByRole("button", { name: "Install", exact: true }).isEnabled(), "nothing: SW install");
      check(await pack(card, "uud").getByRole("button", { name: "Install", exact: true }).isEnabled(), "nothing: UUD install");
    }

    // Encrypted bundles: partial note, no low-chance warning.
    {
      const { card } = await open("encrypted");
      await scanned(card);
      const notes = await text(card.locator("[data-decensor-note]"));
      check(notes.includes("120 bundles could not be read") && notes.includes("only on readable files and code"), `encrypted: ${notes}`);
      check(!notes.includes("drawn into the images"), "encrypted: low-chance warning shown");
    }

    // BepInEx 6 Mono: UUD unavailable with the reason and no Install button.
    {
      const { card } = await open("be6mono");
      await scanned(card);
      const uud = pack(card, "uud");
      check((await uud.locator("[data-decensor-unavailable]").innerText()) === "Needs BepInEx 5 for Mono games", "be6mono: reason");
      check(await uud.getByRole("button", { name: "Install", exact: true }).count() === 0, "be6mono: UUD has an Install button");
      check(await pack(card, "sw").locator("[data-decensor-badge]").isVisible(), "be6mono: SW most likely");
    }

    // GitHub unreachable: packs say so, the scan result still shows.
    {
      const { card } = await open("offline");
      await scanned(card);
      check((await text(card.locator("[data-decensor-unavailable]"))).includes("could not be loaded"), "offline: reason");
      check(await card.getByRole("button", { name: "Install", exact: true }).count() === 0, "offline: Install shown");
      check((await card.locator("[data-decensor-scan]").innerText()).includes("mosaic names"), "offline: scan result hidden");
    }

    // Installed with a read log.
    {
      const { card } = await open("installed");
      const installed = card.locator("[data-decensor-installed]");
      await installed.waitFor();
      check((await installed.innerText()).includes("Option 2 of 6"), "installed: option");
      check((await text(card.locator("[data-decensor-log]"))).includes("The plugin loaded and changed 3 objects."), "installed: log summary");
      check(await card.locator("[data-decensor-progress]").count() === 0, "installed: no auto scan when a scan is known");
    }

    // Every option tried.
    {
      const { card } = await open("exhausted");
      const installed = card.locator("[data-decensor-installed]");
      await installed.waitFor();
      check(await card.locator("[data-decensor-last]").isVisible(), "exhausted: last-option note");
      await installed.getByRole("button", { name: "Didn't work", exact: true }).click();
      await card.locator("[data-decensor-exhausted]").waitFor();
      check(await installed.getByRole("button", { name: "Didn't work", exact: true }).count() === 0, "exhausted: Didn't work shown");
      check(await card.locator("[data-decensor-error]").count() === 0, "exhausted: shown as an error");
      check(await installed.getByRole("button", { name: "Remove decensor", exact: true }).isEnabled(), "exhausted: Remove offered");
      check((await text(card.locator("[data-decensor-log]"))).includes("did not load"), "exhausted: log error state");
    }
    check(native.length === 0, `native dialogs: ${native.join(", ")}`);
    return "Unity decensor card checks passed";
  } finally {
    page.off("dialog", onDialog);
    await page.evaluate((saved) => {
      for (const [key, value] of saved) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, saved);
  }
}
