# SPDX-License-Identifier: GPL-3.0-or-later
import shutil
import subprocess
from pathlib import Path

import pytest

EXTENSION = Path(__file__).resolve().parents[1] / "extension"

SCENARIO = r"""
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {setImmediate: flush} = require('node:timers/promises');
const vm = require('node:vm');

class Element {
    children = [];
    attributes = {};
    classList = {add() {}, remove() {}, toggle() {}};
    style = {};
    listeners = {};
    append(...children) { this.children.push(...children); }
    appendChild(child) { this.append(child); }
    prepend(child) { this.children.unshift(child); }
    replaceChildren(...children) { this.children = children; }
    setAttribute(key, value) { this.attributes[key] = value; }
    addEventListener(event, callback) { this.listeners[event] = callback; }
    querySelector(selector) {
        for (const child of this.children) {
            if (child.className?.split(' ').includes(selector.slice(1))) return child;
            const match = child.querySelector?.(selector);
            if (match) return match;
        }
        return null;
    }
}

async function run() {
    const [extension, action] = process.argv.slice(1);
    let reachable = action !== 'retry';
    const listeners = new Set();
    const timers = [];
    const body = new Element();
    const title = {textContent: 'Example [v1.0]', querySelectorAll: () => []};
    title.cloneNode = () => title;
    const createElement = () => {
        const element = new Element();
        Object.defineProperty(element, 'isConnected', {
            get: () => body.children.includes(element),
        });
        element.remove = () => {
            body.children = body.children.filter(child => child !== element);
        };
        return element;
    };
    const windowListeners = new Map();
    const docListeners = new Map();
    const bindEvents = map => ({
        addEventListener: (event, cb) => {
            if (!map.has(event)) map.set(event, new Set());
            map.get(event).add(cb);
        },
        removeEventListener: (event, cb) => {
            map.get(event)?.delete(cb);
        },
    });
    const document = {
        body, createElement, createTextNode: text => ({text}), readyState: 'complete',
        visibilityState: 'visible',
        getElementById: id => body.children.find(child => child.id === id),
        querySelector: selector => selector === 'h1.p-title-value' ? title : null,
        querySelectorAll: () => [],
        ...bindEvents(docListeners),
    };
    let exists = action === 'open';
    const chrome = {
        runtime: {
            id: 'wlib',
            sendMessage(message, callback) {
                if (message.action === 'checkGameInWLib') {
                    callback(reachable
                        ? {success: true, data: {exists}}
                        : {success: false, error: 'wLib is offline'});
                } else {
                    if (message.action === 'addGameToWLib' || message.action === 'wishlistGameInWLib') {
                        exists = true;
                    }
                    callback({success: true});
                }
            },
        },
        storage: {
            local: {get: (_key, callback) => callback({})},
            onChanged: {
                addListener: listener => listeners.add(listener),
                removeListener: listener => listeners.delete(listener),
            },
        },
    };
    const location = new URL('https://f95zone.to/threads/example.1/');
    const windowObj = {location, ...bindEvents(windowListeners)};
    const context = vm.createContext({
        chrome, document, window: windowObj, URL, console,
        setTimeout: callback => timers.push(callback),
        requestAnimationFrame: callback => callback(),
    });
    for (const file of ['widget-placement.js', 'widget-recheck.js', 'content.js']) {
        vm.runInContext(readFileSync(join(extension, file), 'utf8'), context);
    }
    await flush();

    const updateSide = side => {
        for (const listener of listeners) {
            listener({widgetPlacement: {newValue: {side}}}, 'local');
        }
    };
    assert.equal(listeners.size, 1);
    const [original] = body.children;
    updateSide('left');
    assert.equal(original.attributes['data-side'], 'left');

    reachable = true;
    const selector = action === 'wishlist' ? '.wlib-wishlist-btn' : '.wlib-add-btn';
    original.querySelector(selector).listeners.click();
    await flush();
    if (action === 'add') {
        for (const cb of [...(windowListeners.get('focus') || [])]) {
            await cb();
        }
        await flush();
    }
    while (timers.length) timers.shift()();

    const replaced = action !== 'open';
    assert.ok(!body.children.includes(original));
    assert.equal(listeners.size, replaced ? 1 : 0,
        'Only the visible widget should have a storage listener');
    assert.equal((windowListeners.get('focus') || new Set()).size, 0,
        'Removed widget must disarm return-check listeners');
    updateSide('right');
    assert.equal(original.attributes['data-side'], 'left');
    if (replaced) {
        const [replacement] = body.children;
        assert.ok(replacement && replacement !== original);
        updateSide('left');
        assert.equal(replacement.attributes['data-side'], 'left');
    }
}

run().catch(error => { console.error(error); process.exitCode = 1; });
"""


@pytest.mark.parametrize("action", ["retry", "open", "add", "wishlist"])
def test_removed_widget_unsubscribes_from_placement_changes(action: str) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Requires Node.js")
    result = subprocess.run(
        [node, "-e", SCENARIO, str(EXTENSION), action],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr
