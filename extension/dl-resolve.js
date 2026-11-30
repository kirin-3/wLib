// SPDX-License-Identifier: GPL-3.0-or-later
// Only tabs claimed by the background resolver may interact with this page.
(async () => {
    const now = () => performance.now();
    const scriptStart = now();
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
    // F95's page script puts its check code in the form this long after it starts.
    const CODE_DELAY_MS = 2100;
    // F95 holds its own send until data-wait seconds plus this margin have passed.
    const PAGE_WAIT_MARGIN_MS = 300;
    // Our own margin on top, for clock and server rounding.
    const SEND_MARGIN_MS = 300;
    // A page still in the tab this long after its wait ends goes to the user.
    const NEEDS_USER_AFTER_MS = 10000;
    let reported = false, needsUser = false, sent = false, sendScheduled = false;
    let readyAt = null, codeAt = null, deadline = null, deadlineTimer = null;
    const reportUser = () => {
        if (needsUser || reported) return;
        needsUser = true;
        clearTimeout(deadlineTimer);
        void send({type:'dl-progress',stage:'needs_user'}).catch(()=>{});
    };
    const validMirror = value => {
        try {
            const url = new URL(value, location.href);
            return ['http:','https:'].includes(url.protocol) && url.hostname !== 'f95zone.to' && !url.hostname.endsWith('.f95zone.to') ? url.href : '';
        } catch (_) { return ''; }
    };
    const pageElement = () => document.querySelector('[data-xf-init~="f95dl-page"]');
    // Read data-wait like F95's own script does; zero, negative or unreadable means no wait.
    const pageWaitMs = () => {
        const wait = Number.parseInt(pageElement()?.getAttribute('data-wait') ?? '', 10);
        return wait > 0 ? wait * 1000 : 0;
    };
    const challengeShown = () => !!document.querySelector('iframe[src*="captcha"], .g-recaptcha, .h-captcha, .cf-turnstile, #challenge-form, form[action*="/login"]');
    // The earliest time that is never before the page script's own start:
    // the page script starts before load, and fills its code CODE_DELAY_MS after it starts.
    const anchor = () => {
        if (readyAt === null) return null;
        return codeAt === null ? readyAt : Math.max(readyAt, codeAt - CODE_DELAY_MS);
    };
    // A form send is not progress: only a hand-off or a new page load stops this deadline.
    const armDeadline = () => {
        if (reported || needsUser) return;
        const wait = pageWaitMs();
        const next = Math.max(scriptStart, anchor() ?? scriptStart) + (wait > 0 ? wait + PAGE_WAIT_MARGIN_MS : 0) + NEEDS_USER_AFTER_MS;
        if (next === deadline) return;
        deadline = next;
        clearTimeout(deadlineTimer);
        deadlineTimer = setTimeout(() => { if (!reported) reportUser(); }, Math.max(0, deadline - now()));
    };
    // Send F95's own form with the browser's native submit, which is the same
    // call as the page's automatic send. It fires no submit event, so the page's
    // visible-tab and real-click checks do not refuse it in the minimized window.
    // The page's script fills every field; this sends what the form holds.
    const sendForm = () => {
        check();
        if (reported || needsUser || sent || challengeShown()) return;
        const button = document.querySelector('.js-f95dlContinue');
        const form = button?.form;
        if (!button?.isConnected || !form?.isConnected) { reportUser(); return; }
        sent = true;
        try {
            const presses = Number(sessionStorage.getItem('wlibDlPresses')) || 0;
            sessionStorage.setItem('wlibDlPresses', String(presses + 1));
        } catch (_) {}
        HTMLFormElement.prototype.submit.call(form);
    };
    const scheduleSend = () => {
        const start = anchor();
        if (sendScheduled || start === null) return;
        sendScheduled = true;
        // F95 answering the send with the same page again means its check failed:
        // after two sends in this tab, hand the page to the user instead of looping.
        let presses = 0;
        try { presses = Number(sessionStorage.getItem('wlibDlPresses')) || 0; } catch (_) {}
        if (presses >= 2) { reportUser(); return; }
        const wait = pageWaitMs();
        const sendAt = start + (wait > 0 ? wait + PAGE_WAIT_MARGIN_MS + SEND_MARGIN_MS : 0);
        setTimeout(sendForm, Math.max(0, sendAt - now()));
    };
    function check() {
        if (reported) return;
        const handoff = document.querySelector('[data-xf-init~="f95dl-go"][data-url]');
        if (handoff) {
            reported = true;
            clearTimeout(deadlineTimer);
            const url = validMirror(handoff.getAttribute('data-url'));
            if (!url) { void send({type:'dl-result',ok:false,error:'invalid mirror URL'}).catch(()=>{}); return; }
            const hostname = new URL(url).hostname;
            if (['bzzhr.to','www.bzzhr.to','buzzheavier.com','www.buzzheavier.com'].includes(hostname)) {
                if (!ownership.buzzAllowed?.includes(`${new URL(url).origin}/*`)) void send({type:'dl-result',ok:true,url,host:'buzzheavier',needs_permission:'buzzheavier'}).catch(()=>{});
            } else {
                void send({type:'dl-result',ok:true,url,host:ownership.host}).catch(()=>{});
            }
            return;
        }
        if (challengeShown()) reportUser();
        // Send only after F95's own script has run its check: the page has
        // loaded and, when it carries a check code, the code is in the form.
        // Sending earlier submits an empty check and F95 serves the page again.
        if (readyAt === null && document.readyState === 'complete') readyAt = now();
        const code = document.querySelector('.js-f95dlCode');
        const needsCode = !!pageElement()?.getAttribute('data-code');
        if (needsCode && codeAt === null && code?.value) codeAt = now();
        armDeadline();
        if (readyAt === null || (needsCode && codeAt === null) || needsUser) return;
        scheduleSend();
    }
    const observer = new MutationObserver(check);
    observer.observe(document, {subtree:true,childList:true,attributes:true});
    // The check code arrives as an input value, which no observer reports.
    const poll = setInterval(() => { if (reported) clearInterval(poll); else check(); }, 250);
    check();
})();
