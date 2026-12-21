// SPDX-License-Identifier: GPL-3.0-or-later
// Run in an isolated Vite browser: playwright-cli run-code --filename tests/link_browser_ui_check.js
// Covers Settings -> Advanced "Open links in" & "Open in a private window" (dark/light,
// keyboard focus, Settings search "incognito", no-private browser, missing browser,
// inline save error) and App.vue sidebar footer links calling open_in_browser.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const previousViewport = page.viewportSize();
  const keys = [
    "wlib-mock-browsers",
    "wlib-mock-save-settings-fail",
    "wlib-mock-open-browser-fail",
    "wlib-mock-onboarding",
    "wlib-mock-settings",
    "wlib-mock-games",
    "wlib-ui-motion",
    "wlib-theme",
    "wlib-tv-mode",
    "wlib-nav-collapsed",
  ];
  const previous = await page.evaluate((ks) => ks.map((k) => [k, localStorage.getItem(k)]), keys);
  const errors = [];
  const onPageError = (err) => errors.push(String(err));
  page.on("pageerror", onPageError);

  const start = async (opts = {}) => {
    await page.evaluate((o) => {
      delete window.pywebview;
      localStorage.setItem("wlib-theme", o.theme || "dark");
      localStorage.setItem("wlib-ui-motion", "off");
      localStorage.setItem("wlib-mock-games", "[]");
      localStorage.setItem("wlib-mock-onboarding", JSON.stringify({ status: "done" }));
      localStorage.setItem("wlib-mock-settings", JSON.stringify(o.settings || {}));
      if (o.browsersMode) localStorage.setItem("wlib-mock-browsers", o.browsersMode);
      else localStorage.removeItem("wlib-mock-browsers");
      if (o.failSaveKey) localStorage.setItem("wlib-mock-save-settings-fail", o.failSaveKey);
      else localStorage.removeItem("wlib-mock-save-settings-fail");
      if (o.failOpen) localStorage.setItem("wlib-mock-open-browser-fail", "1");
      else localStorage.removeItem("wlib-mock-open-browser-fail");
      localStorage.removeItem("wlib-tv-mode");
      localStorage.setItem("wlib-nav-collapsed", "false");
    }, opts);
    const url = new URL(previousUrl);
    url.hash = opts.hash || "/settings";
    await page.goto(url.toString());
    await page.reload();
    await page.evaluate(() => {
      window.__wlibMockOpenInBrowser = [];
      window.open = () => null;
    });
  };

  let phase = "init";
  try {
    // 1. Light and dark theme: Settings search finds "incognito", controls visible and focusable
    for (const theme of ["dark", "light"]) {
      phase = `search-and-theme-${theme}`;
      await page.setViewportSize({ width: 1100, height: 800 });
      await start({ theme, hash: "/settings" });

      const searchInput = page.locator("#settings-search-desktop");
      await searchInput.waitFor();
      await searchInput.fill("incognito");

      const row = page.locator('[data-settings-row="advanced-link-browser"]');
      await row.waitFor({ state: "visible" });

      const select = page.getByTestId("settings-link-browser");
      const toggle = page.getByTestId("settings-link-private-window");

      // Wait for browser list to load ("System default (LibreWolf)")
      await page.waitForFunction(() => {
        const el = document.querySelector('[data-testid="settings-link-browser"]');
        return el && el.options.length >= 4 && el.options[0].textContent.includes("LibreWolf");
      });

      const optionLabels = await select.evaluate((el) => [...el.options].map((o) => o.textContent.trim()));
      check(optionLabels[0] === "System default (LibreWolf)", `Unexpected default label: ${optionLabels[0]}`);
      check(optionLabels.includes("Vivaldi") && optionLabels.includes("GNOME Web"), `Missing browsers: ${optionLabels.join(", ")}`);

      // Keyboard focus reaches select and private switch
      await select.focus();
      check(await select.evaluate((el) => document.activeElement === el), `Select must accept focus (${theme})`);
      await toggle.focus();
      check(await toggle.evaluate((el) => document.activeElement === el), `Switch must accept focus (${theme})`);

      // Contrast check in light and dark themes
      const contrastOk = await row.evaluate((el) => {
        const label = el.querySelector(".setting-row-label");
        return label && getComputedStyle(label).color !== getComputedStyle(el).backgroundColor;
      });
      check(contrastOk, `Label contrast failed in ${theme}`);

      // Select Vivaldi, turn private switch on, then switch to GNOME Web (no private mode)
      await select.selectOption("vivaldi-stable.desktop");
      await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-settings") || "{}").link_browser === "vivaldi-stable.desktop");
      await toggle.click({ force: true });
      await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-settings") || "{}").link_private_window === true);

      await select.selectOption("epiphany.desktop");
      const reason = page.getByTestId("link-private-reason");
      await reason.waitFor({ state: "visible" });
      const reasonText = (await reason.textContent() || "").trim();
      check(reasonText.includes("GNOME Web has no private window option."), `Unexpected reason: ${reasonText}`);
      check(await toggle.isDisabled(), "Private switch must be disabled for GNOME Web");
      check(!(await toggle.isChecked()), "Private switch must be turned off for GNOME Web");
    }

    // 2. Missing chosen browser case
    phase = "missing-browser";
    await start({ theme: "dark", hash: "/settings", browsersMode: "missing" });
    const searchInput = page.locator("#settings-search-desktop");
    await searchInput.waitFor();
    await searchInput.fill("browser");
    const select = page.getByTestId("settings-link-browser");
    await select.waitFor({ state: "visible" });
    await page.waitForFunction(() => {
      const el = document.querySelector('[data-testid="settings-link-browser"]');
      return el && [...el.options].some((o) => o.textContent.includes("(not installed)"));
    });
    const selectedText = await select.evaluate((el) => el.selectedOptions[0]?.textContent?.trim() || "");
    check(selectedText === "Zen Browser (not installed)", `Expected missing browser label, got: ${selectedText}`);
    check(await page.getByTestId("settings-link-private-window").isDisabled(), "Private switch must be disabled for missing browser");

    // 3. Inline save error next to the control
    phase = "save-error";
    await start({ theme: "dark", hash: "/settings", failSaveKey: "link_browser" });
    const searchErr = page.locator("#settings-search-desktop");
    await searchErr.waitFor();
    await searchErr.fill("incognito");
    await page.waitForFunction(() => {
      const el = document.querySelector('[data-testid="settings-link-browser"]');
      return el && el.options.length >= 4;
    });
    await page.getByTestId("settings-link-browser").selectOption("vivaldi-stable.desktop");
    const rowErr = page.locator('[data-settings-row="advanced-link-browser"] [data-save-error]');
    await rowErr.waitFor({ state: "visible" });
    check((await rowErr.textContent() || "").includes("Not saved."), "Inline save error must show in row");

    // 4. Footer links call open_in_browser in mock (and show toast on failure)
    phase = "footer-links";
    await start({ theme: "dark", hash: "/settings" });
    const githubLink = page.locator('[data-testid="sidebar-footer-strip"] a[href="https://github.com/kirin-3/wLib"]');
    await githubLink.waitFor({ state: "visible" });
    check((await githubLink.getAttribute("target")) === null, "Footer link must not have target=_blank");
    await githubLink.click();
    const calls = await page.evaluate(() => window.__wlibMockOpenInBrowser || []);
    check(
      calls.some((c) => c.url === "https://github.com/kirin-3/wLib" && c.kind === "page"),
      `Footer click must call open_in_browser, got: ${JSON.stringify(calls)}`,
    );

    // Footer link failure shows a toast
    phase = "footer-link-error";
    await start({ theme: "dark", hash: "/settings", failOpen: true });
    const discordLink = page.locator('[data-testid="sidebar-footer-strip"] a[href="https://thekirin.net/discord"]');
    await discordLink.waitFor({ state: "visible" });
    await discordLink.click();
    await page.getByText(/Zen Browser is not installed/).waitFor({ state: "visible" });

    check(errors.length === 0, `Page errors: ${errors.join("; ")}`);
    return { ok: true };
  } catch (err) {
    throw new Error(`[${phase}] ${err instanceof Error ? err.message : String(err)}`);
  } finally {
    page.off("pageerror", onPageError);
    await page.evaluate((entries) => {
      for (const [k, v] of entries) {
        if (v === null) localStorage.removeItem(k);
        else localStorage.setItem(k, v);
      }
    }, previous);
    if (previousViewport) await page.setViewportSize(previousViewport);
    await page.goto(previousUrl).catch(() => {});
  }
}
