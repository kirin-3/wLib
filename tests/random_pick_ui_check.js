// SPDX-License-Identifier: GPL-3.0-or-later
// Random game pick (library-features task 4.2), mock UI.
// Run with: playwright-cli run-code --filename tests/random_pick_ui_check.js
// Screenshots go to the folder in localStorage key "wlib-check-shots" when set.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const keys = ['wlib-mock-games', 'wlib-mock-settings', 'wlib-library-view-state', 'wlib-theme', 'wlib-interface-scale', 'wlib-tv-mode'];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const shots = await page.evaluate(() => localStorage.getItem('wlib-check-shots') || '');
  const url = page.url();
  const goto = route => page.goto(new URL(`/#${route}`, url).toString());
  const games = [
    { id: 1, title: 'Pick Alpha', exe_path: '/g/1/game.sh', launch_mode: 'native', engine: "Ren'Py", play_status: 'Playing', version: '1.0', playtime_seconds: 5400 },
    { id: 2, title: 'Pick Beta', exe_path: '/g/2/game.sh', launch_mode: 'native', engine: "Ren'Py", play_status: 'Playing' },
    { id: 3, title: 'Pick Gamma', exe_path: '/g/3/game.sh', launch_mode: 'native', engine: 'Unity', play_status: 'Completed' },
    { id: 4, title: 'Pick Delta', exe_path: '/g/4/game.sh', launch_mode: 'native', engine: "Ren'Py", play_status: 'Playing' },
    { id: 5, title: 'Pick Wish', exe_path: '', engine: "Ren'Py", play_status: 'Playing' },
  ];
  const dialog = page.getByTestId('random-pick-dialog');
  const shownTitle = () => dialog.getByTestId('random-pick-title').textContent();
  const reset = async (tv = false) => {
    await page.evaluate(([games, tv]) => {
      delete window.pywebview;
      localStorage.setItem('wlib-mock-games', JSON.stringify(games));
      localStorage.removeItem('wlib-mock-settings');
      localStorage.setItem('wlib-library-view-state', JSON.stringify({ layoutMode: 'list', isFiltersCollapsed: false }));
      localStorage.setItem('wlib-theme', 'dark');
      localStorage.setItem('wlib-interface-scale', '100');
      localStorage.setItem('wlib-tv-mode', tv ? 'on' : 'off');
    }, [games, tv]);
    await goto('/'); await page.reload();
    await page.getByRole('row', { name: 'Pick Alpha', exact: true }).waitFor();
  };
  try {
    await page.setViewportSize({ width: 1440, height: 900 });
    await reset();

    // The toolbar button is keyboard reachable; the pool leaves out wishlist entries.
    const button = page.getByTestId('random-game-button');
    await button.focus(); await page.keyboard.press('Enter');
    await dialog.waitFor();
    check((await dialog.getByTestId('random-pick-pool').textContent()).trim() === 'From 4 games', 'Pool count leaves out the wishlist entry');
    check(await page.evaluate(() => document.activeElement?.textContent?.trim()) === 'Play', 'Play has focus first');
    if (shots) await dialog.screenshot({ path: `${shots}/random-pick-dark-100.png` });

    // Four picks over four games show four games.
    const seen = new Set([await shownTitle()]);
    for (let i = 0; i < 3; i += 1) {
      await dialog.getByRole('button', { name: 'Pick again' }).click();
      seen.add(await shownTitle());
    }
    check(seen.size === 4 && !seen.has('Pick Wish'), `Four picks give four games: ${[...seen]}`);

    // Play with the keyboard launches the shown game and closes the dialog.
    const title = await shownTitle();
    const id = games.find(game => game.title === title).id;
    await dialog.getByRole('button', { name: 'Play' }).focus();
    await page.keyboard.press('Enter');
    await dialog.waitFor({ state: 'hidden' });
    await page.getByRole('button', { name: `Stop ${title}` }).first().waitFor();

    // Details opens Game Detail for the picked game.
    await button.click();
    const detailTitle = await shownTitle();
    await dialog.getByRole('button', { name: 'Details' }).click();
    await page.getByRole('dialog').getByRole('heading', { name: detailTitle }).first().waitFor();
    await page.keyboard.press('Escape');

    // Filters change the pool: only Ren'Py games in Playing (wishlist left out).
    await page.getByLabel('Search games').fill('Pick');
    const engines = page.getByRole('group', { name: 'Engines' });
    await engines.waitFor();
    {
      await engines.getByRole('button', { name: /^Ren'Py/ }).first().click();
      await page.waitForTimeout(300);
      await button.click();
      await dialog.waitFor();
      check((await dialog.getByTestId('random-pick-pool').textContent()).trim() === 'From 3 games', 'Filtered pool has the three installed Ren\'Py games');
      for (let i = 0; i < 3; i += 1) {
        check(['Pick Alpha', 'Pick Beta', 'Pick Delta'].includes(await shownTitle()), 'Pick follows the filter');
        await dialog.getByRole('button', { name: 'Pick again' }).click();
      }
      await page.keyboard.press('Escape');
      await dialog.waitFor({ state: 'hidden' });
    }

    // One game: Pick again is off. No game: a message and no dialog.
    await engines.getByRole('button', { name: /^Ren'Py/ }).first().click();
    await page.getByLabel('Search games').fill('Pick Gamma');
    await page.waitForTimeout(400);
    await button.click();
    await dialog.waitFor();
    check(await dialog.getByRole('button', { name: 'Pick again' }).isDisabled(), 'Pick again is off for one game');
    await page.keyboard.press('Escape');
    await page.getByLabel('Search games').fill('Pick Wish');
    await page.waitForTimeout(400);
    await button.click();
    await page.getByText('No installed games match the current view.').first().waitFor();
    check(!await dialog.count(), 'No dialog for an empty pool');

    // Reduced motion: the cover changes at once.
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.getByLabel('Search games').fill('');
    await page.waitForTimeout(400);
    await button.click();
    const animation = await dialog.locator('.random-cover-inner').evaluate(el => getComputedStyle(el).animationName);
    check(animation === 'none', `Reduced motion turns off the cover change: ${animation}`);
    await page.keyboard.press('Escape');
    await page.emulateMedia({ reducedMotion: null });

    // TV mode: the controller Menu button's Actions menu has "Random game";
    // the controller activates the focused Play button.
    await reset(true);
    await page.getByRole('row', { name: 'Pick Gamma', exact: true }).focus();
    await page.evaluate(async () => {
      const module = await import('/src/utils/controllerActions.ts');
      module.dispatchController({ type: 'menu' }, () => {});
    });
    await page.getByTestId('context-random-game').click();
    await dialog.waitFor();
    const tvTitle = await shownTitle();
    await page.evaluate(async () => {
      const module = await import('/src/utils/controllerActions.ts');
      module.dispatchController({ type: 'activate' }, () => {});
    });
    await dialog.waitFor({ state: 'hidden' });
    await page.getByRole('button', { name: `Stop ${tvTitle}` }).first().waitFor();

    // Light theme and 150 %: the dialog fits.
    for (const [theme, scale] of [['light', '100'], ['dark', '150']]) {
      await page.evaluate(([theme, scale]) => {
        localStorage.setItem('wlib-theme', theme);
        localStorage.setItem('wlib-interface-scale', scale);
        localStorage.setItem('wlib-tv-mode', 'off');
      }, [theme, scale]);
      await page.reload();
      await page.getByTestId('random-game-button').click();
      await dialog.waitFor();
      const fits = await dialog.evaluate(el => { const r = el.getBoundingClientRect(); return r.left >= -1 && r.top >= -1 && r.right <= innerWidth + 1 && r.bottom <= innerHeight + 1; });
      check(fits, `Dialog fits at ${theme} ${scale}%`);
      if (shots) await dialog.screenshot({ path: `${shots}/random-pick-${theme}-${scale}.png` });
      await page.keyboard.press('Escape');
    }
    return `PASS: pool, focus, no repeats, play, details, filters, one game, empty pool, reduced motion, TV menu and controller, themes (launched ${id})`;
  } finally {
    await page.emulateMedia({ reducedMotion: null });
    await page.evaluate(items => { for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value); }, previous);
    await page.reload();
  }
}
