// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code --filename tests/catalog_optional_ui_check.js.
// Optional catalog data: the Settings switch (keyboard), its status line and
// Remove, the Storage cleanup row and category, and the game window hint for
// an itch.io game. Runs in dark and light themes, at 100% and 150% scale and
// in TV mode.
async page => {
  const url = page.url();
  const keys = [
    'wlib-mock-settings', 'wlib-mock-platform', 'wlib-mock-games', 'wlib-theme',
    'wlib-interface-scale', 'wlib-tv-mode', 'wlib-mock-storage-mode', 'wlib-mock-catalog-optional',
  ];
  const old = await page.evaluate(keys => keys.map(k => [k, localStorage.getItem(k)]), keys);
  const runs = [
    { theme: 'dark', scale: '100', tv: false },
    { theme: 'light', scale: '150', tv: false },
    { theme: 'dark', scale: '100', tv: true },
  ];
  let step = 'setup';
  try {
    for (const run of runs) {
      const tag = `${run.theme}/${run.scale}${run.tv ? '/tv' : ''}`;
      await page.evaluate(run => {
        delete window.pywebview;
        localStorage.setItem('wlib-mock-platform', 'linux');
        localStorage.setItem('wlib-theme', run.theme);
        localStorage.setItem('wlib-interface-scale', run.scale);
        localStorage.setItem('wlib-tv-mode', run.tv ? 'on' : 'off');
        localStorage.setItem('wlib-mock-settings', JSON.stringify({ catalog_enabled: true, catalog_optional_data: false }));
        localStorage.setItem('wlib-mock-storage-mode', 'report');
        localStorage.removeItem('wlib-mock-catalog-optional');
        localStorage.setItem('wlib-mock-games', JSON.stringify([
          { id: 1, title: 'Itch fixture', exe_path: '/game', links: [{ source: 'itch', id: 'studio/game', url: 'https://studio.itch.io/game' }] },
        ]));
      }, run);

      step = `${tag}: game window hint while off`;
      await page.goto(new URL('/#/', url).toString()); await page.reload();
      await page.locator('[data-game-id="1"]').first().click();
      const mode = await page.evaluate(() => ({
        tv: document.documentElement.classList.contains('tv-mode'),
        scale: Number(document.documentElement.style.getPropertyValue('--ui-scale')),
        light: document.documentElement.classList.contains('light'),
      }));
      if (mode.tv !== run.tv || mode.scale !== (run.tv ? 1.5 : Number(run.scale) / 100) || mode.light !== (run.theme === 'light')) {
        throw Error(`unexpected display settings ${JSON.stringify(mode)}`);
      }
      const missing = page.locator('[data-optional-gallery-missing]');
      await missing.waitFor();
      step = `${tag}: update open gallery on install and removal`;
      for (const on of [true, false]) {
        await page.evaluate(on => {
          localStorage.setItem('wlib-mock-settings', JSON.stringify({ catalog_enabled: true, catalog_optional_data: on }));
          window.dispatchEvent(new Event('wlib-catalog-gallery-changed'));
        }, on);
        await missing.waitFor({ state: on ? 'hidden' : 'visible', timeout: 5000 });
      }
      await page.keyboard.press('Escape');

      step = `${tag}: settings switch`;
      await page.goto(new URL('/#/settings', url).toString()); await page.reload();
      const toggle = page.locator('#catalog .settings-group-toggle');
      if (await toggle.count() && (await toggle.getAttribute('aria-expanded')) === 'false') await toggle.click();
      const optional = page.locator('#catalog-optional');
      await optional.waitFor({ state: 'attached' });
      await page.waitForFunction(() => !document.querySelector('#catalog-optional').disabled);
      if (await optional.isChecked()) throw Error('Optional data is not off by default');
      if (await page.locator('[data-settings-row="catalog-optional-status"]').count()) throw Error('Status row shows while off');
      await optional.focus();
      if (run.tv) {
        await page.evaluate(async () => {
          const { setInputModality } = await import('/src/utils/inputModality.ts');
          const { dispatchController } = await import('/src/utils/controllerActions.ts');
          setInputModality('controller');
          dispatchController({ type: 'activate' }, () => {});
        });
      } else {
        await page.keyboard.press('Space');
      }
      const status = page.locator('[data-settings-row="catalog-optional-status"]');
      await status.getByText(/Screenshot links for 4.120 itch\.io games/).waitFor();
      if (!(await optional.isChecked())) throw Error('Switch did not turn on');
      const rowColor = await status.locator('p').evaluate(el => getComputedStyle(el).color);
      if (!rowColor || rowColor === 'rgba(0, 0, 0, 0)') throw Error('Status text has no color');

      step = `${tag}: storage row while on`;
      await page.goto(new URL('/#/storage', url).toString()); await page.reload();
      const cleanup = page.locator('[data-cleanup-action="catalog_optional"]');
      await cleanup.waitFor();
      if (await cleanup.getByText('Nothing to free', { exact: true }).count()) throw Error('Storage row shows nothing to free while on');
      await cleanup.getByText(/MB/).first().waitFor();

      step = `${tag}: remove from settings`;
      await page.goto(new URL('/#/settings', url).toString()); await page.reload();
      if (await toggle.count() && (await toggle.getAttribute('aria-expanded')) === 'false') await toggle.click();
      await status.getByRole('button', { name: 'Remove' }).click();
      const dialog = page.getByRole('dialog');
      await dialog.getByText(/Remove 3\.\d MB of optional catalog data\?/).waitFor();
      await dialog.getByRole('button', { name: 'Remove', exact: true }).click();
      await page.waitForFunction(() => !document.querySelector('#catalog-optional').checked);
      await page.waitForFunction(() => !document.querySelector('[data-settings-row="catalog-optional-status"]'));

      step = `${tag}: storage row while off`;
      await page.goto(new URL('/#/storage', url).toString()); await page.reload();
      await cleanup.getByText('Nothing to free', { exact: true }).waitFor();

      step = `${tag}: stale and failed packages`;
      await page.evaluate(() => {
        localStorage.setItem('wlib-mock-settings', JSON.stringify({ catalog_enabled: true, catalog_optional_data: true }));
        localStorage.setItem('wlib-mock-catalog-optional', 'stale');
      });
      await page.goto(new URL('/#/settings', url).toString()); await page.reload();
      if (await toggle.count() && (await toggle.getAttribute('aria-expanded')) === 'false') await toggle.click();
      await status.getByText('Waiting for data that matches the installed catalog.').waitFor();
      await page.evaluate(() => localStorage.setItem('wlib-mock-catalog-optional', 'error'));
      await page.reload();
      if (await toggle.count() && (await toggle.getAttribute('aria-expanded')) === 'false') await toggle.click();
      await page.locator('[data-settings-row="catalog-optional-error"]').getByText(/failed its checksum/).waitFor();

      step = `${tag}: switch locked while catalog is off`;
      await page.evaluate(() => localStorage.setItem('wlib-mock-settings', JSON.stringify({ catalog_enabled: false, catalog_optional_data: false })));
      await page.reload();
      if (await toggle.count() && (await toggle.getAttribute('aria-expanded')) === 'false') await toggle.click();
      await page.waitForFunction(() => document.querySelector('#catalog-optional')?.disabled === true);
    }
    return 'catalog optional UI check passed';
  } catch (error) {
    throw new Error(`${step}: ${error.message}`);
  } finally {
    await page.evaluate(old => old.forEach(([k, v]) => (v === null ? localStorage.removeItem(k) : localStorage.setItem(k, v))), old);
  }
}
