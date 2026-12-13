// SPDX-License-Identifier: GPL-3.0-or-later
// Run in an isolated Vite browser: playwright-cli run-code --filename tests/lewdcorner_launcher_import_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const screenshotDir = "/tmp/wlib-lewdcorner-launcher-ui-check";
  const previousUrl = page.url();
  const previousViewport = page.viewportSize();
  const keys = [
    "wlib-mock-games",
    "wlib-mock-settings",
    "wlib-mock-lewdcorner-launcher",
    "wlib-theme",
    "wlib-interface-scale",
  ];
  const previous = await page.evaluate(
    (list) => list.map((key) => [key, localStorage.getItem(key)]),
    keys,
  );

  const openPanel = async (theme, scale, mockCase = "") => {
    await page.evaluate(
      ({ theme, scale, mockCase }) => {
        delete window.pywebview;
        localStorage.setItem("wlib-mock-games", "[]");
        localStorage.setItem("wlib-theme", theme);
        localStorage.setItem("wlib-interface-scale", String(scale));
        if (mockCase) localStorage.setItem("wlib-mock-lewdcorner-launcher", mockCase);
        else localStorage.removeItem("wlib-mock-lewdcorner-launcher");
      },
      { theme, scale, mockCase },
    );
    const url = new URL(previousUrl);
    url.hash = "/import-export";
    await page.goto(url.toString());
    await page.reload();
    await page.getByRole("heading", { name: "Import / Export", exact: true }).waitFor();
    await page.getByRole("button", { name: "From another app", exact: true }).click();
  };

  try {
    await page.setViewportSize({ width: 1280, height: 900 });

    const configs = [
      { name: "dark-100", theme: "dark", scale: 100 },
      { name: "light-100", theme: "light", scale: 100 },
      { name: "dark-140", theme: "dark", scale: 140 },
    ];

    for (const cfg of configs) {
      await openPanel(cfg.theme, cfg.scale);

      // Select LewdCorner Launcher.
      const sourceBtn = page.getByRole("button", { name: "LewdCorner Launcher", exact: true });
      await sourceBtn.waitFor();
      await sourceBtn.click();

      // Detected path and placeholder appear.
      await page
        .getByText("Found library: /home/user/.local/share/com.lewdcorner.checker/library.json", {
          exact: false,
        })
        .waitFor();
      const input = page.getByPlaceholder("Path to library.json", { exact: true });
      await input.waitFor();

      // Switch is visible and on by default; toggle off and on.
      const toggle = page.getByTestId("external-include-not-installed");
      await toggle.waitFor();
      check(await toggle.isChecked(), `[${cfg.name}] wishlist switch should start checked`);
      await toggle.click();
      check(!(await toggle.isChecked()), `[${cfg.name}] wishlist switch should toggle off`);
      await toggle.click();
      check(await toggle.isChecked(), `[${cfg.name}] wishlist switch should toggle back on`);

      // Preview with switch ON.
      await page.getByRole("button", { name: "Inspect Library", exact: true }).click();
      await page.getByText("New: 5", { exact: true }).waitFor();
      await page.getByText("Matched: 1", { exact: true }).waitFor();
      await page.getByText("3 would be added as wishlist games", { exact: false }).waitFor();
      await page.getByText("1 folder could not be used", { exact: false }).waitFor();

      // Check no horizontal page overflow.
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth > document.documentElement.clientWidth + 2,
      );
      check(!overflow, `[${cfg.name}] unexpected horizontal overflow on preview`);

      await page.screenshot({ path: `${screenshotDir}/lclauncher-${cfg.name}-preview.png`, fullPage: true });

      // Import with switch ON -> 5 created, 1 updated, 3 added as wishlist.
      await page.getByRole("button", { name: "Import Selected", exact: true }).click();
      await page.getByText("Created 5, updated 1, skipped 0.", { exact: false }).waitFor();
      await page.getByText("Added as wishlist: 3", { exact: false }).waitFor();

      // Preview again, turn switch OFF, import -> 2 created, 1 updated, 3 skipped.
      await page.getByRole("button", { name: "Inspect Library", exact: true }).click();
      await page.getByText("3 would be added as wishlist games", { exact: false }).waitFor();
      await toggle.click();
      await page.getByText("3 not on this PC (will be skipped)", { exact: false }).waitFor();
      await page.getByRole("button", { name: "Import Selected", exact: true }).click();
      await page.getByText("Created 2, updated 1, skipped 3.", { exact: false }).waitFor();
      await page.getByText("Skipped (not on this PC): 3", { exact: false }).waitFor();
    }

    // Verify not-found mock case shows checked path.
    await openPanel("dark", 100, "not-found");
    await page.getByRole("button", { name: "LewdCorner Launcher", exact: true }).click();
    await page.getByText("No library found. Checked:", { exact: false }).waitFor();
    await page
      .getByText("/home/user/.local/share/com.lewdcorner.checker/library.json", { exact: false })
      .waitFor();

    return "PASS: LewdCorner Launcher import verified in dark/100%, light/100%, dark/140%, plus not-found case";
  } finally {
    await page.evaluate((list) => {
      delete window.pywebview;
      for (const [key, value] of list) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
    if (previousViewport) await page.setViewportSize(previousViewport);
    await page.goto(previousUrl);
    await page.reload();
  }
}
