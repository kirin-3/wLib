// SPDX-License-Identifier: GPL-3.0-or-later
// Import folder with a folder pattern: the empty field, the pattern from Settings, a pattern
// that cannot be read, a review with every kind of row, the imported values, copies with
// developer folders and a second scan, a dropped folder, a folder that is too large,
// controller and keyboard use and a large interface scale, in dark and light themes.
// Run against the Vite mock app with:
//   playwright-cli run-code --filename tests/import_folder_pattern_ui_check.js
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const keys = [
    'wlib-mock-games', 'wlib-mock-scan-games', 'wlib-mock-settings', 'wlib-mock-import-copy',
    'wlib-theme', 'wlib-library-view-state', 'wlib-interface-scale',
  ];
  const old = await page.evaluate(ks => ks.map(k => localStorage.getItem(k)), keys);
  const calls = [];
  const onConsole = msg => {
    const match = /Mocking call to (\w+)/.exec(msg.text());
    if (match) calls.push(match[1]);
  };
  page.on('console', onConsole);
  const library = '/home/k/Games';
  const pattern = '{creator}/{title}/{version}';

  const setUp = ({ theme = 'dark', games = [], scale = '', setting = pattern } = {}) => page.evaluate(v => {
    const set = (key, value) => value ? localStorage.setItem(key, value) : localStorage.removeItem(key);
    set('wlib-theme', v.theme);
    set('wlib-interface-scale', v.scale);
    set('wlib-mock-games', JSON.stringify(v.games));
    set('wlib-mock-settings', JSON.stringify({ catalog_enabled: true, library_folders: [v.library], library_folder: v.library, library_folder_pattern: v.setting }));
    set('wlib-mock-import-copy', JSON.stringify({ size_gb: 0.5 }));
    localStorage.removeItem('wlib-mock-scan-games');
    localStorage.removeItem('wlib-library-view-state');
  }, { theme, games, scale, setting, library });

  const open = async ({ reload = true } = {}) => {
    if (reload) {
      await page.goto(new URL('/#/', url).toString());
      await page.reload();
    }
    await page.getByRole('button', { name: 'More ways to add' }).click();
    await page.getByRole('menuitem', { name: 'Import folder' }).click();
    const dialog = page.getByRole('dialog', { name: 'Import folder' });
    await dialog.waitFor();
    return dialog;
  };
  const field = dialog => dialog.getByLabel('Folder pattern (optional)');
  const help = dialog => dialog.locator('[data-pattern-help]').innerText();
  const fromSettings = dialog => dialog.getByRole('button', { name: 'Use the pattern from Settings' });
  const scanButton = dialog => dialog.getByRole('button', { name: 'Scan', exact: true });
  const row = (dialog, path) => dialog.locator('li').filter({ hasText: path });
  const scans = () => calls.filter(name => name === 'scan_games_folder').length;
  const library_games = () => page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games') || '[]'));

  try {
    for (const theme of ['dark', 'light']) {
      // 1. Empty at the start; without a pattern nothing about it shows in the rows.
      await setUp({ theme });
      let dialog = await open();
      check(await field(dialog).inputValue() === '', 'The field starts empty');
      await dialog.getByLabel('Games folder').fill('/old');
      await scanButton(dialog).click();
      await dialog.getByText('Game files', { exact: true }).waitFor();
      check(await dialog.locator('[data-pattern-note], [data-scan-developer]').count() === 0, 'No pattern, no pattern texts');
      check(!/pattern/.test(await dialog.getByText(/Found 3/).innerText()), 'No count of fitting games');
      check(await dialog.getByRole('button', { name: 'Add 3 games' }).isEnabled(), 'All games start selected');

      // 2. The button fills the field, clears the old rows and does not scan.
      const before = scans();
      await fromSettings(dialog).click();
      await dialog.locator('li').first().waitFor({ state: 'detached' });
      check(await field(dialog).inputValue() === pattern, 'The pattern from Settings is filled in');
      check(await help(dialog) === 'Fits folders like Caribdis/Eternum/0.8', `Example: ${await help(dialog)}`);

      // 3. A pattern that cannot be read: the reason, and no scan with the button or Enter.
      await field(dialog).fill('{developer}/{title}');
      check(/^wLib does not know \{developer\}\./.test(await help(dialog)), `Refused: ${await help(dialog)}`);
      check(await field(dialog).getAttribute('aria-invalid') === 'true', 'The field is marked as wrong');
      check(await scanButton(dialog).isDisabled(), 'Scan is off');
      await field(dialog).press('Enter');
      check(scans() === before, 'Nothing was scanned');

      // 4. The review: developer, older version, a folder that does not fit.
      await field(dialog).fill(pattern);
      await field(dialog).press('Enter');
      await dialog.getByText('Game files', { exact: true }).waitFor();
      check(/3 of 4 fit the pattern/.test(await dialog.getByText(/Found 4/).innerText()), 'The count of fitting games');
      const newest = row(dialog, '/old/Caribdis/Eternum/0.8/');
      const older = row(dialog, '/old/Caribdis/Eternum/0.7/');
      const guessed = row(dialog, '/old/Quest-1.2/');
      check(/Eternum\s+v0\.8\s+by Caribdis/.test(await newest.innerText()), `Row: ${await newest.innerText()}`);
      check(await newest.getByRole('checkbox').isChecked(), 'The newest version is selected');
      check(!(await older.getByRole('checkbox').isChecked()), 'The older version is not selected');
      check(await older.locator('[data-pattern-note]').innerText() === 'Older version', 'The older version says so');
      check(await guessed.locator('[data-pattern-note]').innerText() === 'Does not fit the pattern', 'The guessed row says so');
      check(await guessed.locator('[data-scan-developer]').count() === 0, 'A guessed row has no developer');
      await older.getByRole('checkbox').check();
      check(await dialog.getByRole('button', { name: 'Add 4 games' }).isEnabled(), 'The older version can be selected');
      await older.getByRole('checkbox').uncheck();

      // 5. Copies keep their developer folders: both games are in a folder named "0.8".
      await dialog.getByRole('radio', { name: 'Copy to library folder' }).check();
      await dialog.getByText('3 games to copy, 1.5 GB. 500.0 GB free.').waitFor();
      check(await dialog.locator('[data-copy-problem]').count() === 0, 'No copy is blocked');
      await dialog.getByRole('button', { name: 'Add 3 games' }).click();
      await dialog.waitFor({ state: 'hidden' });
      const added = await library_games();
      const eternum = added.find(game => game.title === 'Eternum');
      check(eternum.developer === 'Caribdis' && eternum.version === '0.8', `Imported values: ${JSON.stringify(eternum)}`);
      check(!added.find(game => game.title === 'Quest').developer, 'The guessed game has no developer');
      await page.getByText('3 games copied.').waitFor({ timeout: 20000 });
      const paths = (await library_games()).map(game => game.exe_path).sort();
      check(JSON.stringify(paths) === JSON.stringify([
        `${library}/Caribdis/Eternum/0.8/Eternum.exe`, `${library}/Dev_ One/CelSector/0.8/CelSector.exe`, `${library}/Quest-1.2/Game.exe`,
      ]), `Copies: ${paths}`);

      // 6. A second scan knows the copies; the field is empty again.
      dialog = await open({ reload: false });
      check(await field(dialog).inputValue() === '', 'The field is empty at the next opening');
      await dialog.getByLabel('Games folder').fill('/old');
      await field(dialog).fill(pattern);
      await scanButton(dialog).click();
      await dialog.getByText('Game files', { exact: true }).waitFor();
      check(await dialog.locator('[data-copy-in-library]').count() === 3, 'Three rows say that a copy is in the library');
      check(await dialog.getByRole('button', { name: /^Add/ }).last().isDisabled(), 'Nothing starts selected');
      await dialog.getByRole('button', { name: 'Cancel' }).click();
    }

    // 7. A copy never goes into the folder of another game.
    await setUp({ games: [{ id: 1, title: 'Other', exe_path: `${library}/Caribdis/Eternum/Other.exe`, version: '1.0', f95_url: '' }] });
    let dialog = await open();
    await dialog.getByLabel('Games folder').fill('/old');
    await field(dialog).fill(pattern);
    await scanButton(dialog).click();
    await dialog.getByRole('radio', { name: 'Copy to library folder' }).check();
    const problem = row(dialog, '/old/Caribdis/Eternum/0.8/').locator('[data-copy-problem]');
    await problem.waitFor();
    check(await problem.innerText() === "The copy would go inside another game's folder. This game stays in place.", `Problem: ${await problem.innerText()}`);

    // 8. A setting that an import cannot read shows its reason.
    await setUp({ setting: '{creator}/{version}' });
    dialog = await open();
    await fromSettings(dialog).click();
    await dialog.getByText('The pattern needs {title}.').waitFor();

    // 9. A dropped folder is scanned with the typed pattern.
    await setUp();
    dialog = await open();
    await field(dialog).fill(pattern);
    await page.evaluate(() => window.__wlibMockNativeDrop([{ kind: 'folder', path: '/old' }]));
    await dialog.getByText(/Found 4/).waitFor();
    check(await dialog.getByLabel('Games folder').inputValue() === '/old', 'The dropped folder is filled in');

    // 10. Too many folders.
    await dialog.getByLabel('Games folder').fill('/games/huge');
    await scanButton(dialog).click();
    await dialog.locator('[data-scan-limit]').waitFor();

    // 11. Keyboard only, at 150% interface scale: nothing is cut off.
    await setUp({ scale: '150' });
    dialog = await open();
    await dialog.getByLabel('Games folder').fill('/old');
    await page.keyboard.press('Tab');
    await page.keyboard.press('Tab');
    await page.keyboard.press('Tab');
    check(await fromSettings(dialog).evaluate(el => el === document.activeElement), 'Tab reaches the button');
    await page.keyboard.press('Enter');
    await dialog.getByText(/^Fits folders like/).waitFor();
    await page.keyboard.press('Tab');
    check(await field(dialog).evaluate(el => el === document.activeElement), 'Tab reaches the field');
    await page.keyboard.press('Enter');
    await dialog.getByText(/Found 4/).waitFor();
    const fits = await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1
      && [...el.querySelectorAll('[data-import-pattern], [data-import-pattern] *')].every(item => item.scrollWidth <= item.clientWidth + 1 || getComputedStyle(item).display === 'inline' || item.matches('input')));
    check(fits, 'Nothing overflows sideways at 150%');

    // 12. A controller: the D-pad reaches the button and the field, and A presses the button.
    await setUp();
    dialog = await open();
    const dispatch = action => page.evaluate(async action => {
      const module = await import('/src/utils/controllerActions.ts');
      const modality = await import('/src/utils/inputModality.ts');
      modality.setInputModality('controller');
      module.dispatchController(action, () => {});
      window.dispatchEvent(new Event('wlib-controller-action'));
    }, action);
    await dialog.getByLabel('Games folder').focus();
    const at = async (target, what) => check(await target.evaluate(el => el === document.activeElement), `The D-pad does not reach ${what}`);
    await dispatch({ type: 'move', direction: 'down' });
    await at(field(dialog), 'the field');
    await dispatch({ type: 'move', direction: 'up' });
    await dispatch({ type: 'move', direction: 'right' });
    await dispatch({ type: 'move', direction: 'down' });
    await at(fromSettings(dialog), 'the button');
    await dispatch({ type: 'activate' });
    await dialog.getByText(/^Fits folders like/).waitFor();
  } finally {
    page.off('console', onConsole);
    await page.evaluate(({ ks, vals }) => {
      ks.forEach((k, i) => vals[i] === null ? localStorage.removeItem(k) : localStorage.setItem(k, vals[i]));
    }, { ks: keys, vals: old });
  }
  return 'ok';
}
