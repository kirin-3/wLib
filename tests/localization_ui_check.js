// SPDX-License-Identifier: GPL-3.0-or-later
// The text of the page in the test language, and the rows for languages. docs/localization.md
// Run against the Vite mock app with
// playwright-cli run-code --filename tests/localization_ui_check.js.
// The address says what to check, because all views together take many minutes:
//   (nothing)          the rows in Settings, a change of language, trying a file, and Stats
//   ?check=library     the views and dialogs of these areas (AREAS below), with commas
//   &language=de       the same with the real texts of a language, in place of the test language
// Each view is checked in the dark theme, and in the light one at 150 % and in a window of 900 px: no text that
// was not moved, no text that is cut off or lies on other text, no control outside. In a real language nothing shows
// where a text came from; there no Chinese label is a column of characters, and no word is broken without a hyphen.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const LANGUAGES = 'wlib-mock-languages', TEXTS = 'wlib-mock-language-texts', FILE = 'wlib-mock-translation-file', CHOICE = 'wlib-mock-translation-choice';
  const SETTINGS = 'wlib-mock-settings', SAVE_FAIL = 'wlib-mock-save-settings-fail';
  const keys = [LANGUAGES, TEXTS, FILE, CHOICE, SETTINGS, SAVE_FAIL, 'wlib-mock-games', 'wlib-mock-stats', 'wlib-mock-smart-collections', 'wlib-library-view-state', 'wlib-stats-enabled', 'wlib-theme', 'wlib-interface-scale', 'wlib-text-size', 'wlib-tv-mode', 'wlib-nav-collapsed', 'wlib-ui-motion',
    'wlib-mock-platform', 'wlib-mock-decensor', 'wlib-mock-mods', 'wlib-mock-recipes', 'wlib-mock-scan-games', 'wlib-mock-dlsite', 'wlib-mock-update-errors', 'wlib-mock-changelog', 'wlib-mock-rpdl', 'wlib-mock-app-version', 'wlib-mock-app-release', 'wlib-mock-app-update', 'wlib-mock-browser-download-rows', 'wlib-mock-download-demo',
    'wlib-mock-discover-languages', 'wlib-mock-discover-searches', 'wlib-mock-discover-hidden', 'wlib-mock-discover-taste', 'discover.view',
    'wlib-mock-storage-mode', 'wlib-mock-sync', 'wlib-mock-onboarding'];
  const wanted = new URL(url).searchParams.get('check')?.split(',') ?? null;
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

  let part = 'setup';

  // The texts of wLib, from locales/.
  const shipped = await page.evaluate(async () => {
    const code = await (await fetch('/src/i18n/index.ts')).text();
    const file = /"([^"]*locales\/)en\.json[^"]*"/.exec(code)[1];
    return Object.fromEntries(await Promise.all(['en', 'de', 'tr', 'zh-CN'].map(async code => [code, { ...(await import(`${file}${code}.json?import`)).default }])));
  });
  const english = shipped.en;
  const language = new URL(url).searchParams.get('language');
  check(!language || wanted && language !== 'en' && Object.hasOwn(shipped, language), `There is no check with language=${language}`);
  // The test language of `scripts/locales.py pseudo`.
  const FROM = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz', TO = 'ÅƁÇÐÉƑĜĤÎĴĶĻṀÑÖÞǪŔŜŢÛṼŴẊÝŽåƀçðéƒĝĥîĵķļɱñöþǫŕšţûṽŵẋýž';
  const pseudo = text => {
    const parts = text.split(/(\{\{[^{}]*\}\}|<\/?[a-z][a-z0-9_]*>)/);
    const letters = parts.filter((_, i) => i % 2 === 0).join('').length;
    return `[${parts.map((part, i) => i % 2 ? part : [...part].map(c => TO[FROM.indexOf(c)] ?? c).join('')).join('')}${'š'.repeat(Math.max(1, Math.round(letters * 0.4)))}]`;
  };
  const testTexts = Object.fromEntries(Object.entries(english).map(([name, text]) => [name, pseudo(text)]));
  let testing = false;
  /** The text of this name as the page shows it now, for a locator. */
  const say = (name, values = {}) => (testing && (language ? shipped[language] : testTexts)[name] || english[name]).replace(/\{\{(\w+)\}\}/g, (_, key) => values[key]);
  const press = (name, values, role = 'button') => page.getByRole(role, { name: say(name, values), exact: true }).first().click();
  const languages = [{ code: 'en', name: 'English' }, { code: 'de', name: 'Deutsch' }, { code: 'en-XA', name: '[Test language]' }];
  const german = { 'settings.language.label': 'Sprache', 'stats.title': 'Statistik', 'stats.recap.lead': 'Gespielt: <time>{{time}}</time>', 'settings.language.next_start': '' };

  // --- the views in the test language ---------------------------------------------

  // What the mock backend answers is English on purpose: `window.mockWords` collects it.
  const collect = () => {
    window.mockWords = new Set();
    const add = value => {
      if (typeof value === 'string') { if (value.length > 1) window.mockWords.add(value); }
      else if (value && typeof value === 'object') Object.values(value).forEach(add);
    };
    void import('/src/services/mock/backend.ts').then(({ mockBackend }) => {
      const respond = mockBackend.respond;
      mockBackend.respond = async (...args) => { const answer = await respond.apply(mockBackend, args); add(answer); return answer; };
    });
  };
  const names = await page.evaluate(async () => {
    const code = await (await fetch('/src/i18n/pageText.ts?raw')).text();
    return [...code.slice(code.indexOf('const NAMES'), code.indexOf('];')).matchAll(/"([^"]+)"/g)].map(([, name]) => name.replaceAll('\\', ''));
  });
  /** What is wrong with the text and the controls that show now, each with its place in the page. */
  const problems = (own, inside) => page.evaluate(([names, own, inside, real]) => {
    const found = [];
    const dialogs = [...document.querySelectorAll('[role="dialog"], [role="alertdialog"], [role="menu"]')].filter(el => el.checkVisibility() && !el.closest('[inert], [aria-hidden="true"]'));
    const root = dialogs.at(-1) ?? document.querySelector(inside);
    const placeOf = el => { const path = []; for (let at = el; at && at !== root; at = at.parentElement) path.unshift(`${at.localName}${[...at.parentElement?.children ?? []].indexOf(at)}`); return path.join('>'); };
    const add = (kind, el, text) => found.push({ kind, place: placeOf(el), text: text.replace(/\s+/g, ' ').slice(0, 120) });
    const words = [...names, ...own, ...window.mockWords ?? []].sort((a, b) => b.length - a.length);
    const dates = new RegExp(`\\b(${Array.from({ length: 12 }, (_, i) => ['long', 'short'].map(month => new Date(2027, i, 1).toLocaleDateString(undefined, { month }))).flat()
      .concat(Array.from({ length: 7 }, (_, i) => ['long', 'short', 'narrow'].map(weekday => new Date(2027, 0, i + 1).toLocaleDateString(undefined, { weekday }))).flat(), 'AM', 'PM').join('|')})\\b`, 'g');
    /** The English words that did not come from locales/ or the backend. */
    const notMoved = text => {
      if (real) return '';
      let rest = text;
      for (let before = ''; before !== rest;) { before = rest; rest = rest.replace(/\[[^[\]]*\]/g, ' '); }
      if (!/[A-Za-z]{2}/.test(rest) || words.includes(rest.trim())) return '';
      for (const word of words) if (rest.includes(word)) rest = rest.replaceAll(word, ' ');
      return /[A-Za-z]{2}/.test(rest.replace(dates, '').replace(/\bv?\d[\w.]*/g, '')) ? text : '';
    };
    const isShown = el => el.checkVisibility({ visibilityProperty: true, opacityProperty: true });
    // On top at its middle: not under a sticky header, a menu or a dialog, and not scrolled away.
    const onTop = (el, box) => { const hit = document.elementFromPoint((box.left + box.right) / 2, (box.top + box.bottom) / 2); return !!hit && (el.contains(hit) || hit.contains(el)); };
    const scrolls = el => { for (let at = el; at && at !== document.body; at = at.parentElement) if (/auto|scroll/.test(getComputedStyle(at).overflowX) && at.scrollWidth > at.clientWidth + 1) return true; return false; };
    // The whole text is there on hover.
    const hinted = (el, text) => !!el.closest('[title]')?.title.includes(text);
    /** The rectangle of each character. */
    const lettersOf = (node, from, to) => Array.from({ length: to - from }, (_, i) => {
      const range = document.createRange();
      range.setStart(node, from + i); range.setEnd(node, from + i + 1);
      return range.getBoundingClientRect();
    }).filter(box => box.width);
    const linesOf = boxes => boxes.reduce((count, box, i) => count + (!i || box.top > boxes[i - 1].bottom - 2 ? 1 : 0), 0);
    /** Lines that no reader wants: a label with one Chinese character on each, and a word that goes on in the next one without a hyphen. */
    const uglyLines = (node, boxes) => {
      const text = node.textContent, letters = text.trim();
      if (/^\p{Script=Han}{2,12}$/u.test(letters)) {
        const from = text.indexOf(letters);
        return linesOf(lettersOf(node, from, from + letters.length)) === letters.length ? 'column of characters' : '';
      }
      for (const { index, 0: word } of text.matchAll(/[\p{Script=Latin}\u00ad]{2,}/gu)) {
        const places = lettersOf(node, index, index + word.length);
        const next = places.findIndex((box, i) => i && box.top > places[i - 1].bottom - 2);
        // The box of a line has the hyphen that the browser adds, the box of its last letter does not.
        if (next > 0 && !boxes.some(box => Math.abs(box.bottom - places[next - 1].bottom) < 2 && box.right > places[next - 1].right + 2)) return 'broken word';
      }
      return '';
    };
    let count = 0;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT), shown = [];
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const text = node.textContent.trim(), parent = node.parentElement;
      if (!text || !isShown(parent) || parent.closest('svg, style, textarea, .release-notes-md, .cover-placeholder-initials')) continue;
      count += 1;
      if (notMoved(text)) add('not from locales', parent, text);
      if (parent.closest('.sr-only, .discover-skip, .stats-grid, option')) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      const boxes = [...range.getClientRects()].filter(box => box.width > 1 && box.height > 1);
      if (!boxes.length || !real && !text.includes('[')) continue;
      const ugly = real && boxes.length > 1 ? uglyLines(node, boxes) : '';
      if (ugly) add(ugly, parent, text);
      if (boxes.every(box => onTop(parent, box))) shown.push({ parent, text, boxes });
      let clipped = false;
      for (let box = parent; box && box !== root; box = box.parentElement) {
        const style = getComputedStyle(box);
        if (style.overflowX === 'visible') continue;
        clipped = true;
        const area = box.getBoundingClientRect();
        if (!/auto|scroll/.test(style.overflowX) && boxes.some(({ left, right }) => right > area.right + 1 || left < area.left - 1) && !hinted(box, text)) add(style.textOverflow === 'ellipsis' ? 'shortened' : 'cut', parent, text);
        break;
      }
      if (!clipped && boxes.some(box => box.right > innerWidth + 1) && !scrolls(parent)) add('outside', parent, text);
    }
    for (const el of root.querySelectorAll('[title], [aria-label], [placeholder], [aria-description], [aria-valuetext], [alt]')) {
      if (!isShown(el)) continue;
      for (const name of ['title', 'aria-label', 'placeholder', 'aria-description', 'aria-valuetext', 'alt']) if (notMoved(el.getAttribute(name) ?? '')) add(`not from locales, ${name}`, el, el.getAttribute(name));
    }
    // The part of a box that its scroll areas show.
    const seen = (el, box) => {
      let { left, top, right, bottom, width, height } = box;
      for (let at = el.parentElement; at && at !== document.body; at = at.parentElement) {
        if (getComputedStyle(at).overflowY === 'visible') continue;
        const area = at.getBoundingClientRect();
        [left, top, right, bottom] = [Math.max(left, area.left), Math.max(top, area.top), Math.min(right, area.right), Math.min(bottom, area.bottom)];
      }
      return { left, top, right, bottom, width, height };
    };
    const meet = (a, b) => [Math.min(a.right, b.right) - Math.max(a.left, b.left), Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top)];
    for (let i = 0; i < shown.length; i += 1) for (let j = i + 1; j < shown.length; j += 1) {
      const [one, two] = [shown[i], shown[j]];
      if (one.parent === two.parent) continue;
      if (one.boxes.some(a => two.boxes.some(b => { const [x, y] = meet(a, b); return x > 2 && y > Math.min(a.height, b.height) * 0.35; }))) add('overlap', one.parent, `${one.text} / ${two.text}`);
    }
    const controls = [...root.querySelectorAll('button, select, input:not([type="hidden"]), a[href]')].filter(isShown).map(el => ({ el, box: el.getBoundingClientRect() })).filter(({ el, box }) => box.width > 4 && box.height > 4 && !el.closest('.sr-only'));
    const nameOf = el => el.getAttribute('aria-label') || el.textContent.trim() || el.id;
    for (const { el, box } of controls) if ((box.right > innerWidth + 1 || box.left < -1) && !scrolls(el)) add('control outside', el, nameOf(el));
    const top = controls.filter(({ el, box }) => onTop(el, box)).map(({ el, box }) => ({ el, box: seen(el, box) }));
    // A control that scrolls under a bar that stays in place does not lie on the controls of the bar.
    const bar = el => { for (let at = el; at && at !== root; at = at.parentElement) if (getComputedStyle(at).position === 'sticky') return at; return null; };
    for (let i = 0; i < top.length; i += 1) for (let j = i + 1; j < top.length; j += 1) {
      const [x, y] = meet(top[i].box, top[j].box);
      if (x > 3 && y > 3 && bar(top[i].el) !== bar(top[j].el)) continue;
      if (!(x > 3 && y > 3) || top[i].el.contains(top[j].el) || top[j].el.contains(top[i].el)) continue;
      // A link inside a sentence can have a part on each of two lines.
      if ([...top[i].el.getClientRects()].some(one => [...top[j].el.getClientRects()].some(two => { const [x, y] = meet(one, two); return x > 3 && y > 3; }))) add('controls overlap', top[i].el, `${nameOf(top[i].el)} / ${nameOf(top[j].el)}`);
    }
    return { found, count };
  }, [names, own, inside, !!language]);

  const libraryGames = Array.from({ length: 9 }, (_, i) => ({
    id: i + 1, title: `Qame ${i + 1}`, exe_path: i === 3 ? '' : `/g/${i}/game.sh`, engine: ["Ren'Py", 'Unity', 'Others'][i % 3], tags: 'sandbox, romance', developer: 'Qev',
    play_status: ['Playing', 'Completed', 'Not Started'][i % 3], version: '1.0', latest_version: i % 2 ? '1.1' : '1.0', f95_url: `https://f95zone.to/threads/${i + 1}/`,
    rating: '4.5 (100 reviews)', rating_count: 100, is_favorite: i === 0, thread_completed: i === 1, thread_onhold: i === 2 ? 1 : 0, series: i < 2 ? 'Qeries' : '', playtime_seconds: i * 4000,
    last_played: i % 2 ? '2026-12-01T12:00:00Z' : null, date_added: '2025-01-01T12:00:00Z', collections: i === 4 ? ['Backlog'] : [],
  }));
  const statuses = ['Playing', 'Completed', 'On Hold', 'Not Started'];
  const statsGames = Array.from({ length: 12 }, (_, i) => ({ id: i + 1, title: `Qame ${i + 1}`, exe_path: `/g/${i}.sh`, tags: 'sandbox, romance', play_status: statuses[i % 4], date_added: '2025-01-01T12:00:00Z' }));
  /**
   * The views and dialogs of each area. `path` is opened with the data of `store`;
   * then each step is one state to check: its name, and what brings it on screen.
   * `own` has words of the mock data that no answer of the backend has as they show,
   * `inside` the part of the page to look at when no dialog is open.
   */
  const closing = work => page.evaluate(work => window.dispatchEvent(new CustomEvent('wlib-close-request', { detail: { work } })), work);
  const AREAS = {
    frame: [{
      path: '/stats', inside: 'aside',
      steps: [
        ['navigation', async () => {}],
        ['navigation, narrow', () => page.evaluate(() => document.querySelector('aside [aria-expanded]')?.click())],
        ['closing', async () => {
          await closing([
            { kind: 'download', job: '', count: 3, titles: ['[Alpha]', '[Beta]', '[Gamma]'] },
            { kind: 'game', job: '', count: 1, titles: ['[Delta]'] },
            { kind: 'files', job: 'install', count: 1, titles: ['[Epsilon]'] },
          ]);
          await page.getByRole('dialog').waitFor();
        }],
      ],
    }],
    library: [{
      path: '/', store: {
        'wlib-mock-games': libraryGames,
        [SETTINGS]: { onboarding: 'done', collections: ['Backlog'], library_filter_presets: [{ name: 'Smart one', filterEngines: ["Ren'Py"], filterStatuses: ['Playing'], sortBy: 'title', sortDir: 'asc' }] },
      },
      own: ['Backlog', 'Smart one', 'sandbox', 'romance', 'XS', 'XL'],
      steps: [
        ['grid', () => page.locator('[data-game-id]').first().waitFor()],
        ['actions of a game', async () => {
          await page.locator('[data-game-id]').first().click({ button: 'right' });
          await page.locator('#context-remove-hint').waitFor({ state: 'attached' });
        }],
        ['view menu', async () => {
          await page.keyboard.press('Escape');
          await page.locator('.library-view-menu button').first().click();
          await page.locator('.library-view-menu [role^="menuitem"]').first().waitFor();
        }],
        ['list', async () => {
          await page.getByRole('menuitemradio', { name: say('library.header.list') }).first().click();
          await page.keyboard.press('Escape');
          await page.locator('table tbody tr').first().waitFor();
        }],
        ['filters', async () => {
          if (await page.locator('.library-toolbar-controls button').first().getAttribute('aria-expanded') !== 'true') await page.locator('.library-toolbar-controls button').first().click();
          await page.locator('#library-filter-status button').first().click();
          await page.locator('#library-filter-sources [data-filter-exclude]').nth(2).click({ force: true });
        }],
        ['selection', async () => {
          if (await page.locator('.filters-backdrop').count()) await press('library.filter.close_filters');
          await press('common.button.select');
          for (const row of [0, 1]) await page.locator('[data-game-id] input[type="checkbox"], [data-game-id] [role="checkbox"], .row-selection-mark').nth(row).click();
          await page.locator('[data-bulk-menu]').first().waitFor();
        }],
        ['bulk menu', async () => {
          await page.locator('[data-bulk-menu]').last().click();
          await page.getByRole('menu').waitFor();
        }],
        ['nothing found', async () => {
          await page.keyboard.press('Escape');
          await page.locator('.library-search-input').last().fill('zzz');
          await page.waitForTimeout(400);
        }],
      ],
    }, {
      path: '/', store: { 'wlib-mock-games': [] },
      steps: [['first run', () => page.locator('#library-first-run-title').waitFor()]],
    }],
    game: [{
      path: '/', store: {
        'wlib-mock-games': [{
          ...libraryGames[1], id: 1, title: 'Qame', original_title: 'Qriginal', publisher: 'Qublisher', overview: 'Qoverview', skipped_version: '', language: 'English', release_date: '2026-02-03', personal_bookmarks: [{ url: 'https://example.com/a', label: 'Qlabel' }],
          note_links: [{ url: 'https://example.com/w', label: 'Qguide' }], progress: '', lc_url: 'https://lewdcorner.com/threads/2/', command_line_args: '',
          launch_targets: [{ id: 5, label: 'Qart 2', exe_path: '/g/1/two.sh', version: '1.0', version_kind: 'part' }],
        }],
      },
      own: ['Qame', 'Qriginal', 'Qublisher', 'Qoverview', 'Qlabel', 'Qguide', 'Qart 2', 'Qev', 'Qeries', 'sandbox', 'romance', 'English', 'game.sh', 'two.sh', 'example.com', 'f95zone.to', '/g/1/', 'QA', 'Alt+U', 'mount-saves.sh', 'backup.sh', 'game_dir', '/home/me/'],
      steps: [
        ['overview', async () => {
          await page.locator('[data-game-id]').first().click();
          await page.locator('#game-detail-panel-Overview').waitFor();
        }],
        ...['Journal', 'Launch', 'Compatibility', 'Info', 'Notes', 'Tools', 'Mods'].map(tab => [tab, async () => {
          await page.locator(`#game-detail-tab-${tab}`).click();
          await page.locator(`#game-detail-panel-${tab}`).waitFor();
          for (const closed of await page.locator(`#game-detail-panel-${tab} details:not([open]) > summary`).all()) await closed.click().catch(() => {});
        }]),
        ['more menu', async () => {
          await press('game.header.more_actions');
          await page.getByRole('menu').waitFor();
        }],
        ['move', async () => {
          await press('game.action.move', {}, 'menuitem');
          await page.getByRole('dialog', { name: say('game.move.title_game', { title: 'Qame' }) }).waitFor();
        }],
        ['uninstall', async () => {
          await page.keyboard.press('Escape');
          await press('game.header.more_actions');
          await press('game.action.uninstall', {}, 'menuitem');
          await page.getByRole('dialog', { name: say('game.uninstall.title_game', { title: 'Qame' }) }).waitFor();
        }],
        ['collections', async () => {
          await page.keyboard.press('Escape');
          await page.locator('.collection-chip').click();
        }],
      ],
    }],
    tools: [
      ...[["Ren'Py", 'renpy'], ['RPGM', 'rpgm'], ['RGSS', 'rgss'], ['Unity', 'unity']].map(([engine, kind]) => ({
        path: '/', store: { 'wlib-mock-games': [{ ...libraryGames[1], title: 'Qame', engine }], 'wlib-mock-platform': 'windows', 'wlib-mock-decensor': 'recommended' },
        own: ['Qame', 'QA', 'Alt+U', '/g/1/', 'HP', 'MP', 'XP', 'VX', 'VX Ace', 'party', 'actors', '<name>.wlib-backup'],
        steps: [
          [`tools, ${kind}`, async () => {
            await page.locator('[data-game-id]').first().click();
            await page.locator('#game-detail-tab-Tools').click();
            await page.locator('#game-detail-panel-Tools .tools-card').first().waitFor();
            await page.waitForTimeout(600);
          }],
          ...(kind === 'rpgm' ? ['party', 'actors', 'switches', 'variables', 'raw'].map((tab, i) => [`save editor, ${tab}`, async () => {
            if (!i) await press('common.button.open');
            await page.locator(`#rpgm-editor-tab-${tab}`).click();
          }]) : []),
        ],
      })),
      {
        path: '/', store: { 'wlib-mock-games': [{ ...libraryGames[1], title: 'Qame', engine: 'RPGM' }], 'wlib-mock-mods': 'demo', 'wlib-mock-recipes': 'demo' }, own: ['Qame', 'QA', 'Alt+U', '/g/1/', 'HP', 'MP', 'XP', 'VX', 'VX Ace', 'party', 'actors', '<name>.wlib-backup'],
        steps: [
          ['mods', async () => {
            await page.locator('[data-game-id]').first().click();
            await page.locator('#game-detail-tab-Mods').click();
            await page.getByTestId('recipes-section').waitFor();
          }],
          ['make a recipe', async () => {
            await page.getByTestId('recipe-make').click();
            await page.getByTestId('recipe-make-require').waitFor();
          }],
        ],
      },
    ],
    settings: ['linux', 'windows'].map(platform => ({
      path: '/settings', store: { 'wlib-mock-platform': platform, 'wlib-mock-games': libraryGames },
      own: ['Backlog', 'qev', 'Ctrl+F', 'Ctrl+N', 'Shift+F10', 'KiB/s', 'MiB/s', 'KiB', 'MiB', 'English', '~/Downloads', '/path/to/0x52_URM.rpa', '/home/me/', 'mount-saves.sh', 'backup.sh', 'C:\\Scripts\\mount-saves.bat', 'game_dir', 'game_exe',
        'WLIB_GAME_ID', 'WLIB_GAME_TITLE', 'WLIB_GAME_VERSION', 'WLIB_GAME_DIR', 'WLIB_GAME_EXE', 'WLIB_PLAY_SECONDS'],
      steps: ['library', 'downloads', 'running-games', 'sources', 'appearance', 'steam', 'advanced'].map(section => [section, async () => {
        await page.locator('[data-settings-group]').first().waitFor({ state: 'attached' });
        // In the wide window a button for each section, in the narrow one a list.
        await page.evaluate(section => {
          for (const closed of document.querySelectorAll(`#${section} .settings-group-toggle[aria-expanded="false"]`)) closed.click();
          for (const closed of document.querySelectorAll(`#${section} details:not([open]) > summary`)) closed.click();
        }, section);
        await page.waitForTimeout(300);
        await page.evaluate(section => document.getElementById(section)?.scrollIntoView(), section);
      }]),
    })),
    add: [{
      path: '/', store: { [SETTINGS]: { onboarding: 'done', catalog_enabled: true, lc_enabled: true, library_folders: ['/home/k/Games', '/mnt/Games'], library_folder: '/home/k/Games' }, 'wlib-mock-games': libraryGames, 'wlib-mock-scan-games': [
        { title: 'Eternum', version: '0.8', engine: "Ren'Py", exe_path: '/old/Eternum-0.8/Eternum.exe' }, { title: 'Gamma', version: '', engine: '', exe_path: '/old/Gamma/Gamma.exe' },
      ] },
      own: ['Qame', 'Quest', 'zz', '/old', '/home/k/Games', '/mnt/Games', '/path/to/games', '/path/to/game.exe', '/games/Archive-1.2.zip', 'Eternum', 'RJ123456', 'https://', 'example.com', 'f95zone.to', 'dlsite.com', 'threads', 'maniax', 'work', 'product_id', 'html', '{creator}', '{title}', '{version}', 'Archive', 'zip', 'Game.exe', '%command%'],
      steps: [
        ['add a game', async () => {
          await press('library.header.add_game');
          await page.locator('#add-game-lookup').waitFor();
          await page.evaluate(() => { for (const closed of document.querySelectorAll('[role="dialog"] button[aria-expanded="false"]')) closed.click(); });
        }],
        ['add a game, lookup', async () => {
          await page.locator('#add-game-lookup').fill('Quest');
          await page.locator('[data-lookup-option="result"]').first().waitFor();
        }],
        ['add a game, chosen', async () => {
          await page.locator('[data-lookup-option="result"]').first().click();
          await page.locator('[data-selected-item]').first().waitFor();
        }],
        ['add a game, many links', async () => {
          await page.locator('#add-game-lookup').evaluate(field => {
            const data = new DataTransfer();
            data.setData('text', 'https://f95zone.to/threads/5150/\nhttps://example.com/page\nzz');
            field.focus();
            field.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
          });
          await page.locator('[data-lookup-option="multi"]').click();
          await page.locator('[data-paste-confirm]').first().waitFor();
        }],
      ],
    }, {
      path: '/', store: { [SETTINGS]: { onboarding: 'done', catalog_enabled: true, library_folders: ['/home/k/Games', '/mnt/Games'], library_folder: '/home/k/Games' }, 'wlib-mock-games': libraryGames, 'wlib-mock-scan-games': [
        { title: 'Eternum', version: '0.8', engine: "Ren'Py", exe_path: '/old/Eternum-0.8/Eternum.exe' }, { title: 'Gamma', version: '', engine: '', exe_path: '/old/Gamma/Gamma.exe' },
      ] },
      own: ['/old', 'Eternum', '/home/k/Games', '/mnt/Games', '/path/to/games', '{creator}', '{title}', '{version}', 'Archive', 'zip', 'Game.exe'],
      steps: [
        ['import a folder', async () => {
          await press('library.header.more_ways_to_add');
          await press('library.header.import_folder', {}, 'menuitem');
          await page.getByRole('dialog').locator('input').first().fill('/old');
          await press('add.import.scan');
          await page.locator('[data-match-kind], .scan-item').first().waitFor();
          await page.locator('input[type="radio"][value="copy"]').click();
        }],
        ['install an archive', async () => {
          await page.keyboard.press('Escape');
          await page.keyboard.press('Escape');
          await press('library.header.more_ways_to_add');
          await press('library.header.install_from_archive', {}, 'menuitem');
          await page.locator('#install-archive-file').fill('/games/Archive-1.2.zip');
          await page.locator('#install-archive-file').press('Tab');
          await page.waitForTimeout(700);
        }],
      ],
    }, {
      path: '/import-export', store: { 'wlib-mock-games': libraryGames, 'wlib-mock-dlsite': 'connected' },
      own: ['Games.fic', 'f95zone-library.json', '/home/user/'],
      steps: [
        ['another app', async () => { await page.locator('.backup-tab').nth(2).click(); await page.waitForTimeout(400); }],
        ['DLsite', async () => {
          await id('backup-tab-dlsite').click();
          await press('add.dlsite.read_my_purchases');
          await page.locator('.dlsite-row-title').first().waitFor();
        }],
      ],
    }],
    updates: [{
      path: '/updates', store: {
        'wlib-mock-games': libraryGames, 'wlib-mock-update-errors': '1', 'wlib-mock-changelog': '', 'wlib-mock-rpdl': 'qev', 'wlib-mock-app-version': '1.0.0', 'wlib-mock-app-release': 'newer', 'wlib-mock-app-update': '',
        [SETTINGS]: { onboarding: 'done', whats_new_seen_version: '1.0.0', catalog_enabled: true, lc_enabled: true },
      },
      own: ['Windows/Linux', 'Temporary failure in name resolution', 'Update it with your AUR helper, for example paru -Syu.'],
      steps: [
        ['updates', () => id('updates-bulk-bar').waitFor()],
        ['selection', () => page.locator('.bulk-select input').check()],
        ['menu of a row', async () => {
          await press('updates.page.more_update_actions');
          await page.getByRole('menu').waitFor();
        }],
        ['settings', async () => {
          await page.keyboard.press('Escape');
          await press('updates.page.update_settings');
          await page.getByRole('dialog').waitFor();
        }],
        ['changelog', async () => {
          await page.keyboard.press('Escape');
          await id('update-changelog-btn').first().click();
          await page.getByRole('dialog').waitFor();
          await page.waitForTimeout(700);
        }],
        ['choose a build', async () => {
          await page.keyboard.press('Escape');
          await press('updates.page.download_update');
          await page.getByRole('dialog').getByText('Windows/Linux').first().waitFor();
          await page.waitForTimeout(600);
          await page.evaluate(() => { for (const closed of document.querySelectorAll('[role="dialog"] details:not([open]) > summary')) closed.click(); });
        }],
        ['after a check', async () => {
          await page.keyboard.press('Escape');
          await press('updates.page.check_all_games');
          await id('update-check-summary').waitFor({ timeout: 30000 });
        }],
      ],
    }, {
      path: '/updates', store: { 'wlib-mock-games': [] }, steps: [['not checked yet', () => page.locator('main h2').first().waitFor()]],
    }],
    downloads: [{
      path: '/downloads', own: ['MEGA · Win/Linux'], store: { 'wlib-mock-games': Array.from({ length: 10 }, (_, i) => ({ ...libraryGames[1], id: 71 + i, title: `Qame ${i + 1}` })), 'wlib-mock-browser-download-rows': '1', 'wlib-mock-download-demo': '1' },
      steps: [
        ['downloads', () => id('section-seeding').waitFor()],
        ['settings', async () => {
          await press('downloads.page.settings');
          await page.getByRole('dialog').waitFor();
        }],
      ],
    }, {
      path: '/downloads', store: { 'wlib-mock-games': [] }, steps: [['no downloads', () => page.locator('main h2').first().waitFor()]],
    }],
    discover: [{
      path: '/discover', store: { 'wlib-mock-games': [], 'wlib-mock-discover-languages': '', 'wlib-mock-discover-searches': { searches: [{ name: 'Qsearch', search: '', filters: { statuses: ['ongoing'] } }], default: 'Qsearch' } },
      own: ['Qsearch'],
      steps: [
        ['cards', () => page.locator('[data-discover-key]').first().waitFor()],
        ['filters', async () => {
          await page.locator('.discover-chips .filter-clear').click().catch(() => {});
          if (await page.locator('.discover-filters').getAttribute('aria-hidden') === 'true') await page.getByRole('button', { name: say('discover.page.filters'), exact: true }).first().click();
          await page.locator('#discover-filter-languages .filter-pill, #discover-filter-languages button').first().click();
          await page.locator('#discover-filter-status button').first().click();
          await page.locator('#discover-filter-tags button').first().click();
        }],
        ['chips', async () => {
          if (await page.locator('.filters-backdrop').count()) await press('discover.page.close_filters');
        }],
        ['menu of a card', async () => {
          await page.locator('.discover-chips > .filter-clear').click();
          await page.locator('[data-discover-key]').first().click({ button: 'right' });
          await page.getByRole('menu').waitFor();
        }],
        ['a game', async () => {
          await page.keyboard.press('Escape');
          await page.locator('[data-discover-key]').first().click();
          await page.getByRole('dialog').locator('.discover-sections').waitFor();
        }],
        ['Hidden list', async () => {
          await page.keyboard.press('Escape');
          await press('discover.page.hidden_list');
          await page.getByRole('dialog').waitFor();
        }],
        ['Hidden list, search', async () => {
          await page.locator('#hidden-tab-tag').click();
          await page.locator('.hidden-search').fill('a');
          await page.waitForTimeout(500);
        }],
        ['your taste', async () => {
          await page.keyboard.press('Escape');
          await page.locator('.discover-toolbar select').selectOption('for_you');
          await press('discover.page.your_taste');
          await page.getByRole('dialog').waitFor();
          await page.waitForTimeout(500);
        }],
        ['nothing found', async () => {
          await page.keyboard.press('Escape');
          await page.locator('.discover-toolbar-search input').fill('zzzz');
          await page.locator('.discover-state').waitFor();
        }],
      ],
    }],
    storage: [{
      path: '/storage', store: { 'wlib-mock-games': libraryGames, 'wlib-mock-storage-mode': 'report' }, own: ['LanternDistrict', 'Library/', 'Studio North/', 'data/'],
      steps: [
        ['report', async () => {
          await page.locator('[data-storage-summary]').waitFor();
          await page.evaluate(() => {
            for (const closed of document.querySelectorAll('.storage-page details:not([open]) > summary')) closed.click();
            for (const closed of document.querySelectorAll('.storage-other-toggle[aria-expanded="false"], [data-games-show-all][aria-expanded="false"]')) closed.click();
          });
        }],
        ['menu of a game', async () => {
          await page.locator('[data-game-actions] .menu-button-toggle').first().click();
          await page.getByRole('menu').waitFor();
        }],
        ['clean the safe items', async () => {
          await page.keyboard.press('Escape');
          await page.locator('[data-storage-summary-clean]').click();
          await page.getByRole('alertdialog').or(page.getByRole('dialog')).first().waitFor();
        }],
      ],
    }, {
      path: '/storage', store: { 'wlib-mock-games': [] },
      steps: [
        ['no report yet', () => page.locator('[data-storage-empty]').waitFor()],
        ['scan', () => page.locator('[data-storage-scan-now]').click()],
      ],
    }],
    sync: [
      { path: '/sync', steps: [['sync is off', () => page.locator('.sync-panel').waitFor()]] },
      ...[
        { state: 'idle', location: 'folder', folder_path: '/home/me/Sync', last_synced_at: '2026-12-01T12:00:00Z', last_device: 'Qdevice', covers: { available: true, on: true, total: 312, waiting: false, checked: true, to_upload: 12, to_download: 5, not_there: 3, problem: '', problem_code: '', paths: [{ game_id: 1, title: 'Qame', path: '/qovers/1.png', reason: '' }, { game_id: 2, title: 'Qame', path: '/qovers/2.png', reason: '' }] } },
        { state: 'needs_choice', location: 'dropbox', choice_reason: 'conflict' },
        { state: 'needs_passphrase', location: 'gdrive', encrypted: true },
        { state: 'offline', location: 'folder', folder_path: '/home/me/Sync', paused: true },
      ].map(status => ({
        path: '/sync', store: { 'wlib-mock-sync': { success: true, mock: true, ...status } }, own: ['Qdevice', '/home/me/Sync', 'wlib-library.json', 'Qame', '/qovers/'],
        steps: [
          [status.state, () => page.locator('.sync-panel').waitFor()],
          ...(status.state === 'idle' ? [['encrypt', async () => {
            await page.locator('.sync-encryption input').first().click();
            await page.getByRole('dialog').waitFor();
          }], ['own covers', async () => {
            await page.keyboard.press('Escape');
            await page.locator('.sync-encryption input').last().click();
            await id('sync-covers').waitFor({ state: 'detached' });
            await page.locator('.sync-encryption input').last().click();
            await page.getByRole('dialog', { name: say('sync.covers.ask_title') }).waitFor();
          }]] : []),
        ],
      })),
    ],
    backup: [{
      path: '/import-export', store: { 'wlib-mock-games': libraryGames }, own: ['/path/to/wlib-export.json'],
      steps: [
        ['export', async () => {
          await page.locator('.backup-tab').first().click();
          await page.evaluate(() => { for (const box of document.querySelectorAll('main input[type="checkbox"]:not(:checked):not(:disabled)')) box.click(); });
        }],
        ['import', async () => {
          await page.locator('.backup-tab').nth(1).click();
          await page.locator('main input[type="text"]').first().fill('/home/me/wlib-export.json');
          await press('backup.page.inspect_backup');
          await page.waitForTimeout(600);
        }],
        ['F95 account', async () => {
          await id('backup-tab-f95').or(page.locator('.backup-tab').nth(3)).first().click();
          await press('backup.page.read_my_f95_lists');
          await page.waitForTimeout(1500);
        }],
      ],
    }],
    setup: [{
      path: '/', store: { 'wlib-mock-games': [], 'wlib-mock-onboarding': {}, [SETTINGS]: { catalog_enabled: true, lc_enabled: true } },
      steps: [
        ['welcome', () => id('onboarding-overlay').getByRole('dialog').waitFor()],
        ['information sources', () => press('setup.welcome.get_started')],
        ['library', () => press('common.button.next')],
      ],
    }],
    extension: [{ path: '/extension', own: ['chrome', 'firefox/wLib.xpi'], steps: [['page', () => page.locator('.ext-card').first().waitFor()]] }],
    diagnostics: [{
      path: '/diagnostics', own: ['7-Zip (7z)', '7-Zip (7za)', '7-Zip (7zz)', 'bsdtar', 'unrar', 'GPU'],
      steps: [['page', async () => {
        await id('diagnostics-sources').waitFor();
        await page.waitForTimeout(800);
      }]],
    }],
    news: [{ path: '/whats-new', store: { 'wlib-mock-app-version': '1.0.0', 'wlib-mock-app-release': 'newer' }, steps: [['page', () => id('whats-new-list').waitFor()]] }],
    stats: [{
      path: '/stats', store: { 'wlib-mock-games': statsGames },
      steps: ['all', 'year', 'month'].map(kind => [kind, async () => {
        await page.locator(`[data-stats-kind="${kind}"]`).click();
        await until('The numbers', () => id('stats-content').getAttribute('aria-busy'), 'false');
      }]),
    }],
  };

  let texts = 0;
  const all = [];
  const checkArea = async (area, layouts = [['dark', '100', 1280], ['light', '100', 900], ['light', '150', 1280]]) => {
    for (const { path, store = {}, own = [], inside = 'main', steps } of AREAS[area]) for (const [theme, scale, width] of layouts) {
      const open = async code => {
        testing = !!code;
        for (const key of new Set([...keys, ...Object.keys(store)])) await set(key, null);
        for (const [key, value] of Object.entries({ [SETTINGS]: { onboarding: 'done' }, [LANGUAGES]: language ? null : languages, [TEXTS]: language ? null : testTexts, 'wlib-ui-motion': 'off', 'wlib-theme': theme, 'wlib-interface-scale': scale, ...store })) await set(key, value);
        await page.setViewportSize({ width, height: 900 });
        await start(path, code ? `?lang=${code}` : '');
      };
      const where = `${area} ${path}, ${theme}, ${scale} %, ${width} px`;
      part = where;
      await open(language ?? 'en-XA');
      check(await htmlLang() === (language ?? 'en-XA'), 'The language');
      check(await page.evaluate(theme => document.documentElement.classList.contains('light') === (theme === 'light'), theme), 'The theme');
      check(await page.evaluate(() => Math.round(document.documentElement.currentCSSZoom * 100)) === Number(scale), 'The scale');
      const wrong = [];
      for (const [name, show] of steps) {
        part = `${where}, ${name}`;
        await show();
        await page.waitForTimeout(250);
        const { found, count } = await problems(own, inside);
        check(count > 0, 'No text at all');
        texts += count;
        wrong.push(...found.map(item => ({ ...item, step: name })));
      }
      if (!wrong.length) continue;
      // A layout that is the same in English is no problem of the translation.
      const same = new Set();
      if (wrong.some(({ kind }) => !kind.startsWith('not'))) {
        await open('');
        for (const [name, show] of steps) {
          part = `${where}, ${name}, in English`;
          await show();
          await page.waitForTimeout(250);
          for (const { kind, place } of (await problems(own, inside)).found) same.add(`${name} ${kind} ${place}`);
        }
      }
      part = where;
      const left = wrong.filter(({ step, kind, place }) => kind.startsWith('not') || !same.has(`${step} ${kind} ${place}`)).map(({ step, kind, text }) => `${step}: ${kind}: ${text}`);
      if (left.length) all.push(`${where}: ${left.length} problems`, ...new Set(left));
    }
  };

  /** Each row of Settings is found by its English label and group while the page has another language. */
  const checkSettingsSearch = async () => {
    part = 'the search in Settings';
    for (const key of keys) await set(key, null);
    for (const [key, value] of Object.entries({ [SETTINGS]: { onboarding: 'done' }, [LANGUAGES]: languages, [TEXTS]: testTexts, 'wlib-ui-motion': 'off' })) await set(key, value);
    const rows = () => page.evaluate(() => Object.fromEntries([...document.querySelectorAll('[data-settings-row]')].map(row => [row.dataset.settingsRow, [
      row.querySelector('[data-row-label], .settings-row-label, label, h4, h5')?.textContent.trim() ?? '', row.closest('[data-settings-group]')?.querySelector('[data-group-title]')?.textContent.trim() ?? '',
    ]])));
    await start('/settings');
    await page.waitForTimeout(1500);
    const inEnglish = await rows();
    await start('/settings', '?lang=en-XA');
    await page.waitForTimeout(1500);
    const missing = await page.evaluate(async rows => {
      const field = document.getElementById('settings-search-desktop'), missing = [];
      for (const [row, words] of Object.entries(rows)) for (const typed of words) {
        if (!typed) continue;
        field.value = typed.replace(/:.*/, ''); field.dispatchEvent(new Event('input'));
        await new Promise(done => setTimeout(done, 30));
        const found = document.querySelector(`[data-settings-row="${CSS.escape(row)}"]`);
        if (!found?.checkVisibility()) missing.push(`${row}: ${typed}`);
      }
      return missing;
    }, inEnglish);
    check(Object.keys(inEnglish).length > 90, `Only ${Object.keys(inEnglish).length} rows`);
    check(!missing.length, `The search does not find: ${missing.join('; ')}`);
  };

  try {
    page.setDefaultTimeout(8000);
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.emulateMedia({ reducedMotion: 'reduce' });
    for (const key of keys) await set(key, null);
    await set(SETTINGS, { onboarding: 'done' });
    if (wanted) {
      await page.addInitScript(collect);
      for (const area of wanted) {
        check(Object.hasOwn(AREAS, area), `There is no area "${area}"`);
        await checkArea(area);
        if (area === 'settings' && !language) await checkSettingsSearch();
      }
      check(!all.length, `\n${all.slice(0, 80).join('\n')}`);
      check(!errors.length, `Errors in the page: ${errors.join('\n')}`);
      return `ok, ${texts} texts of ${wanted.join(', ')}${language ? ` in ${language}` : ''}`;
    }

    part = 'the notice about the language';
    const notice = page.getByText(shipped.de['frame.language_notice.wlib_uses_the_language'], { exact: true });
    const useEnglish = page.getByRole('button', { name: shipped.de['frame.language_notice.use_english'], exact: true });
    const settingsNow = name => page.evaluate(([key, name]) => JSON.parse(localStorage.getItem(key))[name], [SETTINGS, name]);
    const taken = { onboarding: 'done', language_notice_seen: false };
    // `start` loads the page twice, and the first one would show the notice.
    const startWith = async (settings, path, search) => {
      await set(SETTINGS, { onboarding: 'done', whats_new_seen_version: '2.1.0' });
      await start(path, search);
      await set(SETTINGS, settings);
      await page.reload();
      await statsLink.waitFor();
    };
    await set('wlib-mock-onboarding', { status: 'done' });
    await startWith(taken, '/');
    await page.waitForTimeout(1500);
    check(await settingsNow('language_notice_seen') === false && await page.getByText(english['frame.language_notice.wlib_uses_the_language']).count() === 0, 'An English page has the notice');
    await startWith(taken, '/', '?lang=de');
    await notice.waitFor();
    check(await settingsNow('language_notice_seen') === true, 'The notice would show again');
    // The notice does not hold the page, and the next page is English and does not show it.
    await mark();
    await useEnglish.click();
    await until('The page loads again', marked, false);
    await until('An English page', htmlLang, 'en');
    check(await settingsNow('language') === 'en' && await address() === '#/', `The address is ${await address()}`);
    await start('/', '?lang=de');
    await page.waitForTimeout(1500);
    check(await notice.count() === 0, 'The notice shows a second time');

    part = 'the notice while the page must stay';
    await startWith(taken, '/settings', '?lang=de');
    await notice.waitFor();
    const own = page.getByPlaceholder(shipped.de['settings.library.play_statuses.replay_later']).first();
    await own.fill('Noch nicht');
    await mark();
    await set(SAVE_FAIL, 'language');
    await useEnglish.click();
    await page.getByRole('alert').filter({ hasText: 'database is locked' }).waitFor();
    check(await htmlLang() === 'de' && await marked() && await select.inputValue() === '', 'The language changed although it was not saved');
    await set(SAVE_FAIL, null);
    await startWith(taken, '/settings', '?lang=de');
    await notice.waitFor();
    await own.fill('Noch nicht');
    await mark();
    await useEnglish.click();
    await page.getByText(shipped.de['frame.language_notice.next_start'], { exact: true }).waitFor();
    check(await marked() && await own.inputValue() === 'Noch nicht', 'The typed text is gone');
    await until('The row shows the choice, and the notice is gone', async () => [await select.inputValue(), await id('language-note').count(), await notice.count()], ['en', 1, 0]);

    part = 'the notice and a choice in Settings';
    await startWith(taken, '/settings', '?lang=de');
    await notice.waitFor();
    await select.selectOption('tr');
    await until('The page loads again', htmlLang, 'tr');
    await page.waitForTimeout(800);
    check(await page.getByText(shipped.tr['frame.language_notice.wlib_uses_the_language']).count() === 0, 'The notice came back after a choice');

    part = 'the notice beside the others';
    const updated = (code, version = '2.1.0') => page.getByText(shipped[code]['frame.notice.wlib_updated_to_v'].replace('{{version}}', version), { exact: true });
    const newLook = code => page.getByText(shipped[code]['frame.style_notice.wlib_has_a_new_look'], { exact: true });
    await set('wlib-mock-app-version', '2.1.0');
    await startWith({ ...taken, whats_new_seen_version: '2.0.0' }, '/settings', '?lang=de');
    await notice.waitFor();
    check(await updated('de').count() === 1 && await newLook('de').count() === 1, 'The other notices are missing');
    await mark();
    await select.selectOption('tr');
    await until('The open notices do not hold the page', marked, false);
    await until('The others come back in the new language', async () => [await updated('tr').count(), await newLook('tr').count()], [1, 1]);
    check(await page.getByText(shipped.tr['frame.language_notice.wlib_uses_the_language']).count() === 0, 'The answered notice came back');
    await page.getByRole('button', { name: shipped.tr['frame.style_notice.switch_to_classic'], exact: true }).click();
    await page.getByRole('button', { name: shipped.tr['common.button.undo'], exact: true }).waitFor();
    await mark();
    await select.selectOption('de');
    await id('language-note').waitFor();
    check(await marked(), 'An Undo offer is lost');
    await page.getByRole('button', { name: shipped.tr['common.button.undo'], exact: true }).click();

    part = 'the notice waits for the first setup';
    await set('wlib-mock-app-version', null);
    await set('wlib-mock-onboarding', {});
    await startWith({ language_notice_seen: false }, '/', '?lang=de');
    const skip = page.getByRole('button', { name: shipped.de['setup.welcome.skip_setup'], exact: true });
    await skip.waitFor();
    await page.waitForTimeout(1000);
    check(await notice.count() === 0 && await settingsNow('language_notice_seen') === false, 'The notice lies on the setup');
    await skip.click();
    await notice.waitFor();
    await set('wlib-mock-onboarding', { status: 'done' });
    await set(SETTINGS, { onboarding: 'done' });

    part = 'the rows';
    const search = page.locator('#settings-search-desktop');
    await start('/settings');
    await select.waitFor();
    check((await select.locator('option').allTextContents()).join('|') === 'Same as computer|English|Deutsch|Türkçe|简体中文', 'The languages of wLib');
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

    await page.addInitScript(collect);
    await checkArea('stats');
    check(!all.length, `\n${all.slice(0, 40).join('\n')}`);
    check(texts > 250, `Only ${texts} texts were checked`);
    await page.setViewportSize({ width: 1280, height: 900 });
    for (const key of ['wlib-theme', 'wlib-interface-scale', 'wlib-mock-games']) await set(key, null);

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
