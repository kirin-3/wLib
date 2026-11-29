// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code --filename tests/download_folder_ui_check.js.
// Verifies Settings > Downloads ("Browser downloads folder" + "In-app download folder"),
// Settings search ("torrent"), save & refusal feedback, and Downloads page missing-root
// notices, controller focus, light/dark themes, 150% scale, cancel & confirm forget.
async page => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const baseUrl = page.url();
  const keys = [
    'wlib-mock-settings',
    'wlib-mock-platform',
    'wlib-mock-games',
    'wlib-mock-missing-download-roots',
    'wlib-theme',
    'wlib-interface-scale',
    'wlib-ui-motion',
  ];
  const saved = await page.evaluate(ks => ks.map(k => [k, localStorage.getItem(k)]), keys);
  const go = async (hash) => {
    const next = new URL(baseUrl);
    next.hash = hash;
    await page.goto(next.toString());
    await page.reload();
  };
  const errors = [];
  page.on('pageerror', err => errors.push(String(err)));
  try {
    await page.setViewportSize({ width: 1280, height: 860 });

    // --- 1. Settings: label rename, search ("torrent"), valid save, refusal next to field ---
    await page.evaluate(() => {
      delete window.pywebview;
      localStorage.setItem('wlib-mock-platform', 'linux');
      localStorage.setItem('wlib-theme', 'dark');
      localStorage.setItem('wlib-interface-scale', '100');
      localStorage.setItem('wlib-ui-motion', 'off');
      localStorage.setItem('wlib-mock-settings', JSON.stringify({
        library_folder: '/mnt/library',
        library_folders: ['/mnt/library'],
      }));
      localStorage.removeItem('wlib-mock-missing-download-roots');
    });
    await go('/settings');

    const browserRow = page.locator('[data-settings-row="library-downloads-static-3"]');
    await browserRow.waitFor({ state: 'visible' });
    check((await browserRow.innerText()).includes('Browser downloads folder'), 'Old row renamed to Browser downloads folder');

    const inAppRow = page.locator('[data-settings-row="in-app-download-folder"]');
    await inAppRow.waitFor({ state: 'visible' });
    check((await inAppRow.innerText()).includes('In-app download folder'), 'New row labeled In-app download folder');

    // Settings search finds the row by "torrent".
    const search = page.locator('#settings-search-desktop');
    await search.fill('torrent');
    await inAppRow.waitFor({ state: 'visible' });
    await search.fill('');

    // Valid save persists in mock settings.
    const input = page.locator('#settings-in-app-download-folder');
    await input.fill('/mnt/games');
    await input.press('Enter');
    await page.waitForFunction(() => {
      try {
        const s = JSON.parse(localStorage.getItem('wlib-mock-settings') || '{}');
        return s.in_app_download_folder === '/mnt/games';
      } catch { return false; }
    });

    // Mocked refusal (inside library folder) shows next to the field and keeps old saved value.
    await input.fill('/mnt/library/sub');
    await input.press('Enter');
    await inAppRow.getByText(/cannot be inside your library folder/i).waitFor({ state: 'visible', timeout: 5000 });
    const persistedAfterRefusal = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-settings') || '{}').in_app_download_folder);
    check(persistedAfterRefusal === '/mnt/games', `Refusal must keep old value, got ${persistedAfterRefusal}`);

    // --- 2. Downloads page: light + dark themes, 150% scale, notices, controller focus, cancel & confirm forget ---
    for (const theme of ['light', 'dark']) {
      await page.evaluate(t => {
        delete window.pywebview;
        localStorage.setItem('wlib-theme', t);
        localStorage.setItem('wlib-interface-scale', '150');
        localStorage.setItem('wlib-ui-motion', 'off');
        localStorage.setItem('wlib-mock-missing-download-roots', '1');
        localStorage.setItem('wlib-mock-games', JSON.stringify([
          { id: 1, title: 'Missing Drive Game', exe_path: '/games/missing/game.sh', version: '0.8', latest_version: '0.9' },
        ]));
      }, theme);
      await go('/downloads');

      const notices = page.getByTestId('missing-download-root');
      await notices.first().waitFor({ state: 'visible', timeout: 8000 });
      check(await notices.count() === 2, `${theme}: expected 2 missing-root notices, got ${await notices.count()}`);

      const currentNotice = notices.filter({ hasText: '/mnt/games/wLib downloads' });
      const oldNotice = notices.filter({ hasText: '/mnt/old-drive/wLib downloads' });
      check(await currentNotice.getByTestId('missing-root-settings').isVisible(), `${theme}: current root notice links to Settings`);
      check(await currentNotice.getByTestId('forget-download-root').count() === 0, `${theme}: current root notice must not show Forget`);
      check(await oldNotice.getByTestId('forget-download-root').isVisible(), `${theme}: old root notice shows Forget this folder`);

      // Held job shows "Download folder not available".
      const row = page.locator('[data-job-id="mock-missing-root-job"]');
      await row.waitFor({ state: 'visible' });
      check((await row.getByTestId('download-state').innerText()).includes('Download folder not available'), `${theme}: held job shows Download folder not available`);

      // No horizontal overflow at 150% scale.
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 2);
      check(!overflow, `${theme}: no horizontal overflow at 150% scale`);

      // Controller focus lands on the notice's button.
      await page.evaluate(async () => {
        const res = performance.getEntriesByType('resource').map(x => x.name);
        const modUrl = res.find(x => /\/src\/utils\/inputModality\.ts/.test(x));
        if (modUrl) {
          const mod = await import(modUrl);
          mod.setInputModality('controller');
        }
      });
      const forgetBtn = oldNotice.getByTestId('forget-download-root');
      await forgetBtn.focus();
      const focused = await forgetBtn.evaluate(el => document.activeElement === el);
      check(focused, `${theme}: controller focus reached Forget this folder button`);

      // Cancel confirmation keeps both the notice and the queued job.
      await forgetBtn.click();
      const dialog = page.getByRole('dialog');
      await dialog.waitFor({ state: 'visible' });
      check((await dialog.innerText()).includes('1 queued download'), `${theme}: confirmation names queued download count`);
      await dialog.getByRole('button', { name: 'Cancel', exact: true }).click();
      await dialog.waitFor({ state: 'detached' });
      check(await oldNotice.isVisible(), `${theme}: cancel keeps notice`);
      check(await row.isVisible(), `${theme}: cancel keeps queued job`);

      // Confirm forget removes both the notice and the queued job.
      await forgetBtn.click();
      await dialog.waitFor({ state: 'visible' });
      await dialog.getByRole('button', { name: 'Forget this folder', exact: true }).click();
      await dialog.waitFor({ state: 'detached' });
      await page.waitForFunction(() => !document.querySelector('[data-root-path="/mnt/old-drive/wLib downloads"]'));
      await page.waitForFunction(() => !document.querySelector('[data-job-id="mock-missing-root-job"]'));
      check(await currentNotice.isVisible(), `${theme}: current root notice stays`);

      // Link on current root notice opens Settings at #in-app-download-folder.
      await currentNotice.getByTestId('missing-root-settings').click();
      await page.waitForURL(/#\/settings#in-app-download-folder/);
      await page.locator('#in-app-download-folder').waitFor({ state: 'visible' });
    }

    // Detected archive offer text says "Found in your browser downloads folder".
    await page.evaluate(() => {
      localStorage.removeItem('wlib-mock-missing-download-roots');
      localStorage.setItem('wlib-interface-scale', '100');
    });
    await go('/downloads');
    await page.getByRole('heading', { name: 'Downloads' }).waitFor({ state: 'visible' });
    await page.evaluate(() => {
      window.pywebview = {
        api: {
          get_download_queue: async () => ({
            success: true,
            jobs: [],
            queue: {
              max_active: 2, active: 0, hold: '', hold_reason: '', hold_override: false,
              hold_keeps_running: [], speed: 0, peak: 0,
              forecast: { needed: 0, free: 1000, unknown: 0, fits: true, missing: 0 },
              settings: { download_limit_kib: 0, download_max_active: 2, download_pause_while_playing: true, download_pause_on_battery: false },
            },
            seeding: [],
          }),
          get_download_roots_status: async () => ({ success: true, roots: [] }),
          get_running_games: async () => [],
          find_download_offers: async () => ({
            success: true,
            offers: [{
              game_id: 1, game_title: 'Offer Game', installed_version: '1.0', latest_version: '2.0',
              archive_path: '/home/user/Downloads/Offer-2.0.zip', archive_version: '2.0', guessed_title: 'Offer Game', key: 'k1',
            }],
          }),
        },
      };
      window.dispatchEvent(new Event('focus'));
    });
    const offer = page.getByTestId('download-offer');
    await offer.waitFor({ state: 'visible', timeout: 8000 });
    check((await offer.innerText()).includes('Found in your browser downloads folder'), 'Offer says Found in your browser downloads folder');

    check(errors.length === 0, `Unexpected page errors: ${errors.join('; ')}`);
    return 'PASS: in-app download folder setting, search, refusal, missing-root notices, themes, 150% scale, controller focus, cancel/confirm forget, and browser downloads wording';
  } finally {
    await page.evaluate(entries => {
      delete window.pywebview;
      for (const [k, v] of entries) {
        if (v === null) localStorage.removeItem(k);
        else localStorage.setItem(k, v);
      }
    }, saved);
    await page.goto(baseUrl);
  }
}
