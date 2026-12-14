// SPDX-License-Identifier: GPL-3.0-or-later
// Run against an isolated Vite mock session with playwright-cli run-code.
async (page) => {
  const check = (ok, message) => {
    if (!ok) throw new Error(message);
  };
  const keys = [
    "wlib-mock-games",
    "wlib-mock-settings",
    "wlib-library-view-state",
    "wlib-theme",
    "wlib-interface-scale",
    "discover.view",
  ];
  const previous = await page.evaluate((k) => k.map((key) => [key, localStorage.getItem(key)]), keys);

  const visibleTitles = async (names) => {
    const shown = [];
    for (const name of names) {
      if ((await page.getByRole("button", { name, exact: true }).count()) > 0) shown.push(name);
    }
    return shown;
  };

  const setTheme = async (theme) => {
    const wanted = `Theme: ${theme === "dark" ? "Dark" : "Light"}.`;
    const toggle = page.getByRole("button", { name: /^Theme: / });
    for (let step = 0; step < 4; step++) {
      const label = (await toggle.getAttribute("aria-label")) || "";
      if (label.startsWith(wanted)) break;
      await toggle.click();
    }
    const finalLabel = (await toggle.getAttribute("aria-label")) || "";
    check(finalLabel.startsWith(wanted), `expected ${theme} theme, got "${finalLabel}"`);
  };

  const checkSwitcherNoWrap = async (contextLabel) => {
    const info = await page.evaluate(() => {
      const bar = document.querySelector(".filters-group-bar");
      if (!bar) return null;
      const barRect = bar.getBoundingClientRect();
      const buttons = [...bar.querySelectorAll("button")];
      const rects = buttons.map((b) => {
        const r = b.getBoundingClientRect();
        return { text: b.getAttribute("aria-label") || b.textContent?.trim(), top: r.top, bottom: r.bottom, left: r.left, right: r.right };
      });
      return {
        barLeft: barRect.left,
        barRight: barRect.right,
        overflowX: bar.scrollWidth > bar.clientWidth + 1,
        rects,
      };
    });
    check(info !== null, `${contextLabel}: group switcher bar missing`);
    check(info.rects.length === 5, `${contextLabel}: expected 4 group buttons + delete, got ${info.rects.length}`);
    check(!info.overflowX, `${contextLabel}: group switcher overflowed horizontally`);
    const top0 = info.rects[0].top;
    for (const r of info.rects) {
      check(Math.abs(r.top - top0) <= 3, `${contextLabel}: button "${r.text}" wrapped onto a new row (${r.top} vs ${top0})`);
      check(r.right <= info.barRight + 2, `${contextLabel}: button "${r.text}" clipped past bar right (${r.right} > ${info.barRight})`);
    }
  };

  const ALL_TITLES = [
    "Installed Plan",
    "Installed Not Started",
    "Wishlist Plan",
    "Wishlist Not Started",
  ];

  try {
    await page.setViewportSize({ width: 1400, height: 900 });
    await page.evaluate(() => {
      localStorage.setItem(
        "wlib-mock-games",
        JSON.stringify([
          {
            id: 1,
            title: "Installed Plan",
            exe_path: "/games/1/run.sh",
            play_status: "Plan to play",
            engine: "Ren'Py",
            tags: "3dcg",
            f95_url: "https://f95zone.to/threads/a.1/",
          },
          {
            id: 2,
            title: "Installed Not Started",
            exe_path: "/games/2/run.sh",
            play_status: "Not started",
            engine: "Unity",
            tags: "sandbox",
            f95_url: "https://f95zone.to/threads/b.2/",
            lc_url: "https://lewdcorner.com/threads/2/",
          },
          {
            id: 3,
            title: "Wishlist Plan",
            exe_path: "",
            play_status: "Plan to play",
            engine: "RPGM",
            tags: "3dcg, sandbox",
            f95_url: "https://f95zone.to/threads/c.3/",
          },
          {
            id: 4,
            title: "Wishlist Not Started",
            exe_path: "",
            play_status: "Not started",
            engine: "HTML",
            tags: "vn",
            lc_url: "https://lewdcorner.com/threads/4/",
          },
        ]),
      );
      localStorage.setItem(
        "wlib-library-view-state",
        JSON.stringify({ layoutMode: "list", isFiltersCollapsed: false }),
      );
      localStorage.setItem(
        "wlib-mock-settings",
        JSON.stringify({ collections: [], library_filter_presets: [] }),
      );
      localStorage.setItem("wlib-interface-scale", "100");
      localStorage.removeItem("discover.view");
    });

    await page.goto(new URL("#/", page.url()).href);
    await page.reload();
    await page.getByRole("button", { name: "Installed Plan", exact: true }).waitFor();

    const pill = (name) =>
      page.getByRole("button", { name: new RegExp(`^${name}(?:\\s+\\d+)?(?:\\s*,\\s*(?:included|excluded))?$`) });

    // --- 1. Single group hides switcher; build two-group example ---
    check((await page.locator(".filters-group-bar").count()) === 0, "1 group must hide pane switcher");
    await pill("Installed").click();
    await pill("Plan to play").click();
    check(
      JSON.stringify(await visibleTitles(ALL_TITLES)) === JSON.stringify(["Installed Plan"]),
      "Group 1 alone should show Installed Plan",
    );

    // Click "+ Or" -> adds empty group 2 and shows switcher + Group 2 (empty) selected.
    await page.getByRole("button", { name: "+ Or", exact: true }).click();
    await page.getByRole("button", { name: "Group 2 (empty)", exact: true }).waitFor();
    check(
      (await page.getByRole("button", { name: "Group 2 of 2", exact: true }).getAttribute("aria-pressed")) === "true",
      "Group 2 should be selected in switcher",
    );
    check(
      (await page.locator('[data-filter-group-unit][data-group-index="1"]').getAttribute("data-selected")) === "true",
      "Group 2 unit should be marked selected",
    );

    // Set group 2: Wishlist + Not started.
    await pill("Wishlist").click();
    await pill("Not started").click();
    check(
      JSON.stringify(await visibleTitles(ALL_TITLES)) === JSON.stringify(["Installed Plan", "Wishlist Not Started"]),
      "Two-group OR should show Installed Plan and Wishlist Not Started",
    );
    check(
      (await page.getByRole("button", { name: /^Filters/ }).getAttribute("aria-label")) === "Filters, 4 active",
      "Active section count across 2 groups should be 4",
    );

    // Select group 1 from the chip row.
    await page.getByRole("button", { name: "Select group 1 of 2", exact: true }).click();
    check(
      (await page.getByRole("button", { name: "Group 1 of 2", exact: true }).getAttribute("aria-pressed")) === "true",
      "Clicking group 1 unit should select group 1",
    );

    // Add group 3, set RPGM, then remove its last chip -> group 3 is dropped automatically.
    await page.getByRole("button", { name: "+ Or", exact: true }).click();
    await pill("RPGM").click();
    await page.getByRole("button", { name: "Remove filter Engine: RPGM from group 3", exact: true }).click();
    check((await page.locator("[data-filter-group-btn]").count()) === 2, "Removing last chip of group 3 should drop group 3");

    // --- 2. Test cap at 4 groups + switcher layout at 100%, 150%, drawer, light & dark ---
    await page.getByRole("button", { name: "+ Or", exact: true }).click();
    await page.getByRole("button", { name: "+ Or", exact: true }).click();
    check((await page.locator("[data-filter-group-btn]").count()) === 4, "Should have 4 groups");
    check((await page.getByRole("button", { name: "+ Or", exact: true }).count()) === 0, "+ Or must hide at 4 groups");

    for (const theme of ["light", "dark"]) {
      await setTheme(theme);
      await checkSwitcherNoWrap(`100% pane (${theme})`);
    }

    // 150% interface scale in desktop 256px pane (1700px / 1.5 = 1133 CSS px >= 1080, both themes).
    await page.setViewportSize({ width: 1700, height: 1000 });
    await page.evaluate(() => localStorage.setItem("wlib-interface-scale", "150"));
    await page.reload();
    await page.locator(".filters-group-bar").waitFor();
    for (const theme of ["light", "dark"]) {
      await setTheme(theme);
      await checkSwitcherNoWrap(`150% pane (${theme})`);
    }

    // Drawer layout (narrow viewport, 100% scale, both themes).
    await page.evaluate(() => localStorage.setItem("wlib-interface-scale", "100"));
    await page.setViewportSize({ width: 900, height: 700 });
    await page.reload();
    for (const theme of ["light", "dark"]) {
      await setTheme(theme);
      await page.getByRole("button", { name: /^Filters/ }).click();
      await page.locator(".filters-drawer--open .filters-group-bar").waitFor();
      await checkSwitcherNoWrap(`drawer (${theme})`);
      await page.getByRole("button", { name: "Close filters", exact: true }).click();
    }

    // Restore desktop viewport for remaining tests.
    await page.setViewportSize({ width: 1400, height: 900 });
    await page.reload();
    await page.locator(".filters-group-bar").waitFor();

    // Delete empty groups 4 and 3 -> back to 2 groups.
    await page.getByRole("button", { name: "Group 4 of 4", exact: true }).click();
    await page.getByRole("button", { name: "Delete group 4", exact: true }).click();
    await page.getByRole("button", { name: "Delete group 3", exact: true }).click();
    check((await page.locator("[data-filter-group-btn]").count()) === 2, "Deleting groups 4 and 3 should leave 2 groups");

    // --- 3. Save "Up next" as smart collection, reload, reopen, edit rules, add 3rd group, save ---
    await page.getByRole("button", { name: "Save as smart collection", exact: true }).click();
    await page.getByLabel("Smart collection name").fill("Up next");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    const upNextTab = page.locator('[data-collection-tab][data-collection-kind="smart"][data-collection="Up next"]');
    await upNextTab.waitFor();
    check((await upNextTab.textContent()).includes("2"), "Up next tab count should be 2");
    check(
      JSON.stringify(await visibleTitles(ALL_TITLES)) === JSON.stringify(["Installed Plan", "Wishlist Not Started"]),
      "Up next smart tab should show 2 matching games",
    );

    // Reload and verify Up next still matches the same 2 games.
    await page.reload();
    await upNextTab.waitFor();
    await upNextTab.click();
    check((await upNextTab.textContent()).includes("2"), "Reopened Up next tab count should be 2");
    check(
      JSON.stringify(await visibleTitles(ALL_TITLES)) === JSON.stringify(["Installed Plan", "Wishlist Not Started"]),
      "Reopened Up next smart tab should show 2 games",
    );

    // Edit rules -> add 3rd group (Unity) -> Save.
    await page.getByRole("button", { name: "Edit rules", exact: true }).click();
    await page.getByRole("button", { name: "Group 1 of 2", exact: true }).waitFor();
    await page.getByRole("button", { name: "+ Or", exact: true }).click();
    await page.getByRole("button", { name: "Group 3 of 3", exact: true }).waitFor();
    await pill("Unity").click();
    check(
      JSON.stringify(await visibleTitles(ALL_TITLES)) ===
        JSON.stringify(["Installed Plan", "Installed Not Started", "Wishlist Not Started"]),
      "Edit preview with 3rd group (Unity) should show 3 games",
    );
    await page.getByRole("button", { name: "Save", exact: true }).click();
    check((await upNextTab.textContent()).includes("3"), "Saved Up next tab count should be 3");
    check(
      JSON.stringify(await visibleTitles(ALL_TITLES)) ===
        JSON.stringify(["Installed Plan", "Installed Not Started", "Wishlist Not Started"]),
      "Saved Up next tab should show 3 games",
    );

    // --- 4. Tags & Sources All of / Any of controls + Clear all ---
    await page.getByRole("tab", { name: /^All/ }).click();
    // Ensure pane open
    if ((await page.getByRole("radiogroup", { name: "Tag match mode" }).count()) === 0) {
      await page.getByRole("button", { name: /^Filters/ }).click();
    }
    const tagRadio = (label) =>
      page.getByRole("radiogroup", { name: "Tag match mode" }).getByRole("radio", { name: label, exact: true });
    const sourceRadio = (label) =>
      page.getByRole("radiogroup", { name: "Source match mode" }).getByRole("radio", { name: label, exact: true });

    check((await tagRadio("All of").getAttribute("aria-checked")) === "true", "Tags should default to All of");
    check((await sourceRadio("Any of").getAttribute("aria-checked")) === "true", "Sources should default to Any of");

    await pill("3dcg").click();
    await pill("sandbox").click();
    check(
      JSON.stringify(await visibleTitles(ALL_TITLES)) === JSON.stringify(["Wishlist Plan"]),
      "Tags All of (3dcg + sandbox) should show 1 game",
    );
    await tagRadio("Any of").click();
    check(
      JSON.stringify(await visibleTitles(ALL_TITLES)) ===
        JSON.stringify(["Installed Plan", "Installed Not Started", "Wishlist Plan"]),
      "Tags Any of (3dcg + sandbox) should show 3 games",
    );
    check(
      (await page.getByRole("button", { name: "Remove filter Any tag: 3dcg", exact: true }).count()) === 1,
      "Any-of tag chip should be labeled Any tag: 3dcg",
    );
    // Section Clear leaves match choice alone.
    await page.getByRole("button", { name: "Clear tag filters", exact: true }).click();
    check((await tagRadio("Any of").getAttribute("aria-checked")) === "true", "Section Clear must keep Tags match choice");

    // Sources All of: F95Zone + LewdCorner -> only Installed Not Started.
    await sourceRadio("All of").click();
    await pill("F95Zone").click();
    await pill("LewdCorner").click();
    check(
      JSON.stringify(await visibleTitles(ALL_TITLES)) === JSON.stringify(["Installed Not Started"]),
      "Sources All of (F95Zone + LewdCorner) should show 1 game",
    );

    // Clear all resets groups and match choices to defaults.
    await page.getByRole("button", { name: "Clear all", exact: true }).click();
    check((await tagRadio("All of").getAttribute("aria-checked")) === "true", "Clear all should reset Tags to All of");
    check((await sourceRadio("Any of").getAttribute("aria-checked")) === "true", "Clear all should reset Sources to Any of");
    check((await page.locator(".filters-group-bar").count()) === 0, "Clear all should hide pane switcher");

    // --- 5. Discover Tags All of / Any of ---
    await page.getByRole("link", { name: "Discover", exact: true }).click();
    await page.locator("#discover-filter-tag-list").waitFor();
    const discoverTagGroup = page.getByRole("radiogroup", { name: "Tag match mode" });
    const discoverTagRadio = (label) => discoverTagGroup.getByRole("radio", { name: label, exact: true });
    check((await discoverTagRadio("All of").getAttribute("aria-checked")) === "true", "Discover Tags should default to All of");

    const discoverPill = (name) =>
      page
        .locator("#discover-filter-tag-list .filter-pill-main")
        .filter({ has: page.locator(".filter-pill-label", { hasText: new RegExp(`^${name}$`) }) });
    await discoverPill("big tits").click();
    await discoverPill("animated").click();

    const readDiscoverCount = async () => {
      await page.waitForTimeout(200);
      const text = (await page.locator(".discover-count, [data-testid='discover-count'], main").first().innerText()) || "";
      const match = text.match(/(\d[\d,]*)\s+games?/i);
      return match ? Number(match[1].replace(/,/g, "")) : -1;
    };
    const countAll = await readDiscoverCount();
    await discoverTagRadio("Any of").click();
    const countAny = await readDiscoverCount();
    check(countAll > 0 && countAny > countAll, `Discover Any of (${countAny}) should match more games than All of (${countAll})`);

    return `All filter groups, switcher layouts (100%/150%/drawer, light/dark), smart collections, and Discover Any-of checks passed (Discover All=${countAll}, Any=${countAny}).`;
  } finally {
    await page.evaluate((items) => {
      for (const [key, value] of items) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
    await page.setViewportSize({ width: 1400, height: 900 });
    await page.reload();
  }
}
