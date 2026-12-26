// SPDX-License-Identifier: GPL-3.0-or-later
// Icons on game links and covers, and tag colors, on saved page parts of the two sites.
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const assert = require('node:assert/strict');
const { createPage } = require('./mini_dom.cjs');

const extension = file => readFileSync(join(__dirname, '../extension', file), 'utf8');
const fixture = name => readFileSync(join(__dirname, 'fixtures/site_pages', name), 'utf8');
const plain = value => JSON.parse(JSON.stringify(value));
const flush = async () => { for (let i = 0; i < 12; i++) await new Promise(resolve => setImmediate(resolve)); };

const THREAD = 'https://f95zone.to/threads/linked-game.259953/page-3';
const LATEST = 'https://f95zone.to/sam/latest_alpha/';
const LC_LATEST = 'https://lewdcorner.com/latest-updates/';
const game = (status, label = status, wishlisted = false) => ({ library: { game_id: 1, wishlisted, status, label } });
const hidden = (...labels) => ({ hidden: labels.map(label => ({ kind: 'tag', label })) });

/** One open page with the real scripts, a fake clock and a wLib that answers from `wlib`. */
async function open(html, url, wlib = {}, { pageSettings } = {}) {
    const page = createPage(html, url);
    const state = { marks: {}, tags: { colors: {}, hidden: [], hidden_f95_ids: {} }, library: [], mode: 'new', ...wlib };
    const messages = [];
    const held = [];
    let now = 1_000_000;
    let timers = [];
    const listeners = new Set();
    const runtime = {
        id: 'test',
        sendMessage(message, reply) {
            if (state.mode === 'reloaded') { runtime.id = undefined; throw new Error('Extension context invalidated.'); }
            messages.push(plain(message));
            const answer = plain(respond(message));
            if (state.hold) held.push(() => reply(answer));
            else queueMicrotask(() => reply(answer));
        },
    };
    function respond(message) {
        const failed = { success: false, error: 'no' };
        if (state.mode === 'closed') return failed;
        if (message.action === 'getPageMarks') {
            if (state.mode === 'old') return { success: false, outdated: true };
            const asked = Object.entries(message.threads).flatMap(([site, ids]) => ids.map(id => `${site}:${id}`));
            return { success: true, tags: state.tags, marks: Object.fromEntries(asked.filter(key => state.marks[key]).map(key => [key, state.marks[key]])) };
        }
        if (message.action === 'checkGameInWLib') return { success: true, data: { exists: state.library.includes(message.url), ...state.check } };
        return { success: true, matches: Object.fromEntries(message.threadIds.map(id => `https://lewdcorner.com/threads/${id}/`).filter(item => state.library.includes(item)).map(item => [item, 1])) };
    }
    const storage = { pageSettings };
    const chrome = {
        runtime,
        storage: {
            local: { get: (key, reply) => reply({ [key]: storage[key] }) },
            onChanged: { addListener: listener => listeners.add(listener), removeListener: listener => listeners.delete(listener) },
        },
    };
    const context = vm.createContext({
        ...page, chrome, URL, console,
        Date: { now: () => now },
        setTimeout: (callback, delay) => { const timer = { callback, at: now + delay }; timers.push(timer); return timer; },
        clearTimeout: timer => { timers = timers.filter(item => item !== timer); },
    });
    for (const file of ['page-settings.js', 'page-marks.js']) vm.runInContext(extension(file), context);
    const { document, window } = page;
    const app = {
        ...page, state, messages, context, held, runtime,
        timers: () => timers.length,
        async pass(ms) {
            const end = now + ms;
            for (;;) {
                await flush();
                const next = timers.filter(timer => timer.at <= end).sort((a, b) => a.at - b.at)[0];
                if (!next) break;
                timers = timers.filter(timer => timer !== next);
                now = Math.max(now, next.at);
                next.callback();
            }
            now = end;
            await flush();
        },
        async back() { document.visibilityState = 'visible'; document.dispatch('visibilitychange'); window.dispatch('focus'); await flush(); },
        async set(next) { for (const listener of listeners) listener({ pageSettings: { newValue: next } }, 'local'); await flush(); },
        $: selector => document.querySelector(selector),
        /** The icons right before a link or in a tile: `["completed|wLib: Finished"]`. */
        icons(target) {
            const node = typeof target === 'string' ? document.querySelector(target) : target;
            const box = node.querySelector('.wlib-tile-marks');
            const marks = box ? [...box.children] : [];
            for (let item = node.previousSibling; !box && item?.nodeType === 1 && item.classList.contains('wlib-mark'); item = item.previousSibling) marks.unshift(item);
            return marks.map(mark => `${/wlib-mark--([\w-]+)/.exec(mark.className)[1]}|${mark.getAttribute('aria-label')}`);
        },
        all: () => document.querySelectorAll('.wlib-mark').length,
        badges: () => document.querySelectorAll('.wlib-library-badge').length,
        tag: name => document.querySelectorAll('.tagItem, .resource-tile_tags span, .lu6-tag').find(node => node.textContent.trim() === name),
        color: name => app.tag(name).getAttribute('data-wlib-tag'),
    };
    await flush();
    return app;
}
const threads = message => plain(message.threads);

test('the saved page parts hold no names, tokens or images', () => {
    for (const name of ['f95_thread.html', 'f95_forum.html', 'f95_tag_page.html', 'f95_tiles.html', 'lc_tiles.html', 'lc_original_tiles.html']) {
        const html = fixture(name);
        assert.doesNotMatch(html, /\bsrc=|url\(|data-csrf|_xfToken|xf_|@|username--/i, name);
        for (const [, slug] of html.matchAll(/\/threads\/([^/"]*?)\.?\d+\//g)) assert.match(slug, /^(?:linked-game)?$/, name);
        for (const [, member] of html.matchAll(/\/members\/([^/"]*)/g)) assert.equal(member, 'user.1', name);
    }
});

test('links in posts, quotes, signatures and lists get one icon before the link', async () => {
    const wanted = ['f95:277788', 'f95:280320', 'lc:5583', 'f95:21', 'f95:52300'];
    const app = await open(fixture('f95_thread.html'), THREAD, { marks: Object.fromEntries(wanted.map(key => [key, game('Playing')])) });
    for (const id of ['quoted', 'posted', 'other-site', 'signed', 'similar']) assert.deepEqual(app.icons(`#${id}`), ['playing|wLib: Playing'], id);
    assert.equal(app.all(), 5);
    assert.deepEqual(app.messages.map(threads), [{ f95: ['21', '277788', '280320', '52300'], lc: ['5583'] }]);
});

test('links that recommend nothing are neither marked nor asked about', async () => {
    const app = await open(fixture('f95_thread.html'), THREAD, {
        marks: Object.fromEntries(['259953', '296215', '93340', '266608', '280320'].map(id => [`f95:${id}`, game('Playing')])),
    });
    // The open thread (page numbers, tabs, dates, reply buttons, its own link),
    // image banners, a link without text and the reply editor.
    assert.deepEqual(app.document.querySelectorAll('.wlib-mark').map(mark => mark.nextSibling.id), ['posted']);
    const asked = threads(app.messages[0]).f95;
    for (const id of ['259953', '296215', '93340', '266608']) assert.ok(!asked.includes(id), id);
});

test('a list row has its icons once, at the title', async () => {
    for (const [name, url, id, key] of [
        ['f95_forum.html', 'https://f95zone.to/forums/games.2/', 'row', 'f95:330025'],
        ['f95_tag_page.html', 'https://f95zone.to/tags/sandbox/', 'result', 'f95:330212'],
        ['f95_forum.html', 'https://lewdcorner.com/forums/games.6/', 'row', 'lc:330025'],
    ]) {
        const app = await open(fixture(name), url, { marks: { [key]: game('On Hold', 'On hold') } });
        assert.deepEqual(app.icons(`#${id}`), ['on-hold|wLib: On hold'], url);
        assert.equal(app.all(), 1, url);
    }
});

test('the icon and its words follow the game', async () => {
    const cases = [
        [game('Plan to Play', 'Plan to play', true), ['wishlisted|wLib: Wishlisted']],
        [game('Not Started', 'Not started'), ['library|wLib: In your library']],
        [game('Plan to Play', 'Plan to play'), ['plan-to-play|wLib: Plan to play']],
        [game('Playing'), ['playing|wLib: Playing']],
        [game('Waiting For Update', 'Waiting for update'), ['waiting|wLib: Waiting for update']],
        [game('On Hold', 'On hold'), ['on-hold|wLib: On hold']],
        [game('Completed', 'Finished'), ['completed|wLib: Finished']],
        [game('Archived'), ['archived|wLib: Archived']],
        [game('Replay later'), ['custom|wLib: Replay later']],
        [game('constructor'), ['custom|wLib: constructor']],
        [hidden('netorare'), ['hidden|Hidden in wLib: tag netorare']],
        [{ hidden: [{ kind: 'game', label: 'X' }] }, ['hidden|Hidden in wLib: you hid this game']],
        [{ hidden: [{ kind: 'developer', label: 'Studio X' }, { kind: 'tag', label: 'netorare' }] }, ['hidden|Hidden in wLib: developer Studio X; tag netorare']],
        [{ hidden: [{ kind: 'game', label: 'X' }, { kind: 'tag', label: 'a' }, { kind: 'tag', label: 'b' }] }, ['hidden|Hidden in wLib: you hid this game; tags a, b']],
        [{ ...game('Completed', 'Finished'), ...hidden('a') }, ['completed|wLib: Finished', 'hidden|Hidden in wLib: tag a']],
    ];
    const app = await open('<body><div class="bbWrapper"><a href="/threads/a.7/" id="a">Game</a></div></body>', THREAD);
    for (const [answer, expected] of cases) {
        app.state.marks = { 'f95:7': answer };
        app.context.WLibPageMarks.refresh();
        await flush();
        assert.deepEqual(app.icons('#a'), expected);
    }
    const shapes = new Set();
    for (const [answer] of cases) {
        app.state.marks = { 'f95:7': answer };
        app.context.WLibPageMarks.refresh();
        await flush();
        shapes.add(app.$('.wlib-mark svg').outerHTML);
    }
    assert.equal(shapes.size, 10, 'each state has its own shape');
});

test('an icon adds no text, image, link or Tab stop, and leaves the link alone', async () => {
    const { document } = createPage(fixture('f95_thread.html'), THREAD);
    const before = [document.body.textContent, document.querySelector('#posted').outerHTML];
    const app = await open(fixture('f95_thread.html'), THREAD, { marks: { 'f95:280320': { ...game('Playing'), ...hidden('netorare') } } });
    assert.equal(app.all(), 2);
    assert.deepEqual([app.document.body.textContent, app.$('#posted').outerHTML], before);
    for (const mark of app.document.querySelectorAll('.wlib-mark')) {
        assert.equal(mark.getAttribute('role'), 'img');
        // XenForo removes these before it sends a quoted selection to the site.
        assert.ok(mark.classList.contains('js-noSelectToQuote'));
        assert.equal(mark.getAttribute('title'), mark.getAttribute('aria-label'));
        assert.deepEqual([...mark.children].map(child => child.localName), ['svg']);
        assert.ok(!mark.hasAttribute('tabindex'));
        assert.equal(mark.querySelector('svg').getAttribute('focusable'), 'false');
        assert.equal(mark.querySelector('img, a, button'), null);
    }
});

test('only thread URLs of the two sites count', async () => {
    const links = [
        ['https://f95zone.to/threads/some-game-v1-0.7/post-9', 'f95:7'], ['/threads/8/', 'f95:8'], ['https://www.f95zone.to/threads/x.9', 'f95:9'],
        ['https://lewdcorner.com/threads/x.10/unread', 'lc:10'], ['https://example.com/threads/x.11/', ''], ['/threads/x.12abc/', ''],
        ['/forums/x.13/', ''], ['javascript:void(0)', ''], ['https://f95zone.to.example.com/threads/x.14/', ''], ['/threads/x.0/', ''], ['http://', ''],
    ];
    const html = `<body><div class="bbWrapper">${links.map(([href]) => `<a href="${href}">Game</a>`).join(' ')}</div></body>`;
    const app = await open(html, THREAD);
    assert.deepEqual(threads(app.messages[0]), { f95: ['7', '8', '9'], lc: ['10'] });
});

test('a page without thread links and tags asks nothing; a page with tags only asks for them', async () => {
    const empty = await open('<body><p>text</p><div class="bbWrapper"><a href="/forums/x.1/">Forum</a></div></body>', THREAD);
    await empty.pass(120000);
    await empty.back();
    assert.equal(empty.messages.length, 0);
    const tags = await open('<body><a class="tagItem">sandbox</a></body>', THREAD, { tags: { colors: { sandbox: 'green' }, hidden: [], hidden_f95_ids: {} } });
    assert.deepEqual(tags.messages.map(threads), [{ f95: [], lc: [] }]);
    assert.equal(tags.color('sandbox'), 'green');
    await tags.pass(120000);
    assert.equal(tags.messages.length, 1);
});

test('links that load later get their icon, and known ones are not asked again', async () => {
    const app = await open(fixture('f95_thread.html'), THREAD, { marks: { 'f95:280320': game('Playing'), 'f95:7': game('Archived') } });
    const [post] = app.parse('<div class="bbWrapper"><a href="/threads/new.7/" id="late">New</a> <a href="/threads/linked-game.280320/" id="again">Known</a></div>');
    app.document.body.append(post);
    await app.pass(59);
    assert.equal(app.messages.length, 1);
    await app.pass(10);
    assert.deepEqual(app.icons('#late'), ['archived|wLib: Archived']);
    assert.deepEqual(app.icons('#again'), ['playing|wLib: Playing']);
    assert.deepEqual(app.messages.slice(1).map(threads), [{ f95: ['7'], lc: [] }]);
    // Its own icons cause no further work.
    await app.pass(120000);
    assert.equal(app.messages.length, 2);
    assert.equal(app.timers(), 0);
});

test('a moved or removed link takes its icon along', async () => {
    const app = await open(fixture('f95_thread.html'), THREAD, { marks: { 'f95:280320': game('Playing'), 'f95:21': game('Playing') } });
    app.$('#signed').remove();
    app.$('#quoted').before(app.$('#posted'));
    await app.pass(100);
    assert.deepEqual(app.icons('#posted'), ['playing|wLib: Playing']);
    assert.equal(app.all(), 1);
});

// ---- Asking, retrying and staying current ----

const manyLinks = count => `<body><div class="bbWrapper">${Array.from({ length: count }, (_, index) => `<a href="/threads/g.${index + 1}/">G</a>`).join('')}</div></body>`;

test('links go out in batches of 250, each thread once', async () => {
    const app = await open(manyLinks(251) + '', THREAD, { marks: { 'f95:1': game('Playing'), 'f95:251': game('Playing') } });
    assert.deepEqual(app.messages.map(message => message.threads.f95.length), [250, 1]);
    assert.equal(app.all(), 2);
    const repeated = await open(`<body><div class="bbWrapper">${'<a href="/threads/g.7/">G</a>'.repeat(40)}</div></body>`, THREAD, { marks: { 'f95:7': game('Playing') } });
    assert.deepEqual(repeated.messages.map(threads), [{ f95: ['7'], lc: [] }]);
    assert.equal(repeated.all(), 40);
});

test('a closed wLib is asked again with growing waits, and icons come without a reload', async () => {
    const app = await open(fixture('f95_thread.html'), THREAD, { mode: 'closed', marks: { 'f95:280320': game('Playing') } });
    const counts = [];
    for (const wait of [4999, 1, 9999, 1, 20000, 40000, 60000, 60000]) { await app.pass(wait); counts.push(app.messages.length); }
    assert.deepEqual(counts, [1, 2, 2, 3, 4, 5, 6, 7]);
    assert.equal(app.all(), 0);
    app.state.mode = 'new';
    await app.pass(60000);
    assert.deepEqual(app.icons('#posted'), ['playing|wLib: Playing']);
    const asked = app.messages.length;
    await app.pass(600000);
    assert.equal(app.messages.length, asked);
});

test('coming back asks a closed wLib at once', async () => {
    const app = await open(fixture('f95_thread.html'), THREAD, { mode: 'closed', marks: { 'f95:280320': game('Playing') } });
    // Asked at 0, 5 and 15 seconds; the next try would be at 35.
    await app.pass(17000);
    const asked = app.messages.length;
    app.state.mode = 'new';
    await app.back();
    assert.equal(app.messages.length, asked, 'just asked');
    await app.pass(4000);
    await app.back();
    assert.equal(app.messages.length, asked + 1);
    assert.equal(app.all(), 1);
});

test('a return after 5 seconds shows the new state, with one request', async () => {
    const app = await open(fixture('f95_thread.html'), THREAD, { marks: { 'f95:280320': game('Playing') } });
    await app.pass(4000);
    await app.back();
    assert.equal(app.messages.length, 1, 'the answer is still fresh');
    app.state.marks = { 'f95:280320': game('Completed', 'Finished') };
    await app.pass(2000);
    app.document.visibilityState = 'hidden';
    app.document.dispatch('visibilitychange');
    await flush();
    assert.equal(app.messages.length, 1);
    await app.back();
    assert.equal(app.messages.length, 2, 'focus and visibility together are one return');
    assert.deepEqual(app.icons('#posted'), ['completed|wLib: Finished']);
});

test('a removed hidden tag takes its red icons and red tags away', async () => {
    const app = await open(fixture('f95_thread.html'), THREAD, {
        marks: { 'f95:280320': hidden('netorare'), 'f95:21': { ...game('Playing'), ...hidden('netorare') } },
        tags: { colors: {}, hidden: ['netorare'], hidden_f95_ids: { 258: 'netorare' } },
    });
    assert.equal(app.color('netorare'), 'hidden');
    app.state.marks = { 'f95:21': game('Playing') };
    app.state.tags = { colors: {}, hidden: [], hidden_f95_ids: {} };
    await app.pass(6000);
    await app.back();
    assert.deepEqual(app.icons('#posted'), []);
    assert.deepEqual(app.icons('#signed'), ['playing|wLib: Playing']);
    assert.equal(app.color('netorare'), null);
});

test('old icons stay until the new answer, and the same icon is not drawn again', async () => {
    const app = await open(fixture('f95_thread.html'), THREAD, { marks: { 'f95:280320': game('Playing'), 'f95:21': game('Playing') } });
    const kept = app.$('#signed').previousSibling;
    app.state.hold = true;
    app.state.marks = { 'f95:21': game('Playing') };
    app.context.WLibPageMarks.refresh();
    await app.pass(100);
    assert.equal(app.all(), 2);
    app.held.splice(0).forEach(answer => answer());
    await flush();
    assert.equal(app.all(), 1);
    assert.equal(app.$('#signed').previousSibling, kept);
    // wLib closes during a refresh: what the page shows stays.
    app.state.hold = false;
    app.state.mode = 'closed';
    app.context.WLibPageMarks.refresh();
    await app.pass(60000);
    assert.equal(app.all(), 1);
});

test('a refresh while wLib still answers asks once more', async () => {
    const app = await open(fixture('f95_thread.html'), THREAD, { hold: true });
    app.context.WLibPageMarks.refresh();
    app.context.WLibPageMarks.refresh();
    assert.equal(app.messages.length, 1);
    app.state.hold = false;
    app.state.marks = { 'f95:280320': game('Playing') };
    app.held.splice(0).forEach(answer => answer());
    await flush();
    assert.equal(app.messages.length, 2);
    assert.equal(app.all(), 1);
});

test('after an extension reload the page is left alone', async () => {
    const app = await open(fixture('f95_thread.html'), THREAD, { marks: { 'f95:280320': game('Playing') } });
    app.state.mode = 'reloaded';
    await app.pass(6000);
    await app.back();
    const [late] = app.parse('<div class="bbWrapper"><a href="/threads/new.7/">New</a></div>');
    app.document.body.append(late);
    await app.pass(120000);
    assert.equal(app.messages.length, 1);
    assert.equal(app.timers(), 0);
    assert.equal(app.all(), 1);
});

// ---- Switches ----

const allOn = {};
test('each switch turns off its kind or its place, at once and without a request', async () => {
    const app = await open(fixture('f95_thread.html'), THREAD, {
        marks: {
            'f95:277788': game('Not Started', 'Not started'), 'f95:280320': { ...game('Playing'), ...hidden('a') },
            'f95:21': game('Playing', 'Playing', true), 'f95:52300': game('Completed', 'Finished'), 'lc:5583': hidden('a'),
        },
    });
    const shown = () => Object.fromEntries(['quoted', 'posted', 'other-site', 'signed', 'similar'].map(id => [id, app.icons(`#${id}`).map(icon => icon.split('|')[0]).join('+')]));
    const everything = { quoted: 'library', posted: 'playing+hidden', 'other-site': 'hidden', signed: 'wishlisted', similar: 'completed' };
    assert.deepEqual(shown(), everything);
    for (const [name, changed] of [
        ['iconLibrary', { quoted: '' }], ['iconStatus', { posted: 'hidden', similar: '' }], ['iconWishlisted', { signed: '' }],
        ['iconHidden', { posted: 'playing', 'other-site': '' }], ['inPosts', { quoted: '', posted: '', 'other-site': '' }],
        ['inSignatures', { signed: '' }], ['inLists', { similar: '' }], ['inCovers', {}], ['widget', {}],
        ['icons', { quoted: '', posted: '', 'other-site': '', signed: '', similar: '' }],
    ]) {
        await app.set({ [name]: false });
        assert.deepEqual(shown(), { ...everything, ...changed }, name);
        await app.set(allOn);
        assert.deepEqual(shown(), everything, name);
    }
    await app.set({ iconWishlisted: false, iconStatus: false, iconLibrary: false });
    assert.deepEqual(shown(), { quoted: '', posted: 'hidden', 'other-site': 'hidden', signed: '', similar: '' });
    assert.equal(app.messages.length, 1);
});

test('nothing shows that was off before the page opened', async () => {
    const app = await open(fixture('f95_thread.html'), THREAD, {
        marks: { 'f95:280320': game('Playing') }, tags: { colors: { sandbox: 'green' }, hidden: [], hidden_f95_ids: {} },
    }, { pageSettings: { icons: false, tagColors: false } });
    assert.equal(app.all(), 0);
    assert.equal(app.color('sandbox'), null);
    await app.set({ icons: true });
    assert.equal(app.all(), 1);
    assert.equal(app.color('sandbox'), 'green');
    assert.equal(app.messages.length, 1);
});

// ---- Covers ----

const tileOf = (app, id) => app.document.querySelectorAll('[data-thread-id], [data-id], [data-card-id]').find(tile => [tile.dataset.threadId, tile.dataset.id, tile.dataset.cardId].includes(id));

test('F95 covers show the state and a hidden tag before any hover', async () => {
    const app = await open(fixture('f95_tiles.html'), LATEST, {
        marks: { 'f95:248520': game('Completed', 'Finished') },
        tags: { colors: { sandbox: 'green' }, hidden: ['netorare', 'ai cg'], hidden_f95_ids: { 258: 'netorare', 999: 'ai cg' } },
    });
    assert.deepEqual(threads(app.messages[0]), { f95: ['248520', '300100'], lc: [] });
    assert.deepEqual(app.icons(tileOf(app, '248520')), ['completed|wLib: Finished']);
    // The catalog does not have this game yet; its own tag numbers do the job.
    assert.deepEqual(app.icons(tileOf(app, '300100')), ['hidden|Hidden in wLib: tag netorare']);
    assert.equal(app.document.querySelectorAll('.resource-tile_thumb > .wlib-tile-marks').length, 2);
    assert.equal(app.color('sandbox'), 'green');
    // The hover names the tags later.
    const [tags] = app.parse('<div class="resource-tile_hover-wrap"><div class="resource-tile_tags"><span>netorare</span></div></div>');
    tileOf(app, '300100').querySelector('.resource-tile_body').append(tags);
    await app.pass(100);
    assert.equal(app.color('netorare'), 'hidden');
    assert.equal(app.messages.length, 1);
    assert.equal(app.all(), 2);
});

test('without a catalog an F95 cover has no red icon, but the hover tag is hidden', async () => {
    const app = await open(fixture('f95_tiles.html'), LATEST, { tags: { colors: {}, hidden: ['sandbox'], hidden_f95_ids: {} } });
    assert.equal(app.all(), 0);
    assert.equal(app.color('sandbox'), 'hidden');
});

test('LC covers show the state and a tag behind "+3"', async () => {
    const app = await open(fixture('lc_tiles.html'), LC_LATEST, {
        marks: { 'lc:25455': game('Playing') }, tags: { colors: { 'big-tits': 'blue' }, hidden: ['Netorare'], hidden_f95_ids: {} },
    });
    assert.deepEqual(threads(app.messages[0]), { f95: [], lc: ['25455', '25456'] });
    assert.deepEqual(app.icons(tileOf(app, '25455')), ['playing|wLib: Playing']);
    assert.deepEqual(app.icons(tileOf(app, '25456')), ['hidden|Hidden in wLib: tag Netorare']);
    assert.equal(app.document.querySelectorAll('.lu6-tile__thumb > .wlib-tile-marks').length, 2);
    assert.equal(app.color('netorare'), 'hidden');
    assert.equal(app.color('big tits'), 'blue');
    assert.equal(app.color('+3'), null);
});

test('a tag that wLib already named is in the tooltip once', async () => {
    const app = await open(fixture('lc_tiles.html'), LC_LATEST, {
        marks: { 'lc:25456': hidden('netorare') }, tags: { colors: {}, hidden: ['netorare', 'big tits'], hidden_f95_ids: {} },
    });
    assert.deepEqual(app.icons(tileOf(app, '25456')), ['hidden|Hidden in wLib: tags netorare, big tits']);
});

test("LC's original layout gets the icons on the image", async () => {
    const app = await open(fixture('lc_original_tiles.html'), LC_LATEST, { marks: { 'lc:25455': game('Playing') } });
    assert.deepEqual(app.icons(tileOf(app, '25455')), ['playing|wLib: Playing']);
    assert.equal(app.document.querySelectorAll('.lcCardMedia > .wlib-tile-marks').length, 1);
    assert.equal(app.all(), 1);
});

test('a reused tile drops the icon of its old game at once, and new pages are asked', async () => {
    const app = await open(fixture('lc_tiles.html'), LC_LATEST, { marks: { 'lc:25455': game('Playing'), 'lc:777': game('Archived') } });
    const tile = tileOf(app, '25455');
    app.state.hold = true;
    tile.dataset.id = '777';
    await app.pass(100);
    assert.deepEqual(app.icons(tile), []);
    app.held.splice(0).forEach(answer => answer());
    app.state.hold = false;
    await flush();
    assert.deepEqual(app.icons(tile), ['archived|wLib: Archived']);
    assert.deepEqual(threads(app.messages[1]), { f95: [], lc: ['777'] });
    // F95 changes its page with the hash and puts new tiles in place.
    const f95 = await open(fixture('f95_tiles.html'), LATEST, { marks: { 'f95:248520': game('Playing'), 'f95:5': game('Archived') } });
    const items = f95.document.getElementById('latest-page_items-wrap_inner');
    f95.location.hash = '#/cat=games/page=2';
    items.replaceChildren(...f95.parse('<div class="resource-tile" data-thread-id="5" data-tags=""><a href="https://f95zone.to/threads/5/" class="resource-tile_link"><div class="resource-tile_thumb"></div></a></div>'));
    await f95.pass(100);
    assert.deepEqual(f95.icons(tileOf(f95, '5')), ['archived|wLib: Archived']);
    assert.equal(f95.all(), 1);
});

test('repeated scans keep one icon', async () => {
    const app = await open(fixture('f95_tiles.html'), LATEST, { marks: { 'f95:248520': { ...game('Playing'), ...hidden('a') } } });
    for (let i = 0; i < 5; i++) {
        app.document.body.append(...app.parse('<p>x</p>'));
        await app.pass(100);
    }
    assert.equal(app.all(), 2);
    assert.equal(app.document.querySelectorAll('.wlib-tile-marks').length, 1);
    assert.equal(app.messages.length, 1);
});

// ---- wLib 2.0.0 and older ----

test('an older wLib keeps the "In wLib" badge on covers and shows nothing else', async () => {
    const f95 = await open(fixture('f95_tiles.html'), LATEST, { mode: 'old', library: ['https://f95zone.to/threads/248520/'] });
    assert.equal(f95.badges(), 1);
    assert.equal(tileOf(f95, '248520').querySelector('.wlib-library-badge').textContent, 'In wLib');
    for (const [name, attribute] of [['lc_tiles.html', 'data-id'], ['lc_original_tiles.html', 'data-card-id']]) {
        const lc = await open(fixture(name), LC_LATEST, { mode: 'old', library: ['https://lewdcorner.com/threads/25455/'] });
        assert.equal(lc.badges(), 1, name);
        assert.ok(lc.$(`[${attribute}="25455"] .wlib-library-badge`), name);
        assert.equal(lc.all(), 0);
        assert.deepEqual(lc.messages.map(message => message.action), ['getPageMarks', 'checkLewdCornerThreads']);
        // The place switch counts for the badge too, without a request.
        await lc.set({ inCovers: false });
        assert.equal(lc.badges(), 0);
        await lc.set({ icons: false });
        assert.equal(lc.badges(), 0);
        await lc.set(allOn);
        assert.equal(lc.badges(), 1);
        assert.equal(lc.messages.length, 2);
    }
    // New covers and a return ask no second 404.
    f95.document.body.append(...f95.parse('<div class="resource-tile" data-thread-id="6"><div class="resource-tile_thumb"></div></div>'));
    await f95.pass(100);
    await f95.pass(6000);
    await f95.back();
    assert.deepEqual(f95.messages.map(message => message.action), ['getPageMarks', 'checkGameInWLib', 'checkGameInWLib', 'checkGameInWLib']);
});

test('an older wLib gives a thread page no icon, no tag color and one request', async () => {
    const app = await open(fixture('f95_thread.html'), THREAD, { mode: 'old', library: ['https://f95zone.to/threads/280320/'] });
    await app.pass(120000);
    await app.back();
    assert.equal(app.all() + app.badges(), 0);
    assert.equal(app.messages.length, 1);
});

test('failed and not allowed badge checks are asked again, answered ones are not', async () => {
    const app = await open(fixture('f95_tiles.html'), LATEST, { mode: 'old', library: ['https://f95zone.to/threads/248520/'], check: { exists: false, pairingNote: 'Allow this' } });
    assert.equal(app.badges(), 0);
    assert.equal(app.messages.length, 3);
    app.state.check = {};
    await app.pass(5000);
    assert.equal(app.badges(), 1);
    assert.equal(app.messages.length, 5);
    app.state.mode = 'closed';
    app.document.body.append(...app.parse('<div class="resource-tile" data-thread-id="6"><div class="resource-tile_thumb"></div></div>'));
    await app.pass(100);
    assert.equal(app.messages.length, 6);
    assert.equal(app.badges(), 1);
});

// ---- Tags ----

test('tags show the colors of wLib in every spelling, and hidden wins over a color', async () => {
    const tags = { colors: { 'big-tits': 'blue', netorare: 'teal', sandbox: 'green', 'sand box': 'pink', bad: 'hidden' }, hidden: ['NETORARE'], hidden_f95_ids: {} };
    for (const [name, url] of [['f95_thread.html', THREAD], ['f95_tag_page.html', 'https://f95zone.to/tags/sandbox/']]) {
        const app = await open(fixture(name), url, { tags });
        assert.equal(app.color('big tits'), 'blue', name);
        // The tag's own spelling wins over another stored one.
        assert.equal(app.color('sandbox'), 'green', name);
        assert.equal(app.tag(name === 'f95_thread.html' ? '2d game' : 'harem').getAttribute('data-wlib-tag'), null);
    }
    const app = await open(fixture('f95_thread.html'), THREAD, { tags });
    assert.equal(app.color('netorare'), 'hidden');
    assert.ok(app.tag('netorare').querySelector('.wlib-tag-icon'));
    await app.set({ tagHidden: false });
    assert.equal(app.color('netorare'), 'teal');
    assert.equal(app.tag('netorare').querySelector('.wlib-tag-icon'), null);
    await app.set({ tagColors: false });
    assert.deepEqual([app.color('netorare'), app.color('sandbox')], ['hidden', null]);
    await app.set({ tagColors: false, tagHidden: false });
    assert.equal(app.document.querySelectorAll('[data-wlib-tag]').length, 0);
    assert.equal(app.messages.length, 1);
});

test('without colors and hidden tags the page is untouched', async () => {
    const app = await open(fixture('lc_tiles.html'), LC_LATEST);
    assert.equal(app.messages.length, 1);
    assert.equal(app.document.body.outerHTML, createPage(fixture('lc_tiles.html'), LC_LATEST).document.body.outerHTML);
});

test("a hidden tag's tooltip keeps the site's words and gives them back", async () => {
    const hiddenTags = { colors: {}, hidden: ['netorare', 'sandbox', 'big tits'], hidden_f95_ids: {} };
    const lc = await open(fixture('lc_tiles.html'), LC_LATEST, { tags: hiddenTags });
    const own = 'Filter by netorare (Shift-click to exclude)';
    assert.equal(lc.tag('netorare').title, `${own}\nYou hide this tag in wLib`);
    lc.document.body.append(...lc.parse('<p>x</p>'));
    await lc.pass(100);
    assert.equal(lc.tag('netorare').title, `${own}\nYou hide this tag in wLib`);
    await lc.set({ tagHidden: false });
    assert.equal(lc.tag('netorare').title, own);
    const f95 = await open(fixture('f95_thread.html'), THREAD, { tags: hiddenTags });
    assert.equal(f95.tag('sandbox').title, 'You hide this tag in wLib');
    assert.equal(f95.tag('sandbox').textContent, 'sandbox');
    await f95.set({ tagHidden: false });
    assert.equal(f95.tag('sandbox').hasAttribute('title'), false);
    assert.equal(f95.tag('big tits').title, 'big tits');
});

test('a color changed or cleared in wLib shows after a return', async () => {
    const app = await open(fixture('f95_thread.html'), THREAD, { tags: { colors: { sandbox: 'green' }, hidden: [], hidden_f95_ids: {} } });
    for (const [colors, expected] of [[{ sandbox: 'pink' }, 'pink'], [{}, null]]) {
        app.state.tags = { colors, hidden: [], hidden_f95_ids: {} };
        await app.pass(6000);
        await app.back();
        assert.equal(app.color('sandbox'), expected);
    }
});

test('color keys match core/tag_keys.py', async () => {
    const app = await open('<body></body>', THREAD);
    const { keys } = JSON.parse(readFileSync(join(__dirname, 'tag_color_key_cases.json'), 'utf8'));
    for (const [name, key] of keys) assert.equal(app.context.WLibPageMarks.colorKey(name), key, name);
});

// ---- Styles ----

const css = extension('content.css').replace(/\/\*[\s\S]*?\*\//g, '');

test('content.css touches nothing of the sites', () => {
    const flat = css.replace(/@media[^{]*\{((?:[^{}]*\{[^{}]*\})*)\s*\}/g, '$1');
    const selectors = [...flat.matchAll(/([^{}]+)\{[^{}]*\}/g)].flatMap(([, list]) => list.split(','));
    assert.ok(selectors.length > 60);
    for (const selector of selectors) {
        const last = selector.trim().replace(/^(?:\.lcCardMedia|\.lu6-tile__thumb)\s*>\s*/, '');
        assert.match(last, /^(?:\.wlib-|\[data-wlib-)/, selector);
        assert.doesNotMatch(last, /\.(?!wlib-|is-)[a-z]/i, selector);
    }
});

test("the tag colors are the app's dark swatches, and every fill is readable", () => {
    const app = readFileSync(join(__dirname, '../ui/src/style.css'), 'utf8');
    const luminance = hex => {
        const full = hex.length === 4 ? `#${[...hex.slice(1)].map(digit => digit + digit).join('')}` : hex;
        const [r, g, b] = [1, 3, 5].map(i => parseInt(full.slice(i, i + 2), 16) / 255).map(c => c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
        return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const contrast = (a, b) => { const [low, high] = [luminance(a), luminance(b)].sort((x, y) => x - y); return (high + 0.05) / (low + 0.05); };
    const root = app.slice(app.indexOf(':root {')).split('}')[0];
    const names = [];
    for (const [, name, bg, color, border] of css.matchAll(/\[data-wlib-tag="(\w+)"\] \{ --wlib-tag-bg: (#\w+); --wlib-tag-text: (#\w+); --wlib-tag-border: (#\w+); \}/g)) {
        names.push(name);
        assert.ok(contrast(bg, color) >= 4.5, `${name} text`);
        assert.ok(contrast(bg, border) >= 3, `${name} border`);
        if (name === 'hidden') continue;
        for (const [part, value] of Object.entries({ bg, text: color, border })) assert.ok(root.includes(`--tag-${name}-${part}: ${value};`), `${name} ${part}`);
    }
    assert.deepEqual(names, ['red', 'orange', 'yellow', 'green', 'teal', 'blue', 'purple', 'pink', 'hidden']);
    // The icons on their ground.
    const ground = /\.wlib-mark \{[^}]*background: (#\w+)/.exec(css)[1];
    for (const [, color] of css.matchAll(/\.wlib-mark--[\w-]+ \{ color: (#\w+)/g)) assert.ok(contrast(ground, color) >= 4.5, color);
});
