// SPDX-License-Identifier: GPL-3.0-or-later
// Import folder with "Copy to library folder": keep in place, copy with progress, a taken
// name, too little space, no library folder, a second scan, keyboard use and a large
// interface scale, in dark and light themes.
// Run against the Vite mock app with:
//   playwright-cli run-code --filename tests/import_folder_copy_ui_check.js
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const keys = [
    'wlib-mock-games', 'wlib-mock-scan-games', 'wlib-mock-settings', 'wlib-mock-import-copy',
    'wlib-theme', 'wlib-library-view-state', 'wlib-interface-scale',
  ];
  const old = await page.evaluate(ks => ks.map(k => localStorage.getItem(k)), keys);
  const game = (id, title, exe_path) => ({ id, title, exe_path, version: '1.0', f95_url: '' });
  const library = '/home/k/Games';

  const setUp = ({ theme = 'dark', games = [], folders = [library, '/mnt/hdd/Games'], sizes = null, scale = '' } = {}) => page.evaluate(v => {
    const set = (key, value) => value ? localStorage.setItem(key, value) : localStorage.removeItem(key);
    set('wlib-theme', v.theme);
    set('wlib-interface-scale', v.scale);
    set('wlib-mock-games', JSON.stringify(v.games));
    set('wlib-mock-scan-games', JSON.stringify([
      { title: 'Alpha', version: '0.1', engine: 'RPGM', exe_path: '/old/Alpha-0.1/build/Game.exe' },
      { title: 'Beta', version: '0.2', engine: 'Unity', exe_path: '/old/Beta-0.2/Beta.exe' },
      { title: 'Gamma', version: '', engine: '', exe_path: '/old/Gamma/Gamma.exe' },
    ]));
    set('wlib-mock-settings', JSON.stringify({ catalog_enabled: true, library_folders: v.folders, library_folder: v.folders[0] ?? '' }));
    set('wlib-mock-import-copy', v.sizes && JSON.stringify(v.sizes));
    localStorage.removeItem('wlib-library-view-state');
  }, { theme, games, folders, sizes, scale });

  const openAndScan = async ({ reload = true } = {}) => {
    if (reload) {
      await page.goto(new URL('/#/', url).toString());
      await page.reload();
    }
    await page.getByRole('button', { name: 'More ways to add' }).click();
    await page.getByRole('menuitem', { name: 'Import folder' }).click();
    const dialog = page.getByRole('dialog', { name: 'Import folder' });
    await dialog.waitFor();
    await dialog.getByLabel('Games folder').fill('/old');
    await dialog.getByRole('button', { name: 'Scan', exact: true }).click();
    await dialog.getByText('Game files', { exact: true }).waitFor();
    return dialog;
  };
  const paths = () => page.evaluate(() => Object.fromEntries(JSON.parse(localStorage.getItem('wlib-mock-games') || '[]').map(g => [g.title, g.exe_path])));
  const keep = dialog => dialog.getByRole('radio', { name: 'Keep in place' });
  const copy = dialog => dialog.getByRole('radio', { name: 'Copy to library folder' });
  const space = dialog => dialog.locator('[data-copy-space]');

  try {
    // 1. Keep in place is the default and copies nothing.
    await setUp();
    let dialog = await openAndScan();
    check(await keep(dialog).isChecked(), 'Keep in place starts selected');
    check(await space(dialog).count() === 0, 'No space line without a copy');
    await dialog.getByRole('button', { name: 'Add 3 games' }).click();
    await dialog.waitFor({ state: 'hidden' });
    check((await paths()).Beta === '/old/Beta-0.2/Beta.exe', 'The game stays in place');
    check(await page.getByRole('region', { name: 'Game moves' }).count() === 0, 'No queue without a copy');

    // 2. Copy with a taken name: the row says so, and the others are copied.
    await setUp({ theme: 'light', games: [game(1, 'Older Gamma', `${library}/Gamma/Old.exe`)], sizes: { size_gb: 1 } });
    dialog = await openAndScan();
    await copy(dialog).check();
    check(await dialog.getByLabel('Library folder', { exact: true }).inputValue() === library, 'The default library folder is preselected');
    await dialog.locator('[data-copy-problem]').waitFor();
    const note = await dialog.locator('li').filter({ hasText: 'Gamma' }).locator('[data-copy-problem]').innerText();
    check(note === 'The target folder already exists. This game stays in place.', `Taken name: ${note}`);
    check(await space(dialog).innerText() === '2 games to copy, 2.0 GB. 500.0 GB free.', `Space line: ${await space(dialog).innerText()}`);
    await dialog.getByRole('button', { name: 'Add 3 games' }).click();
    await dialog.waitFor({ state: 'hidden' });
    const panel = page.getByRole('region', { name: 'Game moves' });
    await panel.waitFor();
    check(/^Copying 1 of 2/.test(await panel.innerText()), `Panel: ${await panel.innerText()}`);
    await page.getByText(/^Copying \d+%$/).first().waitFor();
    check(await page.getByText('Waiting', { exact: true }).count() >= 1, 'The second game waits');
    await page.getByText('2 games copied.').waitFor({ timeout: 20000 });
    const after = await paths();
    check(after.Alpha === `${library}/Alpha-0.1/build/Game.exe`, `Alpha points at the copy: ${after.Alpha}`);
    check(after.Beta === `${library}/Beta-0.2/Beta.exe`, `Beta points at the copy: ${after.Beta}`);
    check(after.Gamma === '/old/Gamma/Gamma.exe', `Gamma stays in place: ${after.Gamma}`);

    // 3. A second scan knows the copies.
    dialog = await openAndScan({ reload: false });
    check(await dialog.locator('[data-copy-in-library]').count() === 2, 'Two rows say that a copy is in the library');
    check(await dialog.getByRole('button', { name: /^Add/ }).last().isDisabled(), 'Copied games start unselected');
    const alpha = dialog.locator('li').filter({ hasText: 'Alpha' }).getByRole('checkbox');
    check(await alpha.isEnabled() && !(await alpha.isChecked()), 'A copied game can still be selected');
    check(await keep(dialog).isChecked(), 'The choice starts at Keep in place again');

    // 4. Too little space stops the import until the user changes something.
    await setUp({ sizes: { size_gb: 40, free_gb: 100 } });
    dialog = await openAndScan();
    await copy(dialog).check();
    const add = dialog.getByRole('button', { name: /^Add \d games?$/ });
    await dialog.getByText(/Not enough free space: the copies need 120\.0 GB, and 100\.0 GB is free\./).waitFor();
    check(await add.isDisabled(), 'Too little space: the import is off');
    await dialog.locator('li').filter({ hasText: 'Gamma' }).getByRole('checkbox').uncheck();
    check(await add.isEnabled(), 'Fewer games fit');
    await dialog.locator('li').filter({ hasText: 'Gamma' }).getByRole('checkbox').check();
    await keep(dialog).check();
    check(await add.isEnabled(), 'Keep in place needs no space');

    // 5. No library folder: only Keep in place, with a link to the setting.
    await setUp({ folders: [] });
    dialog = await openAndScan();
    check(await copy(dialog).isDisabled(), 'No library folder: copy is off');
    check(/Add a library folder first/.test(await dialog.locator('[data-copy-no-folder]').innerText()), 'The missing setting is named');
    check((await dialog.getByRole('link', { name: 'Open library settings' }).getAttribute('href')).endsWith('/settings#library'), 'Link to the library settings');

    // 6. Keyboard only, at 150% interface scale: nothing is cut off.
    await setUp({ scale: '150' });
    dialog = await openAndScan();
    await keep(dialog).focus();
    // The app's own arrow keys move the focus; Space picks the choice.
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('Space');
    check(await copy(dialog).isChecked(), 'The choice works with the keyboard');
    await space(dialog).waitFor();
    await page.keyboard.press('Tab');
    check(await dialog.getByLabel('Library folder', { exact: true }).evaluate(el => el === document.activeElement), 'Tab reaches the folder list');
    const fits = await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1 && [...el.querySelectorAll('.file-choice *')].every(item => item.scrollWidth <= item.clientWidth + 1 || getComputedStyle(item).display === 'inline' || item.matches('.sr-only')));
    check(fits, 'Nothing overflows sideways at 150%');
  } finally {
    await page.evaluate(({ ks, vals }) => {
      ks.forEach((k, i) => vals[i] === null ? localStorage.removeItem(k) : localStorage.setItem(k, vals[i]));
    }, { ks: keys, vals: old });
  }
  return 'ok';
}
