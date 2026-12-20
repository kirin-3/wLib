// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code --filename tests/diagnostics_source_health_ui_check.js.
// Verifies the Diagnostics Sources table in the mock UI.
async page => {
  const check = (value, message) => { if (!value) throw new Error(message); };
  const previousUrl = page.url();
  const keys = ['wlib-ui-motion', 'wlib-mock-platform', 'wlib-mock-source-health', 'wlib-mock-settings'];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const errors = [];
  page.on('pageerror', error => errors.push(String(error)));

  try {
    await page.evaluate(() => {
      delete window.pywebview;
      localStorage.setItem('wlib-ui-motion', 'off');
      localStorage.setItem('wlib-mock-platform', 'linux');
      localStorage.setItem('wlib-mock-source-health', 'lc-signin');
      localStorage.removeItem('wlib-mock-settings');
    });
    await page.goto(new URL('/#/diagnostics', previousUrl).toString());
    await page.reload();
    await page.getByTestId('diagnostics-sources').waitFor({timeout: 8000});

    const lcRow = await page.getByTestId('diagnostics-source-lc').innerText();
    check(lcRow.includes('LewdCorner') && lcRow.includes('Sign in to LewdCorner'), `LC row: ${lcRow}`);
    const vndbRow = await page.getByTestId('diagnostics-source-vndb').innerText();
    check(vndbRow.includes('VNDB') && vndbRow.includes('OK'), `VNDB row: ${vndbRow}`);
    const steamRow = await page.getByTestId('diagnostics-source-steam').innerText();
    check(steamRow.includes('Steam') && steamRow.includes('Never checked'), `Steam row: ${steamRow}`);
    const itchRow = await page.getByTestId('diagnostics-source-itch').innerText();
    check(itchRow.includes('itch.io') && itchRow.includes('Read only from the catalog'), `itch row: ${itchRow}`);
    const asRow = await page.getByTestId('diagnostics-source-animesharing').innerText();
    check(asRow.includes('Anime-Sharing') && asRow.includes('Read only from the catalog'), `Anime-Sharing row: ${asRow}`);

    check(errors.length === 0, `page errors: ${errors.join('; ')}`);
    const dlsiteRow = await page.getByTestId('diagnostics-source-dlsite').innerText();
    check(dlsiteRow.includes('Not read by update checks') && !dlsiteRow.includes('catalog'), `DLsite row: ${dlsiteRow}`);
    return 'PASS: Diagnostics Sources table (LC failure, VNDB OK, Steam never checked, itch/Anime-Sharing catalog only, DLsite not read by checks)';
  } finally {
    await page.evaluate(previous => {
      for (const [key, value] of previous) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    await page.goto(previousUrl);
  }
}
