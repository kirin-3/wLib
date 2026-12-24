// SPDX-License-Identifier: GPL-3.0-or-later
// "Catalog only" in Updates → Update settings: with the game catalog on and
// off, by mouse, keyboard and controller, in both themes, in a narrow window,
// in TV mode and at a large interface scale.
// Run against the Vite mock app with
// playwright-cli run-code --filename tests/catalog_only_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const viewport = page.viewportSize();
  const keys = ['wlib-mock-games', 'wlib-mock-settings', 'wlib-mock-platform', 'wlib-mock-onboarding', 'wlib-mock-auto-check', 'wlib-theme', 'wlib-tv-mode', 'wlib-ui-scale'];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  const set = (key, value) => page.evaluate(([key, value]) => value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value), [key, value]);
  const dialog = page.getByRole('dialog', { name: 'Update settings' });
  const group = dialog.getByRole('group', { name: 'Automatic checks' });
  const choice = name => group.getByRole('button', { name, exact: true });
  const note = dialog.locator('#update-frequency-catalog');
  const chosen = () => page.evaluate(() => localStorage.getItem('wlib-mock-auto-check'));
  const open = async (catalog, frequency) => {
    await set('wlib-mock-settings', JSON.stringify({ catalog_enabled: catalog, whats_new_seen_version: '1.0.0' }));
    await set('wlib-mock-auto-check', frequency);
    await page.goto(new URL('/#/updates', url).toString()); await page.reload();
    await page.getByText(/^Automatic check: /).waitFor();
    await page.getByRole('button', { name: 'Update settings' }).click();
    await dialog.waitFor();
  };
  const contrast = locator => locator.evaluate(element => {
    const paint = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
    const over = (color, base) => {
      paint.clearRect(0, 0, 1, 1);
      paint.fillStyle = `rgb(${base.join(',')})`; paint.fillRect(0, 0, 1, 1);
      paint.fillStyle = color; paint.fillRect(0, 0, 1, 1);
      return [...paint.getImageData(0, 0, 1, 1).data].slice(0, 3);
    };
    const parents = [];
    for (let node = element; node; node = node.parentElement) parents.unshift(getComputedStyle(node).backgroundColor);
    const back = parents.reduce((base, color) => over(color, base), [255, 255, 255]);
    const light = rgb => { const [r, g, b] = rgb.map(c => (c /= 255) <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4); return r * 0.2126 + g * 0.7152 + b * 0.0722; };
    const [a, b] = [light(over(getComputedStyle(element).color, back)), light(back)];
    return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  });
  /** Nothing is cut off, and the texts can be read. */
  const fits = async (size, what) => {
    const rows = new Set(await group.getByRole('button').evaluateAll(all => all.map(el => Math.round(el.getBoundingClientRect().top))));
    check(rows.size === 1, `${what}: the choices are on ${rows.size} lines`);
    const frame = await dialog.boundingBox();
    check(frame.x >= 0 && frame.y >= 0 && frame.x + frame.width <= size.width + 1 && frame.y + frame.height <= size.height + 1, `${what}: the dialog leaves the window`);
    for (const button of await group.getByRole('button').all()) {
      const area = await button.boundingBox();
      check(area.width > 20 && area.x >= frame.x && area.x + area.width <= frame.x + frame.width, `${what}: a choice is cut off`);
    }
    for (const text of [dialog.locator('#update-frequency-hint'), note]) {
      if (!await text.count()) continue;
      const ratio = await contrast(text);
      check(ratio >= 4.5, `${what}: contrast is ${ratio.toFixed(2)}`);
      check(await text.evaluate(el => el.scrollWidth <= el.clientWidth + 1), `${what}: a text is cut off`);
    }
  };
  let step = 'setup';
  try {
    await page.evaluate(() => { delete window.pywebview; });
    await set('wlib-mock-platform', 'linux');
    await set('wlib-mock-onboarding', JSON.stringify({ status: 'done' }));
    await set('wlib-mock-games', JSON.stringify([{ id: 1, title: 'Fixture', exe_path: '/g/f.sh', version: '1.0', latest_version: '1.0', f95_url: 'https://f95zone.to/threads/1/' }]));

    for (const [name, size, tv, scale] of [
      ['wide', { width: 1280, height: 800 }, false, null], ['narrow', { width: 800, height: 600 }, false, null],
      ['TV', { width: 1280, height: 800 }, true, null], ['large scale', { width: 1280, height: 800 }, false, '1.5'],
    ]) {
      for (const theme of ['dark', 'light']) {
        await page.setViewportSize(size);
        await set('wlib-theme', theme); await set('wlib-tv-mode', tv ? 'on' : null); await set('wlib-ui-scale', scale);

        step = `catalog on, ${name}, ${theme}`;
        await open(true, 'weekly');
        check(await choice('Catalog only').isEnabled() && !await note.count(), 'With the catalog on it must be free to choose');
        await choice('Catalog only').click();
        await page.waitForFunction(() => localStorage.getItem('wlib-mock-auto-check') === 'catalog');
        check(await choice('Catalog only').getAttribute('aria-pressed') === 'true', 'It does not show as chosen');
        const hint = await dialog.locator('#update-frequency-hint').innerText();
        check(/downloads, without asking the sites/.test(hint) && /some hours behind/.test(hint), `The hint is: ${hint}`);
        await fits(size, step);
        await page.keyboard.press('Escape');
        await dialog.waitFor({ state: 'hidden' });
        await page.getByText('Automatic check: catalog only').waitFor();
        check(await page.evaluate(() => document.activeElement?.textContent.trim()) === 'Update settings', 'The focus did not return');

        step = `catalog off, ${name}, ${theme}`;
        await open(false, 'weekly');
        await note.waitFor();
        check(await choice('Catalog only').isDisabled(), 'Without the catalog it must not be free to choose');
        check(/needs the game catalog, which is off/.test(await note.innerText()), 'The reason is missing');
        check((await group.getAttribute('aria-describedby')).includes('update-frequency-catalog'), 'A screen reader does not get the reason');
        await choice('Catalog only').click({ force: true });
        check(await chosen() === 'weekly', 'The disabled choice was saved');
        await fits(size, step);

        step = `catalog off and chosen, ${name}, ${theme}`;
        await open(false, 'catalog');
        await note.waitFor();
        check(await choice('Catalog only').getAttribute('aria-pressed') === 'true', 'The synced choice is not shown');
        check(/finds no updates by itself/.test(await note.innerText()), 'The note is missing');
        await fits(size, step);
        await choice('Daily').click();
        await page.waitForFunction(() => localStorage.getItem('wlib-mock-auto-check') === 'daily');
        check(await choice('Catalog only').isDisabled(), 'After another choice it must not be free to choose');
      }
    }

    step = 'keyboard';
    await page.setViewportSize({ width: 1280, height: 800 });
    await set('wlib-ui-scale', null); await set('wlib-tv-mode', null);
    await open(true, 'monthly');
    await choice('Monthly').focus();
    await page.keyboard.press('Tab');
    check(await choice('Catalog only').evaluate(el => el === document.activeElement), 'Tab does not reach it');
    await page.keyboard.press('Space');
    await page.waitForFunction(() => localStorage.getItem('wlib-mock-auto-check') === 'catalog');
    await open(false, 'monthly');
    await note.waitFor();
    await choice('Monthly').focus();
    await page.keyboard.press('Tab');
    check(await choice('Off').evaluate(el => el === document.activeElement), 'Tab must pass a disabled choice');

    step = 'controller';
    await set('wlib-tv-mode', 'on');
    for (const [catalog, target, saved] of [[true, 'Catalog only', 'catalog'], [false, 'Off', 'off']]) {
      await open(catalog, 'monthly');
      if (!catalog) await note.waitFor();
      await page.waitForFunction(() => performance.now() > 650);
      await choice('Monthly').focus();
      await page.evaluate(() => {
        const pad = { mapping: 'standard', axes: [], buttons: Array.from({ length: 16 }, () => ({ pressed: false })) };
        window.testPad = pad;
        Object.defineProperty(navigator, 'getGamepads', { configurable: true, value: () => [pad] });
        window.dispatchEvent(new CustomEvent('wlib-controller-presence', { detail: { present: true } }));
        window.dispatchEvent(new Event('gamepadconnected'));
      });
      const press = index => page.evaluate(async index => {
        const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
        await frame();
        window.testPad.buttons[index].pressed = true; await frame(); await frame();
        window.testPad.buttons[index].pressed = false; await frame(); await frame();
      }, index);
      await press(15);
      check(await choice(target).evaluate(el => el === document.activeElement), `The controller does not reach ${target}: ${await page.evaluate(() => document.activeElement?.textContent.trim())}`);
      await press(0);
      await page.waitForFunction(saved => localStorage.getItem('wlib-mock-auto-check') === saved, saved);
      await press(1);
      await dialog.waitFor({ state: 'hidden' });
    }

    step = 'search';
    await set('wlib-tv-mode', null);
    await page.goto(new URL('/#/settings', url).toString()); await page.reload();
    await page.getByRole('searchbox', { name: 'Search settings' }).fill('catalog only');
    await page.getByText('Automatic update checks').filter({ visible: true }).first().waitFor();
    return 'PASS: Catalog only with the catalog on, off, and off with the choice set; mouse, keyboard, controller; wide, narrow, TV, large scale; dark and light';
  } catch (error) {
    throw Error(`${step}: ${error.message}`);
  } finally {
    await page.evaluate(([keys, old]) => keys.forEach((key, index) => old[index] === null ? localStorage.removeItem(key) : localStorage.setItem(key, old[index])), [keys, old]);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url);
  }
}
