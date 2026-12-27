// SPDX-License-Identifier: GPL-3.0-or-later
// Run in an isolated Vite browser: playwright-cli run-code --filename tests/theme_contrast_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const previousViewport = page.viewportSize();
  const keys = ["wlib-mock-games", "wlib-mock-settings", "wlib-mock-platform", "wlib-theme"];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const failures = [];
  const accents = ["", "pink", "magenta", "violet", "blue", "cyan", "rose", "orange"];
  const eachLook = async run => {
    // Colors are read at once, not in the middle of a transition.
    await page.evaluate(() => document.documentElement.classList.add("motion-off"));
    for (const style of ["classic", "ink"]) {
      for (const theme of ["light", "dark"]) {
        for (const accent of accents) {
          await page.evaluate(([style, theme, accent]) => {
            document.documentElement.dataset.style = style;
            document.documentElement.classList.toggle("light", theme === "light");
            if (accent) document.documentElement.dataset.accent = accent;
            else delete document.documentElement.dataset.accent;
          }, [style, theme, accent]);
          await run(`${style} ${theme} ${accent || "default accent"}`);
        }
      }
    }
    await page.evaluate(() => { delete document.documentElement.dataset.accent; });
  };
  // The fill of a navigation entry and of a tab is a layer of its own (::before).
  const looks = (selectors, properties) => page.evaluate(({ selectors, properties }) => selectors.map(selector => {
    const element = document.querySelector(selector);
    const style = getComputedStyle(element);
    const fill = element.matches(".nav-entry, .ui-tab") ? getComputedStyle(element, "::before") : style;
    return properties.map(property => (property === "backgroundColor" ? fill : style)[property]).join(" ");
  }), { selectors, properties });
  // `edge` names a border side: its color is compared with the fill inside it and the surface around it.
  // A choice whose edge has the color of its fill, or no edge (New style), is one solid shape: only the surface around it counts.
  const measure = async (theme, selectors, { edge = "", minimum = 4.5 } = {}) => {
    const measured = await page.evaluate(({ selectors, edge }) => {
      const canvas = document.createElement("canvas");
      canvas.width = canvas.height = 1;
      const context = canvas.getContext("2d", { willReadFrequently: true });
      const rgba = color => {
        context.clearRect(0, 0, 1, 1);
        context.fillStyle = color;
        context.fillRect(0, 0, 1, 1);
        const [red, green, blue, alpha] = context.getImageData(0, 0, 1, 1).data;
        return [red, green, blue, alpha / 255];
      };
      const composite = (top, bottom) => {
        const alpha = top[3] + bottom[3] * (1 - top[3]);
        if (alpha === 0) return [255, 255, 255, 1];
        return [
          (top[0] * top[3] + bottom[0] * bottom[3] * (1 - top[3])) / alpha,
          (top[1] * top[3] + bottom[1] * bottom[3] * (1 - top[3])) / alpha,
          (top[2] * top[3] + bottom[2] * bottom[3] * (1 - top[3])) / alpha,
          alpha,
        ];
      };
      const background = element => {
        const layers = [];
        let node = element;
        while (node) {
          const color = rgba(getComputedStyle(node, node.matches(".nav-entry, .ui-tab") ? "::before" : null).backgroundColor);
          if (color[3] > 0) layers.push(color);
          node = node.parentElement;
        }
        let result = [255, 255, 255, 1];
        for (const layer of layers.reverse()) result = composite(layer, result);
        return result;
      };
      const luminance = color => color.slice(0, 3)
        .map(channel => channel / 255)
        .map(channel => channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4)
        .reduce((sum, channel, index) => sum + channel * [0.2126, 0.7152, 0.0722][index], 0);
      const results = [];
      for (const selector of selectors) {
        for (const element of document.querySelectorAll(selector)) {
          if (!element.getClientRects().length || element.disabled) continue;
          const mark = rgba(getComputedStyle(element)[edge ? `border${edge}Color` : "color"]);
          const foreground = luminance(edge && mark[3] === 0 ? background(element) : mark);
          const contrast = behind => (Math.max(foreground, behind) + 0.05) / (Math.min(foreground, behind) + 0.05);
          const inside = contrast(luminance(background(element)));
          const ratio = Math.min(edge && inside < 1.01 ? Infinity : inside, edge ? contrast(luminance(background(element.parentElement))) : Infinity);
          results.push({ selector, text: element.textContent.trim().slice(0, 60), ratio: Math.round(ratio * 100) / 100 });
        }
      }
      return results;
    }, { selectors, edge });
    for (const selector of selectors) {
      check(measured.some(result => result.selector === selector), `${theme}: no visible element for ${selector}`);
    }
    for (const result of measured) {
      if (result.ratio < minimum) failures.push({ theme, edge, ...result });
    }
  };

  try {
    await page.setViewportSize({ width: 1200, height: 900 });
    await page.evaluate(() => {
      delete window.pywebview;
      localStorage.setItem("wlib-mock-platform", "linux");
      localStorage.setItem("wlib-mock-games", "[]");
      localStorage.setItem("wlib-mock-settings", "{}");
      localStorage.setItem("wlib-theme", "light");
    });
    const url = new URL(previousUrl); url.hash = "/extension";
    await page.goto(url.toString());
    await page.reload();
    await page.getByRole("heading", { name: "Browser Extension", exact: true }).waitFor();
    for (const theme of ["light", "dark"]) {
      await page.evaluate(theme => document.documentElement.classList.toggle("light", theme === "light"), theme);
      await measure(theme, [".ext-card span", ".ext-card code"]);
    }

    await page.getByRole("link", { name: "Settings", exact: true }).click();
    await page.getByRole("heading", { name: "Settings", exact: true }).waitFor();
    await page.locator('#tools .settings-group-toggle').click();
    await page.getByLabel("RPG Maker Linux runner", { exact: true }).waitFor();
    for (const theme of ["light", "dark"]) {
      await page.evaluate(theme => document.documentElement.classList.toggle("light", theme === "light"), theme);
      await measure(theme, [".ui-card-row p.copyable-feedback"]);
    }
    await page.evaluate(() => localStorage.setItem("wlib-mock-games", JSON.stringify([{ id: 1, title: "Selected fixture", exe_path: "/game" }])));
    await page.getByRole("link", { name: "Library", exact: true }).click();
    const card = page.locator('[data-game-id="1"]');
    await card.waitFor();
    await card.click({modifiers: ["Control"]});
    for (const theme of ["light", "dark"]) {
      await page.evaluate(theme => document.documentElement.classList.toggle("light", theme === "light"), theme);
      check(await card.getAttribute("aria-selected") === "true", `${theme}: selected state missing`);
      await measure(theme, [".selection-mark"]);
    }
    await page.keyboard.press("Escape");

    // One selected look per kind of control: readable text and a visible edge for every accent, in both themes.
    await page.evaluate(() => {
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ onboarding: "done", collections: ["Backlog"] }));
      localStorage.setItem("wlib-mock-games", JSON.stringify([{ id: 1, title: "Selected fixture", exe_path: "/game", collections: ["Backlog"] }]));
    });
    url.hash = "/settings";
    await page.goto(url.toString());
    await page.reload();
    await page.locator(".settings-nav-active").waitFor();
    const segment = '#appearance .motion-option[aria-pressed="true"]';
    let choice = {};
    await eachLook(async look => {
      await measure(look, [".settings-nav-active", ".nav-active", segment]);
      await measure(look, [segment], { edge: "Top", minimum: 3 });
      const [section, sidebar] = await looks([".settings-nav-active", ".nav-active"], ["color", "backgroundColor", "fontWeight"]);
      check(section === sidebar, `${look}: the section list (${section}) does not look like the sidebar (${sidebar})`);
      [choice[look]] = await looks([segment], ["color", "backgroundColor", "borderTopColor"]);
    });
    url.hash = "/";
    await page.goto(url.toString());
    const tab = '.collection-tab[aria-selected="true"]';
    await page.locator(tab).waitFor();
    await eachLook(async look => {
      await measure(look, [tab]);
      await measure(look, [tab], { edge: "Top", minimum: 3 });
      const [collection] = await looks([tab], ["color", "backgroundColor", "borderTopColor"]);
      check(collection === choice[look], `${look}: the collection tab (${collection}) does not look like the Theme option (${choice[look]})`);
    });
    // An action under the pointer: the label and the icon stay readable on its fill.
    await page.getByRole("button", { name: "More ways to add" }).click();
    const action = ".menu-button-item:hover";
    await page.locator('.menu-button-item[role="menuitem"]').first().hover();
    await eachLook(async look => { await measure(look, [action, `${action} span`, `${action} svg`]); });
    await page.keyboard.press("Escape");
    await page.locator('[data-game-id="1"] h3').click({ button: "right" });
    for (const [name, item] of [["Select", "button:hover"], ["Remove from library", "button.context-item-danger:hover"]]) {
      await page.locator(".game-context-menu > button", { hasText: name }).first().hover();
      await eachLook(async look => { await measure(look, [`.game-context-menu > ${item}`]); });
    }
    await page.keyboard.press("Escape");
    await page.locator('[data-game-id="1"] h3').click();
    const detailTab = '.detail-tab[aria-selected="true"]';
    await page.locator(detailTab).waitFor();
    const strip = {};
    await eachLook(async look => {
      await measure(look, [detailTab]);
      await measure(look, [detailTab], { edge: "Bottom", minimum: 3 });
      [strip[look]] = await looks([detailTab], ["color", "backgroundColor", "borderBottomColor", "borderBottomWidth"]);
    });
    url.hash = "/import-export";
    await page.goto(url.toString());
    await page.locator(".backup-tab-active").waitFor();
    await eachLook(async look => {
      await measure(look, [".backup-tab-active"]);
      await measure(look, [".backup-tab-active"], { edge: "Bottom", minimum: 3 });
      const [backup] = await looks([".backup-tab-active"], ["color", "backgroundColor", "borderBottomColor", "borderBottomWidth"]);
      check(backup === strip[look], `${look}: the tabs of Import / Export (${backup}) and Game Detail (${strip[look]}) differ`);
    });
    check(failures.length === 0, "Contrast too low: " + JSON.stringify(failures));
    return "PASS: badges, code, status text, selected items and menu actions under the pointer meet 4.5:1, and selected edges 3:1, for every accent in both styles and themes";
  } finally {
    await page.evaluate(previous => {
      delete window.pywebview;
      for (const [key, value] of previous) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
    if (previousViewport) await page.setViewportSize(previousViewport);
    await page.goto(previousUrl);
    await page.reload();
  }
}
