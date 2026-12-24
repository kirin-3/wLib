// SPDX-License-Identifier: GPL-3.0-or-later
// Run in an isolated Vite browser: playwright-cli run-code --filename tests/bulk_runtime_ui_check.js
// Verifies the bulk Runtime menu on mock Linux and mock Windows: items shown,
// disabled reasons, mixed-selection counts, confirmation texts, Undo, and keyboard use.
async page => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const url = page.url();
  const keys = ['wlib-mock-platform', 'wlib-mock-games', 'wlib-mock-settings', 'wlib-ui-motion'];
  const old = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  let step = 'setup';
  const readGames = () => page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games') || '[]'));
  const flags = async field => (await readGames()).map(game => !!game[field]).join(',');
  const dialog = page.locator('[aria-modal="true"]');
  const inDialog = name => dialog.getByRole('button', { name, exact: true });
  const bar = page.getByRole('region', { name: 'Bulk actions' });

  const load = async (platform, games) => {
    await page.evaluate(({ platform, games }) => {
      delete window.pywebview;
      localStorage.setItem('wlib-ui-motion', 'off');
      localStorage.setItem('wlib-mock-platform', platform);
      localStorage.setItem('wlib-mock-settings', '{}');
      localStorage.setItem('wlib-mock-games', JSON.stringify(games));
    }, { platform, games });
    await page.goto(new URL('/#/', url).toString());
    await page.reload();
    await page.locator('[data-game-id]').first().waitFor();
  };

  const selectAll = async () => {
    await page.getByRole('button', { name: 'Select', exact: true }).click();
    await page.locator('[data-game-id]').first().click();
    await bar.waitFor();
    await bar.getByRole('button', { name: 'Select all', exact: true }).click();
  };

  const openRuntime = async () => {
    const trigger = bar.locator('[data-bulk-menu="runtime"]');
    await trigger.waitFor();
    await trigger.focus();
    await page.keyboard.press('Enter');
    await bar.locator('[role="menu"]').waitFor();
    return trigger;
  };

  const menuItem = name => bar.locator('[role="menu"] [role="menuitem"]').filter({ hasText: name }).first();

  try {
    step = 'Linux Runtime menu items and keyboard navigation';
    const g = (id, sandbox_enabled, block_network) => ({
      id, title: `Game ${id}`, exe_path: '/g', tags: '', sandbox_enabled, block_network,
    });
    await load('linux', [
      g(1, false, false),
      g(2, false, true),
      g(3, true, false),
      g(4, true, true),
      g(5, false, false),
    ]);
    await selectAll();
    const linuxTrigger = await openRuntime();
    const linuxItems = await bar.locator('[role="menu"] [role="menuitem"]').allTextContents();
    check(linuxItems.length === 6, `Expected 6 Linux runtime items, got ${linuxItems.length}: ${JSON.stringify(linuxItems)}`);
    for (const label of ['Set Wine/Proton', 'Set launch mode', 'Sandbox on', 'Sandbox off', 'No internet on', 'No internet off']) {
      check(linuxItems.some(text => text.includes(label)), `Missing Linux item "${label}": ${JSON.stringify(linuxItems)}`);
    }
    // ArrowDown moves focus through menu items and Escape closes back to the trigger.
    await page.keyboard.press('ArrowDown');
    const focusedText = await page.evaluate(() => document.activeElement?.textContent || '');
    check(focusedText.includes('Set launch mode'), `ArrowDown focus was: ${focusedText}`);
    await page.keyboard.press('Escape');
    check(await bar.locator('[role="menu"]').count() === 0, 'Escape did not close Runtime menu');
    check(await linuxTrigger.evaluate(el => el === document.activeElement), 'Escape did not return focus to Runtime button');

    step = 'Linux No internet on and Undo';
    await openRuntime();
    await menuItem('No internet on').click();
    await page.getByText('3 changed, 2 skipped.').waitFor();
    check(await flags('block_network') === 'true,true,true,true,true', `block_network after on: ${await flags('block_network')}`);
    check(await flags('sandbox_enabled') === 'false,false,true,true,false', `sandbox_enabled changed unexpectedly: ${await flags('sandbox_enabled')}`);
    await openRuntime();
    const onItem = menuItem('No internet on');
    check(await onItem.getAttribute('aria-disabled') === 'true', 'No internet on should be disabled when all are blocked');
    check((await onItem.textContent()).includes('All selected games already have No internet on'), `Unexpected disabled reason: ${await onItem.textContent()}`);
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: 'Undo', exact: true }).last().click();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-games')).filter(x => x.block_network).length === 2);
    check(await flags('block_network') === 'false,true,false,true,false', `block_network after Undo: ${await flags('block_network')}`);

    step = 'Linux No internet off confirmation and Undo';
    await openRuntime();
    await menuItem('No internet off').click();
    await dialog.waitFor();
    const offDialogText = await dialog.textContent();
    check(offDialogText.includes('2 games') && offDialogText.includes('network access'), `Unexpected No internet off dialog: ${offDialogText}`);
    await inDialog('Cancel').click();
    await dialog.waitFor({ state: 'detached' });
    check(await flags('block_network') === 'false,true,false,true,false', 'Cancel changed block_network');
    await openRuntime();
    await menuItem('No internet off').click();
    await dialog.waitFor();
    await inDialog('No internet off').click();
    await page.getByText('2 changed, 3 skipped.').waitFor();
    check(await flags('block_network') === 'false,false,false,false,false', `block_network after off: ${await flags('block_network')}`);
    check(await flags('sandbox_enabled') === 'false,false,true,true,false', 'No internet off changed sandbox_enabled');
    await openRuntime();
    const offItem = menuItem('No internet off');
    check(await offItem.getAttribute('aria-disabled') === 'true', 'No internet off should be disabled when none are blocked');
    check((await offItem.textContent()).includes('No selected game has No internet on'), `Unexpected off disabled reason: ${await offItem.textContent()}`);
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: 'Undo', exact: true }).last().click();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-games')).filter(x => x.block_network).length === 2);
    check(await flags('block_network') === 'false,true,false,true,false', `block_network after off Undo: ${await flags('block_network')}`);

    step = 'Windows Runtime menu items and disabled reason without sandbox';
    await load('windows', [
      g(1, false, false),
      g(2, false, true),
    ]);
    await selectAll();
    await openRuntime();
    const winItems = await bar.locator('[role="menu"] [role="menuitem"]').allTextContents();
    check(winItems.length === 4, `Expected 4 Windows runtime items, got ${winItems.length}: ${JSON.stringify(winItems)}`);
    check(!winItems.some(text => /Wine|launch mode/i.test(text)), `Linux-only items shown on Windows: ${JSON.stringify(winItems)}`);
    const winOn = menuItem('No internet on');
    check(await winOn.getAttribute('aria-disabled') === 'true', 'No internet on should be disabled without sandbox on Windows');
    check((await winOn.textContent()).includes('sandbox'), `Windows disabled reason does not name sandbox: ${await winOn.textContent()}`);
    // No internet off still works when sandbox is off on Windows.
    const winOff = menuItem('No internet off');
    check(await winOff.getAttribute('aria-disabled') !== 'true', 'No internet off should be enabled with sandbox off on Windows');
    await winOff.click();
    await dialog.waitFor();
    check((await dialog.textContent()).includes('1 game'), `Unexpected Windows off dialog: ${await dialog.textContent()}`);
    await inDialog('No internet off').click();
    await page.getByText('1 changed, 1 skipped.').waitFor();
    check(await flags('block_network') === 'false,false', `Windows off result: ${await flags('block_network')}`);

    step = 'Windows mixed selection No internet on skips unsandboxed games';
    await load('windows', [
      g(1, false, false),
      g(2, false, false),
      g(3, true, false),
      g(4, false, false),
    ]);
    await selectAll();
    await openRuntime();
    await menuItem('No internet on').click();
    await page.getByText('1 changed, 3 skipped.').waitFor();
    check(await flags('block_network') === 'false,false,true,false', `Windows mixed on: ${await flags('block_network')}`);
    await page.getByRole('button', { name: 'Undo', exact: true }).last().click();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-games')).every(x => !x.block_network));

    step = 'Windows Sandbox off confirmation names blocked games and preserves block_network';
    await load('windows', [
      g(1, true, true),
      g(2, true, true),
      g(3, true, false),
    ]);
    await selectAll();
    await openRuntime();
    await menuItem('Sandbox off').click();
    await dialog.waitFor();
    const sbDialogText = await dialog.textContent();
    check(sbDialogText.includes('3 games') && sbDialogText.includes('2 games') && sbDialogText.includes('will not start'), `Unexpected Windows Sandbox off dialog: ${sbDialogText}`);
    await inDialog('Sandbox off').click();
    await page.getByText('3 changed, 0 skipped.').waitFor();
    check(await flags('sandbox_enabled') === 'false,false,false', `Windows Sandbox off: ${await flags('sandbox_enabled')}`);
    check(await flags('block_network') === 'true,true,false', `Sandbox off altered block_network: ${await flags('block_network')}`);
    await page.getByRole('button', { name: 'Undo', exact: true }).last().click();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-games')).every(x => x.sandbox_enabled));
    check(await flags('block_network') === 'true,true,false', `Sandbox off Undo altered block_network: ${await flags('block_network')}`);

    return 'PASS: bulk Runtime menu on Linux and Windows, counts, confirmations, Undo and keyboard';
  } catch (error) {
    throw new Error(`${step}: ${error}`);
  } finally {
    await page.evaluate(old => {
      delete window.pywebview;
      for (const [key, value] of old) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, old);
    await page.goto(url);
  }
}
