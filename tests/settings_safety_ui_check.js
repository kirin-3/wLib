// SPDX-License-Identifier: GPL-3.0-or-later
// Run in an isolated Vite browser: playwright-cli run-code --filename tests/settings_safety_ui_check.js
// Settings asks before large changes, says what happens, gives a true Undo, and lets a failed save run again.
async page => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const url = page.url();
  const keys = ['wlib-mock-platform', 'wlib-mock-settings', 'wlib-mock-games', 'wlib-mock-steam-mode', 'wlib-mock-steam-shortcuts', 'wlib-mock-steam-unmarked', 'wlib-ui-motion', 'wlib-theme'];
  const old = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  let step = 'setup';
  const store = key => page.evaluate(key => localStorage.getItem(key), key);
  const boxes = async () => JSON.parse(await store('wlib-mock-games')).map(game => !!game.sandbox_enabled).join();
  const dialog = page.locator('[aria-modal="true"]');
  const inDialog = name => dialog.getByRole('button', { name, exact: true });
  const expectDialog = async (...parts) => {
    await dialog.waitFor();
    const text = await dialog.textContent();
    for (const part of parts) check(text.includes(part), `The question does not say "${part}": ${text}`);
    await page.waitForFunction(() => document.activeElement?.textContent?.trim() === 'Cancel');
  };
  try {
    await page.evaluate(() => {
      delete window.pywebview;
      const game = (id, sandbox_enabled) => ({ id, title: `Game ${id}`, sandbox_enabled, exe_path: '/g', tags: '' });
      localStorage.setItem('wlib-ui-motion', 'off');
      localStorage.setItem('wlib-mock-platform', 'linux');
      localStorage.setItem('wlib-mock-settings', '{}');
      localStorage.setItem('wlib-mock-games', JSON.stringify([game(1, true), game(2, false), game(3, true), game(4, false), game(5, false)]));
      localStorage.setItem('wlib-mock-steam-mode', 'all-installed');
      localStorage.setItem('wlib-mock-steam-shortcuts', '3');
      localStorage.setItem('wlib-mock-steam-unmarked', '2');
    });
    await page.goto(new URL('/#/settings', url).toString()); await page.reload();
    await page.locator('#sandbox .settings-group-toggle').click();

    step = 'disable the sandbox for all games';
    await page.getByRole('button', { name: 'Disable for all games' }).click();
    await expectDialog('off for 2 games', 'without isolation', 'replaces the choice');
    check(await inDialog('Disable for all games').evaluate(el => el.classList.contains('ui-danger-btn')), 'Disable is not a danger button');
    await inDialog('Cancel').click(); await dialog.waitFor({ state: 'detached' });
    check(await boxes() === 'true,false,true,false,false', 'Cancel changed games');
    await page.getByRole('button', { name: 'Disable for all games' }).click();
    await inDialog('Disable for all games').click();
    await page.getByText('Sandbox turned off for 2 games.').waitFor();
    check(await boxes() === 'false,false,false,false,false', 'Disable did not change the games');
    await page.getByRole('button', { name: 'Undo', exact: true }).last().click();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-games')).filter(game => game.sandbox_enabled).length === 2);
    check(await boxes() === 'true,false,true,false,false', `Undo gave ${await boxes()}`);

    step = 'enable the sandbox for all games';
    await page.getByRole('button', { name: 'Enable for all games' }).click();
    await expectDialog('on for 3 games', 'replaces the choice');
    check(!await inDialog('Enable for all games').evaluate(el => el.classList.contains('ui-danger-btn')), 'Enable is a danger button');
    await inDialog('Enable for all games').click();
    await page.getByText('Sandbox turned on for 3 games.').waitFor();
    await page.getByRole('button', { name: 'Undo', exact: true }).last().click();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-games')).filter(game => game.sandbox_enabled).length === 2);
    check(await boxes() === 'true,false,true,false,false', `Undo after enable gave ${await boxes()}`);

    step = 'Games in Steam off';
    const mode = page.locator('#steam-mode');
    check(/removes the shortcuts and artwork of all other games/.test(await page.locator('#steam').textContent()), 'The help does not say what is removed');
    // "Only marked games" removes the shortcuts of the other games too.
    await mode.selectOption('marked');
    await expectDialog('2 games in Steam are not marked', 'their shortcuts and artwork', 'Your games and saves stay');
    await inDialog('Cancel').click(); await dialog.waitFor({ state: 'detached' });
    check(await mode.inputValue() === 'all-installed' && await store('wlib-mock-steam-mode') === 'all-installed', 'Cancel did not put All installed games back');
    await mode.selectOption('marked');
    await inDialog('Remove shortcuts').click();
    await page.waitForFunction(() => localStorage.getItem('wlib-mock-steam-mode') === 'marked');
    await mode.selectOption('off');
    await expectDialog('artwork of 3 games', 'Your games and saves stay');
    await inDialog('Cancel').click(); await dialog.waitFor({ state: 'detached' });
    check(await mode.inputValue() === 'marked' && await store('wlib-mock-steam-mode') === 'marked', 'Cancel did not put the choice back');
    await mode.selectOption('off');
    await inDialog('Remove shortcuts').click();
    await page.waitForFunction(() => localStorage.getItem('wlib-mock-steam-mode') === 'off');
    await page.evaluate(() => { for (const key of ['shortcuts', 'unmarked']) localStorage.setItem(`wlib-mock-steam-${key}`, '0'); });
    await mode.selectOption('marked');
    await page.waitForFunction(() => localStorage.getItem('wlib-mock-steam-mode') === 'marked');
    await mode.selectOption('off');
    await page.waitForFunction(() => localStorage.getItem('wlib-mock-steam-mode') === 'off');
    check(await dialog.count() === 0, 'Off asks although there is no shortcut');

    step = 'the Winetricks install asks first';
    await page.locator('#tools .settings-group-toggle').click();
    await page.evaluate(() => {
      window.__installs = 0;
      window.pywebview = { api: { install_rpgmaker_dependencies: () => { window.__installs++; return { success: false, error: 'fixture stop' }; } } };
    });
    const install = page.getByRole('button', { name: 'Install DLLs' });
    await install.click();
    await expectDialog('30 minutes or more', 'can cancel it', 'partly changed', '/home/user/.local/share/wLib/prefix');
    await inDialog('Cancel').click(); await dialog.waitFor({ state: 'detached' });
    check(await page.evaluate(() => window.__installs) === 0, 'Cancel started the install');
    await install.click(); await inDialog('Install').click();
    await page.waitForFunction(() => window.__installs === 1);
    check(/installs them in the default Wine prefix/.test(await page.locator('#tools').textContent()), 'The RTP text does not say where it installs');

    step = 'a failed switch runs again';
    await page.evaluate(() => {
      window.__fail = true; window.__payloads = [];
      window.pywebview = { api: { save_settings: async payload => {
        window.__payloads.push(payload);
        await new Promise(resolve => setTimeout(resolve, 150));
        if (window.__fail) return { success: false, error: window.__fail === true ? 'attempt to write a readonly database' : window.__fail };
        return { success: true };
      } } };
    });
    const row = page.locator('[data-settings-row="sandbox-static-7"]');
    const box = page.locator('#sandbox-new-games');
    await box.focus(); await page.keyboard.press('Space');
    const alert = row.getByRole('alert');
    await alert.filter({ hasText: 'read-only' }).waitFor();
    check(!await box.isChecked() && await box.getAttribute('aria-invalid') === 'true', 'The failed switch is not put back or not marked');
    const again = row.getByRole('button', { name: 'Try again' });
    await page.evaluate(() => { window.__fail = '[Errno 28] No space left on device'; });
    await again.focus(); await page.keyboard.press('Enter');
    await alert.filter({ hasText: 'The disk is full' }).waitFor();
    check(await again.evaluate(el => el === document.activeElement), 'Try again lost the focus');
    await page.evaluate(() => { window.__fail = false; });
    await page.keyboard.press('Enter');
    await row.getByText('Saved', { exact: true }).waitFor();
    check(await alert.count() === 0 && await box.isChecked() && await box.getAttribute('aria-invalid') === null, 'Try again did not save the choice');
    check(await box.evaluate(el => el === document.activeElement), 'The focus did not go back to the switch');
    check(JSON.stringify(await page.evaluate(() => window.__payloads)) === JSON.stringify(Array(3).fill({ sandbox_new_games: true })), `Payloads: ${JSON.stringify(await page.evaluate(() => window.__payloads))}`);

    step = 'No internet for new games saves only its own key and reverts on failure';
    const netRow = page.locator('[data-settings-row="sandbox-block-network-new-games"]');
    const netBox = page.locator('#block-network-new-games');
    check(/Proton/.test(await netRow.textContent()), 'Linux help text does not name the Proton build requirement');
    await page.evaluate(() => { window.__fail = 'attempt to write a readonly database'; window.__payloads = []; });
    await netBox.focus(); await page.keyboard.press('Space');
    const netAlert = netRow.getByRole('alert');
    await netAlert.filter({ hasText: 'read-only' }).waitFor();
    check(!await netBox.isChecked() && await netBox.getAttribute('aria-invalid') === 'true', 'Failed No internet switch was not put back or marked');
    await page.evaluate(() => { window.__fail = false; });
    await netRow.getByRole('button', { name: 'Try again' }).click();
    await netRow.getByText('Saved', { exact: true }).waitFor();
    check(await netAlert.count() === 0 && await netBox.isChecked() && await netBox.getAttribute('aria-invalid') === null, 'Try again did not save No internet default');
    check(JSON.stringify(await page.evaluate(() => window.__payloads)) === JSON.stringify(Array(2).fill({ block_network_new_games: true })), `No internet payloads: ${JSON.stringify(await page.evaluate(() => window.__payloads))}`);

    step = 'a failed save in a larger row runs again';
    await page.evaluate(() => { window.__fail = 'permission denied'; });
    const limit = page.locator('#settings-download-limit');
    await limit.fill('640'); await limit.blur();
    const line = page.locator('#downloads').getByRole('alert').filter({ hasText: 'no permission' });
    await line.waitFor();
    check(await limit.inputValue() === '640' && await limit.getAttribute('aria-invalid') === 'true', 'The failed limit is lost or not marked');
    await page.evaluate(() => { window.__fail = false; });
    await line.getByRole('button', { name: 'Try again' }).click();
    await line.waitFor({ state: 'detached' });
    // The click also leaves the field, and that alone saves: the focus still goes back to the field.
    await page.evaluate(() => { window.__fail = 'permission denied'; });
    await limit.fill('700'); await limit.blur(); await line.waitFor();
    await page.evaluate(() => { window.__fail = false; });
    await limit.focus();
    await line.getByRole('button', { name: 'Try again' }).click();
    await line.waitFor({ state: 'detached' });
    await page.waitForFunction(() => document.activeElement?.id === 'settings-download-limit', null, { timeout: 2000 })
      .catch(async () => { throw new Error(`focus is on ${await page.evaluate(() => document.activeElement?.id || document.activeElement?.tagName)}`); });

    for (const theme of ['dark', 'light']) {
      step = `Windows No internet default (${theme})`;
      await page.evaluate(({ theme }) => {
        delete window.pywebview;
        localStorage.setItem('wlib-theme', theme);
        localStorage.setItem('wlib-mock-platform', 'windows');
        localStorage.setItem('wlib-mock-settings', JSON.stringify({ sandbox_new_games: false, block_network_new_games: false }));
      }, { theme });
      await page.goto(new URL('/#/settings', url).toString()); await page.reload();
      await page.locator('#sandbox .settings-group-toggle').click();
      const winRow = page.locator('[data-settings-row="sandbox-block-network-new-games"]');
      const winBox = page.locator('#block-network-new-games');
      await winBox.waitFor({ state: 'attached' });
      const winText = await winRow.textContent();
      check(winText.includes('Sandbox new games') && !/Proton/.test(winText), `Unexpected Windows help (${theme}): ${winText}`);
      check(await winBox.isDisabled() && !await winBox.isChecked(), `Windows switch should be disabled when both defaults are off (${theme})`);

      // A stored value can still be turned off while Sandbox new games is off.
      await page.evaluate(() => {
        localStorage.setItem('wlib-mock-settings', JSON.stringify({ sandbox_new_games: false, block_network_new_games: true }));
      });
      await page.reload();
      await page.locator('#sandbox .settings-group-toggle').click();
      await winBox.waitFor({ state: 'attached' });
      check(!await winBox.isDisabled() && await winBox.isChecked(), `Stored Windows value should be enabled to turn off (${theme})`);
      await winBox.focus(); await page.keyboard.press('Space');
      await winRow.getByText('Saved', { exact: true }).waitFor();
      check(!await winBox.isChecked() && await winBox.isDisabled(), `Turning off stored Windows value should leave it off and disabled (${theme})`);
      const persisted = JSON.parse(await store('wlib-mock-settings'));
      check(persisted.block_network_new_games === false && persisted.sandbox_new_games === false, `Unexpected Windows persisted settings (${theme}): ${JSON.stringify(persisted)}`);
    }
    return 'PASS: sandbox, No internet default, Steam and Winetricks questions, true Undo, Try again on failed saves';
  } catch (error) { throw new Error(`${step}: ${error}`);
  } finally {
    await page.evaluate(old => { delete window.pywebview; for (const [key, value] of old) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value); }, old);
    await page.goto(url);
  }
}
