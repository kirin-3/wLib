// SPDX-License-Identifier: GPL-3.0-or-later
// The switches for what the extension shows on pages, and the widget switch.
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const assert = require('node:assert/strict');
const { createPage } = require('./mini_dom.cjs');

const read = file => readFileSync(join(__dirname, '../extension', file), 'utf8');
const plain = value => JSON.parse(JSON.stringify(value));
const flush = async () => { for (let i = 0; i < 6; i++) await new Promise(resolve => setImmediate(resolve)); };

/** chrome.storage of one browser; `change` is a write from another tab. */
function storage(stored = {}, { readError, writeError } = {}) {
    const listeners = new Set();
    const runtime = { id: 'test', lastError: undefined, getURL: file => file };
    const withError = (error, callback) => { runtime.lastError = error && { message: error }; callback(); runtime.lastError = undefined; };
    const set = values => {
        const changes = Object.fromEntries(Object.entries(values).map(([key, newValue]) => [key, { newValue, oldValue: stored[key] }]));
        Object.assign(stored, plain(values));
        for (const listener of [...listeners]) listener(changes, 'local');
    };
    return {
        stored, listeners, change: set,
        chrome: {
            runtime,
            storage: {
                local: {
                    get: (key, callback) => withError(readError, () => callback(readError ? undefined : { [key]: stored[key] })),
                    set: (values, callback) => { if (!writeError) set(values); withError(writeError, () => callback?.()); },
                },
                onChanged: { addListener: listener => listeners.add(listener), removeListener: listener => listeners.delete(listener) },
            },
        },
    };
}

function load(chrome) {
    const context = vm.createContext({ chrome, console: { warn() {} } });
    vm.runInContext(read('page-settings.js'), context);
    return context.WLibPageSettings;
}

test('every switch is on at first, also for a missing or broken value and a storage error', async () => {
    const names = [
        'widget', 'icons', 'iconWishlisted', 'iconStatus', 'iconLibrary', 'iconHidden',
        'inPosts', 'inSignatures', 'inLists', 'inCovers', 'tagColors', 'tagHidden',
    ];
    const on = Object.fromEntries(names.map(name => [name, true]));
    assert.deepEqual(plain(await load(storage().chrome).load()), on);
    for (const broken of [null, 5, 'no', [], { icons: 'false', widget: 0, inPosts: null }]) {
        assert.deepEqual(plain(await load(storage({ pageSettings: broken }).chrome).load()), on);
    }
    assert.deepEqual(plain(await load(storage({ pageSettings: { icons: false } }, { readError: 'no' }).chrome).load()), on);
    assert.deepEqual(plain(await load(undefined).load()), on);
    assert.deepEqual(plain(await load({ storage: { local: { get() { throw Error('gone'); } } } }).load()), on);
    // A switch that a later version adds is on, the others keep their state.
    assert.deepEqual(plain(await load(storage({ pageSettings: { inSignatures: false, old: false } }).chrome).load()), { ...on, inSignatures: false });
});

test('save writes one key and says when the browser refused', async () => {
    const browser = storage();
    const settings = load(browser.chrome);
    assert.equal(await settings.save({ ...settings.normalize(), tagColors: false }), true);
    assert.deepEqual(Object.keys(browser.stored), ['pageSettings']);
    assert.equal(browser.stored.pageSettings.tagColors, false);
    assert.equal(browser.stored.pageSettings.icons, true);
    assert.equal(await load(storage({}, { writeError: 'full' }).chrome).save({}), false);
    assert.equal(await load(undefined).save({}), false);
});

test('follow gives the stored switches, then each change from another tab', async () => {
    const browser = storage({ pageSettings: { icons: false } });
    const settings = load(browser.chrome);
    const seen = [];
    const stop = settings.follow(state => seen.push(state.icons));
    await flush();
    browser.change({ widgetPlacement: { side: 'left' } });
    browser.change({ pageSettings: { icons: true } });
    assert.deepEqual(seen, [false, true]);
    stop();
    browser.change({ pageSettings: { icons: false } });
    assert.deepEqual(seen, [false, true]);
    assert.equal(browser.listeners.size, 0);
});

test('a change during the first read is not undone by it', async () => {
    const browser = storage({ pageSettings: { icons: true } });
    let answer;
    browser.chrome.storage.local.get = (_key, callback) => { answer = () => callback({ pageSettings: { icons: true } }); };
    const seen = [];
    load(browser.chrome).follow(state => seen.push(state.icons));
    browser.change({ pageSettings: { icons: false } });
    answer();
    await flush();
    assert.deepEqual(seen, [false]);
});

test('loading the file twice in one page keeps the first', () => {
    const context = vm.createContext({ console });
    vm.runInContext(read('page-settings.js'), context);
    const first = context.WLibPageSettings;
    vm.runInContext(read('page-settings.js'), context);
    assert.equal(context.WLibPageSettings, first);
});

// ---- The widget switch ----

const PAGES = {
    f95: {
        url: 'https://f95zone.to/threads/game.123/', files: ['content.js'], root: '#wlib-extension-root',
        html: '<body><h1 class="p-title-value">Game [v1.0] [Dev]</h1><div class="message-threadStarterPost"><div class="bbWrapper">text</div></div></body>',
    },
    lc: {
        url: 'https://lewdcorner.com/threads/game.5583/', files: ['site-widget.js', 'sites/lewdcorner.js'], root: '#wlib-store-widget',
        html: '<body><h1 class="p-title-value">Game</h1><article class="message"><div class="message-userContent">text</div></article></body>',
    },
    dlsite: {
        url: 'https://www.dlsite.com/maniax/work/=/product_id/RJ01234567.html', files: ['site-widget.js', 'sites/dlsite.js'], root: '#wlib-store-widget',
        html: '<body><h1>Game</h1></body>',
    },
};

async function openPage(site, stored, exists = true) {
    const { html, url, files, root } = PAGES[site];
    const page = createPage(html, url);
    const browser = storage(stored);
    const messages = [];
    browser.chrome.runtime.sendMessage = (message, reply) => {
        messages.push(message.action);
        queueMicrotask(() => reply(message.action === 'checkGameInWLib'
            ? { success: true, data: { exists, playStatus: 'Playing' } } : { success: true }));
    };
    const context = vm.createContext({
        ...page, chrome: browser.chrome, URL, setTimeout, clearTimeout, console: { debug() {}, warn() {}, error() {} },
        HTMLAnchorElement: class {}, HTMLElement: class {}, Node: class {},
    });
    context.window.window = context.window;
    context.WLibStoreLinks = { collectF95Links: () => [], parseStoreLink: () => ({ source: 'dlsite', id: 'RJ01234567', url }) };
    for (const file of ['page-settings.js', 'widget-placement.js', 'widget-recheck.js', ...files]) vm.runInContext(read(file), context);
    await flush();
    const widgets = () => page.document.querySelectorAll(root).length;
    return { browser, messages, widgets, page };
}

for (const site of Object.keys(PAGES)) {
    test(`the widget switch works on ${site}, at load and while the page is open`, async () => {
        const off = await openPage(site, { pageSettings: { widget: false } });
        assert.equal(off.widgets(), 0);
        off.browser.change({ pageSettings: { widget: true } });
        await flush();
        assert.equal(off.widgets(), 1, 'on again without a reload');

        const on = await openPage(site, {});
        assert.equal(on.widgets(), 1);
        on.browser.change({ pageSettings: { icons: false } });
        await flush();
        assert.equal(on.widgets(), 1, 'another switch leaves the widget');
        for (const widget of [false, true, false, true]) {
            on.browser.change({ pageSettings: { widget } });
            await flush();
            assert.equal(on.widgets(), widget ? 1 : 0);
        }
        // Quick changes end in the last state, with one widget.
        for (const widget of [false, true, false, true]) on.browser.change({ pageSettings: { widget } });
        await flush();
        assert.equal(on.widgets(), 1);
        for (const widget of [true, false]) on.browser.change({ pageSettings: { widget } });
        await flush();
        assert.equal(on.widgets(), 0);
        // One listener for the switches; the closed widget's placement listener is gone.
        assert.equal(on.browser.listeners.size, 1);
    });
}

test('store links of a library game are saved while the widget is off', async () => {
    const library = await openPage('f95', { pageSettings: { widget: false } });
    assert.deepEqual(library.messages, ['checkGameInWLib', 'saveThreadLinks']);
    const unknown = await openPage('f95', { pageSettings: { widget: false } }, false);
    assert.deepEqual(unknown.messages, ['checkGameInWLib']);
});

// ---- The settings page ----

async function openOptions(stored, errors) {
    const page = createPage(read('options.html').replace(/<!doctype[^>]*>/i, ''), 'https://extension.test/options.html');
    // Native inputs of this page.
    for (const input of page.document.querySelectorAll('input')) input.checked = false;
    const browser = storage(stored, errors);
    browser.chrome.permissions = { contains: (_permission, reply) => reply(false), onAdded: { addListener() {} }, onRemoved: { addListener() {} } };
    const context = vm.createContext({ ...page, chrome: browser.chrome, console: { warn() {} } });
    vm.runInContext(read('page-settings.js'), context);
    vm.runInContext(read('options.js'), context);
    await flush();
    const input = name => page.document.querySelector(`input[data-page-setting="${name}"]`);
    const click = async (name, checked) => { input(name).checked = checked; input(name).dispatch('change'); await flush(); };
    return { page, browser, input, click };
}

test('the settings page has one switch per setting, with a label', async () => {
    const { page } = await openOptions({});
    const names = page.document.querySelectorAll('input[data-page-setting]').map(input => input.dataset.pageSetting);
    assert.deepEqual(names, plain(load(undefined).names));
    for (const input of page.document.querySelectorAll('input')) assert.ok(input.closest('label').textContent.trim());
});

test('the main icon switch disables the choices under it and keeps them', async () => {
    const { page, browser, input, click } = await openOptions({ pageSettings: { inSignatures: false } });
    const choices = page.document.querySelectorAll('.icon-choices');
    assert.equal(choices.length, 2);
    assert.ok(input('icons').checked && !input('inSignatures').checked && input('inPosts').checked);
    await click('icons', false);
    assert.ok(choices.every(fieldset => fieldset.disabled));
    assert.deepEqual([browser.stored.pageSettings.icons, browser.stored.pageSettings.inSignatures, browser.stored.pageSettings.inPosts], [false, false, true]);
    await click('icons', true);
    assert.ok(choices.every(fieldset => !fieldset.disabled));
    assert.ok(!input('inSignatures').checked && input('inPosts').checked);
    // Another tab of the settings page.
    browser.change({ pageSettings: { widget: false } });
    assert.ok(!input('widget').checked && input('inSignatures').checked);
});

test('a choice the browser cannot store goes back and is explained', async () => {
    const { page, input, click } = await openOptions({}, { writeError: 'full' });
    await click('tagColors', false);
    assert.equal(input('tagColors').checked, true);
    assert.match(page.document.getElementById('page-status').textContent, /could not save/);
});
