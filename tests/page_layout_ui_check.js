// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code against an isolated Vite mock session.
// One page column, plain subtitles, the two sidebar groups and the logo of each theme.
async (page) => {
  const previousUrl = page.url();
  const home = new URL("/", previousUrl).href;
  const viewport = page.viewportSize();
  const assert = (ok, message) => { if (!ok) throw new Error(message); };
  const near = (a, b, tolerance = 1) => Math.abs(a - b) <= tolerance;
  const centered = ["/updates", "/downloads", "/stats", "/storage", "/import-export", "/sync", "/extension", "/settings", "/diagnostics", "/whats-new"];
  const open = async (path) => {
    await page.evaluate((path) => { location.hash = `#${path}`; }, path);
    await page.waitForFunction((path) => {
      const heading = document.querySelector("main .ui-page-heading");
      return location.hash === `#${path}` && heading && !document.querySelector(".fade-enter-active, .fade-leave-active");
    }, path);
    await page.waitForTimeout(250);
  };
  const measure = () => page.evaluate(() => {
    const main = document.querySelector("main");
    const heading = main.querySelector(".ui-page-heading");
    const column = heading.closest(".ui-page-column");
    const subtitle = heading.parentElement.querySelector("p:not(.sr-only)");
    const box = (node) => { const rect = node.getBoundingClientRect(); return { x: rect.x, y: rect.y, width: rect.width, right: rect.right }; };
    return {
      heading: box(heading), main: box(main), column: column && box(column),
      room: main.clientWidth, gutter: main.offsetWidth - main.clientWidth, scrolls: main.scrollHeight > main.clientHeight,
      overflow: main.scrollWidth > main.clientWidth,
      subtitle: subtitle && { border: getComputedStyle(subtitle).borderLeftWidth, padding: getComputedStyle(subtitle).paddingLeft, color: getComputedStyle(subtitle).color },
    };
  });
  const keys = ["wlib-mock-settings", "wlib-theme", "wlib-style", "wlib-sidebar-girl", "wlib-nav-collapsed", "wlib-tv-mode"];
  const previous = await page.evaluate((keys) => keys.map((key) => [key, localStorage.getItem(key)]), keys);
  try {
    await page.evaluate(() => {
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ onboarding: "done" }));
      localStorage.setItem("wlib-theme", "dark");
      localStorage.removeItem("wlib-nav-collapsed");
      localStorage.removeItem("wlib-tv-mode");
    });
    await page.setViewportSize({ width: 1600, height: 900 });
    await page.goto(home);
    await page.reload();
    await page.locator("main .ui-page-heading").waitFor();

    // Wide window: every heading starts at the same place, on pages that scroll and pages that do not.
    const places = [];
    for (const path of centered) {
      await open(path);
      places.push({ path, ...await measure() });
    }
    const first = places[0];
    for (const place of places) {
      assert(near(place.heading.x, first.heading.x) && near(place.heading.y, first.heading.y),
        `${place.path} heading is at ${place.heading.x}, ${place.heading.y}, not at ${first.heading.x}, ${first.heading.y}`);
      assert(near(place.column.width, first.column.width), `${place.path} column is ${place.column.width} wide`);
      const left = place.column.x - place.main.x;
      const right = place.main.x + place.room - place.column.right;
      assert(near(left, right), `${place.path} is not centered: ${left} and ${right}`);
      assert(place.subtitle && place.subtitle.border === "0px" && place.subtitle.padding === "0px", `${place.path} subtitle: ${JSON.stringify(place.subtitle)}`);
    }
    assert(places.some((place) => place.scrolls) && places.some((place) => !place.scrolls), "Expected pages that scroll and pages that do not");

    // The Library and Discover use the full width and get no empty strip for a scrollbar.
    for (const path of ["/", "/discover"]) {
      await open(path);
      const place = await measure();
      assert(place.gutter === 0, `${path} has an empty strip of ${place.gutter}px`);
      assert(!place.subtitle || place.subtitle.border === "0px", `${path} subtitle has a border`);
    }

    // Narrower windows: the column fills the main area.
    for (const width of [1200, 390]) {
      await page.setViewportSize({ width, height: 800 });
      for (const path of centered) {
        await open(path);
        const place = await measure();
        assert(near(place.column.width, place.room), `${path} at ${width}px: column ${place.column.width} of ${place.room}`);
        assert(!place.overflow, `${path} at ${width}px scrolls sideways`);
      }
    }

    // Sidebar: the gap between Stats and Storage, expanded and collapsed.
    await page.setViewportSize({ width: 1200, height: 800 });
    await open("/");
    const gaps = () => page.evaluate(() => {
      const links = [...document.querySelectorAll("aside nav a")];
      const boxes = links.map((link) => link.getBoundingClientRect());
      return {
        names: links.map((link) => link.getAttribute("href")),
        gaps: boxes.slice(1).map((box, index) => box.top - boxes[index].bottom),
        bottom: boxes.at(-1).bottom, height: innerHeight,
      };
    });
    const groupIndex = 4;
    const checkGap = (state, label) => {
      const others = state.gaps.filter((_, index) => index !== groupIndex);
      assert(state.gaps[groupIndex] >= Math.max(...others) + 12, `${label}: gaps ${state.gaps}`);
    };
    const expanded = await gaps();
    assert(expanded.names[groupIndex - 1] === "#/downloads" && expanded.names[groupIndex] === "#/stats" && expanded.names[groupIndex + 1] === "#/storage", `Order: ${expanded.names}`);
    checkGap(expanded, "Expanded sidebar");
    await page.getByRole("button", { name: "Collapse navigation" }).click();
    await page.waitForTimeout(300);
    checkGap(await gaps(), "Collapsed sidebar");
    await page.getByRole("button", { name: "Expand navigation" }).click();
    await page.waitForTimeout(300);

    // Focus goes from Stats to Storage, with Tab and with a controller.
    await page.locator('aside nav a[href="#/stats"]').focus();
    await page.keyboard.press("Tab");
    assert(await page.evaluate(() => document.activeElement?.getAttribute("href")) === "#/storage", "Tab does not go from Stats to Storage");
    await page.locator('aside nav a[href="#/stats"]').focus();
    await page.evaluate(async () => (await import("/src/utils/controllerActions.ts")).dispatchController({ type: "move", direction: "down" }, () => {}));
    assert(await page.evaluate(() => document.activeElement?.getAttribute("href")) === "#/storage", "Controller Down does not go from Stats to Storage");

    // A short window takes the gap away before it cuts an entry off.
    await page.setViewportSize({ width: 1200, height: 520 });
    await page.waitForTimeout(200);
    const short = await gaps();
    assert(near(short.gaps[groupIndex], short.gaps[0]), `Short window keeps a gap of ${short.gaps[groupIndex]}px`);

    // TV mode on a small screen: every entry is on the screen.
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.evaluate(() => localStorage.setItem("wlib-tv-mode", "on"));
    await page.reload();
    await page.locator("html.tv-mode").waitFor({ state: "attached" });
    await page.locator("aside nav a").first().waitFor();
    const tv = await gaps();
    assert(tv.names.length === 10 && tv.bottom <= tv.height, `TV mode cuts entries off: ${tv.bottom} of ${tv.height}`);
    await page.evaluate(() => localStorage.removeItem("wlib-tv-mode"));
    await page.reload();
    await page.locator("aside nav a").first().waitFor();

    // The logo has 3:1 on the sidebar in both styles and themes, and the theme button swaps it without a reload.
    const logo = (style, theme) => page.evaluate(async ([style, theme]) => {
      (await import("/src/utils/stylePreference.ts")).setStylePreference(style);
      (await import("/src/utils/themePreference.ts")).setThemePreference(theme);
      await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      const canvas = new OffscreenCanvas(256, 256);
      const context = canvas.getContext("2d", { willReadFrequently: true });
      const paint = (color) => { context.clearRect(0, 0, 256, 256); context.fillStyle = color; context.fillRect(0, 0, 1, 1); return context.getImageData(0, 0, 1, 1).data; };
      const luminance = ([r, g, b]) => [r, g, b].map((value) => value / 255).map((value) => value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4)
        .reduce((sum, value, index) => sum + value * [0.2126, 0.7152, 0.0722][index], 0);
      const contrast = (a, b) => { const [low, high] = [luminance(a), luminance(b)].sort((x, y) => x - y); return (high + 0.05) / (low + 0.05); };
      const background = [...paint(getComputedStyle(document.querySelector("aside")).backgroundColor)];
      if (style === "ink") {
        const drawing = document.querySelector("aside svg.app-logo");
        const colors = [...drawing.querySelectorAll("path")].map((path) => getComputedStyle(path)).map((path) => path.fill === "none" ? path.stroke : path.fill);
        return { count: document.querySelectorAll("aside .app-logo").length, name: drawing.getAttribute("aria-label"), worst: Math.min(...colors.map((color) => contrast([...paint(color)], background))) };
      }
      const shown = [...document.querySelectorAll("aside .app-logo img")].filter((image) => getComputedStyle(image).display !== "none");
      const image = new Image();
      image.src = shown[0].src;
      await image.decode();
      context.clearRect(0, 0, 256, 256);
      context.drawImage(image, 0, 0, 256, 256);
      // Points inside the left arm, the right arm and the middle of the W.
      const points = [[30, 100], [215, 120], [170, 180], [100, 110]];
      return { count: shown.length, name: shown[0].alt, src: shown[0].getAttribute("src"), worst: Math.min(...points.map(([x, y]) => contrast(context.getImageData(x, y, 1, 1).data, background))) };
    }, [style, theme]);
    await page.evaluate(() => { window.__sameLoad = true; });
    for (const style of ["classic", "ink"]) {
      for (const theme of ["dark", "light"]) {
        const shown = await logo(style, theme);
        assert(shown.count === 1 && shown.name === "wLib Logo" && shown.worst >= 3, `${style} ${theme} logo: ${JSON.stringify(shown)}`);
        if (style === "classic") assert(shown.src === (theme === "dark" ? "/icon-dark.svg" : "/icon.svg"), `Classic ${theme} logo: ${shown.src}`);
        assert(await page.locator("aside h1").textContent().then((text) => text.trim()) === "wLib", `${style}: no heading in the sidebar`);
      }
    }
    assert(await page.evaluate(() => window.__sameLoad === true), "The style or theme switch reloaded the page");

    // The girl in the sidebar: off at first, never moves an entry, and hides when she has no room or in Classic.
    await page.evaluate(() => { localStorage.removeItem("wlib-style"); localStorage.removeItem("wlib-sidebar-girl"); });
    await page.setViewportSize({ width: 1200, height: 800 });
    await page.goto(new URL("#/settings", page.url()).toString());
    await page.reload();
    await page.locator("#settings-sidebar-girl").waitFor({ state: "attached" });
    const tops = () => page.locator("aside nav.sidebar-nav a").evaluateAll((all) => all.map((link) => link.getBoundingClientRect().top).join());
    const girl = () => page.evaluate(() => {
      const picture = document.querySelector(".sidebar-girl-picture"), box = picture?.parentElement.getBoundingClientRect(), own = picture?.getBoundingClientRect();
      return picture && own.left < box.right ? Math.round(own.height) : 0;
    });
    assert(await page.locator(".sidebar-girl").count() === 0 && !(await page.locator("#settings-sidebar-girl").isChecked()), "The girl is on at first");
    const before = await tops();
    await page.locator('label:has(#settings-sidebar-girl)').click();
    assert(await girl() >= 128, `At the first window size she is ${await girl()}px high`);
    assert(await tops() === before, "She moved the sidebar entries");
    await page.setViewportSize({ width: 1200, height: 1000 });
    assert(await girl() === 204, `In a high window she is ${await girl()}px high`);
    await page.setViewportSize({ width: 1200, height: 700 });
    assert(await girl() === 0, "She is cut off in a short window");
    await page.setViewportSize({ width: 1200, height: 1000 });
    await page.getByRole("button", { name: "Collapse navigation" }).click();
    assert(await page.locator(".sidebar-girl").count() === 0, "She is in the collapsed sidebar");
    await page.getByRole("button", { name: "Expand navigation" }).click();
    await page.locator("#appearance").getByRole("button", { name: "Classic", exact: true }).click();
    assert(await page.locator(".sidebar-girl, #settings-sidebar-girl").count() === 0, "Classic shows the girl or her switch");

    return "Pages share one column and heading place, subtitles are plain, the sidebar has two groups and the logo is readable in both styles and themes.";
  } finally {
    await page.evaluate((entries) => {
      for (const [key, value] of entries) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(previousUrl);
    await page.reload();
  }
}
