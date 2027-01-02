// SPDX-License-Identifier: GPL-3.0-or-later
// The field for the cover link (sync-own-covers): a path becomes the local
// cover in the game window and in Add game, also with an archive install; bad
// text and bad paths show an error at the field; a link with a temporary key
// shows a note.
// Run against the Vite mock app:
//   playwright-cli run-code --filename tests/cover_link_ui_check.js
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const keys = ['wlib-mock-games', 'wlib-mock-settings', 'wlib-mock-platform', 'wlib-theme', 'wlib-library-view-state', 'wlib-add-game-draft'];
  const old = await page.evaluate(ks => ks.map(k => localStorage.getItem(k)), keys);
  const games = () => page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games')));
  const gameCalled = async title => (await games()).find(game => game.title === title);
  const LINK = 'https://img.example/old.png';
  const NOT_VALID = 'Enter a web link that starts with https:// or http://';

  const start = async theme => {
    await page.evaluate(([t, link]) => {
      localStorage.setItem('wlib-theme', t);
      localStorage.setItem('wlib-mock-platform', 'linux');
      localStorage.setItem('wlib-mock-settings', JSON.stringify({ library_folder: '/games' }));
      localStorage.setItem('wlib-mock-games', JSON.stringify([
        { id: 1, title: 'First Game', exe_path: '/games/First/First.exe', version: '1.0', cover_image_path: link },
        { id: 2, title: 'Old Path', exe_path: '/games/Old/Old.exe', version: '1.0', cover_image_path: 'Z:\\covers\\a.png' },
      ]));
      localStorage.removeItem('wlib-library-view-state');
      localStorage.removeItem('wlib-add-game-draft');
    }, [theme, LINK]);
    await page.goto(new URL('/#/', url).toString());
    await page.reload();
    await page.getByText('First Game').first().waitFor();
  };
  const openGame = async title => {
    await page.getByText(title).first().click();
    const dialog = page.getByRole('dialog').filter({ has: page.getByRole('tab', { name: 'Info', exact: true }) });
    await dialog.getByRole('tab', { name: 'Info', exact: true }).click();
    return { dialog, field: dialog.locator('#detail-cover') };
  };
  const enter = async (field, text) => { await field.fill(text); await field.press('Enter'); };

  try {
    for (const theme of ['dark', 'light']) {
      await start(theme);
      let { dialog, field } = await openGame('First Game');

      // A path sets the local cover; the field shows the saved link again.
      await enter(field, '/nas/covers/a.png');
      await page.getByText('The image is now the local cover of this game.').first().waitFor();
      check(await field.inputValue() === LINK, 'the field did not return to the saved link');
      let game = await gameCalled('First Game');
      check(game.cover_local_url && game.cover_image_path === LINK, 'the path did not set a local cover');
      await dialog.getByRole('button', { name: 'Remove local cover' }).click();
      await dialog.getByRole('button', { name: 'Remove local cover' }).waitFor({ state: 'detached' });

      // A bad path and bad text show why at the field and change nothing.
      for (const [text, reason] of [
        ['/nas/covers/missing.png', 'The file was not found.'],
        ['/nas/covers/notes.txt', 'The file is not a supported image'],
        ['i.imgur.com/abc.png', NOT_VALID],
        ['Z:\\covers\\a.png', NOT_VALID],
      ]) {
        await enter(field, text);
        await dialog.getByText(reason).first().waitFor();
        check(await field.getAttribute('aria-invalid') === 'true', `${text}: the field is not marked`);
        check(await field.inputValue() === text, `${text}: the typed text is gone`);
        game = await gameCalled('First Game');
        check(!game.cover_local_url && game.cover_image_path === LINK, `${text}: the saved cover changed`);
      }

      // A normal link is saved without spaces, and shows no note.
      await enter(field, ' HTTPS://img.example/new.png ');
      await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-games'))[0].cover_image_path === 'https://img.example/new.png');
      await page.waitForFunction(() => document.querySelector('#detail-cover').value === 'https://img.example/new.png');
      check(!await field.getAttribute('aria-invalid'), 'the error stayed after a good link');
      const note = dialog.getByTestId('detail-cover-temporary');
      check(!await note.count(), 'a normal link shows the note');

      // A link with a temporary key is saved with a note, also when opened again.
      await enter(field, 'https://cloud.example/a.png?token=abc');
      await note.waitFor();
      check((await field.getAttribute('aria-describedby')).includes('detail-cover-temporary'), 'the note is not tied to the field');
      await page.keyboard.press('Escape');
      await dialog.waitFor({ state: 'hidden' });
      ({ dialog, field } = await openGame('First Game'));
      await note.waitFor();
      await field.fill(LINK);
      check(!await note.count(), 'the note stays for another link');
      await field.press('Enter');
      await page.keyboard.press('Escape');
      await dialog.waitFor({ state: 'hidden' });

      // A path of an older wLib does not block another field.
      ({ dialog, field } = await openGame('Old Path'));
      await field.focus();
      await field.blur();
      check(!await field.getAttribute('aria-invalid'), 'an untouched old path shows an error');
      await dialog.locator('#detail-developer').fill('Studio');
      await dialog.locator('#detail-developer').blur();
      await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-games'))[1].developer === 'Studio');
      await page.keyboard.press('Escape');
      await dialog.waitFor({ state: 'hidden' });

      // Add game: a bad path keeps the form open with an error.
      await page.keyboard.press('Control+n');
      const draft = page.getByRole('dialog', { name: 'Add game' });
      await draft.waitFor();
      await draft.locator('#add-game-title').fill('With a path');
      const cover = draft.locator('#add-game-cover');
      const error = draft.locator('#add-game-cover-error');
      for (const [text, reason] of [['/nas/covers/missing.png', 'The file was not found.'], ['covers/a.png', NOT_VALID]]) {
        await cover.fill(text);
        await draft.getByRole('button', { name: 'Save to library' }).click();
        await error.filter({ hasText: reason }).waitFor();
        check(await draft.isVisible() && !await gameCalled('With a path'), `${text}: the game was added`);
      }
      // A good path is staged when the user leaves the field, and the link from before stays.
      await cover.fill('https://img.example/kept.png');
      await draft.locator('#add-game-title').focus();
      await cover.focus();
      await cover.fill('/nas/covers/b.png');
      await draft.locator('#add-game-title').focus();
      await draft.getByTestId('add-game-dropped-cover').filter({ hasText: 'b.png' }).waitFor();
      check(await cover.inputValue() === 'https://img.example/kept.png', 'the link from before is gone');
      await draft.getByRole('button', { name: 'Save to library' }).click();
      await draft.waitFor({ state: 'hidden' });
      game = await gameCalled('With a path');
      check(game?.cover_local_url && game.cover_image_path === 'https://img.example/kept.png', 'the new game has no local cover');

      // Enter in the field saves at once, without leaving it first.
      await page.keyboard.press('Control+n');
      await draft.waitFor();
      await draft.locator('#add-game-title').fill('With Enter');
      await cover.fill('/nas/covers/c.png');
      await cover.press('Enter');
      await draft.waitFor({ state: 'hidden' });
      check((await gameCalled('With Enter'))?.cover_local_url, 'Enter lost the cover');

      // An archive install takes the path too, and a bad one stops it.
      await page.keyboard.press('Control+n');
      await draft.waitFor();
      await draft.locator('#add-game-title').fill('Installed');
      await cover.fill('/nas/covers/missing.png');
      await draft.getByRole('button', { name: 'Install from archive' }).click();
      await error.waitFor();
      check(!await page.locator('#install-archive-file').count(), 'a bad path opened the install');
      await cover.fill('/nas/covers/d.png');
      await draft.getByRole('button', { name: 'Install from archive' }).click();
      await page.locator('#install-archive-file').waitFor();
      await page.evaluate(() => window.__wlibMockNativeDrop([{ path: '/drop/Install-1.0.zip', kind: 'archive' }]));
      await page.evaluate(() => document.querySelectorAll('.toast button[aria-label="Dismiss notification"]').forEach(b => b.click()));
      await page.getByRole('button', { name: 'Install game', exact: true }).click({ timeout: 6000 });
      await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-games')).some(g => g.title === 'Installed' && g.cover_local_url), null, { timeout: 8000 });
    }
    return 'cover link UI check passed';
  } finally {
    await page.evaluate(([ks, vs]) => ks.forEach((k, i) => vs[i] === null ? localStorage.removeItem(k) : localStorage.setItem(k, vs[i])), [keys, old]);
  }
}
