// SPDX-License-Identifier: GPL-3.0-or-later
// With Vite open in an isolated playwright-cli session:
// playwright-cli run-code --filename tests/controller_buttons_ui_check.js
async (page) => {
  const url = page.url(), viewport = page.viewportSize();
  const saved = await page.evaluate(() => Object.entries(localStorage));
  const check = (ok, why) => { if (!ok) throw Error(why); };
  const bar = page.locator(".controller-hints");
  const row = page.getByRole("row", { name: "Sample", exact: true });
  const connect = async () => {
    await page.waitForTimeout(600); // Let the focus settle interval expire.
    await page.evaluate(() => {
      const pads = ["Wireless Controller (STANDARD GAMEPAD Vendor: 054c Product: 09cc)", "Xbox Controller"]
        .map(id => ({ id, mapping: "standard", axes: [0, 0, 0, 0], buttons: Array.from({ length: 16 }, () => ({ pressed: false })) }));
      Object.defineProperty(navigator, "getGamepads", { configurable: true, value: () => pads });
      window.dispatchEvent(new Event("gamepadconnected"));
    });
  };
  const press = (pad, index) => page.evaluate(async ([pad, index]) => {
    const button = navigator.getGamepads()[pad].buttons[index];
    for (const pressed of [true, false]) {
      button.pressed = pressed;
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    }
  }, [pad, index]);
  const style = async sony => {
    const key = bar.locator("kbd").first();
    check(sony ? await key.getByRole("img", { name: "Cross" }).count() === 1 : await key.innerText() === "A",
      "Expected " + (sony ? "PlayStation" : "Xbox") + " hints, got " + await bar.innerText());
  };
  const capture = async theme => {
    check(await bar.locator("span, kbd, svg").evaluateAll(items => items.every(el => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight;
    })), "Clipped hint in " + theme);
    await page.screenshot({ path: "/tmp/wlib-controller-" + theme + ".png" });
  };
  try {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.evaluate(() => {
      localStorage.clear();
      localStorage.setItem("wlib-tv-mode", "on");
      localStorage.setItem("wlib-theme", "dark");
      localStorage.setItem("wlib-mock-games", JSON.stringify([{ id: 1, title: "Sample", exe_path: "/games/sample.sh" }]));
    });
    await page.goto(new URL("/#/", url).href);
    await page.reload();
    await row.waitFor();
    await style(false);
    await connect();
    await press(0, 13);
    await style(true);
    await press(1, 12);
    await style(false);
    await press(0, 13);
    await row.focus();
    for (const name of ["Cross", "Circle", "Square", "Triangle", "Options"]) {
      await bar.getByRole("img", { name, exact: true }).waitFor({ timeout: 3000 });
    }
    await capture("dark");
    await bar.locator("span").filter({ hasText: "Play" }).getByRole("img", { name: "Square" }).waitFor();
    await press(0, 2);
    await bar.getByText("Stop").waitFor({ timeout: 3000 });
    await page.evaluate(() => localStorage.setItem("wlib-theme", "light"));
    await page.reload();
    await bar.waitFor();
    await style(true);
    await row.focus();
    await capture("light");
    await connect();
    await press(0, 0);
    await page.locator("#game-detail-title").waitFor({ timeout: 3000 });
    await bar.getByText("L1/R1", { exact: true }).waitFor({ timeout: 3000 });
    await capture("detail");
    await press(0, 1);
    await page.locator("#game-detail-title").waitFor({ state: "hidden" });
    await page.goto(new URL("/#/settings", url).href);
    const search = page.locator('[id^="settings-search-"]:visible');
    const select = page.locator("#controller-buttons");
    for (const word of ["gamepad", "ps5", "dualsense"]) {
      await search.fill(word);
      await select.waitFor({ timeout: 3000 });
    }
    const help = page.locator('[data-settings-row="appearance-static-7"]');
    check(/Showing PlayStation buttons now.*Steam Input.*choose PlayStation/s.test(await help.innerText()), "Missing Auto guidance");
    await connect();
    const choose = async (pad, moves, value) => {
      await select.focus();
      await press(pad, 0);
      await page.locator("[data-controller-select]").waitFor({ timeout: 2000 });
      for (const move of moves) await press(pad, move);
      await press(pad, 0);
      check(await select.inputValue() === value, "Could not select " + value);
    };
    await choose(0, [13], "xbox");
    await style(false);
    await press(0, 13);
    await style(false);
    await choose(1, [13], "playstation");
    await style(true);
    await page.reload();
    await bar.waitFor();
    await style(true);
    await connect();
    await press(1, 13);
    await style(true);
    await search.fill("ps5");
    await choose(1, [12, 12], "auto");
    await style(false);
    check((await help.innerText()).includes("Showing Xbox buttons now"), "Auto did not follow Xbox");
    return "PASS";
  } finally {
    await page.evaluate(saved => { localStorage.clear(); Object.assign(localStorage, Object.fromEntries(saved)); }, saved);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url);
    await page.reload();
  }
}
