# SPDX-License-Identifier: GPL-3.0-or-later
"""Live Ryuugames reads over the recorded answers (design D6, D9)."""

from __future__ import annotations

import io
import json
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from catalog_server.sources.ryuugames import clean_title as builder_clean_title
from core import ryuugames

FIXTURES = Path(__file__).parent / "fixtures"
CASES = json.loads((FIXTURES / "ryuugames" / "title_cases.json").read_text())


class _Answer(io.BytesIO):
    def __init__(
        self, body: bytes, kind: str = "application/json; charset=UTF-8"
    ) -> None:
        super().__init__(body)
        self.headers = Message()
        self.headers["Content-Type"] = kind


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Answers every request from the recorded posts; returns the URLs asked."""
    posts = {
        str(post["id"]): post
        for post in json.loads(
            (FIXTURES / "catalog" / "ryuugames_posts.json").read_text(encoding="utf-8")
        )
    }
    singles = {
        "116270": (FIXTURES / "ryuugames" / "post_ryuucloud.json").read_bytes(),
        "24446": (FIXTURES / "ryuugames" / "post_safelink.json").read_bytes(),
    }
    asked: list[str] = []

    def urlopen(request, timeout: float = 0):  # noqa: ANN001
        url = request.full_url
        asked.append(url)
        assert request.get_header("User-agent").startswith("wLib/")
        path = urlsplit(url).path
        if path.endswith("/posts"):
            ids = parse_qs(urlsplit(url).query)["include"][0].split(",")
            assert len(ids) <= ryuugames.BATCH_SIZE
            return _Answer(json.dumps([posts[i] for i in ids if i in posts]).encode())
        post_id = path.rsplit("/", 1)[1]
        if post_id in singles:
            return _Answer(singles[post_id])
        raise HTTPError(url, 404, "Not Found", Message(), io.BytesIO(b"{}"))

    monkeypatch.setattr(ryuugames, "urlopen", urlopen)
    monkeypatch.setattr(ryuugames, "PACE_SECONDS", 0.0)
    return asked


@pytest.mark.parametrize("case", CASES, ids=[case["raw"][:30] for case in CASES])
def test_version_rule_matches_the_catalog_builder(case: dict[str, object]) -> None:
    expected = (case["title"], case["version"])
    assert ryuugames.clean_title(str(case["raw"])) == expected
    assert builder_clean_title(str(case["raw"])) == expected


def test_versions_of_recorded_posts_and_a_missing_post(site: list[str]) -> None:
    read = ryuugames.post_versions(["116270", "24446", "999", "bad"])
    assert read.found["116270"] == ryuugames.PostVersion(
        "V2.7.1", read.found["116270"].modified
    )
    assert read.found["24446"].version == ""
    assert "999" not in read.found and not read.failed
    assert len(site) == 1


def test_250_posts_make_3_requests(site: list[str]) -> None:
    read = ryuugames.post_versions([str(n) for n in range(1, 251)])
    assert len(site) == 3
    assert not read.failed


@pytest.mark.parametrize(
    "failure",
    [
        lambda url: HTTPError(
            url, 503, "Service Unavailable", Message(), io.BytesIO(b"")
        ),
        lambda url: TimeoutError("timed out"),
    ],
)
def test_a_failed_request_marks_its_posts_failed(monkeypatch, failure) -> None:
    def urlopen(request, timeout: float = 0):  # noqa: ANN001
        raise failure(request.full_url)

    monkeypatch.setattr(ryuugames, "urlopen", urlopen)
    monkeypatch.setattr(ryuugames, "PACE_SECONDS", 0.0)
    read = ryuugames.post_versions(["116270", "24446"])
    assert read.failed == {"116270", "24446"} and not read.found
    with pytest.raises(ryuugames.RyuugamesError):
        _ = ryuugames.read_post("116270", "https://www.ryuugames.com/x/")


def test_a_challenge_page_is_a_failure(monkeypatch) -> None:
    monkeypatch.setattr(
        ryuugames,
        "urlopen",
        lambda request, timeout=0: _Answer(b"<html>Just a moment</html>", "text/html"),
    )
    monkeypatch.setattr(ryuugames, "PACE_SECONDS", 0.0)
    assert ryuugames.post_versions(["116270"]).failed == {"116270"}


def test_post_download_section(site: list[str]) -> None:
    page = "https://www.ryuugames.com/eng-snow-x-hime-uncensored/"
    post = ryuugames.read_post("116270", page)
    assert post.version == "V2.7.1"
    assert post.password == "ryuugames.com"
    first = post.mirrors[0]
    assert (first.host, first.label, first.in_app) == ("ryuucloud", "RyuuCloud", False)
    assert first.url.startswith("http://cloud.ryuugames.com/")
    buttons = post.mirrors[1:]
    assert all(m.url == page and not m.in_app for m in buttons)
    assert ("mega", "MegaNZ (Server2)") in [(m.host, m.label) for m in buttons]

    other = ryuugames.read_post("24446", "https://www.ryuugames.com/aniyome/")
    masked = other.mirrors[0]
    assert (masked.host, masked.label, masked.in_app) == ("mega", "MEGA", False)
    assert urlsplit(masked.url).hostname == "ouo.io"
    assert [m.label for m in other.mirrors[1:]] == [
        "UPLOADHUB",
        "TERABOX",
        "TB2",
        "ONEDRIVE",
        "MEGA",
    ]


def test_a_bare_in_app_link_downloads_in_the_app() -> None:
    html = (
        '<h4>LINK DOWNLOAD</h4><p><a href="https://pixeldrain.com/u/abc123">Pixeldrain</a> '
        '<a href="https://example.com/file">Other</a></p><h4>HOW TO INSTALL</h4>'
        '<a href="https://pixeldrain.com/u/zzz">not in the section</a>'
    )
    mirrors, password = ryuugames.read_post_section(
        html, "https://www.ryuugames.com/p/"
    )
    assert [(m.host, m.in_app) for m in mirrors] == [
        ("pixeldrain", True),
        ("other", False),
    ]
    assert password == ""


def test_a_missing_post_fails(site: list[str]) -> None:
    with pytest.raises(ryuugames.RyuugamesError):
        _ = ryuugames.read_post("999", "https://www.ryuugames.com/x/")
