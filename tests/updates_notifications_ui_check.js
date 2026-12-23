// SPDX-License-Identifier: GPL-3.0-or-later
// "Desktop notifications" in Updates → Update settings, on Linux and Windows.
// Run with playwright-cli run-code --filename tests/updates_notifications_ui_check.js.
async page => {
  const url = page.url();
  const keys = ['wlib-mock-platform', 'wlib-mock-settings', 'wlib-mock-games'];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  try {
    for (const platform of ['linux', 'windows']) {
      await page.evaluate(platform => {
        delete window.pywebview;
        localStorage.setItem('wlib-mock-platform', platform);
        localStorage.setItem('wlib-mock-settings', '{}');
        localStorage.setItem('wlib-mock-games', '[]');
      }, platform);
      await page.goto(new URL('/#/updates#settings', url).toString()); await page.reload();
      const box = page.getByRole('dialog').getByRole('checkbox', { name: /Desktop notifications/ });
      await box.waitFor();
      if (!await box.isChecked()) throw Error(`${platform}: off by default`);
      await box.click();
      await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-settings') || '{}').update_notifications === false);
      // The Settings search leads there too.
      await page.goto(new URL('/#/settings', url).toString());
      await page.getByRole('searchbox', { name: 'Search settings' }).fill('desktop notification');
      await page.getByText('A desktop message when an update check finds something.').waitFor();
      await page.locator('#settings-download-notifications').waitFor({ state: 'attached' });
    }
    return 'PASS: Desktop notifications on Linux and Windows';
  } finally {
    await page.evaluate(([keys, old]) => keys.forEach((key, i) => old[i] === null ? localStorage.removeItem(key) : localStorage.setItem(key, old[i])), [keys, old]);
    await page.goto(url);
  }
}
