// SPDX-License-Identifier: GPL-3.0-or-later
// Run against Vite in an isolated playwright-cli browser session.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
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

  const setLayout = async (label) => {
    await page.getByRole("button", { name: /^View: / }).click();
    const menu = page.getByRole("menu", { name: "View options" });
    await menu.getByRole("menuitemradio", { name: label, exact: true }).click();
    await menu.waitFor({ state: "hidden" });
  };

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
        return channels[0] * 0.2126 + channels[1] * 0.7152 + channels[2] * 0.0722;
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

  const seed = async (theme, scale) => {
    await page.evaluate(
      ({ theme, scale }) => {
        delete window.pywebview;
        localStorage.setItem("wlib-theme", theme);
        localStorage.setItem("wlib-ui-motion", "off");
        localStorage.setItem("wlib-mock-platform", "linux");
        localStorage.setItem("wlib-interface-scale", String(scale));
        localStorage.removeItem("wlib-tv-mode");
        localStorage.removeItem("wlib-library-view-state");
        localStorage.setItem(
          "wlib-mock-games",
          JSON.stringify([
            {
              id: 81,
              title: "Mixed Targets",
              developer: "Dev",
              exe_path: "/games/Dev/Mixed/0.9/Game.sh",
              version: "0.9",
              latest_version: "1.0",
            },
            {
              id: 82,
              title: "Versions Only",
              developer: "Dev",
              exe_path: "/games/Dev/VerOnly/1.0/Game.sh",
              version: "1.0",
              latest_version: "1.1",
            },
            {
              id: 83,
              title: "Ordinary Only",
              developer: "Dev",
              exe_path: "/games/Dev/OrdOnly/0.9/Game.sh",
              version: "0.9",
              latest_version: "0.9",
            },
          ]),
        );
        localStorage.setItem(
          "wlib-mock-launch-targets",
          JSON.stringify([
            {
              id: 810,
              game_id: 81,
              label: "Config",
              exe_path: "/games/Dev/Mixed/0.9/Config.sh",
              sort_order: 0,
              version: "",
              install_root: "",
              version_kind: "",
              created_at: "2026-01-01T00:00:00Z",
              updated_at: "2026-01-01T00:00:00Z",
            },
            {
              id: 811,
              game_id: 81,
              label: "v0.7",
              exe_path: "/games/Dev/Mixed/0.7/Game.sh",
              sort_order: 1,
              version: "0.7",
              install_root: "/games/Dev/Mixed/0.7",
              version_kind: "kept",
              created_at: "2026-01-02T00:00:00Z",
              updated_at: "2026-01-02T00:00:00Z",
            },
            {
              id: 812,
              game_id: 81,
              label: "v0.8",
              exe_path: "/games/Dev/Mixed/0.8/Game.sh",
              sort_order: 2,
              version: "0.8",
              install_root: "/games/Dev/Mixed/0.8",
              version_kind: "installed",
              created_at: "2026-01-03T00:00:00Z",
              updated_at: "2026-01-03T00:00:00Z",
            },
            {
              id: 820,
              game_id: 82,
              label: "v0.9",
              exe_path: "/games/Dev/VerOnly/0.9/Game.sh",
              sort_order: 0,
              version: "0.9",
              install_root: "/games/Dev/VerOnly/0.9",
              version_kind: "kept",
              created_at: "2026-01-01T00:00:00Z",
              updated_at: "2026-01-01T00:00:00Z",
            },
            {
              id: 830,
              game_id: 83,
              label: "Ep2",
              exe_path: "/games/Dev/OrdOnly/Ep2/Game.sh",
              sort_order: 0,
              version: "",
              install_root: "",
              version_kind: "",
              created_at: "2026-01-01T00:00:00Z",
              updated_at: "2026-01-01T00:00:00Z",
            },
          ]),
        );
      },
      { theme, scale },
    );
    await page.goto(new URL("/#/", previousUrl).toString());
    await page.reload();
    await page.getByRole("row", { name: "Mixed Targets", exact: true }).waitFor();
  };

  const dispatch = (action) =>
    page.evaluate(async (act) => {
      const modUrl = performance
        .getEntriesByType("resource")
        .map((x) => x.name)
        .find((url) => url.includes("/src/utils/controllerActions.ts"));
      (await import(modUrl)).dispatchController(act, () => {});
    }, action);

  const evidence = [];
  try {
    await page.setViewportSize({ width: 1280, height: 900 });

    for (const [theme, scale] of [
      ["dark", 100],
      ["light", 150],
    ]) {
      await seed(theme, scale);

      // 1. Card layout (Grid): versions first with separator before ordinary targets.
      await setLayout("Grid");
      const mixedToggle = page.getByRole("button", {
        name: "Choose launch target for Mixed Targets",
        exact: true,
      });
      await mixedToggle.focus();
      await page.keyboard.press("Enter");
      const mixedMenu = page.getByRole("group", {
        name: "Launch targets for Mixed Targets",
        exact: true,
      });
      await mixedMenu.waitFor();
      const mixedItems = await mixedMenu.locator(".launch-target-menu-item").allInnerTexts();
      check(
        JSON.stringify(mixedItems.map((s) => s.trim())) ===
          JSON.stringify(["v0.9 (default)", "v0.8", "v0.7", "Config"]),
        `${theme}@${scale}% Grid Mixed Targets order mismatch: ${JSON.stringify(mixedItems)}`,
      );
      check(
        (await mixedMenu.getByRole("separator").count()) === 1,
        `${theme}@${scale}% Grid Mixed Targets must have 1 separator`,
      );
      check(
        (await contrast(mixedMenu.locator(".launch-target-menu-item").first())) >= 4.5,
        `${theme}@${scale}% Grid menu item contrast must pass AA`,
      );
      // Keyboard Tab reaches menu item.
      await page.keyboard.press("Tab");
      const focusedText = await page.evaluate(() => document.activeElement?.textContent?.trim());
      check(
        focusedText === "v0.9 (default)",
        `${theme}@${scale}% Keyboard Tab must reach menu item (got ${focusedText})`,
      );
      await mixedToggle.click();

      // Ordinary-only game keeps exact original labels and no separator.
      const ordToggle = page.getByRole("button", {
        name: "Choose launch target for Ordinary Only",
        exact: true,
      });
      await ordToggle.click();
      const ordMenu = page.getByRole("group", {
        name: "Launch targets for Ordinary Only",
        exact: true,
      });
      await ordMenu.waitFor();
      const ordItems = await ordMenu.locator(".launch-target-menu-item").allInnerTexts();
      check(
        JSON.stringify(ordItems.map((s) => s.trim())) === JSON.stringify(["Default", "Ep2"]),
        `${theme}@${scale}% Grid Ordinary Only mismatch: ${JSON.stringify(ordItems)}`,
      );
      check(
        (await ordMenu.getByRole("separator").count()) === 0,
        `${theme}@${scale}% Grid Ordinary Only must have no separator`,
      );
      await ordToggle.click();

      // 2. Compact layout: same order and separator.
      await setLayout("Compact");
      const compactToggle = page.getByRole("button", {
        name: "Choose launch target for Mixed Targets",
        exact: true,
      });
      await compactToggle.click();
      const compactMenu = page.getByRole("group", {
        name: "Launch targets for Mixed Targets",
        exact: true,
      });
      await compactMenu.waitFor();
      const compactItems = await compactMenu.locator(".launch-target-menu-item").allInnerTexts();
      check(
        JSON.stringify(compactItems.map((s) => s.trim())) ===
          JSON.stringify(["v0.9 (default)", "v0.8", "v0.7", "Config"]),
        `${theme}@${scale}% Compact Mixed Targets mismatch: ${JSON.stringify(compactItems)}`,
      );
      check(
        (await compactMenu.getByRole("separator").count()) === 1,
        `${theme}@${scale}% Compact Mixed Targets must have 1 separator`,
      );
      await compactToggle.click();

      // 3. List layout (GameRow.vue): same order and disabled separator option.
      await setLayout("List");
      const mixedSelect = page.getByRole("combobox", {
        name: "Choose launch target for Mixed Targets",
        exact: true,
      });
      const mixedOptions = await mixedSelect
        .locator("option")
        .evaluateAll((opts) => opts.map((o) => ({ text: o.textContent.trim(), disabled: o.disabled })));
      check(
        JSON.stringify(mixedOptions.map((o) => o.text)) ===
          JSON.stringify(["▾", "v0.9 (default)", "v0.8", "v0.7", "────────", "Config"]),
        `${theme}@${scale}% List Mixed Targets mismatch: ${JSON.stringify(mixedOptions)}`,
      );
      check(
        mixedOptions[4]?.disabled === true,
        `${theme}@${scale}% List separator option must be disabled`,
      );
      const ordSelect = page.getByRole("combobox", {
        name: "Choose launch target for Ordinary Only",
        exact: true,
      });
      const ordOptions = await ordSelect
        .locator("option")
        .evaluateAll((opts) => opts.map((o) => o.textContent.trim()));
      check(
        JSON.stringify(ordOptions) === JSON.stringify(["▾", "Default", "Ep2"]),
        `${theme}@${scale}% List Ordinary Only mismatch: ${JSON.stringify(ordOptions)}`,
      );

      // 4. Update dialog (InstallArchiveModal.vue): version targets excluded from target choice.
      await setLayout("Grid");
      const openInstallFor = async (title) => {
        await page.getByRole("row", { name: title, exact: true }).press("Enter");
        const detail = page.getByRole("dialog");
        await detail.waitFor();
        await detail.getByRole("button", { name: "Install update from archive…", exact: true }).click();
        const modal = page.getByRole("dialog", { name: `Install update for ${title}`, exact: true });
        await modal.waitFor();
        return { detail, modal };
      };

      {
        const { detail, modal } = await openInstallFor("Versions Only");
        check(
          (await modal.locator("#install-part").count()) === 0,
          `${theme}@${scale}% Versions Only must hide the update target choice`,
        );
        await modal.getByRole("button", { name: "Close", exact: true }).click();
        await modal.waitFor({ state: "hidden" });
        await detail.getByRole("button", { name: "Close", exact: true }).click();
        await detail.waitFor({ state: "hidden" });
      }
      {
        const { detail, modal } = await openInstallFor("Mixed Targets");
        const partSelect = modal.locator("#install-part");
        await partSelect.waitFor();
        const partLabels = await partSelect
          .locator("option")
          .evaluateAll((opts) => opts.map((o) => o.textContent.trim()));
        check(
          JSON.stringify(partLabels) === JSON.stringify(["v0.9 (default)", "Config"]),
          `${theme}@${scale}% Mixed Targets update dialog must list default and Config only (got ${JSON.stringify(partLabels)})`,
        );
        await modal.getByRole("button", { name: "Close", exact: true }).click();
        await modal.waitFor({ state: "hidden" });
        await detail.getByRole("button", { name: "Close", exact: true }).click();
        await detail.waitFor({ state: "hidden" });
      }

      // 5. Game Detail: order, version field, detected folder before saving, Not a version, no files moved, controller focus.
      await page.getByRole("row", { name: "Mixed Targets", exact: true }).press("Enter");
      const dialog = page.getByRole("dialog");
      await dialog.waitFor();
      await dialog.getByRole("tab", { name: "Launch", exact: true }).click();
      const panel = dialog.locator(".launch-target-panel");
      await panel.waitFor();
      check(
        (await panel.getByTestId("default-target-label").innerText()).trim() === "v0.9 (default)",
        `${theme}@${scale}% Game Detail default target label must be v0.9 (default)`,
      );
      const cardIds = await panel
        .locator(".launch-target-card[data-target-id]")
        .evaluateAll((els) => els.map((el) => `${el.dataset.targetId}:${el.dataset.targetKind}`));
      check(
        JSON.stringify(cardIds) === JSON.stringify(["812:installed", "811:kept", "810:ordinary"]),
        `${theme}@${scale}% Game Detail target order mismatch: ${JSON.stringify(cardIds)}`,
      );
      check(
        (await panel.getByRole("separator").count()) === 1,
        `${theme}@${scale}% Game Detail must separate version and ordinary targets`,
      );
      check(
        await panel.evaluate((el) => el.scrollWidth <= el.clientWidth + 2),
        `${theme}@${scale}% Launch target panel must not overflow horizontally`,
      );

      // Mark ordinary target "Config" (id 810) as version "0.6" and verify detected folder BEFORE saving.
      const configCard = panel.locator('[data-target-id="810"]');
      await configCard.getByRole("button", { name: "Edit", exact: true }).click();
      await configCard.getByTestId("edit-target-version").fill("0.6");
      const detected = configCard.getByTestId("edit-target-detected-root");
      await detected.waitFor();
      check(
        (await detected.innerText()).includes("/games/Dev/Mixed/0.9"),
        `${theme}@${scale}% Detected folder must show before saving`,
      );
      await configCard.getByRole("button", { name: "Save target", exact: true }).click();
      await panel.locator('[data-target-id="810"][data-target-kind="installed"]').waitFor();

      // Verify path unchanged (no files moved) and target moved into versions group (no separator left).
      const storedAfterMark = await page.evaluate(() =>
        JSON.parse(localStorage.getItem("wlib-mock-launch-targets") || "[]").find((t) => t.id === 810),
      );
      check(
        storedAfterMark?.exe_path === "/games/Dev/Mixed/0.9/Config.sh" &&
          storedAfterMark?.version === "0.6" &&
          storedAfterMark?.version_kind === "installed",
        `${theme}@${scale}% Marking must store version/kind without changing exe_path`,
      );
      check(
        (await panel.getByRole("separator").count()) === 0,
        `${theme}@${scale}% Separator must disappear when no ordinary targets remain`,
      );

      // Unmark with "Not a version" using controller focus/activate check.
      const markedCard = panel.locator('[data-target-id="810"]');
      await markedCard.getByRole("button", { name: "Edit", exact: true }).click();
      const notVersionBtn = markedCard.getByTestId("not-a-version-btn");
      await notVersionBtn.waitFor();
      await notVersionBtn.focus();
      await dispatch({ type: "activate" });
      await panel.locator('[data-target-id="810"][data-target-kind="ordinary"]').waitFor();
      const storedAfterUnmark = await page.evaluate(() =>
        JSON.parse(localStorage.getItem("wlib-mock-launch-targets") || "[]").find((t) => t.id === 810),
      );
      check(
        storedAfterUnmark?.exe_path === "/games/Dev/Mixed/0.9/Config.sh" &&
          storedAfterUnmark?.version === "" &&
          storedAfterUnmark?.version_kind === "" &&
          storedAfterUnmark?.install_root === "",
        `${theme}@${scale}% Not a version must clear version/kind/root without changing exe_path`,
      );
      check(
        (await panel.getByRole("separator").count()) === 1,
        `${theme}@${scale}% Separator must return after unmarking`,
      );

      await dialog.getByRole("button", { name: "Close", exact: true }).click();
      await dialog.waitFor({ state: "hidden" });

      evidence.push(
        `${theme}@${scale}%: Grid/Compact/List selectors, AA contrast, keyboard & controller focus, InstallArchiveModal exclusion, Game Detail version marking/detected folder/Not a version`,
      );
    }

    check(errors.length === 0, `Unexpected browser errors: ${errors.join("; ")}`);
    return { status: "PASS", evidence };
  } finally {
    page.off("pageerror", onError);
    await page.evaluate((prev) => {
      delete window.pywebview;
      for (const [key, value] of prev) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
    await page.goto(previousUrl);
    await page.reload();
    if (viewport) await page.setViewportSize(viewport);
  }
}
