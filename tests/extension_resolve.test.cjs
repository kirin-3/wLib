// SPDX-License-Identifier: GPL-3.0-or-later
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const assert = require('node:assert/strict');
const source = name => readFileSync(join(__dirname,'../extension',name),'utf8');
const flush = () => new Promise(resolve=>setImmediate(resolve));

// Fake clock: timers run in time order only when a test moves the clock.
function fakeClock() {
    let time = 0, seq = 0;
    const timers = new Map();
    const add = (fn, ms, every) => { const id = ++seq; timers.set(id, {fn, at:time + Math.max(0, Number(ms) || 0), every}); return id; };
    const clear = id => { timers.delete(id); };
    return {
        now:() => time,
        setTimeout:(fn, ms) => add(fn, ms, 0),
        setInterval:(fn, ms) => add(fn, ms, ms),
        clear,
        async advance(to) {
            for (;;) {
                let next;
                for (const [id, timer] of timers) if (timer.at <= to && (!next || timer.at < next[1].at)) next = [id, timer];
                if (!next) break;
                const [id, timer] = next;
                time = timer.at;
                if (timer.every) timer.at += timer.every; else timers.delete(id);
                timer.fn();
                await flush();
            }
            time = to;
        },
    };
}

async function runResolve({owned = true, handoff = '', buzzAllowed = []} = {}) {
    const clock = fakeClock();
    const sent = [], actions = [];
    let notifyMutation;
    const form = {
        isConnected:true,
        submit() { actions.push('submit'); },
        requestSubmit() { actions.push('requestSubmit'); },
    };
    const button = {isConnected:true, form, click() { actions.push('click'); }};
    const page = {getAttribute:name => ({'data-code':'cFAKE','data-wait':'5'})[name] ?? null};
    const document = {
        readyState:'complete',
        querySelector(selector) {
            if (selector === '[data-xf-init~="f95dl-go"][data-url]') return handoff ? {getAttribute:() => handoff} : null;
            if (selector === '[data-xf-init~="f95dl-page"]') return page;
            if (selector === '.js-f95dlCode') return {value:'filled'};
            if (selector === '.js-f95dlContinue') return button;
            return null;
        },
    };
    class HTMLFormElement {}
    HTMLFormElement.prototype.submit = form.submit;
    class Observer {
        constructor(check) { notifyMutation = check; }
        observe() {}
        disconnect() { notifyMutation = undefined; }
    }
    vm.runInNewContext(source('dl-resolve.js'), {
        document, URL, location:{href:'https://f95zone.to/dl/1/?x'}, MutationObserver:Observer, HTMLFormElement,
        performance:{now:clock.now}, setTimeout:clock.setTimeout, clearTimeout:clock.clear,
        setInterval:clock.setInterval, clearInterval:clock.clear,
        chrome:{runtime:{sendMessage:async message => {
            sent.push({...message});
            return message.type === 'dl-owned?' ? {owned, host:'mega', buzzAllowed} : {};
        }}},
    });
    await flush();
    return {clock, sent, actions, handOff(url) { handoff = url; notifyMutation?.(); }};
}

test('owned F95 page waits for the user and reports the hand-off once, including its fragment', async () => {
    const run = await runResolve();
    await run.clock.advance(30000);
    assert.deepEqual(run.actions, []);
    assert.deepEqual(run.sent.map(m => m.type), ['dl-owned?']);
    run.handOff('https://mega.nz/file/id#key');
    run.handOff('https://mega.nz/file/duplicate#key');
    assert.deepEqual(run.sent.filter(m => m.type === 'dl-result'), [
        {type:'dl-result', ok:true, url:'https://mega.nz/file/id#key', host:'mega'},
    ]);
    assert.deepEqual(run.actions, []);
});

test('only owned tabs report hand-offs and an F95 URL is rejected', async () => {
    const unowned = await runResolve({owned:false, handoff:'https://mega.nz/file/id#key'});
    await unowned.clock.advance(30000);
    assert.equal(unowned.sent.some(m => m.type === 'dl-result'), false);
    const invalid = await runResolve({handoff:'https://f95zone.to/threads/1/'});
    assert.equal(invalid.sent.find(m => m.type === 'dl-result').ok, false);
});

test('a Buzzheavier hand-off reports missing permission and otherwise leaves the share page to its script', async () => {
    const handoff = 'https://buzzheavier.com/file';
    const missing = await runResolve({handoff});
    assert.equal(missing.sent.find(m => m.type === 'dl-result').needs_permission, 'buzzheavier');
    const allowed = await runResolve({handoff, buzzAllowed:['https://buzzheavier.com/*']});
    assert.equal(allowed.sent.some(m => m.type === 'dl-result'), false);
});

test('resolver rejects other URLs, owns only its tab, and closes once', async () => {
    const messages = [], removed = [], created = [], listeners = [];
    const chrome = {
        runtime:{onMessage:{addListener(fn){listeners.push(fn);}}},
        permissions:{contains:async()=>false},
        windows:{create:async options=>{created.push(options);return {id:7,tabs:[{id:9}]};},update:async()=>{},remove:async id=>{removed.push(id);},onRemoved:{addListener(){}}},
    };
    const context = vm.createContext({chrome,console,URL,AbortController,setTimeout,clearTimeout});
    vm.runInContext(source('background.js'),context);
    vm.runInContext('bridgeSocket = {readyState:1,send: value => output.push(JSON.parse(value))}',Object.assign(context,{output:messages}));
    await vm.runInContext('bridgeHandleResolve({id:"bad",url:"https://evil.test/dl/1/?x",host:"mega"})',context);
    assert.equal(created.length,0);
    await vm.runInContext('bridgeHandleResolve({id:"one",url:"https://f95zone.to/dl/1/?u=fake",host:"mega"})',context);
    assert.equal(created.length,1);
    let reply;
    listeners[0]({type:'dl-owned?'},{tab:{id:8}},value=>reply=value);
    assert.equal(reply.owned,false);
    listeners[0]({type:'dl-owned?'},{tab:{id:9}},value=>reply=value);
    assert.equal(reply.owned,true);
    listeners[0]({type:'dl-result',ok:true,url:'https://mega.nz/file/a#key'},{tab:{id:9}},()=>{});
    listeners[0]({type:'dl-result',ok:true,url:'https://mega.nz/file/a#key'},{tab:{id:9}},()=>{});
    assert.equal(messages.filter(m=>m.id==='one' && m.type==='resolve_result').length,1);
    assert.deepEqual(removed,[7]);
    assert.equal(messages.at(-1).url,'https://mega.nz/file/a#key');
});

test('F95 resolve tries focused window options and gives the user five minutes immediately', async () => {
    const clock = fakeClock();
    const messages = [], created = [], focused = [], removed = [];
    const chrome = {
        runtime:{onMessage:{addListener(){}}},
        permissions:{contains:async()=>false},
        windows:{
            create:async options=>{
                created.push({...options});
                if (created.length < 3) throw new Error('unsupported options');
                return {id:7,tabs:[{id:9}]};
            },
            update:async (id, options)=>focused.push([id,{...options}]),
            remove:async id=>removed.push(id),
        },
    };
    const url = 'https://f95zone.to/dl/1/?u=fake';
    const context = vm.createContext({chrome,console,URL,AbortController,output:messages,url,
        setTimeout:clock.setTimeout,clearTimeout:clock.clear});
    vm.runInContext(source('background.js'), context);
    await vm.runInContext(`
        bridgeSocket = {readyState:1,send:value=>output.push(JSON.parse(value))};
        bridgeHandleResolve({id:'f95',url,host:'mega'});
    `, context);
    assert.deepEqual(created, [{url,state:'normal',focused:true},{url,focused:true},{url}]);
    assert.deepEqual(focused, [[7,{focused:true,drawAttention:true}]]);
    assert.deepEqual(messages.map(m=>({...m})), [{type:'resolve_progress',id:'f95',stage:'needs_user'}]);
    await clock.advance(299999);
    assert.deepEqual(removed, []);
    await clock.advance(300000);
    assert.deepEqual(removed, [7]);
    assert.equal(messages.at(-1).error, 'timed out');
});

function keptDownloadBackground(storage = new Map()) {
    const messages = [], created = [], focused = [], removed = [], alarms = new Map();
    let onAlarm, onRemoved;
    const chrome = {
        runtime:{onMessage:{addListener(){}}},
        storage:{session:{
            get:async keys=>Object.fromEntries(keys.map(key=>[key,storage.get(key)])),
            set:async values=>{for (const [key,value] of Object.entries(values)) storage.set(key, structuredClone(value));},
            remove:async key=>storage.delete(key),
        }},
        alarms:{
            create:async (name, options)=>alarms.set(name, {...options}),
            clear:async name=>alarms.delete(name),
            onAlarm:{addListener(fn){onAlarm=fn;}},
        },
        windows:{
            create:async options=>{created.push({...options});return {id:7,tabs:[{id:9}]};},
            update:async (id, options)=>focused.push([id,{...options}]),
            remove:async id=>removed.push(id),
            onRemoved:{addListener(fn){onRemoved=fn;}},
        },
    };
    const context = vm.createContext({chrome,console,URL,AbortController,setTimeout,clearTimeout,
        output:raw=>messages.push(JSON.parse(raw))});
    const run = code => vm.runInContext(code, context);
    run(source('background.js'));
    run('bridgeSocket = {readyState:1,send:output}');
    return {run, messages, created, focused, removed, alarms, onAlarm, onRemoved,
        open(url) { return run(`bridgeHandleOpenDownload({id:'kept',url:${JSON.stringify(url)}})`); },
        close() { return run("queueKeptDownload(() => closeKeptDownload('kept'))"); }};
}

test('web download links open as kept windows, unsafe links are refused, and an alarm closes them after 30 minutes', async () => {
    const browser = keptDownloadBackground();
    await browser.open('file:///tmp/archive.zip');
    await browser.open('javascript:alert(1)');
    await browser.open('https://user:pass@example.com/file.zip');
    await browser.open('https://user@example.com/file.zip');
    assert.deepEqual(browser.created, []);
    assert.equal(browser.messages.length, 4);
    assert.ok(browser.messages.every(m=>m.type === 'open_download_result' && !m.ok));
    const url = 'https://f95zone.to/dl/1/?u=fake';
    const before = Date.now();
    await browser.open(url);
    assert.deepEqual(browser.created, [{url,state:'normal',focused:true}]);
    assert.deepEqual(browser.focused, [[7,{focused:true,drawAttention:true}]]);
    assert.deepEqual(browser.messages.at(-1), {type:'open_download_result',id:'kept',ok:true});
    const alarm = 'wlib-dl-close:kept';
    const {when} = browser.alarms.get(alarm);
    assert.ok(when >= before + 1800000 && when <= Date.now() + 1800000);
    assert.deepEqual(browser.removed, []);
    browser.onAlarm({name:alarm});
    await browser.run('keptDownloadWork');
    assert.deepEqual(browser.removed, [7]);
    assert.equal(browser.alarms.has(alarm), false);
});

test('a LewdCorner link opens a kept window and starts no LC resolve', async () => {
    const browser = keptDownloadBackground();
    const lcUrl = 'https://lewdcorner.com/masked/out?t=fake';
    await browser.open(lcUrl);
    assert.deepEqual(browser.created, [{url:lcUrl,state:'normal',focused:true}]);
    assert.deepEqual(browser.focused, [[7,{focused:true,drawAttention:true}]]);
    assert.deepEqual(browser.messages.at(-1), {type:'open_download_result',id:'kept',ok:true});
    assert.equal(browser.run('resolveWindows.size'), 0);
    // A redirect from the kept LewdCorner window or its service worker must not trigger a resolve.
    browser.run(`
        onLcRedirect({tabId:9, type:'main_frame', url:${JSON.stringify(lcUrl)}, redirectUrl:'https://gofile.io/d/abc'});
        onLcWorkerRedirect({tabId:-1, type:'xmlhttprequest', initiator:'https://lewdcorner.com', url:${JSON.stringify(lcUrl)}, redirectUrl:'https://gofile.io/d/abc'});
    `);
    assert.equal(browser.messages.some(m => m.type === 'resolve_result' || m.type === 'resolve_progress'), false);
    assert.deepEqual(browser.removed, []);
});

test('close only removes a kept window that the user has not already closed', async () => {
    const browser = keptDownloadBackground();
    const url = 'https://f95zone.to/dl/1/?u=fake';
    await browser.open(url);
    await browser.close();
    await browser.open(url);
    browser.onRemoved(7);
    await browser.close();
    assert.deepEqual(browser.removed, [7]);
    assert.equal(browser.alarms.has('wlib-dl-close:kept'), false);
});

test('kept windows and their original expiry survive a worker restart outside resolve ownership', async () => {
    const storage = new Map();
    const first = keptDownloadBackground(storage);
    const url = 'https://f95zone.to/dl/1/?u=fake';
    await first.open(url);
    storage.set('wlibResolveWindows', [{windowId:7},{windowId:10}]);
    const restarted = keptDownloadBackground(storage);
    await restarted.run('resolveRecovery');
    assert.deepEqual(restarted.removed, [10]);
    assert.deepEqual(restarted.alarms.get('wlib-dl-close:kept'), first.alarms.get('wlib-dl-close:kept'));
    assert.equal(restarted.run(`
        resolveSpawnedTabs.add(9);
        resolveWindows.set(11,{url:${JSON.stringify(url)},windowId:8,tabId:11});
        resolveEntryFor({tab:{id:9,windowId:7}},${JSON.stringify(url)})
    `), null);
    restarted.onAlarm({name:'wlib-dl-close:kept'});
    await restarted.run('keptDownloadWork');
    assert.deepEqual(restarted.removed, [10,7]);
});


test('manifest keeps existing required permissions and registers resolver at document start', () => {
    const manifest = JSON.parse(source('manifest.json'));
    assert.deepEqual(manifest.host_permissions,['http://localhost:8183/*','https://f95zone.to/*']);
    for (const permission of ['tabs','cookies','downloads','webNavigation']) assert.ok(!manifest.permissions.includes(permission));
    assert.ok(manifest.content_scripts.some(script=>script.matches.includes('https://f95zone.to/dl/*') && script.run_at==='document_start'));
});


test('Buzzheavier makes the page download request and reports its redirect', async () => {
    const sent = [], requests = [];
    const document = {querySelector:()=>({getAttribute:()=>'/abc/download?t=fake'})};
    class Observer {observe(){}}
    vm.runInNewContext(source('bzzhr-resolve.js'),{document,URL,location:{href:'https://buzzheavier.com/abc',origin:'https://buzzheavier.com'},MutationObserver:Observer,
        fetch:async (url,options)=>{requests.push({url,options});return {headers:{get:()=> 'https://files.buzzheavier.com/game.zip'}};},
        chrome:{runtime:{sendMessage:async message=>{sent.push(message);return {owned:true};}}}});
    await flush(); await flush();
    assert.equal(requests[0].options.headers['HX-Request'],'true');
    assert.equal(sent.find(m=>m.type==='dl-result').url,'https://files.buzzheavier.com/game.zip');
});

test('a tab that loaded the requested URL is claimed even if the window reported another tab', async () => {
    const messages = [], removedTabs = [], removedWindows = [], listeners = [];
    let tabCreated;
    const chrome = {
        runtime:{onMessage:{addListener(fn){listeners.push(fn);}}},
        permissions:{contains:async()=>false},
        tabs:{remove:async id=>{removedTabs.push(id);},update:async()=>{},onRemoved:{addListener(){}},onCreated:{addListener(fn){tabCreated=fn;}}},
        // Zen opens the URL in extra tabs of the user's window as it creates ours.
        windows:{create:async()=>{for (const id of [9,21,22,23]) tabCreated?.({id,windowId:id === 9 ? 7 : 3}); return {id:7,state:'minimized',tabs:[{id:9}]};},
            update:async()=>{},remove:async id=>{removedWindows.push(id);},onRemoved:{addListener(){}}},
    };
    const context = vm.createContext({chrome,console,URL,AbortController,setTimeout,clearTimeout});
    vm.runInContext(source('background.js'),context);
    vm.runInContext('bridgeSocket = {readyState:1,send: value => output.push(JSON.parse(value))}',Object.assign(context,{output:messages}));
    const url = 'https://f95zone.to/dl/1/?u=fake&k=a&r=1&t=b';
    await vm.runInContext(`bridgeHandleResolve({id:"zen",url:${JSON.stringify(url)},host:"pixeldrain"})`,context);
    let reply;
    listeners[0]({type:'dl-owned?',url:'https://f95zone.to/dl/1/?u=other'},{tab:{id:20,windowId:3}},value=>reply=value);
    assert.equal(reply.owned,false);
    listeners[0]({type:'dl-owned?',url},{tab:{id:21,windowId:3}},value=>reply=value);
    assert.equal(reply.owned,true);
    listeners[0]({type:'dl-owned?',url},{tab:{id:22,windowId:3}},value=>reply=value);
    assert.equal(reply.owned,false, 'a claimed request is not handed to a second tab');
    listeners[0]({type:'dl-result',ok:true,url:'https://pixeldrain.com/u/abc'},{tab:{id:21,windowId:3}},()=>{});
    assert.equal(messages.at(-1).url,'https://pixeldrain.com/u/abc');
    assert.deepEqual([...new Set(removedTabs)].sort(),[21,22], 'the working tab and the duplicate are both closed');
    assert.ok(removedTabs.indexOf(22) < removedTabs.indexOf(21), 'the duplicate is closed as soon as it shows up');
    assert.deepEqual(removedWindows,[7]);
    listeners[0]({type:'dl-owned?',url},{tab:{id:23,windowId:3}},value=>reply=value);
    assert.equal(reply.owned,false);
    assert.ok(removedTabs.includes(23), 'a copy that loads after the request ended is closed too');
    tabCreated?.({id:24,windowId:3});
    for (const tabId of [24,3]) {
        listeners[0]({type:'dl-owned?',url},{tab:{id:tabId,windowId:3}},value=>reply=value);
        assert.equal(reply.owned,false);
        assert.ok(!removedTabs.includes(tabId), 'a tab the user opens or navigates after the request ended stays open');
    }
});

const lcMasked = 'https://lewdcorner.com/masked/out?t=fake&r=fake';

function lcResolveBrowser({permission = true, buzzAllowed = false, spawnedTabs = [9], onWindowCreate} = {}) {
    const clock = fakeClock();
    const messages = [], created = [], removed = [], navigations = [], windowUpdates = [], closedTabs = [];
    let redirect, ownedMessage, redirectFilter, tabCreated, headers, headersFilter, headersSpec;
    const chrome = {
        runtime:{onMessage:{addListener(fn){ownedMessage = fn;}}},
        permissions:{contains:async ({origins}) => {
            if (!origins) return permission;
            return origins[0] === 'https://lewdcorner.com/*' || (buzzAllowed && origins[0] === 'https://bzzhr.to/*');
        }},
        webRequest:{onBeforeRedirect:{addListener(fn, filter){
            redirect = fn;
            redirectFilter = filter;
        }}, onHeadersReceived:{addListener(fn, filter, spec){
            headers = fn;
            headersFilter = filter;
            headersSpec = spec;
        }}},
        tabs:{update:async (...args)=>{navigations.push(args);},remove:async id=>{closedTabs.push(id);},
            onCreated:{addListener(fn){tabCreated = fn;}}},
        windows:{create:async options=>{
            created.push({...options});
            // The browser creates the window's tabs before create() returns.
            for (const id of spawnedTabs) tabCreated?.({id,windowId:7});
            onWindowCreate?.(sendRedirect, sendHeaders);
            return {id:7,state:'minimized',tabs:[{id:9}]};
        },
            remove:async id=>{removed.push(id);},update:async (...args)=>{windowUpdates.push(args);}},
    };
    const sendRedirect = details=>redirect({tabId:9,type:'main_frame',url:lcMasked,...details});
    // A completed request as Firefox reports the worker's redirect: no onBeforeRedirect.
    const sendHeaders = ({location, ...details} = {})=>headers({
        tabId:-1,type:'xmlhttprequest',url:lcMasked,statusCode:303,
        responseHeaders:location === undefined ? [] : [{name:'Location',value:location}],...details,
    });
    const socket = {readyState:1,send:value=>messages.push(JSON.parse(value))};
    const context = vm.createContext({chrome,console,URL,AbortController,setTimeout:clock.setTimeout,clearTimeout:clock.clear,socket});
    vm.runInContext(source('background.js'), context);
    vm.runInContext('bridgeSocket = socket', context);
    return {
        clock, messages, created, removed, navigations, windowUpdates, closedTabs, redirectFilter, ownedMessage,
        headersFilter, headersSpec,
        redirect:sendRedirect,
        headers:sendHeaders,
        allowDownloads:()=>{permission = true;},
        run:(url = lcMasked, host = 'mega')=>vm.runInContext(`bridgeHandleResolve(${JSON.stringify({id:'lc',url,host})})`, context),
        entry:(tabId = 9)=>vm.runInContext(`resolveWindows.get(${tabId})`, context),
        earlyRedirects:()=>vm.runInContext('lcEarlyRedirects.size', context),
    };
}

test('LC resolve accepts only masked links with permission and captures a redirect in its own tab', async () => {
    const {messages, created, removed, redirect, redirectFilter, ownedMessage, allowDownloads, run} = lcResolveBrowser({permission:false});
    assert.deepEqual([...redirectFilter.urls], ['https://lewdcorner.com/masked/out*', 'https://lewdcorner.com/masked/continue*']);
    assert.deepEqual([...redirectFilter.types], ['main_frame', 'xmlhttprequest', 'other']);
    await run('https://lewdcorner.com/proxy.php?link=fake');
    await run(lcMasked + '#fragment');
    await run();
    assert.deepEqual(created, []);
    assert.match(messages.at(-1).error, /Turn on LewdCorner downloads/);
    allowDownloads();
    await run();
    assert.deepEqual(created, [{url:lcMasked,state:'minimized',focused:false}]);
    assert.deepEqual({...messages.at(-1)}, {type:'resolve_progress',id:'lc',stage:'opened'});
    let ownership;
    ownedMessage({type:'dl-owned?',url:lcMasked}, {tab:{id:12,windowId:5},frameId:0}, reply=>ownership=reply);
    assert.equal(ownership.owned, false);
    const event = {tabId:9,type:'main_frame',url:'https://lewdcorner.com/masked/continue',redirectUrl:'https://mega.nz/file/abc#key'};
    for (const changes of [
        {tabId:12}, {type:'sub_frame'}, {url:event.url + 'other'}, {redirectUrl:'javascript:alert(0)'},
        {redirectUrl:'https://www.lewdcorner.com/masked/out?t=fake'},
    ]) redirect({...event,...changes});
    assert.deepEqual(removed, []);
    redirect(event);
    assert.deepEqual(removed, [7]);
    assert.equal(messages.at(-1).url, event.redirectUrl);
});

test('LC masked out ignores redirects within LC and redirects from an unrelated tab', async () => {
    const {run, redirect, messages, removed} = lcResolveBrowser();
    await run();
    redirect({redirectUrl:'https://lewdcorner.com/login/'});
    redirect({redirectUrl:'https://www.lewdcorner.com/masked/out?t=fake'});
    redirect({tabId:12,redirectUrl:'https://pixeldrain.com/u/abc'});
    assert.deepEqual(messages, [{type:'resolve_progress',id:'lc',stage:'opened'}]);
    assert.deepEqual(removed, []);
});

for (const chained of [false, true]) {
    test(`LC reports the mirror once ${chained ? 'via masked continue' : 'directly from masked out'}`, async () => {
        const {run, redirect, messages, removed, windowUpdates} = lcResolveBrowser();
        const continueUrl = 'https://lewdcorner.com/masked/continue';
        const mirror = 'https://pixeldrain.com/u/abc';
        await run(lcMasked, 'pixeldrain');
        if (chained) {
            redirect({redirectUrl:continueUrl});
            assert.deepEqual(messages, [{type:'resolve_progress',id:'lc',stage:'opened'}]);
        }
        const handoff = {url:chained ? continueUrl : lcMasked,redirectUrl:mirror};
        redirect(handoff);
        redirect(handoff);
        assert.deepEqual(messages, [
            {type:'resolve_progress',id:'lc',stage:'opened'},
            {type:'resolve_result',id:'lc',ok:true,url:mirror,host:'pixeldrain'},
        ]);
        assert.deepEqual(windowUpdates, []);
        assert.deepEqual(removed, [7]);
    });
}

test('LC masked out hands Buzzheavier redirects to the same tab or asks for permission', async () => {
    const redirectUrl = 'https://bzzhr.to/fixture';
    const allowed = lcResolveBrowser({buzzAllowed:true});
    await allowed.run();
    allowed.redirect({redirectUrl});
    assert.equal(allowed.entry().lcHandoff, true);
    assert.equal(allowed.entry().url, redirectUrl);
    assert.equal(allowed.entry().host, 'buzzheavier');
    assert.deepEqual(allowed.messages, [{type:'resolve_progress',id:'lc',stage:'opened'}]);
    assert.deepEqual(allowed.navigations, []);
    assert.deepEqual(allowed.removed, []);

    const denied = lcResolveBrowser();
    await denied.run();
    denied.redirect({redirectUrl});
    assert.deepEqual(denied.messages.at(-1), {
        type:'resolve_result',id:'lc',ok:true,url:redirectUrl,host:'buzzheavier',needs_permission:'buzzheavier',
    });
    assert.deepEqual(denied.navigations, []);
    assert.deepEqual(denied.removed, [7]);
});

test('LC takes a masked out redirect that arrives before the resolve records its tab', async () => {
    const mirror = 'https://pixeldrain.com/u/abc';
    const {run, messages, removed, closedTabs, earlyRedirects} = lcResolveBrowser({
        onWindowCreate:redirect=>redirect({redirectUrl:mirror}),
    });
    await run(lcMasked, 'pixeldrain');
    assert.deepEqual(messages, [
        {type:'resolve_progress',id:'lc',stage:'opened'},
        {type:'resolve_result',id:'lc',ok:true,url:mirror,host:'pixeldrain'},
    ]);
    assert.deepEqual(removed, [7]);
    assert.deepEqual(closedTabs, []);
    assert.equal(earlyRedirects(), 0);
});

test('LC takes a masked out redirect from another tab the browser created for the window', async () => {
    const mirror = 'https://pixeldrain.com/u/abc';
    const {run, redirect, messages, removed, closedTabs} = lcResolveBrowser({spawnedTabs:[9, 11]});
    await run(lcMasked, 'pixeldrain');
    redirect({tabId:11,url:'https://lewdcorner.com/masked/out?t=other&r=fake',redirectUrl:mirror});
    redirect({tabId:11,redirectUrl:'https://lewdcorner.com/login/'});
    assert.equal(messages.length, 1);
    redirect({tabId:11,redirectUrl:mirror});
    assert.deepEqual(messages.at(-1), {type:'resolve_result',id:'lc',ok:true,url:mirror,host:'pixeldrain'});
    assert.deepEqual(closedTabs, [11]);
    assert.deepEqual(removed, [7]);
});

test('LC reloads an early Buzzheavier redirect in the adopted tab so its page can claim it', async () => {
    const redirectUrl = 'https://bzzhr.to/fixture';
    const {run, entry, messages, navigations, removed} = lcResolveBrowser({
        buzzAllowed:true, spawnedTabs:[9, 11],
        onWindowCreate:redirect=>redirect({tabId:11,redirectUrl}),
    });
    await run();
    assert.equal(entry(9), undefined);
    assert.equal(entry(11).lcHandoff, true);
    assert.equal(entry(11).url, redirectUrl);
    assert.deepEqual(navigations.map(([tabId, change])=>[tabId, {...change}]), [[11, {url:redirectUrl}]]);
    assert.deepEqual(messages, [{type:'resolve_progress',id:'lc',stage:'opened'}]);
    assert.deepEqual(removed, []);
});

// LC's service worker answers the page load with fetch(): the redirect has no tab.
const lcWorker = {tabId:-1,type:'xmlhttprequest',initiator:'https://lewdcorner.com'};

test('LC takes a masked out redirect from its service worker by the exact masked URL', async () => {
    const mirror = 'https://pixeldrain.com/u/abc';
    const {run, redirect, messages, removed, closedTabs} = lcResolveBrowser();
    await run(lcMasked, 'pixeldrain');
    for (const changes of [
        {initiator:'https://evil.example'}, {initiator:'https://www.lewdcorner.com'}, {initiator:undefined},
        {tabId:12}, {type:'script'}, {url:'https://lewdcorner.com/masked/out?t=other&r=fake'},
        {url:'https://lewdcorner.com/masked/continue'}, {redirectUrl:'https://lewdcorner.com/login/'},
    ]) redirect({...lcWorker,redirectUrl:mirror,...changes});
    assert.deepEqual(messages, [{type:'resolve_progress',id:'lc',stage:'opened'}]);
    redirect({...lcWorker,redirectUrl:mirror});
    redirect({...lcWorker,redirectUrl:mirror});
    assert.deepEqual(messages, [
        {type:'resolve_progress',id:'lc',stage:'opened'},
        {type:'resolve_result',id:'lc',ok:true,url:mirror,host:'pixeldrain'},
    ]);
    assert.deepEqual(closedTabs, []);
    assert.deepEqual(removed, [7]);
});

test('LC takes a service worker redirect in Firefox, where originUrl names the LC page', async () => {
    const mirror = 'https://pixeldrain.com/u/abc';
    const {run, redirect, messages} = lcResolveBrowser();
    await run(lcMasked, 'pixeldrain');
    redirect({tabId:-1,type:'xmlhttprequest',originUrl:'https://lewdcorner.com/threads/x.1/',redirectUrl:mirror});
    assert.deepEqual(messages.at(-1), {type:'resolve_result',id:'lc',ok:true,url:mirror,host:'pixeldrain'});
});

test('LC hands a service worker Buzzheavier redirect to the share page without a reload', async () => {
    const redirectUrl = 'https://bzzhr.to/fixture';
    const {run, redirect, entry, messages, navigations} = lcResolveBrowser({buzzAllowed:true});
    await run();
    redirect({...lcWorker,type:'other',redirectUrl});
    assert.equal(entry().lcHandoff, true);
    assert.equal(entry().url, redirectUrl);
    assert.deepEqual(navigations, []);
    assert.deepEqual(messages, [{type:'resolve_progress',id:'lc',stage:'opened'}]);
});

for (const buzz of [false, true]) {
    test(`LC takes an early service worker ${buzz ? 'Buzzheavier ' : ''}redirect when the resolve records its tab`, async () => {
        const redirectUrl = buzz ? 'https://bzzhr.to/fixture' : 'https://pixeldrain.com/u/abc';
        const {run, entry, messages, navigations, removed, earlyRedirects} = lcResolveBrowser({
            buzzAllowed:buzz,
            onWindowCreate:redirect=>redirect({...lcWorker,redirectUrl}),
        });
        await run(lcMasked, buzz ? 'buzzheavier' : 'pixeldrain');
        assert.equal(earlyRedirects(), 0);
        if (buzz) {
            assert.equal(entry(9).url, redirectUrl);
            assert.deepEqual(navigations.map(([tabId, change])=>[tabId, {...change}]), [[9, {url:redirectUrl}]]);
            assert.deepEqual(messages, [{type:'resolve_progress',id:'lc',stage:'opened'}]);
        } else {
            assert.deepEqual(messages.at(-1), {type:'resolve_result',id:'lc',ok:true,url:redirectUrl,host:'pixeldrain'});
            assert.deepEqual(removed, [7]);
        }
    });
}

// Firefox does not follow the worker's redirect (redirect: 'manual'): the 303
// only shows as a completed request with a Location header.
test('LC watches completed worker requests with their headers', () => {
    const {headersFilter, headersSpec} = lcResolveBrowser();
    assert.deepEqual([...headersFilter.urls], ['https://lewdcorner.com/masked/out*']);
    assert.deepEqual([...headersFilter.types], ['xmlhttprequest', 'other']);
    assert.deepEqual([...headersSpec], ['responseHeaders']);
});

test('LC takes a worker redirect that only shows as a 3xx with a Location header (Firefox)', async () => {
    const mirror = 'https://pixeldrain.com/u/abc';
    const firefox = {originUrl:'https://lewdcorner.com/service_worker.js'};
    const {run, headers, messages, removed} = lcResolveBrowser();
    await run(lcMasked, 'pixeldrain');
    for (const changes of [
        {statusCode:200}, {statusCode:404}, {location:undefined}, {location:''},
        {originUrl:'https://evil.example/sw.js'}, {originUrl:undefined}, {tabId:12}, {type:'main_frame'},
        {url:'https://lewdcorner.com/masked/out?t=other&r=fake'}, {location:'https://lewdcorner.com/login/'},
    ]) headers({...firefox,location:mirror,...changes});
    assert.deepEqual(messages, [{type:'resolve_progress',id:'lc',stage:'opened'}]);
    headers({...firefox,location:mirror});
    assert.deepEqual(messages, [
        {type:'resolve_progress',id:'lc',stage:'opened'},
        {type:'resolve_result',id:'lc',ok:true,url:mirror,host:'pixeldrain'},
    ]);
    assert.deepEqual(removed, [7]);
});

test('LC reads a relative Location against the masked URL', async () => {
    const {run, headers, messages} = lcResolveBrowser();
    await run(lcMasked, 'pixeldrain');
    headers({initiator:'https://lewdcorner.com',location:'//pixeldrain.com/u/abc'});
    assert.deepEqual(messages.at(-1), {type:'resolve_result',id:'lc',ok:true,url:'https://pixeldrain.com/u/abc',host:'pixeldrain'});
});

test('LC answers once when a browser reports the worker redirect twice (Chromium)', async () => {
    const mirror = 'https://pixeldrain.com/u/abc';
    const {run, redirect, headers, messages} = lcResolveBrowser();
    await run(lcMasked, 'pixeldrain');
    headers({...lcWorker,location:mirror});
    redirect({...lcWorker,redirectUrl:mirror});
    assert.deepEqual(messages.filter(message=>message.type === 'resolve_result'), [
        {type:'resolve_result',id:'lc',ok:true,url:mirror,host:'pixeldrain'},
    ]);
});

test('LC takes an early worker redirect from its headers when the resolve records its tab', async () => {
    const mirror = 'https://pixeldrain.com/u/abc';
    const {run, messages, earlyRedirects} = lcResolveBrowser({
        onWindowCreate:(_redirect, headers)=>headers({originUrl:'https://lewdcorner.com/service_worker.js',location:mirror}),
    });
    await run(lcMasked, 'pixeldrain');
    assert.equal(earlyRedirects(), 0);
    assert.deepEqual(messages.at(-1), {type:'resolve_result',id:'lc',ok:true,url:mirror,host:'pixeldrain'});
});

test('LC drops early redirects that no resolve takes', async () => {
    const {run, messages, earlyRedirects} = lcResolveBrowser({
        spawnedTabs:[9, 11],
        onWindowCreate:redirect=>redirect({tabId:11,url:'https://lewdcorner.com/masked/out?t=other&r=fake',redirectUrl:'https://pixeldrain.com/u/abc'}),
    });
    await run();
    assert.deepEqual(messages, [{type:'resolve_progress',id:'lc',stage:'opened'}]);
    assert.equal(earlyRedirects(), 0);
});

test('LC resolve times out and closes its minimized window at 30 seconds', async () => {
    const {clock, run, messages, removed, windowUpdates} = lcResolveBrowser();
    await run();
    await clock.advance(29999);
    const opened = {type:'resolve_progress',id:'lc',stage:'opened'};
    assert.deepEqual(messages, [opened]);
    assert.deepEqual(removed, []);
    await clock.advance(30000);
    assert.deepEqual(messages, [opened, {type:'resolve_result',id:'lc',ok:false,error:'timed out'}]);
    assert.deepEqual(removed, [7]);
    assert.deepEqual(windowUpdates, []);
});

const lcExitFixture = name => readFileSync(join(__dirname,`fixtures/lc_exit_${name}.html`),'utf8');

async function runLcExit(html) {
    const clock = fakeClock();
    const response = {value:''};
    const sent = [];
    let clickCount = 0, mutation, submit;
    const button = {disabled:false,click(){clickCount++;}};
    const exit = {
        get dataset() { return {captchaRequired:/data-captcha-required="([^"]+)"/.exec(html)?.[1]}; },
        querySelector(selector){
            if (selector === 'textarea[name="h-captcha-response"]' && html.includes('name="h-captcha-response"')) return response;
            if (selector === 'form[action="/masked/continue"] button[type="submit"]'
                && html.includes('action="/masked/continue"') && html.includes('type="submit"')) return button;
            return null;
        },
    };
    const selectorMatches = {
        '#challenge-form': () => html.includes('id="challenge-form"'),
        '.cf-turnstile': () => html.includes('class="cf-turnstile"'),
        '#cf-challenge-running': () => html.includes('id="cf-challenge-running"'),
        'form[action*="/login/login"] input[type="password"]': () => /<form[^>]+action="[^"]*\/login\/login[^"]*"[^>]*>(?:(?!<\/form>)[\s\S])*<input[^>]+type="password"/.test(html),
    };
    const document = {
        readyState:'complete',
        get title() { return /<title>(.*?)<\/title>/.exec(html)?.[1] ?? ''; },
        get scripts() { return Array.from(html.matchAll(/<script>([\s\S]*?)<\/script>/g), match => ({textContent:match[1]})); },
        querySelector(selector) {
            if (selector === '[data-lc-exit]') return html.includes('data-lc-exit') ? exit : null;
            return selector.split(',').some(part => selectorMatches[part.trim()]?.()) ? {} : null;
        },
        addEventListener:(_, listener)=>{submit=listener;},
    };
    class Observer {
        constructor(callback) { mutation = callback; }
        observe() {}
    }
    vm.runInNewContext(source('lc-exit-resolve.js'),{
        document,location:{href:lcMasked},MutationObserver:Observer,
        setTimeout:clock.setTimeout,clearTimeout:clock.clear,setInterval:clock.setInterval,clearInterval:clock.clear,
        chrome:{runtime:{sendMessage:async message=>{sent.push(message);return {owned:true,site:'lc'};}}},
    });
    await flush();
    return {
        clock, response, sent,
        clicks:()=>clickCount,
        userPrompts:()=>sent.filter(message=>message.type==='dl-progress' && message.stage==='needs_user').length,
        replacePage(page) { html = page; },
        mutate:()=>mutation(),
        submit:()=>submit({target:{matches:()=>true,querySelector:()=>response}}),
    };
}

test('LC exit waits for the user and presses Continue once per answer', async () => {
    const {clock, response, sent, clicks, userPrompts, submit} = await runLcExit(lcExitFixture('page'));
    assert.equal(userPrompts(), 1);
    await clock.advance(250);
    assert.equal(clicks(), 0);
    response.value = 'form-owned-fixture';
    await clock.advance(750);
    assert.equal(clicks(), 1);
    response.value = '';
    await clock.advance(1000);
    response.value = 'second-fixture';
    submit();
    await clock.advance(1250);
    assert.equal(clicks(), 1);
    assert.equal(sent.some(message=>JSON.stringify(message).includes('form-owned-fixture')), false);
});

for (const page of ['cloudflare', 'login', 'unknown']) {
    test(`LC exit handles the ${page} page after the ten-second grace period`, async () => {
        const {clock, userPrompts, mutate} = await runLcExit(lcExitFixture(page));
        await clock.advance(9999);
        assert.equal(userPrompts(), 0);
        await clock.advance(10000);
        const expectedPrompts = page === 'unknown' ? 0 : 1;
        assert.equal(userPrompts(), expectedPrompts);
        mutate();
        await clock.advance(30000);
        assert.equal(userPrompts(), expectedPrompts);
    });
}

test('LC exit detects a challenge added after the grace period on a mutation or a poll', async () => {
    for (const notify of [true, false]) {
        const {clock, userPrompts, replacePage, mutate} = await runLcExit(lcExitFixture('unknown'));
        await clock.advance(10001);
        assert.equal(userPrompts(), 0);
        replacePage(lcExitFixture('cloudflare').replace('<title>Just a moment...</title>', '').replace('<form id="challenge-form"></form>', ''));
        if (notify) mutate();
        else await clock.advance(10250);
        assert.equal(userPrompts(), 1);
    }
});

test('LC exit continues to hCaptcha after a Cloudflare challenge', async () => {
    const {clock, userPrompts, replacePage, mutate, response, clicks} = await runLcExit(lcExitFixture('cloudflare'));
    await clock.advance(10000);
    assert.equal(userPrompts(), 1);
    replacePage(lcExitFixture('page'));
    mutate();
    assert.equal(clicks(), 0);
    response.value = 'form-owned-fixture';
    await clock.advance(10500);
    assert.equal(clicks(), 1);
    assert.equal(userPrompts(), 1);
});

test('finishResolve includes navigator.userAgent only on successful results', () => {
    const messages = [];
    const chrome = {runtime:{onMessage:{addListener(){}}},windows:{remove:async()=>{}}};
    const ua = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/125.0.0.0 Safari/537.36';
    const context = vm.createContext({
        chrome, console, URL, AbortController, setTimeout, clearTimeout,
        navigator: {userAgent: ua}, output: messages,
    });
    vm.runInContext(source('background.js'), context);
    vm.runInContext(`
        bridgeSocket = {readyState:1, send: value => output.push(JSON.parse(value))};
        finishResolve(
            {id:'ok-1', url:'https://f95zone.to/dl/1/?x', site:'f95', tabId:9, windowId:7, duplicates:new Set(), finished:false},
            {ok:true, url:'https://buzzheavier.com/dl/file', host:'buzzheavier', share_url:'https://buzzheavier.com/abc'}
        );
        finishResolve(
            {id:'fail-1', url:'https://f95zone.to/dl/2/?x', site:'f95', tabId:10, windowId:8, duplicates:new Set(), finished:false},
            {ok:false, error:'timed out'}
        );
    `, context);
    assert.equal(messages.length, 2);
    assert.equal(messages[0].id, 'ok-1');
    assert.equal(messages[0].ok, true);
    assert.equal(messages[0].user_agent, ua);
    assert.equal(messages[1].id, 'fail-1');
    assert.equal(messages[1].ok, false);
    assert.equal('user_agent' in messages[1], false);
});

test('a tab the user already had open is never claimed or closed during a resolve', async () => {
    const messages = [], removedTabs = [], listeners = [];
    let tabCreated;
    const chrome = {
        runtime:{onMessage:{addListener(fn){listeners.push(fn);}}},
        permissions:{contains:async()=>false},
        tabs:{remove:async id=>{removedTabs.push(id);},update:async()=>{},onRemoved:{addListener(){}},onCreated:{addListener(fn){tabCreated=fn;}}},
        windows:{create:async()=>{tabCreated?.({id:9,windowId:7}); return {id:7,state:'minimized',tabs:[{id:9}]};},
            update:async()=>{},remove:async()=>{},onRemoved:{addListener(){}}},
    };
    const context = vm.createContext({chrome,console,URL,AbortController,setTimeout,clearTimeout,output:messages});
    vm.runInContext(source('background.js'),context);
    vm.runInContext('bridgeSocket = {readyState:1,send: value => output.push(JSON.parse(value))}',context);
    const url = 'https://f95zone.to/dl/1/?u=fake&k=a&r=1&t=b';
    await vm.runInContext(`bridgeHandleResolve({id:"own",url:${JSON.stringify(url)},host:"mega"})`,context);
    let reply;
    // Tab 30 existed before the resolve and the user navigates it to the same link.
    listeners[0]({type:'dl-owned?',url},{tab:{id:30,windowId:3}},value=>reply=value);
    assert.equal(reply.owned,false, 'a pre-existing tab is not claimed while the resolve is unbound');
    assert.ok(!removedTabs.includes(30));
    listeners[0]({type:'dl-owned?',url},{tab:{id:9,windowId:7}},value=>reply=value);
    assert.equal(reply.owned,true);
    listeners[0]({type:'dl-owned?',url},{tab:{id:31,windowId:3}},value=>reply=value);
    assert.equal(reply.owned,false);
    assert.ok(!removedTabs.includes(31), 'a pre-existing tab is not closed as a duplicate');
    listeners[0]({type:'dl-result',ok:true,url:'https://mega.nz/file/a#key'},{tab:{id:9,windowId:7}},()=>{});
    assert.equal(messages.at(-1).url,'https://mega.nz/file/a#key');
    assert.ok(!removedTabs.includes(30) && !removedTabs.includes(31));
});
