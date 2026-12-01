// SPDX-License-Identifier: GPL-3.0-or-later
async page => {
  const originalUrl = page.url();
  const keys = ['wlib-mock-games', 'wlib-theme', 'wlib-ui-motion', 'wlib-mock-platform', 'wlib-mock-download-demo'];
  const original = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  try {
    for (const theme of ['light', 'dark']) {
      await page.evaluate(theme => {
        localStorage.setItem('wlib-theme', theme);
        localStorage.setItem('wlib-ui-motion', 'off');
        localStorage.setItem('wlib-mock-platform', 'linux');
        localStorage.setItem('wlib-mock-download-demo', '1');
        localStorage.setItem('wlib-mock-games', JSON.stringify(Array.from({length: 9}, (_, index) => ({
          id: 71 + index,
          title: index === 8 ? 'F95 hand-off fixture' : `Queue fixture ${index + 1}`,
          exe_path: '', version: '', latest_version: '',
        }))));
      }, theme);
      await page.goto(new URL('/#/downloads', originalUrl).toString());
      await page.reload();
      const row = page.getByTestId('section-needs').getByTestId('download-row').filter({hasText: 'F95 hand-off fixture'});
      await row.getByText('Continue in browser to get a new download link.', {exact: true}).waitFor();
      const button = row.getByRole('button', {name: 'Continue in browser', exact: true});
      if (!await button.isVisible() || !await button.isEnabled()) throw new Error(`${theme}: Continue in browser is unavailable`);
      if (await page.locator('html').evaluate(html => html.classList.contains('light')) !== (theme === 'light')) {
        throw new Error(`${theme}: theme did not apply`);
      }
      await row.getByRole('button', {name: 'Choose another', exact: true}).focus();
      await page.keyboard.press('Shift+Tab');
      if (!await button.evaluate(element => element === document.activeElement && element.matches(':focus-visible'))) {
        throw new Error(`${theme}: keyboard tabbing did not visibly focus Continue in browser`);
      }
      await page.keyboard.press('Enter');
      await button.waitFor({state: 'hidden'});
      await page.getByTestId('download-row').filter({hasText: 'F95 hand-off fixture'}).waitFor();
    }
    return 'Continue in browser renders, takes keyboard focus, and retries the download in light and dark themes.';
  } finally {
    await page.evaluate(original => {
      for (const [key, value] of original) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, original);
    await page.goto(originalUrl);
  }
}
