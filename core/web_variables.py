# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded, main-world SugarCube story variable access for the standalone player."""

import json
import math
from dataclasses import dataclass, replace
from typing import cast

from core.messages import msg

MAX_NODES = 50_000
MAX_DEPTH = 32
MAX_TEXT = 10_000
MAX_REPLY = 32 * 1024 * 1024
# Their value is an entry count, which is not a game value to search for.
CONTAINER_KINDS = frozenset(
    {"object", "array", "class", "Map", "Set"}
)  # i18n-ignore: types of JavaScript

DETECT = """(() => {
    try {
        const root = window.SugarCube.State.variables;
        return JSON.stringify(!!root && typeof root === "object");
    } catch (_) { return "false"; }
})()"""  # i18n-ignore: a script

_COMMON = r"""
    const plain = x => Array.isArray(x) || Object.getPrototypeOf(x) === null ||
        Object.getPrototypeOf(x) === Object.prototype;
    const kind = x => typeof x === "string" ? "text" : typeof x;
    const writable = (key, d) => key !== "__proto__" && key.length <= maxText &&
        d.writable && (typeof d.value !== "string" ||
            (d.value.length <= maxText && !/[\r\n\u2028\u2029]/.test(d.value)));
"""  # i18n-ignore: a script

_SNAPSHOT = r"""
    const root = window.SugarCube.State.variables;
    const stack = [root];
    let remaining = maxNodes, cut = false;
    // Reserve space for structure and worst-case JSON escaping. Many copies
    // of one long string must not produce a half-gigabyte IPC message.
    let budget = (maxReply - maxNodes * 80) / 6;
    function clip(s) {
        budget -= Math.min(s.length, maxText);
        if (s.length <= maxText) return s;
        cut = true;
        return s.slice(0, maxText-1) + "…";
    }
    function visit(key, x, locked) {
        let type = kind(x), value, children = [];
        if (x === null) {
            type = value = "null";
        } else if (type !== "object") {
            value = type === "function" ? "function" : clip(String(x));
        } else if (stack.indexOf(x) !== -1) {
            type = value = "circular";
        } else if (x instanceof Date) {
            type = "date";
            value = Date.prototype.toString.call(x);
        } else {
            const map = x instanceof Map, set = x instanceof Set;
            if (map || set) {
                type = map ? "Map" : "Set";
                const proto = map ? Map.prototype : Set.prototype;
                const size = Object.getOwnPropertyDescriptor(proto, "size").get.call(x);
                value = String(size);
                stack.push(x);
                const iter = proto.entries.call(x);
                for (let i = 0; i < size; i++) {
                    if (!room()) break;
                    const pair = iter.next().value, k = pair[0];
                    const name = !map || typeof k === "object" || typeof k === "function"
                        ? "[" + i + "]" : String(k);
                    children.push(visit(name, pair[1], true));
                }
                stack.pop();
            } else {
                type = Array.isArray(x) ? "array" : plain(x) ? "object" : "class";
                const keys = Object.getOwnPropertyNames(x).filter(k => type !== "array" || k !== "length");
                value = String(keys.length);
                stack.push(x);
                children = fields(x, keys, locked || !plain(x));
                stack.pop();
            }
            value += value === "1" ? " entry" : " entries";
        }
        return [clip(key), type, value, locked || !["boolean","number","text"].includes(type), children];
    }
    function room() {
        if (budget <= 0 || remaining <= 0 || stack.length > maxDepth) {
            cut = true;
            return false;
        }
        remaining--;
        return true;
    }
    function fields(x, keys, locked) {
        const nodes = [];
        for (const key of keys) {
            if (!room()) break;
            const d = Object.getOwnPropertyDescriptor(x, key);
            if (!d || !("value" in d)) {
                nodes.push([clip(key), "accessor", "computed", true, []]);
            } else {
                nodes.push(visit(key, d.value, locked || !writable(key, d)));
            }
        }
        return nodes;
    }
    const body = JSON.stringify(fields(root, Object.getOwnPropertyNames(root), !plain(root)));
    let h = 2166136261;
    for (let i = 0; i < body.length; i++) {
        h = Math.imul(h ^ body.charCodeAt(i), 16777619);
    }
    const hash = h + ":" + body.length + ":" + cut;
    return hash === previous ? '"unchanged"' :
        "[" + JSON.stringify(hash) + "," + cut + "," + body + "]";
"""  # i18n-ignore: a script


def snapshot_script(previous: str = "") -> str:
    args = json.dumps([MAX_TEXT, MAX_NODES, MAX_DEPTH, MAX_REPLY, previous])
    return (
        "(function(maxText,maxNodes,maxDepth,maxReply,previous){try{"
        + _COMMON
        + _SNAPSHOT
        + "}catch(_){return 'null';}}).apply(null,"
        + args
        + ")"
    )


_WRITE = """
    let parent = window.SugarCube.State.variables;
    for (let i = 0; i < path.length; i++) {
        if (!parent || typeof parent !== "object" || !plain(parent)) return "null";
        const key = path[i], d = Object.getOwnPropertyDescriptor(parent, key);
        if (!d || !writable(key, d)) return "null";
        if (i === path.length - 1) {
            if (kind(d.value) !== expected || kind(value) !== expected ||
                !["text","number","boolean"].includes(expected)) return "null";
            parent[key] = value;
            const result = Object.getOwnPropertyDescriptor(parent, key).value;
            return result === value ? JSON.stringify([result]) : "null";
        }
        parent = d.value;
    }
    return "null";
"""  # i18n-ignore: a script


def write_script(path: tuple[str, ...], kind: str, value: str | float | bool) -> str:
    args = json.dumps([MAX_TEXT, path, kind, value], allow_nan=False)
    return (
        "(function(maxText,path,expected,value){'use strict';try{"  # i18n-ignore: a script
        + _COMMON
        + _WRITE
        + "}catch(_){return 'null';}}).apply(null,"
        + args
        + ")"
    )


type Path = tuple[str, ...]


@dataclass(slots=True)
class Node:
    path: Path
    array_indices: int
    kind: str
    value: str
    locked: bool
    children: list["Node"]

    @property
    def label(self) -> str:
        # Avoid retaining a copy of long ancestor names for every leaf.
        label = ""
        for depth, key in enumerate(self.path):
            label = display_path(label, key, bool(self.array_indices & (1 << depth)))
        return label


@dataclass(slots=True)
class Snapshot:
    digest: str
    cut: bool
    nodes: list[Node]


def _list(value: object) -> list[object]:
    if not isinstance(value, list):
        raise ValueError
    return cast(list[object], value)


def parse_snapshot(reply: object) -> Snapshot | None:
    """None means unchanged. All invalid page replies raise ValueError."""
    if not isinstance(reply, str) or len(reply) > MAX_REPLY:
        raise ValueError
    try:
        data = cast(object, json.loads(reply))
    except RecursionError as exc:
        raise ValueError from exc
    if data == "unchanged":
        return None
    digest, limited, rows = _list(data)
    if not isinstance(digest, str) or len(digest) > 80 or not isinstance(limited, bool):
        raise ValueError
    remaining = MAX_NODES
    cut = limited

    def build(
        items: object, path: Path, array_indices: int, array: bool, locked: bool
    ) -> list[Node]:
        nonlocal remaining, cut
        nodes: list[Node] = []
        for item in _list(items):
            if remaining <= 0 or len(path) >= MAX_DEPTH:
                cut = True
                break
            remaining -= 1
            key, kind, value, readonly, children = _list(item)
            if (
                not isinstance(key, str)
                or not isinstance(kind, str)
                or len(kind) > 32
                or not isinstance(value, str)
                or not isinstance(readonly, bool)
            ):
                raise ValueError
            long = len(key) > MAX_TEXT or len(value) > MAX_TEXT
            cut |= long
            key = key[:MAX_TEXT]
            child_path = path + (key,)
            indices = array_indices | (int(array) << len(path))
            blocked = locked or long or key == "__proto__"
            nested = build(
                children,
                child_path,
                indices,
                kind == "array",
                blocked or kind not in ("object", "array"),
            )
            fixed = (
                blocked
                or readonly
                or kind not in ("number", "boolean", "text")
                or any(c in value for c in "\r\n\u2028\u2029")
            )
            nodes.append(
                Node(child_path, indices, kind, value[:MAX_TEXT], fixed, nested)
            )
        return nodes

    nodes = build(rows, (), 0, False, False)
    return Snapshot(digest, cut, nodes)


def display_path(parent: str, key: str, array: bool) -> str:
    if array and key.isdecimal():
        return f"{parent}[{key}]"
    return f"{parent}.{key}" if parent else key


def filter_nodes(nodes: list[Node], query: str) -> list[Node]:
    if not query:
        return nodes
    needle = query.casefold()
    name = needle.removeprefix("$")

    def select(items: list[Node]) -> list[Node]:
        matches: list[Node] = []
        for node in items:
            children = select(node.children)
            if (
                children
                or name in node.label.casefold()
                or (
                    node.kind not in CONTAINER_KINDS and needle in node.value.casefold()
                )
            ):
                matches.append(replace(node, children=children))
        return matches

    return select(nodes)


def parse_input(kind: str, text: str) -> str | float | bool:
    if (
        kind == "text"
        and len(text) <= MAX_TEXT
        and not any(c in text for c in "\r\n\u2028\u2029")
    ):
        return text
    if kind == "boolean" and text in ("True", "False"):
        return text == "True"
    if kind == "number":
        try:
            number = float(text)
        except ValueError:
            number = math.nan
        if math.isfinite(number):
            return number
        raise ValueError(msg("window.variables.enter_finite_number"))
    raise ValueError(msg("window.variables.enter_single_line_of_text"))
