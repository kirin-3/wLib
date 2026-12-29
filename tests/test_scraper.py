# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
import json
import threading
import time
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError, URLError
from unittest.mock import MagicMock

import pytest

from core import scraper as scraper_module
from core.scraper import Scraper


def test_extract_version_from_title():
    scraper = Scraper()

    # Bracketed version
    assert (
        scraper._extract_version_from_title("Game Title [v1.0.5] [Developer]")
        == "1.0.5"
    )
    assert scraper._extract_version_from_title("Game Title [1.0.2] [PC/Mac]") == "1.0.2"
    assert scraper._extract_version_from_title("Game Title [v2.0 Beta]") == "2.0 Beta"
    assert (
        scraper._extract_version_from_title("Game Title [v3.1a Hotfix]")
        == "3.1a Hotfix"
    )
    assert scraper._extract_version_from_title("Another Game [Version 4.5]") == "4.5"
    assert (
        scraper._extract_version_from_title("Missing Brackets Game v1.5 [Windows]")
        == "1.5"
    )
    assert (
        scraper._extract_version_from_title("Game Title [v0.1.2.3.4] (No Spaces)")
        == "0.1.2.3.4"
    )

    # Chapter/Episode formats
    assert scraper._extract_version_from_title("Game Title [Ch.3] [RenPy]") == "Ch.3"
    assert scraper._extract_version_from_title("Game Title [Ep.5] [HTML]") == "Ep.5"
    assert (
        scraper._extract_version_from_title("Game Title [S2 E3] [Windows]") == "S2 E3"
    )
    assert (
        scraper._extract_version_from_title("Game Title [Part 3] [MacOS]") == "Part 3"
    )
    assert (
        scraper._extract_version_from_title("Visual Novel [Chapter 4 v1.2]")
        == "Chapter 4 v1.2"
    )

    # First-bracket fallback only applies when a developer bracket is present.
    assert scraper._extract_version_from_title("Game Title [Final] [Dev]") == "Final"
    assert scraper._extract_version_from_title("Game Title [b12] [Dev]") == "b12"
    assert (
        scraper._extract_version_from_title("Game Title [RenPy] [Windows]") == "RenPy"
    )
    assert scraper._extract_version_from_title("Game Title [Dev]") == "Unknown"
    assert scraper._extract_version_from_title("Just the Title") == "Unknown"
    assert scraper._extract_version_from_title(None) == "Unknown"


@pytest.fixture
def thread_html():
    return (Path(__file__).parent / "fixtures" / "f95_thread.html").read_text()


def test_checker_normalization_matches_stored_versions():
    cases = json.loads(
        Path(__file__).with_name("checker_version_cases.json").read_text()
    )
    for raw, expected in cases:
        assert Scraper()._normalize_checker_version(raw) == expected


@pytest.mark.parametrize(
    ("status", "title", "html", "code"),
    [
        (404, "Log in", "cf-challenge", "not_found"),
        (200, "", "The requested thread could not be found", "not_found"),
        (503, "Just a moment", "", "blocked"),
        (403, "", "verify you are human", "blocked"),
        (200, "Log in | F95zone", "", "login_required"),
        (200, "", "You must be logged in", "login_required"),
        (200, "Game [v1.0]", "<nav>Log in</nav>", None),
        (
            200,
            "Game [v1.0]",
            '<script src="/cdn-cgi/challenge-platform/scripts/jsd/main.js"></script>',
            None,
        ),
    ],
)
def test_page_classification(status, title, html, code):
    issue = Scraper()._classify_page_issue(status, title, html)
    assert (issue["code"] if issue else None) == code


@pytest.mark.parametrize(
    ("status", "title", "html", "error"),
    [
        (404, "", "", "Thread not found; it may have been deleted or moved"),
        (
            200,
            "Just a moment...",
            "",
            "Blocked by anti-bot challenge while loading thread",
        ),
        (200, "Log in | F95zone", "", "Login is required to access this thread"),
        (429, "", "", "Rate limited by F95Zone"),
    ],
)
def test_page_errors_can_be_translated(status, title, html, error, in_language):
    issue = Scraper()._classify_page_issue(status, title.lower(), html)
    assert issue is not None and issue["error"] == error
    assert in_language()(issue)["error"] == f"⟦{error}⟧"


def test_valid_thread_titles_are_not_mistaken_for_login_or_challenge(thread_html):
    scraper = Scraper()
    for title in ("Login Simulator", "Just a Moment", "Sign In: The Game"):
        html = thread_html.replace(
            "<title>Example Game | F95zone</title>", f"<title>{title} | F95zone</title>"
        ).replace("Example &amp; Game [v1.10] [Dev]", f"{title} [v1.10] [Dev]")
        # Real thread pages repeat the title in their metadata.
        html = html.replace(
            "</title>",
            f'</title><meta property="og:title" content="{title} [v1.10] [Dev]">',
            1,
        )
        issue = scraper._classify_page_issue(200, scraper._page_title(html), html)
        assert issue is None, (title, issue)


def test_post_mentioning_a_login_requirement_is_not_a_login_wall(thread_html):
    """A rendered thread stays readable even when its post mentions logging in.

    Download sections and update notes often say "you must be logged in".
    Treating that text as a login wall failed every metadata fetch and update
    check for the thread, even when the page itself rendered completely.
    """
    scraper = Scraper()
    html = thread_html.replace(
        "<b>Version</b>: v1.10<br>",
        "<b>Version</b>: v1.10<br>"
        "Mirror note: you must be logged in to get the patch file.<br>",
    ).replace(
        "</head>",
        '<meta name="description" content="You must be logged in to download."></head>',
    )
    issue = scraper._classify_page_issue(200, scraper._page_title(html), html)
    assert issue is None
    assert scraper._extract_page(html)["version"] == "1.10"


def test_reply_mentioning_a_login_requirement_is_not_a_login_wall(thread_html):
    """Replies rendered on page 1 are post text too, not the page's login wall."""
    scraper = Scraper()
    html = thread_html.replace(
        '<img class="bbImage" src="https://example.com/reply.png">',
        "Links dead? You must be logged in to see them.",
    )
    assert "you must be logged in" in html.lower()
    issue = scraper._classify_page_issue(200, scraper._page_title(html), html)
    assert issue is None


def test_login_page_with_a_rendered_heading_is_still_a_login_wall():
    """The page-level login prompt is outside the starter post and still counts."""
    scraper = Scraper()
    html = (
        "<title>Log in | F95zone</title>"
        '<h1 class="p-title-value">Log in</h1>'
        '<form action="/login/login" method="post"></form>'
    )
    issue = scraper._classify_page_issue(200, scraper._page_title(html), html)
    assert issue is not None
    assert issue["code"] == "login_required"


def test_starter_metadata_and_nested_wrapper(thread_html):
    result = Scraper()._extract_page(thread_html)
    assert result["title"] == "Example & Game [v1.10] [Dev]"
    assert result["version"] == "1.10"
    assert result["engine"] == "Ren'Py"
    assert result["thread_completed"] is True
    assert result["tags"] == ["sandbox", "3dcg"]
    assert result["cover_image"] == "https://attachments.f95zone.to/cover.jpg?x=1&y=2"
    assert result["thread_main_post_last_edit_at"] == "2026-10-08T09:00:00Z"
    assert result["thread_main_post_checked_at"]


@pytest.mark.parametrize(
    ("labels", "engine", "completed"),
    [
        (["Completed", "Ren'Py"], "Ren'Py", True),
        (["Ren'Py", "Completed"], "Ren'Py", True),
        (["Unity", "Abandoned"], "Unity", False),
        (["Ren'Py"], "Ren'Py", False),
        (["Onhold", "Completed"], "", True),
        (["VN", "RPGM"], "RPGM", False),
        (["VN", "Ren'Py", "Completed"], "Ren'Py", True),
        (["Collection", "VN", "Others"], "Others", False),
        (["VN"], "", False),
    ],
)
def test_thread_prefixes_choose_engine_and_completion(
    thread_html, labels, engine, completed
):
    prefix_html = "".join(f'<a class="labelLink">{label}</a>' for label in labels)
    html = thread_html.replace(
        '<a class="labelLink"><span>Ren\'Py</span></a>', prefix_html
    ).replace('<span class="label-append">Completed</span>', "")
    result = Scraper()._extract_page(html)
    assert result["engine"] == engine
    assert result["thread_completed"] is completed
    assert result["thread_onhold"] is ("Onhold" in labels)
    assert result["thread_abandoned"] is ("Abandoned" in labels)
    assert result["title"] == "Example & Game [v1.10] [Dev]"


@pytest.mark.parametrize(
    ("markup", "rating", "count"),
    [
        (
            '<div class="f95rv-banner"><div class="f95rv-banner-ring" '
            'aria-label="4.6 out of 5"><span>4.6</span></div>'
            '<a class="f95rv-banner-count" href="#reviews">120 reviews</a></div>',
            4.6,
            "120 reviews",
        ),
        (
            '<div class="f95rv-banner"><div class="f95rv-banner-stars">'
            '<span class="f95rv-stars" aria-label="4.6 stars"></span></div>'
            '<a class="f95rv-banner-count">\n  120 reviews\n</a></div>',
            4.6,
            "120 reviews",
        ),
        (
            '<div class="f95rv-banner"><div class="f95rv-banner-stars">'
            '<span class="f95rv-stars" aria-label="3.9 stars"></span></div></div>',
            3.9,
            "",
        ),
        (
            '<div class="br-widget bratr-rating">'
            '<a data-rating-value="1" class="br-selected"></a>'
            '<a data-rating-value="2" class="br-selected"></a>'
            '<a data-rating-value="3" class="br-selected"></a>'
            '<a data-rating-value="4" class="br-selected"></a>'
            '<a data-rating-value="5" class="br-fractional br-fractional-20"></a>'
            '<span class="bratr-vote-content">35 votes</span></div>',
            4.2,
            "35 votes",
        ),
    ],
)
def test_rating_forms(thread_html, markup, rating, count):
    html = thread_html.replace("</body>", f"{markup}</body>")
    result = Scraper()._extract_page(html)
    assert result["rating"] == pytest.approx(rating)
    assert result["rating_count"] == count


def test_review_list_stars_outside_banner_are_ignored(thread_html):
    html = thread_html.replace(
        "</body>", '<span class="f95rv-stars" aria-label="1 stars"></span></body>'
    )
    result = Scraper()._extract_page(html)
    assert "rating" not in result


def test_no_rating_markup_gives_no_rating(thread_html):
    result = Scraper()._extract_page(thread_html)
    assert "rating" not in result
    assert "rating_count" not in result


def test_banner_with_fewer_than_five_ratings_gives_no_rating(thread_html):
    # F95 shows no score below 5 ratings, only the count with a note.
    html = thread_html.replace(
        "</body>",
        '<div class="f95rv-banner "><div class="f95rv-banner-side">'
        '<a class="f95rv-banner-count" href="#reviews">'
        "1 ratings &middot; a score shows from 5 ratings</a></div></div></body>",
    )
    result = Scraper()._extract_page(html)
    assert "rating" not in result
    assert "rating_count" not in result


def test_reply_edit_ignored_when_starter_not_edited(thread_html):
    html = thread_html.replace(
        '<div class="message-lastEdit">Last edited: <time datetime="2026-10-08T09:00:00Z">yesterday</time></div>',
        "",
    )
    result = Scraper()._extract_page(html)
    assert result["thread_main_post_last_edit_at"] == ""
    assert result["thread_main_post_checked_at"]


@pytest.mark.parametrize(
    "body",
    [
        "<b>Version</b>: v2.5a<br>",
        "Current Version: 2.5a",
        "<b>Ver.</b>: 2.5a<br>",
        "Release: 2.5a",
    ],
)
def test_post_version_fallback(body):
    assert Scraper()._extract_version_from_post(body) == "2.5a"


def checker_response(ids, version="v1.10"):
    return 200, json.dumps({"status": "ok", "msg": {i: version for i in ids}})


def test_250_urls_need_three_requests(monkeypatch):
    requests = []

    def get(url):
        ids = url.split("threads=")[1].split(",")
        requests.append(ids)
        return checker_response(ids)

    monkeypatch.setattr(scraper_module, "_f95_get", get)
    urls = [f"https://f95zone.to/threads/{i}/" for i in range(1, 251)]
    results = Scraper().check_versions(urls)
    assert [len(ids) for ids in requests] == [100, 100, 50]
    assert all(r["version"] == "1.10" for r in results.values())


@pytest.mark.parametrize(
    "response",
    [
        (400, '{"status":"error"}'),
        (200, "not json"),
        (200, '{"status":"error"}'),
        (200, '{"status":"ok","msg":{}}'),
        (200, '{"status":"ok","msg":{"1":"Unknown"}}'),
        (200, '{"status":"ok","msg":{"1":""}}'),
    ],
)
def test_batch_falls_back_to_page(monkeypatch, thread_html, response):
    get = MagicMock(side_effect=[response, (200, thread_html)])
    monkeypatch.setattr(scraper_module, "_f95_get", get)
    result = Scraper().get_thread_version("https://f95zone.to/threads/1/")
    assert result["version"] == "1.10"
    assert get.call_count == 2


def test_missing_thread_is_not_found(monkeypatch):
    monkeypatch.setattr(
        scraper_module,
        "_f95_get",
        MagicMock(side_effect=[(200, '{"status":"ok","msg":{}}'), (404, "missing")]),
    )
    assert (
        Scraper().get_thread_version("https://f95zone.to/threads/1/")["code"]
        == "not_found"
    )


def test_no_actionable_page_version(monkeypatch):
    monkeypatch.setattr(
        scraper_module,
        "_f95_get",
        MagicMock(
            side_effect=[
                checker_response(["1"], "Unknown"),
                (200, "<title>Game</title>"),
            ]
        ),
    )
    assert (
        Scraper().get_thread_version("https://f95zone.to/threads/1/")["code"]
        == "extract_failed"
    )


def test_extract_failed_page_keeps_the_metadata_it_read(monkeypatch):
    """A read thread page still carries a valid Completed flag and screenshots."""
    page = (
        "<title>Game | F95zone</title>"
        '<h1 class="p-title-value"><a class="labelLink"><span>Ren\'Py</span></a>'
        '<span class="label-append">Completed</span>Game [Dev]</h1>'
        '<article class="message-threadStarterPost"><div class="bbWrapper">'
        "<b>Version</b>: not announced yet<br>"
        '<img class="bbImage" src="https://example.com/shot.png">'
        "</div></article>"
    )
    monkeypatch.setattr(
        scraper_module,
        "_f95_get",
        MagicMock(
            side_effect=[
                checker_response(["1"], "Unknown"),
                (200, page),
            ]
        ),
    )
    result = Scraper().get_thread_version("https://f95zone.to/threads/1/")
    assert result["code"] == "extract_failed"
    assert result["thread_completed"] is True
    assert result["engine"] == "Ren'Py"
    assert result["thread_main_post_checked_at"]


def test_challenge_does_not_fallback_and_next_chunk_continues(monkeypatch):
    # Blocked batch with no extension: fails as blocked+unavailable, no page
    # fallback (still one request per batch), next chunk continues.
    scraper_module._prefer_extension_until = None
    scraper_module._f95_last_request_finished = None
    get = MagicMock(side_effect=[(503, "cf-challenge"), checker_response(["101"])])
    monkeypatch.setattr(scraper_module, "_f95_get", get)
    monkeypatch.setattr(scraper_module.extension_bridge, "is_available", lambda: False)
    urls = [f"https://f95zone.to/threads/{i}/" for i in range(1, 102)]
    results = Scraper().check_versions(urls)
    assert all(results[url]["code"] == "blocked" for url in urls[:100])
    assert all(
        results[url].get("browser_fallback") == "unavailable" for url in urls[:100]
    )
    assert results[urls[-1]]["version"] == "1.10"
    assert get.call_count == 2
    scraper_module._prefer_extension_until = None
    scraper_module._f95_last_request_finished = None
    scraper_module._f95_last_foreground_finished = None


def test_rate_limited_chunk_does_not_fallback_to_pages(monkeypatch):
    get = MagicMock(return_value=(429, "Too Many Requests"))
    monkeypatch.setattr(scraper_module, "_f95_get", get)
    urls = [f"https://f95zone.to/threads/{i}/" for i in range(1, 4)]
    results = Scraper().check_versions(urls)
    assert all(results[url]["code"] == "rate_limited" for url in urls)
    assert get.call_count == 1


def test_duplicate_ids_and_invalid_urls_keep_callback_order(monkeypatch):
    get = MagicMock(return_value=checker_response(["1"]))
    monkeypatch.setattr(scraper_module, "_f95_get", get)
    urls = [
        "bad",
        "https://f95zone.to/threads/1/",
        "https://f95zone.to/threads/game.1/",
    ]
    seen = []
    results = Scraper().check_versions(
        urls, lambda url, result: seen.append(url) or True
    )
    assert seen == urls
    assert results["bad"]["code"] == "invalid_url"
    assert results[urls[1]] == results[urls[2]]
    assert get.call_count == 1


@pytest.mark.parametrize(
    "response",
    [
        checker_response(["1", "2"]),
        (503, "cf-challenge"),
        (200, '{"status":"ok","msg":{}}'),
    ],
)
def test_callback_exception_propagates(monkeypatch, thread_html, response):
    get = MagicMock(side_effect=[response, (200, thread_html)])
    monkeypatch.setattr(scraper_module, "_f95_get", get)

    def callback(url, result):
        raise RuntimeError("callback failed")

    with pytest.raises(RuntimeError, match="callback failed"):
        Scraper().check_versions(
            ["https://f95zone.to/threads/1/", "https://f95zone.to/threads/2/"], callback
        )
    assert get.call_count == (2 if '"msg":{}' in response[1] else 1)


def test_invalid_url_callback_exception_propagates_without_request(monkeypatch):
    get = MagicMock()
    monkeypatch.setattr(scraper_module, "_f95_get", get)

    def callback(url, result):
        raise RuntimeError("invalid URL callback")

    with pytest.raises(RuntimeError, match="invalid URL callback"):
        Scraper().check_versions(["bad"], callback)
    get.assert_not_called()


def test_cancellation_stops_page_fallbacks(monkeypatch, thread_html):
    get = MagicMock(side_effect=[(200, '{"status":"ok","msg":{}}'), (200, thread_html)])
    monkeypatch.setattr(scraper_module, "_f95_get", get)
    urls = [f"https://f95zone.to/threads/{i}/" for i in range(1, 102)]
    results = Scraper().check_versions(urls, lambda url, result: False)
    assert list(results) == urls[:1]
    assert get.call_count == 2


@pytest.mark.parametrize(
    "response",
    [(400, "error"), (200, "not json"), (200, '{"status":"error","msg":"x"}')],
)
def test_unexpected_batch_checker_reply_does_not_fan_out(monkeypatch, response):
    get = MagicMock(return_value=response)
    monkeypatch.setattr(scraper_module, "_f95_get", get)
    urls = [f"https://f95zone.to/threads/{i}/" for i in range(1, 6)]
    results = Scraper().check_versions(urls)
    assert get.call_count == 1
    assert all(r["success"] is False for r in results.values())


def test_single_check_and_metadata_keep_result_shape(monkeypatch, thread_html):
    get = MagicMock(
        side_effect=[checker_response(["1"]), (200, thread_html), (200, thread_html)]
    )
    monkeypatch.setattr(scraper_module, "_f95_get", get)
    scraper = Scraper()
    expected = {
        "success",
        "title",
        "version",
        "engine",
        "tags",
        "cover_image",
        "thread_main_post_last_edit_at",
        "thread_main_post_checked_at",
    }
    assert (
        expected
        <= scraper.get_thread_version(
            "https://f95zone.to/threads/1/", include_metadata=True
        ).keys()
    )
    assert (
        expected <= scraper.get_thread_metadata("https://f95zone.to/threads/1/").keys()
    )
    assert get.call_count == 3


@pytest.mark.parametrize(
    ("raw", "expected"), [("bad", 2), ("0", 1), ("60", 30), ("3", 3)]
)
def test_request_interval_bounds(monkeypatch, raw, expected):
    monkeypatch.setenv("WLIB_UPDATE_CHECK_DELAY_SECONDS", raw)
    assert scraper_module.get_request_interval_seconds() == expected


def test_http_requests_serialize_and_wait_after_finish(monkeypatch):
    monkeypatch.setenv("WLIB_UPDATE_CHECK_DELAY_SECONDS", "1")
    monkeypatch.setattr(scraper_module, "_f95_last_request_finished", None)
    events = []
    headers = Message()
    headers["Content-Type"] = "text/html; charset=utf-8"

    def urlopen(request, **kwargs):
        events.append(("start", time.monotonic()))
        assert request.get_header("User-agent") == "Mozilla/5.0"
        assert kwargs["timeout"] == 30
        response = MagicMock()
        response.status = 200
        response.headers = headers

        def read():
            time.sleep(0.02)
            events.append(("finish", time.monotonic()))
            return b"ok"

        response.read.side_effect = read
        response.__enter__.return_value = response
        return response

    monkeypatch.setattr(scraper_module, "urlopen", urlopen)
    threads = [
        threading.Thread(target=scraper_module._f95_get, args=("https://f95zone.to/",))
        for _ in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
        assert not thread.is_alive()
    assert [event for event, _ in events] == ["start", "finish", "start", "finish"]
    assert events[2][1] - events[1][1] >= 1


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (TimeoutError("timeout"), "navigation_timeout"),
        (URLError(TimeoutError("timeout")), "navigation_timeout"),
        (URLError("offline"), "scraper_error"),
    ],
)
def test_network_failure_codes(monkeypatch, error, code):
    monkeypatch.setattr(scraper_module, "_f95_last_request_finished", None)
    monkeypatch.setattr(scraper_module, "urlopen", MagicMock(side_effect=error))
    assert (
        Scraper().get_thread_metadata("https://f95zone.to/threads/1/")["code"] == code
    )


def test_http_error_body_is_preserved(monkeypatch):
    from io import BytesIO

    monkeypatch.setattr(scraper_module, "_f95_last_request_finished", None)
    error = HTTPError(
        "https://f95zone.to/", 404, "Not Found", Message(), BytesIO(b"missing")
    )
    monkeypatch.setattr(scraper_module, "urlopen", MagicMock(side_effect=error))
    assert scraper_module._f95_get("https://f95zone.to/") == (404, "missing")


def test_title_versions_match_extension_parser():
    # Shared with tests/extension_version.test.cjs so both parsers stay identical.
    cases_path = Path(__file__).with_name("version_title_cases.json")
    scraper = Scraper()
    for title, version in json.loads(cases_path.read_text(encoding="utf-8")):
        assert scraper._extract_version_from_title(title) == version, title


def test_extract_version_from_title_real_f95_formats():
    """Test version extraction against real F95Zone title patterns."""
    scraper = Scraper()

    # Real F95Zone title: after label removal, the text looks like this
    assert (
        scraper._extract_version_from_title(
            "Ambrosia [v1.07] [Shimobashira Workshop / Kagura Games]"
        )
        == "1.07"
    )
    assert (
        scraper._extract_version_from_title("Some Game [0.45.1] [Some Developer]")
        == "0.45.1"
    )
    assert (
        scraper._extract_version_from_title("Another Game [v2.5a] [Dev Studio]")
        == "2.5a"
    )
    # Title with "Version" prefix in brackets
    assert (
        scraper._extract_version_from_title("Cool Game [Version 3.2] [Cool Dev]")
        == "3.2"
    )
    # Bare version (no brackets)
    assert (
        scraper._extract_version_from_title("Game Name v0.9.1 [Developer]") == "0.9.1"
    )
    # Season/Episode format
    assert (
        scraper._extract_version_from_title("Story Game [S2 E5] [Writer Studio]")
        == "S2 E5"
    )
    # Chapter format with version suffix
    assert (
        scraper._extract_version_from_title("RPG Game [Ch.12 v0.3] [RPG Dev]")
        == "Ch.12 v0.3"
    )


def test_post_versions_match_extension_parser():
    # Shared with tests/extension_version.test.cjs so both parsers stay identical.
    cases_path = Path(__file__).with_name("post_version_cases.json")
    scraper = Scraper()
    for html, version in json.loads(cases_path.read_text(encoding="utf-8")):
        assert scraper._extract_version_from_post(html) == version, html


def test_engine_prefix_ignores_spaces_and_hyphens(thread_html):
    scraper = Scraper()
    orig = '<a class="labelLink"><span>Ren\'Py</span></a>'
    for labels, expected in [
        (["On Hold", "RenPy"], "RenPy"),
        (["on-hold", "RenPy"], "RenPy"),
        (["Site Rip", "Unity"], "Unity"),
    ]:
        prefix = "".join(f'<a class="labelLink">{label}</a>' for label in labels)
        html = thread_html.replace(orig, prefix).replace(
            '<span class="label-append">Completed</span>', ""
        )
        assert scraper._extract_page(html)["engine"] == expected


def test_http_exception_is_wrapped_as_scraper_error(monkeypatch):
    import http.client

    monkeypatch.setattr(scraper_module, "_f95_last_request_finished", None)
    monkeypatch.setattr(
        scraper_module,
        "urlopen",
        MagicMock(side_effect=http.client.BadStatusLine("bad")),
    )
    with pytest.raises(scraper_module._F95RequestError) as excinfo:
        scraper_module._f95_get("https://f95zone.to/threads/1/")
    assert excinfo.value.code == "scraper_error"


def test_thread_id_matching_is_case_insensitive_for_threads_prefix():
    from core.f95zone import extract_thread_id, thread_urls_match

    assert extract_thread_id("HTTPS://F95ZONE.TO/THREADS/GAME.123/") == "123"
    assert thread_urls_match(
        "https://f95zone.to/threads/game.123/",
        "HTTPS://F95ZONE.TO/THREADS/GAME.123/",
    )


def test_urllib_and_extension_requests_serialize_and_space(monkeypatch):
    from core import extension_bridge as bridge_module
    from core.extension_bridge import BridgeResponse

    monkeypatch.setenv("WLIB_UPDATE_CHECK_DELAY_SECONDS", "1")
    monkeypatch.setattr(scraper_module, "_f95_last_request_finished", None)
    events: list[tuple[str, float]] = []
    headers = Message()
    headers["Content-Type"] = "text/html; charset=utf-8"

    def fake_urlopen(request, **kwargs):
        events.append(("urllib-start", time.monotonic()))
        time.sleep(0.02)
        events.append(("urllib-finish", time.monotonic()))
        response = MagicMock()
        response.status = 200
        response.headers = headers
        response.read.return_value = b"ok"
        response.__enter__.return_value = response
        return response

    def fake_fetch(url, timeout=30):
        events.append(("extension-start", time.monotonic()))
        time.sleep(0.02)
        events.append(("extension-finish", time.monotonic()))
        return BridgeResponse(status=200, final_url=url, body="ok")

    monkeypatch.setattr(scraper_module, "urlopen", fake_urlopen)
    monkeypatch.setattr(bridge_module, "fetch", fake_fetch)
    threads = [
        threading.Thread(target=scraper_module._f95_get, args=("https://f95zone.to/",)),
        threading.Thread(
            target=scraper_module._f95_get_via_extension,
            args=("https://f95zone.to/threads/1/",),
        ),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
        assert not thread.is_alive()
    kinds = [kind for kind, _ in events]
    assert kinds in (
        ["urllib-start", "urllib-finish", "extension-start", "extension-finish"],
        ["extension-start", "extension-finish", "urllib-start", "urllib-finish"],
    )
    assert events[2][1] - events[1][1] >= 1


def _reset_scraper_globals():
    scraper_module._prefer_extension_until = None
    scraper_module._f95_last_request_finished = None


def test_challenged_page_recovered_through_extension(monkeypatch, thread_html):
    _reset_scraper_globals()
    monkeypatch.setattr(
        scraper_module, "_f95_get", MagicMock(return_value=(503, "cf-challenge"))
    )
    monkeypatch.setattr(
        scraper_module,
        "_f95_get_via_extension",
        MagicMock(return_value=(200, thread_html)),
    )
    monkeypatch.setattr(scraper_module.extension_bridge, "is_available", lambda: True)
    result = Scraper().get_thread_metadata("https://f95zone.to/threads/1/")
    assert result["success"] is True
    assert result["version"] == "1.10"
    assert "browser_fallback" not in result
    _reset_scraper_globals()


def test_login_page_recovered_through_extension(monkeypatch, thread_html):
    _reset_scraper_globals()
    monkeypatch.setattr(
        scraper_module,
        "_f95_get",
        MagicMock(return_value=(200, "<title>Log in | F95zone</title>")),
    )
    monkeypatch.setattr(
        scraper_module,
        "_f95_get_via_extension",
        MagicMock(return_value=(200, thread_html)),
    )
    monkeypatch.setattr(scraper_module.extension_bridge, "is_available", lambda: True)
    result = Scraper().get_thread_metadata("https://f95zone.to/threads/1/")
    assert result["success"] is True
    assert "browser_fallback" not in result
    _reset_scraper_globals()


def test_extension_also_challenged_reports_blocked_failed(monkeypatch):
    _reset_scraper_globals()
    monkeypatch.setattr(
        scraper_module, "_f95_get", MagicMock(return_value=(503, "cf-challenge"))
    )
    monkeypatch.setattr(
        scraper_module,
        "_f95_get_via_extension",
        MagicMock(return_value=(503, "cf-challenge")),
    )
    monkeypatch.setattr(scraper_module.extension_bridge, "is_available", lambda: True)
    result = Scraper().get_thread_metadata("https://f95zone.to/threads/1/")
    assert result["code"] == "blocked"
    assert result.get("browser_fallback") == "failed"
    _reset_scraper_globals()


def test_extension_also_login_reports_logged_out(monkeypatch):
    _reset_scraper_globals()
    monkeypatch.setattr(
        scraper_module,
        "_f95_get",
        MagicMock(return_value=(200, "<title>Log in</title>")),
    )
    monkeypatch.setattr(
        scraper_module,
        "_f95_get_via_extension",
        MagicMock(return_value=(200, "<title>Log in</title>")),
    )
    monkeypatch.setattr(scraper_module.extension_bridge, "is_available", lambda: True)
    result = Scraper().get_thread_metadata("https://f95zone.to/threads/1/")
    assert result["code"] == "login_required"
    assert result.get("browser_fallback") == "logged_out"
    _reset_scraper_globals()


def test_extension_login_page_in_batch_skips_page_fallback(monkeypatch):
    _reset_scraper_globals()
    monkeypatch.setattr(
        scraper_module,
        "_f95_get",
        MagicMock(return_value=(403, "<title>Log in</title>")),
    )
    via_extension = MagicMock(return_value=(403, "<title>Log in</title>"))
    monkeypatch.setattr(scraper_module, "_f95_get_via_extension", via_extension)
    monkeypatch.setattr(scraper_module.extension_bridge, "is_available", lambda: True)
    urls = ["https://f95zone.to/threads/1/", "https://f95zone.to/threads/2/"]
    results = Scraper().check_versions(urls)
    assert all(r.get("browser_fallback") == "logged_out" for r in results.values())
    # One batch request through the extension, no per-thread page requests.
    assert via_extension.call_count == 1
    _reset_scraper_globals()


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ('<html id="XF" data-logged-in="true" data-cookie-prefix="xf_">', True),
        ('<html id="XF"\n\t  data-logged-in="false">', False),
        ('{"status":"ok","msg":{}}', None),
    ],
)
def test_extension_fetch_records_signed_in_state(monkeypatch, body, expected):
    _reset_scraper_globals()
    recorded: list[tuple[object, ...]] = []
    monkeypatch.setattr(
        scraper_module.extension_bridge,
        "fetch",
        lambda url, timeout=30: scraper_module.extension_bridge.BridgeResponse(
            status=200, final_url=url, body=body
        ),
    )
    monkeypatch.setattr(
        scraper_module.extension_bridge,
        "record_fetch_outcome",
        lambda *args, **_kwargs: recorded.append(args),
    )
    status, _ = scraper_module._f95_get_via_extension("https://f95zone.to/threads/1/")
    assert status == 200
    assert recorded == [(200, expected, "")]
    _reset_scraper_globals()


def test_extension_fetch_records_cloudflare_challenge(monkeypatch):
    _reset_scraper_globals()
    recorded: list[tuple[object, ...]] = []
    body = (
        "<title>Just a moment...</title>"
        '<script src="/cdn-cgi/challenge-platform/h/g/orchestrate/chl_page/v1">'
    )
    monkeypatch.setattr(
        scraper_module.extension_bridge,
        "fetch",
        lambda url, timeout=30: scraper_module.extension_bridge.BridgeResponse(
            status=403, final_url=url, body=body
        ),
    )
    monkeypatch.setattr(
        scraper_module.extension_bridge,
        "record_fetch_outcome",
        lambda *args, **_kwargs: recorded.append(args),
    )
    _ = scraper_module._f95_get_via_extension("https://f95zone.to/threads/1/")
    assert recorded == [(403, None, "Cloudflare challenge")]
    _reset_scraper_globals()


def test_extension_fetch_records_bridge_failure(monkeypatch):
    _reset_scraper_globals()
    recorded: list[tuple[object, ...]] = []

    def failing_fetch(url, timeout=30):
        raise scraper_module.extension_bridge.BridgeFailed("disconnected")

    monkeypatch.setattr(scraper_module.extension_bridge, "fetch", failing_fetch)
    monkeypatch.setattr(
        scraper_module.extension_bridge,
        "record_fetch_outcome",
        lambda *args, **_kwargs: recorded.append(args),
    )
    with pytest.raises(scraper_module.extension_bridge.BridgeFailed):
        scraper_module._f95_get_via_extension("https://f95zone.to/threads/1/")
    assert recorded == [(None, None, "disconnected")]
    _reset_scraper_globals()


def test_no_extension_reports_unavailable(monkeypatch):
    _reset_scraper_globals()
    monkeypatch.setattr(
        scraper_module, "_f95_get", MagicMock(return_value=(503, "cf-challenge"))
    )
    monkeypatch.setattr(scraper_module.extension_bridge, "is_available", lambda: False)
    result = Scraper().get_thread_metadata("https://f95zone.to/threads/1/")
    assert result["code"] == "blocked"
    assert result.get("browser_fallback") == "unavailable"
    _reset_scraper_globals()


def test_blocked_batch_retried_as_one_extension_request(monkeypatch):
    _reset_scraper_globals()
    get = MagicMock(return_value=(503, "cf-challenge"))
    via = MagicMock(return_value=checker_response(["1", "2", "3"]))
    monkeypatch.setattr(scraper_module, "_f95_get", get)
    monkeypatch.setattr(scraper_module, "_f95_get_via_extension", via)
    monkeypatch.setattr(scraper_module.extension_bridge, "is_available", lambda: True)
    urls = [f"https://f95zone.to/threads/{i}/" for i in (1, 2, 3)]
    results = Scraper().check_versions(urls)
    assert all(r["version"] == "1.10" for r in results.values())
    assert get.call_count == 1
    assert via.call_count == 1
    _reset_scraper_globals()


def test_rate_limited_not_retried(monkeypatch):
    _reset_scraper_globals()
    get = MagicMock(return_value=(429, "Too Many Requests"))
    via = MagicMock()
    monkeypatch.setattr(scraper_module, "_f95_get", get)
    monkeypatch.setattr(scraper_module, "_f95_get_via_extension", via)
    urls = [f"https://f95zone.to/threads/{i}/" for i in range(1, 4)]
    results = Scraper().check_versions(urls)
    assert all(r["code"] == "rate_limited" for r in results.values())
    assert all("browser_fallback" not in r for r in results.values())
    via.assert_not_called()
    _reset_scraper_globals()


def test_not_found_and_network_errors_do_not_fallback(monkeypatch):
    _reset_scraper_globals()
    via = MagicMock()
    monkeypatch.setattr(scraper_module, "_f95_get_via_extension", via)
    monkeypatch.setattr(
        scraper_module, "_f95_get", MagicMock(return_value=(404, "missing"))
    )
    assert (
        Scraper().get_thread_metadata("https://f95zone.to/threads/1/")["code"]
        == "not_found"
    )
    assert "browser_fallback" not in Scraper().get_thread_metadata(
        "https://f95zone.to/threads/1/"
    )
    via.assert_not_called()
    from core.scraper import _F95RequestError

    monkeypatch.setattr(
        scraper_module,
        "_f95_get",
        MagicMock(side_effect=_F95RequestError("navigation_timeout", "timed out")),
    )
    result = Scraper().get_thread_metadata("https://f95zone.to/threads/1/")
    assert result["code"] == "navigation_timeout"
    assert "browser_fallback" not in result
    via.assert_not_called()
    _reset_scraper_globals()


def test_extension_first_window_skips_urllib_then_expires(monkeypatch, thread_html):
    _reset_scraper_globals()
    now = [1000.0]
    monkeypatch.setattr(scraper_module.time, "monotonic", lambda: now[0])
    get = MagicMock(return_value=(503, "cf-challenge"))
    via = MagicMock(return_value=(200, thread_html))
    monkeypatch.setattr(scraper_module, "_f95_get", get)
    monkeypatch.setattr(scraper_module, "_f95_get_via_extension", via)
    monkeypatch.setattr(scraper_module.extension_bridge, "is_available", lambda: True)
    scraper = Scraper()
    first = scraper.get_thread_metadata("https://f95zone.to/threads/1/")
    assert first["success"] is True
    assert get.call_count == 1 and via.call_count == 1
    # Inside the window: extension first, urllib skipped.
    now[0] = 1100.0
    second = scraper.get_thread_metadata("https://f95zone.to/threads/2/")
    assert second["success"] is True
    assert get.call_count == 1 and via.call_count == 2
    # After expiry: urllib first again.
    now[0] = 2000.0
    get.return_value = (200, thread_html)
    third = scraper.get_thread_metadata("https://f95zone.to/threads/3/")
    assert third["success"] is True
    assert get.call_count == 2
    _reset_scraper_globals()


def test_disconnect_inside_window_uses_urllib(monkeypatch, thread_html):
    _reset_scraper_globals()
    now = [1000.0]
    monkeypatch.setattr(scraper_module.time, "monotonic", lambda: now[0])
    get = MagicMock(return_value=(503, "cf-challenge"))
    via = MagicMock(return_value=(200, thread_html))
    monkeypatch.setattr(scraper_module, "_f95_get", get)
    monkeypatch.setattr(scraper_module, "_f95_get_via_extension", via)
    available = [True]
    monkeypatch.setattr(
        scraper_module.extension_bridge, "is_available", lambda: available[0]
    )
    scraper = Scraper()
    assert scraper.get_thread_metadata("https://f95zone.to/threads/1/")["success"]
    now[0] = 1100.0
    available[0] = False
    get.return_value = (200, thread_html)
    result = scraper.get_thread_metadata("https://f95zone.to/threads/2/")
    assert result["success"] is True
    # Second request used urllib (get called again), not extension-first.
    assert get.call_count == 2 and via.call_count == 1
    _reset_scraper_globals()


def test_login_required_does_not_open_window(monkeypatch, thread_html):
    _reset_scraper_globals()
    now = [1000.0]
    monkeypatch.setattr(scraper_module.time, "monotonic", lambda: now[0])
    get = MagicMock(return_value=(200, "<title>Log in</title>"))
    via = MagicMock(return_value=(200, thread_html))
    monkeypatch.setattr(scraper_module, "_f95_get", get)
    monkeypatch.setattr(scraper_module, "_f95_get_via_extension", via)
    monkeypatch.setattr(scraper_module.extension_bridge, "is_available", lambda: True)
    scraper = Scraper()
    assert scraper.get_thread_metadata("https://f95zone.to/threads/1/")["success"]
    assert scraper_module._prefer_extension_until is None
    now[0] = 1100.0
    get.return_value = (200, thread_html)
    assert scraper.get_thread_metadata("https://f95zone.to/threads/2/")["success"]
    # No window, so the second request still tried urllib first.
    assert get.call_count == 2
    _reset_scraper_globals()


def test_window_opened_while_waiting_for_turn_applies_to_queued_request(monkeypatch):
    """A caller that waits for its turn must honour a challenge seen meanwhile.

    The transport choice belongs inside the shared F95 lock: otherwise every
    caller queued behind a slow request has already picked plain HTTP when the
    first challenge opens the extension-first window, and each of them sends
    one more avoidable request to F95.
    """
    _reset_scraper_globals()
    url = "https://f95zone.to/threads/1/"
    plain_requests: list[str] = []
    extension_requests: list[str] = []
    reached_plain = threading.Event()

    def fake_get(request_url):
        reached_plain.set()
        plain_requests.append(request_url)
        return (503, "cf-challenge")

    def fake_extension(request_url):
        extension_requests.append(request_url)
        return (503, "cf-challenge")

    monkeypatch.setattr(scraper_module, "_f95_get", fake_get)
    monkeypatch.setattr(scraper_module, "_f95_get_via_extension", fake_extension)
    monkeypatch.setattr(scraper_module.extension_bridge, "is_available", lambda: True)
    results: list[tuple[int, str, str | None]] = []
    scraper = Scraper()

    # Hold the lock like another F95 request that is already in flight. The
    # queued caller cannot choose a transport until it gets its turn.
    with scraper_module._F95_REQUEST_LOCK:
        worker = threading.Thread(
            target=lambda: results.append(scraper._fetch_with_fallback(url))
        )
        worker.start()
        # Before the fix the caller reaches the plain transport at once; with
        # the fix it is still waiting for the lock and this wait times out.
        _ = reached_plain.wait(1)
        scraper_module._prefer_extension_until = time.monotonic() + 900
    worker.join(timeout=5)
    assert not worker.is_alive()
    assert results
    assert plain_requests == []
    assert extension_requests == [url]
    _reset_scraper_globals()


def test_screenshots_collected_in_post_order(thread_html):
    result = Scraper()._extract_page(thread_html)
    assert result["screenshots"] == [
        "https://attachments.f95zone.to/2026/01/shot1-full.jpg",
        "https://attachments.f95zone.to/2026/01/shot2-full.jpg",
        "https://example.com/external-shot.png",
    ]


def test_screenshots_exclude_cover_smilie_and_reply(thread_html):
    result = Scraper()._extract_page(thread_html)
    screenshots = result["screenshots"]
    assert result["cover_image"] not in screenshots
    assert not any("smilie" in url for url in screenshots)
    assert "https://example.com/reply.png" not in screenshots


def test_screenshots_thumb_stripped_and_external_verbatim(thread_html):
    result = Scraper()._extract_page(thread_html)
    assert (
        "https://attachments.f95zone.to/2026/01/shot1-full.jpg" in result["screenshots"]
    )
    assert not any("/thumb/" in url for url in result["screenshots"])
    assert "https://example.com/external-shot.png" in result["screenshots"]


def test_screenshots_dedupe_thumb_and_full(thread_html):
    result = Scraper()._extract_page(thread_html)
    assert (
        result["screenshots"].count(
            "https://attachments.f95zone.to/2026/01/shot1-full.jpg"
        )
        == 1
    )


def test_screenshots_cap_at_20():
    images = "".join(
        f'<img class="bbImage" src="https://example.com/shot{i:02d}.png">'
        for i in range(25)
    )
    html = (
        "<title>Game [v1.0]</title>"
        '<h1 class="p-title-value">Game [v1.0]</h1>'
        '<article class="message-threadStarterPost">'
        f'<div class="bbWrapper"><img class="bbImage" src="https://example.com/cover.png">{images}</div>'
        "</article>"
    )
    result = Scraper()._extract_page(html)
    assert result["cover_image"] == "https://example.com/cover.png"
    assert len(result["screenshots"]) == 20
    assert result["screenshots"][0] == "https://example.com/shot00.png"
    assert result["screenshots"][-1] == "https://example.com/shot19.png"


def test_screenshots_empty_for_post_without_images():
    html = (
        "<title>Game [v1.0]</title>"
        '<h1 class="p-title-value">Game [v1.0]</h1>'
        '<article class="message-threadStarterPost">'
        '<div class="bbWrapper"><b>Version</b>: v1.0<br>No images here</div>'
        "</article>"
    )
    assert Scraper()._extract_page(html)["screenshots"] == []


def test_screenshots_carry_through_page_fallback_without_extra_request(
    monkeypatch, thread_html
):
    get = MagicMock(side_effect=[(200, '{"status":"ok","msg":{}}'), (200, thread_html)])
    monkeypatch.setattr(scraper_module, "_f95_get", get)
    scraper = Scraper()
    result = scraper.get_thread_version(
        "https://f95zone.to/threads/1/", include_metadata=True
    )
    assert result["success"] is True
    assert result["screenshots"] == [
        "https://attachments.f95zone.to/2026/01/shot1-full.jpg",
        "https://attachments.f95zone.to/2026/01/shot2-full.jpg",
        "https://example.com/external-shot.png",
    ]
    assert get.call_count == 2


def test_screenshots_carry_through_batch_and_metadata_fetch(monkeypatch, thread_html):
    get = MagicMock(side_effect=[checker_response(["1"]), (200, thread_html)])
    monkeypatch.setattr(scraper_module, "_f95_get", get)
    scraper = Scraper()
    result = scraper.get_thread_version(
        "https://f95zone.to/threads/1/", include_metadata=True
    )
    assert result["success"] is True
    assert result["screenshots"] == [
        "https://attachments.f95zone.to/2026/01/shot1-full.jpg",
        "https://attachments.f95zone.to/2026/01/shot2-full.jpg",
        "https://example.com/external-shot.png",
    ]
    assert get.call_count == 2


def test_check_versions_page_fallback_carries_screenshots(monkeypatch, thread_html):
    get = MagicMock(side_effect=[(200, '{"status":"ok","msg":{}}'), (200, thread_html)])
    monkeypatch.setattr(scraper_module, "_f95_get", get)
    results = Scraper().check_versions(["https://f95zone.to/threads/1/"])
    assert results["https://f95zone.to/threads/1/"]["screenshots"] == [
        "https://attachments.f95zone.to/2026/01/shot1-full.jpg",
        "https://attachments.f95zone.to/2026/01/shot2-full.jpg",
        "https://example.com/external-shot.png",
    ]
    assert get.call_count == 2


_GUEST_HIDDEN_PAGE = (
    "<title>Game [v1.0]</title>"
    '<h1 class="p-title-value">Game [v1.0]</h1>'
    '<article class="message-threadStarterPost">'
    '<div class="bbWrapper"><div class="messageHide messageHide--attach">'
    "Log in or register to see attachments</div></div></article>"
)
_SIGNED_IN_PAGE = _GUEST_HIDDEN_PAGE.replace(
    '<div class="messageHide messageHide--attach">'
    "Log in or register to see attachments</div>",
    '<img class="bbImage" src="https://example.com/cover.png">'
    '<img class="bbImage" src="https://example.com/shot.png">',
)


_STORE_HEADER = (
    '<b>Developer</b>: <a href="https://www.patreon.com/creator">Creator</a><br>'
    '<strong>Publisher:</strong> <a href="https://creator.itch.io/game">Publisher</a><br/>'
    '<b>sToReS</b>: <a href="https://www.dlsite.com/maniax/work/=/product_id/RJ123.html">DLsite</a>'
    ' | <a href="https://store.steampowered.com/app/456/?l=english">Steam</a><br />'
)


def test_first_post_store_links_ignore_notes_spoilers_and_replies():
    html = (
        '<h1 class="p-title-value">Game [v1.0]</h1>'
        '<article class="message-threadStarterPost"><div class="bbWrapper">'
        + _STORE_HEADER
        + '<b>Developer Notes</b>: <a href="https://store.steampowered.com/app/999/">Another game</a><br>'
        '<div class="bbCodeSpoiler"><div><b>Store</b>: '
        '<a href="https://vndb.org/v999">Hidden</a><br></div></div>'
        '<b>Downloads</b>: <a href="https://store.steampowered.com/app/888/">Download</a><br>'
        '</div></article><article class="message--post"><div class="bbWrapper">'
        '<b>Store</b>: <a href="https://vndb.org/v777">Reply</a>'
        "</div></article>"
    )
    links = Scraper()._extract_page(html)["store_links"]
    assert [(link["source"], link["id"]) for link in links] == [
        ("patreon", "creator"),
        ("itch", "creator/game"),
        ("dlsite", "RJ123"),
        ("steam", "456"),
    ]


def test_guest_first_post_hidden_links_yield_no_store_links():
    html = _GUEST_HIDDEN_PAGE.replace("messageHide--attach", "messageHide--link")
    assert Scraper()._extract_page(html)["store_links"] == []


def test_real_signed_in_first_post_store_links():
    html = (Path(__file__).parent / "fixtures/f95_thread_signed_in.html").read_text()
    assert Scraper()._extract_page(html)["store_links"] == [
        {
            "source": "other",
            "id": "https://ci-en.dlsite.com/creator/16998",
            "url": "https://ci-en.dlsite.com/creator/16998",
        },
        {
            "source": "dlsite",
            "id": "RJ01664771",
            "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01664771.html",
        },
    ]


@pytest.mark.parametrize("attachments", [False, True])
@pytest.mark.parametrize("available", [False, True])
def test_hidden_links_reload_signed_in_at_most_once(
    monkeypatch, attachments, available
):
    _reset_scraper_globals()
    hidden = '<div class="messageHide--link">Log in to see links</div>'
    guest = _GUEST_HIDDEN_PAGE.replace(
        '<div class="messageHide messageHide--attach">Log in or register to see attachments</div>',
        hidden
        + (
            '<div class="messageHide--attach">Hidden attachments</div>'
            if attachments
            else ""
        ),
    )
    signed_in = guest.replace(hidden, _STORE_HEADER)
    monkeypatch.setattr(
        scraper_module, "_f95_get", MagicMock(return_value=(200, guest))
    )
    monkeypatch.setattr(
        scraper_module.extension_bridge, "is_available", lambda: available
    )
    via_ext = MagicMock(return_value=(200, signed_in))
    monkeypatch.setattr(scraper_module, "_f95_get_via_extension", via_ext)
    result = Scraper()._get_page("1")
    assert result["success"]
    assert len(result["store_links"]) == (4 if available else 0)
    assert via_ext.call_count == int(available)
    _reset_scraper_globals()


@pytest.mark.parametrize("response", [(500, "Error"), (200, "<title>Log in</title>")])
def test_hidden_links_failed_reload_keeps_guest_metadata(monkeypatch, response):
    _reset_scraper_globals()
    guest = _GUEST_HIDDEN_PAGE.replace("messageHide--attach", "messageHide--link")
    monkeypatch.setattr(
        scraper_module, "_f95_get", MagicMock(return_value=(200, guest))
    )
    monkeypatch.setattr(scraper_module.extension_bridge, "is_available", lambda: True)
    monkeypatch.setattr(
        scraper_module, "_f95_get_via_extension", MagicMock(return_value=response)
    )
    result = Scraper()._get_page("1")
    assert result["success"]
    assert result["title"] == "Game [v1.0]"
    assert result["store_links"] == []
    _reset_scraper_globals()


def test_hidden_attachments_reload_through_extension(monkeypatch):
    monkeypatch.setattr("core.game_lookup.f95_thread_cover", lambda _: "")
    _reset_scraper_globals()
    monkeypatch.setattr(
        scraper_module, "_f95_get", MagicMock(return_value=(200, _GUEST_HIDDEN_PAGE))
    )
    monkeypatch.setattr(scraper_module.extension_bridge, "is_available", lambda: True)
    via_ext = MagicMock(return_value=(200, _SIGNED_IN_PAGE))
    monkeypatch.setattr(scraper_module, "_f95_get_via_extension", via_ext)
    result = Scraper()._get_page("1")
    assert result["screenshots"] == ["https://example.com/shot.png"]
    assert via_ext.call_count == 1
    _reset_scraper_globals()


def test_hidden_attachments_keep_guest_page_without_extension(monkeypatch):
    _reset_scraper_globals()
    monkeypatch.setattr(
        scraper_module, "_f95_get", MagicMock(return_value=(200, _GUEST_HIDDEN_PAGE))
    )
    monkeypatch.setattr(scraper_module.extension_bridge, "is_available", lambda: False)
    result = Scraper()._get_page("1")
    assert result["success"]
    assert result["screenshots"] == []
    _reset_scraper_globals()


def test_guest_page_cover_falls_back_to_catalog(monkeypatch):
    from core import game_lookup

    _reset_scraper_globals()
    monkeypatch.setattr(
        scraper_module, "_f95_get", MagicMock(return_value=(200, _GUEST_HIDDEN_PAGE))
    )
    monkeypatch.setattr(scraper_module.extension_bridge, "is_available", lambda: False)
    lookup = MagicMock(return_value="https://preview.f95zone.to/2026/01/cover.png")
    monkeypatch.setattr(game_lookup, "f95_thread_cover", lookup)
    result = Scraper()._get_page("1")
    assert result["success"]
    assert result["cover_image"] == "https://preview.f95zone.to/2026/01/cover.png"
    lookup.assert_called_once_with("1")

    # A cover found on the page itself wins over the catalog.
    monkeypatch.setattr(
        scraper_module, "_f95_get", MagicMock(return_value=(200, _SIGNED_IN_PAGE))
    )
    assert Scraper()._get_page("1")["cover_image"] == "https://example.com/cover.png"
    _reset_scraper_globals()


@pytest.mark.parametrize(
    "status,body,accepted",
    [(200, b"image", True), (403, b"blocked", False), (200, b"x" * 11, False)],
)
def test_binary_cover_fetch_bounded_without_fallback(
    monkeypatch, status, body, accepted
):
    monkeypatch.setattr(scraper_module, "_f95_last_request_finished", None)
    response = MagicMock()
    response.status = status
    response.read.return_value = body
    response.__enter__.return_value = response
    monkeypatch.setattr(scraper_module, "urlopen", lambda *a, **k: response)
    fallback = MagicMock(side_effect=AssertionError("No extension for covers"))
    monkeypatch.setattr(scraper_module.extension_bridge, "fetch", fallback)
    if accepted:
        assert (
            scraper_module.f95_get_bytes("https://attachments.f95zone.to/a.png", 10)
            == body
        )
    else:
        with pytest.raises(ValueError):
            scraper_module.f95_get_bytes("https://attachments.f95zone.to/a.png", 10)
    if status == 200:
        response.read.assert_called_once_with(11)
    fallback.assert_not_called()


def test_cover_and_foreground_requests_paced_with_foreground_priority(monkeypatch):
    monkeypatch.setattr(scraper_module, "_f95_last_request_finished", None)
    monkeypatch.setattr(scraper_module, "_f95_last_foreground_finished", None)
    monkeypatch.setattr(scraper_module, "get_request_interval_seconds", lambda: 0.03)
    entered, release = threading.Event(), threading.Event()
    events = []

    def urlopen(request, **kwargs):
        kind = "cover" if "attachments" in request.full_url else "page"
        events.append((kind + "-start", time.monotonic()))
        if len(events) == 1:
            entered.set()
            assert release.wait(3)
        response = MagicMock()
        response.status = 200
        response.headers.get_content_charset.return_value = "utf-8"

        def read(*args):
            events.append((kind + "-finish", time.monotonic()))
            return b"image"

        response.read.side_effect = read
        response.__enter__.return_value = response
        return response

    monkeypatch.setattr(scraper_module, "urlopen", urlopen)
    first = threading.Thread(
        target=scraper_module.f95_get_bytes,
        args=("https://attachments.f95zone.to/1.png", 100),
    )
    next_cover = threading.Thread(
        target=scraper_module.f95_get_bytes,
        args=("https://attachments.f95zone.to/2.png", 100),
    )
    foreground = threading.Thread(
        target=scraper_module._f95_get, args=("https://f95zone.to/threads/1/",)
    )
    first.start()
    assert entered.wait(3)
    next_cover.start()
    foreground.start()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        with scraper_module._F95_PRIORITY_LOCK:
            waiting = scraper_module._f95_foreground_waiters
        if waiting:
            break
        time.sleep(0.001)
    assert waiting
    release.set()
    for thread in (first, next_cover, foreground):
        thread.join(3)
        assert not thread.is_alive()
    assert [kind for kind, _ in events] == [
        "cover-start",
        "cover-finish",
        "page-start",
        "page-finish",
        "cover-start",
        "cover-finish",
    ]
    assert events[2][1] - events[1][1] >= 0.03
    assert events[4][1] - events[3][1] >= 0.03


def test_cover_waits_for_back_to_back_foreground_requests(monkeypatch):
    monkeypatch.setattr(scraper_module, "_f95_last_request_finished", None)
    monkeypatch.setattr(scraper_module, "_f95_last_foreground_finished", None)
    monkeypatch.setattr(scraper_module, "get_request_interval_seconds", lambda: 0.05)
    events = []
    first_page = threading.Event()

    def urlopen(request, **kwargs):
        kind = "cover" if "attachments" in request.full_url else "page"
        events.append(kind)
        if kind == "page":
            first_page.set()
        response = MagicMock()
        response.status = 200
        response.headers.get_content_charset.return_value = "utf-8"
        response.read.return_value = b"image"
        response.__enter__.return_value = response
        return response

    monkeypatch.setattr(scraper_module, "urlopen", urlopen)

    def bulk_check():
        for thread_id in range(3):
            _ = scraper_module._f95_get(f"https://f95zone.to/threads/{thread_id}/")
            time.sleep(0.01)  # caller handles the result before its next request

    foreground = threading.Thread(target=bulk_check)
    foreground.start()
    assert first_page.wait(3)
    cover = threading.Thread(
        target=scraper_module.f95_get_bytes,
        args=("https://attachments.f95zone.to/1.png", 100),
    )
    cover.start()
    for thread in (foreground, cover):
        thread.join(5)
        assert not thread.is_alive()
    assert events == ["page", "page", "page", "cover"]


def test_fetch_thread_download_links_extension_only(monkeypatch, caplog):
    from pathlib import Path
    from core import scraper as module

    calls = []
    monkeypatch.setattr(module.extension_bridge, "is_available", lambda: False)
    monkeypatch.setattr(module, "_f95_get_via_extension", lambda url: calls.append(url))
    result = module.fetch_thread_download_links(
        "https://f95zone.to/threads/example.123/"
    )
    assert result["code"] == "extension_unavailable"
    assert not calls
    monkeypatch.setattr(module.extension_bridge, "is_available", lambda: True)
    fixtures = Path(__file__).parent / "fixtures" / "f95_download_links"
    monkeypatch.setattr(
        module,
        "_f95_get_via_extension",
        lambda url: (200, (fixtures / "guest.html").read_text()),
    )
    assert (
        module.fetch_thread_download_links("https://f95zone.to/threads/123/")["code"]
        == "login_required"
    )
    monkeypatch.setattr(
        module,
        "_f95_get_via_extension",
        lambda url: (200, (fixtures / "signed_in.html").read_text()),
    )
    with caplog.at_level("INFO", logger="wlib.scraper"):
        result = module.fetch_thread_download_links(
            "https://f95zone.to/threads/example.123/"
        )
    assert result["success"] is True
    assert "Thread 123: found 7 download links" in caplog.text
    assert "https://" not in caplog.text


def test_download_resolve_releases_pacing_while_waiting(monkeypatch):
    import threading
    from core import scraper as module
    from core import extension_bridge as bridge

    sent = threading.Event()
    conn = bridge.BridgeConnection(send_text=lambda _: sent.set())
    bridge.reset_for_tests()
    bridge._register_connection(conn)
    bridge._handle_message(
        conn,
        {
            "type": "hello",
            "protocol": 2,
            "can_fetch": True,
            "can_resolve": True,
            "f95_user_handoff": True,
        },
    )
    monkeypatch.setattr(module, "get_request_interval_seconds", lambda: 0)
    errors = []

    def run():
        try:
            module.resolve_download_link("https://f95zone.to/dl/1/?fake", "mega")
        except bridge.BridgeFailed as exc:
            errors.append(str(exc))

    thread = threading.Thread(target=run)
    thread.start()
    try:
        assert sent.wait(1)
        assert module._run_paced_f95_request(lambda: "update check") == "update check"
    finally:
        bridge._remove_connection(conn)
        thread.join(1)
        bridge.reset_for_tests()
    assert errors == ["disconnected"]


def test_hidden_attachments_with_catalog_cover_skip_extension(monkeypatch):
    _reset_scraper_globals()
    monkeypatch.setattr(
        scraper_module, "_f95_get", MagicMock(return_value=(200, _GUEST_HIDDEN_PAGE))
    )
    monkeypatch.setattr(scraper_module.extension_bridge, "is_available", lambda: True)
    monkeypatch.setattr(
        "core.game_lookup.f95_thread_cover", lambda _: "https://example.com/cover.png"
    )
    via_ext = MagicMock(return_value=(200, _SIGNED_IN_PAGE))
    monkeypatch.setattr(scraper_module, "_f95_get_via_extension", via_ext)
    assert Scraper()._get_page("1")["cover_image"] == "https://example.com/cover.png"
    via_ext.assert_not_called()
    _reset_scraper_globals()


@pytest.mark.parametrize(
    "failure",
    [
        (502, "<title>Bad gateway</title>"),
        scraper_module._F95RequestError("navigation_timeout", "Timed out"),
    ],
)
def test_checker_outage_does_not_fan_out_to_pages(monkeypatch, failure):
    scraper_module._prefer_extension_until = None
    scraper_module._f95_last_request_finished = None
    get = MagicMock(side_effect=[failure])
    monkeypatch.setattr(scraper_module, "_f95_get", get)
    monkeypatch.setattr(scraper_module.extension_bridge, "is_available", lambda: False)
    urls = [f"https://f95zone.to/threads/{i}/" for i in range(1, 6)]
    results = Scraper().check_versions(urls)
    assert get.call_count == 1
    assert all(results[url]["success"] is False for url in urls)
    scraper_module._prefer_extension_until = None
    scraper_module._f95_last_request_finished = None
    scraper_module._f95_last_foreground_finished = None


def test_single_check_still_tries_its_page_after_checker_timeout(
    monkeypatch, thread_html
):
    get = MagicMock(
        side_effect=[
            scraper_module._F95RequestError("navigation_timeout", "Timed out"),
            (200, thread_html),
        ]
    )
    monkeypatch.setattr(scraper_module, "_f95_get", get)
    result = Scraper().get_thread_version("https://f95zone.to/threads/1/")
    assert result["version"] == "1.10"
    assert get.call_count == 2


def test_unknown_charset_falls_back_to_utf8():
    assert scraper_module._decode_body("café".encode(), "x-no-such-charset") == "café"


def test_src_lookup_ignores_data_src():
    opening = '<img data-src="https://a/full.jpg" src="https://a/thumb.jpg">'
    assert scraper_module._attribute(opening, "src") == "https://a/thumb.jpg"
    assert scraper_module._attribute(opening, "data-src") == "https://a/full.jpg"
    assert scraper_module._attribute('<img data-src="https://a/x.jpg">', "src") == ""


def test_unclosed_tag_in_spoiler_keeps_later_store_links():
    html = (
        '<div class="bbCodeSpoiler"><div>hidden <b>unclosed</div></div>'
        '<div><b>Store</b>: <a href="https://store.steampowered.com/app/123/">Steam</a></div>'
    )
    links = scraper_module._StoreHeaderParser().collect(html)
    assert [(link["source"], link["id"]) for link in links] == [("steam", "123")]


def test_rate_limit_starts_a_cooldown(monkeypatch):
    import core.scraper as scraper_module

    monkeypatch.setattr(scraper_module, "get_request_interval_seconds", lambda: 0)
    calls = []

    def fake_get(url):
        calls.append(url)
        return 429, ""

    monkeypatch.setattr(scraper_module, "_urllib_f95_get", fake_get)
    assert scraper_module._f95_get("https://f95zone.to/a") == (429, "")
    with pytest.raises(scraper_module._F95RequestError) as exc:
        scraper_module._f95_get("https://f95zone.to/b")
    assert exc.value.code == "rate_limited" and len(calls) == 1


def test_cut_off_error_body_keeps_status(monkeypatch):
    import io
    from http.client import IncompleteRead
    from urllib.error import HTTPError

    import core.scraper as scraper_module

    class Broken(io.BytesIO):
        def read(self, *args):
            raise IncompleteRead(b"partial")

    def fail(*args, **kwargs):
        from email.message import Message

        raise HTTPError("https://f95zone.to/x", 503, "err", Message(), Broken())

    monkeypatch.setattr(scraper_module, "urlopen", fail)
    assert scraper_module._urllib_f95_get("https://f95zone.to/x") == (503, "")


def test_quoted_not_found_text_does_not_mark_thread_deleted():
    from core.scraper import Scraper

    html = '<h1 class="p-title-value">My Game</h1><blockquote>The requested thread could not be found.</blockquote>'
    assert Scraper()._classify_page_issue(200, "My Game", html) is None


def test_list_request_and_thread_request_do_not_overlap(monkeypatch):
    _reset_scraper_globals()
    monkeypatch.setattr(scraper_module, "get_request_interval_seconds", lambda: 0)
    spans: list[tuple[str, float, float]] = []
    list_started = threading.Event()

    def slow_list_page() -> str:
        start = time.monotonic()
        list_started.set()
        time.sleep(0.2)
        spans.append(("list", start, time.monotonic()))
        return "list"

    def thread_page(_url: str) -> tuple[int, str]:
        start = time.monotonic()
        time.sleep(0.05)
        spans.append(("thread", start, time.monotonic()))
        return 200, "<html></html>"

    monkeypatch.setattr(scraper_module, "_urllib_f95_get", thread_page)
    worker = threading.Thread(
        target=lambda: scraper_module.run_paced_f95_request(slow_list_page)
    )
    worker.start()
    assert list_started.wait(2)
    assert scraper_module._f95_get("https://f95zone.to/threads/1/") == (
        200,
        "<html></html>",
    )
    worker.join(2)
    assert [name for name, _, _ in spans] == ["list", "thread"]
    assert spans[1][1] >= spans[0][2]
    _reset_scraper_globals()
