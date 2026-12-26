// SPDX-License-Identifier: GPL-3.0-or-later
// The Stats page: periods, calendar, links, badges, the library numbers, removed
// games, turning it off here, in Settings and by a sync, errors, keyboard and
// controller, both themes, 150 %, a narrow window and TV mode.
// Run against the Vite mock app with
// playwright-cli run-code --filename tests/stats_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const VIEW = 'wlib-library-view-state', MODE = 'wlib-mock-stats', FAIL = 'wlib-mock-stats-fail', DELAY = 'wlib-mock-stats-delay', GONE = 'wlib-mock-stats-forgotten';
  const SETTINGS = 'wlib-mock-settings', SAVE_FAIL = 'wlib-mock-save-settings-fail', COPY = 'wlib-stats-enabled';
  const keys = ['wlib-mock-games', SETTINGS, SAVE_FAIL, MODE, FAIL, DELAY, GONE, COPY, VIEW, 'wlib-theme', 'wlib-interface-scale', 'wlib-tv-mode', 'wlib-nav-collapsed'];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  const viewport = page.viewportSize();
  const errors = [];
  const onError = error => errors.push(error.message);
  page.on('pageerror', onError);

  const set = (key, value) => page.evaluate(([key, value]) => {
    if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, typeof value === 'string' ? value : JSON.stringify(value));
  }, [key, value]);
  const read = key => page.evaluate(key => localStorage.getItem(key), key);
  const until = async (what, get, wanted) => {
    let now;
    for (let i = 0; i < 100; i += 1) {
      now = JSON.stringify(await get());
      if (now === JSON.stringify(wanted)) return;
      await page.waitForTimeout(50);
    }
    throw Error(`${what}: ${now}, expected ${JSON.stringify(wanted)}`);
  };
  const id = name => page.getByTestId(name);
  const load = async (path = '/stats', values = {}) => {
    for (const [key, value] of Object.entries(values)) await set(key, value);
    await page.goto(new URL(`/#${path}`, url).toString()); await page.reload();
    await page.locator('aside nav a').first().waitFor();
  };
  const settled = () => until('The numbers', () => page.evaluate(() => {
    const content = document.querySelector('[data-testid="stats-content"]');
    return !!content && content.getAttribute('aria-busy') === 'false' && !content.classList.contains('stats-content--old');
  }), true);
  const choose = async kind => { await page.locator(`[data-stats-kind="${kind}"]`).click(); await settled(); };
  const step = async by => { await page.locator(`[data-stats-step="${by}"]`).click(); await settled(); };
  const periodText = async () => await id('stats-period-text').count() ? (await id('stats-period-text').textContent()).trim() : 'All time';
  const kind = () => page.evaluate(() => document.querySelector('[data-stats-kind][aria-checked="true"]')?.dataset.statsKind ?? '');
  const tile = name => page.locator(`[data-stats-tile="${name}"]`);
  const number = async name => (await tile(name).textContent()).replace(/\s+/g, ' ').trim().match(/[\d.,]+[\s\S]*$/)?.[0] ?? '';
  const hash = () => page.evaluate(() => location.hash);
  const statsLink = page.locator('aside nav a[href="#/stats"]');
  const dialog = page.getByRole('dialog');
  const activeText = () => page.evaluate(() => (document.activeElement?.ariaLabel || document.activeElement?.textContent || '').trim());
  const activeDay = () => page.evaluate(() => document.activeElement?.dataset.day ?? '');
  const dispatch = action => page.evaluate(async action => {
    const url = '/src/utils/controllerActions.ts';
    (await import(url)).dispatchController(action, () => {});
  }, action);
  const chips = () => page.locator('button[aria-label^="Remove filter "]:visible').evaluateAll(all => all.map(el => el.ariaLabel.replace('Remove filter ', '')));
  const shownGames = () => page.locator('[data-game-id]').evaluateAll(all => all.map(el => Number(el.dataset.gameId)).sort((a, b) => a - b));
  const today = await page.evaluate(() => { const now = new Date(); return [now.getFullYear(), now.getMonth() + 1, now.getDate()].map(part => String(part).padStart(2, '0')).join('-'); });
  const dayBefore = (day, back) => new Date(Date.parse(day) - back * 86400000).toISOString().slice(0, 10);

  const tags = ['sandbox, 3dcg, romance', 'sandbox, 2dcg', '2dcg, fantasy, rpg', 'sandbox, 3dcg', '2dcg, rpg', '3dcg, romance', 'fantasy', '3dcg, horror', '3dcg, rpg', '2dcg', '3dcg', '', '3dcg, sci-fi', '2dcg, sci-fi'];
  const statuses = ['Playing', 'Completed', 'Waiting For Update', 'Playing', 'On Hold', 'Completed', 'Not Started', 'Plan to Play', 'Not Started', 'Not Started', 'Archived', 'Not Started', 'Plan to Play', 'Not Started'];
  const games = tags.map((tags, i) => ({
    id: i + 1, title: `Game ${String(i + 1).padStart(2, '0')}`, exe_path: i % 3 ? `/g/${i}.sh` : '', tags, play_status: statuses[i], date_added: '2025-01-01T12:00:00Z',
    ...(statuses[i] === 'Completed' ? { completed_at: `${today.slice(0, 4)}-01-01T12:00:00+00:00` } : {}),
  }));

  let part = 'setup';
  try {
    page.setDefaultTimeout(6000);
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.emulateMedia({ reducedMotion: 'reduce' });
    for (const key of keys) await set(key, null);
    await set('wlib-mock-games', games);
    await set(SETTINGS, { onboarding: 'done' });

    part = 'periods';
    await load('/');
    await statsLink.waitFor();
    check(await page.locator('aside nav a').evaluateAll(all => all.map(el => el.getAttribute('href')).join()) ===
      '#/,#/discover,#/updates,#/downloads,#/stats,#/storage,#/import-export,#/sync,#/extension,#/settings', 'Stats is not after Downloads');
    await statsLink.click();
    await settled();
    check(await kind() === 'all' && await periodText() === 'All time', 'The page does not start with All time');
    check(/on this computer/.test(await id('stats-privacy').textContent()) && /own sync location/.test(await id('stats-privacy').textContent()), 'The privacy line');
    check(/40 h of the playtime have no date/.test(await id('stats-undated').textContent()), 'No note about playtime without a date');
    check(await id('stats-recap').count() === 0, 'All time has a recap');
    const allPlaytime = await number('playtime');
    await choose('year');
    const year = Number(today.slice(0, 4));
    check(await periodText() === String(year), `Year starts at ${await periodText()}`);
    check(/so far/.test(await id('stats-recap').textContent()) && /Not finished yet/.test(await id('stats-recap').textContent()), 'The running year is not marked');
    check(await id('stats-undated').count() === 0, 'A year speaks of playtime without a date');
    check(/^Finished: 2 games/.test((await page.locator('[data-recap="completed"]').innerText()).trim()), `The recap list: ${await page.locator('[data-recap="completed"]').innerText()}`);
    check(await number('completed') === '2' && /Games finished/.test(await page.getByText('Games finished', { exact: true }).innerText()), `Games finished: ${await number('completed')}`);
    check(await page.locator('[data-stats-step="1"]').getAttribute('aria-disabled') === 'true', 'A later year is offered');
    await page.locator('[data-stats-step="1"]').click({ force: true });
    check(await periodText() === String(year), 'The page went into the future');
    await step(-1);
    check(await periodText() === String(year - 1) && !/Not finished yet/.test(await id('stats-recap').textContent()), 'The past year');
    while (await page.locator('[data-stats-step="-1"]').getAttribute('aria-disabled') !== 'true') await step(-1);
    check(year - Number(await periodText()) <= 3, 'There are years before the first play');
    await choose('month');
    await step(-1);
    const month = await periodText();
    check(/^[A-Z][a-z]+ \d{4}$/.test(month), `The month text is ${month}`);
    check(await page.locator('[data-stats-record]').evaluateAll(all => all.map(el => el.dataset.statsRecord).join()).then(names => !/busiest|current/.test(names)), 'A month has a busiest month or a current streak');
    await page.locator('aside nav a[href="#/"]').click();
    await page.locator('[data-game-id]').first().waitFor();
    await statsLink.click();
    await settled();
    check(await periodText() === month, 'The period did not stay');
    await step(1);

    part = 'fast period changes';
    await choose('all');
    await set(DELAY, { year: 900, month: 100 });
    await page.locator('[data-stats-kind="year"]').click();
    check(await number('playtime') === allPlaytime, 'The old numbers did not stay while the new ones load');
    await page.locator('[data-stats-kind="month"]').click();
    await settled();
    const monthTime = await number('playtime');
    await page.waitForTimeout(1100);
    check(await kind() === 'month' && await number('playtime') === monthTime && await id('stats-recap').count() === 0, 'An older answer replaced the newer one');
    await set(DELAY, null);

    part = 'keyboard in the period control';
    await page.locator('[data-stats-kind="month"]').focus();
    await page.keyboard.press('ArrowRight');
    await until('Arrow keys', kind, 'year');
    check(await page.evaluate(() => document.activeElement?.dataset.statsKind) === 'year', 'Focus did not follow the choice');

    part = 'calendar';
    await choose('all');
    check(await page.locator('.stats-day[data-day]').count() >= 365, 'All time does not show 12 months');
    check((await id('stats-legend').textContent()).replace(/\s+/g, ' ').trim().includes('No play') && await id('stats-legend').locator('.stats-legend-key').count() === 5, 'The legend');
    check(await page.locator('.stats-day[data-day][tabindex="0"]').count() === 1, 'The calendar has not one Tab stop');
    const first = page.locator(`[data-day="${today}"]`);
    await first.focus();
    check(await id('stats-tip').isVisible(), 'No text for the focused day');
    check((await id('stats-tip').textContent()).includes(today.slice(0, 4)), 'The text has no date');
    await page.keyboard.press('ArrowLeft');
    check(await activeDay() === dayBefore(today, 7), `Left in a year goes to ${await activeDay()}`);
    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('ArrowRight');
    check(await activeDay() === today, 'The calendar went past today');
    await page.keyboard.press('Home');
    check(await activeDay() !== today && await activeDay() !== '', 'Home did not move');
    check(await page.locator(`[data-day="${await activeDay()}"]`).getAttribute('aria-label').then(text => /: (no play|\d)/.test(text)), 'A day without its values as text');
    await page.keyboard.press('End');
    const pointed = page.locator('.stats-day--4[data-day]').first();
    await pointed.hover();
    check((await id('stats-tip').textContent()).trim().startsWith((await pointed.getAttribute('aria-label')).split(': ')[1]), 'The pointer shows another time');
    await choose('month');
    await page.locator(`[data-day="${today}"]`).focus();
    if (today.slice(8) !== '01') {
      await page.keyboard.press('ArrowLeft');
      check(await activeDay() === dayBefore(today, 1), 'Left in a month is not the day before');
    }
    await id('stats-calendar-list').click();
    check(await id('stats-calendar').locator('table, p').count() > 0 && await page.locator('.stats-grid').count() === 0, 'Show as list');
    await choose('all');
    const rows = await id('stats-calendar').locator('tbody tr').count();
    check(rows >= 10 && rows <= 13 && await id('stats-calendar-list').getAttribute('aria-pressed') === 'true', `The list has ${rows} months`);
    await id('stats-calendar-list').click();

    part = 'controller';
    await page.locator('[data-stats-kind="all"]').focus();
    await dispatch({ type: 'move', direction: 'left' });
    await dispatch({ type: 'activate' });
    await until('A on a period', kind, 'year');
    await settled();
    const reached = new Set();
    for (let i = 0; i < 90; i += 1) {
      await dispatch({ type: 'move', direction: 'down' });
      for (const name of await page.evaluate(() => {
        const names = [];
        for (let node = document.activeElement; node; node = node.parentElement) if (node.dataset?.testid) names.push(node.dataset.testid);
        return names;
      })) reached.add(name);
      if (reached.has('stats-forget-all')) break;
    }
    for (const name of ['stats-recap', 'stats-calendar', 'stats-games', 'stats-records', 'stats-library', 'stats-badges', 'stats-removed', 'stats-forget-all']) check(reached.has(name), `Down reaches only ${[...reached]}`);
    await id('stats-forget-all').focus();
    await dispatch({ type: 'activate' });
    await dialog.waitFor();
    await dispatch({ type: 'back' });
    await until('Back closes the question', () => dialog.count(), 0);
    check(await hash() === '#/stats' && await read(GONE) === null, 'Back did more than close the question');
    for (let i = 0; i < 60 && await page.evaluate(() => !document.activeElement?.closest('[data-testid="stats-period"]')); i += 1) await dispatch({ type: 'move', direction: 'up' });
    check(await page.evaluate(() => !!document.activeElement?.closest('[data-testid="stats-period"]')), 'Up does not lead back to the period');
    await page.locator('[data-stats-badge]').first().evaluate(el => el.closest('[data-focus-stop]').focus());
    await dispatch({ type: 'move', direction: 'left' });
    check(await page.evaluate(() => !!document.activeElement?.closest('aside')), 'Left on the badges does not lead to the sidebar');
    await choose('all');
    await page.locator(`[data-day="${today}"]`).focus();
    await dispatch({ type: 'move', direction: 'left' });
    check(await activeDay() === dayBefore(today, 7), 'The controller does not move in the calendar');
    for (const name of ['stats-games', 'stats-top-tags']) {
      await id(name).locator('.stats-bar-link').first().focus();
      await dispatch({ type: 'move', direction: 'down' });
      check(await page.evaluate(name => !!document.activeElement?.closest(`[data-testid="${name}"]`), name), `Down leaves ${name} after one row`);
    }

    part = 'games and tags';
    check(await id('stats-games').locator('li').count() === 10, 'Not ten games');
    const removedRow = id('stats-games').locator('li').filter({ hasText: 'Removed' }).first();
    check(await removedRow.count() === 1 && await removedRow.locator('button').count() === 0, 'A removed game is a link');
    check(/do not add up to 100 %/.test(await id('stats-tags').textContent()), 'No note about the shares');
    const headings = await id('stats-tags').locator('h4').allInnerTexts();
    check(headings.join() === 'Tags that stand out,Most hours', `The tag views are ${headings}`);
    check(await id('stats-standout').locator('li').count() > 0 && /% of playtime, .*% of library/.test(await id('stats-standout').locator('li').first().textContent()), 'A tag that stands out has not both shares');
    const gameName = await id('stats-games').locator('.stats-bar-link').first().innerText();
    await id('stats-games').locator('.stats-bar-link').first().click();
    await page.locator('#game-detail-title').waitFor();
    check((await page.locator('#game-detail-title').innerText()).includes(gameName), 'Another game opened');
    await page.keyboard.press('Escape');
    await statsLink.click();
    await settled();
    await id('stats-top-tags').getByRole('button', { name: 'sandbox', exact: true }).click();
    await until('The tag filter', chips, ['Tag: sandbox']);
    await until('Games with the tag', shownGames, [1, 2, 4]);
    await page.locator('[data-undo-id]').last().click();
    await until('Undo', chips, []);
    // "management" is only on a removed game.
    await set('wlib-mock-games', games.slice(0, 3));
    await load('/stats');
    await settled();
    const orphan = id('stats-top-tags').locator('[data-stats-bar="management"]');
    check(await orphan.count() === 1 && await orphan.locator('button').count() === 0, 'A tag without library games is a link');
    await set('wlib-mock-games', games);

    part = 'the library as it is now';
    await load('/stats');
    await settled();
    const library = { games: await number('library-games'), installed: await number('library-installed'), wishlist: await number('library-wishlisted') };
    const bars = await id('stats-statuses').locator('li').evaluateAll(all => all.map(el => [el.dataset.statsBar, Number(el.querySelector('.stats-bar-value').textContent)]));
    await choose('month');
    check(await number('library-games') === library.games && /for every period/.test(await id('stats-library').textContent()), 'The library numbers follow the period');
    const count = async (state, what) => {
      await load('/', { [VIEW]: { layoutMode: 'list', sortBy: 'title', sortDir: 'asc', ...state } });
      await page.locator('[data-game-id]').first().waitFor();
      await page.waitForTimeout(250);
      return (await shownGames()).length;
    };
    await page.setViewportSize({ width: 1280, height: 2000 });
    check(String(await count({})) === library.games, `Games: ${library.games}`);
    check(String(await count({ filterInstallState: 'installed' })) === library.installed, `Installed: ${library.installed}`);
    check(String(await count({ filterOwnership: 'wishlist' })) === library.wishlist, `Wishlisted: ${library.wishlist}`);
    for (const [status, wanted] of bars) check(await count({ filterStatuses: [status] }) === wanted, `${status}: ${wanted}`);
    check(bars.reduce((sum, [, value]) => sum + value, 0) === games.length, 'The play statuses do not add up');
    await set(VIEW, null);
    await page.setViewportSize({ width: 1280, height: 900 });

    part = 'badges';
    await load('/stats');
    await settled();
    const badge = name => page.locator(`[data-stats-badge="${name}"]`).innerText().then(text => text.replace(/\s+/g, ' '));
    check(await page.locator('[data-stats-badge]').count() === 10, 'Not ten badges');
    check(/^Time well spent Level 3 of 3 Play for/.test(await badge('time_well_spent')), `Highest level: ${await badge('time_well_spent')}`);
    check(/Level 2 of 3 · 17 of 40 games/.test(await badge('around_the_block')), `Between levels: ${await badge('around_the_block')}`);
    check(/Not earned yet · 6 of 10 sessions/.test(await badge('night_owl')), `Not earned: ${await badge('night_owl')}`);
    check(/^Old flame Earned/.test(await badge('old_flame')) && /^Backlog buster Not earned yet/.test(await badge('backlog_buster')), 'Badges with one level');
    check(/Finish 1, 10 and 25 games\./.test(await badge('happy_ending')), `The rule: ${await badge('happy_ending')}`);
    check(await id('toast-stack').getByText(/badge/i).count() === 0, 'A notice about a badge');

    part = 'removed games';
    const removedNames = () => page.locator('[data-removed] .stats-removed-name').allInnerTexts();
    check((await removedNames()).length === 3, 'Not three removed games');
    const before = await number('playtime');
    const forget = page.locator('[data-forget]');
    await forget.nth(1).click();
    await dialog.waitFor();
    check(/cannot be undone/.test(await dialog.innerText()) && /all your synced computers/.test(await dialog.innerText()), 'The question does not say what Forget does');
    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await until('Cancel', () => dialog.count(), 0);
    check((await removedNames()).length === 3 && await number('playtime') === before, 'Cancel forgot a game');
    await set(FAIL, 'forget');
    await forget.nth(1).click();
    await dialog.getByRole('button', { name: 'Forget', exact: true }).click();
    await id('stats-removed').getByRole('alert').waitFor();
    check(/database is locked/.test(await id('stats-removed').getByRole('alert').innerText()) && (await removedNames()).length === 3, 'A failed Forget');
    await set(FAIL, null);
    const [gone, next] = [(await removedNames())[1], (await removedNames())[2]];
    await forget.nth(1).click();
    await dialog.getByRole('button', { name: 'Forget', exact: true }).click();
    await until('The list after Forget', async () => (await removedNames()).length, 2);
    check(!(await removedNames()).includes(gone) && await id('stats-removed').getByRole('alert').count() === 0, 'Another game went, or the old error stayed');
    await until('Focus after Forget', activeText, `Forget ${next}`);
    const after = await number('playtime');
    check(parseInt(after, 10) < parseInt(before, 10), `The playtime stayed at ${after}`);
    check(!(await id('stats-games').innerText()).includes(gone), 'The game is still in the most played games');
    await id('stats-removed-toggle').click();
    check(!await page.locator('[data-removed]').first().isVisible() && await id('stats-removed-toggle').getAttribute('aria-expanded') === 'false', 'Hide');
    await id('stats-removed-toggle').click();
    await id('stats-forget-all').click();
    await dialog.getByRole('button', { name: 'Forget', exact: true }).click();
    await until('The list after Forget all', () => id('stats-removed').count(), 0);
    await until('Focus after the last row', activeText, 'Stats');
    await set(GONE, null);

    part = 'updates while the page is open';
    await load('/stats');
    await settled();
    const total = await number('playtime');
    await set(MODE, 'few');
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('wlib-playtime-tick', { detail: { gameId: 1, isFinal: false } })));
    await page.waitForTimeout(300);
    check(await number('playtime') === total, 'A tick of a running game loads the numbers');
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('wlib-playtime-tick', { detail: { gameId: 1, isFinal: true } })));
    await until('After a session', () => number('playtime'), '7 h');

    part = 'little data, no data, errors';
    check(/Play 1 more game with tags to see/.test(await id('stats-standout-empty').innerText()) && await id('stats-standout').count() === 0, 'Too few games');
    await load('/stats', { [MODE]: 'empty' });
    await id('stats-never-played').waitFor();
    check(await number('library-games') === '14' && await page.locator('[data-stats-badge]').count() === 10, 'Without play the library or the badges are gone');
    check(await id('stats-totals').count() === 0 && await id('stats-period').count() === 1, 'Empty numbers show');
    await load('/stats', { [MODE]: '', [FAIL]: 'read' });
    await id('stats-error').waitFor();
    check(/disk I\/O error/.test(await id('stats-error').innerText()), 'The error has no reason');
    await set(FAIL, null);
    await id('stats-error').getByRole('button', { name: 'Try again' }).click();
    await settled();
    check(await id('stats-error').count() === 0, 'The error stays');

    part = 'turn off on the page';
    const turnOff = async () => {
      await id('stats-menu').getByRole('button').or(page.locator('button[data-testid="stats-menu"]')).first().click();
      await page.getByRole('menuitem', { name: 'Turn off Stats…' }).click();
      await dialog.waitFor();
    };
    const offButton = dialog.getByRole('button', { name: 'Turn off', exact: true });
    const enabled = async () => JSON.parse(await read(SETTINGS)).stats_enabled !== false;
    await turnOff();
    check(/still recorded for the Journal/.test(await dialog.innerText()), 'The question does not speak of the Journal');
    check(await dialog.getByRole('checkbox').count() === 1 && !await dialog.getByRole('checkbox').isChecked(), 'Forget is preselected or missing');
    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await until('Cancel', () => dialog.count(), 0);
    check(await enabled() && await hash() === '#/stats', 'Cancel turned Stats off');
    await turnOff();
    await offButton.click();
    await until('The page after turning off', hash, '#/');
    await until('The sidebar', () => statsLink.count(), 0);
    check(!await enabled() && await read(GONE) === null && await read(COPY) === 'false', 'Off without forgetting');

    part = 'the address and the start while off';
    await page.evaluate(() => { location.hash = '#/stats'; });
    await until('The address while off', hash, '#/');
    await page.addInitScript(() => {
      window.__statsSeen = false;
      new MutationObserver(() => { if (document.querySelector('aside nav a[href="#/stats"]')) window.__statsSeen = true; }).observe(document, { childList: true, subtree: true });
    });
    await load('/stats');
    await until('A start at the address', hash, '#/');
    await page.waitForTimeout(500);
    check(!await page.evaluate(() => window.__statsSeen), 'Stats showed for a moment');
    // Nothing stored, as after an update from an older version or a new WebView profile.
    await load('/', { [COPY]: null });
    await page.waitForTimeout(500);
    check(!await page.evaluate(() => window.__statsSeen), 'Stats showed before the setting was read');

    part = 'Settings';
    await load('/settings');
    const toggle = page.locator('#settings-stats');
    const row = page.locator('[data-settings-row="general-stats"]');
    await toggle.waitFor({ state: 'attached' });
    await until('The switch', () => toggle.isEnabled(), true);
    check(!await toggle.isChecked(), 'The switch is on');
    await toggle.press('Space');
    await until('On again', () => statsLink.count(), 1);
    check(await enabled(), 'On was not saved');
    await until('The switch after saving', () => toggle.isEnabled(), true);
    await toggle.press('Space');
    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await until('Cancel in Settings', () => toggle.isChecked(), true);
    check(await enabled(), 'Cancel in Settings turned Stats off');
    await set(FAIL, 'forget');
    await toggle.press('Space');
    await dialog.getByRole('checkbox').check();
    await offButton.click();
    await row.getByText(/Not saved\./).first().waitFor();
    check(await toggle.isChecked() && await enabled() && await statsLink.count() === 1, 'A failed Forget turned Stats off');
    await set(FAIL, null);
    await set(SAVE_FAIL, 'stats_enabled');
    await load('/settings');
    await until('The switch after a failure', () => toggle.isEnabled(), true);
    await toggle.press('Space');
    await offButton.click();
    await row.getByText(/Not saved\./).first().waitFor();
    await until('The switch after a failed save', () => toggle.isChecked(), true);
    check(await statsLink.count() === 1, 'A failed save hid Stats');
    await set(SAVE_FAIL, null);
    await until('The switch', () => toggle.isEnabled(), true);
    await toggle.press('Space');
    await dialog.getByRole('checkbox').check();
    await offButton.click();
    await until('Off with forgetting', () => statsLink.count(), 0);
    check(!await enabled() && JSON.parse(await read(GONE)).length === 3, 'The histories were not forgotten');
    await until('The switch', () => toggle.isEnabled(), true);
    await toggle.press('Space');
    await until('On', () => statsLink.count(), 1);
    await until('The switch', () => toggle.isEnabled(), true);
    await toggle.press('Space');
    await dialog.waitFor();
    check(await dialog.getByRole('checkbox').count() === 0, 'An offer to forget nothing');
    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await set(GONE, null);

    part = 'turned off by a sync';
    await load('/stats');
    await settled();
    await page.evaluate(key => {
      localStorage.setItem(key, JSON.stringify({ ...JSON.parse(localStorage.getItem(key)), stats_enabled: false }));
      window.dispatchEvent(new CustomEvent('wlib-refresh-library'));
    }, SETTINGS);
    await until('The page after a sync', hash, '#/');
    await until('The sidebar after a sync', () => statsLink.count(), 0);
    await set(SETTINGS, { onboarding: 'done' });
    await set(COPY, null);
    await load('/');

    part = 'names for screen readers';
    // A start at the address waits for the setting when no copy is stored.
    await load('/stats', { [COPY]: null });
    await settled();
    check(await hash() === '#/stats', 'A start without a stored copy left the page');
    await choose('year');
    const unnamed = await page.evaluate(() => [...document.querySelectorAll('.stats-page button, .stats-page [role="gridcell"]')]
      .filter(el => !(el.ariaLabel || el.textContent.trim())).map(el => el.outerHTML.slice(0, 120)));
    check(!unnamed.length, `Without a name: ${unnamed}`);
    const lists = await page.locator('.stats-page ol').evaluateAll(all => all.filter(el => el.classList.contains('stats-bars') && !el.ariaLabel).length);
    check(lists === 0 && await page.getByRole('radiogroup', { name: 'Period' }).count() === 1 && await page.getByRole('grid', { name: 'Playtime of each day' }).count() === 1, 'A chart or control has no name');
    check(await page.locator('.stats-page h2').count() === 1 && await page.locator('.stats-page h3').count() >= 7, 'The headings');
    check(await page.locator('.stats-page .sr-only[role="status"]').innerText().then(text => /^\d{4}: .* sessions?$/.test(text)), 'The new numbers are not announced');

    part = 'sizes and themes';
    const fits = async what => {
      const state = await page.evaluate(() => {
        const main = document.querySelector('main');
        const cut = [...document.querySelectorAll('.stats-page *')].filter(el => el.childElementCount === 0 && el.textContent.trim() && !el.closest('.sr-only, .stats-scroller, .stats-weekdays, .stats-tip'))
          .filter(el => { const box = el.getBoundingClientRect(), page = main.getBoundingClientRect(); return box.width > 0 && (box.right > page.right + 1 || box.left < page.left - 1 || el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).overflow !== 'visible'); })
          .map(el => el.textContent.trim().slice(0, 40));
        const labels = [...document.querySelectorAll('.stats-months span')].map(el => { const range = document.createRange(); range.selectNodeContents(el); return range.getBoundingClientRect(); });
        const box = document.querySelector('.stats-scroller');
        return { sideways: main.scrollWidth > main.clientWidth, cut, overlap: labels.some((label, i) => i > 0 && label.left < labels[i - 1].right), scrolls: box.scrollWidth > box.clientWidth + 1 };
      });
      check(!state.sideways && !state.cut.length && !state.overlap, `${what}: ${JSON.stringify(state)}`);
      return state;
    };
    for (const [what, width, height, scale] of [['Wide', 1600, 900, '100'], ['150 %', 1280, 800, '150'], ['Narrow', 390, 800, '100'], ['80 %', 1280, 800, '80']]) {
      await set('wlib-interface-scale', scale);
      await page.setViewportSize({ width, height });
      for (const theme of ['dark', 'light']) {
        await set('wlib-theme', theme);
        await load('/stats');
        await settled();
        for (const kind of ['month', 'year', 'all']) {
          await choose(kind);
          const state = await fits(`${what}, ${theme}, ${kind}`);
          if (what === 'Narrow' && kind !== 'month') check(state.scrolls, 'A narrow calendar does not scroll in its card');
          if (kind !== 'month') {
            const seen = await page.locator(`[data-day="${today}"]`).evaluate(el => { const box = el.closest('.stats-scroller').getBoundingClientRect(), day = el.getBoundingClientRect(); return day.left >= box.left - 1 && day.right <= box.right + 1; });
            check(seen, `${what}, ${kind}: today is not in view`);
          }
        }
      }
    }
    await set('wlib-interface-scale', null);

    part = 'TV mode';
    await page.setViewportSize({ width: 1280, height: 800 });
    await load('/stats', { 'wlib-tv-mode': 'on' });
    await page.locator('html.tv-mode').waitFor({ state: 'attached' });
    await settled();
    await fits('TV mode');
    const nav = await page.locator('aside nav a').evaluateAll(all => all.map(el => el.getBoundingClientRect()).map(box => [box.top, box.bottom]));
    check(nav.length === 10 && nav[0][0] >= 0 && nav.at(-1)[1] <= 800, `TV mode cuts entries off: ${JSON.stringify(nav)}`);
    await set('wlib-tv-mode', null);

    part = 'motion off';
    await load('/stats');
    await settled();
    const moving = await page.evaluate(() => {
      document.documentElement.classList.add('motion-off');
      const long = [...document.querySelectorAll('.stats-page *')].filter(el => getComputedStyle(el).transitionDuration.split(',').some(time => parseFloat(time) > 0.02) || getComputedStyle(el).animationName !== 'none' && parseFloat(getComputedStyle(el).animationDuration) > 0.02);
      document.documentElement.classList.remove('motion-off');
      return long.map(el => el.className).slice(0, 5);
    });
    check(!moving.length, `Motion stays: ${moving}`);

    check(!errors.length, `Page errors: ${errors.join('; ')}`);
    return 'PASS: periods, calendar, games, tags, library numbers, badges, removed games, on and off, errors, controller, themes, sizes and TV mode';
  } catch (error) {
    throw Error(`${part}: ${error.message}`);
  } finally {
    page.off('pageerror', onError);
    await page.evaluate(([keys, old]) => keys.forEach((key, index) => old[index] === null ? localStorage.removeItem(key) : localStorage.setItem(key, old[index])), [keys, old]);
    await page.emulateMedia({ reducedMotion: null });
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url); await page.reload();
  }
}
