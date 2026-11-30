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

// Runs dl-resolve.js against a small F95 download page on a fake clock.
async function runResolve({owned = true, wait = null, code = 'cFAKE', codeValue = 'filled', readyState = 'complete',
    form = true, shadowSubmit = false, presses = null, handoff = ''} = {}) {
    const clock = fakeClock();
    const state = {readyState, codeValue, captcha:false, handoff};
    const sent = [], submits = [], store = new Map();
    if (presses !== null) store.set('wlibDlPresses', String(presses));
    const formElement = {isConnected:true};
    // A form field named "submit" hides the form's own submit method.
    if (shadowSubmit) formElement.submit = {name:'submit', value:''};
    const button = {isConnected:true, form:form ? formElement : null, click() { throw new Error('the script must not press Continue'); }};
    const page = {getAttribute:name => name === 'data-code' ? code : name === 'data-wait' ? wait : null};
    const codeInput = {get value() { return state.codeValue; }};
    const document = {
        get readyState() { return state.readyState; },
        querySelector(selector) {
            if (selector === '[data-xf-init~="f95dl-go"][data-url]') return state.handoff ? {getAttribute:() => state.handoff} : null;
            if (selector === '[data-xf-init~="f95dl-page"]') return page;
            if (selector === '.js-f95dlCode') return codeInput;
            if (selector === '.js-f95dlContinue') return button;
            if (selector.startsWith('iframe[')) return state.captcha ? {} : null;
            return null;
        },
    };
    class HTMLFormElement {}
    HTMLFormElement.prototype.submit = function () { submits.push({form:this, at:clock.now()}); };
    class Observer {observe() {}}
    vm.runInNewContext(source('dl-resolve.js'), {
        document, URL, location:{href:'https://f95zone.to/dl/1/?x'}, MutationObserver:Observer, HTMLFormElement,
        performance:{now:clock.now}, setTimeout:clock.setTimeout, clearTimeout:clock.clear,
        setInterval:clock.setInterval, clearInterval:clock.clear,
        sessionStorage:{getItem:key => store.get(key) ?? null, setItem:(key, value) => { store.set(key, value); }},
        chrome:{runtime:{sendMessage:async message => {
            sent.push({...message, at:clock.now()});
            return message.type === 'dl-owned?' ? {owned, host:'mega'} : {};
        }}},
    });
    await flush(); await flush();
    const needsUserAt = () => sent.find(message => message.type === 'dl-progress' && message.stage === 'needs_user')?.at;
    return {clock, state, sent, submits, store, formElement, needsUserAt};
}

test('content script acts only on owned tabs and reports valid handoff', async () => {
    const unowned = await runResolve({owned:false});
    await unowned.clock.advance(0);
    assert.equal(unowned.submits.length, 0);
    const owned = await runResolve();
    await owned.clock.advance(0);
    assert.equal(owned.submits.length, 1);
    const result = await runResolve({handoff:'https://mega.nz/file/id#key'});
    assert.equal(result.sent.find(m => m.type === 'dl-result').url, 'https://mega.nz/file/id#key');
    assert.equal((await runResolve({handoff:'https://f95zone.to/threads/1/'})).sent.find(m => m.type === 'dl-result').ok, false);
});

test('captcha requests user intervention in an owned tab', async () => {
    const run = await runResolve({codeValue:''});
    run.state.captcha = true;
    await run.clock.advance(250);
    assert.equal(run.needsUserAt(), 250);
});

test('a third F95 form send in the same tab goes to the user instead', async () => {
    const third = await runResolve({presses:2});
    await third.clock.advance(20000);
    assert.equal(third.submits.length, 0);
    assert.equal(third.needsUserAt(), 0);
    const second = await runResolve({presses:1});
    await second.clock.advance(0);
    assert.equal(second.submits.length, 1);
    assert.equal(second.store.get('wlibDlPresses'), '2', 'each send counts once');
});

test('the F95 form is sent with the native submit even when a field named submit hides it', async () => {
    const run = await runResolve({shadowSubmit:true});
    await run.clock.advance(20000);
    assert.equal(run.submits.length, 1);
    assert.equal(run.submits[0].form, run.formElement);
});

test('a page without the form sends nothing and goes to the user', async () => {
    const run = await runResolve({form:false});
    await run.clock.advance(0);
    assert.equal(run.submits.length, 0);
    assert.equal(run.needsUserAt(), 0);
});

test('the F95 form waits for the page to load, for its check code and for its data-wait', async () => {
    const loading = await runResolve({readyState:'interactive'});
    await loading.clock.advance(20000);
    assert.equal(loading.submits.length, 0, 'no send before the page has loaded');

    const run = await runResolve({wait:'5', codeValue:''});
    await run.clock.advance(1750);
    assert.equal(run.submits.length, 0, 'no send while the check code is empty');
    run.state.codeValue = 'filled';
    await run.clock.advance(5599);
    assert.equal(run.submits.length, 0, 'no send before data-wait + 300 ms + our 300 ms');
    await run.clock.advance(20000);
    assert.deepEqual(run.submits.map(submit => submit.at), [5600]);

    // A late code moves the send later: the code comes 2.1 s after the page script starts.
    const late = await runResolve({wait:'5', codeValue:''});
    await late.clock.advance(3000);
    late.state.codeValue = 'filled';
    await late.clock.advance(20000);
    assert.deepEqual(late.submits.map(submit => submit.at), [3250 - 2100 + 5600]);
});

test('a page without data-wait is sent as soon as it has loaded and has its code', async () => {
    for (const wait of [null, '0', '-3', 'soon']) {
        const run = await runResolve({wait});
        await run.clock.advance(20000);
        assert.deepEqual(run.submits.map(submit => submit.at), [0], `data-wait=${wait}`);
    }
    const run = await runResolve({codeValue:''});
    await run.clock.advance(1000);
    run.state.codeValue = 'filled';
    await run.clock.advance(20000);
    assert.deepEqual(run.submits.map(submit => submit.at), [1250]);
});

test('a captcha or a hand-off before the send time stops the send', async () => {
    const captcha = await runResolve({wait:'5'});
    await captcha.clock.advance(3000);
    captcha.state.captcha = true;
    await captcha.clock.advance(20000);
    assert.equal(captcha.submits.length, 0);
    assert.equal(captcha.needsUserAt(), 3250, 'the next poll sees the captcha');

    const handoff = await runResolve({wait:'5'});
    await handoff.clock.advance(3000);
    handoff.state.handoff = 'https://mega.nz/file/id#key';
    await handoff.clock.advance(20000);
    assert.equal(handoff.submits.length, 0);
    assert.equal(handoff.sent.find(m => m.type === 'dl-result').url, 'https://mega.nz/file/id#key');
    assert.equal(handoff.needsUserAt(), undefined);
});

test('the needs-user deadline counts from the end of the page wait and a send does not stop it', async () => {
    const noCode = await runResolve({wait:'5', codeValue:''});
    await noCode.clock.advance(15299);
    assert.equal(noCode.needsUserAt(), undefined, 'not at 10 s');
    await noCode.clock.advance(30000);
    assert.equal(noCode.needsUserAt(), 15300);
    assert.equal(noCode.submits.length, 0);

    const stays = await runResolve({wait:'5'});
    await stays.clock.advance(30000);
    assert.deepEqual(stays.submits.map(submit => submit.at), [5600]);
    assert.equal(stays.needsUserAt(), 15300);

    const long = await runResolve({wait:'8'});
    await long.clock.advance(18299);
    assert.deepEqual(long.submits.map(submit => submit.at), [8600]);
    assert.equal(long.needsUserAt(), undefined);
    await long.clock.advance(30000);
    assert.equal(long.needsUserAt(), 18300);

    const noWait = await runResolve();
    await noWait.clock.advance(30000);
    assert.equal(noWait.submits.length, 1);
    assert.equal(noWait.needsUserAt(), 10000);

    const handedOff = await runResolve({wait:'5'});
    await handedOff.clock.advance(7000);
    handedOff.state.handoff = 'https://mega.nz/file/id#key';
    await handedOff.clock.advance(60000);
    assert.equal(handedOff.submits.length, 1);
    assert.equal(handedOff.needsUserAt(), undefined);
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
        windows:{create:async ({url})=>{created.push(url);return {id:7,state:'minimized',tabs:[{id:9}]};},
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
    assert.deepEqual(created, [masked]);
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
