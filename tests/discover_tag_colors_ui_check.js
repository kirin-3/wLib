// SPDX-License-Identifier: GPL-3.0-or-later
// Tag colors in Discover: the filter pills and the preview show them, and the
// color picker opens by pointer, keyboard and controller, in both themes.
// Run against the Vite mock app with
// playwright-cli run-code --filename tests/discover_tag_colors_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const HIDDEN = 'wlib-mock-discover-hidden';
  const keys = ['wlib-mock-games', 'wlib-mock-settings', 'discover.view', HIDDEN, 'wlib-theme', 'wlib-library-view-state'];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  const viewport = page.viewportSize();
  const errors = [];
  const onError = error => errors.push(error.message);
  page.on('pageerror', onError);
  const pane = page.locator('#discover-filter-tag-list');
  const pill = name => pane.locator(`[data-tag="${name}"]`);
  const colorOf = locator => locator.evaluate(node => node.closest('[data-tag-color]')?.dataset.tagColor ?? '');
  const waitColor = async (locator, color, message) => {
    for (let i = 0; i < 40; i++) { if (await colorOf(locator) === color) return; await page.waitForTimeout(50); }
    throw Error(`${message}: "${await colorOf(locator)}", expected "${color}"`);
  };
  const picker = page.getByRole('menu', { name: /^Color for / });
  const choose = async name => {
    await picker.getByRole('menuitemradio', { name: new RegExp(`${name}$`) }).click();
    await picker.waitFor({ state: 'hidden' });
  };
  const stored = () => page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-settings') || '{}').tag_colors ?? {});
  const focused = locator => locator.evaluate(node => node === document.activeElement);
  const waitFocus = async (locator, message) => {
    for (let i = 0; i < 40; i++) { if (await focused(locator)) return; await page.waitForTimeout(50); }
    throw Error(message);
  };
  const dispatch = action => page.evaluate(async action => {
    const url = '/src/utils/controllerActions.ts';
    (await import(url)).dispatchController(action, () => { window.__backCalled = true; });
  }, action);
  const contrast = locator => locator.evaluate(node => {
    const context = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
    const light = color => {
      context.clearRect(0, 0, 1, 1); context.fillStyle = color; context.fillRect(0, 0, 1, 1);
      return [...context.getImageData(0, 0, 1, 1).data].slice(0, 3).map(v => v / 255).map(v => v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4)
        .reduce((sum, v, i) => sum + v * [.2126, .7152, .0722][i], 0);
    };
    const box = node.closest('[data-tag-color]');
    const [text, ground] = [light(getComputedStyle(node).color), light(getComputedStyle(box).backgroundColor)];
    return (Math.max(text, ground) + .05) / (Math.min(text, ground) + .05);
  });
  const open = async path => {
    await page.goto(new URL(path, url).toString()); await page.reload();
  };
  const openDiscover = async () => {
    await open('/#/discover');
    await page.locator('.discover-count').filter({ hasText: /games?/ }).waitFor();
    await showAllTags();
  };
  const showAllTags = async () => {
    await pane.locator('[data-tag]').first().waitFor();
    const more = page.locator('.discover-tags-more[aria-expanded="false"]');
    if (await more.count()) await more.click();
  };

  try {
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.evaluate(([hidden]) => {
      localStorage.removeItem('discover.view'); localStorage.removeItem('wlib-library-view-state'); localStorage.removeItem('wlib-mock-settings');
      localStorage.setItem('wlib-theme', 'dark');
      localStorage.setItem('wlib-mock-games', JSON.stringify([{ id: 1, title: 'Aurora', exe_path: '/games/aurora/game.exe', version: '1.0', engine: 'Unity', tags: 'Sand-Box, Fantasy' }]));
      localStorage.setItem(hidden, JSON.stringify({ games: [], developers: [], tags: ['cheating'] }));
    }, [HIDDEN]);
    await openDiscover();

    // A tag that no library game has: right-click, Red, at once in Discover and stored.
    const plain = pill('netorare');
    check(await colorOf(plain) === '', 'The tag starts without a color');
    await plain.click({ button: 'right' });
    await picker.waitFor();
    await choose('Red');
    await waitColor(plain, 'red', 'The pill after a choice');
    await waitFocus(plain, 'Focus goes back to the pill');
    check((await stored())['netorare'] === 'red', `Stored colors: ${JSON.stringify(await stored())}`);
    check(await plain.locator('.filter-pill-dot').count() === 1, 'An unchosen pill shows the color as a dot');

    // A click works as before; chosen and excluded stay marked.
    const wrapper = plain.locator('xpath=..');
    await plain.click();
    check(await wrapper.getAttribute('data-filter-state') === 'include' && await plain.getAttribute('aria-pressed') === 'true', 'A click includes the tag');
    check(await contrast(plain) >= 4.5, 'An included colored pill is readable');
    await plain.click({ button: 'right' });
    await picker.waitFor();
    await page.keyboard.press('Escape');
    await picker.waitFor({ state: 'hidden' });
    check(await wrapper.getAttribute('data-filter-state') === 'include', 'The picker does not change the filter');
    await plain.click();
    await plain.click({ modifiers: ['Alt'] });
    check(await wrapper.getAttribute('data-filter-state') === 'exclude' && await colorOf(plain) === 'red', 'Alt+click excludes the tag');
    const danger = await wrapper.evaluate(node => {
      const probe = document.createElement('i'); probe.style.color = 'var(--danger-text)'; node.append(probe);
      const same = getComputedStyle(probe).color === getComputedStyle(node).color; probe.remove(); return same;
    });
    check(danger, 'An excluded pill keeps the look of an excluded tag');
    await plain.click({ modifiers: ['Alt'] });

    // A hidden tag keeps its hidden look and has no picker.
    const hidden = pill('cheating');
    await hidden.waitFor();
    await page.evaluate(async () => { const url = '/src/utils/tagColors.ts'; await (await import(url)).setTagColor('cheating', 'green'); });
    check(await colorOf(hidden) === '', 'A hidden tag shows no color');
    await hidden.focus();
    await page.keyboard.press('Shift+F10');
    await hidden.dispatchEvent('contextmenu');
    await page.waitForTimeout(150);
    check(await picker.count() === 0, 'A hidden tag has no color picker');

    // Keyboard, then the controller's Menu button. Escape changes nothing.
    await plain.focus();
    await page.keyboard.press('Shift+F10');
    await picker.waitFor();
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-checked') === 'true');
    await page.keyboard.press('Escape');
    await picker.waitFor({ state: 'hidden' });
    await waitFocus(plain, 'Escape gives focus back to the pill');
    check(await colorOf(plain) === 'red', 'Escape changes no color');
    await dispatch({ type: 'menu' });
    await picker.waitFor();
    await page.waitForFunction(() => document.activeElement?.getAttribute('role') === 'menuitemradio');
    await dispatch({ type: 'move', direction: 'right' });
    await dispatch({ type: 'activate' });
    await picker.waitFor({ state: 'hidden' });
    await waitColor(plain, 'orange', 'The controller choice');

    // The preview: a card with a colored tag, "Set color…" and the open preview after a choice.
    await plain.click();
    await page.locator('[data-discover-key]').first().waitFor();
    await page.waitForTimeout(300);
    await page.locator('[data-discover-key]').first().click();
    const preview = page.getByRole('dialog').filter({ has: page.locator('#discover-game-title') });
    const tags = preview.locator('[data-discover-tag]');
    const tag = tags.filter({ hasText: /^netorare$/ });
    await tag.waitFor();
    await waitColor(tag, 'orange', 'The tag in the preview');
    check(await contrast(tag) >= 4.5, 'A colored preview tag is readable');
    const menu = page.getByRole('menu', { name: 'Actions for netorare' });
    await tag.click({ button: 'right' });
    await menu.getByRole('menuitem', { name: 'Set color…' }).click();
    await picker.waitFor();
    await choose('Blue');
    await waitColor(tag, 'blue', 'The open preview after a choice');
    await waitFocus(tag, 'Focus goes back to the preview tag');
    for (const press of [() => page.keyboard.press('Shift+F10'), () => dispatch({ type: 'menu' })]) {
      await press();
      await menu.waitFor();
      await menu.getByRole('menuitem', { name: 'Set color…' }).focus();
      await page.keyboard.press('Enter');
      await picker.waitFor();
      await page.waitForFunction(() => document.activeElement?.getAttribute('role') === 'menuitemradio');
      await page.keyboard.press('Escape');
      await picker.waitFor({ state: 'hidden' });
      check(await preview.isVisible(), 'Escape closes only the picker');
      await waitFocus(tag, 'Escape gives focus back to the preview tag');
    }
    check(await preview.locator('.discover-tag--dlsite[data-tag-color]').count() === 0, 'DLsite genres stay plain');
    for (const theme of ['dark', 'light']) {
      await page.evaluate(async theme => { const url = '/src/utils/themePreference.ts'; const mod = await import(url); mod.setThemePreference(theme); }, theme);
      await page.waitForTimeout(250);
      check(await contrast(tag) >= 4.5, `Preview tag contrast in ${theme}: ${await contrast(tag)}`);
      await page.screenshot({ path: `.playwright-cli/discover-colors-preview-${theme}.png` });
    }
    await page.keyboard.press('Escape');
    await preview.waitFor({ state: 'hidden' });
    await waitColor(plain, 'blue', 'The pill after a choice in the preview');
    for (const theme of ['dark', 'light']) {
      await page.evaluate(async theme => { const url = '/src/utils/themePreference.ts'; (await import(url)).setThemePreference(theme); }, theme);
      await page.waitForTimeout(250);
      check(await contrast(plain) >= 4.5, `Included pill contrast in ${theme}: ${await contrast(plain)}`);
      await page.screenshot({ path: `.playwright-cli/discover-colors-filter-${theme}.png` });
    }

    // The Library shows a color that was set here, also in another spelling.
    const shared = pill('sandbox');
    await shared.focus();
    await page.keyboard.press('Shift+F10');
    await picker.waitFor();
    await choose('Green');
    await waitColor(shared, 'green', 'A tag of a library game');
    await page.evaluate(() => { location.hash = '#/'; });
    // The tags are in the page once the filters pane has opened.
    await page.locator('[data-game-id]').first().waitFor();
    await page.getByRole('button', { name: 'Filters', exact: true }).click();
    const libraryTag = page.locator('.tag-pill[data-tag="Sand-Box"]').first();
    await libraryTag.waitFor();
    await waitColor(libraryTag, 'green', 'The Library after a change in Discover');

    // The narrow window's filter drawer is a dialog of its own.
    await page.setViewportSize({ width: 800, height: 800 });
    await open('/#/discover');
    await page.getByRole('button', { name: /^Filters/ }).first().click();
    await showAllTags();
    await pill('sandbox').focus();
    await page.keyboard.press('Shift+F10');
    await picker.waitFor();
    await choose('No color');
    await waitColor(pill('sandbox'), '', 'The drawer after "No color"');
    check(!errors.length, `Page errors: ${errors.join('; ')}`);
    return 'PASS: Discover shows tag colors and opens the picker by pointer, keyboard and controller';
  } finally {
    page.off('pageerror', onError);
    await page.evaluate(([keys, old]) => keys.forEach((key, i) => old[i] === null ? localStorage.removeItem(key) : localStorage.setItem(key, old[i])), [keys, old]);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url); await page.reload();
  }
}
