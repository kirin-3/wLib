from pathlib import Path

import pytest

from core.download_links import classify_build, parse_download_links

FIXTURES = Path(__file__).parent / "fixtures" / "f95_download_links"


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Win - Update Only", ("windows", "patch")),
        ("Win x64", ("windows", "full")),
        ("PC - Android", ("android", "full")),
        ("Linux hotfix", ("linux", "patch")),
        ("Win/Linux", ("windows/linux", "full")),
        ("Android", ("android", "full")),
        ("APK", ("android", "full")),
        ("Patch - APK", ("android", "patch")),
        ("iOS (IPA)", ("ios", "full")),
        ("iPhone", ("ios", "full")),
        ("iPad", ("ios", "full")),
    ],
)
def test_classify(label, expected):
    assert classify_build(label) == expected


def test_signed_in_first_post():
    result = parse_download_links((FIXTURES / "signed_in.html").read_text())
    assert result["signed_in"] is True
    assert result["version"] == "v0.5.8"
    builds = result["builds"]
    assert builds[0]["platform"] == "windows/linux"
    assert builds[0]["mirrors"][0]["host"] == "pixeldrain"
    assert "&k=fake" in builds[0]["mirrors"][0]["url"]
    assert any(b["section"] == "Season 2" and b["kind"] == "patch" for b in builds)
    assert {"mac", "android"} <= {b["platform"] for b in builds}
    mirrors = [m for b in builds for m in b["mirrors"]]
    assert len(mirrors) == 7
    assert [m["part"] for m in mirrors if m["split"]] == ["Part 1", "Part 2"]
    assert any(
        b["section"] == "Part 3" and not b["mirrors"][0]["split"] for b in builds
    )


@pytest.mark.parametrize(
    ("title", "version"),
    [
        # A developer whose name starts with a digit is not the version.
        ("Game [Final] [395games]", "Final"),
        ("Game [S2 E3] [2D Studio]", "S2 E3"),
        ("Game [v0.5.8] [395games]", "v0.5.8"),
        ("Game [2026-10-08] [Dev]", "2026-10-08"),
        ("Game [v1.0.0-beta2] [Dev]", "v1.0.0-beta2"),
        ("Game [Ch.2 v1.0] [Dev]", "Ch.2 v1.0"),
        ("Game [b12 &amp; DLC] [Dev]", "b12 & DLC"),
        ("Game v1.5 [395games]", "1.5"),
        ("Game [v0.6 Part 2] [Dev]", "v0.6 Part 2"),
        ("Game [Version 4.5] [Dev]", "4.5"),
        ("Game [395games]", "Unknown"),
        (
            '<a class="labelLink"><span>VN</span></a><span class="label-append">'
            + "&nbsp;</span>[Group] Game [Final] [395games]",
            "Final",
        ),
    ],
)
def test_title_version_is_the_one_the_update_check_reads(title, version):
    from core.scraper import Scraper
    from core.versions import same_version

    html = f'<h1 class="p-title-value">{title}</h1>'
    assert parse_download_links(html)["version"] == version
    assert same_version(Scraper()._thread_version(html), version)


def test_no_heading_and_guest():
    result = parse_download_links((FIXTURES / "no_heading.html").read_text())
    assert len(result["builds"][0]["mirrors"]) == 2
    assert not parse_download_links((FIXTURES / "guest.html").read_text())["signed_in"]


def test_links_inside_bold_rows_and_host_hints():
    result = parse_download_links((FIXTURES / "bold_rows.html").read_text())
    assert result["version"] == "Ch.2 v1.0"
    builds = {(b["label"], b["kind"]): b for b in result["builds"]}
    mirrors = [m for b in result["builds"] for m in b["mirrors"]]
    assert all("overview" not in m["url"] for m in mirrors)
    assert all("itch.io" not in m["url"] for m in mirrors)
    win_linux = builds[("Win/Linux", "full")]
    assert [m["host"] for m in win_linux["mirrors"]] == ["megaup.net", "mega"]
    assert win_linux["platform"] == "windows/linux"
    assert [m["host"] for m in builds[("Mac", "full")]["mirrors"]] == ["buzzheavier"]
    win = builds[("Win", "full")]
    assert [(m["host"], m["part"], m["split"]) for m in win["mirrors"][:2]] == [
        ("gofile", "Part 1", True),
        ("gofile", "Part 2", True),
    ]
    assert any(m["host"] == "attachments.f95zone.to" for m in mirrors)
    extra = builds[("Win/Linux", "extra")]
    assert extra["mirrors"][0]["host"] == "pixeldrain"


def test_bold_separator_text_is_not_a_heading():
    html = (
        '<html data-logged-in="true"><article class="message-threadStarterPost"><div class="bbWrapper">'
        '<b>DOWNLOAD</b><br><b>Season 2</b><br><b>Linux: <a href="https://pixeldrain.com/u/a">PD</a> - '
        '<a href="https://mega.nz/file/b#c">MEGA</a></b></div></article></html>'
    )
    builds = parse_download_links(html)["builds"]
    assert len(builds) == 1
    assert builds[0]["section"] == "Season 2" and builds[0]["label"] == "Linux"
    assert [m["host"] for m in builds[0]["mirrors"]] == ["pixeldrain", "mega"]


def test_mirror_url_is_decoded_once():
    html = (
        '<html data-logged-in="true"><article class="message-threadStarterPost">'
        '<div class="bbWrapper"><b>DOWNLOAD</b><br><b>Windows</b>: '
        '<a href="https://example.com/g.zip?dl=1&amp;param=2&amp;not=3&amp;amp=4">Mirror</a>'
        "</div></article></html>"
    )
    mirror = parse_download_links(html)["builds"][0]["mirrors"][0]
    assert mirror["url"] == "https://example.com/g.zip?dl=1&param=2&not=3&amp=4"


def test_domains_the_download_adapters_reject_are_not_named_as_in_app_hosts():
    from core import update_downloads

    html = (
        '<html data-logged-in="true"><article class="message-threadStarterPost"><div class="bbWrapper">'
        '<b>DOWNLOAD</b><br><b>Win: <a href="https://mega.nz/file/a#b">MEGA</a> - '
        '<a href="https://mega.io/file/c#d">MEGA</a> - <a href="https://bzzhr.co/e">BZZHR</a> - '
        '<a href="https://1fichier.com/?abc">1fichier</a> - '
        '<a href="https://krakenfiles.com/view/abc/file.html">KrakenFiles</a></b>'
        "</div></article></html>"
    )
    mirrors = parse_download_links(html)["builds"][0]["mirrors"]
    assert [m["host"] for m in mirrors] == [
        "mega",
        "mega.io",
        "bzzhr.co",
        "1fichier",
        "krakenfiles",
    ]
    assert [update_downloads._in_app(m["host"], m["url"]) for m in mirrors] == [
        True,
        False,
        False,
        False,
        False,
    ]


def test_lc_downloads():
    result = parse_download_links(
        (FIXTURES.parent / "lc_thread_downloads.html").read_text(), "lc"
    )
    assert result["signed_in"] and result["version"] == "1.20"
    assert [build["platform"] for build in result["builds"]] == ["windows", "linux"]
    for build in result["builds"]:
        assert [mirror["host"] for mirror in build["mirrors"]] == [
            "pixeldrain",
            "mega",
            "gofile",
            "buzzheavier",
            "mixdrop",
        ]
        assert all(
            "proxy-leak.invalid" not in mirror["url"] for mirror in build["mirrors"]
        )
        assert all("/threads/" not in mirror["url"] for mirror in build["mirrors"])
        assert build["mirrors"][0]["url"].startswith(
            "https://lewdcorner.com/masked/out?"
        )


def test_lc_title_fallback_and_hidden_links():
    html = (
        (FIXTURES.parent / "lc_thread_downloads_guest.html")
        .read_text()
        .replace('data-logged-in="false"', 'data-logged-in="true"')
    )
    result = parse_download_links(html, "lc")
    assert not result["signed_in"] and not result["builds"]
    assert (
        parse_download_links(
            '<h1 class="p-title-value">Example Game [v1.2.0]</h1>', "lc"
        )["version"]
        == "v1.2.0"
    )


@pytest.mark.parametrize(
    ("status", "body", "code"),
    [
        (200, "lc_thread_downloads.html", ""),
        (200, "lc_thread_downloads_guest.html", "lc_login_required"),
        (
            200,
            '<html data-template="login" data-logged-in="false">',
            "lc_login_required",
        ),
        (403, '<html data-template="error" data-logged-in="true">', "lc_plus_required"),
        (403, '<html><form id="challenge-form">', "blocked"),
        (404, "", "not_found"),
        (None, "", "lc_extension_unavailable"),
    ],
)
def test_fetch_lc_download_links(monkeypatch, status, body, code):
    from core import extension_bridge, scraper

    canonical = "https://lewdcorner.com/threads/25467/"

    def fake_fetch(url, *, site):
        assert site == "lc" and url == canonical
        if status is None:
            raise extension_bridge.BridgeUnavailable("no extension")
        html = (FIXTURES.parent / body).read_text() if body.endswith(".html") else body
        return extension_bridge.BridgeResponse(status, canonical, html)

    monkeypatch.setattr(extension_bridge, "fetch", fake_fetch)
    result = scraper.fetch_thread_download_links(
        "https://lewdcorner.com/threads/example.25467/", "lc"
    )
    assert result["success"] == (not code)
    if code:
        assert result["code"] == code and "builds" not in result
    else:
        assert len(result["builds"]) == 2 and result["version"] == "1.20"


def test_lc_download_links_parse_the_thread_page_once(monkeypatch):
    from core import extension_bridge, lewdcorner, scraper

    html = (FIXTURES.parent / "lc_thread_downloads.html").read_text()
    canonical = "https://lewdcorner.com/threads/25467/"
    monkeypatch.setattr(
        extension_bridge,
        "fetch",
        lambda url, *, site: extension_bridge.BridgeResponse(200, canonical, html),
    )
    calls = []
    real = lewdcorner.parse_thread_page
    monkeypatch.setattr(
        lewdcorner,
        "parse_thread_page",
        lambda *args, **kwargs: calls.append(1) or real(*args, **kwargs),
    )
    result = scraper.fetch_thread_download_links(canonical, "lc")
    assert result["success"] and result["version"] == "1.20" and len(calls) == 1
    # An empty version from the first parse falls back to the title.
    assert (
        parse_download_links(
            '<h1 class="p-title-value">Example Game [v1.2.0]</h1>',
            "lc",
            page_version="",
        )["version"]
        == "v1.2.0"
    )


def test_lc_downloads_from_real_page_markup():
    # Cut from a signed-in LC page: custom fields come before the post body,
    # and every masked link carries a proxy attribute that must stay unread.
    result = parse_download_links(
        (FIXTURES.parent / "lc_thread_downloads_real.html").read_text(), "lc"
    )
    assert result["signed_in"] and result["version"] == "v0.10.0"
    assert [(build["label"], build["platform"]) for build in result["builds"]] == [
        ("Win", "windows"),
        ("Linux", "linux"),
        ("Android", "android"),
    ]
    for build in result["builds"]:
        assert [mirror["host"] for mirror in build["mirrors"]] == [
            "pixeldrain",
            "buzzheavier",
            "vikingfile",
            "datanodes",
            "mixdrop",
        ]
        urls = [mirror["url"] for mirror in build["mirrors"]]
        assert all(
            url.startswith("https://lewdcorner.com/masked/out?") for url in urls[:4]
        )
        assert urls[4].startswith("https://mxdrop.sx/f/")
        assert not any("proxy" in url or "attachments" in url for url in urls)


def _spoiler(title, body):
    return (
        '<div class="bbCodeSpoiler"><button type="button" class="button bbCodeSpoiler-button">'
        f'<span class="button-text"><span>Spoiler: <span class="bbCodeSpoiler-button-title">{title}</span>'
        f'</span></span></button><div class="bbCodeSpoiler-content">{body}</div></div>'
    )


def _post(body, version="v0.21"):
    return (
        f'<html data-logged-in="true"><h1 class="p-title-value">Game [{version}] [Dev]</h1>'
        f'<article class="message-threadStarterPost"><div class="bbWrapper">{body}</div></article></html>'
    )


@pytest.mark.parametrize(
    ("title", "version", "expected"),
    [
        ("Part 7", "v0.21", "part"),
        ("Before the Tech Update (v0.20.16)", "v0.21", "old"),
        ("Episode 2 (v0.21)", "v0.21", "ignore"),
        ("Episode 2 (v0.21)", "0.21", "ignore"),
        ("Old Versions", "v0.21", "old"),
        ("Previous builds", "v0.21", "old"),
        ("Legacy", "v0.21", "old"),
        ("2024-05-01 build", "v0.21", "old"),
        ("01.05.2024 build", "v0.21", "old"),
        ("Downloads v0.5", "v0.21", "download"),
        ("Changelog", "v0.21", "ignore"),
        ("Installation", "v0.21", "ignore"),
        ("Compressed (1.5 GB)", "v0.21", "ignore"),
        ("Win (2.25 GiB)", "v0.21", "ignore"),
        ("", "v0.21", "ignore"),
    ],
)
def test_spoiler_title_kind(title, version, expected):
    from core.download_links import spoiler_title_kind

    assert spoiler_title_kind(title, version) == expected


def test_installation_spoiler_names_no_build():
    html = _post(
        _spoiler("Installation", "Extract and run.")
        + '<b>DOWNLOAD</b><br><b>Win</b>: <a href="https://mega.nz/file/a#b">MEGA</a>'
    )
    builds = parse_download_links(html)["builds"]
    assert [(b["label"], b["section"], b["kind"]) for b in builds] == [
        ("Win", "", "full")
    ]


def test_current_build_after_old_version_spoiler():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _spoiler(
            "Before the Tech Update (v0.20.16)",
            'Win: <a href="https://mega.nz/file/old#k">MEGA</a>',
        )
        + '<b>Win</b>: <a href="https://mega.nz/file/new#k">MEGA</a>'
    )
    builds = parse_download_links(html)["builds"]
    assert [(b["label"], b["section"], b["kind"]) for b in builds] == [
        ("Win", "Before the Tech Update (v0.20.16)", "old"),
        ("Win", "", "full"),
    ]
    full = builds[1]
    # The old MEGA link listed first no longer joins the current build.
    assert [m["url"] for m in full["mirrors"]] == ["https://mega.nz/file/new#k"]


def test_part_spoilers_give_two_builds():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _spoiler("Part 7", '<b>Win</b>: <a href="https://mega.nz/file/p7#k">MEGA</a>')
        + _spoiler("Part 8", '<b>Win</b>: <a href="https://mega.nz/file/p8#k">MEGA</a>')
    )
    builds = parse_download_links(html)["builds"]
    assert [(b["section"], b["platform"], b["kind"]) for b in builds] == [
        ("Part 7", "windows", "full"),
        # Another part than the current one is not the thread's release.
        ("Part 8", "windows", "episode"),
    ]


def test_same_platform_inside_and_outside_old_spoiler():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _spoiler(
            "Old Versions", '<b>Win</b>: <a href="https://mega.nz/file/old#k">MEGA</a>'
        )
        + '<b>Win</b>: <a href="https://mega.nz/file/new#k">MEGA</a>'
    )
    builds = parse_download_links(html)["builds"]
    assert [(b["kind"], b["platform"], len(b["mirrors"])) for b in builds] == [
        ("old", "windows", 1),
        ("full", "windows", 1),
    ]


def test_patch_inside_old_spoiler_is_old():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _spoiler(
            "Old Versions",
            '<b>Win - Update Only</b>: <a href="https://mega.nz/file/old#k">MEGA</a>',
        )
    )
    assert [b["kind"] for b in parse_download_links(html)["builds"]] == ["old"]


def test_spoiler_with_current_version_is_not_old():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _spoiler(
            "Episode 2 (v0.21)",
            '<b>Win</b>: <a href="https://mega.nz/file/e2#k">MEGA</a>',
        ),
        version="0.21",
    )
    assert [b["kind"] for b in parse_download_links(html)["builds"]] == ["full"]


def test_lc_reads_spoilers_the_same_way():
    body = (
        "<b>DOWNLOAD</b><br>"
        + _spoiler(
            "Old Versions", '<b>Win</b>: <a href="https://mega.nz/file/old#k">MEGA</a>'
        )
        + '<b>Win</b>: <a href="https://mega.nz/file/new#k">MEGA</a>'
    )
    html = _post(body).replace(
        '<article class="message-threadStarterPost">',
        '<article class="message message--post">',
    )
    f95 = parse_download_links(_post(body))["builds"]
    lc = parse_download_links(html, "lc", page_version="v0.21")["builds"]
    assert [
        (b["kind"], b["section"], [m["url"] for m in b["mirrors"]]) for b in lc
    ] == [(b["kind"], b["section"], [m["url"] for m in b["mirrors"]]) for b in f95]


def test_spoiler_in_hidden_quote_copy_is_not_read():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + '<span class="u-hidden">'
        + _spoiler("Old Versions", "Win: ")
        + "</span>"
        + '<b>Win</b>: <a href="https://mega.nz/file/new#k">MEGA</a>'
    )
    builds = parse_download_links(html)["builds"]
    assert [(b["label"], b["section"], b["kind"]) for b in builds] == [
        ("Win", "", "full")
    ]


def test_hidden_regions_and_trap_links_are_skipped():
    html = _post(
        "<b>DOWNLOAD</b><br><b>Win</b>: "
        '<div aria-hidden="true"><a href="https://mega.nz/file/aria#k">MEGA</a></div>'
        '<div class="u-hidden"><a href="https://gofile.io/d/uhid">GoFile</a></div>'
        '<a href="https://pixeldrain.com/u/trap" tabindex="-1">Pixeldrain</a>'
        '<a href="https://pixeldrain.com/u/real">'
        '<img aria-hidden="true" src="icon.png">'
        '<i class="fa" aria-hidden="true">icon</i>Pixeldrain</a>'
    )
    builds = parse_download_links(html)["builds"]
    assert len(builds) == 1
    assert [(m["url"], m["host"], m["label"]) for m in builds[0]["mirrors"]] == [
        ("https://pixeldrain.com/u/real", "pixeldrain", "Pixeldrain")
    ]


@pytest.mark.parametrize(
    ("label", "expected_host"),
    [
        ("1fichier", "1fichier"),
        ("Krakenfiles", "krakenfiles"),
        ("Files.fm", "filesfm"),
        ("MEGA", "mega"),
        ("Google Drive", "gdrive"),
        ("Download", "unknown"),
        ("Download files", "unknown"),
    ],
)
def test_masked_link_without_favicon_names_host_from_label(label, expected_host):
    html = _post(
        "<b>DOWNLOAD</b><br><b>Win</b>: "
        f'<a href="https://f95zone.to/dl/1/?k=abc">{label}</a>'
    )
    mirror = parse_download_links(html)["builds"][0]["mirrors"][0]
    assert mirror["host"] == expected_host


def test_headingless_post_starts_at_newly_known_host():
    html = _post(
        '<a href="https://example.com/blog">Blog</a><br>'
        '<b>APK</b>: <a href="https://1fichier.com/?xyz">1fichier</a>'
    )
    builds = parse_download_links(html)["builds"]
    assert len(builds) == 1
    assert builds[0]["platform"] == "android"
    assert [m["host"] for m in builds[0]["mirrors"]] == ["1fichier"]


def test_elements_collects_plain_text_lines():
    from core.download_links import _Elements

    html = _post(
        "<b>DOWNLOAD</b><br>"
        '<b>Win</b>: <a href="https://mega.nz/file/a#b">MEGA</a><br>'
        '<span class="u-hidden">Password: hidden-secret</span>'
        "<p>Password:</p>"
        + _spoiler(
            "Password",
            '<div class="bbCodeBlock-title">Code:</div>'
            "<pre><code>mysecret\nline2</code></pre>",
        )
    )
    parser = _Elements()
    parser.feed(html)
    assert parser.lines == [
        "DOWNLOAD",
        "Win: MEGA",
        "Password:",
        "Code:",
        "mysecret",
        "line2",
    ]


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (["DOWNLOAD", "Password: f95zone"], "f95zone"),
        (["DOWNLOAD", "Password:", "Spoiler: Password", "gamepass123"], "gamepass123"),
        (
            ["DOWNLOAD", "Password:", "Code:", "Click to expand...", "secret42"],
            "secret42",
        ),
        (["DOWNLOAD", "Пароль на архив: abc123"], "abc123"),
        (["DOWNLOAD", "Pass - dashpass"], "dashpass"),
        (["DOWNLOAD", "pwd=eqpass"], "eqpass"),
        (["DOWNLOAD", "Archive password: archpass"], "archpass"),
        (["DOWNLOAD", "Password: none", "Win: MEGA"], ""),
        (["DOWNLOAD", "Password: N/A"], ""),
        (["DOWNLOAD", "Password: not required"], ""),
        (["DOWNLOAD", "Password: see below", "Win: MEGA"], ""),
        (["DOWNLOAD", "Password: in spoiler", "Win: MEGA"], ""),
        (["DOWNLOAD", 'Password: "my game 2"'], "my game 2"),
        (["DOWNLOAD", "Pass: xyz789 (case sensitive)"], "xyz789"),
        (["DOWNLOAD", "Password: f95zone."], "f95zone"),
        (["DOWNLOAD", "Win: MEGA"], ""),
        (["DOWNLOAD", "Password: https://example.com/pass"], ""),
        (["DOWNLOAD", "Password: " + "a" * 129], ""),
        (["DOWNLOAD", "Password: " + "a" * 128], "a" * 128),
        (["Password: before", "DOWNLOAD", "Win: MEGA"], "before"),
        (["Password: before", "DOWNLOAD", "Password: after"], "after"),
        (["Season Pass: included", "DOWNLOAD", "Win: MEGA"], ""),
        (["DOWNLOAD", "Battle pass - free"], ""),
        (["DOWNLOAD", "Rar pass: rarpw"], "rarpw"),
        (["DOWNLOAD", "• PW: bulletpw"], "bulletpw"),
        (["DOWNLOAD", "Password:", "Win: MEGA - PIXELDRAIN"], ""),
        (["DOWNLOAD", "Password:", "Pass: inner"], "inner"),
        (["Password:", "DOWNLOAD", "Win: MEGA"], ""),
        (
            ["DOWNLOAD", "Password:", "Spoiler", "Code:", "Click to expand...", "deep"],
            "deep",
        ),
    ],
)
def test_find_archive_password(lines, expected):
    from core.download_links import find_archive_password

    assert find_archive_password(lines) == expected


def test_parse_download_links_extracts_archive_password_for_f95_and_lc():
    f95_html = _post(
        '<b>DOWNLOAD</b><br><b>Win</b>: <a href="https://mega.nz/file/a#b">MEGA</a><br>'
        "<b>Password:</b><br>" + _spoiler("Password", "gamepass123")
    )
    f95 = parse_download_links(f95_html)
    assert f95["archive_password"] == "gamepass123"

    lc_html = _post(
        '<b>DOWNLOAD</b><br><b>APK</b>: <a href="https://mega.nz/file/a#b">MEGA</a><br>'
        "Password: lewdcorner"
    ).replace(
        '<article class="message-threadStarterPost">',
        '<article class="message message--post">',
    )
    lc = parse_download_links(lc_html, "lc", page_version="v0.21")
    assert lc["archive_password"] == "lewdcorner"
    assert lc["builds"][0]["platform"] == "android"

    assert (
        parse_download_links((FIXTURES / "signed_in.html").read_text())[
            "archive_password"
        ]
        == ""
    )
    assert (
        parse_download_links(
            (FIXTURES.parent / "lc_thread_downloads.html").read_text(), "lc"
        )["archive_password"]
        == ""
    )


def test_fetch_thread_download_links_passes_password_without_logging_it(
    monkeypatch, caplog
):
    import logging

    from core import extension_bridge, scraper

    secret = "SuperSecretArchivePass99"
    f95_html = _post(
        '<b>DOWNLOAD</b><br><b>Win</b>: <a href="https://mega.nz/file/a#b">MEGA</a><br>'
        f"Password: {secret}"
    )
    monkeypatch.setattr(extension_bridge, "is_available", lambda: True)
    monkeypatch.setattr(scraper, "_f95_get_via_extension", lambda _url: (200, f95_html))
    with caplog.at_level(logging.DEBUG):
        f95_res = scraper.fetch_thread_download_links(
            "https://f95zone.to/threads/example.12345/"
        )
    assert f95_res["success"] is True
    assert f95_res["archive_password"] == secret
    assert any("found 1 download links" in r.getMessage() for r in caplog.records)
    assert all(secret not in r.getMessage() for r in caplog.records)

    lc_html = (
        (FIXTURES.parent / "lc_thread_downloads.html")
        .read_text()
        .replace("<b>DOWNLOAD</b><br>", f"<b>DOWNLOAD</b><br>Password: {secret}<br>")
    )
    canonical = "https://lewdcorner.com/threads/25467/"
    monkeypatch.setattr(
        extension_bridge,
        "fetch",
        lambda _url, *, site: extension_bridge.BridgeResponse(200, canonical, lc_html),
    )
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        lc_res = scraper.fetch_thread_download_links(canonical, "lc")
    assert lc_res["success"] is True
    assert lc_res["archive_password"] == secret
    assert all(secret not in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize(
    ("label", "kind"),
    [
        # Patch words.
        ("Patch", "patch"),
        ("Hotfix", "patch"),
        ("Hot fix", "patch"),
        ("Bug fix", "patch"),
        ("Bugfix", "patch"),
        ("Crash fix", "patch"),
        ("Incremental", "patch"),
        ("Win - Update Only", "patch"),
        ("Patch notes", "full"),
        # Add-on words.
        ("Extra", "extra"),
        ("Extras", "extra"),
        ("Bonus", "extra"),
        ("Mod", "extra"),
        ("Modded", "extra"),
        ("Cheat", "extra"),
        ("Cheat table", "extra"),
        ("Walkthrough", "extra"),
        ("Guide", "extra"),
        ("Gallery", "extra"),
        ("Gallery unlocker", "extra"),
        ("Unlocker", "extra"),
        ("Save file", "extra"),
        ("Saves", "extra"),
        ("OST", "extra"),
        ("Soundtrack", "extra"),
        ("Artbook", "extra"),
        ("Art book", "extra"),
        ("DLC", "extra"),
        ("Uncensor", "extra"),
        ("Decensor", "extra"),
        ("Translation", "extra"),
        ("Spanish translation", "extra"),
        # Uncensor, decensor and translation patches are add-ons, not patches.
        ("Uncensor patch", "extra"),
        ("Decensor patch", "extra"),
        ("Translation patch", "extra"),
        # Other patches with add-on words are patches.
        ("Walkthrough mod patch", "patch"),
        # These words name the game itself.
        ("Translated version", "full"),
        ("Modded version", "full"),
        ("Mod build", "full"),
        ("Bonus edition", "edition"),
        ("Android port", "full"),
        ("Translation - Update Only", "patch"),
        ("Mod release", "full"),
        ("Translation incremental", "patch"),
        # Compressed words.
        ("Compressed", "compressed"),
        ("Compression", "compressed"),
        ("Lite", "compressed"),
        ("Light version", "compressed"),
        # Edition words.
        ("4K", "edition"),
        ("2K", "edition"),
        ("8K", "edition"),
        ("UHD", "edition"),
        ("Full HD", "edition"),
        ("HD", "edition"),
        ("720p", "edition"),
        ("1080p", "edition"),
        ("1440p", "edition"),
        ("2160p", "edition"),
        ("4K Edition", "edition"),
        ("Remastered", "edition"),
        ("Definitive", "edition"),
        # Episode words.
        ("Season 2", "episode"),
        ("Episode 1", "episode"),
        ("Ep. 3", "episode"),
        ("Chapter 3", "episode"),
        ("Ch.3", "episode"),
        ("Side story", "episode"),
        ("Prologue", "episode"),
        ("Chapter", "full"),
        # Rule order: patch, extra, compressed, edition, episode.
        ("Compressed patch", "patch"),
        ("Compressed OST", "extra"),
        ("Compressed 4K", "compressed"),
        ("HD Episode 2", "edition"),
        ("Hotfix for Episode 2", "patch"),
    ],
)
def test_classify_kind_words(label, kind):
    assert classify_build(label)[1] == kind


def test_compressed_build_that_names_its_platform():
    assert classify_build("Compressed Win/Linux") == ("windows/linux", "compressed")


def _kinds(html):
    return [
        (b["label"], b["section"], b["platform"], b["kind"])
        for b in parse_download_links(html)["builds"]
    ]


def _row(label, key, host="https://mega.nz/file/"):
    return f'<b>{label}</b>: <a href="{host}{key}#k">MEGA</a><br>'


def test_add_ons_in_the_download_area():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _row("Win", "w")
        + _row("Save file", "s")
        + _row("Spanish translation", "t")
        + _row("Uncensor patch", "u")
        + _row("OST", "o")
    )
    assert [k[3] for k in _kinds(html)] == ["full", "extra", "extra", "extra", "extra"]


def test_crash_fix_and_patch_notes():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _row("Win", "w")
        + _row("Crash fix", "c")
        + "<b>Patch notes</b><br>Fixed things.<br>"
        + _row("Linux", "l")
    )
    assert [(k[0], k[3]) for k in _kinds(html)] == [
        ("Win", "full"),
        ("Crash fix", "patch"),
        ("Linux", "full"),
    ]


def test_compressed_build_and_mac_after_it():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _row("Win/Linux", "wl")
        + _row("Compressed", "c")
        + _row("Mac", "m")
    )
    assert _kinds(html) == [
        ("Win/Linux", "", "windows/linux", "full"),
        ("Compressed", "Compressed", "unknown", "compressed"),
        ("Mac", "", "mac", "full"),
    ]


def test_plain_text_kind_labels_start_their_own_build():
    # Row labels without bold: "Compressed:" and "Walkthrough mod:" must not
    # join the "Win" build above them.
    html = _post(
        "<b>DOWNLOAD</b><br>"
        'Win: <a href="https://mega.nz/file/w">MEGA</a><br>'
        'Compressed: <a href="https://mega.nz/file/c">MEGA</a><br>'
        'Walkthrough mod: <a href="https://mega.nz/file/x">MEGA</a><br>'
        'Linux: <a href="https://mega.nz/file/l">MEGA</a>'
    )
    assert _kinds(html) == [
        ("Win", "", "windows", "full"),
        ("Compressed", "", "unknown", "compressed"),
        ("Walkthrough mod", "", "unknown", "extra"),
        ("Linux", "", "linux", "full"),
    ]


def test_section_on_its_own_line_covers_the_lines_below():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _row("Win", "w")
        + "<b>Compressed</b><br>"
        + _row("Win", "cw")
        + _row("Linux", "cl")
    )
    assert _kinds(html) == [
        ("Win", "", "windows", "full"),
        ("Win", "Compressed", "windows", "compressed"),
        ("Linux", "Compressed", "linux", "compressed"),
    ]


def test_bold_with_trailing_line_break_is_its_own_line():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _row("Win", "w")
        + "<b>Compressed<br></b>"
        + _row("Win", "cw")
        + _row("Linux", "cl")
    )
    assert [k[3] for k in _kinds(html)] == ["full", "compressed", "compressed"]


def test_hd_edition_beside_the_full_build():
    html = _post("<b>DOWNLOAD</b><br>" + _row("Win", "w") + _row("4K Edition", "4k"))
    assert _kinds(html) == [
        ("Win", "", "windows", "full"),
        ("4K Edition", "4K Edition", "unknown", "edition"),
    ]


def test_old_compressed_build_in_spoiler():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _row("Win", "w")
        + _spoiler("Old versions", _row("Compressed", "oc"))
    )
    assert [k[3] for k in _kinds(html)] == ["full", "old"]


def test_season_heading_gives_episode_kind_to_platform_lines():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _row("Win", "w")
        + "<b>Season 2</b><br>"
        + _row("Linux", "s2")
    )
    assert _kinds(html)[1] == ("Linux", "Season 2", "linux", "episode")


def test_own_patch_words_win_over_the_episode_heading():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _row("Win", "w")
        + "<b>Episode 2</b><br>"
        + _row("Win - Update Only", "e2")
    )
    assert _kinds(html)[1] == ("Win - Update Only", "Episode 2", "windows", "patch")


def test_old_versions_listed_by_line():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _row("Win", "w")
        + "<b>Old versions</b><br>"
        + _row("v0.5", "5")
        + _row("v0.4", "4")
    )
    assert _kinds(html) == [
        ("Win", "", "windows", "full"),
        ("v0.5", "Old versions", "unknown", "old"),
        ("v0.4", "Old versions", "unknown", "old"),
    ]


@pytest.mark.parametrize(
    "heading",
    [
        "Older versions",
        "Previous versions",
        "Archived versions",
        "Beta versions",
        "Old builds",
        "Legacy",
    ],
)
def test_other_old_line_headings(heading):
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _row("Win", "w")
        + f"<b>{heading}</b><br>"
        + _row("Win", "o")
    )
    assert [k[3] for k in _kinds(html)] == ["full", "old"]


def test_old_section_ends_at_the_next_section_heading():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _row("Win", "w")
        + "<b>Old versions</b><br>"
        + _row("v0.5", "5")
        + _row("v0.4 Win", "4")
        + "<b>Extras</b><br>"
        + _row("Walkthrough mod", "wm")
    )
    assert [(k[0], k[3]) for k in _kinds(html)] == [
        ("Win", "full"),
        ("v0.5", "old"),
        ("v0.4 Win", "old"),
        ("Walkthrough mod", "extra"),
    ]


def test_old_section_ends_at_a_download_heading_and_spoiler_end():
    html = _post(
        "<b>Old versions</b><br>"
        + _row("v0.5", "5")
        + "<b>DOWNLOAD</b><br>"
        + _row("Win", "w")
        + _spoiler("Changelog", "<b>Old builds</b><br>" + _row("v0.3", "3"))
        + _row("Linux", "l")
    )
    assert [(k[0], k[3]) for k in _kinds(html)] == [
        ("Win", "full"),
        ("v0.3", "old"),
        ("Linux", "full"),
    ]


def test_current_build_line_with_a_version_stays_full():
    html = _post("<b>DOWNLOAD</b><br>" + _row("v0.6 Win", "w"), version="v0.6")
    assert [k[3] for k in _kinds(html)] == ["full"]


def test_thread_that_starts_with_an_hd_heading():
    html = _post("<b>DOWNLOAD</b><br>" + _row("HD Version", "hd"))
    assert [k[3] for k in _kinds(html)] == ["full"]


def test_extras_heading_above_the_only_game_links():
    html = _post(
        "<b>DOWNLOAD</b><br><b>Bonus content included</b><br>"
        '<b>Win</b>: <a href="https://mega.nz/file/w#k">MEGA</a> - '
        '<a href="https://pixeldrain.com/u/w">Pixeldrain</a>'
    )
    assert _kinds(html) == [("Win", "Bonus content included", "windows", "full")]


def test_leading_add_on_line_stays_an_extra():
    html = _post(
        "<b>DOWNLOAD</b><br>" + _row("Walkthrough mod", "wm") + _row("Win", "w")
    )
    assert [(k[0], k[3]) for k in _kinds(html)] == [
        ("Walkthrough mod", "extra"),
        ("Win", "full"),
    ]


def test_leading_heading_block_without_file_hosts_stays_an_extra():
    html = _post(
        "<b>DOWNLOAD</b><br><b>Bonus content</b><br>"
        '<b>Win</b>: <a href="https://example.com/w">Site</a>'
    )
    assert [k[3] for k in _kinds(html)] == ["extra"]


def test_no_promotion_inside_an_old_scope():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _spoiler("Old versions", "<b>4K</b><br>" + _row("Win", "o"))
        + "<b>Old builds</b><br>"
        + _row("HD", "h")
    )
    assert [k[3] for k in _kinds(html)] == ["old", "old"]


def _episodes(version, first="Episode 1", second="Episode 2"):
    return _post(
        "<b>DOWNLOAD</b><br>"
        + f"<b>{first}</b><br>"
        + _row("Win", "e1")
        + _row("Linux", "e1l")
        + f"<b>{second}</b><br>"
        + _row("Win", "e2"),
        version=version,
    )


def test_thread_title_names_the_second_episode():
    assert [(k[1], k[3]) for k in _kinds(_episodes("Ep. 2"))] == [
        ("Episode 1", "episode"),
        ("Episode 1", "episode"),
        ("Episode 2", "full"),
    ]


def test_no_episode_matches():
    assert [(k[1], k[3]) for k in _kinds(_episodes("v0.6"))] == [
        ("Episode 1", "full"),
        ("Episode 1", "full"),
        ("Episode 2", "episode"),
    ]


def test_chapter_number_matches_another_format():
    html = _episodes("Ch.3", "Chapter 2", "[Chapter 3]")
    assert [k[3] for k in _kinds(html)] == ["episode", "episode", "full"]


def test_episode_version_matches_the_thread_version():
    html = _episodes("v0.21", "Episode 1 (v0.12)", "Episode 2 (v0.21)")
    assert [k[3] for k in _kinds(html)] == ["episode", "episode", "full"]


def test_lc_compressed_build_and_extra():
    html = (FIXTURES.parent / "lc_thread_downloads.html").read_text()
    html = html.replace(
        "<b>DOWNLOAD</b><br>",
        "<b>DOWNLOAD</b><br>"
        + _row("Compressed", "lc-c")
        + _row("Walkthrough mod", "lc-w"),
        1,
    )
    builds = parse_download_links(html, "lc")["builds"]
    assert [(b["label"], b["kind"]) for b in builds] == [
        ("Compressed", "compressed"),
        ("Walkthrough mod", "extra"),
        ("Win", "full"),
        ("Linux", "full"),
    ]


def test_spoiler_under_an_old_line_holds_old_builds():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _row("Win/Linux", "w")
        + "<b>OLD VERSION</b><br>(2024-06-15)<br>"
        + _spoiler(
            "",
            "<b>Act II</b><br>"
            + _spoiler("", _row("Win/Linux", "a2"))
            + "<b>Extras</b><br>"
            + _row("Walkthrough", "a2w"),
        )
        + _row("Mac", "m")
    )
    assert [(k[0], k[3]) for k in _kinds(html)] == [
        ("Win/Linux", "full"),
        ("Win/Linux", "old"),
        ("Walkthrough", "old"),
        ("Mac", "old"),
    ]


def test_spoiler_under_an_episode_heading_keeps_the_episode_kind():
    html = _post(
        "<b>DOWNLOAD</b><br><b>Chapter 3</b><br>"
        + _row("Win/Linux", "c3")
        + "<b>Chapter 2</b><br>"
        + _spoiler(
            "",
            "<b>Sandbox<br>Win/Linux</b>: "
            '<a href="https://mega.nz/file/sb#k">MEGA</a><br>'
            + "<b>VN</b><br>"
            + _row("Win/Linux", "vn"),
        ),
        version="Ch.3",
    )
    assert [(k[1], k[3]) for k in _kinds(html)] == [
        ("Chapter 3", "full"),
        ("Sandbox", "episode"),
        ("VN", "episode"),
    ]


def test_episode_heading_ends_an_extras_heading():
    html = _post(
        "<b>DOWNLOAD</b><br><b>Episode 5</b><br>"
        + _row("Win/Linux", "e5")
        + _row("Extras", "x")
        + "<b>Episode 4</b><br>"
        + _row("Win/Linux", "e4"),
        version="Ep.5",
    )
    assert [(k[0], k[1], k[3]) for k in _kinds(html)] == [
        ("Win/Linux", "Episode 5", "full"),
        ("Extras", "Extras", "extra"),
        ("Win/Linux", "Episode 4", "episode"),
    ]


def test_title_chapter_range_does_not_promote_an_older_chapter():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _row("Win/Linux", "main")
        + "<b>Chapter 1</b><br>"
        + _row("Win/Linux", "c1")
        + "<b>Chapter 2</b><br>"
        + _row("Win/Linux", "c2"),
        version="Ch. 1-4 v1.01",
    )
    assert [(k[1], k[3]) for k in _kinds(html)] == [
        ("", "full"),
        ("Chapter 1", "episode"),
        ("Chapter 2", "episode"),
    ]


def _parts(html):
    return [
        (b["section"], b["part"], b["part_current"], b["kind"])
        for b in parse_download_links(html)["builds"]
    ]


def _seasons(*headings):
    return "<b>DOWNLOAD</b><br>" + "".join(
        f"<b>{heading}</b><br>" + _row("Win/Linux", f"k{index}")
        for index, heading in enumerate(headings)
    )


def test_seasons_and_a_spin_off_in_a_shared_spoiler():
    # Like thread 119199: the current season, then a spoiler with the older ones.
    html = _post(
        "<b>DOWNLOAD</b><br><b>Season 3 (v0.15+)</b><br>"
        + _row("Win/Linux", "s3")
        + _row("Mac", "s3m")
        + _spoiler(
            "Season 1 &amp; 2 + Spin Off",
            "<b>Season 2 (v0.8 - v0.14)</b><br>"
            + _row("Win/Linux", "s2")
            + "<b>Season 1 (v0.1 - v0.7)</b><br>"
            + _row("Win/Linux", "s1")
            + "<b>Kollege Days</b><br>"
            + _row("Win/Linux", "kd"),
        ),
        version="S3 v0.19",
    )
    assert _parts(html) == [
        ("Season 3 (v0.15+)", "Season 3", True, "full"),
        ("Season 3 (v0.15+)", "Season 3", True, "full"),
        ("Season 2 (v0.8 - v0.14)", "Season 2", False, "episode"),
        ("Season 1 (v0.1 - v0.7)", "Season 1", False, "episode"),
        ("Kollege Days", "Kollege Days", False, "episode"),
    ]


def test_seasons_and_a_spin_off_in_one_list():
    html = _post(
        _seasons(
            "Season 3 (v0.15+)",
            "Season 2 (v0.8 - v0.14)",
            "Season 1 (v0.1 - v0.7)",
            "Kollege Days",
        ),
        version="S3 v0.19",
    )
    assert [p[1] for p in _parts(html)] == [
        "Season 3",
        "Season 2",
        "Season 1",
        "Kollege Days",
    ]


def test_numbered_parts_with_compressed_builds():
    # Like thread 134764: "PART N" headings, each with a compressed row.
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + "".join(
            f"<b>PART {n}</b><br>"
            + _row("Win/Linux", f"p{n}")
            + "<b>Compressed</b><br>"
            + _row("Win/Linux", f"c{n}")
            for n in (4, 3, 2, 1)
        ),
        version="P.4 v33a Public",
    )
    assert [p[1:] for p in _parts(html)] == [
        ("Part 4", True, "full"),
        ("Part 4", True, "compressed"),
        ("Part 3", False, "episode"),
        ("Part 3", False, "compressed"),
        ("Part 2", False, "episode"),
        ("Part 2", False, "compressed"),
        ("Part 1", False, "episode"),
        ("Part 1", False, "compressed"),
    ]


def test_oldest_season_first():
    html = _post(_seasons("Season 1", "Season 2", "Season 3"), version="S3 v0.19")
    assert [p[1:] for p in _parts(html)] == [
        ("Season 1", False, "episode"),
        ("Season 2", False, "episode"),
        ("Season 3", True, "full"),
    ]


def test_title_that_names_no_part_uses_the_first_one():
    html = _post(_seasons("Chapter 2", "Chapter 1"), version="v1.2")
    assert [p[1:] for p in _parts(html)] == [
        ("Chapter 2", True, "full"),
        ("Chapter 1", False, "episode"),
    ]


def test_one_part_only_gives_no_part():
    html = _post(_seasons("Episode 5", "Mirror list"), version="Ep.5")
    assert {p[1] for p in _parts(html)} == {""}


def test_side_story_is_a_part():
    html = _post(_seasons("Season 1", "Side story"), version="v1")
    assert [p[1] for p in _parts(html)] == ["Season 1", "Side story"]


def test_plain_heading_inside_a_part():
    html = _post(
        "<b>DOWNLOAD</b><br><b>Chapter 2</b><br><b>Sandbox</b><br>"
        + _row("Win", "sb")
        + "<b>VN</b><br>"
        + _row("Win", "vn")
        + "<b>Chapter 1</b><br>"
        + _row("Win", "c1"),
        version="Ch.2",
    )
    assert [(p[0], p[1], p[2]) for p in _parts(html)] == [
        ("Sandbox", "Chapter 2", True),
        ("VN", "Chapter 2", True),
        ("Chapter 1", "Chapter 1", False),
    ]


def test_heading_that_names_no_part():
    html = _post(_seasons("Uncensored", "Steam version"))
    assert {(p[1], p[2]) for p in _parts(html)} == {("", False)}


def test_other_version_of_a_part_belongs_to_it():
    html = _post(_seasons("Season 2", "Steam version", "Season 1"), version="S2")
    assert [p[1] for p in _parts(html)] == ["Season 2", "Season 2", "Season 1"]


def test_spoilers_named_after_parts():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _spoiler("Season 2", _row("Win", "2"))
        + _spoiler("Season 1", _row("Win", "1")),
        version="S2 v0.3",
    )
    assert [p[1:3] for p in _parts(html)] == [("Season 2", True), ("Season 1", False)]


def test_part_in_the_label():
    html = _post(
        "<b>DOWNLOAD</b><br>" + _row("Season 2 Win", "2") + _row("Season 1 Win", "1"),
        version="S2 v0.3",
    )
    assert [p[1:3] for p in _parts(html)] == [("Season 2", True), ("Season 1", False)]


def test_split_archive_is_no_part():
    html = _post(
        "<b>DOWNLOAD</b><br><b>Win</b>: "
        '<a href="https://gofile.io/d/1">Part 1</a> - '
        '<a href="https://gofile.io/d/2">Part 2</a><br>'
        + _row("Win Part 1", "a")
        + _row("Win Part 2", "b")
    )
    builds = parse_download_links(html)["builds"]
    assert {b["part"] for b in builds} == {""}
    assert [m["part"] for m in builds[0]["mirrors"]] == ["Part 1", "Part 2"]


def test_old_patch_and_extra_builds_have_no_part():
    html = _post(
        _seasons("Season 2", "Season 1")
        + _row("Win - Update Only", "u")
        + _spoiler("Old versions", "<b>Season 2</b><br>" + _row("Win", "o"))
        + "<b>Extras</b><br>"
        + _row("Walkthrough mod", "x"),
        version="S2",
    )
    assert [(p[1], p[3]) for p in _parts(html)] == [
        ("Season 2", "full"),
        ("Season 1", "episode"),
        ("", "patch"),
        ("", "old"),
        ("", "extra"),
    ]


def test_main_build_without_a_part_stays_the_current_release():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _row("Win", "main")
        + "<b>Part 2</b><br>"
        + _row("Win", "p2")
        + "<b>Part 1</b><br>"
        + _row("Win", "p1")
    )
    assert [p[1:] for p in _parts(html)] == [
        ("", False, "full"),
        ("Part 2", False, "episode"),
        ("Part 1", False, "episode"),
    ]


def test_same_label_below_one_part_stays_one_build():
    html = _post(
        "<b>DOWNLOAD</b><br>"
        + _row("Compressed", "c1")
        + "<b>Season 1</b><br>"
        + _row("Win", "w")
        + _row("Compressed", "c2")
    )
    builds = parse_download_links(html)["builds"]
    assert [(b["label"], len(b["mirrors"])) for b in builds] == [
        ("Compressed", 2),
        ("Win", 1),
    ]
