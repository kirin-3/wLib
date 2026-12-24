// SPDX-License-Identifier: GPL-3.0-or-later
// wLib that runs all day: the six frequencies of the automatic check, the
// "Start wLib when I log in" row and the news about a wLib release, in both
// themes, in a narrow window and in TV mode.
// Run against the Vite mock app with
// playwright-cli run-code --filename tests/all_day_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const viewport = page.viewportSize();
  const keys = ['wlib-mock-games', 'wlib-mock-settings', 'wlib-mock-login-entry', 'wlib-mock-platform', 'wlib-mock-app-version',
    'wlib-mock-app-release', 'wlib-mock-onboarding', 'wlib-mock-auto-check', 'wlib-theme', 'wlib-tv-mode'];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  const set = (key, value) => page.evaluate(([key, value]) => value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value), [key, value]);
  const settings = value => set('wlib-mock-settings', JSON.stringify({ catalog_enabled: true, whats_new_seen_version: '1.0.0', ...value }));
  const open = async path => { await page.goto(new URL(path, url).toString()); await page.reload(); };
  /** Text contrast against the nearest background, both read from the page. */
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
  const readable = async (locator, what) => { const ratio = await contrast(locator); check(ratio >= 4.5, `${what}: contrast is ${ratio.toFixed(2)}`); };
  let step = 'setup';
  try {
    await page.evaluate(() => { delete window.pywebview; });
    await set('wlib-mock-platform', 'linux'); await set('wlib-mock-app-version', '1.0.0'); await set('wlib-mock-app-release', null);
    await set('wlib-mock-onboarding', JSON.stringify({ status: 'done' }));
    await set('wlib-mock-login-entry', null); await set('wlib-tv-mode', null);
    await set('wlib-mock-games', JSON.stringify([{ id: 1, title: 'Fixture', exe_path: '/g/f.sh', version: '1.0', latest_version: '1.0', f95_url: 'https://f95zone.to/threads/1/' }]));

    for (const [name, size, tv] of [['wide', { width: 1280, height: 800 }, false], ['narrow', { width: 800, height: 600 }, false], ['TV', { width: 1280, height: 800 }, true]]) {
      for (const theme of ['dark', 'light']) {
        step = `frequency, ${name}, ${theme}`;
        await page.setViewportSize(size);
        await set('wlib-theme', theme); await set('wlib-tv-mode', tv ? 'on' : null);
        await settings({}); await set('wlib-mock-auto-check', null);
        await open('/#/updates');
        await page.getByText('Automatic check: every week').waitFor();
        await page.getByRole('button', { name: 'Update settings' }).click();
        const dialog = page.getByRole('dialog', { name: 'Update settings' });
        const group = dialog.getByRole('group', { name: 'Automatic checks' });
        const buttons = group.getByRole('button');
        check((await buttons.allInnerTexts()).map(text => text.trim()).join() === 'Every start,Daily,Weekly,Monthly,Catalog only,Off', `The choices are ${await buttons.allInnerTexts()}`);
        const [box, frame] = [await group.boundingBox(), await dialog.boundingBox()];
        check(frame.x >= 0 && frame.x + frame.width <= size.width, 'The dialog is wider than the window');
        for (const button of await buttons.all()) {
          const area = await button.boundingBox();
          check(area.x >= frame.x && area.x + area.width <= frame.x + frame.width && area.width > 20, 'A choice is cut off');
        }
        check(box.height > 0, 'The group is empty');
        for (const [label, text, hint] of [
          ['Every start', 'every start', 'once a day'], ['Daily', 'every day', 'stays open'], ['Monthly', 'every month', 'stays open'],
          ['Catalog only', 'catalog only', 'without asking the sites'],
          ['Off', 'off', 'only when you ask'], ['Weekly', 'every week', 'stays open'],
        ]) {
          await group.getByRole('button', { name: label, exact: true }).click();
          await page.waitForFunction(label => [...document.querySelectorAll('.freq-btn--active')].map(el => el.textContent.trim()).join() === label, label);
          check(await group.locator('[aria-pressed=true]').count() === 1, 'More than one choice is pressed');
          check((await dialog.locator('#update-frequency-hint').innerText()).includes(hint), `${label}: the hint is wrong`);
          await page.getByText(`Automatic check: ${text}`).waitFor({ state: 'attached' });
        }
        await readable(dialog.locator('#update-frequency-hint'), 'The hint');
        await readable(group.locator('[aria-pressed=true]'), 'The chosen frequency');
        await group.getByRole('button', { name: 'Daily', exact: true }).click();
        await dialog.getByRole('button', { name: 'Done' }).click();
        await page.reload();
        await page.getByText('Automatic check: every day').waitFor();

        step = `login row, ${name}, ${theme}`;
        await set('wlib-mock-login-entry', null);
        await open('/#/settings');
        const search = page.locator('#settings-search-desktop, #settings-search-mobile').filter({ visible: true }).first();
        await search.fill('autostart');
        const row = page.locator('[data-settings-row="advanced-login-entry"]');
        const toggle = page.getByRole('switch', { name: 'Start wLib when I log in' });
        await row.waitFor();
        check(await toggle.isEnabled() && !await toggle.isChecked(), 'The switch must be off and usable');
        const notes = row.getByTestId('login-entry-notes');
        check(/Closing the window can still quit wLib/.test(await notes.innerText()), 'The hint about closing is missing');
        await readable(notes.locator('p').first(), 'The hint about closing');
        await toggle.focus(); await page.keyboard.press('Space');
        await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-login-entry') || '{}').enabled === true);
        await row.getByText('Saved').waitFor();
        // Turned off outside wLib: the row follows when the window gets the focus.
        await set('wlib-mock-login-entry', JSON.stringify({ enabled: false, other_copy: true }));
        await page.evaluate(() => window.dispatchEvent(new Event('focus')));
        await row.getByText(/Another copy of wLib starts when you log in\. Turn this on/).waitFor();
        check(!await toggle.isChecked(), 'The switch must follow the system');
        const area = await row.boundingBox();
        check(area.x >= 0 && area.x + area.width <= size.width + 1, 'The row is wider than the window');
      }
    }

    step = 'reasons';
    await page.setViewportSize({ width: 1280, height: 800 }); await set('wlib-tv-mode', null);
    const toggle = page.getByRole('switch', { name: 'Start wLib when I log in' });
    for (const [state, extra, text] of [
      [{ reason: 'source' }, {}, /runs from source/], [{ reason: 'environment' }, {}, /WLIB_DATA_DIR/], [{ reason: 'path' }, {}, /character/],
      [{}, { tray_available: false }, /no system tray/],
    ]) {
      await set('wlib-mock-login-entry', JSON.stringify(state)); await settings(extra);
      await open('/#/settings');
      await page.locator('#settings-search-desktop').fill('log in');
      await page.getByTestId('login-entry-notes').getByText(text).waitFor();
      check(await toggle.isDisabled(), `${text}: the switch must be off`);
    }
    // An entry that exists can always be turned off.
    await set('wlib-mock-login-entry', JSON.stringify({ enabled: true, reason: 'environment' })); await settings({});
    await open('/#/settings');
    await page.locator('#settings-search-desktop').fill('log in');
    await toggle.waitFor({ state: 'attached' });
    await page.waitForFunction(() => document.querySelector('#settings-login-entry')?.checked);
    check(await toggle.isEnabled(), 'An entry that exists cannot be turned off');

    step = 'closing choice';
    await set('wlib-mock-login-entry', null); await settings({ close_behavior: 'tray' });
    await open('/#/settings');
    await page.locator('#settings-search-desktop').fill('log in');
    await toggle.waitFor({ state: 'attached' });
    await page.waitForFunction(() => document.querySelector('#settings-login-entry')?.disabled === false);
    check(!await page.getByTestId('login-entry-notes').count(), 'With "Always keep in the tray" there is nothing to warn about');

    step = 'a new wLib release';
    await open('/#/');
    const version = page.getByTestId('sidebar-app-version');
    await version.waitFor();
    await page.waitForTimeout(1200);
    check(!/1\.2\.0/.test(await version.textContent()), 'A release shows that nobody found');
    await set('wlib-mock-app-release', 'newer');
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('wlib-app-release', { detail: { version: '1.2.0' } })));
    await page.waitForFunction(() => document.querySelector('[data-testid="sidebar-app-version"]').textContent.includes('1.2.0'));
    // The tray opens the card by this address.
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('wlib-open-page', { detail: { path: '/updates#app-update' } })));
    await page.getByText(/1\.2\.0/).filter({ visible: true }).first().waitFor();
    await page.waitForURL(/#\/updates$/);
    return 'PASS: six frequencies, the login row with its reasons and the release news, wide, narrow and TV, dark and light';
  } catch (error) {
    throw Error(`${step}: ${error.message}`);
  } finally {
    await page.evaluate(([keys, old]) => keys.forEach((key, index) => old[index] === null ? localStorage.removeItem(key) : localStorage.setItem(key, old[index])), [keys, old]);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url);
  }
}
