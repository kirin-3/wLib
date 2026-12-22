// SPDX-License-Identifier: GPL-3.0-or-later
// Run in an isolated Vite browser: playwright-cli run-code --filename tests/settings_wording_ui_check.js
// Settings says what it does: folder tokens, install commands, units, one word per action, short placeholders.
async page => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const url = page.url(), viewport = page.viewportSize();
  const keys = ['wlib-mock-platform', 'wlib-mock-settings', 'wlib-mock-gamescope', 'wlib-mock-performance-tools', 'wlib-ui-motion', 'wlib-text-size'];
  const old = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  let step = 'setup';
  const open = async (settings, storage = {}) => {
    await page.evaluate(({ settings, storage, keys }) => {
      delete window.pywebview;
      for (const key of keys) localStorage.removeItem(key);
      const all = { 'wlib-mock-platform': 'linux', 'wlib-ui-motion': 'off', 'wlib-mock-settings': JSON.stringify(settings), ...storage };
      for (const [key, value] of Object.entries(all)) localStorage.setItem(key, value);
    }, { settings, storage, keys });
    await page.goto(new URL('/#/settings', url).toString()); await page.reload();
    await page.waitForFunction(() => document.querySelector('#settings-folder-pattern') && !document.querySelector('#settings-folder-pattern').matches(':disabled'));
  };
  const saved = key => page.evaluate(key => JSON.parse(localStorage.getItem('wlib-mock-settings') || '{}')[key], key);
  const group = id => page.locator(`#${id} .settings-group-toggle`);
  try {
    step = 'an unknown folder token is not saved';
    await open({ library_folder: '/games', library_folders: ['/games'], library_folder_pattern: '{title}/{version}' });
    const row = page.locator('[data-settings-row="library-downloads-static-2"]');
    const pattern = page.locator('#settings-folder-pattern');
    await pattern.fill('{Title}/{version}'); await pattern.blur();
    await row.getByRole('alert').filter({ hasText: 'Not saved. wLib does not know {Title}. Use only {creator}, {title}, {version} and {engine}.' }).waitFor();
    check(await pattern.inputValue() === '{Title}/{version}' && await pattern.getAttribute('aria-invalid') === 'true', 'The draft is lost or not marked');
    check(await row.getByRole('button', { name: 'Try again' }).count() === 0, 'Try again shows for text that must change first');
    check(await saved('library_folder_pattern') === '{title}/{version}', 'The bad pattern was saved');
    await pattern.fill('{engine}/{title}'); await pattern.blur();
    await row.getByText('Saved', { exact: true }).waitFor();
    check(await saved('library_folder_pattern') === '{engine}/{title}' && await pattern.getAttribute('aria-invalid') === null, 'The good pattern was not saved');

    step = 'an old pattern with an unknown token';
    await open({ library_folder: '/games', library_folders: ['/games'], library_folder_pattern: '{bad}/{title}', download_limit_kib: 700 });
    await row.getByText('wLib does not know {bad}, so new installs leave it out.').waitFor();
    check(await pattern.getAttribute('aria-invalid') === 'true' && !(await row.textContent()).includes('Not saved'), 'The old pattern shows as an unsaved edit');
    await pattern.focus(); await pattern.blur();
    await page.locator('#settings-detect-downloads').focus(); await page.keyboard.press('Space');
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-settings')).download_detection_enabled === false);
    check(await saved('library_folder_pattern') === '{bad}/{title}' && await row.getByRole('alert').count() === 0, 'The old pattern blocks another setting');

    step = 'units';
    const limit = page.locator('#settings-download-limit');
    check(await limit.inputValue() === '700', 'The limit field does not show the stored KiB/s');
    check((await page.getByTestId('settings-download-limit-size').textContent()).startsWith('0.7 MiB/s. 1024 KiB/s is 1 MiB/s'), 'The limit text has another unit');
    await limit.focus(); await limit.blur();
    await page.getByRole('link', { name: 'Library', exact: true }).click();
    await page.locator('#settings-folder-pattern').waitFor({ state: 'detached' });
    check(await saved('download_limit_kib') === 700, 'Opening and leaving the page changed the limit');
    check(await page.getByText('Could not save a setting').count() === 0, 'Leaving the page reports the old pattern as a failed save');
    await page.getByRole('link', { name: 'Settings', exact: true }).click();
    await limit.waitFor();
    check(!/\d (KB|MB|GB)\b/.test(await page.locator('.settings-sections').textContent()), 'The page still mixes MB with MiB');

    step = 'folder space';
    await page.getByText(/GiB free/).first().waitFor();
    await page.evaluate(() => { window.pywebview = { api: { list_library_folders: () => { throw new Error('fixture'); } } }; });
    await page.getByRole('link', { name: 'Library', exact: true }).click();
    await page.getByRole('link', { name: 'Settings', exact: true }).click();
    await page.getByText('Free space unknown').first().waitFor();
    await page.evaluate(() => { delete window.pywebview; });

    step = 'install commands';
    await open({});
    await group('performance').click();
    const mangohud = page.getByTestId('settings-install-mangohud');
    check((await page.getByTestId('settings-install-gamemode').textContent()).includes('sudo pacman -S gamemode'), 'GameMode has no install command');
    check((await mangohud.textContent()).includes('sudo pacman -S mangohud'), 'MangoHud has no install command');
    const again = mangohud.getByRole('button', { name: 'Check again' });
    await again.focus(); await page.keyboard.press('Enter');
    await mangohud.getByText('MangoHud was not found.').waitFor();
    check(await again.evaluate(el => el === document.activeElement), 'Check again lost the focus');
    await page.evaluate(() => localStorage.setItem('wlib-mock-performance-tools', 'mangohud'));
    await page.keyboard.press('Enter');
    await mangohud.waitFor({ state: 'detached' });
    await page.waitForFunction(() => document.activeElement?.id === 'settings-mangohud' && !document.activeElement.disabled);
    check(await page.getByTestId('settings-install-gamemode').count() === 1, 'The GameMode command went away too');

    step = 'one word per action';
    const text = await page.locator('.settings-sections').textContent();
    for (const word of ['Recheck', 'Check now', 'Purge', 'RPGMaker']) check(!text.includes(word), `"${word}" is still on the page`);
    await page.getByRole('button', { name: 'Delete cached covers' }).click();
    await page.getByRole('dialog', { name: 'Delete cached covers?' }).getByRole('button', { name: 'Cancel' }).click();

    step = 'Animations is a switch';
    const motion = page.getByRole('switch', { name: 'Animations' });
    check(!await motion.isChecked(), 'The switch does not show the stored "off"');
    await motion.focus(); await page.keyboard.press('Space');
    check(await page.evaluate(() => localStorage.getItem('wlib-ui-motion')) === 'on' && await page.evaluate(() => !document.documentElement.classList.contains('motion-off')), 'The switch does not turn animations on');
    await page.keyboard.press('Space');
    check(await page.evaluate(() => localStorage.getItem('wlib-ui-motion')) === 'off', 'The switch does not store "off"');

    step = 'launch command variables';
    const search = page.locator('#settings-search-desktop, #settings-search-mobile').filter({ visible: true });
    const variables = page.locator('#launch-commands [data-testid="launch-command-variables"]');
    check(!await variables.evaluate(el => el.open), 'Variables start open');
    for (const query of ['WLIB_PLAY_SECONDS', '%game_dir%']) {
      await search.fill(query);
      await page.waitForFunction(() => document.querySelector('#launch-commands details')?.open);
      check(await page.locator('#settings-pre_launch_command').isVisible() && await variables.isVisible(), `${query} does not find the launch commands`);
    }
    await search.fill('');

    step = 'Steam account and Esc';
    check((await page.locator('#steam-account option').allTextContents()).join() === 'Mock Player (123456),7891011', 'The accounts do not show the name or the number');
    check((await page.locator('#keyboard-shortcuts').textContent()).includes('Close a window or menu, or go back'), 'The shortcut list does not say that Esc goes back');

    step = 'placeholders fit';
    for (const width of [1280, 800]) {
      await page.setViewportSize({ width, height: 800 });
      await open({}, { 'wlib-mock-gamescope': 'installed' });
      await page.getByRole('button', { name: 'Extra large', exact: true }).click();
      const closed = page.locator('.settings-group-toggle[aria-expanded=false]');
      while (await closed.count()) await closed.first().click();
      await page.locator('#settings-proton-runner').selectOption({ label: 'Custom path…' });
      const cut = await page.evaluate(() => [...document.querySelectorAll('.settings-page input[placeholder]')].filter(el => el.getClientRects().length).filter(el => {
        const style = getComputedStyle(el), pen = document.createElement('canvas').getContext('2d');
        pen.font = style.font;
        return pen.measureText(el.placeholder).width > el.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
      }).map(el => el.placeholder));
      check(!cut.length, `Cut off at ${width} px: ${cut.join(', ')}`);
    }
    return 'PASS: folder tokens, units, free space, install commands, one word per action, Animations switch, variables, Steam account, placeholders';
  } catch (error) { throw new Error(`${step}: ${error}`);
  } finally {
    await page.evaluate(({ old }) => { delete window.pywebview; for (const [key, value] of old) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value); }, { old });
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url);
  }
}
