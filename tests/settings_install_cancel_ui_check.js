// SPDX-License-Identifier: GPL-3.0-or-later
// Run in an isolated Vite browser: playwright-cli run-code --filename tests/settings_install_cancel_ui_check.js
// Cancel for the Winetricks, RTP and GE-Proton installs, also after the page was closed and opened again.
async page => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const url = page.url();
  const keys = ['wlib-mock-platform', 'wlib-mock-settings', 'wlib-mock-games', 'wlib-mock-runtime-installs', 'wlib-ui-motion'];
  const old = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  let step = 'setup';
  const button = name => page.getByRole('button', { name, exact: true });
  const tools = page.locator('#tools'), proton = page.locator('[data-settings-row="wine-proton-static-2"]');
  const text = async group => (await group.textContent()).replace(/\s+/g, ' ');
  const focusOn = name => page.waitForFunction(name => (document.activeElement?.getAttribute('aria-label') || document.activeElement?.textContent?.trim()) === name, name, { timeout: 5000 })
    .catch(async () => { throw new Error(`focus is on ${await page.evaluate(() => document.activeElement?.outerHTML.slice(0, 160))}, not on ${name}`); });
  // Leaves Settings and opens it again in the same wLib session.
  const reopen = async () => {
    await page.evaluate(() => { location.hash = '#/'; });
    await page.locator('.settings-page').waitFor({ state: 'detached' });
    await page.evaluate(() => { location.hash = '#/settings'; });
    for (const id of ['tools', 'wine-proton']) await page.locator(`#${id} .settings-group-toggle`).click();
  };
  const prefix = '/home/user/.local/share/wLib/prefix';
  const jobs = [
    { name: 'RPG Maker and Unity fix', start: 'Install DLLs', asks: true },
    { name: 'RPG Maker RTP', start: 'Install RTPs', asks: false },
  ];
  try {
    await page.evaluate(() => {
      delete window.pywebview;
      localStorage.setItem('wlib-ui-motion', 'off');
      localStorage.setItem('wlib-mock-platform', 'linux');
      localStorage.setItem('wlib-mock-settings', JSON.stringify({ proton_path: 'wine' }));
      localStorage.setItem('wlib-mock-games', '[]');
      localStorage.setItem('wlib-mock-runtime-installs', 'run');
    });
    await page.goto(new URL('/#/settings', url).toString()); await page.reload();
    for (const id of ['tools', 'wine-proton']) await page.locator(`#${id} .settings-group-toggle`).click();
    await button('Install DLLs').waitFor();
    check(await page.getByRole('button', { name: /^Cancel: (RPG|GE)/ }).count() === 0, 'Cancel shows although nothing runs');

    for (const { name, start, asks } of jobs) {
      const cancel = button(`Cancel: ${name}`), again = button(`Install again: ${name}`);
      const row = page.locator('[data-settings-row="tools-static-0"] > div').filter({ has: page.getByRole('heading', { name: new RegExp(`^${name}`) }) });
      const run = async () => {
        if (!asks) return;
        await page.locator('[aria-modal="true"]').getByRole('button', { name: 'Install', exact: true }).click();
      };
      step = `${name}: start and leave the page`;
      await button(start).click(); await run();
      await cancel.waitFor({ timeout: 1000 }); // not only at the next poll
      check(await button(`Installing… ${name}`).isDisabled(), 'The install button works while the install runs');
      await reopen(); await cancel.waitFor();
      check(/keeps running if you leave this page/.test(await text(row)), 'The running install is lost after the page opened again');

      step = `${name}: cancel with the keyboard`;
      await cancel.focus(); await page.keyboard.press('Enter');
      await row.getByText('Cancelling…', { exact: true }).waitFor();
      check(await cancel.getAttribute('aria-disabled') === 'true', 'Cancel does not show that it works');
      check(await cancel.evaluate(el => el === document.activeElement), 'Cancel lost the focus');
      await page.keyboard.press('Enter');
      await again.waitFor();
      await cancel.waitFor({ state: 'detached' });
      await focusOn(`Install again: ${name}`);
      const note = `Cancelled. The Wine prefix ${prefix} can be partly changed. To finish it, run the install again.`;
      check((await text(row)).includes(note), `The page does not say what the cancel left: ${await text(row)}`);
      check(await page.locator('[data-settings-row="tools-static-1"]').count() === 0, 'A cancel shows as an error');

      step = `${name}: the state stays after the page opened again`;
      await reopen(); await again.waitFor();
      check((await text(row)).includes(note), 'The note is gone after the page opened again');

      step = `${name}: install again, and cancel while the page is closed`;
      await again.click(); await run();
      await cancel.waitFor();
      check(!(await text(row)).includes(note), 'The old note stays while the install runs');
      await cancel.click();
      await reopen(); await again.waitFor();
      check((await text(row)).includes(note), 'A cancel that ended on another page is lost');
    }

    step = 'the install ends just before the click';
    await button(`Install again: ${jobs[1].name}`).click();
    const late = button(`Cancel: ${jobs[1].name}`);
    await late.waitFor();
    await page.evaluate(() => { window.pywebview = { api: {
      cancel_runtime_install: () => ({ success: false, error: 'This install is not running.', error_code: 'not_running' }),
      get_install_status: () => {
        const job = { running: false, done: 4, total: 4, current: '', error: '', cancelling: false, cancelled: false, prefix_changed: true, prefix: '/p' };
        return { success: true, deps: job, rtps: job, dlls_installed: false, rtps_installed: true, prefix: '/p' };
      },
    } }; });
    await late.click();
    await button(`Installed: ${jobs[1].name}`).waitFor();
    check(await page.getByText('Could not cancel').count() === 0, 'A late cancel shows an error');
    await page.evaluate(() => { delete window.pywebview; });

    step = 'GE-Proton: cancel';
    const download = button('Download GE-Proton and set as default'), stop = button('Cancel: GE-Proton download');
    const done = 'Cancelled. Nothing was installed, and the default runner did not change.';
    await download.click(); await stop.waitFor();
    await page.waitForFunction(() => document.querySelector('[aria-label="Cancel: GE-Proton download"]')?.getAttribute('aria-disabled') === null);
    await stop.focus(); await page.keyboard.press('Enter');
    await proton.getByText('Cancelling…', { exact: true }).waitFor();
    await proton.getByText(done).waitFor();
    await focusOn('Download GE-Proton and set as default');
    check(await proton.getByRole('alert').count() === 0, 'A cancelled download shows as an error');
    check(await stop.count() === 0 && await page.locator('#settings-proton-runner').inputValue() === 'wine', 'The default runner changed');

    step = 'GE-Proton: cancel after the page opened again';
    await download.click(); await stop.waitFor();
    await reopen(); await stop.waitFor(); await stop.click();
    await proton.getByText(done).waitFor(); await download.waitFor();
    check(await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-settings')).proton_path) === 'wine', 'The saved runner changed');

    step = 'GE-Proton: too late to cancel';
    await page.evaluate(() => {
      window.pywebview = { api: { get_proton_download_status: () => ({ running: true, stage: 'Installing', done: 0, total: 0, cancellable: false }) } };
    });
    await reopen(); await stop.waitFor();
    check(await stop.getAttribute('aria-disabled') === 'true', 'Cancel looks usable while the build moves into place');

    step = 'phone width';
    await page.evaluate(() => { delete window.pywebview; });
    await page.setViewportSize({ width: 390, height: 800 });
    // The RTP install of the late click above still runs in the mock.
    await reopen(); await late.waitFor();
    check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'The page scrolls sideways');
    await late.click(); await late.waitFor({ state: 'detached' });
    return 'PASS: Cancel for Winetricks, RTP and GE-Proton, honest notes, install again, state after the page opened again';
  } catch (error) { throw new Error(`${step}: ${error}`);
  } finally {
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.evaluate(old => { delete window.pywebview; for (const [key, value] of old) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value); }, old);
    await page.goto(url);
  }
}
