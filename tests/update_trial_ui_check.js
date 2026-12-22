// SPDX-License-Identifier: GPL-3.0-or-later
// Run against Vite in an isolated playwright-cli browser session.
async (page) => {
  const check = (ok, message) => {
    if (!ok) throw new Error(message);
  };
  const previousUrl = page.url();
  const viewport = page.viewportSize();
  const keys = [
    "wlib-mock-games",
    "wlib-mock-launch-targets",
    "wlib-mock-platform",
    "wlib-mock-settings",
    "wlib-interface-scale",
    "wlib-tv-mode",
    "wlib-library-view-state",
    "wlib-theme",
    "wlib-ui-motion",
  ];
  const previous = await page.evaluate(
    (list) => list.map((key) => [key, localStorage.getItem(key)]),
    keys,
  );
  const errors = [];
  const onError = (error) => errors.push(String(error));
  page.on("pageerror", onError);

  const contrast = async (locator) =>
    locator.evaluate((element) => {
      const luminance = (rgb) => {
        const channels = rgb
          .match(/[\d.]+/g)
          .slice(0, 3)
          .map(Number)
          .map((value) => {
            value /= 255;
            return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
          });
        return channels[0] * 0.2126 + channels[1] * 0.7152 + channels[2] * 0.722;
      };
      let background = element;
      while (
        background &&
        ["rgba(0, 0, 0, 0)", "transparent"].includes(getComputedStyle(background).backgroundColor)
      ) {
        background = background.parentElement;
      }
      const a = luminance(getComputedStyle(element).color);
      const b = luminance(getComputedStyle(background || document.documentElement).backgroundColor);
      return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    });

  const seed = async ({
    theme = "dark",
    tvMode = false,
    scale = "100",
    latestVersion = "0.9",
    skippedVersion = "",
    updateChecksOff = false,
  } = {}) => {
    await page.evaluate(
      ({ theme, tvMode, scale, latestVersion, skippedVersion, updateChecksOff }) => {
        delete window.pywebview;
        localStorage.setItem("wlib-theme", theme);
        localStorage.setItem("wlib-ui-motion", "off");
        localStorage.setItem("wlib-mock-platform", "linux");
        localStorage.setItem("wlib-interface-scale", scale);
        if (tvMode) localStorage.setItem("wlib-tv-mode", "on");
        else localStorage.removeItem("wlib-tv-mode");
        localStorage.removeItem("wlib-library-view-state");
        localStorage.setItem(
          "wlib-mock-settings",
          JSON.stringify({
            library_folder: "/games",
            library_folders: ["/games"],
            library_folder_pattern: "{creator}/{title}/{version}",
            previous_versions_keep: 1,
            update_old_version: "remove",
          }),
        );
        localStorage.setItem(
          "wlib-mock-games",
          JSON.stringify([
            {
              id: 95,
              title: "Trial Quest",
              developer: "Dev",
              exe_path: "/games/Dev/Trial Quest/0.9/Game.sh",
              version: "0.9",
              latest_version: latestVersion,
              skipped_version: skippedVersion,
              update_checks_off: updateChecksOff,
              default_target_label: "",
            },
          ]),
        );
        localStorage.setItem(
          "wlib-mock-launch-targets",
          JSON.stringify([
            {
              id: 950,
              game_id: 95,
              label: "v0.8",
              exe_path: "/games/Dev/Trial Quest/0.8/Game.sh",
              sort_order: 0,
              version: "0.8",
              install_root: "/games/Dev/Trial Quest/0.8",
              version_kind: "kept",
              trial_root: "/games/Dev/Trial Quest/0.9",
              trial_seconds: 120,
              created_at: "2026-01-01T00:00:00Z",
              updated_at: "2026-01-01T00:00:00Z",
            },
          ]),
        );
      },
      { theme, tvMode, scale, latestVersion, skippedVersion, updateChecksOff },
    );
    await page.goto("http://localhost:5173/", { waitUntil: "domcontentloaded" });
    await page.getByText("Trial Quest").first().waitFor({ state: "visible", timeout: 10000 });
  };

  try {
    await page.setViewportSize({ width: 1280, height: 800 });

    // --- Part 1: Card layout, contrast, TV mode, controller focus, and 150% scale ---
    for (const run of [
      { theme: "dark", tvMode: false, scale: "100" },
      { theme: "light", tvMode: false, scale: "100" },
      { theme: "dark", tvMode: true, scale: "100" },
      { theme: "dark", tvMode: false, scale: "150" },
    ]) {
      await seed(run);
      await page.getByText("Trial Quest").first().click();
      const detail = page.getByRole("dialog").first();
      await detail.waitFor({ state: "visible", timeout: 10000 });

      const card = detail.getByTestId("update-trial-card");
      await card.waitFor({ state: "visible", timeout: 5000 });
      const cardText = await card.textContent();
      check(cardText.includes("Does v0.9 work?"), `${run.theme} scale=${run.scale}: missing heading`);
      check(cardText.includes("v0.8"), `${run.theme} scale=${run.scale}: missing kept version`);
      check(/saves/i.test(cardText), `${run.theme} scale=${run.scale}: missing saves note`);

      const removeBtn = card.getByTestId("update-trial-remove");
      const rollbackBtn = card.getByTestId("update-trial-rollback");
      const keepBtn = card.getByTestId("update-trial-keep-both");
      check((await removeBtn.textContent()).trim() === "Remove v0.8…", "Remove label mismatch");
      check((await rollbackBtn.textContent()).trim() === "Go back to v0.8", "Rollback label mismatch");
      check((await keepBtn.textContent()).trim() === "Keep both", "Keep both label mismatch");

      // Contrast check on card heading and buttons.
      const headingContrast = await contrast(card.locator("#update-trial-heading"));
      const btnContrast = await contrast(rollbackBtn);
      check(headingContrast >= 4.5, `${run.theme}: card heading contrast too low (${headingContrast.toFixed(2)})`);
      check(btnContrast >= 4.5, `${run.theme}: card button contrast too low (${btnContrast.toFixed(2)})`);

      // Controller focus check.
      await page.evaluate(() => {
        document.documentElement.dataset.inputModality = "controller";
      });
      await rollbackBtn.focus();
      const focused = await page.evaluate(() => document.activeElement?.getAttribute("data-testid"));
      check(focused === "update-trial-rollback", `${run.theme} tv=${run.tvMode}: controller focus failed (${focused})`);

      // No horizontal overflow at any scale or TV mode.
      const overflow = await detail.evaluate((el) => el.scrollWidth - el.clientWidth);
      check(overflow <= 2, `${run.theme} tv=${run.tvMode} scale=${run.scale}: horizontal overflow ${overflow}px`);
    }

    // --- Part 2: Answer "Go back", Undo, and "Skip v0.9" offer ---
    await seed({ theme: "dark", latestVersion: "0.9", skippedVersion: "", updateChecksOff: false });
    await page.getByText("Trial Quest").first().click();
    let detail = page.getByRole("dialog").first();
    await detail.waitFor({ state: "visible", timeout: 10000 });
    await detail.getByTestId("update-trial-rollback").click();
    await detail.getByTestId("update-trial-card").waitFor({ state: "hidden", timeout: 5000 });

    // Toast offers both Undo and Skip v0.9.
    const undoBtn = page.getByRole("button", { name: "Undo", exact: true }).first();
    const skipBtn = page.getByRole("button", { name: "Skip v0.9", exact: true }).first();
    await undoBtn.waitFor({ state: "visible", timeout: 5000 });
    await skipBtn.waitFor({ state: "visible", timeout: 5000 });

    const focusInDialog = () => page.evaluate(() => !!document.activeElement?.closest("[role='dialog']"));
    check(await focusInDialog(), "Focus should stay in Game Detail after Go back");

    // Undo brings back 0.9 and reopens the card.
    await undoBtn.click();
    await detail.getByTestId("update-trial-card").waitFor({ state: "visible", timeout: 5000 });

    // Go back again and click Skip v0.9 -> sets skipped_version to 0.9.
    await detail.getByTestId("update-trial-rollback").click();
    await detail.getByTestId("update-trial-card").waitFor({ state: "hidden", timeout: 5000 });
    await page.getByRole("button", { name: "Skip v0.9", exact: true }).first().click();
    await page.waitForFunction(() => {
      const games = JSON.parse(localStorage.getItem("wlib-mock-games") || "[]");
      return games[0] && games[0].skipped_version === "0.9";
    });
    await page.getByText("Skipping version 0.9.").first().waitFor({ state: "visible", timeout: 5000 });

    // When newer version (1.0) is out, going back offers NO skip button.
    await seed({ theme: "dark", latestVersion: "1.0" });
    await page.getByText("Trial Quest").first().click();
    detail = page.getByRole("dialog").first();
    await detail.waitFor({ state: "visible", timeout: 10000 });
    await detail.getByTestId("update-trial-rollback").click();
    await page.getByRole("button", { name: "Undo", exact: true }).first().waitFor({ state: "visible", timeout: 5000 });
    check((await page.getByRole("button", { name: /^Skip v/ }).count()) === 0, "Skip must not show when newer version is out");

    // --- Part 3: Answer "Keep both" ---
    await seed({ theme: "dark" });
    await page.getByText("Trial Quest").first().click();
    detail = page.getByRole("dialog").first();
    await detail.waitFor({ state: "visible", timeout: 10000 });
    await detail.getByTestId("update-trial-keep-both").click();
    await detail.getByTestId("update-trial-card").waitFor({ state: "hidden", timeout: 5000 });
    check(await focusInDialog(), "Focus should stay in Game Detail after Keep both");
    const afterKeepBoth = await page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-launch-targets") || "[]"));
    check(afterKeepBoth.length === 1 && afterKeepBoth[0].trial_root === "", "Keep both should keep v0.8 and clear trial_root");

    // --- Part 4: Answer "Remove v0.8…" -> Cancel, Confirm + Undo, and Confirm ---
    await seed({ theme: "dark" });
    await page.getByText("Trial Quest").first().click();
    detail = page.getByRole("dialog").first();
    await detail.waitFor({ state: "visible", timeout: 10000 });
    await detail.getByTestId("update-trial-remove").click();
    const uninstallDialog = page.getByRole("dialog", { name: /Uninstall/i });
    await uninstallDialog.waitFor({ state: "visible", timeout: 5000 });
    // Cancel uninstall -> card stays open.
    await uninstallDialog.getByRole("button", { name: /^Cancel$/i }).click();
    await uninstallDialog.waitFor({ state: "hidden", timeout: 5000 });
    check(await detail.getByTestId("update-trial-card").isVisible(), "Cancelling uninstall should keep trial card open");

    // Confirm uninstall and click Undo -> v0.8 stays and reopening Game Detail shows the card still open.
    await detail.getByTestId("update-trial-remove").click();
    await uninstallDialog.waitFor({ state: "visible", timeout: 5000 });
    await uninstallDialog.getByRole("button", { name: /^Uninstall/i }).click();
    await uninstallDialog.waitFor({ state: "hidden", timeout: 5000 });
    const uninstallUndo = page.getByRole("button", { name: "Undo", exact: true }).first();
    await uninstallUndo.waitFor({ state: "visible", timeout: 5000 });
    await uninstallUndo.click();
    await page.getByText("Trial Quest").first().click();
    detail = page.getByRole("dialog").first();
    await detail.waitFor({ state: "visible", timeout: 10000 });
    await detail.getByTestId("update-trial-card").waitFor({ state: "visible", timeout: 5000 });

    // Confirm uninstall and dismiss toast (triggers uninstall) -> v0.8 removed and card closes.
    await detail.getByTestId("update-trial-remove").click();
    await uninstallDialog.waitFor({ state: "visible", timeout: 5000 });
    await uninstallDialog.getByRole("button", { name: /^Uninstall/i }).click();
    await uninstallDialog.waitFor({ state: "hidden", timeout: 5000 });
    await page.getByRole("button", { name: "Dismiss notification" }).first().click();
    await page.waitForFunction(() => {
      const targets = JSON.parse(localStorage.getItem("wlib-mock-launch-targets") || "[]");
      return targets.length === 0;
    });
    await page.getByText("Trial Quest").first().click();
    detail = page.getByRole("dialog").first();
    await detail.waitFor({ state: "visible", timeout: 10000 });
    check((await detail.getByTestId("update-trial-card").count()) === 0, "Removing v0.8 should close trial card");

    // --- Part 5: Playtime threshold toast from Library, Updates, and Settings ---
    for (const routeHash of ["#/", "#/updates", "#/settings"]) {
      await seed({ theme: "dark" });
      if (routeHash !== "#/") {
        await page.goto(`http://localhost:5173/${routeHash}`, { waitUntil: "domcontentloaded" });
        await page.waitForTimeout(300);
      }
      // Dispatch twice to verify dedupe by key (only one toast shown).
      await page.evaluate(() => {
        const detail = {
          gameId: 95,
          delta: 300,
          isFinal: true,
          updateTrial: { targetId: 950, version: "0.9", oldVersion: "0.8", oldLabel: "v0.8" },
        };
        window.dispatchEvent(new CustomEvent("wlib-playtime-tick", { detail }));
        window.dispatchEvent(new CustomEvent("wlib-playtime-tick", { detail }));
      });
      const openGameBtns = page.getByRole("button", { name: "Open game", exact: true });
      await openGameBtns.first().waitFor({ state: "visible", timeout: 5000 });
      check((await openGameBtns.count()) === 1, `${routeHash}: Update trial toast should show only once`);
      const toastText = await page.locator(".toast").filter({ hasText: /Does v0\.9 work/ }).textContent();
      check(toastText.includes("v0.8"), `${routeHash}: Toast should name v0.8`);

      // Click "Open game" -> opens Game Detail showing the card.
      await openGameBtns.first().click();
      const openedDetail = page.getByRole("dialog").first();
      await openedDetail.waitFor({ state: "visible", timeout: 10000 });
      await openedDetail.getByTestId("update-trial-card").waitFor({ state: "visible", timeout: 5000 });
    }

    check(errors.length === 0, `Page errors occurred: ${errors.join("; ")}`);
    return {
      ok: true,
      checked: [
        "card-dark-light-tv-150scale",
        "controller-focus-contrast-overflow",
        "rollback-undo-and-skip-offer",
        "keep-both",
        "remove-cancel",
        "toast-from-library-updates-settings",
      ],
    };
  } finally {
    page.off("pageerror", onError);
    if (viewport) await page.setViewportSize(viewport);
    await page.evaluate((entries) => {
      for (const [key, value] of entries) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
      delete document.documentElement.dataset.inputModality;
    }, previous);
    if (previousUrl && previousUrl !== "about:blank") {
      await page.goto(previousUrl, { waitUntil: "domcontentloaded" }).catch(() => {});
    }
  }
}
