// SPDX-License-Identifier: GPL-3.0-or-later
// A small DOM for the extension's unit tests, so ui/ needs no DOM package: the
// HTML of tests/fixtures/site_pages, the selectors and the tree methods that
// extension/ uses. The UI checks run the same scripts in a real browser.
const VOID = new Set(['br', 'hr', 'img', 'input', 'meta', 'link']);
const decode = text => text.replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&amp;/g, '&');

// ---- Selectors: compounds with > and descendant combinators, attributes and :not() ----

function parseSelectors(source) {
    const groups = [];
    let rest = source.trim();
    let parts = [];
    let combinator = ' ';
    let compound = null;
    const take = pattern => {
        const match = pattern.exec(rest);
        if (match) rest = rest.slice(match[0].length);
        return match;
    };
    const add = test => {
        if (!compound) parts.push(compound = { combinator, tests: [] });
        compound.tests.push(test);
    };
    while (rest) {
        let match;
        if ((match = take(/^\s*,\s*/))) {
            groups.push(parts); parts = []; compound = null; combinator = ' ';
        } else if ((match = take(/^\s*>\s*/))) { compound = null; combinator = '>'; }
        else if ((match = take(/^\s+/))) { compound = null; combinator = ' '; }
        else if ((match = take(/^\*/))) add(() => true);
        else if ((match = take(/^\.([\w-]+)/))) { const name = match[1]; add(node => node.classList.contains(name)); }
        else if ((match = take(/^#([\w-]+)/))) { const id = match[1]; add(node => node.getAttribute('id') === id); }
        else if ((match = take(/^\[([\w-]+)(?:([*^$]?=)"([^"]*)"( i)?)?\]/))) {
            const [, name, operator, value] = match;
            add(node => {
                const own = node.getAttribute(name);
                if (own === null || !operator) return own !== null;
                return { '=': own === value, '*=': own.includes(value), '^=': own.startsWith(value), '$=': own.endsWith(value) }[operator];
            });
        } else if ((match = take(/^:not\(([^()]+)\)/))) { const inner = match[1]; add(node => !node.matches(inner)); }
        else if ((match = take(/^[a-z][\w-]*/i))) { const tag = match[0].toLowerCase(); add(node => node.localName === tag); }
        else throw new Error(`Selector not supported: ${source}`);
    }
    groups.push(parts);
    return groups;
}
const parsed = new Map();
function matchesParts(node, parts, index = parts.length - 1) {
    if (!parts[index].tests.every(test => test(node))) return false;
    if (index === 0) return true;
    let up = node.parentElement;
    if (parts[index].combinator === '>') return Boolean(up) && matchesParts(up, parts, index - 1);
    for (; up; up = up.parentElement) if (matchesParts(up, parts, index - 1)) return true;
    return false;
}

// ---- Nodes ----

class Node {
    constructor(document) { this.ownerDocument = document; this.parentNode = null; this.childNodes = []; }
    get parentElement() { return this.parentNode?.nodeType === 1 ? this.parentNode : null; }
    get isConnected() { let node = this; while (node.parentNode) node = node.parentNode; return node === this.ownerDocument; }
    get previousSibling() { const nodes = this.parentNode?.childNodes; return nodes?.[nodes.indexOf(this) - 1] || null; }
    get nextSibling() { const nodes = this.parentNode?.childNodes; return nodes?.[nodes.indexOf(this) + 1] || null; }
    remove() {
        const parent = this.parentNode;
        if (!parent) return;
        parent.childNodes.splice(parent.childNodes.indexOf(this), 1);
        this.parentNode = null;
        this.ownerDocument.record({ type: 'childList', target: parent, addedNodes: [], removedNodes: [this] });
    }
    before(...nodes) { this.parentNode.insert(this.parentNode.childNodes.indexOf(this), nodes); }
    after(...nodes) { this.parentNode.insert(this.parentNode.childNodes.indexOf(this) + 1, nodes); }
}
class Text extends Node {
    nodeType = 3;
    constructor(document, text) { super(document); this.textContent = String(text); }
}
class Element extends Node {
    nodeType = 1;
    listeners = new Map();
    attributes = new Map();
    style = {};
    constructor(document, name) {
        super(document);
        this.localName = name;
        const element = this;
        const names = () => (element.getAttribute('class') || '').split(/\s+/).filter(Boolean);
        this.classList = {
            contains: name => names().includes(name),
            add: (...added) => element.setAttribute('class', [...new Set([...names(), ...added])].join(' ')),
            remove: (...removed) => element.setAttribute('class', names().filter(name => !removed.includes(name)).join(' ')),
            toggle: (name, on = !names().includes(name)) => { element.classList[on ? 'add' : 'remove'](name); return on; },
        };
        const attribute = key => `data-${key.replace(/[A-Z]/g, letter => `-${letter.toLowerCase()}`)}`;
        this.dataset = new Proxy({}, {
            get: (_target, key) => element.getAttribute(attribute(key)) ?? undefined,
            set: (_target, key, value) => { element.setAttribute(attribute(key), value); return true; },
            deleteProperty: (_target, key) => { element.removeAttribute(attribute(key)); return true; },
        });
    }
    get children() { return this.childNodes.filter(node => node.nodeType === 1); }
    get childElementCount() { return this.children.length; }
    get lastElementChild() { return this.children.at(-1) || null; }
    get tagName() { return this.localName.toUpperCase(); }
    get className() { return this.getAttribute('class') || ''; }
    set className(value) { this.setAttribute('class', value); }
    get id() { return this.getAttribute('id') || ''; }
    set id(value) { this.setAttribute('id', value); }
    get title() { return this.getAttribute('title') || ''; }
    get href() {
        const value = this.getAttribute('href');
        if (value === null) return '';
        // Like a browser: an unusable URL comes back as it is.
        return URL.canParse(value, this.ownerDocument.location.href) ? new URL(value, this.ownerDocument.location.href).href : value;
    }
    get textContent() { return this.childNodes.map(node => node.textContent).join(''); }
    set textContent(value) { this.replaceChildren(...(value === '' ? [] : [value])); }
    getAttribute(name) { return this.attributes.has(name) ? this.attributes.get(name) : null; }
    hasAttribute(name) { return this.attributes.has(name); }
    setAttribute(name, value) {
        this.attributes.set(name, String(value));
        this.ownerDocument.record({ type: 'attributes', target: this, attributeName: name, addedNodes: [], removedNodes: [] });
    }
    removeAttribute(name) {
        this.attributes.delete(name);
        this.ownerDocument.record({ type: 'attributes', target: this, attributeName: name, addedNodes: [], removedNodes: [] });
    }
    insert(index, nodes) {
        const added = nodes.map(node => node instanceof Node ? node : new Text(this.ownerDocument, node));
        const next = this.childNodes.slice(index).find(node => !added.includes(node)) || null;
        for (const node of added) node.remove();
        this.childNodes.splice(next ? this.childNodes.indexOf(next) : this.childNodes.length, 0, ...added);
        for (const node of added) node.parentNode = this;
        if (added.length) this.ownerDocument.record({ type: 'childList', target: this, addedNodes: added, removedNodes: [] });
    }
    append(...nodes) { this.insert(this.childNodes.length, nodes); }
    prepend(...nodes) { this.insert(0, nodes); }
    appendChild(node) { this.append(node); return node; }
    replaceChildren(...nodes) { for (const node of [...this.childNodes]) node.remove(); this.append(...nodes); }
    contains(node) { for (let up = node; up; up = up.parentNode) if (up === this) return true; return false; }
    matches(selector) {
        if (!parsed.has(selector)) parsed.set(selector, parseSelectors(selector));
        return parsed.get(selector).some(parts => matchesParts(this, parts));
    }
    closest(selector) { for (let up = this; up; up = up.parentElement) if (up.matches(selector)) return up; return null; }
    querySelectorAll(selector) {
        const found = [];
        const walk = node => { for (const child of node.children) { if (child.matches(selector)) found.push(child); walk(child); } };
        walk(this);
        return found;
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
    cloneNode(deep) {
        const copy = new Element(this.ownerDocument, this.localName);
        copy.attributes = new Map(this.attributes);
        if (deep) copy.childNodes = this.childNodes.map(node => Object.assign(node.nodeType === 1 ? node.cloneNode(true) : new Text(this.ownerDocument, node.textContent), { parentNode: copy }));
        return copy;
    }
    addEventListener(type, listener) { if (!this.listeners.has(type)) this.listeners.set(type, new Set()); this.listeners.get(type).add(listener); }
    removeEventListener(type, listener) { this.listeners.get(type)?.delete(listener); }
    dispatch(type) { for (const listener of [...(this.listeners.get(type) || [])]) listener({ type, target: this }); }
    click() { if (!this.disabled) this.dispatch('click'); }
    get outerHTML() {
        const attributes = [...this.attributes].map(([name, value]) => ` ${name}="${value}"`).join('');
        return `<${this.localName}${attributes}>${this.childNodes.map(node => node.outerHTML ?? node.textContent).join('')}</${this.localName}>`;
    }
}

function parseInto(parent, html) {
    const document = parent.ownerDocument || parent;
    let current = parent;
    for (const [token, closing, name, raw] of html.matchAll(/<!--[\s\S]*?-->|<(\/?)([a-z][\w-]*)((?:[^>"]|"[^"]*")*)>|[^<]+/gi)) {
        if (token.startsWith('<!--')) continue;
        if (!name) current.childNodes.push(Object.assign(new Text(document, decode(token)), { parentNode: current }));
        else if (closing) {
            if (current.localName !== name) throw new Error(`</${name}> closes <${current.localName}>`);
            current = current.parentNode;
        } else {
            const element = new Element(document, name.toLowerCase());
            for (const [, key, value = ''] of raw.matchAll(/([\w-]+)(?:="([^"]*)")?/g)) element.attributes.set(key, decode(value));
            element.parentNode = current;
            current.childNodes.push(element);
            if (!VOID.has(element.localName)) current = element;
        }
    }
    if (current !== parent) throw new Error(`<${current.localName}> is not closed`);
}

/** A page: `document`, `window`, `location` and `MutationObserver` for a vm context. */
function createPage(html, url) {
    const location = new URL(url);
    const observers = new Set();
    const document = new Element(null, '#document');
    document.nodeType = 9;
    document.ownerDocument = document;
    document.location = location;
    document.record = mutation => {
        for (const observer of observers) {
            if (!observer.root.contains(mutation.target)) continue;
            if (mutation.type === 'attributes' && !(observer.options.attributes && (!observer.options.attributeFilter || observer.options.attributeFilter.includes(mutation.attributeName)))) continue;
            if (!observer.records.length) queueMicrotask(() => { const records = observer.records.splice(0); if (records.length && observers.has(observer)) observer.callback(records); });
            observer.records.push(mutation);
        }
    };
    parseInto(document, html);
    document.body = document.querySelector('body');
    document.title = 'Page';
    document.readyState = 'complete';
    document.visibilityState = 'visible';
    document.createElement = name => new Element(document, name);
    document.createElementNS = (_namespace, name) => new Element(document, name);
    document.createTextNode = text => new Text(document, text);
    document.getElementById = id => document.querySelector(`#${id}`);
    const window = new Element(document, '#window');
    window.location = location;
    class MutationObserver {
        records = [];
        constructor(callback) { this.callback = callback; }
        observe(root, options) { this.root = root; this.options = options; observers.add(this); }
        disconnect() { observers.delete(this); }
    }
    const parse = source => { const holder = new Element(document, 'template'); parseInto(holder, source); return holder.children; };
    return { document, window, location, MutationObserver, parse };
}
module.exports = { createPage };
