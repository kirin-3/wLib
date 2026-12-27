// SPDX-License-Identifier: GPL-3.0-or-later
// Optional-site widget. Builds the same markup as
// the F95 widget in content.js so both share content.css.
(() => {
    const send = message => new Promise(resolve => {
        try {
            chrome.runtime.sendMessage(message, response => {
                resolve(chrome.runtime.lastError || chrome.runtime.id === undefined ? undefined : response);
            });
        } catch (_error) {
            resolve(undefined);
        }
    });
    const placementHelper = globalThis.WLibWidgetPlacement;
    const loadPlacement = () => placementHelper ? placementHelper.load() : Promise.resolve({side:'right',collapsed:false});
    const placementPromise = loadPlacement();
    let showing = false;
    const icons = {arrowRight:'arrow-right.svg',arrowDownLeft:'arrow-down-left.svg',libraryPlus:'library-plus.svg',externalLink:'external-link.svg'};
    function image(file, className, size, alt = '') {
        const img = document.createElement('img'); img.className = className; img.src = chrome.runtime.getURL(file); img.alt = alt;
        img.width = size; img.height = size; img.decoding = 'async'; if (!alt) img.setAttribute('aria-hidden','true');
        return img;
    }
    const logo = file => image(file,'wlib-logo',28,'wLib');
    const icon = name => image(icons[name],'wlib-icon',16);
    const toneClasses = {'plan to play':'plan-to-play',playing:'playing','waiting for update':'waiting','on hold':'on-hold',completed:'completed',archived:'archived',abandoned:'archived'};
    const playStatusClass = status => `wlib-play-status--${toneClasses[String(status || '').trim().toLowerCase()] || 'not-started'}`;
    async function show(page, extra = [], metadata = {}) {
        if ((!page && !metadata.url) || showing || document.getElementById('wlib-store-widget')) return;
        showing = true;
        // The "wLib widget" switch opens and closes the box while the page stays.
        let on = false, close, placement = placementPromise, busy = false;
        const update = async () => {
            if (busy) return;
            busy = true;
            try {
                while (on !== Boolean(close)) {
                    if (on) {
                        const current = await (placement || loadPlacement());
                        placement = undefined;
                        if (on) close = render(page,extra,metadata,current);
                    } else { close(); close = undefined; }
                }
            } finally { busy = false; }
        };
        const follow = globalThis.WLibPageSettings?.follow;
        if (follow) follow(({widget}) => { on = widget; void update(); });
        else { on = true; await update(); }
    }
    function render(page, extra, metadata, placement) {
        placementHelper?.loadFont?.();
        const links = [...new Map([page,...extra].filter(Boolean).map(link => [`${link.source}:${link.id}`,link])).values()];
        const payload = {url:'',pageUrl:location.href,links,title:document.querySelector('meta[property="og:title"]')?.content || document.querySelector('h1')?.textContent?.trim() || document.title,coverImage:document.querySelector('meta[property="og:image"]')?.content || '',tags:[]};
        Object.assign(payload, metadata);
        const pageUrl = payload.url || location.href;
        const ids = links.map(link => `${link.source}:${link.id}`);
        const root = document.createElement('section'); root.id = 'wlib-store-widget'; root.className = 'wlib-add-container wlib-site-widget'; root.setAttribute('aria-label','wLib');
        const header = document.createElement('div'); header.className = 'wlib-header-row';
        const brand = document.createElement('div'); brand.className = 'wlib-brand'; brand.append(logo('logo.svg'));
        const collapse = document.createElement('button'); collapse.type = 'button'; collapse.className = 'wlib-collapse-btn'; collapse.setAttribute('aria-label','Collapse wLib widget'); collapse.append(icon('arrowDownLeft'));
        const side = document.createElement('button'); side.type = 'button'; side.className = 'wlib-side-btn'; side.append(icon('arrowRight'));
        const headerActions = document.createElement('div'); headerActions.className = 'wlib-header-actions'; headerActions.append(side,collapse);
        header.append(image('halftone.svg','wlib-dots',124),brand,headerActions);
        const body = document.createElement('div'); body.className = 'wlib-widget-body';
        const warning = document.createElement('p'); warning.className = 'wlib-outdated-warning'; warning.hidden = true; warning.textContent = 'Your wLib app is out of date. Some actions may not work.';
        const actions = document.createElement('div'); actions.className = 'wlib-action-row';
        const library = document.createElement('div'); library.className = 'wlib-library-status-block';
        const status = document.createElement('p'); status.className = 'wlib-status'; status.setAttribute('aria-live','polite');
        body.append(warning,actions,library,status);
        const expand = document.createElement('button'); expand.type = 'button'; expand.className = 'wlib-collapsed-toggle'; expand.setAttribute('aria-label','Expand wLib widget'); expand.append(logo('icon.svg'));
        root.append(header,body,expand);
        const apply = (state, animate = true) => {
            if (placementHelper) placementHelper.apply(root,state,{animate});
            else {
                root.dataset.side = state.side; root.dataset.state = state.collapsed ? 'collapsed' : 'expanded';
                root.classList.toggle('is-collapsed',state.collapsed);
                side.setAttribute('aria-label',`Move wLib widget to the ${state.side === 'left' ? 'right' : 'left'}`);
                side.tabIndex = collapse.tabIndex = state.collapsed ? -1 : 0; expand.tabIndex = state.collapsed ? 0 : -1;
            }
        };
        const update = next => { placement = next; apply(next); placementHelper?.save(next); };
        side.addEventListener('click',() => update({...placement,side:placement.side === 'left' ? 'right' : 'left'}));
        collapse.addEventListener('click',() => update({...placement,collapsed:true}));
        expand.addEventListener('click',() => update({...placement,collapsed:false}));
        const stopWatchingPlacement = placementHelper?.watch(next => {
            if (next.side === placement.side && next.collapsed === placement.collapsed) return;
            placement = next; apply(next);
        });
        apply(placement,false);
        document.body.append(root);
        function button(label, handler, {iconName = '', variant = ''} = {}) {
            const button = document.createElement('button'); button.type = 'button';
            button.className = `wlib-add-btn${variant === 'secondary' ? ' wlib-wishlist-btn' : ''}${variant === 'open' ? ' is-open-action' : ''}`;
            const text = document.createElement('span'); text.textContent = label;
            button.replaceChildren(...(iconName ? [icon(iconName)] : []),text);
            button.addEventListener('click', async () => {
                const buttons = [...actions.querySelectorAll('button')]; buttons.forEach(item => {item.disabled = true;});
                try { await handler(); } finally { buttons.forEach(item => {item.disabled = false;}); }
            }); actions.append(button);
        }
        function showLibraryStatus(state) {
            library.replaceChildren();
            if (!state.exists) return;
            const playStatus = state.wishlisted ? 'Wishlisted' : (typeof state.playStatus === 'string' && state.playStatus.trim()) || 'Not Started';
            // The color follows the stored status, the word follows the app.
            const label = (!state.wishlisted && typeof state.playStatusLabel === 'string' && state.playStatusLabel.trim()) || playStatus;
            const divider = document.createElement('div'); divider.className = 'wlib-status-divider';
            const line = document.createElement('p'); line.className = 'wlib-library-status-line'; line.append('Status: ');
            const value = document.createElement('span'); value.className = `wlib-play-status ${playStatusClass(playStatus)}`; value.textContent = label;
            line.append(value); library.append(divider,line);
        }
        let disarmReturnCheck;
        function stopReturnCheck() {
            disarmReturnCheck?.();
            disarmReturnCheck = undefined;
        }
        function failure(response) {
            stopReturnCheck();
            status.textContent = response
                ? response.error || 'Open wLib and try again.'
                : 'wLib extension updated. Refresh this page.';
            library.replaceChildren();
            actions.replaceChildren();
            button('Retry',check,{iconName:'libraryPlus'});
        }
        async function check({onReturn = false} = {}) {
            if (!onReturn) {
                stopReturnCheck();
                status.textContent = 'Checking wLib…';
            }
            const pendingReturnCheck = disarmReturnCheck;
            const response = await send({action:'checkGameInWLib',url:pageUrl,ids});
            const state = response?.success ? response.data : undefined;
            // Preserve the pending Add actions on a miss or a connection error.
            if (onReturn && (pendingReturnCheck !== disarmReturnCheck || !state?.exists)) return;
            if (!state) { failure(response); return; }
            if (onReturn) stopReturnCheck();
            warning.hidden = !state.appOutdated;
            actions.replaceChildren();
            status.textContent = '';
            showLibraryStatus(state);
            if (state.exists) button('Open in wLib',async () => {
                const reply = await send({action:'openWLib',url:pageUrl,ids});
                if (!reply?.success) failure(reply); else status.textContent = 'Brought wLib to front.';
            },{iconName:'externalLink',variant:'open'});
            if (state.attach_lc_available) button('Attach LC thread', async () => {
                const reply = await send({action:'wishlistGameInWLib',payload:{action:'attach_lc',url:pageUrl}});
                if (reply?.data?.attached) {
                    globalThis.WLibPageMarks?.refresh();
                    await check();
                    status.textContent = 'Thread attached';
                } else failure(reply);
            },{variant:'secondary'});
            if (!state.exists) {
                button('Add to wLib',async () => {
                    const reply = await send({action:'addGameToWLib',payload});
                    if (!reply?.success) {
                        failure(reply);
                        return;
                    }
                    status.textContent = 'Finish adding the game in wLib…';
                    disarmReturnCheck ??= WLibWidgetRecheck.armReturnCheck(async () => {
                        const state = await check({onReturn: true});
                        if (state?.exists) globalThis.WLibPageMarks?.refresh();
                        return Boolean(state?.exists);
                    });
                },{iconName:'libraryPlus'});
                button('Wishlist',async () => {
                    const reply = await send({action:'wishlistGameInWLib',payload});
                    if (reply?.success || reply?.error_code === 'duplicate_url') {
                        globalThis.WLibPageMarks?.refresh();
                        await check(); status.textContent = reply.success ? 'Wishlisted' : 'Already in wLib';
                    } else failure(reply);
                },{variant:'secondary'});
            }
            return state;
        }
        void check();
        return () => {
            stopReturnCheck();
            stopWatchingPlacement?.();
            root.remove();
        };
    }
    globalThis.WLibSiteWidget = {show};
})();
