// SPDX-License-Identifier: GPL-3.0-or-later
(() => {
    const key = 'widgetPlacement';
    const normalize = value => ({
        side: value?.side === 'left' ? 'left' : 'right',
        collapsed: typeof value?.collapsed === 'boolean' ? value.collapsed : false,
    });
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
    function save(state) {
        try {
            chrome.storage.local.set({[key]: normalize(state)}, () => {
                if (chrome.runtime?.lastError) console.warn('wLib placement:', chrome.runtime.lastError.message);
            });
        } catch (error) { console.warn('wLib placement:', error); }
    }
    function watch(callback) {
        const listener = (changes, area) => {
            if (area === 'local' && Object.hasOwn(changes, key)) callback(normalize(changes[key].newValue));
        };
        try {
            const onChanged = chrome.storage.onChanged;
            onChanged.addListener(listener);
            return () => {
                try {
                    onChanged.removeListener(listener);
                } catch (_error) { /* The extension context may have been invalidated. */ }
            };
        } catch (_error) {
            // Storage may be unavailable.
            return () => {};
        }
    }
    function apply(container, value, {animate = true} = {}) {
        const state = normalize(value);
        if (!animate) container.classList.add('is-placement-instant');
        container.setAttribute('data-side', state.side);
        container.classList.toggle('is-collapsed', state.collapsed);
        container.setAttribute('data-state', state.collapsed ? 'collapsed' : 'expanded');
        const side = container.querySelector('.wlib-side-btn');
        const collapse = container.querySelector('.wlib-collapse-btn');
        const expand = container.querySelector('.wlib-collapsed-toggle');
        if (side) { side.setAttribute('aria-label', `Move wLib widget to the ${state.side === 'left' ? 'right' : 'left'}`); side.tabIndex = state.collapsed ? -1 : 0; }
        if (collapse) collapse.tabIndex = state.collapsed ? -1 : 0;
        if (expand) expand.tabIndex = state.collapsed ? 0 : -1;
        if (!animate) {
            void container.offsetWidth;
            // Call requestAnimationFrame directly: an unbound copy throws in Firefox content scripts.
            const restore = () => container.classList.remove('is-placement-instant');
            if (typeof requestAnimationFrame === 'function') requestAnimationFrame(restore);
            else setTimeout(restore, 0);
        }
    }
    // The heavy font of the app, for the widget only. Not in content.css: a style sheet needs one fixed address, and it
    // differs per browser. Without the font the widget uses the font of the computer.
    let fontAdded = false;
    function loadFont() {
        if (fontAdded) return;
        fontAdded = true;
        try {
            const face = new FontFace('wLib Overpass', `url("${chrome.runtime.getURL('overpass.woff2')}")`, {
                weight: '100 900', display: 'swap',
                // As in ui/src/fonts.css: they center the capitals in a button.
                ascentOverride: '98.3%', descentOverride: '28.3%', lineGapOverride: '0%',
            });
            document.fonts.add(face);
        } catch (_error) { /* An old browser, or the extension was reloaded. */ }
    }
    globalThis.WLibWidgetPlacement = {load, save, watch, apply, loadFont};
})();
