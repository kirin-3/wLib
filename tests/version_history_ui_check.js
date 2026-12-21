// SPDX-License-Identifier: GPL-3.0-or-later
// Run against Vite in an isolated playwright-cli browser session.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const viewport = page.viewportSize();
  const keys = [
    "wlib-mock-games",
    "wlib-mock-launch-targets",
    "wlib-mock-play-sessions",
    "wlib-mock-version-events",
    "wlib-mock-platform",
    "wlib-interface-scale",
    "wlib-tv-mode",
    "wlib-library-view-state",
    "wlib-theme",
    "wlib-ui-motion",
  ];
  const previous = await page.evaluate(
    (k) => k.map((key) => [key, localStorage.getItem(key)]),
    keys,
  );
  const errors = [];
  const onError = (error) => errors.push(String(error));
  page.on("pageerror", onError);

  const contrast = async (locator) => locator.first().evaluate((element) => {
    const canvas = document.createElement("canvas");
    canvas.width = 1;
    canvas.height = 1;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    const parseColor = (cssColor) => {
      if (!ctx) return [0, 0, 0, 1];
      ctx.clearRect(0, 0, 1, 1);
      ctx.fillStyle = "rgba(0, 0, 0, 0)";
      ctx.fillStyle = cssColor;
      ctx.fillRect(0, 0, 1, 1);
      const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
      return [r, g, b, a / 255];
    };
    const compositeOver = (fg, bg) => {
      const a = fg[3];
      return [
        fg[0] * a + bg[0] * (1 - a),
        fg[1] * a + bg[1] * (1 - a),
        fg[2] * a + bg[2] * (1 - a),
      ];
    };
    const effectiveBg = (el) => {
      const layers = [];
      let cur = el;
      while (cur) {
        const c = parseColor(getComputedStyle(cur).backgroundColor);
        if (c[3] > 0) layers.push(c);
        cur = cur.parentElement;
      }
      let out = [0, 0, 0];
      for (let i = layers.length - 1; i >= 0; i--) out = compositeOver(layers[i], out);
      return out;
    };
    const luminance = ([r, g, b]) => {
      const ch = [r, g, b].map((v) => {
        const s = v / 255;
        return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
      });
      return ch[0] * 0.2126 + ch[1] * 0.7152 + ch[2] * 0.0722;
    };
    const bg = effectiveBg(element);
    const fg = compositeOver(parseColor(getComputedStyle(element).color), bg);
    const l1 = luminance(fg);
    const l2 = luminance(bg);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  });

  const dispatch = (action) => page.evaluate(async (act) => {
    const modUrl = performance.getEntriesByType("resource")
      .map((x) => x.name)
      .find((url) => url.includes("/src/utils/controllerActions.ts"));
    (await import(modUrl)).dispatchController(act, () => {});
  }, action);

  const dialog = page.getByRole("dialog");
  const close = () => dialog.getByRole("button", { name: "Close", exact: true }).click();
  const panel = () => dialog.getByRole("tabpanel", { name: "Journal", exact: true });
  const evidence = [];

  try {
    for (const theme of ["dark", "light"]) {
      await page.evaluate((t) => {
        delete window.pywebview;
        localStorage.setItem("wlib-theme", t);
        localStorage.setItem("wlib-ui-motion", "off");
        localStorage.setItem("wlib-mock-platform", "linux");
        localStorage.removeItem("wlib-library-view-state");
        localStorage.removeItem("wlib-interface-scale");
        localStorage.removeItem("wlib-tv-mode");
        localStorage.setItem("wlib-mock-games", JSON.stringify([
          {
            id: 81,
            title: "Rollback Fixture",
            exe_path: "/fixture/rollback/0.8/game.sh",
            version: "0.8",
            latest_version: "0.9",
            last_played_version: "0.9",
            playtime_seconds: 2100,
          },
          {
            id: 82,
            title: "Uninstalled History Fixture",
            exe_path: "",
            ownership: "owned",
            version: "0.9",
            playtime_seconds: 0,
          },
        ]));
        localStorage.setItem("wlib-mock-launch-targets", JSON.stringify([
          {
            id: 801,
            game_id: 81,
            label: "v0.9",
            exe_path: "/fixture/rollback/0.9/game.sh",
            sort_order: 0,
            version: "0.9",
            install_root: "/fixture/rollback/0.9",
            version_kind: "kept",
            created_at: "2026-01-05T09:00:00Z",
            updated_at: "2026-01-10T15:00:00Z",
          },
          {
            id: 802,
            game_id: 81,
            label: "Side 1.2",
            exe_path: "/fixture/rollback/1.2/game.sh",
            sort_order: 1,
            version: "1.2",
            install_root: "/fixture/rollback/1.2",
            version_kind: "installed",
            created_at: "2026-01-11T09:00:00Z",
            updated_at: "2026-01-11T09:00:00Z",
          },
        ]));
        localStorage.setItem("wlib-mock-play-sessions", JSON.stringify([
          {
            id: 901,
            game_id: 81,
            version: "0.8",
            started_at: "2026-01-02T10:00:00Z",
            ended_at: "2026-01-02T10:15:00Z",
            duration_seconds: 900,
          },
          {
            id: 902,
            game_id: 81,
            version: "v0.9",
            started_at: "2026-01-06T12:00:00Z",
            ended_at: "2026-01-06T12:20:00Z",
            duration_seconds: 1200,
          },
        ]));
        localStorage.setItem("wlib-mock-version-events", JSON.stringify([
          { id: 1, game_id: 81, version: "0.8", kind: "installed", at: "2026-01-01T08:00:00Z" },
          { id: 2, game_id: 81, version: "v0.8", kind: "kept", at: "2026-01-05T09:00:00Z" },
          { id: 3, game_id: 81, version: "0.9", kind: "installed", at: "2026-01-05T09:00:00Z" },
          { id: 4, game_id: 81, version: "0.8", kind: "made_default", at: "2026-01-10T15:00:00Z" },
          { id: 5, game_id: 81, version: "1.2", kind: "added", at: "2026-01-11T09:00:00Z" },
          { id: 6, game_id: 81, version: "0.7", kind: "installed", at: "2025-12-01T08:00:00Z" },
          { id: 7, game_id: 81, version: "0.7", kind: "removed", at: "2025-12-20T08:00:00Z" },
          { id: 8, game_id: 81, version: "0.6", kind: "future_kind", at: "2025-11-01T08:00:00Z" },
          { id: 9, game_id: 82, version: "0.9", kind: "installed", at: "2026-02-01T10:00:00Z" },
          { id: 10, game_id: 82, version: "0.9", kind: "removed", at: "2026-02-05T10:00:00Z" },
        ]));
      }, theme);

      await page.goto(new URL("/#/", previousUrl).toString());
      await page.reload();

      // Open Rollback Fixture and reach the Journal tab with controller navigation.
      await page.getByRole("row", { name: "Rollback Fixture", exact: true }).press("Enter");
      await dialog.waitFor();
      await dialog.getByRole("tab", { name: "Overview", exact: true }).focus();
      await dispatch({ type: "move", direction: "right" });
      check(
        await page.evaluate(() => document.activeElement?.id === "game-detail-tab-Journal"),
        `${theme}: controller right moves focus from Overview tab to Journal tab`,
      );
      await dispatch({ type: "activate" });
      await panel().waitFor();
      await panel().locator('[data-journal-version="0.8"]').waitFor();

      // Controller focus can move back out of the Journal tab cleanly.
      await dispatch({ type: "move", direction: "left" });
      check(
        await page.evaluate(() => document.activeElement?.id === "game-detail-tab-Overview"),
        `${theme}: controller left moves focus back to Overview tab`,
      );
      await dispatch({ type: "move", direction: "right" });
      check(
        await page.evaluate(() => document.activeElement?.id === "game-detail-tab-Journal"),
        `${theme}: controller right returns focus to Journal tab`,
      );

      // Verify 0.8 (Default) group.
      const g08 = panel().locator('[data-journal-version="0.8"]');
      check((await g08.getByTestId("journal-state-badge").innerText()).trim() === "Default", `${theme}: 0.8 shows Default badge`);
      const g08Kinds = await g08.locator(".journal-event-kind").allInnerTexts();
      check(
        JSON.stringify(g08Kinds) === JSON.stringify(["Installed", "Kept", "Made default"]),
        `${theme}: 0.8 shows Installed, Kept, Made default (got ${JSON.stringify(g08Kinds)})`,
      );
      check((await g08.locator(".journal-event-date").count()) === 3, `${theme}: 0.8 shows 3 event dates`);
      check((await g08.locator(".journal-session").count()) === 1, `${theme}: 0.8 shows its play session`);

      // Verify 0.9 (On disk) group.
      const g09 = panel().locator('[data-journal-version="0.9"]');
      check((await g09.getByTestId("journal-state-badge").innerText()).trim() === "On disk", `${theme}: 0.9 shows On disk badge`);
      const g09Kinds = await g09.locator(".journal-event-kind").allInnerTexts();
      check(
        JSON.stringify(g09Kinds) === JSON.stringify(["Installed"]),
        `${theme}: 0.9 shows Installed (got ${JSON.stringify(g09Kinds)})`,
      );

      // Verify 1.2 (On disk + Not played + Added) group.
      const g12 = panel().locator('[data-journal-version="1.2"]');
      check((await g12.getByTestId("journal-state-badge").innerText()).trim() === "On disk", `${theme}: 1.2 shows On disk badge`);
      check((await g12.locator("p").first().innerText()).trim() === "Not played", `${theme}: 1.2 is marked Not played`);
      const g12Kinds = await g12.locator(".journal-event-kind").allInnerTexts();
      check(JSON.stringify(g12Kinds) === JSON.stringify(["Added"]), `${theme}: 1.2 shows Added`);
      check((await g12.locator(".journal-session").count()) === 0, `${theme}: 1.2 has no sessions`);

      // Verify 0.7 (no longer on disk) group.
      const g07 = panel().locator('[data-journal-version="0.7"]');
      check((await g07.getByTestId("journal-state-badge").count()) === 0, `${theme}: 0.7 has no disk badge`);
      const g07Kinds = await g07.locator(".journal-event-kind").allInnerTexts();
      check(JSON.stringify(g07Kinds) === JSON.stringify(["Installed", "Removed"]), `${theme}: 0.7 shows Installed and Removed`);

      // Verify 0.6 (unknown kind) shows Changed.
      const g06 = panel().locator('[data-journal-version="0.6"]');
      const g06Kinds = await g06.locator(".journal-event-kind").allInnerTexts();
      check(JSON.stringify(g06Kinds) === JSON.stringify(["Changed"]), `${theme}: unknown kind renders as Changed`);

      // Contrast checks (WCAG AA >= 4.5).
      check((await contrast(g08.locator(".journal-badge--default"))) >= 4.5, `${theme}: Default badge contrast >= 4.5`);
      check((await contrast(g09.locator(".journal-badge--disk"))) >= 4.5, `${theme}: On disk badge contrast >= 4.5`);
      check((await contrast(g08.locator(".journal-event-kind"))) >= 4.5, `${theme}: Event kind contrast >= 4.5`);
      check((await contrast(g08.locator(".journal-event-date"))) >= 4.5, `${theme}: Event date contrast >= 4.5`);
      check((await contrast(g12.locator("p"))) >= 4.5, `${theme}: Not played text contrast >= 4.5`);

      // Narrow and zoomed layout checks.
      for (const width of [375, 1280]) {
        await page.setViewportSize({ width, height: 900 });
        check(
          await panel().evaluate((el) => el.scrollWidth <= el.clientWidth + 1),
          `${theme}: Journal fits width ${width}px without horizontal overflow`,
        );
      }
      await page.evaluate(() => { document.documentElement.style.zoom = "2"; });
      check(
        await panel().evaluate((el) => el.scrollWidth <= el.clientWidth + 1),
        `${theme}: Journal fits at 200% zoom without horizontal overflow`,
      );
      await page.evaluate(() => { document.documentElement.style.zoom = ""; });
      await close();

      // Uninstalled game keeps its version events and shows no Default/On disk badge.
      await page.getByRole("row", { name: "Uninstalled History Fixture", exact: true }).press("Enter");
      await dialog.getByRole("tab", { name: "Journal", exact: true }).click();
      const uninst09 = panel().locator('[data-journal-version="0.9"]');
      await uninst09.waitFor();
      check((await uninst09.getByTestId("journal-state-badge").count()) === 0, `${theme}: uninstalled game has no Default or On disk badge`);
      check((await uninst09.locator("p").first().innerText()).trim() === "Not played", `${theme}: uninstalled game group shows Not played`);
      const uninstKinds = await uninst09.locator(".journal-event-kind").allInnerTexts();
      check(JSON.stringify(uninstKinds) === JSON.stringify(["Installed", "Removed"]), `${theme}: uninstalled game keeps Installed and Removed events`);
      await close();

      evidence.push(`${theme}: controller tab focus, Default/On disk/Not played badges, Installed/Kept/Added/Made default/Removed/Changed labels, AA contrast, 375/1280/200% layout, uninstalled history kept`);
    }

    check(errors.length === 0, `Unexpected browser errors: ${errors.join("; ")}`);
    return { status: "PASS", evidence };
  } finally {
    page.off("pageerror", onError);
    await page.evaluate((prev) => {
      delete window.pywebview;
      document.documentElement.style.zoom = "";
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
