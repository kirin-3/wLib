// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code against an isolated Vite mock session.
// Checkboxes, radio buttons and dropdown arrows have one look on every page, in both themes.
async (page) => {
  const previousUrl = page.url();
  const viewport = page.viewportSize();
  const assert = (ok, message) => { if (!ok) throw new Error(message); };
  const keys = ["wlib-mock-games", "wlib-mock-settings", "wlib-mock-platform", "wlib-theme", "wlib-library-view-state", "wlib-mock-sync"];
  const previous = await page.evaluate((keys) => keys.map((key) => [key, localStorage.getItem(key)]), keys);
  const open = async (path) => {
    await page.goto(new URL(`/#${path}`, previousUrl).href);
    await page.reload();
    await page.locator("main .ui-page-heading").waitFor();
    // Colors are read at once, not in the middle of a transition.
    await page.evaluate(() => document.documentElement.classList.add("motion-off"));
  };
  const theme = (name) => page.evaluate((name) => document.documentElement.classList.toggle("light", name === "light"), name);
  // The look of one control, with the contrast of its edge and mark.
  const look = (locator) => locator.evaluate((input) => {
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 1;
    const context = canvas.getContext("2d", { willReadFrequently: true });
    const rgba = (color) => {
      context.clearRect(0, 0, 1, 1);
      context.fillStyle = color;
      context.fillRect(0, 0, 1, 1);
      const [r, g, b, a] = context.getImageData(0, 0, 1, 1).data;
      return [r, g, b, a / 255];
    };
    const over = (top, bottom) => [0, 1, 2].map((i) => top[i] * top[3] + bottom[i] * (1 - top[3])).concat(1);
    const behind = (node) => {
      const layers = [];
      for (let at = node; at; at = at.parentElement) layers.push(rgba(getComputedStyle(at).backgroundColor));
      return layers.reverse().reduce((result, layer) => over(layer, result), [255, 255, 255, 1]);
    };
    const luminance = (color) => color.slice(0, 3).map((value) => value / 255)
      .map((value) => value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4)
      .reduce((sum, value, index) => sum + value * [0.2126, 0.7152, 0.0722][index], 0);
    const contrast = (a, b) => { const [low, high] = [luminance(a), luminance(b)].sort((x, y) => x - y); return (high + 0.05) / (low + 0.05); };
    const style = getComputedStyle(input);
    const mark = getComputedStyle(input, "::before");
    let faded = 1;
    for (let at = input; at; at = at.parentElement) faded *= Number(getComputedStyle(at).opacity);
    return {
      shape: [style.width, style.height, style.borderTopLeftRadius, style.borderTopWidth, style.appearance].join(" "),
      style: style.borderTopStyle, fill: style.backgroundColor, opacity: faded,
      mark: mark.visibility, image: mark.maskImage,
      edge: contrast(rgba(style.borderTopColor), behind(input.parentElement)),
      markContrast: contrast(rgba(mark.backgroundColor), behind(input)),
      outline: `${style.outlineStyle} ${style.outlineWidth}`,
    };
  });
  const brand = () => page.evaluate(() => {
    const probe = document.body.appendChild(document.createElement("i"));
    probe.style.background = "var(--brand)";
    const color = getComputedStyle(probe).backgroundColor;
    probe.remove();
    return color;
  });
  const checkOff = (state, label) => {
    assert(state.mark === "hidden" && state.style === "solid", `${label}: unchecked shows a mark or a wrong edge: ${JSON.stringify(state)}`);
    assert(state.edge >= 3, `${label}: the edge has ${state.edge.toFixed(2)}:1`);
  };
  const checkOn = async (state, label) => {
    assert(state.fill === await brand(), `${label}: checked is not filled with the accent: ${state.fill}`);
    assert(state.mark === "visible" && state.markContrast >= 3, `${label}: the mark has ${state.markContrast.toFixed(2)}:1`);
  };
  let boxShape = "";
  const sameShape = (state, label) => {
    boxShape ||= state.shape;
    assert(state.shape === boxShape, `${label} is ${state.shape}, not ${boxShape}`);
  };
  const vue = (name, code) => page.evaluate(([name, code]) => {
    const found = [];
    const walk = (vnode) => {
      if (!vnode) return;
      if (vnode.component) { if (vnode.component.type.__name === name) found.push(vnode.component); walk(vnode.component.subTree); }
      if (Array.isArray(vnode.children)) vnode.children.forEach((child) => child && typeof child === "object" && walk(child));
      if (vnode.suspense) walk(vnode.suspense.activeBranch);
    };
    walk(document.querySelector("#app").__vue_app__._instance.subTree);
    new Function("s", code)(found[0].setupState);
  }, [name, code]);

  try {
    await page.setViewportSize({ width: 1200, height: 900 });
    await page.evaluate(() => {
      const update = { exe_path: "/game", version: "1.0", latest_version: "2.0", f95_url: "https://f95zone.to/threads/a.1/", folder_path: "/games/a" };
      localStorage.setItem("wlib-mock-platform", "linux");
      localStorage.setItem("wlib-theme", "dark");
      localStorage.setItem("wlib-library-view-state", JSON.stringify({ layoutMode: "grid" }));
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ onboarding: "done" }));
      localStorage.setItem("wlib-mock-games", JSON.stringify([{ id: 1, title: "First update", ...update }, { id: 2, title: "Second update", ...update }]));
      localStorage.setItem("wlib-mock-sync", JSON.stringify({ state: "idle", location: "gdrive", account: "a", encrypted: true }));
    });

    // Updates: unchecked, checked, mixed, focus and controller focus.
    await open("/updates");
    const all = page.getByRole("checkbox", { name: /^Select all/ });
    const first = page.getByRole("checkbox", { name: "Select First update" });
    await first.waitFor();
    for (const name of ["dark", "light"]) {
      await theme(name);
      const off = await look(first);
      sameShape(off, `${name}: update checkbox`);
      checkOff(off, `${name}: update checkbox`);
      await first.check();
      await checkOn(await look(first), `${name}: update checkbox`);
      const mixed = await look(all);
      await checkOn(mixed, `${name}: "Select all"`);
      assert(await all.evaluate((input) => input.indeterminate), "Select all is not mixed");
      assert(mixed.image !== (await look(first)).image, "The mixed mark is the check mark, not a dash");
      await first.uncheck();
    }
    await first.focus();
    await page.keyboard.press("Tab");
    await page.keyboard.press("Shift+Tab");
    assert((await look(first)).outline === "solid 2px", `Keyboard focus: ${(await look(first)).outline}`);
    await page.keyboard.press("Space");
    assert(await first.isChecked(), "Space does not check the box");
    await page.evaluate(() => { document.documentElement.dataset.input = "controller"; });
    assert((await look(first)).outline === "solid 3px", `Controller focus: ${(await look(first)).outline}`);
    await page.evaluate(() => { document.documentElement.dataset.input = "mouse"; });

    // Forced colors: the system draws the controls, so the states stay apart.
    await page.emulateMedia({ forcedColors: "active" });
    const forced = await first.evaluate((input) => ({ appearance: getComputedStyle(input).appearance, mark: getComputedStyle(input, "::before").content, checked: input.checked }));
    assert(forced.appearance !== "none" && forced.mark === "none" && forced.checked, `Forced colors: ${JSON.stringify(forced)}`);
    await page.emulateMedia({ forcedColors: "none" });

    // Import / Export: the same checkbox, also disabled.
    await open("/import-export");
    const option = page.locator('.backup-check-row input[type="checkbox"]').first();
    await option.waitFor();
    for (const name of ["dark", "light"]) {
      await theme(name);
      sameShape(await look(option), `${name}: export option`);
      await option.evaluate((input) => { input.checked = true; input.disabled = true; });
      const disabled = await look(option);
      assert(disabled.style === "dashed" && disabled.opacity === 1 && disabled.mark === "visible" && disabled.markContrast >= 3, `${name}: disabled and checked: ${JSON.stringify(disabled)}`);
      await option.evaluate((input) => { input.checked = false; });
      const off = await look(option);
      assert(off.style === "dashed" && off.mark === "hidden", `${name}: disabled and unchecked: ${JSON.stringify(off)}`);
      await option.evaluate((input) => { input.disabled = false; });
    }

    // Uninstall dialog.
    await open("/");
    await page.locator('[data-game-id="1"]').waitFor();
    await vue("LibraryView", "s.uninstallTargets = s.filteredGames.slice(0, 1); s.uninstallOpen = true");
    const uninstall = page.getByRole("dialog").getByRole("checkbox").first();
    await uninstall.waitFor();
    sameShape(await look(uninstall), "Uninstall checkbox");
    await page.keyboard.press("Escape");

    // Install window: radio buttons and a checkbox.
    await open("/");
    await page.evaluate(() => window.dispatchEvent(new CustomEvent("wlib-install-archive", { detail: { gameId: 1, archivePath: "/home/player/Downloads/a-2.0.zip" } })));
    const install = page.getByRole("dialog");
    await install.getByRole("radio").first().waitFor();
    for (const name of ["dark", "light"]) {
      await theme(name);
      const on = await look(install.locator('input[type="radio"]:checked').first());
      assert(on.shape.startsWith("18px 18px 9999px"), `${name}: radio shape ${on.shape}`);
      await checkOn(on, `${name}: chosen radio button`);
      checkOff(await look(install.locator('input[type="radio"]:not(:checked)').first()), `${name}: radio button`);
      sameShape(await look(install.locator('input[type="checkbox"]').last()), `${name}: install checkbox`);
    }

    // Dropdowns: the same arrow at the same distance, and the text stops before it.
    const arrows = {};
    const readSelects = async (label, scope) => {
      const found = await scope.locator("select:not(.table-target-select):visible").evaluateAll((nodes) => nodes.map((node) => {
        const style = getComputedStyle(node);
        return { arrow: [style.appearance, style.backgroundImage.length, style.backgroundPosition, style.backgroundSize, style.backgroundRepeat, style.paddingRight].join(" | "), overflow: style.textOverflow };
      }));
      assert(found.length, `${label}: no dropdown`);
      for (const field of found) { arrows[field.arrow] = label; assert(field.overflow === "ellipsis", `${label}: a long value is not cut`); }
    };
    await open("/sync");
    await readSelects("Sync", page.locator("main"));
    await open("/settings");
    await readSelects("Settings", page.locator("#appearance"));
    await open("/discover");
    await readSelects("Discover", page.locator("main"));
    await open("/");
    await page.locator('[data-game-id="1"] h3').click();
    await page.getByRole("dialog").getByRole("tab", { name: "Compatibility", exact: true }).click();
    await readSelects("Game Detail", page.getByRole("dialog"));
    assert(Object.keys(arrows).length === 1, `Dropdown arrows differ: ${JSON.stringify(arrows)}`);
    const arrow = Object.keys(arrows)[0];
    assert(arrow.startsWith("none") && arrow.includes("calc(100% - 12px)") && arrow.endsWith("36px"), `Dropdown arrow: ${arrow}`);
    const images = [];
    for (const name of ["dark", "light"]) {
      await theme(name);
      images.push(await page.getByRole("dialog").locator("select:visible").first().evaluate((node) => getComputedStyle(node).backgroundImage));
    }
    assert(images[0] !== images[1], "Both themes use the same arrow color");
    await page.emulateMedia({ forcedColors: "active" });
    const native = await page.getByRole("dialog").locator("select:visible").first().evaluate((node) => `${getComputedStyle(node).appearance} ${getComputedStyle(node).backgroundImage}`);
    assert(native !== "none none" && native.endsWith(" none") && !native.startsWith("none"), `Forced colors dropdown: ${native}`);
    await page.emulateMedia({ forcedColors: "none" });

    return "Checkboxes, radio buttons and dropdown arrows look the same on every page, in both themes and with forced colors.";
  } finally {
    await page.emulateMedia({ forcedColors: "none" });
    await page.evaluate((entries) => {
      for (const [key, value] of entries) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(previousUrl);
    await page.reload();
  }
}
