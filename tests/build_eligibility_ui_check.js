// SPDX-License-Identifier: GPL-3.0-or-later
// Game Detail offers "Download game" only for a game with a usable build
// provider, in the footer, and keeps both local setup routes. Run against the Vite mock app:
// playwright-cli run-code --filename tests/build_eligibility_ui_check.js
async page => {
  const check = (value, message) => { if (!value) throw new Error(message); };
  const previousUrl = page.url();
  const keys = ['wlib-mock-games', 'wlib-theme', 'wlib-ui-motion', 'wlib-mock-platform'];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const errors = [];
  page.on('pageerror', error => errors.push(String(error)));
  const dlsite = { source: 'dlsite', id: 'RJ01000001', url: 'https://www.dlsite.com/maniax/work/=/product_id/RJ01000001.html' };
  const games = [
    // An owned DLsite purchase without any thread: the owned build.
    { id: 81, title: 'Owned purchase', exe_path: '', ownership: 'owned', links: [dlsite], dlsite_owned: true },
    // The same work, not bought: no build provider.
    { id: 82, title: 'Unowned store game', exe_path: '', links: [{ ...dlsite, id: 'RJ01000002' }, { source: 'vndb', id: 'v9', url: 'https://vndb.org/v9' }] },
    // An F95 thread turned off for this game only.
    { id: 83, title: 'F95 turned off', exe_path: '', f95_url: 'https://f95zone.to/threads/83/', ignored_sources: ['f95:83'] },
    // A wishlisted Ryuugames post.
    { id: 84, title: 'Ryuugames wish', exe_path: '', links: [{ source: 'ryuugames', id: '84', url: 'https://www.ryuugames.com/?p=84' }] },
  ];
  const header = () => page.locator('[role="dialog"]').first();
  const open = async title => {
    await page.goto(new URL('/#/', previousUrl).toString());
    await page.reload();
    await page.getByText(title, { exact: true }).first().click();
    await header().waitFor();
  };
  // Escape inside the source controls closes them first, then the dialog.
  const close = async () => {
    for (let i = 0; i < 3 && await header().isVisible(); i++) {
      await page.keyboard.press('Escape');
      await page.waitForTimeout(100);
    }
    await header().waitFor({ state: 'hidden' });
  };
  try {
    for (const theme of ['light', 'dark']) {
      await page.evaluate(({ theme, games }) => {
        delete window.pywebview;
        localStorage.setItem('wlib-theme', theme);
        localStorage.setItem('wlib-ui-motion', 'off');
        localStorage.setItem('wlib-mock-platform', 'linux');
        localStorage.setItem('wlib-mock-games', JSON.stringify(games));
      }, { theme, games });

      await open('Owned purchase');
      const download = header().getByRole('button', { name: 'Download game', exact: true });
      check(await download.count() === 1, `${theme}: owned purchase offers Download game`);
      check(await download.isEnabled(), `${theme}: Download game is enabled`);
      await header().getByRole('button', { name: 'More ways to install' }).click();
      const menu = page.getByRole('menu', { name: 'More ways to install' });
      await menu.waitFor();
      const items = (await menu.getByRole('menuitem').allInnerTexts()).map(text => text.trim());
      check(items.join('|') === 'Install from archive…|Choose executable…',
        `${theme}: both local setup routes: ${JSON.stringify(items)}`);
      await page.keyboard.press('Escape');
      await close();

      await open('Unowned store game');
      check(await header().getByRole('button', { name: 'Download game', exact: true }).count() === 0,
        `${theme}: no Download game without a purchase`);
      check(await header().getByRole('button', { name: 'Install from archive…', exact: true }).count() === 1,
        `${theme}: Install from archive is the main button without a build provider`);
      await close();

      await open('F95 turned off');
      check(await header().getByRole('button', { name: 'Download game', exact: true }).count() === 0,
        `${theme}: an F95 thread turned off for the game offers no build`);
      // Turn on/off are in the source controls (redesign-game-source-management).
      await header().getByTestId('sources-manage-toggle').click();
      const thread = header().locator('#detail-sources-manage .source-row').filter({ has: page.locator('[data-site="f95"]') });
      const turnOn = thread.getByRole('button', { name: 'Turn on', exact: true });
      await turnOn.focus();
      await page.keyboard.press('Enter');
      await download.waitFor();
      await thread.getByRole('button', { name: 'Turn off', exact: true }).click();
      await download.waitFor({ state: 'detached' });
      await close();
      await open('F95 turned off');
      await header().getByTestId('sources-manage-toggle').click();
      await turnOn.waitFor();
      const stored = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games')).find(game => game.id === 83));
      check(stored.f95_url.endsWith('/83/') && stored.ignored_sources.includes('f95:83'),
        `${theme}: F95 choice and URL survive reload`);
      await close();

      await open('Ryuugames wish');
      check(await header().getByRole('button', { name: 'Download game', exact: true }).count() === 1,
        `${theme}: a Ryuugames post offers Download game`);
      await close();
    }
    check(!errors.length, `page errors: ${errors.join('; ')}`);
    return 'Build eligibility UI check passed (owned DLsite, unowned, F95 off, Ryuugames; light/dark).';
  } finally {
    await page.evaluate(previous => {
      for (const [key, value] of previous) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
  }
}
