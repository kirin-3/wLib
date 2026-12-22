// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code --filename tests/game_changelog_ui_check.js.
// Checks ChangelogDialog, GameChangelogText, Updates rows, Game Detail menu
// and UpdateDownloadModal across themes, keyboard, controller, TV mode and
// 80% / 150% interface scales.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const previousSize = page.viewportSize();
  const previous = await page.evaluate(() => Object.entries(localStorage));
  const errors = [];
  const onError = (error) => errors.push(String(error));
  page.on("pageerror", onError);
  // Vue reports an error in a component's setup here, not as a page error.
  const onConsole = (message) => { if (message.type() === "error") errors.push(message.text()); };
  page.on("console", onConsole);

  const games = [
    {
      id: 201,
      title: "Alpha F95 Game",
      developer: "Alpha Studio",
      exe_path: "/games/alpha/game.sh",
      version: "v0.8",
      latest_version: "v0.10",
      latest_site: "f95",
      f95_latest_version: "v0.10",
      lc_latest_version: "v0.9",
      f95_url: "https://f95zone.to/threads/alpha.201/",
      lc_url: "https://lewdcorner.com/threads/201/",
      lc_mode: "on",
    },
    {
      id: 202,
      title: "Beta LC Game",
      developer: "Beta Studio",
      exe_path: "/games/beta/game.sh",
      version: "v0.5",
      latest_version: "v0.6",
      latest_site: "lc",
      f95_latest_version: "v0.5",
      lc_latest_version: "v0.6",
      f95_url: "https://f95zone.to/threads/beta.202/",
      lc_url: "https://lewdcorner.com/threads/202/",
      lc_mode: "on",
    },
    {
      id: 203,
      title: "Gamma Ryuugames",
      developer: "Gamma Studio",
      exe_path: "/games/gamma/game.sh",
      version: "1.0",
      latest_version: "1.1",
      latest_site: "ryuugames",
      f95_url: "",
      lc_url: "",
      links: [{ source: "ryuugames", id: "203", url: "https://www.ryuugames.com/post-203/" }],
    },
  ];

  const loadRoute = async (hash, extra = {}) => {
    await page.evaluate(({ games, extra }) => {
      delete window.pywebview;
      localStorage.clear();
      localStorage.setItem("wlib-theme", "dark");
      localStorage.setItem("wlib-mock-platform", "linux");
      localStorage.setItem("wlib-ui-motion", "off");
      localStorage.setItem("wlib-mock-games", JSON.stringify(games));
      localStorage.setItem("wlib-mock-last-update-check", "2026-12-20T10:00:00");
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ lc_enabled: true, lc_plus: true }));
      for (const [k, v] of Object.entries(extra)) {
        if (v === null) localStorage.removeItem(k);
        else localStorage.setItem(k, v);
      }
    }, { games, extra });
    await page.goto(new URL(`/${hash}`, previousUrl).toString());
    await page.reload();
  };

  const dispatchController = (action) => page.evaluate(async (act) => {
    const own = (path) => import(
      performance.getEntriesByType("resource")
        .map((entry) => entry.name)
        .filter((name) => name.includes(path))
        .at(-1) ?? path,
    );
    (await own("/src/utils/inputModality.ts")).setInputModality("controller");
    (await own("/src/utils/controllerActions.ts")).dispatchController(act, () => {});
  }, action);

  const clDialog = page.getByTestId("changelog-dialog");

  try {
    await page.setViewportSize({ width: 1280, height: 800 });

    // --- 3.3 Updates rows: F95, LC, Ryuugames absence, selection preserved ---
    await loadRoute("#/updates");
    await page.locator('[data-update-row="201"]').waitFor();

    const row201Btn = page.locator('[data-update-row="201"]').getByTestId("update-changelog-btn");
    const row202Btn = page.locator('[data-update-row="202"]').getByTestId("update-changelog-btn");
    const row203Btn = page.locator('[data-update-row="203"]').getByTestId("update-changelog-btn");
    check(await row201Btn.isVisible(), "F95 update row must show Changelog button");
    check(await row201Btn.getAttribute("aria-label") === "Changelog for Alpha F95 Game", "Changelog button must name game for screen readers");
    check(await row202Btn.isVisible(), "LC update row must show Changelog button");
    check(await row203Btn.count() === 0, "Ryuugames update row must not show Changelog button");

    // Check row selection is kept after opening and closing Changelog.
    const row201Check = page.locator('[data-update-row="201"] input[type="checkbox"]');
    await row201Check.check();
    check(await row201Check.isChecked(), "Row 201 should be checked");

    await row201Btn.click();
    await clDialog.waitFor();
    await clDialog.getByTestId("changelog-shown").waitFor();
    check((await clDialog.getByTestId("changelog-game-title").innerText()).trim() === "Alpha F95 Game", "Dialog shows game title");
    check((await clDialog.getByTestId("changelog-source").innerText()).trim() === "F95Zone", "Dialog shows F95Zone source");
    // Older entries are lazy-rendered (absent until opened).
    const olderDetails = clDialog.getByTestId("changelog-older");
    check(await olderDetails.getAttribute("open") === null, "Older entries start closed");
    check(await olderDetails.locator(".changelog-entry").count() === 0, "Older entries must not render before open");
    await olderDetails.locator("summary").click();
    await olderDetails.locator(".changelog-entry").first().waitFor();
    check(await olderDetails.locator(".changelog-entry").count() === 2, "Opening older entries reveals them");

    // Keyboard Escape closes and returns focus to the Changelog button; selection stays.
    await page.keyboard.press("Escape");
    await clDialog.waitFor({ state: "detached" });
    check(await row201Check.isChecked(), "Opening Changelog must preserve row selection");
    check(
      await row201Btn.evaluate((el) => document.activeElement === el),
      "Closing Changelog via Escape must return focus to the row Changelog button",
    );

    // LC row opens with LewdCorner source, and controller B closes with focus return.
    await row202Btn.click();
    await clDialog.waitFor();
    await clDialog.getByTestId("changelog-shown").waitFor();
    check((await clDialog.getByTestId("changelog-source").innerText()).trim() === "LewdCorner", "LC row names LewdCorner");
    await dispatchController({ type: "back" });
    await clDialog.waitFor({ state: "detached" });
    check(
      await row202Btn.evaluate((el) => document.activeElement === el),
      "Controller B must return focus to the row Changelog button",
    );

    // --- 3.2 All ChangelogDialog states via wlib-mock-changelog ---
    const checkState = async (mode, assertFn) => {
      await page.evaluate((m) => localStorage.setItem("wlib-mock-changelog", m), mode);
      await row201Btn.click();
      await clDialog.waitFor();
      await assertFn();
      await page.keyboard.press("Escape");
      await clDialog.waitFor({ state: "detached" });
    };

    await checkState("delay:350", async () => {
      await clDialog.getByTestId("changelog-loading").waitFor();
      check((await clDialog.getByTestId("changelog-live").innerText()).includes("Loading"), "Live region announces loading");
      await clDialog.getByTestId("changelog-shown").waitFor();
    });

    await checkState("latest_missing", async () => {
      const notes = await clDialog.getByTestId("changelog-notes").innerText();
      check(notes.includes("no entry for v0.10"), `latest_missing note: ${notes}`);
      check(await clDialog.getByTestId("changelog-shown").count() === 0, "latest_missing shows no newer entries");
      check(await clDialog.getByTestId("changelog-older").count() === 1, "latest_missing keeps existing entries behind older");
    });

    await checkState("installed_missing", async () => {
      const notes = await clDialog.getByTestId("changelog-notes").innerText();
      check(notes.includes("does not name version v0.8"), `installed_missing note: ${notes}`);
    });

    await checkState("nothing_newer", async () => {
      await clDialog.getByTestId("changelog-nothing-newer").waitFor();
      check(await clDialog.getByTestId("changelog-older").count() === 1, "nothing_newer keeps the entries behind older");
    });

    await checkState("both_missing", async () => {
      const notes = await clDialog.getByTestId("changelog-notes").innerText();
      check(notes.includes("no entry for v0.10") && notes.includes("does not name version v0.8"), `both_missing notes: ${notes}`);
    });

    await checkState("unsplit", async () => {
      const notes = await clDialog.getByTestId("changelog-notes").innerText();
      check(notes.includes("Could not tell which changes belong to the update"), `unsplit note: ${notes}`);
      const shown = await clDialog.getByTestId("changelog-shown").innerText();
      check(shown.includes("FIXES (F95Zone):"), `unsplit text: ${shown}`);
    });

    await checkState("truncated", async () => {
      await clDialog.getByTestId("changelog-truncated").waitFor();
      const trunc = await clDialog.getByTestId("changelog-truncated").innerText();
      check(trunc.includes("200,000"), `truncated note: ${trunc}`);
    });

    await checkState("none", async () => {
      await clDialog.getByTestId("changelog-empty").waitFor();
      const empty = await clDialog.getByTestId("changelog-empty").innerText();
      check(empty.includes("no changelog"), `empty text: ${empty}`);
      check(await clDialog.getByTestId("changelog-empty-open-page").isVisible(), "Empty state offers Open F95 thread");
    });

    await checkState("signed_out", async () => {
      await clDialog.getByTestId("changelog-error").waitFor();
      const err = await clDialog.getByTestId("changelog-error").innerText();
      check(err.includes("Sign in to F95Zone"), `signed_out text: ${err}`);
      check(!err.includes("no changelog"), "signed_out must not say no changelog");
    });

    await checkState("no_extension", async () => {
      await clDialog.getByTestId("changelog-error").waitFor();
      const err = await clDialog.getByTestId("changelog-error").innerText();
      check(err.includes("wLib extension"), `no_extension text: ${err}`);
      check(await clDialog.getByRole("button", { name: "Open F95 thread", exact: true }).count() === 1, "Error state offers Open F95 thread once");
    });

    await checkState("fail_once", async () => {
      await clDialog.getByTestId("changelog-error").waitFor();
      await clDialog.getByTestId("changelog-retry").focus();
      await page.keyboard.press("Enter");
      check(await clDialog.evaluate((el) => el.contains(document.activeElement)), "Try again must keep the focus in the dialog");
      await clDialog.getByTestId("changelog-shown").waitFor();
    });

    // Late answer after dialog closed / switched to another game.
    await page.evaluate(() => localStorage.setItem("wlib-mock-changelog", "delay:350"));
    await row201Btn.click();
    await clDialog.getByTestId("changelog-loading").waitFor();
    await page.keyboard.press("Escape");
    await clDialog.waitFor({ state: "detached" });
    await page.evaluate(() => localStorage.setItem("wlib-mock-changelog", "entries"));
    await row202Btn.click();
    await clDialog.getByTestId("changelog-shown").waitFor();
    await page.waitForTimeout(450);
    check((await clDialog.getByTestId("changelog-shown").innerText()).includes("Beta LC Game"), "Late answer from game 201 must not overwrite game 202");
    await page.keyboard.press("Escape");
    await clDialog.waitFor({ state: "detached" });

    // --- 3.3 Works during update check / bulk download & fits at 480px ---
    await page.evaluate(() => {
      localStorage.setItem("wlib-mock-update-check-delay", "1200");
      localStorage.setItem("wlib-mock-changelog", "entries");
    });
    const checkAllBtn = page.getByRole("button", { name: "Check all games", exact: true });
    if (await checkAllBtn.isVisible() && await checkAllBtn.isEnabled()) {
      await checkAllBtn.click();
      check(await row201Btn.isEnabled(), "Changelog button stays enabled during update check");
      await row201Btn.click();
      await clDialog.getByTestId("changelog-shown").waitFor();
      await page.keyboard.press("Escape");
      await clDialog.waitFor({ state: "detached" });
    }

    // 480px narrow window check in both light and dark themes.
    for (const theme of ["light", "dark"]) {
      await page.setViewportSize({ width: 480, height: 800 });
      await loadRoute("#/updates", { "wlib-theme": theme });
      await page.locator('[data-update-row="201"]').waitFor();
      const narrow = await page.evaluate(() => {
        const main = document.querySelector("main");
        const row = document.querySelector('[data-update-row="201"]');
        const btn = row?.querySelector('[data-testid="update-changelog-btn"]');
        const rowRect = row.getBoundingClientRect();
        const btnRect = btn.getBoundingClientRect();
        return {
          sideways: main.scrollWidth - main.clientWidth,
          inside: btnRect.left >= rowRect.left - 1 && btnRect.right <= rowRect.right + 1 && btnRect.width > 0,
        };
      });
      check(narrow.sideways <= 0, `${theme} 480px: no sideways scroll (${narrow.sideways})`);
      check(narrow.inside, `${theme} 480px: Changelog button must fit fully inside row`);
    }

    // --- 3.4 Game Detail update menu: Changelog first, preserves unsaved edits, returns focus ---
    await page.setViewportSize({ width: 1280, height: 800 });
    await loadRoute("#/");
    await page.getByRole("row", { name: "Alpha F95 Game", exact: true }).press("Enter");
    const detail = page.getByRole("dialog").filter({ has: page.locator("#game-detail-title") });
    await detail.getByRole("heading", { name: "Alpha F95 Game", exact: true }).waitFor();

    // Switch to Info tab and type an unsaved edit into Overview before opening Changelog.
    await detail.getByRole("tab", { name: "Info", exact: true }).click();
    const notesField = detail.locator("#detail-overview");
    await notesField.waitFor();
    await notesField.fill("Unsaved draft note 123");

    const moreUpdateBtn = detail.getByRole("button", { name: "More update actions", exact: true });
    await moreUpdateBtn.click();
    const menuItems = page.getByRole("menu", { name: "More update actions" }).getByRole("menuitem");
    await menuItems.first().waitFor();
    const labels = (await menuItems.allInnerTexts()).map((s) => s.trim());
    check(labels[0] === "Changelog", `Changelog must be first in More update actions, got: ${labels.join("|")}`);
    await menuItems.first().click();

    await clDialog.waitFor();
    await clDialog.getByTestId("changelog-shown").waitFor();
    await page.keyboard.press("Escape");
    await clDialog.waitFor({ state: "detached" });

    check(await detail.isVisible(), "Game Detail must stay open after closing Changelog");
    check((await notesField.inputValue()) === "Unsaved draft note 123", "Unsaved edits in Game Detail must stay");
    check(
      await moreUpdateBtn.evaluate((el) => document.activeElement === el),
      "Focus must return to More update actions after closing Changelog",
    );

    // Close Game Detail and verify Ryuugames game omits Changelog from More update actions.
    await detail.getByRole("button", { name: "Close", exact: true }).click();
    await detail.waitFor({ state: "hidden" });
    await page.getByRole("row", { name: "Gamma Ryuugames", exact: true }).press("Enter");
    await detail.getByRole("heading", { name: "Gamma Ryuugames", exact: true }).waitFor();
    await detail.getByRole("button", { name: "More update actions", exact: true }).click();
    const ryuuMenu = page.getByRole("menu", { name: "More update actions" }).getByRole("menuitem");
    await ryuuMenu.first().waitFor();
    const ryuuLabels = (await ryuuMenu.allInnerTexts()).map((s) => s.trim());
    check(!ryuuLabels.includes("Changelog"), `Ryuugames menu must omit Changelog, got: ${ryuuLabels.join("|")}`);
    await page.keyboard.press("Escape");
    await detail.getByRole("button", { name: "Close", exact: true }).click();
    await detail.waitFor({ state: "hidden" });

    // --- 3.5 Build picker: closed Changelog section, site switch, preselection untouched, absent for mods/DLsite/Ryuugames ---
    await loadRoute("#/updates", { "wlib-mock-changelog": "entries" });
    await page.locator('[data-update-row="201"]').getByRole("button", { name: "Download update", exact: true }).click();
    const picker = page.getByRole("dialog", { name: "Download update" });
    await picker.getByText("Windows/Linux").waitFor();
    const pickerCl = picker.getByTestId("picker-changelog");
    await pickerCl.waitFor();
    check(await pickerCl.getAttribute("open") === null, "Picker Changelog section starts closed");
    // Preselected download button is enabled before and after opening Changelog.
    const dlBtn = picker.getByRole("button", { name: "Download", exact: true });
    check(await dlBtn.isEnabled(), "Build picker preselection is active");
    await pickerCl.locator("summary").click();
    await pickerCl.getByTestId("changelog-shown").waitFor();
    check((await pickerCl.innerText()).includes("F95Zone"), "Picker Changelog shows F95Zone text");
    check(await dlBtn.isEnabled(), "Opening Changelog does not disturb preselected build");

    // Switch site to LewdCorner -> follows chosen site.
    await picker.getByRole("button", { name: /LewdCorner/ }).click();
    await pickerCl.waitFor();
    check(await pickerCl.getAttribute("open") === null, "Switching site resets Changelog section to closed");
    await pickerCl.locator("summary").click();
    await pickerCl.getByTestId("changelog-shown").waitFor();
    check((await pickerCl.innerText()).includes("LewdCorner"), "Picker Changelog follows LewdCorner site");

    // Switch to f95_only -> LC hides the section, F95 shows it.
    await page.evaluate(() => localStorage.setItem("wlib-mock-changelog", "f95_only"));
    await picker.getByRole("button", { name: /F95Zone/ }).click();
    await pickerCl.waitFor();
    await picker.getByRole("button", { name: /LewdCorner/ }).click();
    await picker.getByText("Windows/Linux").waitFor();
    check(await pickerCl.count() === 0, "Picker hides Changelog when LC thread has none");
    await page.keyboard.press("Escape");
    await picker.waitFor({ state: "detached" });

    // Mod mode ("Get mod from thread") must NOT show Changelog.
    await loadRoute("#/", { "wlib-mock-thread-mods": "extras", "wlib-mock-changelog": "entries" });
    await page.getByRole("row", { name: "Alpha F95 Game", exact: true }).press("Enter");
    await detail.getByRole("heading", { name: "Alpha F95 Game", exact: true }).waitFor();
    await detail.getByRole("tab", { name: "Mods", exact: true }).click();
    await detail.getByRole("button", { name: "Get mod from thread", exact: true }).click();
    const modPicker = page.getByRole("dialog", { name: "Get mod from thread" });
    await modPicker.getByText("Walkthrough Mod").waitFor();
    check(await modPicker.getByTestId("picker-changelog").count() === 0, "Get mod from thread must not show Changelog");
    await page.keyboard.press("Escape");
    await modPicker.waitFor({ state: "detached" });
    await detail.getByRole("button", { name: "Close", exact: true }).click();
    await detail.waitFor({ state: "hidden" });

    // --- 3.6 Themes, TV mode, scales 80% and 150%, keyboard & controller scroll ---
    for (const cfg of [
      { label: "light-80", theme: "light", scale: "80", tv: "off", w: 1280, h: 800 },
      { label: "dark-150", theme: "dark", scale: "150", tv: "off", w: 1280, h: 800 },
      { label: "tv-mode", theme: "dark", scale: "100", tv: "on", w: 1280, h: 720 },
    ]) {
      await page.setViewportSize({ width: cfg.w, height: cfg.h });
      await loadRoute("#/updates", {
        "wlib-theme": cfg.theme,
        "wlib-interface-scale": cfg.scale,
        "wlib-tv-mode": cfg.tv,
        "wlib-mock-changelog": "entries",
      });
      await page.locator('[data-update-row="201"]').getByTestId("update-changelog-btn").click();
      await clDialog.getByTestId("changelog-shown").waitFor();
      const box = await clDialog.evaluate((el) => {
        const rect = el.getBoundingClientRect();
        const closeRect = el.querySelector('[data-testid="changelog-close"]').getBoundingClientRect();
        return {
          inView: rect.top >= -1 && rect.bottom <= innerHeight + 1 && rect.left >= -1 && rect.right <= innerWidth + 1,
          closeVisible: closeRect.bottom <= innerHeight + 1 && closeRect.width > 0,
        };
      });
      check(box.inView && box.closeVisible, `${cfg.label}: Changelog dialog must fit in viewport`);
      await page.keyboard.press("Escape");
      await clDialog.waitFor({ state: "detached" });
    }

    // Scroll test with keyboard & controller on tall changelog body.
    await page.setViewportSize({ width: 1280, height: 420 });
    await loadRoute("#/updates", { "wlib-mock-changelog": "entries" });
    await page.locator('[data-update-row="201"]').getByTestId("update-changelog-btn").click();
    await clDialog.getByTestId("changelog-shown").waitFor();
    await clDialog.getByTestId("changelog-older").locator("summary").click();
    await clDialog.getByTestId("changelog-older").locator(".changelog-entry").first().waitFor();
    const scrollInfo = await clDialog.getByTestId("changelog-body").evaluate((el) => ({
      tabIndex: el.tabIndex,
      canScroll: el.scrollHeight > el.clientHeight,
    }));
    check(scrollInfo.tabIndex === 0, "Changelog body must be keyboard-focusable for scrolling");
    if (scrollInfo.canScroll) {
      await dispatchController({ type: "scroll", x: 0, y: 12 });
      const topAfter = await clDialog.getByTestId("changelog-body").evaluate((el) => el.scrollTop);
      check(topAfter > 0, "Controller scroll must move changelog body");
    }
    await page.keyboard.press("Escape");
    await clDialog.waitFor({ state: "detached" });

    check(errors.length === 0, `Page errors: ${errors.join("; ")}`);
    return "OK: game_changelog_ui_check passed";
  } finally {
    page.off("pageerror", onError);
    page.off("console", onConsole);
    if (previousSize) await page.setViewportSize(previousSize);
    await page.evaluate((entries) => {
      localStorage.clear();
      for (const [k, v] of entries) localStorage.setItem(k, v);
    }, previous);
    await page.goto(previousUrl);
  }
}
