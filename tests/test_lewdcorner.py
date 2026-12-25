# SPDX-License-Identifier: GPL-3.0-or-later
import pytest

from core import lewdcorner

URL = "https://lewdcorner.com/threads/123/"


@pytest.mark.parametrize(
    "url",
    [
        URL,
        "https://www.lewdcorner.com/threads/game.123/post-7#post-7",
        "http://lewdcorner.com/threads/game.123/page-2?foo=bar",
    ],
)
def test_thread_identity(url):
    assert lewdcorner.normalize_thread_url(url) == URL
    assert lewdcorner.thread_urls_match(url, URL)


@pytest.mark.parametrize(
    "url",
    [
        "https://lewdcorner.com/forums/games.6/",
        "https://example.com/threads/123/",
        "https://lewdcorner.com.evil/threads/123/",
        "/threads/123/",
    ],
)
def test_non_thread(url):
    assert lewdcorner.normalize_thread_url(url) == ""
    assert not lewdcorner.thread_urls_match(url, URL)


@pytest.mark.parametrize(
    "mode, enabled, f95, expected",
    [
        ("", False, "f95", False),
        ("", True, "f95", True),
        ("", False, "", True),
        ("on", False, "f95", True),
        ("off", True, "", False),
    ],
)
def test_active(mode, enabled, f95, expected):
    game = {"lc_url": URL, "lc_mode": mode, "f95_url": f95}
    assert lewdcorner.legacy_lc_active(game, enabled) is expected
    assert not lewdcorner.legacy_lc_active({**game, "lc_url": ""}, enabled)


def test_prefixes():
    from core.f95zone import ThreadPrefixFlags

    assert lewdcorner.prefix_details(["DAZ", "Ren'Py", "Unity", "Completed"]) == (
        "Ren'Py",
        ThreadPrefixFlags(completed=True),
    )
    assert lewdcorner.prefix_details(["AI", "Koikatsu"]) == ("", ThreadPrefixFlags())


@pytest.mark.parametrize(
    ("prefixes", "engine", "flags"),
    [
        (["Abandoned", "Unity"], "Unity", (False, False, True)),
        (["On Hold"], "", (False, True, False)),
        (["Onhold"], "", (False, True, False)),
        (["Complete", "VN"], "", (True, False, False)),
        (["ABANDONED", "on hold"], "", (False, True, True)),
        ([], "", (False, False, False)),
        (["AI", "DAZ", "Hand Drawn", "HS2", "VN", "KN"], "", (False, False, False)),
    ],
)
def test_prefix_flags(prefixes, engine, flags):
    assert lewdcorner.prefix_details(prefixes) == (engine, flags)


@pytest.mark.parametrize(
    ("prefixes", "engine"),
    [
        ([lewdcorner.LcPrefix("Other", 29)], ""),
        (
            [lewdcorner.LcPrefix("Other", 29), lewdcorner.LcPrefix("Ren'Py", 9)],
            "Ren'Py",
        ),
        ([lewdcorner.LcPrefix("Other", 22)], "Others"),
        (["Other"], "Others"),
        ([lewdcorner.LcPrefix("Other")], "Others"),
    ],
)
def test_render_other_prefix_id_sets_no_engine(prefixes, engine):
    assert lewdcorner.prefix_details(prefixes)[0] == engine


def test_thread_page_keeps_label_prefix_ids():
    # The title labels of LC thread 623: the render "Other" (id 29), then Ren'Py.
    page = """<html data-template="thread_view" data-logged-in="true"><body>
        <h1 class="p-title-value"><span class="p-title-prefix"><a href="/forums/games.119/?prefix_id=29"
        class="labelLink" rel="nofollow"><span class="label label--other" dir="auto">Other</span></a>
        <span class="label-append">&nbsp;</span><a href="/forums/games.119/?prefix_id=9" class="labelLink"
        rel="nofollow"><span class="label label--renpy" dir="auto">Ren'Py</span></a></span>Game</h1>
        <dl data-field="version"><dt>Version</dt><dd>0.4</dd></dl></body></html>"""
    parsed = lewdcorner.parse_thread_page(page, 200)
    assert parsed.prefixes == (
        lewdcorner.LcPrefix("Other", 29),
        lewdcorner.LcPrefix("Ren'Py", 9),
    )
    assert lewdcorner.prefix_details(parsed.prefixes)[0] == "Ren'Py"


def test_feed_badges_keep_prefix_ids():
    import json

    body = json.dumps(
        {
            "status": "ok",
            "result": {
                "items": [
                    {
                        "id": 5583,
                        "node_id": 6,
                        "version": "1.0",
                        "timestamp": 1794991483,
                        "badges": [
                            {"id": 29, "name": "Other"},
                            {"id": 17, "name": "Abandoned"},
                        ],
                    }
                ],
                "hasMore": False,
            },
        }
    )
    item = lewdcorner.parse_feed_page(body).items["5583"]
    assert item.prefixes == (
        lewdcorner.LcPrefix("Other", 29),
        lewdcorner.LcPrefix("Abandoned", 17),
    )
    engine, flags = lewdcorner.prefix_details(item.prefixes)
    assert engine == "" and flags.abandoned


@pytest.mark.parametrize(
    ("f95", "lc", "winner"),
    [
        (None, None, ("", "")),
        (("0.5", ""), None, ("0.5", "f95")),
        (None, ("0.6", ""), ("0.6", "lc")),
        (("v0.6", "2026-11-10T00:00:00Z"), ("0.6", ""), ("v0.6", "both")),
        (
            ("0.5", "2026-11-01T00:00:00Z"),
            ("0.6", "2026-11-10T00:00:00Z"),
            ("0.6", "lc"),
        ),
        (
            ("0.6", "2026-11-10T00:00:00Z"),
            ("0.5", "2026-11-01T00:00:00Z"),
            ("0.6", "f95"),
        ),
        (("0.6", "2026-11-10T00:00:00Z"), ("0.5", ""), ("0.6", "f95")),
        (("0.5", ""), ("0.6", "2026-11-10T00:00:00Z"), ("0.6", "lc")),
        (("0.5", ""), ("0.6", ""), ("0.6", "lc")),
        (
            ("0.5", "2026-11-10T00:00:00Z"),
            ("0.6", "2026-11-10T00:00:00Z"),
            ("0.6", "lc"),
        ),
        (
            ("0.7", "2026-10-13T14:00:00Z"),
            ("0.6", "2026-10-13T00:00:00Z"),
            ("0.7", "f95"),
        ),
        (
            ("v1.3.0", "2026-09-19T00:00:00Z"),
            ("1.2.1", "2026-09-24T00:00:00Z"),
            ("v1.3.0", "f95"),
        ),
        (
            ("v1.1.0sn", "2024-08-01T00:00:00Z"),
            ("v1.0.8", "2025-04-01T00:00:00Z"),
            ("v1.1.0sn", "f95"),
        ),
        (("0.5", "2026-11-01T00:00:00Z"), ("0.6", ""), ("0.6", "lc")),
        (
            ("0.8k", "2026-11-01T00:00:00Z"),
            ("0.75", "2026-11-10T00:00:00Z"),
            ("0.75", "lc"),
        ),
        (("0.8k", ""), ("0.75", ""), ("0.8k", "f95")),
        (
            ("v1.1a/UNCEN 3.1", ""),
            ("1.1a(UNCEN 3.1) Final", "2026-11-10T00:00:00Z"),
            ("v1.1a/UNCEN 3.1", "both"),
        ),
    ],
)
def test_pick_latest(f95, lc, winner):
    assert lewdcorner.pick_latest(f95, lc) == winner


def test_store_thread_update_combines_sites_and_preserves_time():
    from core import database

    database.init_db()
    f95 = "https://f95zone.to/threads/123/"
    game_id = database.add_game("Game", "", f95, lc_url=URL, lc_mode="on")
    early = "2026-11-01T00:00:00Z"
    late = "2026-11-10T00:00:00Z"
    assert database.store_thread_update(game_id, "f95", f95, ("0.5", early))
    assert database.store_thread_update(game_id, "lc", URL, ("0.6", late))
    assert database.store_thread_update(game_id, "f95", f95, ("v0.5", late))
    stored = database.get_game(game_id)
    assert (stored["latest_version"], stored["latest_site"]) == ("0.6", "lc")
    assert stored["f95_latest_at"] == early
    assert (
        database.store_thread_update(
            game_id, "lc", "https://lewdcorner.com/threads/321/", ("9", late)
        )
        is None
    )


def test_store_thread_update_keeps_higher_f95_version():
    from core import database

    database.init_db()
    f95 = "https://f95zone.to/threads/123/"
    game_id = database.add_game("Game", "", f95, lc_url=URL, lc_mode="on")
    assert database.store_thread_update(
        game_id, "f95", f95, ("v1.3.0", "2026-09-19T00:00:00Z")
    )
    assert database.store_thread_update(
        game_id, "lc", URL, ("1.2.1", "2026-09-24T00:00:00Z")
    )
    stored = database.get_game(game_id)
    assert stored is not None
    assert (stored["latest_version"], stored["latest_site"]) == ("v1.3.0", "f95")
    assert stored["lc_latest_version"] == "1.2.1"


def test_feed_parser_uses_saved_responses():
    import json
    from pathlib import Path

    samples = Path(__file__).parent / "fixtures" / "catalog"
    body = (samples / "lc_latest_page.json").read_text()
    page = lewdcorner.parse_feed_page(body)
    item = page.items["25050"]
    assert item.version == "0.2"
    assert item.at == lewdcorner.timestamp_iso(1794991483)
    assert not item.premium and "Ren'Py" in [prefix.name for prefix in item.prefixes]
    payload = json.loads(body)
    payload["result"]["items"][0]["node_id"] = 42
    assert "25050" not in lewdcorner.parse_feed_page(json.dumps(payload)).items
    for logged_out in (
        (samples / "lc_feed_logged_out.json").read_text(),
        "<html>Login</html>",
    ):
        with pytest.raises(lewdcorner.LcUpdateError) as error:
            lewdcorner.parse_feed_page(logged_out)
        assert error.value.code == "lc_login_required"


def test_thread_parser_uses_saved_responses():
    from pathlib import Path

    samples = Path(__file__).parent / "fixtures" / "catalog"
    body = (samples / "lc_thread_6.html").read_text()
    assert lewdcorner.parse_thread_page(body, 200).version == "v1.0 Elite"
    denied = (samples / "lc_no_permission.html").read_text()
    for html, status, code in [
        (denied, 403, "lc_plus_required"),
        (
            denied.replace('data-logged-in="true"', 'data-logged-in="false"'),
            403,
            "lc_login_required",
        ),
        ('<html data-template="login">', 200, "lc_login_required"),
        ("<html>404 Not Found</html>", 404, "lc_extract_failed"),
    ]:
        with pytest.raises(lewdcorner.LcUpdateError) as error:
            lewdcorner.parse_thread_page(html, status, premium=True)
        assert error.value.code == code
    with_prefixes = body.replace(
        "<body>",
        """
        <body><h1 class="p-title-value"><a><span class="label label--green">Completed</span></a>
        <span class="label">Ren&#39;Py</span>Game</h1>""",
    )
    assert [
        prefix.name
        for prefix in lewdcorner.parse_thread_page(with_prefixes, 200).prefixes
    ] == ["Completed", "Ren'Py"]


def test_thread_parser_reads_live_lc_markup():
    # Markup from a guest read of LC thread 19995 and a signed-in non-Plus read (Nov 2026).
    page = """<html lang="en-US" data-app="public" data-template="thread_view" data-logged-in="false">
        <body><h1 class="p-title-value"><span class="p-title-prefix"><a href="/forums/games.119/?prefix_id=14"
        class="labelLink" rel="nofollow"><span class="label label--completed" dir="auto">Complete</span></a>
        <span class="label-append">&nbsp;</span><a href="/forums/games.119/?prefix_id=18" class="labelLink"
        rel="nofollow"><span class="label label--vn" dir="auto">VN</span></a><span class="label-append">&nbsp;</span>
        </span>Honey Village [1.3.0] [Pink Cafe Art]</h1>
        <dl class="pairs pairs--columns pairs--fixedSmall pairs--customField" data-field="version">
            <dt>Version</dt>
            <dd>1.3.0</dd>
        </dl></body></html>"""
    parsed = lewdcorner.parse_thread_page(page, 200)
    assert (parsed.version, parsed.prefixes) == (
        "1.3.0",
        (lewdcorner.LcPrefix("Complete", 14), lewdcorner.LcPrefix("VN", 18)),
    )
    assert lewdcorner.prefix_details(parsed.prefixes)[1].completed is True
    denied = """<html lang="en-US" data-app="public" data-template="error" data-logged-in="true">
        <body><h1 class="p-title-value">Oops! We ran into some problems.</h1>
        <div class="blockMessage">You do not have permission to view this page or perform this action.</div>
        </body></html>"""
    with pytest.raises(lewdcorner.LcUpdateError) as error:
        lewdcorner.parse_thread_page(denied, 403)
    assert error.value.code == "lc_plus_required"
    with pytest.raises(lewdcorner.LcUpdateError) as error:
        lewdcorner.parse_thread_page("<html><body>Not found</body></html>", 404)
    assert error.value.code == "lc_extract_failed"


@pytest.mark.parametrize(
    ("mark", "last_page", "broken", "expected_calls"),
    [
        (1794991483 - 2 * 86400, 12, False, 1),
        (0, 12, False, 10),
        (0, 1, False, 1),
        (123, 12, True, 2),
        (1794991483 - 10 * 86400, 12, False, 10),
    ],
)
def test_feed_limits_and_cursor(monkeypatch, mark, last_page, broken, expected_calls):
    import json
    from urllib.parse import parse_qs, urlsplit

    from core import database, extension_bridge, lewdcorner_updates

    database.init_db()
    if mark:
        database.update_setting("lc_feed_read_at", lewdcorner.timestamp_iso(mark))
    calls = []

    def fetch(url, *, site):
        assert site == "lc"
        page = int(parse_qs(urlsplit(url).query)["page"][0])
        calls.append(page)
        if broken and page == 2:
            raise extension_bridge.BridgeFailed("timeout")
        body = json.dumps(
            {
                "status": "ok",
                "result": {
                    "hasMore": page < last_page,
                    "items": [
                        {
                            "id": 21,
                            "timestamp": 1794991483,
                            "node_id": 6,
                            "version": "1",
                        },
                        {
                            "id": 22,
                            "timestamp": 1794991483 - 5 * 86400,
                            "node_id": 212,
                            "version": "2",
                        },
                    ],
                },
            }
        )
        return extension_bridge.BridgeResponse(200, url, body)

    monkeypatch.setattr(extension_bridge, "fetch", fetch)
    if broken:
        with pytest.raises(lewdcorner.LcUpdateError):
            lewdcorner_updates.read_feed(lambda: False)
    else:
        read = lewdcorner_updates.read_feed(lambda: False)
        assert read.items["21"].version == "1"
        lewdcorner_updates.save_feed_cursors(read.cursors)
    assert calls == list(range(1, expected_calls + 1))
    # The page limit stopped a read that never reached the old cursor.
    stopped_early = bool(mark) and expected_calls == 10
    kept = broken or stopped_early
    assert database.get_setting("lc_feed_read_at") == lewdcorner.timestamp_iso(
        mark if kept else 1794991483
    )


def test_switching_thread_or_mode_recomputes_the_winning_version():
    from core import database

    database.init_db()
    f95 = "https://f95zone.to/threads/123/"
    game_id = database.add_game("Game", "", f95, lc_url=URL, lc_mode="on")
    early, late = "2026-11-01T00:00:00Z", "2026-11-10T00:00:00Z"
    assert database.store_thread_update(game_id, "f95", f95, ("0.5", early))
    assert database.store_thread_update(game_id, "lc", URL, ("0.6", late))
    database.update_game(game_id, {"lc_mode": "off"})
    assert database.get_game(game_id)["latest_version"] == "0.5"
    assert database.get_game(game_id)["lc_latest_version"] == "0.6"
    database.update_game(game_id, {"lc_mode": "on"})
    assert database.get_game(game_id)["latest_version"] == "0.6"
    database.update_game(game_id, {"lc_url": "https://lewdcorner.com/threads/1234/"})
    assert database.get_game(game_id)["latest_version"] == "0.5"
    assert database.get_game(game_id)["lc_latest_version"] == ""


@pytest.mark.parametrize(
    ("entry", "usable"),
    [
        ({"version": "0.5", "tier": "Free"}, True),
        ({"version": "1.20", "tier": "Premium"}, True),
        ({"version": "", "tier": "Premium"}, False),
        ({"tier": "Premium"}, False),
        ({"version": "v0.86a", "tier": "Premium", "origin": "import"}, False),
        ({"version": "0.2", "tier": "Free", "origin": "import"}, False),
        ({}, False),
    ],
)
def test_usable_catalog_entry_needs_a_version_and_no_import(entry, usable):
    assert lewdcorner.usable_catalog_entry(entry) is usable


@pytest.mark.parametrize(
    ("heading", "title"),
    [
        ("BreedVille [v0.10.0] [Redsky]", "BreedVille"),
        (
            "Acmesia: Harem [Impregnation] Life [v1.2.0] [opopoworld]",
            "Acmesia: Harem [Impregnation] Life",
        ),
        ("Plain Title", "Plain Title"),
        ("[Only Brackets]", "[Only Brackets]"),
        ("", ""),
    ],
)
def test_page_title_drops_trailing_bracket_groups(heading, title):
    assert lewdcorner.page_title(heading) == title


def test_changing_discovery_keeps_the_winning_version():
    from core import database

    database.init_db()
    database.update_setting("lc_enabled", "1")
    f95 = "https://f95zone.to/threads/123/"
    game_id = database.add_game("Game", "", f95, lc_url=URL)
    lc_only = database.add_game(
        "LC game", "", "", lc_url="https://lewdcorner.com/threads/77/"
    )
    early, late = "2026-11-01T00:00:00Z", "2026-11-10T00:00:00Z"
    assert database.store_thread_update(game_id, "f95", f95, ("0.5", early))
    assert database.store_thread_update(game_id, "lc", URL, ("0.6", late))
    assert database.store_thread_update(
        lc_only, "lc", "https://lewdcorner.com/threads/77/", ("2", late)
    )

    database.update_setting("lc_enabled", "0")
    assert database.refresh_latest_versions() == 0
    stored = database.get_game(game_id)
    assert (stored["latest_version"], stored["latest_site"]) == ("0.6", "lc")
    assert database.get_game(lc_only)["latest_version"] == "2"


def test_init_keeps_imported_lc_default_and_sync_time():
    from contextlib import closing

    from core import database

    database.init_db()
    game_id = database.add_game(
        "Legacy game", "", "https://f95zone.to/threads/123/", lc_url=URL
    )
    assert database.get_game(game_id)["lc_mode"] == "on"
    with closing(database.get_connection()) as conn, conn:
        conn.execute("UPDATE games SET lc_mode = '' WHERE id = ?", (game_id,))
    database.update_setting("sync_local_modified_at", "2026-01-01T00:00:00Z")

    database.init_db()

    assert database.get_game(game_id)["lc_mode"] == ""
    assert database.get_setting("sync_local_modified_at") == "2026-01-01T00:00:00Z"


@pytest.mark.parametrize(
    ("mode", "detected", "expected"),
    [
        ("yes", "", True),
        ("yes", "plus", True),
        ("yes", "standard", True),
        ("no", "", False),
        ("no", "plus", False),
        ("no", "standard", False),
        ("auto", "", False),
        ("auto", "plus", True),
        ("auto", "standard", False),
        ("", "plus", True),
        ("bogus", "plus", True),
        (None, None, False),
    ],
)
def test_plus_effective(mode, detected, expected):
    from core.lewdcorner import plus_effective

    assert plus_effective(mode, detected) is expected


@pytest.mark.parametrize(
    ("names", "ids", "engine"),
    [
        (["ADRIFT"], [None], "ADRIFT"),
        (["Tads"], [None], "Tads"),
        (["Other"], [22], "Others"),
        (["Other"], [29], ""),
        (["Other"], [None], "Others"),
    ],
)
def test_lc_engine_prefixes(names, ids, engine):
    from core.lewdcorner import LcPrefix, prefix_details

    assert (
        prefix_details(
            [
                LcPrefix(name, prefix_id)
                for name, prefix_id in zip(names, ids, strict=True)
            ]
        )[0]
        == engine
    )


@pytest.mark.parametrize(
    ("heading", "expected"),
    [
        ("BreedVille [v0.10.0] [Redsky]", ("BreedVille", "Redsky")),
        ("Game Name [v0.5]", ("Game Name", None)),
        ("Plain title", ("Plain title", None)),
        ("[v1.0] [Dev]", ("[v1.0]", None)),
    ],
)
def test_split_title(heading, expected):
    from core.lewdcorner import page_title, split_title

    title, developer = split_title(heading)
    assert ((title or heading), developer) == expected
    assert page_title(heading) == expected[0]


def test_split_title_cuts_an_overlong_title():
    from core.lewdcorner import MAX_TITLE_CHARS, split_title

    # Uncut, this many spaces keep the title pattern busy for about a minute.
    title, developer = split_title("Game" + " " * 300_000 + "x")
    assert (title, developer) == ("Game", None)
    assert len(split_title("x" * 300_000)[0]) == MAX_TITLE_CHARS


@pytest.mark.parametrize(
    ("body", "status", "expected"),
    [
        (
            '<html data-template="thread_view" data-container-key="node-119" data-logged-in="true">',
            200,
            "plus",
        ),
        (
            '<html data-template="thread_view" data-container-key="node-213" data-logged-in="true">',
            200,
            "plus",
        ),
        ('<html data-template="error" data-logged-in="true">', 403, "standard"),
        (
            '<html data-template="thread_view" data-container-key="node-6" data-logged-in="true">',
            200,
            None,
        ),
        (
            '<html data-template="thread_view" data-container-key="node-119" data-logged-in="false">',
            200,
            None,
        ),
        ('<html data-template="login" data-logged-in="false">', 200, None),
        ('<html data-template="error" data-logged-in="false">', 403, None),
        (
            '<html data-template="thread_view" data-container-key="node-119" data-logged-in="true"><form id="challenge-form">',
            200,
            None,
        ),
        ('<html><form id="challenge-form">', 403, None),
        ('<html data-template="error" data-logged-in="true">', 404, None),
        ('<html data-template="error" data-logged-in="true">', 500, None),
        (
            '<html data-template="thread_view" data-container-key="node-119" data-logged-in="true">',
            500,
            None,
        ),
        ("", 200, None),
    ],
)
def test_tier_signal(body, status, expected):
    from core.lewdcorner import tier_signal

    assert tier_signal(body, status) == expected


def test_thread_page_reads_the_forum_node():
    from pathlib import Path

    from core.lewdcorner import _ThreadPage

    page = _ThreadPage()
    page.feed(
        (
            Path(__file__).parent / "fixtures" / "catalog" / "lc_thread_6.html"
        ).read_text()
    )
    assert page.node == 6


def test_tier_signal_on_saved_standard_pages():
    from pathlib import Path

    from core.lewdcorner import LcUpdateError, parse_thread_page, tier_signal

    fixtures = Path(__file__).parent / "fixtures"
    free = (fixtures / "lc_thread_standard_free.html").read_text()
    plus = (fixtures / "lc_thread_plus_synthetic.html").read_text()
    # A Free thread in the Games forum says nothing about the tier.
    assert tier_signal(free, 200) is None
    # The same page in Games+ (synthetic: no Plus account) means Plus.
    assert tier_signal(plus, 200) == "plus"
    assert tier_signal(plus, 403) is None
    # LC's signed-in 403 error page for a catalog Premium thread means Standard.
    denied = (fixtures / "lc_thread_standard_plus_denied.html").read_text()
    assert tier_signal(denied, 403) == "standard"
    assert tier_signal(denied, 200) is None
    with pytest.raises(LcUpdateError) as error:
        parse_thread_page(denied, 403)
    assert error.value.code == "lc_plus_required"
    # The forum check does not change what the thread page parser reads.
    assert parse_thread_page(free, 200) == parse_thread_page(plus, 200)
    assert parse_thread_page(free, 200).version == "Release 10"


def test_feed_parser_reads_the_compact_format():
    from pathlib import Path

    samples = Path(__file__).parent / "fixtures" / "catalog"
    page = lewdcorner.parse_feed_page(
        (samples / "lc_latest_page_compact.json").read_text()
    )
    assert len(page.items) == 90 and page.has_more
    item = page.items["2532"]
    assert item.version == "Season 3 - 0.19"
    assert item.at == lewdcorner.timestamp_iso(1796284058) == page.newest_at
    assert not item.premium
    assert item.prefixes == (
        lewdcorner.LcPrefix("Ren'Py"),
        lewdcorner.LcPrefix("DAZ"),
        lewdcorner.LcPrefix("Blender"),
    )
    assert lewdcorner.prefix_details(item.prefixes)[0] == "Ren'Py"
    # The "Other" render style never names the engine; the "Other" engine does.
    render_other = page.items["22458"].prefixes
    assert lewdcorner.LcPrefix("Other", 29) in render_other
    assert lewdcorner.prefix_details(render_other)[0] == "Ren'Py"
    assert lewdcorner.prefix_details(page.items["2287"].prefixes)[0] == "Others"
    engine, flags = lewdcorner.prefix_details(page.items["26010"].prefixes)
    assert engine == "Others" and flags.completed


def test_a_feed_page_of_unreadable_items_fails():
    import json

    def body(items):
        return json.dumps({"status": "ok", "result": {"items": items, "hasMore": True}})

    with pytest.raises(lewdcorner.LcUpdateError) as error:
        lewdcorner.parse_feed_page(body([{"id": 1, "name": "x", "ts2": 5}]))
    assert error.value.code == "lc_extract_failed"
    # An empty page and a page of other forums are not a format change.
    assert lewdcorner.parse_feed_page(body([])).items == {}
    other_forum = {"id": 1, "title": "x", "node_id": 215, "timestamp": 5}
    assert lewdcorner.parse_feed_page(body([other_forum])).items == {}


def test_an_explicit_lc_choice_is_stored_in_the_form_older_wlib_reads():
    from core import database

    database.init_db()
    f95 = "https://f95zone.to/threads/123/"
    game_id = database.add_game("Game", "", f95, lc_url=URL)
    assert database.get_game(game_id)["lc_mode"] == "on"
    database.update_game(game_id, {"lc_mode": "off"})
    # An older UI that sends Default writes "on": "" with an F95 thread would
    # make wLib 1.1.0 ignore the thread while its switch is off.
    database.update_game(game_id, {"lc_mode": ""})
    assert database.get_game(game_id)["lc_mode"] == "on"
    database.update_game(game_id, {"lc_url": URL, "lc_mode": ""})
    assert database.get_game(game_id)["lc_mode"] == "on"
    assert lewdcorner.legacy_lc_active(database.get_game(game_id), False)
    local = database.add_game("Local", "")
    database.update_game(local, {"lc_mode": "on"})
    assert database.get_game(local)["lc_mode"] == ""


@pytest.mark.parametrize(
    ("sample", "total"),
    [("lc_latest_page.json", 9443), ("lc_latest_page_compact.json", 9437)],
)
def test_feed_parser_reads_the_total(sample, total):
    import json
    from pathlib import Path

    body = (Path(__file__).parent / "fixtures" / "catalog" / sample).read_text()
    assert lewdcorner.parse_feed_page(body).total == total
    payload = json.loads(body)
    for unusable in ("9443", 9443.5, True, None, -1):
        payload["result"]["total"] = unusable
        assert lewdcorner.parse_feed_page(json.dumps(payload)).total is None
    del payload["result"]["total"]
    assert lewdcorner.parse_feed_page(json.dumps(payload)).total is None


FEED_AT = 1794991483
GAMES_TOTAL = 9291
EVERY_THREAD = 10431


def _feed_entry(thread_id, version="1", at=FEED_AT, *, plus=False):
    return {"id": thread_id, "t": "Game", "v": version, "ts": at, "p": plus}


def _feed_page(*items, total: object = GAMES_TOTAL, more=False):
    import json

    result = {"items": list(items), "hasMore": more}
    if total != "missing":
        result["total"] = total
    return json.dumps({"status": "ok", "result": result})


def _serve_feeds(monkeypatch, feeds, *, ai_support=True):
    """Serve `feeds[category][page - 1]` (the last page repeats).

    An exception is raised instead. Returns the requested (category, page) list."""
    import re

    from core import database, extension_bridge

    database.init_db()
    calls = []

    def answer(url, categories):
        match = re.fullmatch(
            r"https://lewdcorner\.com/latest-updates/api\?page=(\d+)&per_page=90"
            + r"&cat=(Games|AI|AI%2B)&sort=date",
            url,
        )
        assert match is not None, url
        page, category = int(match[1]), match[2]
        assert category in categories
        calls.append((category, page))
        pages = feeds[category]
        body = pages[min(page, len(pages)) - 1]
        if isinstance(body, Exception):
            raise body
        return extension_bridge.BridgeResponse(200, url, body)

    monkeypatch.setattr(
        extension_bridge, "fetch", lambda url, *, site: answer(url, {"Games"})
    )
    monkeypatch.setattr(
        extension_bridge, "fetch_lc_ai_feed", lambda url: answer(url, {"AI", "AI%2B"})
    )
    monkeypatch.setattr(extension_bridge, "can_fetch_lc_ai_feed", lambda: ai_support)
    return calls


def _good_feeds():
    return {
        "Games": [_feed_page(_feed_entry(1, "1.0"), _feed_entry(9, "games"))],
        "AI": [
            _feed_page(
                _feed_entry(2, "2.0", FEED_AT - 10), _feed_entry(9, "ai"), total=1306
            )
        ],
        "AI%2B": [_feed_page(_feed_entry(3, "3.0", FEED_AT - 20, plus=True), total=35)],
    }


def _versions(read):
    return {thread_id: item.version for thread_id, item in read.items.items()}


def test_feed_read_covers_the_ai_categories_in_order(monkeypatch):
    from core import lewdcorner_updates

    calls = _serve_feeds(monkeypatch, _good_feeds())
    read = lewdcorner_updates.read_feed(lambda: False)
    assert calls == [("Games", 1), ("AI", 1), ("AI%2B", 1)]
    # A thread in two categories keeps the values of the first one.
    assert _versions(read) == {"1": "1.0", "9": "games", "2": "2.0", "3": "3.0"}
    assert read.cursors == {
        "lc_feed_read_at": lewdcorner.timestamp_iso(FEED_AT),
        "lc_feed_read_at_ai": lewdcorner.timestamp_iso(FEED_AT),
        "lc_feed_read_at_ai_plus": lewdcorner.timestamp_iso(FEED_AT - 20),
    }


def test_feed_read_with_an_older_extension_requests_only_games(monkeypatch, caplog):
    from core import lewdcorner_updates

    calls = _serve_feeds(monkeypatch, _good_feeds(), ai_support=False)
    with caplog.at_level("INFO"):
        read = lewdcorner_updates.read_feed(lambda: False)
    assert calls == [("Games", 1)]
    assert set(read.items) == {"1", "9"} and set(read.cursors) == {"lc_feed_read_at"}
    notes = [r for r in caplog.records if "AI update feeds" in r.getMessage()]
    assert [record.levelname for record in notes] == ["INFO"]


def test_failed_games_feed_requests_no_ai_category(monkeypatch):
    from core import extension_bridge, lewdcorner_updates

    feeds = _good_feeds() | {"Games": [extension_bridge.BridgeFailed("timeout")]}
    calls = _serve_feeds(monkeypatch, feeds)
    with pytest.raises(lewdcorner.LcUpdateError):
        _ = lewdcorner_updates.read_feed(lambda: False)
    assert calls == [("Games", 1)]


@pytest.mark.parametrize("total", ["missing", "9291", 0])
def test_games_feed_without_a_total_requests_no_ai_category(monkeypatch, total):
    from core import lewdcorner_updates

    feeds = _good_feeds() | {"Games": [_feed_page(_feed_entry(1), total=total)]}
    calls = _serve_feeds(monkeypatch, feeds)
    read = lewdcorner_updates.read_feed(lambda: False)
    assert calls == [("Games", 1)]
    assert set(read.items) == {"1"} and set(read.cursors) == {"lc_feed_read_at"}


@pytest.mark.parametrize(
    ("category", "pages"),
    [
        ("AI", [_feed_page(_feed_entry(2), total=EVERY_THREAD)]),
        ("AI", [_feed_page(_feed_entry(2), total=GAMES_TOTAL // 2 + 1)]),
        ("AI", [_feed_page(_feed_entry(2), total="missing")]),
        ("AI", [_feed_page(total=0)]),
        (
            "AI",
            [
                _feed_page(_feed_entry(2), total=1306, more=True),
                _feed_page(_feed_entry(4), total=EVERY_THREAD),
            ],
        ),
        ("AI%2B", [_feed_page(_feed_entry(3, plus=True), total=EVERY_THREAD)]),
        ("AI%2B", [_feed_page(_feed_entry(3, plus=True), total="missing")]),
        (
            "AI%2B",
            [_feed_page(_feed_entry(3, plus=True), _feed_entry(4), total=35)],
        ),
        ("AI%2B", [_feed_page(_feed_entry(3, plus=True), total=0)]),
    ],
)
def test_wrong_ai_answer_is_refused(monkeypatch, caplog, category, pages):
    from core import lewdcorner_updates

    calls = _serve_feeds(monkeypatch, _good_feeds() | {category: pages})
    read = lewdcorner_updates.read_feed(lambda: False)
    # The other AI category is still read.
    assert ("AI", 1) in calls and calls[-1] == ("AI%2B", 1)
    assert calls.count((category, 1)) == 1
    refused, kept = (
        ({"2", "4"}, {"1", "9", "3"})
        if category == "AI"
        else ({"3", "4"}, {"1", "9", "2"})
    )
    assert set(read.items) == kept and not refused & set(read.items)
    keys = {"AI": "lc_feed_read_at_ai", "AI%2B": "lc_feed_read_at_ai_plus"}
    assert set(read.cursors) == {"lc_feed_read_at", *keys.values()} - {keys[category]}
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    name = category.replace("%2B", "+")
    assert len(warnings) == 1 and f"feed {name} refused" in warnings[0]


def test_an_ai_total_just_under_half_of_games_is_accepted(monkeypatch):
    from core import lewdcorner_updates

    feeds = _good_feeds() | {"AI": [_feed_page(_feed_entry(2), total=GAMES_TOTAL // 2)]}
    _ = _serve_feeds(monkeypatch, feeds)
    assert "2" in lewdcorner_updates.read_feed(lambda: False).items


@pytest.mark.parametrize("failure", ["timeout", "disconnect", "signed_out", "broken"])
def test_failed_ai_category_ends_the_ai_reads(monkeypatch, caplog, failure):
    from core import extension_bridge, lewdcorner_updates

    answer = {
        "timeout": extension_bridge.BridgeFailed("extension did not answer in time"),
        "disconnect": extension_bridge.BridgeUnavailable("extension disconnected"),
        "signed_out": "<html>Login</html>",
        "broken": "{}",
    }[failure]
    calls = _serve_feeds(monkeypatch, _good_feeds() | {"AI": [answer]})
    read = lewdcorner_updates.read_feed(lambda: False)
    assert calls == [("Games", 1), ("AI", 1)]
    assert _versions(read) == {"1": "1.0", "9": "games"}
    assert set(read.cursors) == {"lc_feed_read_at"}
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1 and "feed AI failed" in warnings[0]


def test_empty_ai_plus_is_no_failure(monkeypatch, caplog):
    from core import lewdcorner_updates

    calls = _serve_feeds(monkeypatch, _good_feeds() | {"AI%2B": [_feed_page(total=0)]})
    read = lewdcorner_updates.read_feed(lambda: False)
    assert calls[-1] == ("AI%2B", 1)
    assert set(read.items) == {"1", "9", "2"}
    assert set(read.cursors) == {"lc_feed_read_at", "lc_feed_read_at_ai"}
    assert not [r for r in caplog.records if r.levelname == "WARNING"]


def test_ai_failure_on_page_two_drops_only_that_category(monkeypatch):
    from core import extension_bridge, lewdcorner_updates

    feeds = _good_feeds() | {
        "AI": [
            _feed_page(_feed_entry(2), total=1306, more=True),
            extension_bridge.BridgeFailed("timeout"),
        ]
    }
    calls = _serve_feeds(monkeypatch, feeds)
    read = lewdcorner_updates.read_feed(lambda: False)
    assert calls == [("Games", 1), ("AI", 1), ("AI", 2)]
    assert set(read.items) == {"1", "9"}
    assert set(read.cursors) == {"lc_feed_read_at"}


def test_page_limit_and_cursor_are_per_category(monkeypatch):
    from core import database, lewdcorner_updates

    old = FEED_AT - 100
    feeds = {
        "Games": [_feed_page(_feed_entry(1), more=True)],
        "AI": [_feed_page(_feed_entry(2), total=1306, more=True)],
        "AI%2B": [_feed_page(_feed_entry(3, plus=True), total=1306, more=True)],
    }
    calls = _serve_feeds(monkeypatch, feeds)
    # `AI` was read long ago; the page limit stops it before its cursor.
    database.update_setting("lc_feed_read_at_ai", lewdcorner.timestamp_iso(old))
    read = lewdcorner_updates.read_feed(lambda: False)
    assert calls == [(category, page) for category in feeds for page in range(1, 11)]
    assert set(read.items) == {"1", "2", "3"}
    assert set(read.cursors) == {"lc_feed_read_at", "lc_feed_read_at_ai_plus"}


def test_each_category_stops_at_its_own_cursor(monkeypatch):
    from core import database, lewdcorner_updates

    def pages(plus=False, **kwargs):
        return [
            _feed_page(
                _feed_entry(n, at=FEED_AT - n * 100, plus=plus), more=True, **kwargs
            )
            for n in range(1, 11)
        ]

    feeds = {
        "Games": pages(),
        "AI": pages(total=1306),
        "AI%2B": pages(plus=True, total=35),
    }
    calls = _serve_feeds(monkeypatch, feeds)
    for key, age in (("", 150), ("_ai", 350), ("_ai_plus", 50)):
        database.update_setting(
            f"lc_feed_read_at{key}", lewdcorner.timestamp_iso(FEED_AT - age)
        )
    _ = lewdcorner_updates.read_feed(lambda: False)
    counts = {name: sum(call[0] == name for call in calls) for name in feeds}
    assert counts == {"Games": 2, "AI": 4, "AI%2B": 1}


def test_cancel_during_the_ai_read_gives_an_empty_read(monkeypatch):
    from core import lewdcorner_updates

    calls = _serve_feeds(monkeypatch, _good_feeds())
    read = lewdcorner_updates.read_feed(lambda: len(calls) >= 2)
    assert calls == [("Games", 1), ("AI", 1)]
    assert not read.items and not read.cursors
