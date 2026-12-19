// SPDX-License-Identifier: GPL-3.0-or-later
// The game dialog's Sources section with Steam, itch.io and Anime-Sharing rows
// and the VNDB status, in light and dark themes and with a controller, and the
// three site switches in Settings → Sources (vndb-steam-providers, task 8.2).
// Run against the Vite mock app with
// playwright-cli run-code --filename tests/sources_new_sites_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const keys = ['wlib-mock-games', 'wlib-theme', 'wlib-ui-motion'];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  const results = {};
  try {
    for (const theme of ['light', 'dark']) {
      await page.evaluate(theme => {
        localStorage.setItem('wlib-theme', theme);
        localStorage.setItem('wlib-ui-motion', 'off');
        localStorage.setItem('wlib-mock-games', JSON.stringify([{
          id: 91, title: 'Sources fixture', exe_path: '/games/fixture/game.exe', version: '1.0',
          links: [
            { source: 'vndb', id: 'v17', url: 'https://vndb.org/v17' },
            { source: 'steam', id: '339800', url: 'https://store.steampowered.com/app/339800/' },
            { source: 'itch', id: 'studio/game', url: 'https://studio.itch.io/game' },
            { source: 'animesharing', id: '2144998', url: 'https://www.anime-sharing.com/threads/2144998/' },
          ],
        }]));
      }, theme);
      await page.goto(new URL('/#/', url).toString());
      await page.reload();
      const card = page.locator('[data-game-id="91"]');
      await card.waitFor();
      await card.click();
      const dialog = page.getByRole('dialog').first();
      await dialog.waitFor();
      // Row actions are in the source controls (redesign-game-source-management).
      await dialog.getByTestId('sources-manage-toggle').click();
      const rows = dialog.locator('#detail-sources-manage .source-row');
      await rows.first().waitFor();
      const texts = await rows.allInnerTexts();
      for (const name of ['Steam', 'itch.io', 'Anime-Sharing']) {
        const row = rows.filter({ has: page.locator('.source-site-badge', { hasText: name }) });
        check(await row.count() === 1, `${theme}: no ${name} row in ${JSON.stringify(texts)}`);
        check(await row.getByRole('button', { name: 'Turn off' }).count() === 1, `${theme}: ${name} has no Turn off`);
      }
      const vndb = rows.filter({ has: page.locator('.source-site-badge', { hasText: 'VNDB' }) });
      check((await vndb.innerText()).includes('Completed'), `${theme}: the VNDB row shows no status`);
      // The status badge text must differ from its background.
      const colors = await vndb.locator('.source-catalog-badge', { hasText: 'Completed' }).evaluate(el => {
        const style = getComputedStyle(el);
        return [style.color, style.backgroundColor];
      });
      check(colors[0] !== colors[1], `${theme}: the status badge text has its background color`);
      await page.screenshot({ path: `.playwright-cli/sources-new-sites-${theme}.png` });
      results[theme] = texts.length;
      await page.keyboard.press('Escape');
    }

    // Controller: Turn off the Steam row with the activate button.
    await page.goto(new URL('/#/', url).toString());
    await page.reload();
    await page.locator('[data-game-id="91"]').click();
    const dialog = page.getByRole('dialog').first();
    await dialog.getByTestId('sources-manage-toggle').click();
    const steamRow = dialog.locator('#detail-sources-manage .source-row').filter({ has: page.locator('.source-site-badge', { hasText: 'Steam' }) });
    await steamRow.waitFor();
    await page.evaluate(async () => {
      const modality = await import('/src/utils/inputModality.ts');
      modality.setInputModality('controller');
    });
    const turnOff = steamRow.getByRole('button', { name: 'Turn off' });
    await turnOff.focus();
    check(await turnOff.evaluate(el => document.activeElement === el), 'controller: Turn off did not take focus');
    await page.evaluate(async () => {
      const module = await import('/src/utils/controllerActions.ts');
      module.dispatchController({ type: 'activate' }, () => {});
    });
    await steamRow.getByRole('button', { name: 'Turn on' }).waitFor({ timeout: 5000 });
    results.controller = 'Steam row turned off with activate';
    await page.keyboard.press('Escape');

    // Settings → Sources lists one switch per new site.
    await page.goto(new URL('/#/settings#source-sites', url).toString());
    await page.reload();
    for (const site of ['steam', 'itch', 'animesharing']) {
      const row = page.locator(`[data-settings-row="site-${site}"]`);
      await row.waitFor();
      check(await row.getByRole('switch').count() === 1, `settings: no switch for ${site}`);
    }
    results.settings = 'three site switches';
    return results;
  } finally {
    await page.evaluate(([keys, values]) => keys.forEach((key, index) => {
      values[index] === null ? localStorage.removeItem(key) : localStorage.setItem(key, values[index]);
    }), [keys, old]);
  }
}
