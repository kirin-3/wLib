// SPDX-License-Identifier: GPL-3.0-or-later
const origins = {dlsite:'https://www.dlsite.com/*',vndb:'https://vndb.org/*',ryuugames:'https://www.ryuugames.com/*',lewdcorner:'https://lewdcorner.com/*',steam:'https://store.steampowered.com/*',buzzheavier:['https://bzzhr.to/*','https://www.bzzhr.to/*','https://buzzheavier.com/*','https://www.buzzheavier.com/*']};
const lcDownloads = document.getElementById('lc-downloads');
const lcAccess = {origins:[origins.lewdcorner]};
const webRequest = {permissions:['webRequest']};
let changingLcDownloads = false;
function syncLcDownloads() {
    chrome.permissions.contains(lcAccess, hasAccess => {
        chrome.permissions.contains(webRequest, granted => {
            lcDownloads.checked = hasAccess && granted;
            lcDownloads.disabled = changingLcDownloads || !hasAccess;
        });
    });
}
function changePermission(input, permission, done) {
    input.disabled = true;
    const complete = () => {
        const error = chrome.runtime.lastError;
        document.getElementById('status').textContent = error ? error.message : '';
        done();
    };
    if (input.checked) chrome.permissions.request(permission, complete);
    else chrome.permissions.remove(permission, complete);
}
for (const input of document.querySelectorAll('input[data-site]')) {
    const siteOrigins = origins[input.dataset.site];
    const permission = {origins:Array.isArray(siteOrigins) ? siteOrigins : [siteOrigins]};
    const sync = () => chrome.permissions.contains(permission, granted => { input.checked = granted; });
    sync();
    chrome.permissions.onAdded.addListener(sync);
    chrome.permissions.onRemoved.addListener(sync);
    input.addEventListener('change', () => changePermission(input, permission, () => {
        sync();
        input.disabled = false;
        syncLcDownloads();
    }));
}
lcDownloads.addEventListener('change', () => {
    changingLcDownloads = true;
    changePermission(lcDownloads, webRequest, () => {
        changingLcDownloads = false;
        syncLcDownloads();
    });
});
chrome.permissions.onAdded.addListener(syncLcDownloads);
chrome.permissions.onRemoved.addListener(syncLcDownloads);
syncLcDownloads();
// What shows on game pages. The main icon switch only disables the icon
// choices, so they keep their states.
const pageSettings = globalThis.WLibPageSettings;
if (pageSettings) {
    const inputs = [...document.querySelectorAll('input[data-page-setting]')];
    const iconChoices = document.querySelectorAll('.icon-choices');
    const pageStatus = document.getElementById('page-status');
    let state = pageSettings.normalize();
    const show = next => {
        state = next;
        for (const input of inputs) {
            input.checked = state[input.dataset.pageSetting];
            input.disabled = false;
        }
        for (const choices of iconChoices) choices.disabled = !state.icons;
    };
    // Until the stored switches are read, a click would save the defaults.
    for (const input of inputs) {
        input.disabled = true;
        input.addEventListener('change', async () => {
            const before = state;
            show({...state, [input.dataset.pageSetting]:input.checked});
            const saved = await pageSettings.save(state);
            pageStatus.textContent = saved ? '' : 'Your browser could not save this choice. Try again.';
            if (!saved) show(before);
        });
    }
    pageSettings.follow(show);
}
chrome.runtime.sendMessage?.({action:'pairingCode'}, response => {
    document.getElementById('pairing-code').textContent = (!chrome.runtime.lastError && response?.code) || 'not available';
});
