// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code --filename tests/graphics_rendering_ui_check.js.
// The Graphics rendering row (Settings > Advanced): search, save, the restart
// note, and the automatic-switch note; the Diagnostics rendering rows in both themes.
async page => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const url = page.url();
  const keys = ['wlib-mock-settings', 'wlib-theme', 'wlib-mock-platform'];
  const old = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const fallback = { at: '2026-12-14T10:00:00Z', reason: 'qt-message', message: 'Failed to create GBM buffer' };
  const open = async (hash, settings) => {
    await page.evaluate(settings => {
      delete window.pywebview;
      localStorage.setItem('wlib-mock-platform', 'linux');
      if (settings) localStorage.setItem('wlib-mock-settings', JSON.stringify(settings));
      else localStorage.removeItem('wlib-mock-settings');
    }, settings);
    await page.goto(new URL(hash, url).toString());
    await page.reload();
  };
  const diagnosticsRow = async label => page.locator('.diagnostics-page dl > div').filter({ has: page.locator('dt', { hasText: new RegExp(`^${label}$`) }) }).locator('dd').innerText();
  try {
    // Search finds the row by "gpu" and by "graphics".
    await open('/#/settings', null);
    const row = page.locator('[data-settings-row="advanced-graphics-rendering"]');
    const select = page.locator('#settings-graphics-rendering');
    await select.waitFor();
    check(await select.inputValue() === 'auto', 'Default is Automatic');
    for (const query of ['gpu', 'graphics']) {
      await page.locator('#settings-search-desktop').fill(query);
      await page.waitForTimeout(250);
      check(await row.isVisible(), `Search "${query}" must show the Graphics rendering row`);
      check(!(await page.locator('[data-settings-row="advanced-release-notes"]').isVisible()), `Search "${query}" must hide other rows`);
    }
    await page.locator('#settings-search-desktop').fill('');

    // Saving Software shows the restart note and stores the value.
    check(!(await row.getByTestId('graphics-restart-note').isVisible()), 'No restart note before a change');
    await select.selectOption('software');
    await row.getByTestId('graphics-restart-note').waitFor();
    check((await row.getByTestId('graphics-restart-note').innerText()).includes('Restart wLib to apply'), 'Restart note text');
    const stored = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-settings') || '{}').graphics_rendering);
    check(stored === 'software', `Stored value is ${stored}`);
    check(!(await row.getByTestId('graphics-fallback-note').isVisible()), 'No automatic-switch note for a user choice');

    // A recorded fallback shows Software with the date; Automatic clears it.
    await open('/#/settings', { graphics_rendering: 'software', graphics_fallback: fallback });
    await select.waitFor();
    check(await select.inputValue() === 'software', 'Fallback shows Software');
    const note = await row.getByTestId('graphics-fallback-note').innerText();
    check(/switched to software rendering after a GPU failure on .*2026/.test(note), `Fallback note: ${note}`);
    await select.selectOption('auto');
    await row.getByTestId('graphics-restart-note').waitFor();
    check(!(await row.getByTestId('graphics-fallback-note').isVisible()), 'Automatic hides the fallback note');
    const cleared = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-settings') || '{}').graphics_fallback);
    check(cleared === null, `Automatic clears the fallback, got ${JSON.stringify(cleared)}`);

    // Diagnostics shows the decision and its reason in both themes.
    const results = [];
    for (const theme of ['light', 'dark']) {
      await page.evaluate(theme => localStorage.setItem('wlib-theme', theme), theme);
      await open('/#/diagnostics', { graphics_rendering: 'software', graphics_fallback: fallback });
      await page.locator('.diagnostics-page dt', { hasText: /^Rendering$/ }).waitFor();
      const mode = await diagnosticsRow('Rendering');
      const reason = await diagnosticsRow('Rendering reason');
      check(mode === 'Software', `${theme}: Rendering is ${mode}`);
      check(/after a GPU failure on .*2026: Failed to create GBM buffer/.test(reason), `${theme}: reason ${reason}`);
      const colors = await page.locator('.diagnostics-page dd').first().evaluate(element => [getComputedStyle(element).color, getComputedStyle(element.closest('section')).backgroundColor]);
      check(colors[0] !== colors[1], `${theme}: text and card colors differ`);
      results.push(theme);
    }
    await open('/#/diagnostics', null);
    await page.locator('.diagnostics-page dt', { hasText: /^Rendering$/ }).waitFor();
    check(await diagnosticsRow('Rendering') === 'GPU', 'Automatic shows GPU');
    check(await diagnosticsRow('Rendering reason') === 'Automatic: Qt uses the GPU', 'Automatic reason');
    return `PASS: Graphics rendering row (search, save, restart note, fallback note and clear) and Diagnostics rows in ${results.join(' and ')} themes`;
  } finally {
    await page.evaluate(items => { delete window.pywebview; for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value); }, old);
    await page.goto(url);
  }
}
