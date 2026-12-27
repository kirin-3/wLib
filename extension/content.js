// SPDX-License-Identifier: GPL-3.0-or-later
const WLIB_THREAD_ROOT_ID = 'wlib-extension-root';
const WLIB_DEFAULT_PLAY_STATUS = 'Not Started';
const wlibPlacementPromise = globalThis.WLibWidgetPlacement?.load();
// The "wLib widget" switch. While it is off, the thread check still runs, so a
// library game's store links are saved; only the box is left out.
let wlibWidgetOn = true;
let wlibRemoveWidget = null;

function getAssetUrl(filename) {
    if (typeof chrome !== 'undefined' && chrome.runtime && typeof chrome.runtime.getURL === 'function') {
        return chrome.runtime.getURL(filename);
    }

    return filename;
}

function createLogoImage(filename) {
    const image = document.createElement('img');
    image.className = 'wlib-logo';
    image.src = getAssetUrl(filename);
    image.alt = 'wLib';
    image.width = 28;
    image.height = 28;
    image.decoding = 'async';
    return image;
}

// The dots behind the logo, only for looks.
function createDotsImage() {
    const image = document.createElement('img');
    image.className = 'wlib-dots';
    image.src = getAssetUrl('halftone.svg');
    image.alt = '';
    image.decoding = 'async';
    image.setAttribute('aria-hidden', 'true');
    return image;
}

const WLIB_ICON_FILES = {
    arrowDownLeft: 'arrow-down-left.svg',
    arrowRight: 'arrow-right.svg',
    libraryPlus: 'library-plus.svg',
    externalLink: 'external-link.svg',
};

function createIconImage(iconName) {
    const filename = WLIB_ICON_FILES[iconName];
    const image = document.createElement('img');
    image.className = 'wlib-icon';
    image.src = getAssetUrl(filename);
    image.alt = '';
    image.width = 16;
    image.height = 16;
    image.decoding = 'async';
    image.setAttribute('aria-hidden', 'true');
    return image;
}

const WLIB_PLAY_STATUS_TONE_CLASS_MAP = {
    'not started': 'wlib-play-status--not-started',
    'plan to play': 'wlib-play-status--plan-to-play',
    playing: 'wlib-play-status--playing',
    'waiting for update': 'wlib-play-status--waiting',
    'on hold': 'wlib-play-status--on-hold',
    completed: 'wlib-play-status--completed',
    archived: 'wlib-play-status--archived',
    // The play status "Abandoned" was renamed to "Archived"; an older wLib still sends it.
    abandoned: 'wlib-play-status--archived',
};

function getThreadIdentity(rawUrl = window.location.href) {
    try {
        const parsed = new URL(rawUrl, window.location.origin);
        // Thread IDs are only meaningful on F95Zone (same host allowlist as
        // F95_HOSTS in core/f95zone.py). Another site's /threads/<id>/ must
        // not be checked against the library as an F95 thread.
        const host = (parsed.hostname || '').toLowerCase();
        if (host !== 'f95zone.to' && host !== 'www.f95zone.to') {
            return {
                id: '',
                canonicalUrl: parsed.toString(),
            };
        }
        const match = parsed.pathname.match(/^\/threads\/(?:(.+)\.)?(\d+)(?:\/.*)?$/);
        if (match) {
            const slug = (match[1] || '').replace(/^\.+|\.+$/g, '');
            const threadPath = slug
                ? `/threads/${slug}.${match[2]}/`
                : `/threads/${match[2]}/`;

            parsed.pathname = threadPath;
            parsed.search = '';
            parsed.hash = '';

            return {
                id: match[2],
                canonicalUrl: parsed.toString(),
            };
        }

        parsed.search = '';
        parsed.hash = '';
        return {
            id: '',
            canonicalUrl: parsed.toString(),
        };
    } catch (_error) {
        return {
            id: '',
            canonicalUrl: rawUrl,
        };
    }
}

function isThreadPage() {
    return window.location.pathname.startsWith('/threads/');
}

function normalizeCheckResult(data) {
    const exists = Boolean(data && typeof data === 'object' && data.exists);
    const playStatus = exists && data && typeof data.playStatus === 'string'
        ? data.playStatus.trim()
        : '';
    const playStatusLabel = playStatus && typeof data.playStatusLabel === 'string'
        ? data.playStatusLabel.trim()
        : '';

    return {
        exists,
        canAttachThread: exists && Boolean(data?.canAttachThread),
        playStatus,
        ...(playStatusLabel ? { playStatusLabel } : {}),
        wishlisted: exists && Boolean(data.wishlisted),
        appOutdated: Boolean(data && typeof data === 'object' && data.appOutdated),
        ...(data && typeof data === 'object' && typeof data.pairingNote === 'string' ? { pairingNote: data.pairingNote } : {}),
    };
}

function isExtensionContextInvalidated() {
    try {
        return typeof chrome !== 'undefined' && !!chrome.runtime && chrome.runtime.id === undefined;
    } catch (_error) {
        return false;
    }
}

function wlibConnectionStatusMessage() {
    return isExtensionContextInvalidated()
        ? 'wLib extension updated. Refresh this page.'
        : 'Could not contact the wLib extension. Refresh this page.';
}

function wlibResponseError(error, response) {
    if (error || isExtensionContextInvalidated()) return wlibConnectionStatusMessage();
    return response?.error || 'The wLib extension did not return an answer. Try again.';
}

// chrome.runtime.sendMessage throws synchronously once an extension update
// reload invalidates this content script (and when chrome.runtime is already
// gone in Firefox). Deliver that as a normal failed request so every caller
// takes its existing error path instead of leaving a button stuck on
// "Adding..." / "Opening...".
function sendRuntimeMessage(message, callback) {
    let answered = false;
    try {
        chrome.runtime.sendMessage(message, (response) => {
            answered = true;
            const error = chrome.runtime.lastError;
            callback(error || null, response);
        });
    } catch (error) {
        if (!answered) callback(error, undefined);
    }
}

function checkGameInWLib(url, links = []) {
    return new Promise((resolve) => {
        sendRuntimeMessage({
            action: 'checkGameInWLib',
            url,
            ids: links.map(link => `${link.source}:${link.id}`),
        }, (error, response) => {
            if (!error && !isExtensionContextInvalidated() && response?.success && response.data) {
                resolve({ ...normalizeCheckResult(response.data), reachable: true });
                return;
            }

            if (error) {
                console.warn('wLib extension: Could not connect to background wLib service.', error);
            } else {
                console.debug('wLib extension: Check request failed.', response?.error || response);
            }
            resolve({
                exists: false, playStatus: '', wishlisted: false, appOutdated: false, reachable: false,
                failureText: wlibResponseError(error, response),
            });
        });
    });
}

// The icons on this page's links to the game that the widget just changed.
function refreshPageMarks() {
    globalThis.WLibPageMarks?.refresh();
}

function initWLibExtension() {
    if (isThreadPage()) {
        const pageSettings = globalThis.WLibPageSettings;
        if (!pageSettings) {
            initThreadPageExtension();
        } else {
            let started = false;
            pageSettings.follow(({widget}) => {
                if (started && widget === wlibWidgetOn) return;
                const first = !started;
                started = true;
                wlibWidgetOn = widget;
                if (widget || first) void initThreadPageExtension();
                else wlibRemoveWidget?.();
            });
        }
    }
}

async function initThreadPageExtension({statusText = '', checkResult} = {}) {
    if (document.getElementById(WLIB_THREAD_ROOT_ID)) return;

    const gameInfo = extractGameInfo();
    if (!gameInfo.title) return;

    const wrapper = document.querySelector('.message-threadStarterPost .bbWrapper');
    const links = globalThis.WLibStoreLinks?.collectF95Links(wrapper);
    gameInfo.links = links || [];
    checkResult ??= await checkGameInWLib(gameInfo.url, gameInfo.links);
    if (checkResult.exists && links !== null && links !== undefined) {
        sendRuntimeMessage({action:"saveThreadLinks", payload:{url:gameInfo.url, links}}, () => {});
    }
    gameInfo.existsInWLib = checkResult.exists;
    // Closed wLib: "not in library" would be a guess, so the widget says so.
    gameInfo.wlibReachable = checkResult.reachable;
    gameInfo.failureText = checkResult.failureText;
    gameInfo.playStatus = checkResult.playStatus;
    gameInfo.playStatusLabel = checkResult.playStatusLabel;
    gameInfo.wishlisted = checkResult.wishlisted;
    gameInfo.appOutdated = checkResult.appOutdated;
    gameInfo.pairingNote = checkResult.pairingNote || '';
    gameInfo.canAttachThread = checkResult.canAttachThread;
    await injectUI(gameInfo, statusText);
}

function extractGameInfo() {
    const threadIdentity = getThreadIdentity();
    const info = {
        title: '',
        developer: '',
        version: '',
        engine: '',
        tags: [],
        rating: '',
        coverImage: '',
        url: threadIdentity.canonicalUrl,
        id: threadIdentity.id,
        playStatus: '',
    };

    try {
        const h1 = document.querySelector('h1.p-title-value');
        if (h1) {
            // Same list as NON_ENGINE_PREFIXES in core/f95zone.py.
            // Compared after lowercasing and stripping spaces/hyphens/underscores.
            const nonEngineLabels = new Set(['completed', 'abandoned', 'onhold', 'vn', 'collection', 'siterip', 'readme']);
            const normalizePrefix = (label) => String(label || '').toLowerCase().replace(/[^a-z0-9]/g, '');
            const engineLabel = [...h1.querySelectorAll('a.labelLink')]
                .map(label => label.textContent.trim())
                .find(label => label && !nonEngineLabels.has(normalizePrefix(label)));
            info.engine = engineLabel || '';

            const h1Clone = h1.cloneNode(true);
            h1Clone.querySelectorAll('a.labelLink, span.label-append').forEach(el => el.remove());

            // Mirrored in core/f95zone.py split_thread_title (h1 title parsing).
            let fullTitleText = h1Clone.textContent.trim();
            fullTitleText = fullTitleText.replace(/^xLibrary\s*-\s*/i, '');
            fullTitleText = fullTitleText.replace(/^wLib\s*-\s*/i, '');
            // Strip leading non-version brackets (e.g. "[RenPy]"), but keep a
            // leading version like "[v1.0]" so it is not lost.
            for (;;) {
                const leadingBracket = fullTitleText.match(/^\[([^\]]+)\]\s*/);
                if (!leadingBracket) break;
                const innerBracket = leadingBracket[1].trim();
                if (/^v?(?:er(?:sion)?\.?\s*)?(\d+[\d.]*[a-zA-Z]?(?:\s*(?:beta|alpha|final|fix|hotfix)(?:\s*\d+(?:\.\d+)*)?)?)$/i.test(innerBracket)) break;
                if (/^(Ch(?:apter|\.)?\s*\d+(?:\.\d+)?(?:\s*v[\d.]+[a-zA-Z]?)?|Ep(?:isode|\.)?\s*\d+(?:\.\d+)?|S\d+\s*E\d+|Part\s*\d+)/i.test(innerBracket)) break;
                fullTitleText = fullTitleText.slice(leadingBracket[0].length);
            }

            const bracketedVersions = [...fullTitleText.matchAll(/\[([^\]]*)\]/g)];
            for (const m of bracketedVersions) {
                const inner = m[1].trim();
                if (/^v?(?:er(?:sion)?\.?\s*)?(\d+[\d.]*[a-zA-Z]?(?:\s*(?:beta|alpha|final|fix|hotfix)(?:\s*\d+(?:\.\d+)*)?)?)$/i.test(inner)) {
                    info.version = inner.replace(/^v(?:er(?:sion)?\.?\s*)?/i, '').trim();
                    fullTitleText = fullTitleText.replace(m[0], '');
                    break;
                }

                const chapterMatch = inner.match(/^(Ch(?:apter|\.)?\s*\d+(?:\.\d+)?(?:\s*v[\d.]+[a-zA-Z]?)?|Ep(?:isode|\.)?\s*\d+(?:\.\d+)?|S\d+\s*E\d+|Part\s*\d+)/i);
                if (chapterMatch) {
                    info.version = inner.trim();
                    fullTitleText = fullTitleText.replace(m[0], '');
                    break;
                }
            }

            if (!info.version) {
                const bareVersionMatch = fullTitleText.match(/\bv(\d+[\d.]*[a-zA-Z]?)(?:\s|$|\[)/i);
                // Inside brackets, the version is the whole bracket ("v0.6 Part 2").
                const position = bareVersionMatch ? bareVersionMatch.index : -1;
                const versionBracket = [...fullTitleText.matchAll(/\[([^\]]*)\]/g)]
                    .find((m) => m.index < position && position < m.index + m[0].length);
                if (versionBracket) {
                    info.version = versionBracket[1].trim().replace(/^v(?=\d)/i, '');
                    fullTitleText = fullTitleText.slice(0, versionBracket.index)
                        + fullTitleText.slice(versionBracket.index + versionBracket[0].length);
                } else if (bareVersionMatch) {
                    info.version = bareVersionMatch[1].trim();
                    fullTitleText = fullTitleText.replace(bareVersionMatch[0], bareVersionMatch[0].endsWith('[') ? '[' : ' ');
                }
            }

            if (!info.version && bracketedVersions.length >= 2) {
                info.version = bracketedVersions[0][1].trim();
                fullTitleText = fullTitleText.replace(bracketedVersions[0][0], '');
            }

            const devMatch = fullTitleText.match(/\[([^\]]+)\]$/);
            if (devMatch) {
                info.developer = devMatch[1].trim();
                fullTitleText = fullTitleText.replace(devMatch[0], '');
            }

            fullTitleText = fullTitleText.replace(/\[.*?\]/g, '').trim();
            info.title = fullTitleText;
        }

        // The opening post holds the version and cover. On page 2 and later
        // the first post on the page is a reply (often the thread starter's
        // own update post), so those pages contribute neither.
        const laterPage = typeof location !== 'undefined' && /\/page-(?:[2-9]|\d{2,})/.test(location.pathname || '');
        if (!info.version) {
            const firstPost = laterPage ? null : document.querySelector('.message-body .bbWrapper');
            if (firstPost) {
                const htmlPatterns = [
                    /<b>\s*(?:Current\s+)?Version\s*<\/b>\s*:?\s*v?([^<\n]+)/i,
                    /<b>\s*Ver(?:\.|sion)?\s*<\/b>\s*:?\s*v?([^<\n]+)/i,
                ];
                // Same as _POST_VERSION_RE in core/scraper.py.
                const postVersion = String.raw`\d[^\s,;<]*(?:\s+(?:beta|alpha|final|fix|hotfix)(?:\s*\d+(?:\.\d+)*)?\b)?`;
                // Same as _trim_post_version in core/scraper.py.
                const trimPostVersion = (token) => {
                    let value = token.trim();
                    while (value && '.:!?)]'.includes(value[value.length - 1])) {
                        const closer = value[value.length - 1];
                        const opener = { ')': '(', ']': '[' }[closer];
                        if (opener && value.split(opener).length >= value.split(closer).length) break;
                        value = value.slice(0, -1);
                    }
                    return value;
                };
                let found = false;
                for (const pattern of htmlPatterns) {
                    const htmlMatch = firstPost.innerHTML.match(pattern);
                    const versionMatch = htmlMatch && htmlMatch[1].trim().match(new RegExp(`^${postVersion}`, 'i'));
                    if (versionMatch) {
                        info.version = trimPostVersion(versionMatch[0]);
                        found = true;
                        break;
                    }
                }

                if (!found) {
                    const postText = firstPost.textContent;
                    const textPatterns = [
                        // Same word-bounded patterns as core/scraper.py.
                        new RegExp(String.raw`\b(?:Current\s+)?Version(?![a-z])\s*:?\s*v?(${postVersion})`, 'i'),
                        new RegExp(String.raw`\bVer(?:sion)?(?![a-z])\.?\s*:?\s*v?(${postVersion})`, 'i'),
                        /\bRelease(?![a-z])\s*:?\s*v?(?!(?:19|20)\d\d(?!\d|\.\d))(\d[\d.]*[a-zA-Z]?)/i,
                    ];
                    for (const pattern of textPatterns) {
                        const bodyMatch = postText.match(pattern);
                        if (bodyMatch) {
                            info.version = trimPostVersion(bodyMatch[1]);
                            break;
                        }
                    }
                }
            }
        }

        const tagElements = document.querySelectorAll('.tagItem');
        tagElements.forEach(tag => {
            const text = tag.textContent.trim();
            if (text && !info.tags.includes(text)) {
                info.tags.push(text);
            }
        });

        const coverPost = laterPage ? null : document.querySelector('.message-inner');
        const zoomer = coverPost ? coverPost.querySelector('.lbContainer-zoomer[data-src]') : null;
        const zoomSrc = zoomer && typeof zoomer.getAttribute === 'function' ? zoomer.getAttribute('data-src') : '';
        if (zoomSrc) {
            info.coverImage = zoomSrc;
        } else {
            const firstPost = coverPost;
            if (firstPost) {
                const firstImg = firstPost.querySelector('.bbImage');
                if (firstImg) {
                    // F95 lazy-loads post images: the real URL lives in
                    // data-src while src may be a placeholder. The scraper
                    // (core/scraper.py) prefers data-src for the same reason.
                    const lazySrc = typeof firstImg.getAttribute === 'function'
                        ? firstImg.getAttribute('data-src')
                        : '';
                    info.coverImage = lazySrc || firstImg.src || '';
                }
            }
        }

        // Current theme: the banner shows the average as a ring when signed in
        // (aria-label="4.6 out of 5") or as stars for guests
        // (aria-label="4.6 stars"), plus an "N reviews" link. Review-list stars
        // sit outside .f95rv-banner. The older bratr widget stays as a fallback.
        const rvAverage = document.querySelector(
            '.f95rv-banner-ring[aria-label], .f95rv-banner-stars .f95rv-stars[aria-label]'
        );
        const rvMatch = rvAverage ? /(\d+(?:\.\d+)?)/.exec(rvAverage.getAttribute('aria-label') || '') : null;
        const rvValue = rvMatch ? parseFloat(rvMatch[1]) : 0;
        const brWidget = document.querySelector('.br-widget.bratr-rating');
        if (rvValue > 0) {
            const countEl = document.querySelector('.f95rv-banner-count');
            const votes = countEl ? countEl.textContent.trim() : '';
            info.rating = votes ? `${rvValue.toFixed(1)}/5 (${votes})` : `${rvValue.toFixed(1)}/5`;
        } else if (brWidget) {
            const allStars = brWidget.querySelectorAll('a[data-rating-value]');
            let ratingValue = 0;
            allStars.forEach(star => {
                if (star.classList.contains('br-selected') || star.classList.contains('br-current')) {
                    ratingValue = parseInt(star.getAttribute('data-rating-value'));
                }
                const fractionalClass = [...star.classList].find(c => c.startsWith('br-fractional-'));
                if (fractionalClass) {
                    const pct = parseInt(fractionalClass.replace('br-fractional-', '')) / 100;
                    ratingValue = (parseInt(star.getAttribute('data-rating-value')) - 1) + pct;
                }
            });

            const voteEl = brWidget.querySelector('.bratr-vote-content');
            const votes = voteEl ? voteEl.textContent.trim() : '';

            info.rating = ratingValue > 0 ? `${ratingValue.toFixed(1)}/5 (${votes})` : '';
        }
    } catch (e) {
        console.error('wLib: Failed to extract some metadata', e);
    }

    return info;
}

function getPlayStatusToneClass(playStatus) {
    const key = String(playStatus || '').trim().toLowerCase();
    return WLIB_PLAY_STATUS_TONE_CLASS_MAP[key] || 'wlib-play-status--not-started';
}

function setActionButtonContent(button, label, iconName, variant) {
    const icon = createIconImage(iconName);
    const text = document.createElement('span');
    text.textContent = label;

    button.replaceChildren(icon, text);
    button.classList.toggle('is-open-action', variant === 'open');
    button.classList.toggle('is-success-action', variant === 'success');
}

async function injectUI(gameInfo, statusText) {
    globalThis.WLibWidgetPlacement?.loadFont?.();
    const container = document.createElement('div');
    container.id = WLIB_THREAD_ROOT_ID;
    container.className = 'wlib-add-container';
    container.setAttribute('data-state', 'expanded');

    const headerRow = document.createElement('div');
    headerRow.className = 'wlib-header-row';

    const brandEl = document.createElement('div');
    brandEl.className = 'wlib-brand';
    brandEl.appendChild(createLogoImage('logo.svg'));

    const collapseBtn = document.createElement('button');
    collapseBtn.type = 'button';
    collapseBtn.className = 'wlib-collapse-btn';
    collapseBtn.setAttribute('aria-label', 'Collapse wLib widget');
    collapseBtn.appendChild(createIconImage('arrowDownLeft'));

    const sideBtn = document.createElement('button');
    sideBtn.type = 'button';
    sideBtn.className = 'wlib-side-btn';
    sideBtn.appendChild(createIconImage('arrowRight'));
    const headerActions = document.createElement('div');
    headerActions.className = 'wlib-header-actions';
    headerActions.append(sideBtn, collapseBtn);
    headerRow.append(createDotsImage(), brandEl, headerActions);

    const body = document.createElement('div');
    body.className = 'wlib-widget-body';

    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'wlib-add-btn';
    const wishlistBtn = document.createElement('button');
    const actionRow = document.createElement('div');
    actionRow.className = 'wlib-action-row';

    const unreachable = gameInfo.wlibReachable === false;
    if (unreachable) {
        setActionButtonContent(btn, 'Check again', 'externalLink', 'default');
    } else if (gameInfo.existsInWLib) {
        setActionButtonContent(btn, 'Open in wLib', 'externalLink', 'open');
    } else {
        setActionButtonContent(btn, 'Add to wLib', 'libraryPlus', 'default');
    }

    const libraryStatusBlock = document.createElement('div');
    libraryStatusBlock.className = 'wlib-library-status-block';

    if (gameInfo.existsInWLib) {
        const playStatus = gameInfo.wishlisted ? 'Wishlisted' : (gameInfo.playStatus || WLIB_DEFAULT_PLAY_STATUS);
        const dividerEl = document.createElement('div');
        dividerEl.className = 'wlib-status-divider';

        const statusLine = document.createElement('p');
        statusLine.className = 'wlib-library-status-line';
        statusLine.appendChild(document.createTextNode('Status: '));

        const statusValue = document.createElement('span');
        statusValue.className = `wlib-play-status ${getPlayStatusToneClass(playStatus)}`;
        // The color follows the stored status, the word follows the app.
        statusValue.textContent = (!gameInfo.wishlisted && gameInfo.playStatusLabel) || playStatus;

        statusLine.appendChild(statusValue);
        libraryStatusBlock.appendChild(dividerEl);
        libraryStatusBlock.appendChild(statusLine);
    }

    const statusEl = document.createElement('div');
    statusEl.className = 'wlib-status';
    statusEl.setAttribute('aria-live', 'polite');
    statusEl.textContent = unreachable ? gameInfo.failureText : statusText;

    const collapsedToggle = document.createElement('button');
    collapsedToggle.type = 'button';
    collapsedToggle.className = 'wlib-collapsed-toggle';
    collapsedToggle.setAttribute('aria-label', 'Expand wLib widget');
    collapsedToggle.appendChild(createLogoImage('icon.svg'));

    let placement = await wlibPlacementPromise;
    const updatePlacement = next => {
        placement = next;
        WLibWidgetPlacement.apply(container, placement);
        WLibWidgetPlacement.save(placement);
    };
    sideBtn.addEventListener('click', () => updatePlacement({...placement, side: placement.side === 'left' ? 'right' : 'left'}));
    collapseBtn.addEventListener('click', () => updatePlacement({...placement, collapsed: true}));
    collapsedToggle.addEventListener('click', () => updatePlacement({...placement, collapsed: false}));
    const stopWatchingPlacement = WLibWidgetPlacement.watch(next => {
        if (next.side === placement.side && next.collapsed === placement.collapsed) return;
        placement = next;
        WLibWidgetPlacement.apply(container, placement);
    });
    let disarmReturnCheck;
    const removeWidget = () => {
        disarmReturnCheck?.();
        stopWatchingPlacement();
        container.remove();
        if (wlibRemoveWidget === removeWidget) wlibRemoveWidget = null;
    };

    btn.addEventListener('click', () => {
        btn.disabled = true;
        statusEl.textContent = '';

        if (unreachable) {
            void checkGameInWLib(gameInfo.url, gameInfo.links || []).then(result => {
                if (!result.reachable) {
                    statusEl.textContent = result.failureText;
                    btn.disabled = false;
                    return;
                }
                removeWidget();
                void initThreadPageExtension();
            });
            return;
        }

        if (gameInfo.existsInWLib) {
            setActionButtonContent(btn, 'Opening...', 'externalLink', 'open');
            sendRuntimeMessage({
                action: 'openWLib',
                ids: (gameInfo.links || []).map(link => `${link.source}:${link.id}`),
                url: gameInfo.url
            }, (error, response) => {
                if (error || !response?.success) {
                    statusEl.textContent = wlibResponseError(error, response);
                    btn.disabled = false;
                    setActionButtonContent(btn, 'Open in wLib', 'externalLink', 'open');
                    return;
                }
                statusEl.textContent = 'Brought wLib to front.';
                setTimeout(() => {
                    container.style.opacity = '0';
                    setTimeout(removeWidget, 300);
                }, 2000);
            });
        } else {
            wishlistBtn.disabled = true;
            setActionButtonContent(btn, 'Adding...', 'libraryPlus', 'default');

            sendRuntimeMessage({
                action: 'addGameToWLib',
                payload: gameInfo
            }, (error, response) => {
                btn.disabled = false;
                wishlistBtn.disabled = false;
                if (error) {
                    statusEl.textContent = wlibConnectionStatusMessage();
                    setActionButtonContent(btn, 'Retry', 'libraryPlus', 'default');
                    console.error('wLib Extension Error:', error.message);
                    return;
                }

                if (response && response.success) {
                    setActionButtonContent(btn, 'Add to wLib', 'libraryPlus', 'default');
                    statusEl.textContent = 'Finish adding the game in wLib…';
                    disarmReturnCheck ??= WLibWidgetRecheck.armReturnCheck(async () => {
                        const checkResult = await checkGameInWLib(gameInfo.url, gameInfo.links);
                        if (!checkResult.exists || !container.isConnected || btn.disabled) return false;
                        removeWidget();
                        refreshPageMarks();
                        await initThreadPageExtension({checkResult});
                        return true;
                    });
                } else {
                    statusEl.textContent = wlibResponseError(error, response);
                    setActionButtonContent(btn, 'Retry', 'libraryPlus', 'default');
                }
            });
        }
    });

    if (!gameInfo.existsInWLib && !unreachable) {
        wishlistBtn.type = 'button';
        wishlistBtn.className = 'wlib-add-btn wlib-wishlist-btn';
        wishlistBtn.textContent = 'Wishlist';
        wishlistBtn.addEventListener('click', () => {
            // An Add started mid-save would open the dialog for a game that is about to exist.
            wishlistBtn.disabled = true;
            btn.disabled = true;
            wishlistBtn.textContent = 'Saving...';
            statusEl.textContent = '';
            sendRuntimeMessage({
                action: 'wishlistGameInWLib',
                payload: gameInfo,
            }, (error, response) => {
                if (error) {
                    console.error('wLib Extension Error:', error.message);
                }
                if (response?.success || response?.error_code === 'duplicate_url') {
                    removeWidget();
                    refreshPageMarks();
                    void initThreadPageExtension({
                        statusText: response.success ? 'Wishlisted' : 'Already in wLib',
                    });
                } else {
                    wishlistBtn.disabled = false;
                    btn.disabled = false;
                    wishlistBtn.textContent = 'Retry';
                    statusEl.textContent = wlibResponseError(error, response);
                }
            });
        });
        actionRow.appendChild(wishlistBtn);
    }

    if (gameInfo.canAttachThread) {
        const attachBtn = document.createElement('button');
        attachBtn.type = 'button';
        attachBtn.className = 'wlib-add-btn wlib-wishlist-btn';
        attachBtn.textContent = 'Attach F95 thread';
        attachBtn.addEventListener('click', () => {
            attachBtn.disabled = true;
            attachBtn.textContent = 'Attaching…';
            sendRuntimeMessage({action:'wishlistGameInWLib', payload:gameInfo}, (error, response) => {
                if (!error && response?.attached) {
                    attachBtn.textContent = 'Thread attached';
                    refreshPageMarks();
                    statusEl.textContent = 'F95 thread attached to the existing game.';
                } else {
                    attachBtn.disabled = false;
                    attachBtn.textContent = 'Attach F95 thread';
                    statusEl.textContent = wlibResponseError(error, response);
                }
            });
        });
        actionRow.appendChild(attachBtn);
    }

    container.appendChild(headerRow);
    actionRow.prepend(btn);
    if (gameInfo.appOutdated) {
        const outdatedNote = document.createElement('p');
        outdatedNote.className = 'wlib-outdated-warning';
        outdatedNote.textContent = 'Your wLib app is out of date. Some actions may not work.';
        body.appendChild(outdatedNote);
    }
    if (gameInfo.pairingNote) {
        const pairingNote = document.createElement('p');
        pairingNote.className = 'wlib-outdated-warning';
        pairingNote.textContent = gameInfo.pairingNote;
        body.appendChild(pairingNote);
    }
    body.appendChild(actionRow);
    if (libraryStatusBlock.childElementCount) {
        body.appendChild(libraryStatusBlock);
    }
    body.appendChild(statusEl);
    container.appendChild(body);
    container.appendChild(collapsedToggle);

    WLibWidgetPlacement.apply(container, placement, {animate: false});

    // The switch can turn off, or another check can show the widget, while this one waited.
    if (!wlibWidgetOn || document.getElementById(WLIB_THREAD_ROOT_ID)) {
        stopWatchingPlacement();
        return;
    }
    wlibRemoveWidget = removeWidget;
    document.body.appendChild(container);
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initWLibExtension);
} else {
    initWLibExtension();
}
