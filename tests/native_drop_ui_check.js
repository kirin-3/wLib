// SPDX-License-Identifier: GPL-3.0-or-later
// Desktop drop UI check (support-game-drag-and-drop): mock native drops route
// to Add game, Import folder, Install from archive and the game editor's cover
// or screenshots;
// refused drops keep drafts; nothing launches, imports, installs or writes a
// cover before the user confirms; pickers stay; a browser file drop never
// navigates. Runs in dark and light themes, at 150% scale and in TV mode.
// Run against the Vite mock app:
//   playwright-cli run-code --filename tests/native_drop_ui_check.js
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const keys = ['wlib-mock-games', 'wlib-mock-settings', 'wlib-theme', 'wlib-library-view-state', 'wlib-add-game-draft', 'wlib-tv-mode', 'wlib-interface-scale', 'wlib-mock-own-screenshots', 'wlib-mock-screenshot-delay'];
  const old = await page.evaluate(ks => ks.map(k => localStorage.getItem(k)), keys);
  const calls = [];
  const onConsole = msg => {
    const match = /Mocking call to (\w+)/.exec(msg.text());
    if (match) calls.push(match[1]);
  };
  page.on('console', onConsole);

  const drop = (items, rejected = 0) => page.evaluate(([i, r]) => window.__wlibMockNativeDrop(i, r), [items, rejected]);
  const toast = text => page.locator('[role="status"], [role="alert"]').filter({ hasText: text }).first();
  const dismissToasts = async () => {
    await page.evaluate(() => document.querySelectorAll('.toast button[aria-label="Dismiss notification"]').forEach(b => b.click()));
    await page.locator('.toast').first().waitFor({ state: 'detached' }).catch(() => undefined);
  };
  const writes = ['launch_game', 'add_game', 'import_games', 'install_archive', 'set_game_cover_file', 'choose_game_cover', 'add_dropped_screenshot'];
  const noWrites = (step) => {
    const done = calls.filter(c => writes.includes(c));
    check(done.length === 0, `${step}: unexpected calls ${done.join(', ')}`);
  };
  const start = async (profile) => {
    await page.evaluate(({ theme: t, scale, tv }) => {
      localStorage.setItem('wlib-theme', t);
      localStorage.setItem('wlib-interface-scale', scale);
      if (tv) localStorage.setItem('wlib-tv-mode', 'on');
      else localStorage.removeItem('wlib-tv-mode');
      localStorage.setItem('wlib-mock-games', JSON.stringify([
        { id: 1, title: 'First Game', exe_path: '/games/First/First.exe', version: '1.0' },
        { id: 2, title: 'Second Game', exe_path: '/games/Second/Second.exe', version: '2.0' },
      ]));
      localStorage.removeItem('wlib-library-view-state');
      localStorage.removeItem('wlib-add-game-draft');
      localStorage.removeItem('wlib-mock-own-screenshots');
    }, profile);
    await page.goto(new URL('/#/', url).toString());
    await page.reload();
    await page.getByText('First Game').first().waitFor();
    await page.waitForFunction(() => typeof window.__wlibMockNativeDrop === 'function');
    calls.length = 0;
  };

  const closeAddGame = async () => {
    const dialog = page.getByRole('dialog', { name: 'Add game' });
    await dialog.getByRole('button', { name: 'Close' }).first().click().catch(() => page.keyboard.press('Escape'));
    const discard = page.getByRole('button', { name: 'Discard' });
    if (await discard.isVisible().catch(() => false)) await discard.click();
    await dialog.waitFor({ state: 'hidden' });
  };

  try {
    const profiles = [
      { theme: 'dark', scale: '100', tv: false },
      { theme: 'light', scale: '100', tv: false },
      { theme: 'dark', scale: '150', tv: false },
      { theme: 'dark', scale: '100', tv: true },
    ];
    for (const profile of profiles) {
      await start(profile);

      // 1. A game file opens Add game with the file filled; the game never starts.
      await drop([{ path: '/drop/ゲーム 1/My Game.exe', kind: 'game' }]);
      const add = page.getByRole('dialog', { name: 'Add game' });
      await add.waitFor();
      await page.waitForFunction(() => document.querySelector('#add-game-exe')?.value === '/drop/ゲーム 1/My Game.exe');
      check(await add.getByRole('button', { name: 'Browse' }).isVisible(), 'Add game Browse is missing');

      // 2. A second game file is refused: the draft's file stays.
      await drop([{ path: '/drop/Other.exe', kind: 'game' }]);
      await toast('already has a game file').waitFor();
      check(await page.locator('#add-game-exe').inputValue() === '/drop/ゲーム 1/My Game.exe', 'draft file changed');
      // 3. A folder is the wrong item for Add game: refused, draft kept.
      await drop([{ path: '/drop/Games', kind: 'folder' }]);
      await toast('dialog takes a game file').waitFor();
      check(await add.isVisible(), 'Add game closed on a refused drop');
      // Toasts stay above the footer, so close them to reach the fields below them.
      await dismissToasts();

      // 4. An image becomes the draft's cover preview; Remove takes it away.
      await drop([{ path: '/drop/cover.png', kind: 'image' }]);
      await add.getByTestId('add-game-dropped-cover').waitFor();
      check(await add.locator('.add-game-preview-cover img').count() === 1, 'draft cover preview missing');
      await add.getByTestId('add-game-remove-dropped-cover').click();
      await add.getByTestId('add-game-dropped-cover').waitFor({ state: 'hidden' });
      await add.getByRole('button', { name: 'Choose image file…' }).click();
      await add.getByTestId('add-game-dropped-cover').filter({ hasText: 'picked.png' }).waitFor();
      await add.getByTestId('add-game-remove-dropped-cover').click();
      noWrites('Add game');
      await closeAddGame();
      await dismissToasts();

      // 5. A folder opens Import folder with its scan; nothing imports yet.
      await drop([{ path: '/scan', kind: 'folder' }]);
      const imp = page.getByRole('dialog', { name: 'Import folder' });
      await imp.waitFor();
      check(await imp.getByLabel('Games folder').inputValue() === '/scan', 'Import folder path not set');
      check(await imp.getByRole('button', { name: 'Browse' }).isVisible(), 'Import folder Browse is missing');
      // A second folder while the scan shows is refused.
      await drop([{ path: '/scan2', kind: 'folder' }]);
      await toast('Import folder already shows a folder').waitFor();
      check(await imp.getByLabel('Games folder').inputValue() === '/scan', 'Import folder path changed');
      await page.keyboard.press('Escape');
      await imp.waitFor({ state: 'hidden' });
      noWrites('Import folder');
      await dismissToasts();

      // 6. An archive opens Install from archive with it; nothing installs yet.
      await drop([{ path: '/drop/Game-1.0.part1.rar', kind: 'archive' }, { path: '/drop/Game-1.0.part2.rar', kind: 'archive' }]);
      const inst = page.getByRole('dialog', { name: 'Install from archive' });
      await inst.waitFor();
      await page.waitForFunction(() => document.querySelector('#install-archive-file')?.value === '/drop/Game-1.0.part1.rar');
      check(await inst.getByRole('button', { name: 'Browse' }).isVisible(), 'Install Browse is missing');
      await page.keyboard.press('Escape');
      await inst.waitFor({ state: 'hidden' });
      noWrites('Install from archive');
      await dismissToasts();

      // 6b. The waiting installer takes a single game file; a script is refused.
      await page.evaluate(() => window.dispatchEvent(new CustomEvent('wlib-install-archive', { detail: {} })));
      await inst.waitFor();
      await drop([{ path: '/drop/Game.sh', kind: 'game' }]);
      await toast('cannot install this file type').waitFor();
      check(await page.locator('#install-archive-file').inputValue() === '', 'a script filled the installer');
      await dismissToasts();
      await drop([{ path: '/drop/My_Game-1.2.exe', kind: 'game' }]);
      await page.waitForFunction(() => document.querySelector('#install-archive-file')?.value === '/drop/My_Game-1.2.exe');
      await inst.getByTestId('single-file-note').waitFor();
      await page.keyboard.press('Escape');
      await inst.waitFor({ state: 'hidden' });
      noWrites('Single game file');
      await dismissToasts();

      // 7. Refused on Library: an image without a game, a mixed drop, a remote link.
      await drop([{ path: '/drop/cover.png', kind: 'image' }]);
      await toast('Choose image file').waitFor();
      await dismissToasts();
      // Several images need an open game: Library has none.
      await drop([{ path: '/drop/a.png', kind: 'image' }, { path: '/drop/b.png', kind: 'image' }]);
      await toast('open the game and drop them there').waitFor();
      await drop([{ path: '/drop/Games', kind: 'folder' }, { path: '/drop/Game.zip', kind: 'archive' }]);
      await toast('Drop one type of item at a time').waitFor();
      await drop([{ path: '/drop/Game.exe', kind: 'game' }], 1);
      await toast('Only files and folders on this computer').waitFor();
      check(await page.locator('[role="dialog"][aria-modal="true"]').count() === 0, 'a refused drop opened a dialog');
      await dismissToasts();

      // 8. A drop event delivered twice is used once.
      const opened = await page.evaluate(() => {
        const detail = { token: 'dup-token', items: [{ name: 'Games', kind: 'folder' }], count: 1, rejected: 0, error_code: '', error: '' };
        window.dispatchEvent(new CustomEvent('wlib-native-drop', { detail }));
        window.dispatchEvent(new CustomEvent('wlib-native-drop', { detail }));
        return true;
      });
      check(opened, 'duplicate dispatch failed');
      await toast('no longer valid').waitFor(); // the mock never issued this token
      await page.waitForTimeout(300);
      check(await page.locator('.toast').filter({ hasText: 'no longer valid' }).count() === 1, 'duplicate drop used twice');
      await dismissToasts();

      // 9. Game editor: a dropped image is only a preview until "Use this cover".
      await page.getByText('First Game').first().click();
      const detail = page.getByRole('dialog', { name: 'First Game' });
      await detail.waitFor();
      await drop([{ path: '/drop/new cover.png', kind: 'image' }]);
      await detail.getByTestId('detail-dropped-cover-bar').waitFor();
      check(await page.evaluate(() => document.activeElement?.getAttribute('data-testid')) === 'detail-dropped-cover-use', 'focus is not on Use this cover');
      let games = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games')));
      check(!games.find(g => g.id === 1).cover_local_url, 'cover written before Use');
      // Cancel changes nothing.
      await detail.getByTestId('detail-dropped-cover-cancel').focus();
      await page.keyboard.press('Enter');
      await detail.getByTestId('detail-dropped-cover-bar').waitFor({ state: 'hidden' });
      check(await page.evaluate(() => !!document.activeElement?.closest('[aria-labelledby="game-detail-title"]')), 'focus left the editor after Cancel');
      games = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games')));
      check(!games.find(g => g.id === 1).cover_local_url, 'Cancel wrote a cover');
      // A game file is the wrong item for the editor.
      await drop([{ path: '/drop/Game.exe', kind: 'game' }]);
      await toast('dialog takes an image').waitFor();
      // Use writes it for this game only.
      await drop([{ path: '/drop/new cover.png', kind: 'image' }]);
      await detail.getByTestId('detail-dropped-cover-use').click();
      await detail.getByTestId('detail-dropped-cover-bar').waitFor({ state: 'hidden' });
      games = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games')));
      check(!!games.find(g => g.id === 1).cover_local_url, 'cover not written after Use');
      check(!games.find(g => g.id === 2).cover_local_url, 'other game changed');

      // 9b. "Add to screenshots" adds the same image to the gallery instead.
      const shots = detail.locator('[data-own-item]');
      check(await shots.count() === 0, 'game already has own screenshots');
      await drop([{ path: '/drop/first shot.png', kind: 'image' }]);
      await detail.getByTestId('detail-dropped-cover-screenshot').click();
      await detail.getByTestId('detail-dropped-cover-bar').waitFor({ state: 'hidden' });
      await shots.first().waitFor();
      check(await shots.count() === 1, 'the dropped image is not a screenshot');
      check(!calls.includes('add_game_screenshot') && calls.includes('add_dropped_screenshot'), 'wrong call for the dropped image');
      check(await page.evaluate(() => !!document.activeElement?.closest('[aria-labelledby="game-detail-title"]')), 'focus left the editor after Add to screenshots');
      // Several images become screenshots at once; a refused one is named.
      await dismissToasts();
      await drop([
        { path: '/drop/a.png', kind: 'image' },
        { path: '/drop/notes.png', kind: 'image', refuse: 'The file is not an image wLib can use.' },
        { path: '/drop/b.png', kind: 'image' },
      ]);
      await toast('2 screenshots added').waitFor();
      await toast('notes.png').waitFor();
      check(await shots.count() === 3, `expected 3 own screenshots, found ${await shots.count()}`);
      check(await detail.getByTestId('detail-dropped-cover-bar').count() === 0, 'several images opened the cover preview');
      await dismissToasts();
      // Images with another item are refused as a whole.
      await drop([{ path: '/drop/c.png', kind: 'image' }, { path: '/drop/Game.exe', kind: 'game' }]);
      await toast('Drop one type of item at a time').waitFor();
      check(await shots.count() === 3, 'a mixed drop added a screenshot');
      await dismissToasts();
      // Several slow images show "Adding…". One image dropped meanwhile waits in the bar and is not lost.
      await page.evaluate(() => localStorage.setItem('wlib-mock-screenshot-delay', '900'));
      await drop([{ path: '/drop/d.png', kind: 'image' }, { path: '/drop/e.png', kind: 'image' }]);
      await detail.getByTestId('screenshots-add').filter({ hasText: 'Adding…' }).waitFor({ timeout: 800 });
      await toast('2 screenshots added').waitFor();
      check(await shots.count() === 5, `expected 5 own screenshots, found ${await shots.count()}`);
      await drop([{ path: '/drop/f.png', kind: 'image' }]);
      const toShots = detail.getByTestId('detail-dropped-cover-screenshot');
      await toShots.waitFor();
      await page.evaluate(() => localStorage.setItem('wlib-mock-choose-screenshots', JSON.stringify([{ name: 'g.png', url: 'data:image/gif;base64,R0lGODlhAQABAAAAACw=' }])));
      await detail.getByTestId('screenshots-add').click();
      check(await toShots.isDisabled(), 'Add to screenshots works while another add runs');
      await page.waitForFunction(() => document.querySelectorAll('[data-own-item]').length === 6);
      await page.waitForFunction(() => document.querySelector('[data-testid="detail-dropped-cover-screenshot"]')?.disabled === false);
      await page.evaluate(() => { localStorage.removeItem('wlib-mock-screenshot-delay'); localStorage.removeItem('wlib-mock-choose-screenshots'); });
      await toShots.click();
      await page.waitForFunction(() => document.querySelectorAll('[data-own-item]').length === 7);
      await dismissToasts();
      // A staged cover is dropped when the editor closes.
      await drop([{ path: '/drop/third.png', kind: 'image' }]);
      await detail.getByTestId('detail-dropped-cover-bar').waitFor();
      await page.keyboard.press('Escape');
      const discard = page.getByRole('button', { name: 'Discard' });
      if (await discard.isVisible().catch(() => false)) await discard.click();
      await detail.waitFor({ state: 'hidden' });
      await page.getByText('Second Game').first().click();
      const second = page.getByRole('dialog', { name: 'Second Game' });
      await second.waitFor();
      check(await second.getByTestId('detail-dropped-cover-bar').count() === 0, 'stale cover shown on another game');
      games = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games')));
      check(!games.find(g => g.id === 2).cover_local_url, 'stale cover written');
      await page.keyboard.press('Escape');
      await second.waitFor({ state: 'hidden' });
      await dismissToasts();

      // 10. A browser file drop never navigates the page.
      const before = page.url();
      const prevented = await page.evaluate(() => {
        const data = new DataTransfer();
        data.items.add(new File(['x'], 'game.exe'));
        const over = new DragEvent('dragover', { dataTransfer: data, cancelable: true, bubbles: true });
        const dropped = new DragEvent('drop', { dataTransfer: data, cancelable: true, bubbles: true });
        document.body.dispatchEvent(over);
        document.body.dispatchEvent(dropped);
        return over.defaultPrevented && dropped.defaultPrevented;
      });
      check(prevented, 'browser file drop not prevented');
      check(page.url() === before, 'page navigated');
      await toast('Drop files on the wLib desktop app').waitFor();

      // Only explicit Use wrote a cover; nothing launched, imported or installed.
      const unexpected = calls.filter(c => ['launch_game', 'add_game', 'import_games', 'install_archive', 'set_game_cover_file'].includes(c));
      check(unexpected.length === 0, `unexpected writes: ${unexpected.join(', ')}`);
    }
    // A delayed bridge response belongs to the exact draft that accepted it.
    await page.evaluate(() => localStorage.setItem('wlib-mock-settings', JSON.stringify({ library_folders: ['/games'], library_folder: '/games' })));
    await start(profiles[0]);
    const draft = page.getByRole('dialog', { name: 'Add game' });
    await page.keyboard.press('Control+n');
    await draft.waitFor();
    await page.evaluate(async () => {
      // Use the same module instance even after Vite added a hot-reload timestamp.
      const loaded = performance.getEntriesByType('resource').map(entry => entry.name)
        .find(name => new URL(name).pathname === '/src/services/api.ts');
      const { api } = await import(loaded || '/src/services/api.ts');
      const take = api.useNativeDrop.bind(api);
      api.useNativeDrop = async (...args) => {
        api.useNativeDrop = take;
        const reply = await take(...args);
        return new Promise(resolve => { window.releaseDrop = () => resolve(reply); });
      };
    });
    await drop([{ path: '/drop/late.png', kind: 'image' }]);
    await page.waitForFunction(() => !!window.releaseDrop, null, { timeout: 3000 });
    await page.keyboard.press('Escape');
    await draft.waitFor({ state: 'hidden' });
    await page.keyboard.press('Control+n');
    await draft.waitFor();
    await draft.locator('#add-game-title').fill('New draft');
    await page.evaluate(() => window.releaseDrop());
    await toast('drop target changed').waitFor();
    check(!await draft.getByTestId('add-game-dropped-cover').count(), 'late cover leaked into a new draft');

    // Canceling a dropped archive restores the staged cover. Only Save commits it.
    await drop([{ path: '/drop/accepted.png', kind: 'image' }]);
    await draft.getByTestId('add-game-dropped-cover').waitFor();
    await draft.getByRole('button', { name: 'Install from archive' }).click();
    await page.locator('#install-archive-file').waitFor();
    await drop([{ path: '/drop/Another-1.0.zip', kind: 'archive' }]);
    const title = page.getByPlaceholder('Game title', { exact: true });
    await title.waitFor();
    check(await title.inputValue() === 'New draft', 'archive drop replaced the seed');
    await page.getByRole('button', { name: 'Cancel', exact: true }).click();
    await draft.getByTestId('add-game-dropped-cover').filter({ hasText: 'accepted.png' }).waitFor();
    noWrites('archive cancel');
    await draft.getByRole('button', { name: 'Save to library' }).click();
    await draft.waitFor({ state: 'hidden' });
    const saved = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games')));
    check(saved.length === 3 && saved.find(g => g.title === 'New draft')?.cover_local_url, 'draft cover not saved');
    // A confirmed archive install saves the cover on exactly one new game.
    await page.keyboard.press('Control+n');
    await draft.waitFor();
    await draft.locator('#add-game-title').fill('Installed draft');
    await drop([{ path: '/drop/installed.png', kind: 'image' }]);
    await draft.getByTestId('add-game-dropped-cover').waitFor();
    await draft.getByRole('button', { name: 'Install from archive' }).click();
    await page.locator('#install-archive-file').waitFor();
    await drop([{ path: '/drop/Install-1.0.zip', kind: 'archive' }]);
    await dismissToasts();
    await page.getByRole('button', { name: 'Install game', exact: true }).click({ timeout: 6000 });
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-games')).length === 4, null, { timeout: 8000 });
    const installed = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games')));
    check(installed.find(g => g.title === 'Installed draft')?.cover_local_url, 'archive lost its local cover');
    return 'native drop UI check passed';
  } finally {
    page.off('console', onConsole);
    await page.evaluate(([ks, vs]) => ks.forEach((k, i) => vs[i] === null ? localStorage.removeItem(k) : localStorage.setItem(k, vs[i])), [keys, old]);
  }
}
