// SPDX-License-Identifier: GPL-3.0-or-later
// Download source preferences (configure-game-download-sources) with the browser mocks.
// Run against Vite: playwright-cli run-code --filename tests/download_sources_ui_check.js
async page => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const keys = ['wlib-mock-games', 'wlib-theme', 'wlib-mock-platform', 'wlib-ui-motion', 'wlib-mock-dlsite', 'wlib-mock-dlsite-purchases',
    'wlib-mock-download-policy', 'wlib-interface-scale', 'wlib-mock-rpdl', 'wlib-library-view-state'];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const errors = [];
  const onError = error => errors.push(String(error));
  page.on('pageerror', onError);
  const dispatch = action => page.evaluate(async action => {
    // Import by URL: the resource timing buffer can be full in Vite dev mode.
    const module = await import('/src/utils/controllerActions.ts');
    module.dispatchController(action, () => {});
  }, action);
  const useController = () => page.evaluate(async () => {
    const modality = await import('/src/utils/inputModality.ts');
    modality.setInputModality('controller');
  });
  const noSideOverflow = async (locator, label) => {
    const overflow = await locator.evaluate(element => element.scrollWidth - element.clientWidth);
    check(overflow <= 1, `${label}: no sideways scroll (${overflow}px)`);
  };
  const evidence = [];
  const games = [
    // Equal forum builds; this game's order puts LC first, the library order F95.
    { id: 81, title: 'Order fixture', exe_path: '/fixture/a.sh', version: '1.0', latest_version: '1.2', latest_site: 'both',
      f95_url: 'https://f95zone.to/threads/81/', lc_url: 'https://lewdcorner.com/threads/181/', lc_mode: 'on',
      f95_latest_version: '1.2', lc_latest_version: '1.2', download_policy: { order: ['lc'] } },
    // An F95 update and an own DLsite purchase without a version.
    { id: 82, title: 'Purchase fixture', exe_path: '/fixture/b.sh', version: '1.0', latest_version: '1.2', latest_site: 'f95',
      f95_url: 'https://f95zone.to/threads/82/', f95_latest_version: '1.2', dlsite_owned: true },
  ];
  try {
    for (const [theme, scale] of [['dark', '100'], ['light', '150']]) {
      await page.evaluate(({ theme, scale, games }) => {
        delete window.pywebview;
        localStorage.setItem('wlib-theme', theme);
        localStorage.setItem('wlib-interface-scale', scale);
        localStorage.setItem('wlib-ui-motion', 'off');
        localStorage.setItem('wlib-mock-platform', 'linux');
        localStorage.setItem('wlib-mock-dlsite', 'connected');
        localStorage.setItem('wlib-mock-dlsite-purchases', '3');
        localStorage.setItem('wlib-mock-download-policy', JSON.stringify({ order: ['f95'], prefer_purchases: true }));
        localStorage.setItem('wlib-mock-games', JSON.stringify(games));
      }, { theme, scale, games });
      await page.goto(new URL('/#/updates', previousUrl).toString());
      await page.reload();
      const label = `${theme} ${scale}%`;

      // 1. The game order wins on a tie; the reason says so. Controller switches the site.
      await page.locator('[data-update-row="81"]').getByRole('button', { name: 'Download update', exact: true }).click();
      let picker = page.getByRole('dialog', { name: 'Download update' });
      const lcButton = picker.getByRole('button', { name: /^LewdCorner/ });
      await picker.getByText('Windows/Linux').waitFor();
      check(await lcButton.getAttribute('aria-pressed') === 'true', `${label}: opens on LewdCorner by the game order`);
      check(/first available site in your download order for this game/.test(await picker.getByTestId('picker-ranking').innerText()),
        `${label}: the reason names the game order`);
      check(await picker.getByTestId('picker-review').count() === 0, `${label}: an equal version needs no review`);
      await noSideOverflow(picker, `${label} order picker`);
      await useController();
      await lcButton.focus();
      await dispatch({ type: 'move', direction: 'left' });
      check(await picker.getByRole('button', { name: /^F95Zone/ }).evaluate(el => document.activeElement === el), `${label}: controller moves to F95Zone`);
      await dispatch({ type: 'activate' });
      await page.waitForFunction(() => document.querySelector('[aria-label="Download site"] [aria-pressed="true"]')?.textContent?.includes('F95Zone'));
      await picker.getByText('Windows/Linux').waitFor();
      check(await picker.getByTestId('picker-ranking').count() === 0, `${label}: the reason line belongs to the recommended site only`);
      await dispatch({ type: 'back' });
      await picker.waitFor({ state: 'hidden' });

      // 2. Purchase preferred, but an update is tracked: F95 opens, DLsite is offered for review.
      await page.locator('[data-update-row="82"]').getByRole('button', { name: 'Download update', exact: true }).click();
      picker = page.getByRole('dialog', { name: 'Download update' });
      await picker.getByText('Windows/Linux').waitFor();
      check(await picker.getByRole('button', { name: /^F95Zone/ }).getAttribute('aria-pressed') === 'true', `${label}: the tracked update opens on F95Zone`);
      check(/Your DLsite purchase is not chosen/.test(await picker.getByTestId('picker-fallback').innerText()), `${label}: fallback explains the purchase`);
      const dlsiteButton = picker.getByRole('button', { name: /^DLsite/ });
      check(/Check version/.test(await dlsiteButton.innerText()), `${label}: the DLsite chip asks for review`);
      await dlsiteButton.focus();
      await dispatch({ type: 'activate' });
      await picker.getByText('Your DLsite purchase', { exact: true }).waitFor();
      const review = picker.getByTestId('picker-review');
      await review.waitFor();
      check(/no version/.test(await review.innerText()), `${label}: review note shows on DLsite`);
      evidence.push(await picker.screenshot({ path: `.playwright-cli/download-sources-${theme}-${scale}.png` }).then(() => `${label} picker`));
      // 3. Lost access after the picker opened: confirm, then the start refuses with the next step.
      await page.evaluate(() => localStorage.setItem('wlib-mock-dlsite', ''));
      await picker.getByRole('button', { name: 'Download', exact: true }).click();
      const confirm = page.getByRole('dialog', { name: 'Download from DLsite?' });
      await confirm.waitFor();
      await confirm.getByRole('button', { name: 'Download this build', exact: true }).click();
      await picker.getByText(/Sign in to DLsite in Settings/).waitFor();
      check(await picker.getByRole('button', { name: /^DLsite/ }).getAttribute('aria-pressed') === 'true', `${label}: no switch to another site after lost access`);
      // Declining the review queues nothing.
      await page.evaluate(() => localStorage.setItem('wlib-mock-dlsite', 'connected'));
      await picker.getByRole('button', { name: 'Download', exact: true }).click();
      await page.getByRole('dialog', { name: 'Download from DLsite?' }).getByRole('button', { name: 'Cancel', exact: true }).click();
      check(await picker.isVisible(), `${label}: cancel keeps the picker open`);
      await picker.getByRole('button', { name: 'Close', exact: true }).first().click();
      await picker.waitFor({ state: 'hidden' });

      // 4. Settings: keyboard reorders the global list; focus stays on the moved site.
      await page.goto(new URL('/#/settings#download-sources', previousUrl).toString());
      const group = page.locator('#download-sources');
      await group.waitFor();
      await noSideOverflow(page.locator('#downloads'), `${label} settings`);
      await group.getByTestId('download-order-toggle').click();
      const list = group.getByTestId('download-order-list');
      const lcUp = list.getByRole('button', { name: 'Move LewdCorner up' });
      await lcUp.focus();
      await page.keyboard.press('Enter');
      check(await list.getByRole('button', { name: 'Move LewdCorner down' }).evaluate(el => document.activeElement === el)
        || await lcUp.evaluate(el => document.activeElement === el), `${label}: focus stays on the moved site`);
      check((await list.locator('li').first().getAttribute('data-site')) === 'lc', `${label}: LewdCorner moved first`);
      await group.getByTestId('download-order-apply').click();
      await group.getByText(/^LewdCorner, then F95Zone/).waitFor();
      const purchases = page.locator('#download-prefer-purchases-switch');
      check(await purchases.isChecked(), `${label}: purchase switch shows the stored choice`);
      await page.getByRole('button', { name: 'Undo', exact: true }).last().click();
      await group.getByText(/^F95Zone$/).waitFor();
    }

    // 5. Game details: this game's own order shows and can go back to the library order.
    await page.goto(new URL('/#/', previousUrl).toString());
    await page.reload();
    await page.getByRole('row', { name: /Order fixture/ }).press('Enter');
    const detail = page.getByRole('dialog').filter({ has: page.getByRole('tab', { name: 'Info', exact: true }) });
    await detail.getByRole('tab', { name: 'Info', exact: true }).click();
    await detail.getByTestId('download-sources-toggle').click();
    const select = detail.getByTestId('game-download-order-select');
    await select.waitFor();
    check(await select.inputValue() === 'custom', 'game details: custom order for this game');
    await select.selectOption('inherit');
    await detail.getByText(/Now: F95Zone \(the library\)/).waitFor();
    const purchases = detail.getByTestId('game-download-purchases-select');
    await purchases.selectOption('on');
    await detail.getByText(/Now: .*Verified DLsite purchases come first/).waitFor();
    await page.getByText('Downloads follow the library order.', { exact: true }).locator('..').getByRole('button', { name: 'Undo' }).click({ timeout: 4000 });
    await page.waitForFunction(() => document.querySelector('[data-testid="game-download-order-select"]')?.value === 'custom', undefined, { timeout: 4000 });
    check(await purchases.inputValue() === 'on', 'Undoing the order preserves the later purchase preference');
    check(errors.length === 0, `page errors: ${errors.join('; ')}`);
    return `PASS: download sources (${evidence.join(', ')})`;
  } finally {
    page.off('pageerror', onError);
    await page.evaluate(previous => {
      delete window.pywebview;
      for (const [key, value] of previous) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    await page.goto(previousUrl);
  }
}
