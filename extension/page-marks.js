// SPDX-License-Identifier: GPL-3.0-or-later
// Icons on links to games, icons on Latest Updates covers, and tag colors, on
// F95Zone and LewdCorner pages. The script reads the open page only and asks
// the local wLib about all links at once (POST /api/page-marks).
(() => {
    if (globalThis.WLibPageMarks) return;

    // ---- Places: every selector of the two sites is here ----

    const THREAD_HOSTS = {
        'f95zone.to': 'f95', 'www.f95zone.to': 'f95',
        'lewdcorner.com': 'lc', 'www.lewdcorner.com': 'lc',
    };
    const EDITORS = '[contenteditable]:not([contenteditable="false"]), .fr-box, textarea, select';
    const LINKS = [
        { place: 'inSignatures', links: '.message-signature a[href]' },
        { place: 'inPosts', links: '.bbWrapper a[href]', notIn: '.message-signature' },
        // One icon per row: labels come first and the title is the last thread link.
        { place: 'inLists', rows: '.structItem-title, .contentRow-title' },
    ];
    // `site` and `id`: the thread of a tile. `host`: where its icons go.
    // `tagNumbers` and `tagNames`: the tile's own tags, also the folded ones.
    const COVERS = [
        {
            tiles: '.resource-tile[data-thread-id]', site: 'f95', id: tile => tile.dataset.threadId,
            host: '.resource-tile_thumb', tagNumbers: tile => (tile.dataset.tags || '').split(','),
        },
        {
            tiles: '.lu6-tile[data-id]', site: 'lc', id: tile => tile.dataset.id,
            host: '.lu6-tile__thumb', tagNames: '.lu6-tag[data-qtag]',
        },
        // LewdCorner's original layout.
        {
            tiles: 'article.lcCard[data-card-id]', site: 'lc', id: tile => tile.dataset.cardId,
            host: '.lcCardMedia',
        },
    ];
    const TAGS = '.tagItem, .resource-tile_tags span, .lu6-tag:not(.lu6-tag--more)';
    // A page can reuse a tile, tag or link for another game.
    const WATCHED_ATTRIBUTES = ['href', 'data-thread-id', 'data-tags', 'data-id', 'data-card-id', 'data-qtag'];

    // ---- Icons: the shapes of the app (Tabler Icons, MIT) and a one-color wLib logo ----

    const ICONS = {
        wishlisted: { filled: true, paths: ['M14 2a5 5 0 0 1 5 5v14a1 1 0 0 1 -1.555 .832l-5.445 -3.63l-5.444 3.63a1 1 0 0 1 -1.55 -.72l-.006 -.112v-14a5 5 0 0 1 5 -5h4z'] },
        'plan-to-play': { paths: ['M11.795 21h-6.795a2 2 0 0 1 -2 -2v-12a2 2 0 0 1 2 -2h12a2 2 0 0 1 2 2v4', 'M14 18a4 4 0 1 0 8 0a4 4 0 1 0 -8 0', 'M15 3v4', 'M7 3v4', 'M3 11h16', 'M18 16.496v1.504l1 1'] },
        playing: { paths: ['M12 5h3.5a5 5 0 0 1 0 10h-5.5l-4.015 4.227a2.3 2.3 0 0 1 -3.923 -2.035l1.634 -8.173a5 5 0 0 1 4.904 -4.019h3.4', 'M14 15l4.07 4.284a2.3 2.3 0 0 0 3.925 -2.023l-1.6 -8.232', 'M8 9v2', 'M7 10h2', 'M14 10h2'] },
        waiting: { paths: ['M20.942 13.018a9 9 0 1 0 -7.909 7.922', 'M12 7v5l2 2', 'M17 17v5', 'M21 17v5'] },
        'on-hold': { paths: ['M6 6a1 1 0 0 1 1 -1h2a1 1 0 0 1 1 1v12a1 1 0 0 1 -1 1h-2a1 1 0 0 1 -1 -1l0 -12', 'M14 6a1 1 0 0 1 1 -1h2a1 1 0 0 1 1 1v12a1 1 0 0 1 -1 1h-2a1 1 0 0 1 -1 -1l0 -12'] },
        completed: { paths: ['M3 12a9 9 0 1 0 18 0a9 9 0 1 0 -18 0', 'M9 12l2 2l4 -4'] },
        archived: { paths: ['M3 6a2 2 0 0 1 2 -2h14a2 2 0 0 1 2 2a2 2 0 0 1 -2 2h-14a2 2 0 0 1 -2 -2', 'M5 8v10a2 2 0 0 0 2 2h10a2 2 0 0 0 2 -2v-10', 'M10 12l4 0'] },
        custom: { paths: ['M6.5 7.5a1 1 0 1 0 2 0a1 1 0 1 0 -2 0', 'M3 6v5.172a2 2 0 0 0 .586 1.414l7.71 7.71a2.41 2.41 0 0 0 3.408 0l5.592 -5.592a2.41 2.41 0 0 0 0 -3.408l-7.71 -7.71a2 2 0 0 0 -1.414 -.586h-5.172a3 3 0 0 0 -3 3'] },
        library: { paths: ['M2 5.5h3.5l3.5 13l3 -8l3 8l3.5 -13h3.5'] },
        hidden: { paths: ['M10.585 10.587a2 2 0 0 0 2.829 2.828', 'M16.681 16.673a8.717 8.717 0 0 1 -4.681 1.327c-3.6 0 -6.6 -2 -9 -6c1.272 -2.12 2.712 -3.678 4.32 -4.674m2.86 -1.146a9.055 9.055 0 0 1 1.82 -.18c3.6 0 6.6 2 9 6c-.666 1.11 -1.379 2.067 -2.138 2.87', 'M3 3l18 18'] },
    };
    // Stored play status -> icon. "Not Started" shows the logo, any other name is the user's own.
    const STATUS_ICONS = {
        'not started': 'library', 'plan to play': 'plan-to-play', playing: 'playing',
        'waiting for update': 'waiting', 'on hold': 'on-hold', completed: 'completed',
        archived: 'archived', abandoned: 'archived',
    };
    const HIDDEN_TAG_TITLE = 'You hide this tag in wLib';

    const SCAN_DELAY_MS = 60;
    const BATCH_SIZE = 250;
    const FRESH_MS = 5000;
    const RETRY_MIN_MS = 5000;
    const RETRY_MAX_MS = 60000;

    // ---- State ----

    let settings = globalThis.WLibPageSettings?.normalize() || null;
    // "f95:48214" -> {library?, hidden?}, {badge} from an older wLib, or null for nothing to show.
    let answers = new Map();
    // Colors and hidden tags, or null before the first answer.
    let tags = null;
    // An older wLib without /api/page-marks: only the "In wLib" badge on covers.
    let legacy = false;
    let asking = false;
    let refreshing = false;
    let stopped = false;
    let lastAskedAt = 0;
    let retryDelay = 0;
    let retryTimer = 0;
    let scanTimer = 0;
    // The threads and covers of the last scan.
    let pageKeys = new Set();
    let coverKeys = new Set();
    let pageHasTags = false;

    const isOn = name => settings?.[name] !== false;
    const text = value => typeof value === 'string' ? value.trim() : '';

    // The same as color_key() in core/tag_keys.py; tests/tag_color_key_cases.json tests both.
    function colorKey(name) {
        const key = name.normalize('NFKC').toLowerCase().replace(/ß/g, 'ss').replace(/ς/g, 'σ')
            .normalize('NFD').replace(/[\u0300-\u036f]/g, '').normalize('NFC')
            .replace(/[^\p{L}\p{N}]+/gu, '');
        return key || name.trim().toLowerCase();
    }

    // "f95:48214" of a thread URL, or "".
    function threadKey(url) {
        try {
            const { protocol, hostname, pathname } = new URL(url, location.href);
            const site = /^https?:$/.test(protocol) && THREAD_HOSTS[hostname.toLowerCase()];
            const id = /^\/threads\/(?:[^/]*\.)?([1-9]\d{0,17})(?:\/|$)/.exec(pathname)?.[1];
            return site && id ? `${site}:${id}` : '';
        } catch (_error) { return ''; }
    }

    // ---- Finding links, covers and tags ----

    function findLinks() {
        const found = [];
        const own = threadKey(location.href);
        const add = (link, place) => {
            const key = threadKey(link.href);
            if (!key || key === own || !link.textContent.trim()) return;
            if (link.closest(EDITORS) || link.querySelector('img, picture, video')) return;
            found.push({ link, place, key });
        };
        for (const { place, links, notIn, rows } of LINKS) {
            if (rows) {
                for (const row of document.querySelectorAll(rows)) {
                    const link = [...row.querySelectorAll('a[href]')].filter(item => threadKey(item.href)).at(-1);
                    if (link) add(link, place);
                }
            } else {
                for (const link of document.querySelectorAll(links)) {
                    if (!notIn || !link.closest(notIn)) add(link, place);
                }
            }
        }
        return found;
    }

    function findCovers() {
        const found = [];
        for (const cover of COVERS) {
            for (const tile of document.querySelectorAll(cover.tiles)) {
                const id = cover.id(tile) || '';
                if (/^[1-9]\d{0,17}$/.test(id)) found.push({ tile, cover, key: `${cover.site}:${id}` });
            }
        }
        return found;
    }

    // ---- What to show ----

    // `[{icon, label}]` for one thread; `tileTags` are the hidden tags that the page itself shows.
    function marksOf(key, tileTags = []) {
        const answer = answers.get(key);
        const marks = [];
        const library = answer?.library;
        if (library) {
            const status = text(library.status).toLowerCase();
            const icon = library.wishlisted ? 'wishlisted'
                : !status ? 'library' : Object.hasOwn(STATUS_ICONS, status) ? STATUS_ICONS[status] : 'custom';
            const kind = icon === 'wishlisted' ? 'iconWishlisted' : icon === 'library' ? 'iconLibrary' : 'iconStatus';
            const label = icon === 'wishlisted' ? 'Wishlisted'
                : icon === 'library' ? 'In your library' : text(library.label) || text(library.status);
            if (isOn(kind)) marks.push({ icon, label: `wLib: ${label}` });
        }
        if (isOn('iconHidden')) {
            const reasons = [...(Array.isArray(answer?.hidden) ? answer.hidden : [])];
            const named = new Set(reasons.filter(reason => reason?.kind === 'tag').map(reason => colorKey(text(reason.label))));
            for (const name of tileTags) {
                if (named.has(colorKey(name))) continue;
                named.add(colorKey(name));
                reasons.push({ kind: 'tag', label: name });
            }
            const label = reasonText(reasons);
            if (label) marks.push({ icon: 'hidden', label: `Hidden in wLib: ${label}` });
        }
        return marks;
    }

    function reasonText(reasons) {
        const names = kind => reasons.filter(reason => reason?.kind === kind).map(reason => text(reason.label)).filter(Boolean);
        const list = (kind, one, many) => {
            const found = names(kind);
            return found.length ? [`${found.length > 1 ? many : one} ${found.join(', ')}`] : [];
        };
        return [
            ...(reasons.some(reason => reason?.kind === 'game') ? ['you hid this game'] : []),
            ...list('developer', 'developer', 'developers'),
            ...list('tag', 'tag', 'tags'),
        ].join('; ');
    }

    function hiddenTileTags(tile, cover) {
        if (!tags) return [];
        const names = [];
        for (const number of cover.tagNumbers?.(tile) || []) {
            if (Object.hasOwn(tags.hiddenNumbers, number)) names.push(tags.hiddenNumbers[number]);
        }
        if (cover.tagNames) {
            for (const tag of tile.querySelectorAll(cover.tagNames)) {
                const name = tags.hidden.get(colorKey(tag.textContent));
                if (name) names.push(name);
            }
        }
        return names;
    }

    // ---- Drawing ----

    function createSvg(name) {
        const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        const { paths, filled } = ICONS[name];
        const attributes = {
            viewBox: '0 0 24 24', 'aria-hidden': 'true', focusable: 'false',
            fill: filled ? 'currentColor' : 'none', stroke: filled ? 'none' : 'currentColor',
            'stroke-width': '2.2', 'stroke-linecap': 'round', 'stroke-linejoin': 'round',
        };
        for (const [key, value] of Object.entries(attributes)) svg.setAttribute(key, value);
        for (const d of paths) {
            const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
            path.setAttribute('d', d);
            svg.append(path);
        }
        return svg;
    }

    // XenForo's quote function sends the selected HTML to the site. It drops
    // elements with js-noSelectToQuote first, so nothing about the user's library
    // goes out. No text and no image, so nothing gets into a copied text either.
    function createMark({ icon, label }) {
        const mark = document.createElement('span');
        mark.className = `wlib-mark wlib-mark--${icon} js-noSelectToQuote`;
        mark.setAttribute('role', 'img');
        mark.setAttribute('aria-label', label);
        mark.setAttribute('title', label);
        mark.append(createSvg(icon));
        return mark;
    }

    const isMark = node => Boolean(node?.classList?.contains('wlib-mark'));
    const sameMark = (node, { icon, label }) => node.classList.contains(`wlib-mark--${icon}`) && node.getAttribute('aria-label') === label;

    // Marks that a drawing keeps or adds; every other one on the page is old and goes.
    function drawLink(link, marks, used) {
        const old = [];
        for (let node = link.previousSibling; isMark(node); node = node.previousSibling) old.unshift(node);
        const same = old.length === marks.length && marks.every((mark, index) => sameMark(old[index], mark));
        const nodes = same ? old : marks.map(createMark);
        if (!same) link.before(...nodes);
        for (const node of nodes) used.add(node);
    }

    function drawCover(tile, cover, marks, badge, used) {
        let host = tile.querySelector(cover.host);
        if (!host) {
            if (!marks.length && !badge) return;
            host = tile;
            tile.classList.add('wlib-badge-host');
        }
        if (badge) {
            let node = host.querySelector('.wlib-library-badge');
            if (!node) {
                node = document.createElement('span');
                node.className = 'wlib-library-badge';
                node.textContent = 'In wLib';
                host.append(node);
            }
            used.add(node);
        }
        if (!marks.length) return;
        let box = host.querySelector('.wlib-tile-marks');
        if (!box) {
            box = document.createElement('span');
            box.className = 'wlib-tile-marks';
            host.append(box);
        }
        used.add(box);
        const old = [...box.children];
        const same = old.length === marks.length && marks.every((mark, index) => sameMark(old[index], mark));
        if (!same) box.replaceChildren(...marks.map(createMark));
        for (const node of box.children) used.add(node);
    }

    function drawTag(tag) {
        const name = tag.textContent.trim();
        const key = tags && name ? colorKey(name) : '';
        const state = !key ? ''
            : isOn('tagHidden') && tags.hidden.has(key) ? 'hidden'
                : isOn('tagColors') ? tags.colors.get(name.toLowerCase()) || tags.colorsByKey.get(key) || '' : '';
        const hidden = state === 'hidden';
        if (state) {
            if (tag.getAttribute('data-wlib-tag') !== state) tag.setAttribute('data-wlib-tag', state);
        } else if (tag.hasAttribute('data-wlib-tag')) tag.removeAttribute('data-wlib-tag');
        const icon = tag.querySelector('.wlib-tag-icon');
        if (hidden && !icon) {
            const svg = createSvg('hidden');
            svg.setAttribute('class', 'wlib-tag-icon');
            tag.prepend(svg);
        } else if (!hidden && icon) icon.remove();
        // The site's own title stays above ours and comes back alone.
        const title = tag.getAttribute('title') || '';
        const marked = title.endsWith(HIDDEN_TAG_TITLE);
        if (hidden && !marked) {
            tag.setAttribute('title', title ? `${title}\n${HIDDEN_TAG_TITLE}` : HIDDEN_TAG_TITLE);
        } else if (!hidden && marked) {
            const own = title.slice(0, -HIDDEN_TAG_TITLE.length).replace(/\n$/, '');
            if (own) tag.setAttribute('title', own);
            else tag.removeAttribute('title');
        }
    }

    // Finds everything again and draws what the kept answers say. Drawing twice changes nothing.
    function draw() {
        const links = findLinks();
        const covers = findCovers();
        const tagNodes = document.querySelectorAll(TAGS);
        pageKeys = new Set([...links, ...covers].map(({ key }) => key));
        coverKeys = new Set(covers.map(({ key }) => key));
        pageHasTags = tagNodes.length > 0;
        const used = new Set();
        const icons = isOn('icons');
        for (const { link, place, key } of links) drawLink(link, icons && isOn(place) ? marksOf(key) : [], used);
        for (const { tile, cover, key } of covers) {
            const on = icons && isOn('inCovers');
            const marks = on && !legacy ? marksOf(key, isOn('iconHidden') ? hiddenTileTags(tile, cover) : []) : [];
            drawCover(tile, cover, marks, on && Boolean(answers.get(key)?.badge), used);
        }
        for (const node of document.querySelectorAll('.wlib-mark, .wlib-tile-marks, .wlib-library-badge')) {
            if (!used.has(node)) node.remove();
        }
        for (const tag of tagNodes) drawTag(tag);
    }

    // ---- Asking wLib ----

    class Stopped extends Error {}

    // Rejects with Stopped after an extension reload: this page's script can never ask again.
    function send(message) {
        return new Promise((resolve, reject) => {
            const gone = () => { try { return !chrome.runtime || chrome.runtime.id === undefined; } catch (_error) { return true; } };
            try {
                chrome.runtime.sendMessage(message, response => {
                    const error = chrome.runtime?.lastError;
                    if (gone()) reject(new Stopped());
                    else if (error || !response) reject(new Error(error?.message || 'No answer'));
                    else resolve(response);
                });
            } catch (error) {
                reject(gone() || /extension context invalidated/i.test(error?.message) ? new Stopped() : error);
            }
        });
    }

    function readTags(raw) {
        const colors = new Map();
        const colorsByKey = new Map();
        for (const [name, color] of Object.entries(raw?.colors || {})) {
            if (!/^[a-z]+$/.test(color) || color === 'hidden') continue;
            colors.set(name.trim().toLowerCase(), color);
            // The first stored spelling wins when none is the tag's own.
            if (!colorsByKey.has(colorKey(name))) colorsByKey.set(colorKey(name), color);
        }
        const names = Array.isArray(raw?.hidden) ? raw.hidden.map(text).filter(Boolean) : [];
        return {
            colors, colorsByKey, hidden: new Map(names.map(name => [colorKey(name), name])),
            hiddenNumbers: raw?.hidden_f95_ids || {},
        };
    }

    // Asks about these threads. `into` gets an entry for each answered one.
    async function askBatch(keys, into) {
        const threads = { f95: [], lc: [] };
        for (const key of keys) {
            const [site, id] = key.split(':');
            threads[site].push(id);
        }
        const response = await send({ action: 'getPageMarks', threads });
        if (response.outdated) return false;
        if (!response.success) throw new Error(response.error);
        for (const key of keys) into.set(key, response.marks[key] || null);
        tags = readTags(response.tags);
        return true;
    }

    // wLib 2.0.0 and older: "in the library" for the covers, as extension 1.3 asked.
    async function askLegacy(keys, into) {
        const ids = site => keys.filter(key => key.startsWith(`${site}:`)).map(key => key.split(':')[1]);
        const requests = ids('f95').map(async id => {
            const response = await send({ action: 'checkGameInWLib', url: `https://f95zone.to/threads/${id}/`, ids: [] });
            // Not allowed in wLib yet: it tells nothing about the library.
            if (!response.success || !response.data || response.data.pairingNote) throw new Error(response.error);
            into.set(`f95:${id}`, response.data.exists ? { badge: true } : null);
        });
        const lc = ids('lc');
        for (let start = 0; start < lc.length; start += BATCH_SIZE) {
            const threadIds = lc.slice(start, start + BATCH_SIZE);
            requests.push(send({ action: 'checkLewdCornerThreads', threadIds }).then(response => {
                if (!response.success) throw new Error(response.error);
                for (const id of threadIds) {
                    into.set(`lc:${id}`, Object.hasOwn(response.matches, `https://lewdcorner.com/threads/${id}/`) ? { badge: true } : null);
                }
            }));
        }
        // Keep the answers that came; one failed check fails the round, so the rest is asked again.
        const results = await Promise.allSettled(requests);
        const failed = results.find(result => result.status === 'rejected' && result.reason instanceof Stopped)
            || results.find(result => result.status === 'rejected');
        if (failed) throw failed.reason;
    }

    async function ask() {
        if (stopped || asking || retryTimer) return;
        const all = refreshing;
        // An older answer stays on the page until the new one is complete, so nothing flickers.
        const next = all ? new Map() : answers;
        const wanted = [...(legacy ? coverKeys : pageKeys)].filter(key => all || !next.has(key));
        const needTags = !legacy && pageHasTags && (all || !tags);
        if (!wanted.length && !needTags) {
            refreshing = false;
            return;
        }
        asking = true;
        refreshing = false;
        lastAskedAt = Date.now();
        let failure = null;
        try {
            if (legacy) await askLegacy(wanted, next);
            else {
                for (let start = 0; start === 0 || start < wanted.length; start += BATCH_SIZE) {
                    if (!await askBatch(wanted.slice(start, start + BATCH_SIZE), next)) {
                        legacy = true;
                        tags = null;
                        next.clear();
                        break;
                    }
                }
            }
        } catch (error) { failure = error; }
        asking = false;
        lastAskedAt = Date.now();
        if (failure instanceof Stopped) {
            stop();
            return;
        }
        if (failure) {
            refreshing ||= all;
            retryDelay = retryDelay ? Math.min(retryDelay * 2, RETRY_MAX_MS) : RETRY_MIN_MS;
            retryTimer = setTimeout(() => {
                retryTimer = 0;
                scan();
            }, retryDelay);
        } else {
            retryDelay = 0;
            answers = next;
        }
        // The page can have changed, and a refresh can have been wanted, while wLib answered.
        draw();
        void ask();
    }

    function scan() {
        if (stopped) return;
        draw();
        void ask();
    }

    function refresh() {
        // An older wLib has one check per cover; its answers stay for the page.
        if (stopped || legacy) return;
        refreshing = true;
        clearTimeout(retryTimer);
        retryTimer = 0;
        scan();
    }

    // ---- Following the page ----

    // Only what this script or the widget added.
    const isOwn = node => node.nodeType === 1 && /(?:^|\s)wlib-/.test(node.getAttribute('class') || '');
    const observer = new MutationObserver(mutations => {
        if (scanTimer || mutations.every(({ type, target, addedNodes, removedNodes }) => type === 'childList'
            && (target.closest?.('.wlib-add-container') || [...addedNodes, ...removedNodes].every(isOwn)))) return;
        scanTimer = setTimeout(() => {
            scanTimer = 0;
            scan();
        }, SCAN_DELAY_MS);
    });
    const onReturn = () => {
        if (document.visibilityState !== 'hidden' && Date.now() - lastAskedAt > FRESH_MS) refresh();
    };
    let stopFollowing = () => {};

    function stop() {
        stopped = true;
        observer.disconnect();
        clearTimeout(scanTimer);
        clearTimeout(retryTimer);
        window.removeEventListener('focus', onReturn);
        document.removeEventListener('visibilitychange', onReturn);
        stopFollowing();
    }

    function start() {
        observer.observe(document.body, {
            childList: true, subtree: true, attributes: true, attributeFilter: WATCHED_ATTRIBUTES,
        });
        window.addEventListener('focus', onReturn);
        document.addEventListener('visibilitychange', onReturn);
        scan();
    }

    globalThis.WLibPageMarks = { refresh, colorKey };
    // The first drawing waits for the switches, so nothing shows that is turned off.
    if (globalThis.WLibPageSettings) {
        let started = false;
        stopFollowing = WLibPageSettings.follow(next => {
            settings = next;
            if (!started) { started = true; start(); }
            else if (!stopped) draw();
        });
    } else start();
})();
