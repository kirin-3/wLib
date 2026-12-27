// SPDX-License-Identifier: GPL-3.0-or-later
// Runner options of RPG Maker MV and MZ games (scripts at start and the NW.js
// version) in Game Detail, the NW.js dialog and the Settings row, mock UI.
// Run with: playwright-cli run-code --filename tests/runner_options_ui_check.js
// Screenshots go to the folder in localStorage key "wlib-check-shots" when set.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const previous = await page.evaluate(() => Object.entries(localStorage));
  const viewport = page.viewportSize();
  const shots = await page.evaluate(() => localStorage.getItem('wlib-check-shots') || '');
  const url = page.url();
  const errors = [];
  const onError = error => errors.push(String(error));
  page.on('pageerror', onError);
  page.setDefaultTimeout(8000);
  const goto = route => page.goto(new URL(`/#${route}`, url).toString());
  const RUNNER = { available: true, path: '/home/me/.local/bin/rpgmaker-linux', source: 'local-bin', configured_path: '', error: '' };
  const games = [
    { id: 1, title: 'MV Game', exe_path: '/g/mv/Game.exe', engine: 'RPGM', launch_mode: 'auto' },
    { id: 2, title: 'MZ Game', exe_path: '/g/mz/Game.exe', engine: 'RPGM', launch_mode: 'auto' },
    { id: 3, title: 'Ace Game', exe_path: '/g/ace/Game.exe', engine: 'RPGM', launch_mode: 'auto' },
    { id: 4, title: 'Two versions', exe_path: '/g/two/mv/Game.exe', engine: 'RPGM', launch_mode: 'wine_proton' },
    { id: 5, title: 'Own arguments', exe_path: '/g/args/mz/Game.exe', engine: 'RPGM', launch_mode: 'auto', runner_scripts: 'cheat_menu',
      command_line_args: '%command% --useoriginalgamepackagejson --nwjsversion 0.90.0' },
  ];
  const targets = [{ id: 41, game_id: 4, label: 'Old', version: '0.1', kind: 'version', exe_path: '/g/two-old/mv/Game.exe', install_root: '/g/two-old', launch_mode: 'rpgmaker_linux', sort_order: 0 }];
  const dialog = page.getByRole('dialog').filter({ has: page.locator('#game-detail-title') });
  const nwjs = page.getByTestId('nwjs-dialog');
  const group = dialog.getByTestId('runner-options');
  const scripts = group.getByTestId('runner-scripts-select');
  const list = group.getByTestId('runner-scripts-list');
  const version = group.getByTestId('nwjs-version-select');
  const box = name => list.getByRole('checkbox', { name });
  const stored = (id, field) => page.evaluate(([id, field]) => JSON.parse(localStorage.getItem('wlib-mock-games')).find(game => game.id === id)[field], [id, field]);
  const until = async (read, wanted, what) => {
    for (let i = 0; i < 40; i++) { if (await read() === wanted) return; await page.waitForTimeout(50); }
    throw Error(`${what}: expected ${wanted}, got ${await read()}`);
  };
  const shot = async (target, name) => { if (shots) await target.screenshot({ path: `${shots}/${name}.png` }); };
  const setup = async ({ platform = 'linux', runner = true, settings = {}, items = {}, theme = 'dark' } = {}) => {
    await page.evaluate(([games, targets, platform, settings, items, theme]) => {
      const shots = localStorage.getItem('wlib-check-shots');
      delete window.pywebview;
      localStorage.clear();
      if (shots) localStorage.setItem('wlib-check-shots', shots);
      localStorage.setItem('wlib-mock-games', JSON.stringify(games));
      localStorage.setItem('wlib-mock-launch-targets', JSON.stringify(targets));
      localStorage.setItem('wlib-mock-settings', JSON.stringify(settings));
      localStorage.setItem('wlib-mock-platform', platform);
      localStorage.setItem('wlib-library-view-state', JSON.stringify({ layoutMode: 'list' }));
      localStorage.setItem('wlib-theme', theme);
      for (const [key, value] of Object.entries(items)) localStorage.setItem(key, value);
    }, [games, targets, platform, { ...(runner ? { rpgmaker_linux_runner_status: RUNNER } : {}), ...settings }, items, theme]);
    await goto('/'); await page.reload();
  };
  const open = async title => {
    await page.getByRole('row', { name: title, exact: true }).press('Enter');
    await dialog.getByRole('tab', { name: 'Compatibility', exact: true }).click();
  };
  const close = async () => {
    await dialog.getByRole('button', { name: 'Close', exact: true }).click();
    await dialog.waitFor({ state: 'hidden' });
  };
  const absent = async why => { await page.waitForTimeout(500); check(!await group.count(), why); };
  try {
    await page.setViewportSize({ width: 1440, height: 900 });

    // The runner is there: the default names its scripts and its version, and F10 is explained.
    await setup({ settings: { rpgmaker_runner_scripts: 'cheat_menu,save_slots' } });
    await open('MV Game');
    await group.getByTestId('runner-options-f10').waitFor();
    check((await group.getByTestId('runner-options-f10').innerText()).includes('F10'), 'The F10 line');
    check(await scripts.isEnabled() && await version.isEnabled(), 'Usable with the runner');
    check((await scripts.locator('option').first().innerText()) === 'Default (Cheat menu, 500 save slots)', `Default option: ${await scripts.locator('option').first().innerText()}`);
    check((await version.locator('option').first().innerText()) === 'Default (0.112.0, the newest installed)', 'The default names its version');
    check(!await list.count(), 'No checkboxes while the game follows the default');

    // An own choice starts with the default's scripts, saves at once and can be empty.
    await scripts.selectOption('own');
    await until(() => stored(1, 'runner_scripts'), 'cheat_menu,save_slots', 'Own choice starts with the default');
    check(await box('Cheat menu').isChecked() && !await box('Text hooker').isChecked(), 'Boxes follow the choice');
    await box('Text hooker').check();
    await until(() => stored(1, 'runner_scripts'), 'cheat_menu,text_hooker,save_slots', 'A box saves');
    await shot(group, 'runner-own-dark');
    for (const name of ['Cheat menu', 'Text hooker', '500 save slots']) await box(name).uncheck();
    await until(() => stored(1, 'runner_scripts'), 'none', 'All off is stored as none');
    check(await scripts.inputValue() === 'own', 'An empty own choice is still an own choice');
    await scripts.selectOption('');
    await until(() => stored(1, 'runner_scripts'), '', 'Back to the default');

    // Keyboard: the space key turns a script on, and the focus stays.
    await scripts.selectOption('own');
    await box('Message skip').focus();
    await page.keyboard.press('Space');
    await until(() => stored(1, 'runner_scripts'), 'cheat_menu,message_skip,save_slots', 'Space turns a script on');
    check(await box('Message skip').evaluate(element => element === document.activeElement), 'The focus stays on the box');

    // A failed save goes back, says why and can be tried again.
    await page.evaluate(() => { window.pywebview = { api: { update_game: () => ({ success: false, mock: true, error: 'database is locked' }) } }; });
    await box('Text hooker').click();
    await group.getByText('Not saved. Another task is using the wLib database.').waitFor().catch(async () => { throw Error(`Save error: ${await group.innerText()}`); });
    check(!await box('Text hooker').isChecked(), 'A failed change goes back');
    await page.evaluate(() => { delete window.pywebview; });
    await group.getByRole('button', { name: /Try again/ }).click();
    await until(() => stored(1, 'runner_scripts'), 'cheat_menu,message_skip,text_hooker,save_slots', 'Try again saves');
    await close();

    // MZ: no 500 save slots, also not in the default.
    await open('MZ Game');
    await group.waitFor();
    check((await scripts.locator('option').first().innerText()) === 'Default (Cheat menu)', 'The MZ default leaves out 500 save slots');
    await scripts.selectOption('own');
    await list.waitFor();
    check(await list.getByRole('checkbox').count() === 4 && !await box('500 save slots').count(), 'MZ does not offer 500 save slots');

    // The dialog: list, download with progress, and the version becomes the game's choice.
    await group.getByTestId('nwjs-manage').click();
    await nwjs.getByText('the only one cannot be removed').waitFor();
    check(await nwjs.getByRole('button', { name: 'Remove NW.js 0.112.0' }).isDisabled(), 'The only version cannot be removed');
    await nwjs.getByTestId('nwjs-show-list').click();
    const available = nwjs.getByTestId('nwjs-available-list');
    await available.waitFor();
    check(await available.getByText('Installed', { exact: true }).count() === 1, 'An installed version has no Download');
    await shot(nwjs, 'nwjs-dialog-dark');
    await page.evaluate(() => localStorage.setItem('wlib-mock-nwjs', 'slow'));
    await available.getByRole('button', { name: 'Download NW.js 0.90.0' }).click();
    await nwjs.getByText('Downloading NW.js 0.90.0… 40 %').waitFor();
    check(await nwjs.getByRole('progressbar').getAttribute('aria-valuenow') === '40', 'The progress bar');
    await nwjs.getByTestId('nwjs-cancel').click();
    await nwjs.getByTestId('nwjs-job').waitFor({ state: 'hidden' });
    check(await nwjs.evaluate(element => element.contains(document.activeElement)), 'The focus stays in the dialog after Cancel');
    check(await stored(2, 'nwjs_version') === undefined, 'Cancel changes no choice');
    await page.evaluate(() => localStorage.setItem('wlib-mock-nwjs', 'fail'));
    await available.getByRole('button', { name: 'Download NW.js 0.90.0' }).click();
    await nwjs.getByRole('alert').getByText('damaged').waitFor();
    await page.evaluate(() => localStorage.removeItem('wlib-mock-nwjs'));
    await available.getByRole('button', { name: 'Download NW.js 0.90.0' }).click();
    // Close while it runs: the line on the tab goes on.
    await nwjs.getByRole('button', { name: 'Close', exact: true }).click();
    await group.getByText(/Downloading NW\.js 0\.90\.0/).waitFor();
    await until(() => stored(2, 'nwjs_version'), '0.90.0', 'The download becomes the choice');
    await until(() => version.inputValue(), '0.90.0', 'The select shows the new choice');
    check(await stored(1, 'nwjs_version') !== '0.90.0', 'Other games keep their version');

    // Remove: refused while a game runs; the confirmation has the size and the games.
    await group.getByTestId('nwjs-manage').click();
    await page.evaluate(() => localStorage.setItem('wlib-mock-nwjs', 'running'));
    const removeButton = nwjs.getByRole('button', { name: 'Remove NW.js 0.90.0' });
    await removeButton.click();
    const question = page.getByRole('dialog', { name: 'Remove NW.js 0.90.0?' }).or(page.getByRole('alertdialog', { name: 'Remove NW.js 0.90.0?' }));
    await question.getByText('Frees 324.2 MB. 1 game chose it and goes back to the default version.').waitFor();
    await question.getByRole('button', { name: 'Remove', exact: true }).click();
    await page.getByText('A game is running. Close it, then try again.').first().waitFor();
    await page.evaluate(() => localStorage.removeItem('wlib-mock-nwjs'));
    await removeButton.click();
    await question.getByRole('button', { name: 'Remove', exact: true }).click();
    await removeButton.waitFor({ state: 'hidden' });
    check(await nwjs.evaluate(element => element.contains(document.activeElement)), 'The focus stays in the dialog after Remove');
    await until(() => stored(2, 'nwjs_version'), '', 'The game goes back to the default');
    await page.keyboard.press('Escape');
    await nwjs.waitFor({ state: 'hidden' });
    check(await dialog.isVisible(), 'Escape closes only the versions');
    await until(() => version.inputValue(), '', 'The select shows the default');
    await close();

    // Other RPG Maker games show nothing.
    await open('Ace Game');
    await absent('No runner options for a VX Ace game');
    await close();

    // Only another version uses the runner: usable.
    await open('Two versions');
    await group.getByTestId('runner-options-f10').waitFor();
    check(await scripts.isEnabled(), 'Usable when only another version uses the runner');
    await close();

    // The launch arguments win.
    await open('Own arguments');
    await group.getByTestId('runner-own-package').waitFor();
    await group.getByTestId('nwjs-own-version').waitFor();
    await close();

    // A game that starts with Wine: greyed out, and usable again after a change of the mode.
    await open('MV Game');
    await dialog.locator('#detail-runtime').selectOption('wine_proton');
    await group.getByTestId('runner-options-reason').getByText('starts without it').waitFor();
    check(await scripts.isDisabled() && await version.isDisabled() && await group.getByTestId('nwjs-manage').isDisabled(), 'Greyed out with Wine');
    check(await box('Cheat menu').isDisabled() && await box('Cheat menu').isChecked(), 'The choice stays');
    check(!await group.getByTestId('runner-options-f10').count(), 'No F10 line without the runner');
    await shot(group, 'runner-wine-dark');
    await dialog.locator('#detail-runtime').selectOption('rpgmaker_linux');
    await group.getByTestId('runner-options-f10').waitFor();
    check(await scripts.isEnabled(), 'Usable after the change');
    await close();

    // Without the runner: greyed out, with the way to the install row.
    await setup({ runner: false, items: { 'wlib-mock-games': JSON.stringify([{ ...games[0], runner_scripts: 'cheat_menu', nwjs_version: '0.90.0' }]) } });
    await open('MV Game');
    await group.getByTestId('runner-options-reason').getByText('not installed').waitFor();
    check(await scripts.isDisabled() && await group.getByTestId('nwjs-manage').isDisabled(), 'Greyed out without the runner');
    check(await scripts.inputValue() === 'own' && await version.inputValue() === '0.90.0', 'The saved choices stay');
    await group.getByRole('button', { name: 'Install it in Settings' }).click();
    const row = page.locator('[data-settings-row="rpgmaker-runner-scripts"]');
    await row.waitFor();

    // Settings: greyed out, then usable after the install without a reload.
    const settingBox = id => row.getByTestId(`runner-script-${id}`);
    await row.getByTestId('runner-scripts-reason').waitFor();
    check(await settingBox('cheat_menu').isDisabled(), 'Settings are greyed out without the runner');
    check((await row.innerText()).includes('MV games only'), '500 save slots says MV only');
    await shot(row, 'settings-missing-dark');
    await page.locator('[data-rpgm-runner-install]').getByRole('button', { name: 'Install runner' }).click();
    await page.waitForFunction(() => !document.querySelector('[data-testid="runner-script-cheat_menu"]').disabled, null, { timeout: 15000 });
    check(!await row.getByTestId('runner-scripts-reason').count(), 'The reason goes away');
    const setting = () => page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-settings')).rpgmaker_runner_scripts);
    await settingBox('cheat_menu').check();
    await until(setting, 'cheat_menu', 'The default saves');
    await settingBox('cheat_menu').uncheck();
    await until(setting, 'none', 'The last one off is stored as none');
    await page.evaluate(() => localStorage.setItem('wlib-mock-save-settings-fail', 'rpgmaker_runner_scripts'));
    await settingBox('message_skip').click();
    await row.getByText('Not saved. Another task is using the wLib database.').waitFor();
    check(!await settingBox('message_skip').isChecked(), 'A failed default goes back');
    await page.evaluate(() => localStorage.removeItem('wlib-mock-save-settings-fail'));
    await row.getByRole('button', { name: /Try again/ }).click();
    await until(setting, 'message_skip', 'Try again saves the default');

    // A chosen version that is gone, a script that the runner lacks, and no connection.
    await setup({ theme: 'light', items: {
      'wlib-mock-games': JSON.stringify([{ ...games[1], runner_scripts: 'cheat_menu', nwjs_version: '0.72.0' }]),
      'wlib-mock-runner-scripts-missing': 'text_hooker', 'wlib-mock-nwjs': 'offline' } });
    await open('MZ Game');
    await group.getByTestId('nwjs-missing-note').getByText('0.72.0 is not installed').waitFor();
    check((await version.locator('option:checked').innerText()) === '0.72.0 (not installed)', 'The missing version shows as not installed');
    check(await box('Text hooker').isDisabled() && (await list.innerText()).includes('Not in the installed runner.'), 'A missing script shows as unavailable');
    await shot(group, 'runner-missing-light');
    await group.getByTestId('nwjs-manage').click();
    await nwjs.getByTestId('nwjs-show-list').click();
    await nwjs.getByTestId('nwjs-list-error').waitFor();
    check(await nwjs.getByRole('button', { name: 'Try again' }).isVisible(), 'Offline offers Try again');
    await shot(nwjs, 'nwjs-offline-light');
    await page.evaluate(() => localStorage.removeItem('wlib-mock-nwjs'));
    await nwjs.getByRole('button', { name: 'Try again' }).click();
    await available.waitFor();
    await nwjs.getByTestId('nwjs-missing').getByRole('button', { name: 'Download 0.72.0' }).click();
    await nwjs.getByTestId('nwjs-missing').waitFor({ state: 'hidden' });
    await nwjs.getByTestId('nwjs-installed-list').getByText('0.72.0').waitFor();
    await nwjs.getByRole('button', { name: 'Close', exact: true }).click();
    await group.getByTestId('nwjs-missing-note').waitFor({ state: 'hidden' });
    await close();

    // The smallest window: nothing is cut off at the side, and the dialog scrolls inside.
    await page.setViewportSize({ width: 800, height: 600 });
    await open('MZ Game');
    await group.scrollIntoViewIfNeeded();
    const wide = await group.evaluate(element => [...element.querySelectorAll('*')].filter(child => child.getBoundingClientRect().right > element.getBoundingClientRect().right + 1).length);
    check(wide === 0, `${wide} elements are wider than the group`);
    await shot(group, 'runner-small-light');
    await group.getByTestId('nwjs-manage').click();
    await nwjs.getByTestId('nwjs-show-list').click();
    await available.waitFor();
    const frame = await nwjs.boundingBox();
    check(frame && frame.y >= 0 && frame.y + frame.height <= 600 && frame.x >= 0 && frame.x + frame.width <= 800, `The dialog fits: ${JSON.stringify(frame)}`);
    check(await nwjs.getByRole('button', { name: 'Close', exact: true }).isVisible(), 'Close stays in view');
    await shot(nwjs, 'nwjs-small-light');
    await nwjs.getByRole('button', { name: 'Close', exact: true }).click();
    await close();

    // Controller: A turns a script on, and B closes only the versions.
    await setup({ items: { 'wlib-tv-mode': 'on', 'wlib-mock-games': JSON.stringify([{ ...games[1], runner_scripts: 'cheat_menu' }]) } });
    const controller = (type, direction) => page.evaluate(async ({ type, direction }) => {
      const loaded = performance.getEntriesByType('resource').map(entry => entry.name).filter(name => /\/src\/utils\/controllerActions\.ts/.test(name)).at(-1);
      (await import(loaded ?? '/src/utils/controllerActions.ts')).dispatchController({ type, direction }, () => {});
    }, { type, direction });
    await open('MZ Game');
    await box('Cheat menu').focus();
    await controller('direction', 'down').catch(() => {});
    await box('Message skip').focus();
    await controller('activate');
    await until(() => stored(2, 'runner_scripts'), 'cheat_menu,message_skip', 'A turns a script on');
    await group.getByTestId('nwjs-manage').focus();
    await controller('activate');
    await nwjs.waitFor();
    await controller('back');
    await nwjs.waitFor({ state: 'hidden' });
    check(await dialog.isVisible(), 'B closes only the versions');
    await close();

    // Windows shows neither the group nor the row.
    await setup({ platform: 'windows' });
    await open('MV Game');
    await absent('No runner options on Windows');
    await goto('/settings#tools'); await page.reload();
    await page.locator('#tools').waitFor();
    check(!await page.locator('[data-settings-row="rpgmaker-runner-scripts"]').count(), 'No Settings row on Windows');

    check(!errors.length, `Page errors: ${errors.join('; ')}`);
    return 'PASS: every state of the group, saving, a failed save, keyboard, controller, MZ without 500 save slots, launch arguments, download, cancel, remove, offline, Settings after the install, light and dark, 800 × 600, Windows';
  } finally {
    page.off('pageerror', onError);
    page.setDefaultTimeout(30000);
    await page.evaluate(items => { delete window.pywebview; localStorage.clear(); for (const [key, value] of items) localStorage.setItem(key, value); }, previous);
    if (viewport) await page.setViewportSize(viewport);
    await page.reload();
  }
}
