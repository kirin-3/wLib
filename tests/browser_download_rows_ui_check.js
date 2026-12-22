// SPDX-License-Identifier: GPL-3.0-or-later
async page => {
  const check = (condition, message) => { if (!condition) throw new Error(message); };
  const originalUrl = page.url();
  const keys = ['wlib-mock-games', 'wlib-theme', 'wlib-ui-motion', 'wlib-mock-platform', 'wlib-mock-browser-download-rows'];
  const original = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const row = (section, title) => page.getByTestId(`section-${section}`).getByTestId('download-row').filter({ hasText: title });
  const button = (scope, name) => scope.getByRole('button', { name, exact: true });
  const checkActions = async (scope, names) => {
    for (const name of names) check(await button(scope, name).isEnabled(), `Missing action: ${name}`);
  };
  // F95Zone gives no version for the mock build, and now the picker knows the tracked version, so wLib asks before it adds the row.
  const acceptUnknownVersion = () => button(page.getByRole('dialog', { name: 'Download from F95Zone?' }), 'Download this build').click();
  try {
    for (const theme of ['light', 'dark']) {
      await page.evaluate(theme => {
        localStorage.setItem('wlib-theme', theme);
        localStorage.setItem('wlib-ui-motion', 'off');
        localStorage.setItem('wlib-mock-platform', 'linux');
        localStorage.setItem('wlib-mock-browser-download-rows', '1');
        const games = ['Waiting fixture', 'The Fall of Grace', 'Expired fixture', 'Ready fixture', 'Picker fixture'];
        localStorage.setItem('wlib-mock-games', JSON.stringify(games.map((title, index) => ({
          id: 71 + index, title, exe_path: '', version: '', latest_version: '', f95_url: `https://f95zone.to/threads/${71 + index}/`,
        }))));
      }, theme);
      await page.goto(new URL('/#/downloads', originalUrl).toString());
      await page.reload();
      const waiting = row('browser', 'Waiting fixture');
      const asking = row('needs', 'The Fall of Grace');
      const expired = row('needs', 'Expired fixture');
      const ready = row('ready', 'Ready fixture');
      await waiting.getByText('Waiting for your browser download', { exact: true }).waitFor();
      await waiting.getByText('Gofile in your browser', { exact: true }).waitFor();
      await asking.getByText('Is TFoG-0.5.zip the download for The Fall of Grace?', { exact: true }).waitFor();
      await expired.getByText('No file found', { exact: true }).waitFor();
      const fileActions = ['Open in browser again', 'Choose file…', 'Choose another', 'Remove'];
      await checkActions(waiting, fileActions);
      await checkActions(expired, fileActions);
      await checkActions(asking, ['Use this file', 'Not this one', ...fileActions]);
      await checkActions(ready, ['Install game', 'Remove']);
      check(await page.getByText('Nothing is downloading.', { exact: true }).isVisible(), `${theme}: no transfers`);
      check(await page.getByTestId('download-forecast').count() === 0, `${theme}: no disk forecast for browser rows`);

      await button(waiting, 'Choose another').click();
      let picker = page.getByRole('dialog', { name: 'Download game', exact: true });
      await picker.getByRole('radio', { name: /^Gofile/ }).waitFor();
      await button(picker, 'Close').first().click();
      await button(expired, 'Open in browser again').click();
      await row('browser', 'Expired fixture').waitFor();
      await button(asking, 'Not this one').click();
      await row('browser', 'The Fall of Grace').waitFor();
      await button(waiting, 'Choose file…').click();
      await row('ready', 'Waiting fixture').waitFor();
      await button(ready, 'Install game').click();
      const install = page.getByRole('dialog').filter({ has: page.getByLabel('Archive file') });
      await install.getByLabel('Delete archive after install').waitFor();
      check((await install.getByLabel('Archive file').inputValue()).endsWith('/Ready-3.0.zip'), `${theme}: install opens the archive`);
      check(await install.getByLabel('Version', { exact: true }).inputValue() === '3.0', `${theme}: install uses the row version`);
      check(await install.getByLabel('Archive password (optional)').inputValue() === 'fixture-password', `${theme}: install uses the row password`);
      check(!(await install.getByLabel('Delete archive after install').isChecked()), `${theme}: delete archive is off`);
      await button(install, 'Close').first().click();
      await button(ready, 'Remove').click();
      await ready.waitFor({ state: 'detached' });

      await page.getByRole('link', { name: /^Library/ }).click();
      await page.getByText('Picker fixture', { exact: true }).first().click();
      await page.getByRole('button', { name: 'Download game', exact: true }).first().click();
      picker = page.getByRole('dialog', { name: 'Download game', exact: true });
      await picker.getByRole('radio', { name: /^Gofile/ }).click();
      await button(picker, 'Open in browser').click();
      await picker.waitFor({ state: 'detached' });
      await page.getByText(/wLib will look for the archive for Picker fixture/).waitFor();
      await button(page, 'Open Downloads').click();
      await row('browser', 'Picker fixture').waitFor();

      // "Choose another" on a waiting row, then another browser mirror: the new row replaces it.
      await button(row('browser', 'Picker fixture'), 'Choose another').click();
      picker = page.getByRole('dialog', { name: 'Download game', exact: true });
      await picker.getByRole('radio', { name: /^Gofile/ }).click();
      await button(picker, 'Open in browser').click();
      await acceptUnknownVersion();
      await picker.waitFor({ state: 'detached' });
      await row('browser', 'Picker fixture').waitFor();
      check(await page.getByTestId('download-row').filter({ hasText: 'Picker fixture' }).count() === 1, `${theme}: Choose another replaces the browser row`);
    }
    return 'Browser download sections, actions, and picker close passed in light and dark themes.';
  } finally {
    await page.evaluate(items => {
      for (const [key, value] of items) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, original);
    await page.goto(originalUrl);
  }
}
