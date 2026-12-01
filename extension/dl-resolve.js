// SPDX-License-Identifier: GPL-3.0-or-later
// Watch for the hand-off after the user continues in a claimed resolve tab.
(async () => {
    const send = message => chrome.runtime.sendMessage(message);
    let ownership;
    // Window creation and content-script startup can race. The URL lets the
    // background claim this tab when the browser loaded it somewhere unexpected.
    for (let attempt = 0; attempt < 30; attempt++) {
        try { ownership = await send({type:'dl-owned?',url:location.href}); } catch (_) { return; }
        if (ownership?.owned) break;
        await new Promise(resolve => setTimeout(resolve, 100));
    }
    if (!ownership?.owned) return;
    const validMirror = value => {
        try {
            const url = new URL(value, location.href);
            return ['http:','https:'].includes(url.protocol) && url.hostname !== 'f95zone.to' && !url.hostname.endsWith('.f95zone.to') ? url.href : '';
        } catch (_) { return ''; }
    };
    function check() {
        const handoff = document.querySelector('[data-xf-init~="f95dl-go"][data-url]');
        if (!handoff) return;
        observer.disconnect();
        const url = validMirror(handoff.getAttribute('data-url'));
        if (!url) {
            void send({type:'dl-result',ok:false,error:'invalid mirror URL'}).catch(()=>{});
            return;
        }
        const {hostname, origin} = new URL(url);
        if (['bzzhr.to','www.bzzhr.to','buzzheavier.com','www.buzzheavier.com'].includes(hostname)) {
            if (!ownership.buzzAllowed?.includes(`${origin}/*`)) {
                void send({type:'dl-result',ok:true,url,host:'buzzheavier',needs_permission:'buzzheavier'}).catch(()=>{});
            }
        } else {
            void send({type:'dl-result',ok:true,url,host:ownership.host}).catch(()=>{});
        }
    }
    const observer = new MutationObserver(check);
    observer.observe(document, {subtree:true,childList:true,attributes:true});
    check();
})();
