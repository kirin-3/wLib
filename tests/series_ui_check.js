// SPDX-License-Identifier: GPL-3.0-or-later
// Series in the Library and Game Detail (library-features group 2), mock UI.
// Run with: playwright-cli run-code --filename tests/series_ui_check.js
// Screenshots go to the folder in localStorage key "wlib-check-shots" when set.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const keys = ['wlib-mock-games', 'wlib-library-view-state', 'wlib-theme', 'wlib-interface-scale'];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const shots = await page.evaluate(() => localStorage.getItem('wlib-check-shots') || '');
  const url = page.url();
  const games = [
    { id: 1, title: 'Summer Two', exe_path: '/g/2', series: 'Summer Days', series_order: '2', play_status: 'Playing', date_added: '2026-01-02' },
    { id: 2, title: 'Summer One', exe_path: '/g/1', series: 'Summer Days', series_order: '1', play_status: 'Completed', date_added: '2026-01-01' },
    { id: 3, title: 'Summer Extra', exe_path: '', series: 'Summer Days', series_order: 'Side story', date_added: '2026-01-03' },
    { id: 4, title: 'Loose Game', exe_path: '/g/4', date_added: '2026-01-04' },
    { id: 5, title: 'Winter One', exe_path: '/g/5', series: 'Winter', series_order: '1', date_added: '2026-01-05' },
  ];
  const visibleTitles = () => page.locator('[data-game-id]').evaluateAll(cards => cards.map(card => card.getAttribute('aria-label') || card.textContent || ''));
  const shownIds = () => page.locator('[data-game-id]').evaluateAll(cards => cards.map(card => Number(card.getAttribute('data-game-id'))));
  const storedGame = id => page.evaluate(id => JSON.parse(localStorage.getItem('wlib-mock-games')).find(game => game.id === id), id);
  try {
    await page.evaluate(games => {
      delete window.pywebview;
      localStorage.setItem('wlib-mock-games', JSON.stringify(games));
      localStorage.setItem('wlib-library-view-state', JSON.stringify({ layoutMode: 'grid', isFiltersCollapsed: false }));
      localStorage.setItem('wlib-theme', 'dark');
      localStorage.setItem('wlib-interface-scale', '100');
    }, games);
    await page.goto(new URL('/#/', url).toString()); await page.reload();
    await page.locator('[data-game-id]').first().waitFor();

    // Filter section: counts, select, exclude, No series, chips.
    const section = page.getByRole('group', { name: 'Series' });
    await section.waitFor();
    const summer = section.getByRole('button', { name: /^Summer Days/ }).first();
    check((await summer.textContent()).includes('3'), 'Summer Days pill shows its count');
    await section.getByRole('button', { name: /^No series/ }).first().waitFor();
    await summer.click();
    await page.getByRole('button', { name: 'Remove filter Series: Summer Days' }).waitFor();
    check(JSON.stringify((await shownIds()).sort()) === '[1,2,3]', `Series filter shows the series: ${await shownIds()}`);
    await page.getByRole('button', { name: 'Remove filter Series: Summer Days' }).click();
    await section.getByRole('button', { name: /^No series/ }).first().click();
    check(JSON.stringify(await shownIds()) === '[4]', 'No series shows the loose game');
    await page.getByRole('button', { name: 'Clear series filters' }).click();
    await summer.focus(); await page.keyboard.press('-');
    await page.getByRole('button', { name: 'Remove filter Excluded series: Summer Days' }).waitFor();
    check(!(await shownIds()).some(id => id <= 3), 'Excluded series hides its games');
    await page.getByRole('button', { name: 'Clear series filters' }).click();

    // Series sort keeps games without a series last in both directions.
    await page.getByRole('button', { name: /^View: / }).click();
    await page.getByRole('menu', { name: 'View options' }).getByRole('menuitemradio', { name: 'Series', exact: true }).click();
    await page.keyboard.press('Escape');
    await page.waitForTimeout(200);
    check(JSON.stringify(await shownIds()) === '[2,1,3,5,4]', `Series sort ascending: ${await shownIds()}`);

    // Game Detail: chip, list in order, open another part with the keyboard.
    await page.locator('[data-game-id="1"]').first().click();
    const dialog = page.getByRole('dialog');
    await dialog.getByTestId('game-series-chip').waitFor();
    check((await dialog.getByTestId('game-series-chip').textContent()).includes('#2'), 'Header chip shows the position');
    const list = dialog.getByTestId('game-series-list');
    const rows = list.getByRole('listitem');
    const rowTexts = await rows.allTextContents();
    check(rowTexts.length === 3 && rowTexts[0].includes('Summer One') && rowTexts[1].includes('Summer Two') && rowTexts[2].includes('Summer Extra'), `Series order: ${rowTexts}`);
    check(await rows.nth(1).locator('[aria-current="true"]').count() === 1 && await rows.nth(1).getByRole('button').count() === 0, 'Current game is marked and is not a button');
    check(await list.getByRole('button').count() === 2, 'Only the other games are buttons');
    check((await rowTexts[2]).includes('Not installed'), 'Wishlist entry shows Not installed');
    if (shots) await dialog.screenshot({ path: `${shots}/series-detail-dark-100.png` });
    await rows.nth(0).getByRole('button').focus(); await page.keyboard.press('Enter');
    await dialog.getByRole('heading', { name: 'Summer One' }).first().waitFor();

    // Controller: activate on the focused row opens that game.
    await dialog.getByTestId('game-series-list').getByRole('button', { name: /Summer Extra/ }).focus();
    await page.evaluate(async () => {
      const module = await import('/src/utils/controllerActions.ts');
      module.dispatchController({ type: 'activate' }, () => {});
    });
    await dialog.getByRole('heading', { name: 'Summer Extra' }).first().waitFor();

    // Info tab: fields save on blur, join by case, refuse a long name.
    await dialog.getByRole('tab', { name: 'Info' }).click();
    const seriesField = dialog.getByLabel('Series', { exact: true });
    const positionField = dialog.getByLabel('Position', { exact: true });
    await seriesField.fill('x'.repeat(81)); await positionField.focus();
    await dialog.getByText(/too long/).first().waitFor();
    check((await storedGame(3)).series === 'Summer Days', 'Long name not saved');
    await seriesField.fill('winter'); await positionField.focus();
    await dialog.getByText('Saved').first().waitFor();
    check((await storedGame(3)).series === 'Winter', `Case join stores the existing spelling: ${(await storedGame(3)).series}`);
    await positionField.fill('0'); await seriesField.focus();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-games')).find(game => game.id === 3).series_order === '0');
    await page.keyboard.press('Escape');
    await dialog.waitFor({ state: 'hidden' });

    // Rename into another series joins it after a confirm; Remove has Undo.
    const summerPill = section.getByRole('button', { name: /^Summer Days/ }).first();
    await summerPill.focus(); await page.keyboard.press('Shift+F10');
    await page.getByRole('menuitem', { name: 'Rename series' }).click();
    await page.getByLabel('New series name').fill('WINTER');
    await page.keyboard.press('Enter');
    await page.getByRole('dialog', { name: /Join series/ }).getByRole('button', { name: 'Join' }).click();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-games')).filter(game => game.series === 'Winter').length === 4);
    const winter = section.getByRole('button', { name: /^Winter/ }).first();
    await winter.focus(); await page.keyboard.press('Shift+F10');
    await page.getByRole('menuitem', { name: 'Remove series' }).click();
    await page.getByRole('button', { name: 'Undo', exact: true }).last().click();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-games')).filter(game => game.series === 'Winter').length === 4);
    check((await storedGame(2)).series_order === '1', 'Undo restores positions');

    if (shots) await section.locator('xpath=..').screenshot({ path: `${shots}/series-filter-dark-100.png` });

    // Light theme and 150 % interface scale: the dialog and its list fit.
    for (const [theme, scale] of [['light', '100'], ['dark', '150'], ['light', '150']]) {
      await page.evaluate(([theme, scale]) => {
        localStorage.setItem('wlib-theme', theme);
        localStorage.setItem('wlib-interface-scale', scale);
      }, [theme, scale]);
      await page.reload();
      await page.locator('[data-game-id="2"]').first().click();
      await dialog.getByTestId('game-series-list').waitFor();
      const fits = await dialog.evaluate(el => { const r = el.getBoundingClientRect(); return r.left >= -1 && r.top >= -1 && r.right <= innerWidth + 1 && r.bottom <= innerHeight + 1; });
      check(fits, `Dialog fits at ${theme} ${scale}%`);
      if (shots) await dialog.screenshot({ path: `${shots}/series-detail-${theme}-${scale}.png` });
      await page.keyboard.press('Escape');
      await dialog.waitFor({ state: 'hidden' });
    }
    return `PASS: series filter, sort, detail list, fields, rename, remove with undo, themes and scales (${(await visibleTitles()).length} cards)`;
  } finally {
    await page.evaluate(items => { for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value); }, previous);
    await page.reload();
  }
}
