// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code --filename tests/network_policy_ui_check.js.
async page => {
  const initial = page.url();
  const viewport = page.viewportSize();
  const keys = ['wlib-theme', 'wlib-interface-scale', 'wlib-mock-games', 'wlib-mock-platform', 'wlib-mock-settings', 'wlib-ui-motion'];
  const saved = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const remote = /^https?:\/\/(?!(?:127\.0\.0\.1|localhost)(?:[:/]|$))/i;
  const requests = [];
  const intercept = route => {
    requests.push(route.request().url());
    return route.fulfill({
      contentType: 'image/svg+xml',
      body: '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"/>',
    });
  };
  const go = async hash => {
    await page.goto(new URL('/#/' + hash, initial).href);
    await page.reload();
  };
  const toggle = async id => {
    const input = page.locator('#settings-' + id);
    await input.waitFor({state: 'visible', timeout: 5000});
    await input.focus({timeout: 5000});
    await input.press('Space');
  };
  const waitSettings = async fields => page.waitForFunction(fields => {
    const actual = JSON.parse(localStorage.getItem('wlib-mock-settings'));
    return Object.keys(fields).every(key => JSON.stringify(actual[key]) === JSON.stringify(fields[key]));
  }, fields, {timeout: 5000}).catch(async () => {
    const settings = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-settings')));
    throw Error('Expected ' + JSON.stringify(fields) + ' got ' + JSON.stringify(Object.fromEntries(Object.keys(fields).map(key => [key, settings[key]]))));
  });
  const policy = detail => page.evaluate(detail => {
    window.dispatchEvent(new CustomEvent('wlib-network-policy-changed', {detail}));
  }, detail);
  await page.route(remote, intercept);
  try {
    await page.setViewportSize({width: 1400, height: 910});
    for (const platform of ['linux', 'windows']) {
      await page.evaluate(platform => {
        localStorage.setItem('wlib-ui-motion', 'off');
        localStorage.setItem('wlib-theme', platform === 'windows' ? 'light' : 'dark');
        localStorage.setItem('wlib-interface-scale', platform === 'windows' ? '110' : '100');
        localStorage.setItem('wlib-mock-platform', platform);
        localStorage.setItem('wlib-mock-settings', JSON.stringify({sources_off: ['steam'], local_only: false}));
        localStorage.setItem('wlib-mock-games', '[]');
      }, platform);
      await go('settings');
      const search = page.locator('#settings-search-desktop');
      await search.fill('offline');
      await page.getByTestId('settings-local-only').waitFor({timeout: 5000});
      await toggle('local-only');
      await waitSettings({local_only: true, sources_off: ['steam']});
      await search.fill('synchronized');
      await page.getByTestId('settings-sources-override-enabled').waitFor({timeout: 5000});
      await search.clear();
      await toggle('sources-override-enabled');
      await waitSettings({sources_override_enabled: true, sources_off: ['steam']});
      await page.getByTestId('settings-site-override-vndb').waitFor({timeout: 5000});
      check(await page.locator('[data-testid^="settings-site-override-"]:visible').count() === 8,
        platform + ' must show all eight override switches');
      await search.fill('vndb');
      await toggle('site-override-vndb');
      await search.clear();
      await waitSettings({sources_off_override: ['vndb'], sources_off: ['steam']});
      // Simulate a sync pull while the Settings page still has the override selected.
      await page.evaluate(() => {
        const settings = JSON.parse(localStorage.getItem('wlib-mock-settings'));
        localStorage.setItem('wlib-mock-settings', JSON.stringify({...settings, sources_off: ['lc']}));
      });
      await policy({sources_off: ['lc'], effective_sources_off: ['vndb'], local_only: true});
      check(!await page.locator('#settings-site-lc').isChecked(), platform + ' stale shared sites');
      await page.getByRole('button', {name: 'Use the synced list'}).click({timeout: 5000});
      await waitSettings({sources_override_enabled: false, sources_off: ['lc'], local_only: true});
      await page.evaluate(() => {
        localStorage.setItem('wlib-mock-games', JSON.stringify([{
          id: 902, title: 'Policy demo', ownership: 'owned', exe_path: '/fixture/game.sh', version: '1.0', latest_version: '2.0',
          f95_url: 'https://f95zone.to/threads/demo.902/',
          cover_image_path: 'https://preview.f95zone.to/demo-cover.png',
          screenshots: ['https://attachments.f95zone.to/demo-screenshot.png'],
        }]));
      });
      requests.length = 0;
      await go('');
      await page.locator('[data-game-id="902"]').first().getByText('Policy demo', {exact:true}).first().click({timeout: 5000});
      const dialog = page.getByRole('dialog');
      await dialog.getByRole('tab', {name: 'Overview'}).waitFor({timeout: 5000});
      const gallery = dialog.locator('.screenshot-strip img');
      check(await gallery.count() === 0 && !requests.length, platform + ' cold load ' + requests);
      await policy({local_only: false, effective_sources_off: ['lc']});
      await gallery.first().waitFor({timeout: 5000});
      await gallery.first().evaluate(img => img.decode());
      check(requests.some(url => url.includes('demo-screenshot')), platform + ' no enabled gallery');
      await policy({local_only: false, effective_sources_off: ['f95']});
      await gallery.first().waitFor({state: 'detached', timeout: 5000});
      await policy({local_only: false, effective_sources_off: []});
      await gallery.first().waitFor({timeout: 5000});
      await policy({local_only: true, effective_sources_off: []});
      await gallery.first().waitFor({state: 'detached', timeout: 5000});
    }
    for (const allow of [false, true]) {
      await go('updates');
      await page.getByRole('button', {name: 'Download update', exact: true}).click({timeout: 5000});
      const prompt = page.getByRole('dialog', {name: 'Allow network access once?'});
      await prompt.getByRole('button', {name: allow ? 'Allow once' : 'Cancel'}).click({timeout: 5000});
      const picker = page.getByRole('dialog', {name: 'Download update'});
      if (allow) {
        await picker.getByText('Windows/Linux').waitFor({timeout: 5000});
        await picker.getByText('Not searched').waitFor({timeout: 5000});
      } else {
        await picker.getByText(/Not started/).waitFor({timeout: 5000});
        check(!await picker.getByText('Windows/Linux').count(), 'Cancel must leave links unloaded');
      }
      await waitSettings({local_only: true});
    }
    return 'Passed cancellation, one-time access, Linux and Windows mock settings, masked sync, cold loads and live gallery changes';
  } finally {
    await page.evaluate(saved => {
      for (const [key, value] of saved) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, saved);
    await page.unroute(remote, intercept);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(initial);
    await page.reload();
  }
}
