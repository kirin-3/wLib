// SPDX-License-Identifier: GPL-3.0-or-later
// Languages: hidden rows, a change of language with and without unsaved input, the
// Stats page in the test language (both themes, 150 %, 900 px), and trying a file
// with mistakes. docs/localization.md
// Run against the Vite mock app with
// playwright-cli run-code --filename tests/localization_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const LANGUAGES = 'wlib-mock-languages', TEXTS = 'wlib-mock-language-texts', FILE = 'wlib-mock-translation-file', CHOICE = 'wlib-mock-translation-choice';
  const SETTINGS = 'wlib-mock-settings', SAVE_FAIL = 'wlib-mock-save-settings-fail';
  const keys = [LANGUAGES, TEXTS, FILE, CHOICE, SETTINGS, SAVE_FAIL, 'wlib-mock-games', 'wlib-mock-stats', 'wlib-stats-enabled', 'wlib-theme', 'wlib-interface-scale', 'wlib-text-size', 'wlib-tv-mode', 'wlib-nav-collapsed'];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  const viewport = page.viewportSize();
  const errors = [];
  const onError = error => errors.push(error.message);
  page.on('pageerror', onError);

  const set = (key, value) => page.evaluate(([key, value]) => {
    if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, typeof value === 'string' ? value : JSON.stringify(value));
  }, [key, value]);
  const until = async (what, get, wanted) => {
    let now;
    for (let i = 0; i < 160; i += 1) {
      now = JSON.stringify(await Promise.resolve(get()).catch(error => String(error)));
      if (now === JSON.stringify(wanted)) return;
      await page.waitForTimeout(50);
    }
    throw Error(`${what}: ${now}, expected ${JSON.stringify(wanted)}`);
  };
  const id = name => page.getByTestId(name);
  const row = name => page.locator(`[data-settings-row="appearance-${name}"]`);
  const select = page.locator('#settings-language');
  const address = () => page.evaluate(() => location.search + location.hash);
  const htmlLang = () => page.evaluate(() => document.documentElement.lang);
  const title = async () => (await page.locator('main h1, main h2').first().textContent({ timeout: 500 })).trim();
  const statsLink = page.locator('aside nav a[href="#/stats"]');
  /** A new start with this address. */
  const start = async (path, search = '') => {
    const next = new URL(url);
    next.search = search; next.hash = `#${path}`;
    await page.goto(next.toString());
    await page.reload();
    await statsLink.waitFor();
  };
  // A mark that a page loses when it loads again.
  const mark = () => page.evaluate(() => { window.checkMark = true; });
  const marked = () => page.evaluate(() => window.checkMark === true);

  // The test language of `scripts/locales.py pseudo`, from the English texts of the page.
  const english = await page.evaluate(async () => {
    const code = await (await fetch('/src/i18n/index.ts')).text();
    const file = /"([^"]*locales\/en\.json[^"]*)"/.exec(code)[1];
    return { ...(await import(file)).default };
  });
  const FROM = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz', TO = 'ÅƁÇÐÉƑĜĤÎĴĶĻṀÑÖÞǪŔŜŢÛṼŴẊÝŽåƀçðéƒĝĥîĵķļɱñöþǫŕšţûṽŵẋýž';
  const pseudo = text => {
    const parts = text.split(/(\{\{[^{}]*\}\}|<\/?[a-z][a-z0-9_]*>)/);
    const letters = parts.filter((_, i) => i % 2 === 0).join('').length;
    return `[${parts.map((part, i) => i % 2 ? part : [...part].map(c => TO[FROM.indexOf(c)] ?? c).join('')).join('')}${'š'.repeat(Math.max(1, Math.round(letters * 0.4)))}]`;
  };
  const testTexts = Object.fromEntries(Object.entries(english).map(([name, text]) => [name, pseudo(text)]));
  const languages = [{ code: 'en', name: 'English' }, { code: 'de', name: 'Deutsch' }, { code: 'en-XA', name: '[Test language]' }];
  const german = { 'settings.language.label': 'Sprache', 'stats.title': 'Statistik', 'stats.recap.lead': 'Gespielt: <time>{{time}}</time>', 'settings.language.next_start': '' };

  let part = 'setup';
  try {
    page.setDefaultTimeout(8000);
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.emulateMedia({ reducedMotion: 'reduce' });
    for (const key of keys) await set(key, null);
    await set(SETTINGS, { onboarding: 'done' });

    part = 'hidden languages';
    await start('/settings');
    await page.locator('[data-settings-row="appearance-static-1"], [data-settings-row^="appearance-"]').first().waitFor({ state: 'attached' });
    await page.waitForTimeout(500);
    check(await row('language').count() === 0 && await row('translation-file').count() === 0, 'The rows show while languages are hidden');
    const search = page.locator('#settings-search-desktop');
    await search.fill('sprache');
    await page.waitForTimeout(300);
    check(await row('language').count() === 0, 'The search finds the hidden row');
    await search.fill('');

    part = 'the rows';
    await set(LANGUAGES, languages);
    await start('/settings');
    await select.waitFor();
    check((await select.locator('option').allTextContents()).join('|') === 'Same as computer|English|Deutsch|[Test language]', 'The languages');
    check(await select.inputValue() === '' && await htmlLang() === 'en', 'It does not start as the computer');
    await search.fill('sprache');
    await until('Only the language row is found', () => page.locator('[data-settings-row]:visible').evaluateAll(all => all.map(el => el.dataset.settingsRow)), ['appearance-language']);
    await search.fill('');

    part = 'a change with nothing to lose';
    await set(TEXTS, german);
    await select.evaluate(el => el.scrollIntoView({ block: 'center', behavior: 'instant' }));
    await page.waitForTimeout(300);
    await mark();
    await select.selectOption('de');
    await until('The page loads again', marked, false);
    await until('The new language', () => row('language').locator('label').first().textContent().then(text => text.trim()), 'Sprache');
    check(await address() === '?lang=de#/settings', `The address is ${await address()}`);
    check(await htmlLang() === 'de' && await select.inputValue() === 'de', 'The language of the page');
    await until('The focus is back on the row', () => page.evaluate(() => document.activeElement?.id), 'settings-language');
    await until('The page is at the same place', () => select.evaluate(el => { const { top, bottom } = el.getBoundingClientRect(); return top > 0 && bottom < innerHeight; }), true);
    check(await id('language-note').count() === 0, 'A note after the page has loaded');
    check((await row('translation-file').textContent()).includes('Try a translation file'), 'A text without a translation is not English');

    part = 'the same language';
    await mark();
    await select.selectOption('');
    await until('English again', htmlLang, 'en');
    check(await address() === '#/settings', `The address is ${await address()}`);
    await until('The row is there', () => select.count(), 1);
    await mark();
    await select.selectOption('en');
    await page.waitForTimeout(700);
    check(await marked() && await id('language-note').count() === 0, 'The page loads again for the same language');

    part = 'a change with unsaved input';
    const draft = page.getByPlaceholder('Replay later').first();
    await draft.fill('Not added yet');
    await select.selectOption('de');
    await id('language-note').waitFor();
    check((await id('language-note').textContent()).trim() === english['settings.language.next_start'], 'The note');
    check(await marked() && await draft.inputValue() === 'Not added yet', 'The typed text is gone');
    check(await htmlLang() === 'en' && await address() === '?lang=de#/settings', `The address is ${await address()}`);
    await select.selectOption('en');
    await until('The note goes with the old language', () => id('language-note').count(), 0);
    check(await address() === '#/settings', 'The old language left something in the address');
    await select.selectOption('de');
    await id('language-note').waitFor();
    // As after the tray: the same address once more.
    await page.reload();
    await until('The next page has the language', htmlLang, 'de');

    part = 'a language that cannot be saved';
    await start('/settings');
    await select.waitFor();
    await mark();
    await set(SAVE_FAIL, 'language');
    await select.selectOption('en-XA');
    await row('language').getByRole('alert').waitFor();
    check(/Not saved/.test(await row('language').textContent()), 'The error');
    check(await marked() && await select.inputValue() === 'de', 'The row does not show the old language');
    await set(SAVE_FAIL, null);

    part = 'texts that do not load';
    await set(TEXTS, null);
    await start('/stats', '?lang=fr');
    await until('An English page', async () => [await htmlLang(), await title()], ['en', 'Stats']);

    part = 'Stats in German';
    await set(TEXTS, german);
    await start('/stats', '?lang=de');
    await until('The title', title, 'Statistik');
    await page.locator('[data-stats-kind="month"]').click();
    const month = await page.evaluate(() => new Date().toLocaleDateString('de', { month: 'long', year: 'numeric' }));
    await until('The month', () => id('stats-period-text').textContent().then(text => text.trim()), month);

    part = 'the test language';
    await set(TEXTS, testTexts);
    const statuses = ['Playing', 'Completed', 'On Hold', 'Not Started'];
    await set('wlib-mock-games', Array.from({ length: 12 }, (_, i) => ({ id: i + 1, title: `Qame ${i + 1}`, exe_path: `/g/${i}.sh`, tags: 'sandbox, romance', play_status: statuses[i % 4], date_added: '2025-01-01T12:00:00Z' })));
    /** Text of the page that is cut off, lies on other text, or was not moved. */
    const problems = () => page.evaluate(() => {
      const found = [];
      const root = document.querySelector('main [data-testid="stats-content"]')?.closest('main > *') ?? document.querySelector('main');
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      const shown = [];
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        const text = node.textContent.trim();
        const parent = node.parentElement;
        if (!text || !parent.checkVisibility({ visibilityProperty: true, opacityProperty: true }) || parent.closest('.sr-only, .stats-grid, svg')) continue;
        const range = document.createRange();
        range.selectNodeContents(node);
        const boxes = [...range.getClientRects()].filter(box => box.width > 1 && box.height > 1);
        if (!boxes.length) continue;
        shown.push({ node, text, boxes });
        for (let box = parent; box && box !== root; box = box.parentElement) {
          const style = getComputedStyle(box);
          if (style.overflowX === 'visible' || /auto|scroll/.test(style.overflowX)) continue;
          if (box.scrollWidth > box.clientWidth + 1 && !box.title && !/Qame|Game|Removed/.test(text)) found.push(`cut: ${text}`);
          break;
        }
        const width = document.documentElement.clientWidth;
        if (boxes.some(box => box.right > innerWidth + 1) && !parent.closest('[class*="scroll"]')) found.push(`outside of ${width}: ${text}`);
      }
      for (let i = 0; i < shown.length; i += 1) for (let j = i + 1; j < shown.length; j += 1) {
        if (shown[i].node.parentElement === shown[j].node.parentElement) continue;
        for (const a of shown[i].boxes) for (const b of shown[j].boxes) {
          const x = Math.min(a.right, b.right) - Math.max(a.left, b.left), y = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
          if (x > 2 && y > Math.min(a.height, b.height) * 0.35) found.push(`overlap: ${shown[i].text} / ${shown[j].text}`);
        }
      }
      return { found: [...new Set(found)], texts: shown.map(({ text }) => text) };
    });
    const months = await page.evaluate(() => Array.from({ length: 12 }, (_, i) => ['long', 'short'].map(month => new Date(2027, i, 1).toLocaleDateString(undefined, { month }))).flat().concat(Array.from({ length: 7 }, (_, i) => ['long', 'short', 'narrow'].map(weekday => new Date(2027, 0, i + 1).toLocaleDateString(undefined, { weekday }))).flat()));
    // Titles, tags and play statuses keep their own words.
    const names = new RegExp(`Qame \\d+|The Long Summer at .*|Neon Harbor|Old Prototype|sandbox|romance|[23]dcg|management|Finished|Playing|On hold|Not started|\\b(${months.join('|')})\\b`, 'g');
    let texts = 0;
    for (const theme of ['dark', 'light']) for (const [scale, width] of [['100', 1280], ['150', 1280], ['100', 900]]) {
      part = `the test language: ${theme}, ${scale} %, ${width} px`;
      await page.setViewportSize({ width, height: 900 });
      await set('wlib-theme', theme);
      await set('wlib-interface-scale', scale);
      await start('/stats', '?lang=en-XA');
      check(await page.evaluate(theme => document.documentElement.classList.contains('light') === (theme === 'light'), theme), 'The theme');
      check(await page.evaluate(() => Math.round(document.documentElement.currentCSSZoom * 100)) === Number(scale), 'The scale');
      for (const kind of ['all', 'year', 'month']) {
        await page.locator(`[data-stats-kind="${kind}"]`).click();
        await until('The numbers', () => id('stats-content').getAttribute('aria-busy'), 'false');
        await page.waitForTimeout(150);
        const { found, texts: shown } = await problems();
        check(!found.length, `${kind}: ${found.slice(0, 6).join('\n')}`);
        const plain = shown.filter(text => /[A-Za-z]{2}/.test(text.replace(names, '')));
        check(!plain.length, `${kind}: not from locales: ${plain.slice(0, 8).join(' | ')}`);
        texts += shown.length;
      }
    }
    check(texts > 500, `Only ${texts} texts were checked`);
    await page.setViewportSize({ width: 1280, height: 900 });
    for (const key of ['wlib-theme', 'wlib-interface-scale']) await set(key, null);

    part = 'trying a file';
    await set(TEXTS, null);
    await set(SETTINGS, { onboarding: 'done' });
    await start('/settings');
    const choose = id('translation-choose');
    await choose.click();
    await page.waitForTimeout(300);
    check(await id('translation-file').count() === 0, 'A closed dialog changes the row');
    await set(CHOICE, { error: 'Line 7: There is no comma at the end of this line.' });
    await choose.click();
    await until('The reason', () => id('translation-file').getByRole('alert').textContent().then(text => text.trim()), 'Line 7: There is no comma at the end of this line.');
    const problem = (line, name) => ({ line, name, message: 'The value {{period}} is missing.' });
    const tried = { path: '/home/you/de.json', in_use: true, error: '', error_line: 0, language: 'Deutsch', code: 'de', translated: 20, total: 180, problem_count: 3, problems: [problem(4, 'stats.a'), problem(5, 'stats.b'), problem(9, 'stats.c')] };
    await set(CHOICE, { file: tried });
    await set(TEXTS, german);
    await mark();
    await choose.click();
    await until('The page loads with the file', () => htmlLang(), 'de');
    check(await address() === '?lang=de&langFile=1#/settings', `The address is ${await address()}`);
    await id('translation-problems').waitFor();
    check((await id('translation-problems').locator('li').allTextContents()).join('|') === 'Line 4, stats.a: The value {{period}} is missing.|Line 5, stats.b: The value {{period}} is missing.|Line 9, stats.c: The value {{period}} is missing.', 'The mistakes');
    check(/In use for Deutsch\. It translates 20 of 180 texts\./.test(await id('translation-file').textContent()), 'What the file translates');
    check(await select.isDisabled() && /Stop it to choose a language/.test(await id('language-note').textContent()), 'A language can be chosen while a file is tried');
    await until('The focus is on the file row', () => page.evaluate(() => document.activeElement?.dataset.testid), 'translation-choose');

    part = 'a corrected file';
    await set(CHOICE, { file: { ...tried, problem_count: 0, problems: [] } });
    await set(TEXTS, { ...german, 'settings.language.label': 'Die Sprache' });
    await id('translation-load-again').click();
    await until('The corrected text', () => row('language').locator('label').first().textContent().then(text => text.trim()), 'Die Sprache');
    check(await id('translation-problems').count() === 0, 'Old mistakes stay');
    await page.getByPlaceholder('Replay later').first().fill('Not added yet');
    await mark();
    await id('translation-load-again').click();
    await id('translation-waits').waitFor();
    check(await marked() && /the next time it starts/.test(await id('translation-waits').textContent()), 'Unsaved input is gone');
    await page.getByPlaceholder('Replay later').first().fill('');
    await id('translation-stop').click();
    await until('English again', htmlLang, 'en');
    await until('The language can be chosen again', () => select.isEnabled(), true);
    check(await address() === '#/settings' && await id('translation-stop').count() === 0, 'The file is still there');
    check(!errors.length, `Errors in the page: ${errors.join('\n')}`);
    return `ok, ${texts} texts in the test language`;
  } catch (error) {
    throw Error(`${part}: ${error.message}`);
  } finally {
    page.off('pageerror', onError);
    await page.evaluate(([keys, old]) => keys.forEach((key, i) => { if (old[i] === null) localStorage.removeItem(key); else localStorage.setItem(key, old[i]); }), [keys, old]).catch(() => {});
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url);
  }
}
