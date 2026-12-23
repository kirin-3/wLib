// SPDX-License-Identifier: GPL-3.0-or-later
// Discover card actions menu: right-click and Shift+F10, items per game,
// copy, wishlist with Undo, Escape, scroll, controller Menu and B, the
// interface scale, and the preview's own Wishlist with Undo. Run against the
// Vite mock app with playwright-cli run-code --filename tests/discover_menu_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const keys = ['wlib-mock-games', 'wlib-interface-scale', 'wlib-mock-discover-hidden'];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  const viewport = page.viewportSize();
  const stubs = await page.addInitScript(() => {
    window.__copied = []; window.__opened = [];
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async text => { window.__copied.push(text); } } });
  });
  const menu = page.getByRole('menu', { name: /^Actions for / });
  const itemsOf = () => menu.getByRole('menuitem').allInnerTexts().then(items => items.map(item => item.trim()));
  // The hide items (discover_hidden_ui_check.js) come last for every card.
  const hideItems = ['Hide this game', 'Hide developer'];
  const plain = items => items.map(item => item.replace(/ “.*”$/, ''));
  const focusedItem = () => page.evaluate(() => document.activeElement?.getAttribute('role') === 'menuitem' ? document.activeElement.textContent.trim() : '');
  const dispatch = type => page.evaluate(async type => {
    const url = '/src/utils/controllerActions.ts'; // by URL: the resource timing buffer can be full in Vite dev
    (await import(url)).dispatchController({ type }, () => { window.__backCalled = true; });
  }, type);
  // The key of a shown card whose spoken label matches the test.
  const cardKey = test => page.evaluate(source => {
    const match = new Function('label', `return ${source}`);
    return [...document.querySelectorAll('[data-discover-key]')].find(el => match(el.getAttribute('aria-label') || ''))?.dataset.discoverKey ?? '';
  }, test);
  const card = key => page.locator(`[data-discover-key="${key}"]`);
  // Scroll the card into view first: a scroll closes the menu, and Playwright
  // scrolls before it clicks.
  const rightClick = async key => {
    await card(key).evaluate(el => el.scrollIntoView({ block: 'center' }));
    await page.waitForTimeout(150);
    await card(key).click({ button: 'right' });
    await menu.waitFor();
  };
  const openDiscover = async () => {
    await page.goto(new URL('/#/discover', url).toString()); await page.reload();
    await page.locator('[data-discover-key]').first().waitFor();
  };
  try {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.evaluate(() => { localStorage.setItem('wlib-mock-games', '[]'); localStorage.removeItem('wlib-interface-scale'); localStorage.removeItem('wlib-mock-discover-hidden'); });
    await openDiscover();

    // F95 and LC game: right-click opens at the pointer with every item.
    const both = await cardKey(`/F95Zone/.test(label) && /LewdCorner/.test(label) && !/Wishlist|In library|On your wishlist/.test(label)`);
    check(both, 'No F95+LC card on screen');
    const bothBox = await card(both).boundingBox();
    await page.mouse.click(bothBox.x + 30, bothBox.y + 30, { button: 'right' });
    await menu.waitFor();
    const menuBox = await menu.boundingBox();
    // At the pointer, moved only as far as needed to stay 8 px inside the window.
    const { width, height } = page.viewportSize();
    const expectX = Math.max(8, Math.min(bothBox.x + 30, width - menuBox.width - 8));
    const expectY = Math.max(8, Math.min(bothBox.y + 30, height - menuBox.height - 8));
    check(Math.abs(menuBox.x - expectX) < 2 && Math.abs(menuBox.y - expectY) < 2, `Menu opens at the pointer: ${JSON.stringify({ bothBox, menuBox })}`);
    check(JSON.stringify(plain(await itemsOf())) === JSON.stringify(['Preview', 'Add to wishlist', 'Open F95 thread', 'Copy F95 thread link', 'Open LC thread', 'Copy LC thread link', ...hideItems]), `F95+LC items: ${await itemsOf()}`);
    check(await focusedItem() === 'Preview', 'Preview is focused on open');
    await menu.getByRole('menuitem', { name: 'Copy F95 thread link' }).click();
    await page.getByText('Link copied.', { exact: true }).last().waitFor();
    const f95Copied = (await page.evaluate(() => window.__copied))[0];
    check(/^https:\/\/f95zone\.to\/threads\/\d+\/$/.test(f95Copied), `F95 copy URL: ${f95Copied}`);
    check(await menu.count() === 0, 'Menu closes after copy');
    check(await card(both).evaluate(el => document.activeElement === el), 'Focus returns to the card after copy');

    // Escape closes and returns focus.
    await card(both).focus(); await page.keyboard.press('Shift+F10');
    await menu.waitFor();
    check(await focusedItem() === 'Preview', 'Shift+F10 focuses Preview');
    const keyMenuBox = await menu.boundingBox(), cardBox = await card(both).boundingBox();
    check(Math.abs(keyMenuBox.y - (cardBox.y + cardBox.height)) < 2 || keyMenuBox.y + keyMenuBox.height <= 800, 'Keyboard menu opens under the card or stays inside');
    await page.keyboard.press('ArrowDown');
    check(await focusedItem() === 'Add to wishlist', 'ArrowDown moves to the next item');
    await page.keyboard.press('Escape');
    check(await menu.count() === 0, 'Escape closes the menu');
    check(await card(both).evaluate(el => document.activeElement === el), 'Escape returns focus to the card');

    // Scroll closes.
    await card(both).focus(); await page.keyboard.press('ContextMenu');
    await menu.waitFor();
    await page.evaluate(() => { const scroller = document.querySelector('[data-discover-key]').closest('.overflow-y-auto'); scroller.scrollBy(0, 40); });
    await menu.waitFor({ state: 'detached' });

    // Game with no thread.
    const bare = await cardKey(`!/F95Zone|LewdCorner/.test(label) && !/Wishlist|In library|On your wishlist/.test(label)`);
    check(bare, 'No card without a thread on screen');
    await rightClick(bare);
    check(JSON.stringify(plain(await itemsOf())) === JSON.stringify(['Preview', 'Add to wishlist', ...hideItems]), `No-thread items: ${await itemsOf()}`);
    check(await menu.locator('[role="separator"]').count() === 2, 'No-thread menu has the title and the hide separator');
    await page.keyboard.press('Escape');

    // Add to wishlist, then Undo.
    await rightClick(both);
    await menu.getByRole('menuitem', { name: 'Add to wishlist' }).click();
    await page.getByText(/is on your wishlist\.$/).last().waitFor();
    await page.waitForFunction(key => /On your wishlist/.test(document.querySelector(`[data-discover-key="${key}"]`)?.getAttribute('aria-label') || ''), both);
    await rightClick(both);
    check(JSON.stringify((await itemsOf()).slice(0, 2)) === JSON.stringify(['Preview', 'Open in library']), `Wishlisted items: ${await itemsOf()}`);
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: 'Undo', exact: true }).last().click();
    await page.waitForFunction(key => !/On your wishlist/.test(document.querySelector(`[data-discover-key="${key}"]`)?.getAttribute('aria-label') || ''), both);

    // Preview from the menu.
    await rightClick(both);
    await menu.getByRole('menuitem', { name: 'Preview' }).click();
    const preview = page.getByRole('dialog');
    await preview.getByRole('button', { name: 'Add to wishlist' }).waitFor();
    // The preview's own Wishlist and Undo still work (shared composable).
    await preview.getByRole('button', { name: 'Add to wishlist' }).click();
    await preview.getByRole('button', { name: 'Add to wishlist' }).waitFor({ state: 'detached' });
    await page.getByRole('button', { name: 'Undo', exact: true }).last().click();
    await preview.getByRole('button', { name: 'Add to wishlist' }).waitFor();
    await page.keyboard.press('Escape');
    await preview.waitFor({ state: 'detached' });

    // Controller: Menu opens with Preview focused, B closes.
    await card(both).focus();
    await dispatch('menu');
    await menu.waitFor();
    check(await focusedItem() === 'Preview', 'Controller Menu focuses Preview');
    await dispatch('back');
    check(await menu.count() === 0, 'Controller B closes the menu');
    check(await card(both).evaluate(el => document.activeElement === el), 'Controller B returns focus to the card');
    check(!(await page.evaluate(() => window.__backCalled)), 'Controller B did not go back a page');

    // The menu stays inside the window at 80% and 130%, near the right and bottom edges.
    for (const scale of ['80', '130']) {
      await page.evaluate(scale => localStorage.setItem('wlib-interface-scale', scale), scale);
      await openDiscover();
      const point = await page.evaluate(() => {
        const cards = [...document.querySelectorAll('[data-discover-key]')].map(el => el.getBoundingClientRect()).filter(r => r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth);
        const r = cards.sort((a, b) => (b.right + b.bottom) - (a.right + a.bottom))[0];
        return { x: Math.min(r.right, innerWidth) - 6, y: Math.min(r.bottom, innerHeight) - 6 };
      });
      await page.mouse.click(point.x, point.y, { button: 'right' });
      await menu.waitFor();
      const inside = await menu.evaluate(el => { const r = el.getBoundingClientRect(); return r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight; });
      check(inside, `Menu stays inside the window at ${scale}%`);
      await page.keyboard.press('Escape');
    }
    return 'PASS: Discover card menu';
  } finally {
    // An init script runs on every later load of this page: remove it for the next check.
    await stubs.dispose();
    await page.evaluate(([keys, old]) => keys.forEach((key, i) => old[i] === null ? localStorage.removeItem(key) : localStorage.setItem(key, old[i])), [keys, old]);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url);
    await page.reload();
  }
}
