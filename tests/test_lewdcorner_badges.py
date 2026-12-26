# SPDX-License-Identifier: GPL-3.0-or-later
"""LewdCorner covers with the real background script between the page and wLib."""

import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCENARIO = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const [root, scenario, errorCode] = process.argv.slice(1);
const { createPage } = require(path.join(root, "tests/mini_dom.cjs"));
const read = file => fs.readFileSync(path.join(root, "extension", file), "utf8");
const flush = async () => { for (let i = 0; i < 20; i++) await new Promise(resolve => setImmediate(resolve)); };

async function run() {
    const page = createPage(
        '<body><div class="lu6-tile" data-id="42"><div class="lu6-tile__thumb"></div></div></body>',
        "https://lewdcorner.com/latest-updates/",
    );
    const { document } = page;
    const requests = [];
    const held = [];
    const timers = [];
    let answer;
    let hold = false;
    let listener;
    let versionChecked = false;
    const runtime = {
        id: "test",
        onMessage: { addListener: callback => { listener = callback; } },
        getManifest: () => { versionChecked = true; return { version: "1.0.0" }; },
        getURL: () => "moz-extension://paired/",
        sendMessage(message, reply) {
            if (scenario === "reload") { runtime.id = undefined; throw new Error("Extension context invalidated."); }
            requests.push(message);
            listener(message, {}, response => hold ? held.push(() => reply(response)) : reply(response));
        },
    };
    vm.runInNewContext(read("background.js"), {
        chrome: { runtime, storage: { local: { get: async () => ({ wlibPairingToken: "a".repeat(64) }) } } },
        AbortController, URLSearchParams, URL, setTimeout, clearTimeout,
        console: { warn() {} },
        fetch: async (url, options) => {
            const [status, body] = answer(url, options);
            return { ok: status === 200, status, json: async () => {
                if (body === undefined) throw new SyntaxError("Unexpected end of JSON input");
                return body;
            } };
        },
    });
    const open = async () => {
        vm.runInNewContext(read("page-marks.js"), {
            ...page, chrome: { runtime }, URL, Date, console,
            setTimeout: (callback, delay) => { timers.push({ callback, delay }); return timers.length; },
            clearTimeout() {},
        });
        await flush();
    };
    const next = async () => { timers.shift().callback(); await flush(); };
    const labels = () => document.querySelectorAll(".wlib-mark").map(mark => mark.getAttribute("aria-label"));
    const badges = () => document.querySelectorAll(".wlib-library-badge").map(badge => badge.textContent);
    const playing = { library: { game_id: 3, wishlisted: false, status: "Playing", label: "Playing" } };
    const tags = { colors: {}, hidden: [], hidden_f95_ids: {} };
    const marks = known => (_url, options) => [200, {
        marks: Object.fromEntries(JSON.parse(options.body).threads.lc.filter(id => known.includes(id)).map(id => [`lc:${id}`, playing])),
        tags,
    }];
    const failure = [200, { exists: false, error_code: errorCode, error: "No", extension_version: "2.0.0" }];

    if (scenario === "retry") {
        // A failed check says nothing about the library, and the icon comes without a reload.
        answer = () => failure;
        await open();
        assert.equal(versionChecked, true);
        assert.deepEqual(labels(), []);
        assert.deepEqual(timers.map(timer => timer.delay), [5000]);
        answer = marks(["42"]);
        await next();
        assert.deepEqual(labels(), ["wLib: Playing"]);
        assert.equal(requests.length, 2);
    } else if (scenario === "older_app") {
        // wLib 2.0.0 does not know the new path (404 without JSON): its badge stays.
        let ready = false;
        answer = url => url.includes("/api/page-marks") ? [404, undefined]
            : ready ? [200, { exists: false, matches: { "https://lewdcorner.com/threads/42/": 3 } }] : failure;
        await open();
        assert.deepEqual(badges(), []);
        assert.deepEqual(timers.map(timer => timer.delay), [5000]);
        ready = true;
        await next();
        assert.deepEqual(badges(), ["In wLib"]);
        assert.deepEqual(labels(), []);
        assert.equal(requests.filter(message => message.action === "getPageMarks").length, 1);
    } else if (scenario === "reused_card") {
        // The first check is in flight while the feed reuses the same card twice.
        answer = marks(["42"]);
        hold = true;
        await open();
        const card = document.querySelector(".lu6-tile");
        for (const id of ["43", "42"]) {
            card.setAttribute("data-id", id);
            await flush();
            await next();
        }
        hold = false;
        held.shift()();
        await flush();
        assert.deepEqual(labels(), ["wLib: Playing"]);
        card.setAttribute("data-id", "43");
        await flush();
        await next();
        assert.deepEqual(labels(), [], "the icon of the old game is gone");
    } else {
        await open();
        assert.equal(timers.length, 0, "an invalidated context cannot retry");
        assert.deepEqual(labels(), []);
    }
    console.log("Cover check passed");
}
run().catch(error => { console.error(error); process.exitCode = 1; });
"""

PAIRING_ERRORS = ["pairing_required", "pairing_denied", "extension_outdated"]


@pytest.mark.parametrize(
    ("scenario", "code"),
    [
        *(("retry", code) for code in [*PAIRING_ERRORS, "lookup_failed", ""]),
        *(("older_app", code) for code in [*PAIRING_ERRORS, "lookup_failed", ""]),
        ("reused_card", ""),
        ("reload", ""),
    ],
)
def test_lewdcorner_cover_checks(scenario: str, code: str) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Requires Node.js")
    result = subprocess.run(
        [node, "-e", SCENARIO, str(ROOT), scenario, code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Cover check passed" in result.stdout
