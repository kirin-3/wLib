// SPDX-License-Identifier: GPL-3.0-or-later
// The language filter of Discover: pick, chips, clear, "Include games with
// unknown language", "Show all", a folded section, coming back, a restart, a
// saved search and a catalog without languages, by pointer, keyboard and
// controller, with the focus after each action; both themes, 150 %, a narrow
// window and TV mode.
// Run against the Vite mock app with
// playwright-cli run-code --filename tests/discover_languages_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const SAVED = 'wlib-mock-discover-searches', NONE = 'wlib-mock-discover-languages';
  const keys = ['wlib-mock-games', 'wlib-mock-onboarding', 'wlib-interface-scale', 'wlib-tv-mode', 'discover.view', 'wlib-theme', 'wlib-mock-discover-hidden', SAVED, NONE];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  const viewport = page.viewportSize();
  const errors = [];
  const onError = error => errors.push(error.message);
  page.on('pageerror', onError);

  const set = (key, value) => page.evaluate(([key, value]) => {
    if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, typeof value === 'string' ? value : JSON.stringify(value));
  }, [key, value]);
  const until = async (what, read, wanted) => {
    let now;
    for (let i = 0; i < 60; i += 1) {
      now = JSON.stringify(await read());
      if (now === JSON.stringify(wanted)) return;
      await page.waitForTimeout(50);
    }
    throw Error(`${what}: ${now}, expected ${JSON.stringify(wanted)}`);
  };
  const button = name => page.getByRole('button', { name, exact: true });
  const section = page.getByTestId('discover-languages');
  const heading = section.getByRole('button', { name: 'Languages', exact: true });
  const list = page.getByRole('group', { name: 'Languages' });
  const pill = name => list.locator('.filter-pill-main').filter({ hasText: name });
  /** Each pill as "name", with * for a picked one. */
  const pills = () => list.locator('.filter-pill-main').evaluateAll(all => all.map(el => el.innerText.trim().split(/\s+/)[0] + (el.ariaPressed === 'true' ? '*' : '')));
  /** The number on a pill. */
  const countOf = async name => Number((await pill(name).innerText()).replace(/\D/g, ''));
  const unknown = page.getByRole('switch', { name: /^Include games with unknown language \(\d+\)$/ });
  const unknownCount = async () => Number((await section.locator('label').innerText()).replace(/\D/g, ''));
  const total = () => page.locator('.discover-count').first().innerText().then(text => Number(/([\d,]+) games?/.exec(text)?.[1].replace(',', '') ?? NaN));
  const isTotal = (what, wanted) => until(`Games ${what}`, total, wanted);
  const chips = () => page.locator('[data-filter-chip]').allInnerTexts().then(all => all.map(text => text.trim()));
  const isChips = (what, ...wanted) => until(what, chips, wanted);
  const focus = () => page.evaluate(() => {
    const el = document.activeElement;
    return el === document.body ? 'nothing' : el?.getAttribute('aria-label') ?? (el?.closest('label') ?? el)?.innerText.trim().replace(/\s+/g, ' ') ?? '';
  });
  const isFocus = async (what, start) => until(`Focus ${what}`, async () => (await focus()).toLowerCase().startsWith(start.toLowerCase()) || await focus(), true);
  const view = () => page.evaluate(() => { const view = JSON.parse(localStorage.getItem('discover.view')); return [view.includeLanguages, view.unknownLanguage]; });
  const ready = () => page.locator('.discover-count').filter({ hasText: /games?/ }).waitFor();
  const goto = async path => { await page.goto(new URL(path, url).toString()); await page.reload(); };
  const open = async (stored = null) => {
    await set('discover.view', stored && { version: 1, ...stored });
    await goto('/#/discover');
    await ready();
  };
  const dispatch = action => page.evaluate(async action => {
    const url = '/src/utils/controllerActions.ts';
    (await import(url)).dispatchController(action, () => { window.__backCalled = true; });
  }, action);
  const modality = value => page.evaluate(async value => {
    const url = '/src/utils/inputModality.ts';
    (await import(url)).setInputModality(value);
  }, value);
  let step = 'setup';
  try {
    await page.setViewportSize({ width: 1280, height: 900 });
    await set('wlib-mock-onboarding', { status: 'done' });
    await set('wlib-mock-games', '[]');
    for (const key of ['wlib-interface-scale', 'wlib-tv-mode', 'wlib-mock-discover-hidden', SAVED, NONE]) await set(key, null);
    await open();
    const everything = await total();

    step = 'the section';
    const order = await page.locator('.discover-filters .filter-section-toggle').allInnerTexts();
    check(order.map(text => text.trim().toLowerCase()).join() === 'sources,status,f95 rating,engines,languages,tags', `Sections: ${order.join()}`);
    const top = await pills();
    check(top.length === 8 && !top.some(name => name.endsWith('*')), `The top languages: ${top.join()}`);
    const topCounts = await Promise.all(top.map(countOf));
    check(topCounts.every((count, i) => i === 0 || count <= topCounts[i - 1]), `Not by count: ${topCounts.join()}`);
    check(await unknown.count() === 0 && await button('Clear language filters').count() === 0, 'The switch or the clear button shows without a language');

    step = 'one and two languages';
    const [, first, second] = top;
    const one = await countOf(first);
    await pill(first).click();
    await isChips('One language', first);
    await isTotal('in one language', one);
    await until('The picked one is first', async () => (await pills())[0], `${first}*`);
    await isFocus('after a pick', first);
    await pill(second).click();
    await isChips('Two languages', first, second);
    const other = await countOf(second);
    await until('More games in two languages', async () => { const now = await total(); return now > one && now <= one + other; }, true);
    // With another filter it is "and".
    await page.locator('#discover-filter-engines .filter-pill-main').filter({ hasText: 'Unity' }).click();
    await until('Fewer with an engine', async () => await total() < one, true);
    await isChips('With an engine', 'Unity', first, second);
    await page.locator('#discover-filter-engines .filter-pill-main').filter({ hasText: 'Unity' }).click();

    step = 'chips';
    await page.getByRole('button', { name: `Remove filter: language ${second}` }).click();
    await isChips('Without the second chip', first);
    await isTotal('after a removed chip', one);
    await isFocus('after a removed chip', `Remove filter: language ${first}`);

    step = 'unknown language';
    const missing = await unknownCount();
    check(missing > 0 && !await unknown.isChecked(), 'The switch is on, or no game has an unknown language');
    await section.locator('label').click();
    await isTotal('with unknown ones', one + missing);
    await isChips('The switch has no chip', first);
    await until('Stored', view, [[first], true]);
    await unknown.focus();
    await page.keyboard.press('Space');
    await isTotal('without unknown ones', one);
    await isFocus('on the switch', 'Include games');
    await page.keyboard.press('Space');
    await isTotal('with unknown ones again', one + missing);
    // Removing the last chip keeps the choice for the next language.
    await page.getByRole('button', { name: `Remove filter: language ${first}` }).click();
    await isTotal('without a language', everything);
    check(await unknown.count() === 0, 'The switch stays without a language');
    await pill(second).click();
    check(await unknown.isChecked(), 'The choice is lost with the last chip');

    step = 'clear';
    await button('Clear language filters').click();
    await isChips('Section cleared');
    await isTotal('after the section was cleared', everything);
    await isFocus('after the section was cleared', 'Languages');
    await until('Both cleared', view, [[], false]);
    await pill(first).click();
    check(!await unknown.isChecked(), 'The section clear keeps the switch on');
    await section.locator('label').click();
    await page.locator('.discover-chips').getByRole('button', { name: 'Clear all' }).click();
    await until('Clear all', view, [[], false]);
    await isTotal('after Clear all', everything);

    step = 'Show all';
    const more = section.locator('.discover-languages-more');
    const label = await more.innerText();
    const all = Number(label.replace(/\D/g, ''));
    check(/^Show all \(\d+\)$/.test(label.trim()) && all > 8, `The button: ${label}`);
    await more.click();
    await until('All languages', async () => (await pills()).length, all);
    await isFocus('after Show all', 'Show fewer');
    const rare = (await pills()).at(-1);
    await pill(rare).click();
    await until('A rare one is first', async () => (await pills())[0], `${rare}*`);
    await isFocus('after a rare pick', rare);
    await more.click();
    await until('Fewer, with the rare one', pills, [`${rare}*`, ...top]);
    await isFocus('after Show fewer', 'Show all');
    await isTotal('in a rare language', await countOf(rare));

    step = 'folded section';
    await pill(first).click();
    await heading.click();
    check(await list.isHidden() && await heading.getAttribute('aria-expanded') === 'false', 'The section does not fold');
    check(await button('Clear language filters').isVisible(), 'A folded section does not show that it filters');
    await isChips('Folded', rare, first);

    step = 'come back and restart';
    await page.getByRole('link', { name: 'Downloads' }).click();
    await page.locator('main h2').filter({ hasText: 'Downloads' }).waitFor();
    await page.getByRole('link', { name: 'Discover' }).click();
    await ready();
    await isChips('Came back', rare, first);
    await heading.click();
    const before = await total();
    await section.locator('label').click();
    await until('The switch adds games', async () => await total() > before, true);
    const kept = await total();
    await page.reload(); await ready();
    await isChips('After a restart', rare, first);
    check(await unknown.isChecked(), 'The switch is off after a restart');
    await until('Games after a restart', total, kept);

    step = 'no results';
    await page.getByRole('textbox', { name: 'Search the catalog' }).fill('zzqx');
    await page.getByText(`Filters on: ${rare}, ${first}.`).waitFor();
    await page.getByRole('textbox', { name: 'Search the catalog' }).fill('');

    step = 'saved search';
    await button('Save search').click();
    await page.getByRole('textbox', { name: 'Name of the saved search' }).fill('Readable');
    await page.keyboard.press('Enter');
    const saved = page.locator('[data-saved-search="Readable"]');
    await saved.waitFor();
    const changed = () => saved.evaluate(el => [el.ariaPressed, el.textContent.includes(', changed')]);
    await until('Saved', changed, ['true', false]);
    const filters = await page.evaluate(key => JSON.parse(localStorage.getItem(key)).searches[0].filters, SAVED);
    check(JSON.stringify(filters) === JSON.stringify({ includeLanguages: [rare, first], unknownLanguage: true, sort: 'updated' }), `Stored: ${JSON.stringify(filters)}`);
    await section.locator('label').click();
    await until('Changed by the switch', changed, ['true', true]);
    await page.locator('.discover-chips').getByRole('button', { name: 'Clear all' }).click();
    await until('Cleared', changed, ['false', false]);
    await saved.click();
    await isChips('Loaded', rare, first);
    check(await unknown.isChecked(), 'The saved search does not bring the switch');
    await until('Loaded', changed, ['true', false]);
    await set(SAVED, { searches: [{ name: 'Newer', search: '', filters: { includeLanguages: ['Klingon', first], sort: 'title' } }], default: '' });
    await open();
    await page.locator('[data-saved-search="Newer"]').click();
    await isChips('A language of a newer version', first);
    check(await page.locator('[data-saved-search="Newer"]').evaluate(el => !el.textContent.includes(', changed')), 'An unknown language is a change');
    await set(SAVED, null);

    step = 'keyboard';
    await open();
    await heading.focus();
    await page.keyboard.press('Tab');
    await isFocus('on the first pill', top[0]);
    await page.keyboard.press('Tab');
    await page.keyboard.press('Enter');
    await isChips('Enter picks', first);
    await isFocus('after Enter', first);
    await page.keyboard.press('Space');
    await isChips('Space unpicks');
    await isFocus('after Space', first);

    step = 'controller';
    await modality('controller');
    await heading.focus();
    await dispatch({ type: 'move', direction: 'down' });
    await until('Down reaches a pill', () => page.evaluate(() => !!document.activeElement.closest('#discover-filter-language-list')), true);
    await dispatch({ type: 'activate' });
    await until('A picks', async () => (await chips()).length, 1);
    await more.focus();
    await dispatch({ type: 'move', direction: 'down' });
    await isFocus('on the switch', 'Include games');
    await dispatch({ type: 'activate' });
    check(await unknown.isChecked(), 'A does not turn the switch on');
    await dispatch({ type: 'move', direction: 'up' });
    await isFocus('above the switch', 'Show all');
    await modality('pointer');

    step = 'a catalog without languages';
    await set(NONE, 'none');
    await open();
    await page.locator('#discover-filter-tag-list .filter-pill-main').first().waitFor();
    check(await section.count() === 0, 'The section shows without a language');
    await set(NONE, null);

    step = 'themes, scale, narrow window, TV mode';
    const looks = [['dark', '100', false, 1280], ['light', '100', false, 1280], ['light', '150', false, 1280], ['dark', '100', false, 480], ['dark', '150', true, 1280]];
    for (const [theme, scale, tv, width] of looks) {
      const look = `${theme}, ${scale} %, ${width} px${tv ? ', TV mode' : ''}`;
      await page.setViewportSize({ width, height: 900 });
      await set('wlib-theme', theme);
      await set('wlib-interface-scale', scale);
      await set('wlib-tv-mode', tv ? 'on' : null);
      await open({ includeLanguages: [first], unknownLanguage: true });
      if (!await section.isVisible()) await page.getByRole('button', { name: /^Filters/ }).first().click();
      await unknown.waitFor({ state: 'attached' });
      const label = section.locator('label');
      await label.scrollIntoViewIfNeeded();
      const seen = await section.evaluate(el => {
        const canvas = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
        const rgba = color => { canvas.clearRect(0, 0, 1, 1); canvas.fillStyle = color; canvas.fillRect(0, 0, 1, 1); return [...canvas.getImageData(0, 0, 1, 1).data]; };
        const light = color => { const [r, g, b] = rgba(color).map(v => (v /= 255) <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
        const text = el.querySelector('label > span:last-child');
        let ground = text; while (ground && rgba(getComputedStyle(ground).backgroundColor)[3] < 255) ground = ground.parentElement;
        const [a, b] = [light(getComputedStyle(text).color), light(getComputedStyle(ground ?? document.body).backgroundColor)].sort((x, y) => y - x);
        const box = el.getBoundingClientRect();
        const inside = [...el.querySelectorAll('button, label, .ui-toggle')].every(item => { const at = item.getBoundingClientRect(); return !at.width || (at.left >= box.left - 10 && at.right <= box.right + 10); });
        return { contrast: Math.round((a + 0.05) / (b + 0.05) * 10) / 10, inside, page: document.documentElement.scrollWidth <= innerWidth };
      });
      check(seen.contrast >= 4.5 && seen.inside && seen.page, `The section at ${look}: ${JSON.stringify(seen)}`);
      await label.click();
      await until(`The switch at ${look}`, () => unknown.isChecked(), false);
    }
    check(!errors.length, `Page errors: ${errors.join(' | ')}`);
    return 'PASS: the language filter of Discover';
  } catch (error) {
    throw Error(`${step}: ${error.message}`);
  } finally {
    page.off('pageerror', onError);
    await page.evaluate(([keys, old]) => keys.forEach((key, i) => old[i] === null ? localStorage.removeItem(key) : localStorage.setItem(key, old[i])), [keys, old]);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url);
    await page.reload();
  }
}
