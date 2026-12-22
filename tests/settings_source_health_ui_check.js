// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code --filename tests/settings_source_health_ui_check.js.
// Verifies the muted source-health line under site switches in Settings:
// LC sign-in failure shows with time, healthy VNDB shows no line, turning LC off hides the line.
async page => {
  const check = (value, message) => { if (!value) throw new Error(message); };
  const previousUrl = page.url();
  const keys = [
    'wlib-ui-motion', 'wlib-mock-platform', 'wlib-mock-settings',
    'wlib-mock-source-health', 'wlib-mock-source-health-seen',
  ];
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
    await page.goto(new URL('/#/settings', previousUrl).toString());
    await page.reload();
    // Sites is closed by default: its heading must say that a site needs the user.
    const sitesToggle = page.locator('#source-sites .settings-group-toggle');
    const openSites = async () => { await sitesToggle.waitFor(); if (await sitesToggle.getAttribute('aria-expanded') !== 'true') await sitesToggle.click(); };
    await page.locator('#source-sites-summary').getByText('LewdCorner needs attention · 8 of 8 on').waitFor();
    check(await page.locator('#source-sites-summary svg').count() === 1, 'The closed Sites group has no warning icon');
    await openSites();
    const lcHealth = page.getByTestId('settings-site-health-lc');
    await lcHealth.waitFor({timeout: 8000});
    const text = (await lcHealth.innerText()).trim();
    const expectedTime = await page.evaluate(() => {
      const d = new Date('2026-12-20T14:02:00Z');
      return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
    });
    check(text.includes('Sign in to LewdCorner in the browser with the wLib extension'), `LC line wording: ${text}`);
    check(text.includes(expectedTime), `LC line time ${expectedTime}: ${text}`);

    // The user can fix a sign-in: warning colour, an icon and a link to the site.
    const colour = name => page.evaluate(name => { const el = document.body.appendChild(document.createElement('i')); el.style.color = `var(${name})`; const value = getComputedStyle(el).color; el.remove(); return value; }, name);
    const shown = locator => locator.evaluate(el => getComputedStyle(el).color);
    check(await shown(lcHealth) === await colour('--warning-text') && await lcHealth.locator('svg').count() === 1, 'LC sign-in is not a warning');
    await page.evaluate(() => { window.pywebview = { api: { open_in_browser: url => { window.__opened = url; return { success: true }; } } }; });
    await lcHealth.getByRole('button', { name: 'Open LewdCorner' }).click();
    await page.waitForFunction(() => window.__opened === 'https://lewdcorner.com/');
    await page.evaluate(() => { delete window.pywebview; });

    // VNDB has no failure -> no status line.
    check(await page.getByTestId('settings-site-health-vndb').count() === 0, 'VNDB shows no status line');

    // Turning LewdCorner off hides its status line.
    await page.locator('#settings-site-lc').click({force: true});
    await lcHealth.waitFor({state: 'detached', timeout: 6000});

    // Turning LewdCorner back on brings the status line back.
    await page.locator('#settings-site-lc').click({force: true});
    await lcHealth.waitFor({timeout: 6000});

    // Nothing to do but wait: muted, no icon, no link.
    await page.evaluate(() => localStorage.setItem('wlib-mock-source-health', 'vndb-note'));
    await page.reload();
    await openSites();
    const vndbHealth = page.getByTestId('settings-site-health-vndb');
    await vndbHealth.waitFor({ timeout: 8000 });
    check(await shown(vndbHealth) === await colour('--text-muted') && await vndbHealth.locator('svg, button').count() === 0, 'A temporary failure is not muted');

    check(errors.length === 0, `page errors: ${errors.join('; ')}`);
    return 'PASS: Settings site health line (LC sign-in with time, healthy VNDB hidden, turned-off LC hidden)';
  } finally {
    await page.evaluate(previous => {
      for (const [key, value] of previous) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    await page.goto(previousUrl);
  }
}
