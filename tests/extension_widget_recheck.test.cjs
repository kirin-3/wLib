// SPDX-License-Identifier: GPL-3.0-or-later
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = readFileSync(join(__dirname, '../extension/widget-recheck.js'), 'utf8');

function target() {
    const listeners = new Map();
    return {
        listeners,
        addEventListener: (type, listener) => listeners.set(type, listener),
        removeEventListener(type, listener) {
            assert.equal(listeners.get(type), listener);
            listeners.delete(type);
        },
        emit: type => listeners.get(type)?.(),
    };
}

function setup() {
    const window = target();
    const document = {...target(), visibilityState: 'hidden'};
    const context = {window, document};
    vm.runInNewContext(source, context);
    return {window, document, armReturnCheck: context.WLibWidgetRecheck.armReturnCheck};
}

test('checks only on return and skips events while a check is in flight', async () => {
    const {window, document, armReturnCheck} = setup();
    let checks = 0;
    let finish;
    armReturnCheck(() => {
        checks++;
        return new Promise(resolve => { finish = resolve; });
    });

    assert.equal(checks, 0);
    document.emit('visibilitychange');
    assert.equal(checks, 0);

    const firstCheck = window.emit('focus');
    document.visibilityState = 'visible';
    document.emit('visibilitychange');
    window.emit('focus');
    assert.equal(checks, 1);
    finish(false);
    await firstCheck;

    const secondCheck = document.emit('visibilitychange');
    assert.equal(checks, 2);
    finish(true);
    await secondCheck;
    assert.equal(window.listeners.size, 0);
    assert.equal(document.listeners.size, 0);
});

test('a rejected check stays armed until explicitly disarmed', async () => {
    const {window, document, armReturnCheck} = setup();
    let checks = 0;
    const disarm = armReturnCheck(async () => {
        checks++;
        throw new Error('App unreachable');
    });

    await window.emit('focus');
    await window.emit('focus');
    assert.equal(checks, 2);
    disarm();
    assert.equal(window.listeners.size, 0);
    assert.equal(document.listeners.size, 0);
    window.emit('focus');
    assert.equal(checks, 2);
});
