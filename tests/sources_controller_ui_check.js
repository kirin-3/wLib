// SPDX-License-Identifier: GPL-3.0-or-later
// Game details Sources section with a controller, in light and dark: the D-pad
// walks down to a source row, right reaches the row's "Make primary" (not the
// focusable region around the section), A makes it primary, Back closes the
// source controls and Back again closes the dialog.
// Run against the Vite mock app with
// playwright-cli run-code --filename tests/sources_controller_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const keys = ['wlib-interface-scale', 'wlib-mock-games', 'wlib-mock-settings', 'wlib-theme', 'wlib-ui-motion'];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  const dispatch = action => page.evaluate(async action => {
    const module = await import('/src/utils/controllerActions.ts'); // by URL: the resource timing buffer can be full in Vite dev
    const modality = await import('/src/utils/inputModality.ts');
    modality.setInputModality('controller');
    module.dispatchController(action, () => {});
    window.dispatchEvent(new Event('wlib-controller-action'));
  }, action);
  const activeName = () => page.evaluate(() => {
    const el = document.activeElement;
    return el instanceof HTMLElement ? (el.getAttribute('aria-label') || el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 40) : '';
  });
  const results = {};
  try {
    for (const [theme, scale] of [['light', 100], ['dark', 100], ['light', 130], ['dark', 130]]) {
      await page.evaluate(([theme, scale]) => {
        localStorage.setItem('wlib-interface-scale', String(scale));
        localStorage.setItem('wlib-mock-settings', JSON.stringify({ onboarding: 'done' }));
        localStorage.setItem('wlib-theme', theme);
        localStorage.setItem('wlib-ui-motion', 'off');
        localStorage.setItem('wlib-mock-games', JSON.stringify([{
          id: 91, title: 'Sources fixture', exe_path: '/games/fixture/game.exe', version: '1.0',
          f95_url: 'https://f95zone.to/threads/fixture.910/',
          links: [{ source: 'dlsite', id: 'RJ01000000', url: 'https://www.dlsite.com/maniax/work/=/product_id/RJ01000000.html' }],
        }]));
      }, [theme, scale]);
      await page.goto(new URL('/#/', url).toString());
      await page.reload();
      const card = page.locator('[data-game-id="91"]');
      await card.waitFor();
      await card.click();
      const dialog = page.getByRole('dialog').first();
      await dialog.waitFor();
      // Row actions are in the source controls (redesign-game-source-management):
      // A on "Manage sources" opens them and keeps focus on the button.
      const manage = dialog.getByTestId('sources-manage-toggle');
      await manage.focus();
      await dispatch({ type: 'activate' });
      await dialog.locator('#detail-sources-manage').waitFor();
      check(await manage.evaluate(el => el === document.activeElement && el.getAttribute('aria-expanded') === 'true'), `${theme}: Manage sources did not open in place`);
      const dlsite = dialog.locator('#detail-sources-manage .source-row').filter({ has: page.locator('.source-site-badge', { hasText: 'DLsite' }) });
      const makePrimary = dlsite.getByRole('button', { name: 'Make primary' });
      await makePrimary.waitFor();
      const factor = await page.evaluate(() => Number(document.documentElement.style.getPropertyValue('--ui-scale')));
      check(factor === scale / 100, `Expected ${scale}%, got ${factor}`);

      let inRow = false;
      const path = [];
      for (let i = 0; i < 20 && !inRow; i++) {
        await dispatch({ type: 'move', direction: 'down' });
        path.push(await activeName());
        inRow = await dlsite.evaluate(row => row.contains(document.activeElement));
      }
      check(inRow, `${theme}: the D-pad never reached the DLsite row: ${JSON.stringify(path)}`);
      let reached = false;
      for (let i = 0; i < 4 && !reached; i++) {
        await dispatch({ type: 'move', direction: 'right' });
        path.push(await activeName());
        reached = await makePrimary.evaluate(el => el === document.activeElement);
      }
      check(reached, `${theme}: right never reached Make primary: ${JSON.stringify(path.slice(-6))}`);
      // Right again stays in the row: the next button is Turn off.
      await dispatch({ type: 'move', direction: 'right' });
      check(await dlsite.getByRole('button', { name: 'Turn off' }).evaluate(el => el === document.activeElement), `${theme}: right left the row`);
      await dispatch({ type: 'move', direction: 'left' });
      check(await makePrimary.evaluate(el => el === document.activeElement), `${theme}: left did not come back`);

      await dispatch({ type: 'activate' });
      await dlsite.locator('.source-primary-badge').waitFor({ timeout: 5000 });
      // Go back to F95 using only the keyboard.
      const f95 = dialog.locator('#detail-sources-manage .source-row').filter({ has: page.locator('.source-site-badge', { hasText: 'F95Zone' }) });
      const chooseF95 = f95.getByRole('button', { name: 'Make primary' });
      await f95.getByRole('button', { name: 'Turn off' }).focus();
      await page.keyboard.press('Shift+Tab');
      check(await chooseF95.evaluate(el => el === document.activeElement), `${theme}: Shift+Tab missed Make primary`);
      await page.keyboard.press('Enter');
      await f95.locator('.source-primary-badge').waitFor({ timeout: 5000 });
      // Back from inside the source controls closes them and returns to their button.
      await f95.getByRole('button', { name: 'Turn off' }).focus();
      await dispatch({ type: 'back' });
      await dialog.locator('#detail-sources-manage').waitFor({ state: 'detached', timeout: 5000 });
      await page.waitForFunction(() => document.activeElement?.getAttribute('data-testid') === 'sources-manage-toggle');
      await dispatch({ type: 'back' });
      await dialog.waitFor({ state: 'hidden', timeout: 5000 });
      results[`${theme}-${scale}`] = path.length;
    }
    // At high scale, the sticky footer must not intercept offscreen rows.
    await page.evaluate(() => localStorage.setItem('wlib-interface-scale', '150'));
    await page.reload();
    await page.locator('[data-game-id="91"]').click();
    const info = page.getByRole('tab', { name: 'Info', exact: true });
    await info.click();
    await info.focus();
    for (const direction of ['down', 'up']) {
      let crossed = false;
      let arrived = false;
      for (let i = 0; i < 70; i++) {
        await dispatch({ type: 'move', direction });
        await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
        const position = await page.evaluate(() => {
          const el = document.activeElement;
          if (!el.closest('[role="dialog"]')) return 'outside';
          if (el.closest('.detail-footer')) return 'end';
          if (el.matches('[role="tab"]')) return 'start';
          return el.closest('[role="tabpanel"]') ? 'panel' : 'header';
        });
        check(position !== 'outside', 'Focus escaped the game dialog');
        crossed ||= position === 'panel';
        if (position === (direction === 'down' ? 'end' : 'start')) {
          arrived = true;
          break;
        }
      }
      check(crossed && arrived, direction + ' crosses the Info controls at 150%');
    }
    for (let i = 0; i < 8; i++) {
      await dispatch({ type: 'move', direction: 'up' });
      await page.waitForTimeout(65);
      check(await page.evaluate(() => !!document.activeElement.closest('[role="dialog"]')), 'Header collapse lost focus');
    }
  } finally {
    await page.evaluate(([keys, old]) => keys.forEach((key, index) => {
      if (old[index] === null) localStorage.removeItem(key);
      else localStorage.setItem(key, old[index]);
    }), [keys, old]);
  }
  return results;
}
