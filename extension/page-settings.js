// SPDX-License-Identifier: GPL-3.0-or-later
// What wLib shows on game pages. One flat object of switches in the browser's
// local storage; it is never sent to wLib.
(() => {
    // Two content script entries can load this file into one page.
    if (globalThis.WLibPageSettings) return;
    const key = 'pageSettings';
    const names = [
        'widget',
        'icons', 'iconWishlisted', 'iconStatus', 'iconLibrary', 'iconHidden',
        'inPosts', 'inSignatures', 'inLists', 'inCovers',
        'tagColors', 'tagHidden',
    ];
    // Only `false` turns a switch off, so a missing, new or broken value is on.
    const normalize = value => Object.fromEntries(names.map(name => [name, value?.[name] !== false]));
    function load() {
        return new Promise(resolve => {
            try {
                if (!globalThis.chrome?.storage?.local) return resolve(normalize());
                chrome.storage.local.get(key, result => {
                    resolve(normalize(chrome.runtime?.lastError ? undefined : result?.[key]));
                });
            } catch (_error) { resolve(normalize()); }
        });
    }
    // Resolves to false when the browser could not store the switches.
    function save(state) {
        return new Promise(resolve => {
            const failed = error => { console.warn('wLib page settings:', error?.message || error); resolve(false); };
            try {
                chrome.storage.local.set({[key]: normalize(state)}, () => {
                    if (chrome.runtime?.lastError) failed(chrome.runtime.lastError);
                    else resolve(true);
                });
            } catch (error) { failed(error); }
        });
    }
    function watch(callback) {
        const listener = (changes, area) => {
            if (area === 'local' && Object.hasOwn(changes, key)) callback(normalize(changes[key].newValue));
        };
        try {
            const onChanged = chrome.storage.onChanged;
            onChanged.addListener(listener);
            return () => {
                try { onChanged.removeListener(listener); }
                catch (_error) { /* The extension context may have been invalidated. */ }
            };
        } catch (_error) { return () => {}; }
    }
    // Calls back with the stored switches and again after each change.
    function follow(callback) {
        let changed = false;
        let stopped = false;
        const stop = watch(state => { changed = true; callback(state); });
        void load().then(state => { if (!changed && !stopped) callback(state); });
        return () => { stopped = true; stop(); };
    }
    globalThis.WLibPageSettings = {names, normalize, load, save, watch, follow};
})();
