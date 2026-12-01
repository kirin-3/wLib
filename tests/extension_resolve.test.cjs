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

test('only F95 download pages open as kept windows and an alarm closes them after 30 minutes', async () => {
    const browser = keptDownloadBackground();
    await browser.open('https://f95zone.to/threads/1/');
    await browser.open('https://lewdcorner.com/masked/out?t=fake');
    assert.deepEqual(browser.created, []);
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

test('LC resolve accepts only masked links with permission and captures a redirect in its own tab', async () => {
    const messages = [], created = [], removed = [];
    let redirect, ownedMessage, permission = false;
    const chrome = {
        runtime:{onMessage:{addListener(fn){ownedMessage = fn;}}},
        permissions:{contains:async ({origins}) => origins ? origins[0] === 'https://lewdcorner.com/*' : permission},
        webRequest:{onBeforeRedirect:{addListener(fn, filter){
            assert.equal(filter.urls[0], 'https://lewdcorner.com/masked/continue*');
            assert.equal(filter.types[0], 'main_frame');
            redirect = fn;
        }}},
        windows:{create:async options=>{created.push({...options});return {id:7,state:'minimized',tabs:[{id:9}]};},
            remove:async id=>{removed.push(id);}},
    };
    const context = vm.createContext({chrome,console,URL,AbortController,setTimeout,clearTimeout,output:messages});
    vm.runInContext(source('background.js'), context);
    vm.runInContext('bridgeSocket = {readyState:1,send:value=>output.push(JSON.parse(value))}', context);
    const masked = 'https://lewdcorner.com/masked/out?t=fake&r=fake';
    const run = url => vm.runInContext(`bridgeHandleResolve({id:"lc",url:${JSON.stringify(url)},host:"mega"})`, context);
    await run('https://lewdcorner.com/proxy.php?link=fake');
    await run(masked + '#fragment');
    await run(masked);
    assert.deepEqual(created, []);
    assert.match(messages.at(-1).error, /Turn on LewdCorner downloads/);
    permission = true;
    await run(masked);
    assert.deepEqual(created, [{url:masked,state:'minimized',focused:false}]);
    assert.deepEqual({...messages.at(-1)}, {type:'resolve_progress',id:'lc',stage:'opened'});
    let ownership;
    ownedMessage({type:'dl-owned?',url:masked}, {tab:{id:12,windowId:5},frameId:0}, reply=>ownership=reply);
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

test('LC hands Buzzheavier redirects to the owned share tab or asks for permission', () => {
    const messages = [], removed = [];
    const chrome = {runtime:{onMessage:{addListener(){}}},windows:{remove:async id=>{removed.push(id);}}};
    const context = vm.createContext({chrome,console,URL,AbortController,setTimeout,clearTimeout,output:messages});
    vm.runInContext(source('background.js'), context);
    vm.runInContext(`
        bridgeSocket = {readyState:1,send:value=>output.push(JSON.parse(value))};
        const lcEntry = {id:'lc',site:'lc',url:'https://lewdcorner.com/masked/out?t=fake',buzzAllowed:['https://bzzhr.to/*'],
            windowId:7,tabId:9,bound:true,duplicates:new Set()};
        const event = {tabId:9,type:'main_frame',url:'https://lewdcorner.com/masked/continue',redirectUrl:'https://bzzhr.to/fixture'};
        resolveWindows.set(9,lcEntry);
        onLcRedirect(event);
    `, context);
    assert.equal(vm.runInContext('resolveEntryFor({tab:{id:9}}, event.redirectUrl) === lcEntry', context), true);
    assert.equal(vm.runInContext('lcEntry.url === event.redirectUrl', context), true);
    assert.deepEqual(removed, []);
    vm.runInContext(`
        const denied = {...lcEntry,lcHandoff:false,buzzAllowed:[],id:'denied',tabId:10,windowId:8};
        resolveWindows.set(10,denied);
        onLcRedirect({...event,tabId:10});
    `, context);
    assert.deepEqual(removed, [8]);
    assert.equal(messages.at(-1).needs_permission, 'buzzheavier');
    assert.equal(messages.at(-1).url, 'https://bzzhr.to/fixture');
});

test('LC exit waits for the user and presses Continue once per answer', async () => {
    const html = readFileSync(join(__dirname,'fixtures/lc_exit_page.html'),'utf8');
    const response = {value:''};
    const sent = [];
    let clickCount = 0, poll, submit;
    const button = {disabled:false,click(){clickCount++;}};
    const exit = {dataset:{captchaRequired:/data-captcha-required="([^"]+)"/.exec(html)[1]},
        querySelector(selector){
            if (selector === 'textarea[name="h-captcha-response"]' && html.includes('name="h-captcha-response"')) return response;
            if (selector === 'form[action="/masked/continue"] button[type="submit"]'
                && html.includes('action="/masked/continue"') && html.includes('type="submit"')) return button;
            return null;
        }};
    const document = {readyState:'complete',querySelector:()=>exit,addEventListener:(_, listener)=>{submit=listener;}};
    class Observer {observe(){}}
    vm.runInNewContext(source('lc-exit-resolve.js'),{
        document,location:{href:'https://lewdcorner.com/masked/out?t=fake'},MutationObserver:Observer,
        setTimeout:()=>0,setInterval:callback=>{poll=callback;},
        chrome:{runtime:{sendMessage:async message=>{sent.push(message);return {owned:true,site:'lc'};}}},
    });
    await flush();
    assert.equal(sent.filter(message=>message.stage==='needs_user').length, 1);
    poll();
    assert.equal(clickCount, 0);
    response.value = 'form-owned-fixture';
    poll();
    poll();
    assert.equal(clickCount, 1);
    response.value = '';
    poll();
    response.value = 'second-fixture';
    submit({target:{matches:()=>true,querySelector:()=>response}});
    poll();
    assert.equal(clickCount, 1);
    assert.equal(sent.some(message=>JSON.stringify(message).includes('form-owned-fixture')), false);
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
