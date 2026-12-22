# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for core.changelog parsing, splitting, keys, selection and limits."""

from __future__ import annotations

import time

import pytest

from core.changelog import (
    MAX_CHANGELOG_CHARS,
    ParsedChangelog,
    changelog_key,
    parse_changelog,
    select_changelog,
)


def _spoiler(body: str, title: str = "") -> str:
    label = (
        f'<span>Spoiler: <span class="bbCodeSpoiler-button-title">{title}</span></span>'
        if title
        else "<span>Spoiler</span>"
    )
    return (
        '<div class="bbCodeSpoiler">'
        '<button type="button" class="button bbCodeSpoiler-button">'
        f'<span class="button-text">{label}</span></button>'
        '<div class="bbCodeSpoiler-content">'
        '<div class="bbCodeBlock bbCodeBlock--spoiler">'
        f'<div class="bbCodeBlock-content">{body}</div>'
        "</div></div></div>"
    )


def _page(
    first_post: str, *, logged_in: bool = True, replies: list[str] | None = None
) -> str:
    flag = "true" if logged_in else "false"
    reply_html = "".join(
        f'<article class="message message--post js-post"><div class="bbWrapper">{reply}</div></article>'
        for reply in (replies or [])
    )
    return (
        "<!DOCTYPE html>"
        f'<html id="XF" data-logged-in="{flag}"><body>'
        '<article class="message message--post message-threadStarterPost">'
        '<div class="message-body"><div class="bbWrapper">'
        f"{first_post}"
        "</div></div></article>"
        f"{reply_html}"
        "</body></html>"
    )


# --- Task 1.1: First-post reader and section finder ---


def test_label_before_untitled_spoiler_and_ignores_later_sections() -> None:
    html = _page(
        "<b>Overview:</b><br>Story text.<br><br>"
        "<b>Changelog:</b><br>"
        + _spoiler("<b>v0.10</b><br>Added chapter 4.<br><b>v0.9</b><br>Fixed audio.")
        + "<br><b>Developer Notes:</b><br>"
        + _spoiler("Thanks for playing!")
    )
    parsed = parse_changelog(html)
    assert parsed is not None
    assert not parsed.signed_out
    assert parsed.split is True
    assert [e["version"] for e in parsed.entries] == ["v0.10", "v0.9"]
    assert parsed.entries[0]["text"] == "Added chapter 4."
    assert parsed.entries[1]["text"] == "Fixed audio."
    assert "Thanks for playing" not in parsed.entries[1]["text"]


def test_titled_spoiler_and_spelling_variants() -> None:
    for title in ("Changelog", "Changelog:", "Change-log", "Change Log"):
        html = _page(
            "<b>Overview:</b><br>Intro.<br>"
            + _spoiler("<b>v1.2</b><br>New route.", title=title)
            + "<b>DOWNLOAD</b><br>Win: Host"
        )
        parsed = parse_changelog(html)
        assert parsed is not None
        assert parsed.split is True
        assert parsed.entries == ({"version": "v1.2", "text": "New route."},)


def test_label_with_plain_text_stops_at_next_section_or_download() -> None:
    html = _page(
        "<b>Overview:</b><br>Story.<br><br>"
        "<b>Change-log</b><br>"
        "<b>v0.5</b><br>- Added two endings<br><br>"
        "<b>v0.4</b><br>- Initial release<br><br>"
        "<b>DOWNLOAD</b><br>Win: Pixeldrain<br>"
        "<b>Developer Notes:</b><br>Secret note"
    )
    parsed = parse_changelog(html)
    assert parsed is not None
    assert [e["version"] for e in parsed.entries] == ["v0.5", "v0.4"]
    assert "Pixeldrain" not in parsed.entries[1]["text"]
    assert "Secret note" not in parsed.entries[1]["text"]


def test_nested_spoilers_preserve_order_and_entries() -> None:
    inner_08 = _spoiler("<b>v0.08</b><br>First beta.")
    inner_09 = _spoiler(f"<b>v0.09</b><br>Second beta.<br>{inner_08}", title="Older")
    html = _page(
        "<b>Changelog:</b><br>"
        + _spoiler(f"<b>v0.10</b><br>Latest release.<br>{inner_09}")
    )
    parsed = parse_changelog(html)
    assert parsed is not None
    assert parsed.split is True
    assert [e["version"] for e in parsed.entries] == ["v0.10", "v0.09", "v0.08"]
    assert parsed.entries[0]["text"] == "Latest release."
    assert parsed.entries[1]["text"] == "Second beta."
    assert parsed.entries[2]["text"] == "First beta."


def test_nested_spoiler_with_version_in_title() -> None:
    inner = _spoiler("Fixed save loading.", title="v0.09")
    html = _page(
        "<b>Changelog:</b><br>" + _spoiler(f"<b>v0.10</b><br>New scenes.<br>{inner}")
    )
    parsed = parse_changelog(html)
    assert parsed is not None
    assert [e["version"] for e in parsed.entries] == ["v0.10", "v0.09"]
    assert parsed.entries[1]["text"] == "Fixed save loading."


def test_reply_quoting_changelog_is_ignored() -> None:
    html = _page(
        "<b>Overview:</b><br>No changelog here.<br><b>DOWNLOAD</b><br>Win: Host",
        replies=["<b>Changelog:</b><br>" + _spoiler("<b>v2.0</b><br>From a reply.")],
    )
    assert parse_changelog(html) is None


def test_signed_out_f95_page_and_message_hide() -> None:
    guest_html = _page(
        "<b>Changelog:</b><br>"
        + _spoiler(
            '<div class="messageHide messageHide--spoiler">'
            "You don't have permission to view the spoiler content</div>"
        ),
        logged_in=False,
    )
    parsed = parse_changelog(guest_html, site="f95")
    assert parsed is not None
    assert parsed.signed_out is True
    assert parsed.entries == ()

    # Even without a visible changelog section, a signed-out F95 page counts as signed out.
    guest_no_section = _page("<b>Overview:</b><br>Short text.", logged_in=False)
    parsed_no_section = parse_changelog(guest_no_section, site="f95")
    assert parsed_no_section is not None
    assert parsed_no_section.signed_out is True

    # A signed-in page whose changelog section contains messageHide also counts as signed out.
    hidden_section = _page(
        "<b>Changelog:</b><br>"
        + _spoiler('<div class="messageHide">Hidden spoiler</div>'),
        logged_in=True,
    )
    parsed_hidden = parse_changelog(hidden_section, site="f95")
    assert parsed_hidden is not None
    assert parsed_hidden.signed_out is True


def test_signed_out_lc_page_with_visible_changelog_is_readable() -> None:
    html = _page(
        _spoiler("<b>v1.4</b><br>Visible on LC without login.", title="Changelog"),
        logged_in=False,
    )
    parsed = parse_changelog(html, site="lc")
    assert parsed is not None
    assert parsed.signed_out is False
    assert parsed.entries == (
        {"version": "v1.4", "text": "Visible on LC without login."},
    )


def test_page_without_changelog_returns_none() -> None:
    html = _page(
        "<b>Overview:</b><br>Just a game description.<br>"
        + _spoiler("Screenshots inside", title="Gallery")
        + "<br><b>DOWNLOAD</b><br>Win: Host"
    )
    assert parse_changelog(html) is None


# --- Task 1.2: Splitting entries at version headings ---


def test_spec_headings_each_start_an_entry() -> None:
    body = (
        "<b>v0.10</b><br>Entry A<br><br>"
        "<b>[Ver1.1] December 14, 2026</b><br>Entry B<br><br>"
        "<b>Changelog (wip.8642):</b><br>Entry C<br><br>"
        "<b>v0.3.74.2 - Hotfix</b><br>Entry D<br><br>"
        "<b>Episode 2 - Part 3</b><br>Entry E"
    )
    parsed = parse_changelog(_page("<b>Changelog:</b>" + _spoiler(body)))
    assert parsed is not None
    assert parsed.split is True
    assert [e["version"] for e in parsed.entries] == [
        "v0.10",
        "[Ver1.1] December 14, 2026",
        "Changelog (wip.8642)",
        "v0.3.74.2 - Hotfix",
        "Episode 2 - Part 3",
    ]
    assert [e["text"] for e in parsed.entries] == [
        "Entry A",
        "Entry B",
        "Entry C",
        "Entry D",
        "Entry E",
    ]


def test_non_heading_lines_stay_in_entry() -> None:
    body = (
        "<b>v0.10</b><br>"
        "- Saves from v0.8 still work<br>"
        "<b>What's new</b><br>"
        "<b>3 new scenes</b><br>"
        "<b>Known issues</b><br>"
        "<b>2026-12-14</b><br>"
        "<b>14.12.2026</b><br>"
        "<b>December 14, 2026</b><br>"
        "<ul><li>v0.9 compatibility note</li></ul>"
    )
    parsed = parse_changelog(_page("<b>Changelog:</b>" + _spoiler(body)))
    assert parsed is not None
    assert parsed.split is True
    assert len(parsed.entries) == 1
    assert parsed.entries[0]["version"] == "v0.10"
    text = parsed.entries[0]["text"]
    assert "- Saves from v0.8 still work" in text
    assert "What's new" in text
    assert "3 new scenes" in text
    assert "Known issues" in text
    assert "2026-12-14" in text
    assert "14.12.2026" in text
    assert "December 14, 2026" in text
    assert "• v0.9 compatibility note" in text


def test_no_version_headings_stays_unsplit() -> None:
    body = "<b>FIXES:</b><br>- Fixed crash on start<br>- Improved UI"
    parsed = parse_changelog(_page("<b>Changelog:</b>" + _spoiler(body)))
    assert parsed is not None
    assert parsed.split is False
    assert parsed.entries == (
        {"version": "", "text": "FIXES:\n- Fixed crash on start\n- Improved UI"},
    )


# --- Task 1.3: Display-only version key and selection rules ---


def test_changelog_key_equivalences_and_date_stripping() -> None:
    assert changelog_key("Ep.2 P3") == changelog_key("Episode 2 - Part 3")
    assert changelog_key("[Ver1.1]") == changelog_key("v1.1")
    assert changelog_key("[Ver1.1] December 14, 2026") == changelog_key("1.1")
    assert changelog_key("Changelog (wip.8642):") == changelog_key("wip.8642")
    assert changelog_key("Ch.04 Pt.2") == changelog_key("Chapter 4 Part 2")
    assert changelog_key("S2E3") == changelog_key("Season 2 Episode 3")
    # Four-part dotted version must not be eaten by a 2-digit-year date rule.
    assert changelog_key("0.2.75.1") == (("v", "0.2.75.1"),)
    # Dotted letter suffix matches both dotted and suffixed forms.
    assert changelog_key("0.3.f") == changelog_key("0.3.f.for.finale Hear Me Out")
    assert changelog_key("0.3.f") != changelog_key("0.3e")
    assert changelog_key("Demo") == ()


def test_real_layouts_dotted_letter_heading_and_middle_range_entry() -> None:
    # Fixture for dotted letter suffix heading ("0.3.f.for.finale ...").
    body = "<b>0.3.f.for.finale Release</b><br>Finale scene.<br><b>0.3e Beta</b><br>Earlier build."
    parsed = parse_changelog(_page("<b>Changelog:</b>" + _spoiler(body)))
    assert parsed is not None
    assert parsed.split is True
    assert [e["version"] for e in parsed.entries] == [
        "0.3.f.for.finale Release",
        "0.3e Beta",
    ]
    view = select_changelog(parsed, installed="0.3e", latest="0.3.f")
    assert [e["version"] for e in view["shown"]] == ["0.3.f.for.finale Release"]
    assert view["notes"] == []

    # Fixture for a range entry ("v0.1.1 - v0.1.9") inside an ordered changelog.
    ranged = ParsedChangelog(
        entries=(
            {"version": "v0.3.7", "text": "Latest"},
            {"version": "v0.1.1 - v0.1.9", "text": "Early fixes"},
            {"version": "v0.1", "text": "Start"},
        ),
        split=True,
        truncated=False,
    )
    ranged_view = select_changelog(ranged, installed="0.0.5", latest="0.3.7")
    assert len(ranged_view["shown"]) == 3
    assert ranged_view["notes"] == []


def test_select_several_versions_behind() -> None:
    parsed = ParsedChangelog(
        entries=(
            {"version": "0.10", "text": "Ten"},
            {"version": "0.09", "text": "Nine"},
            {"version": "0.08", "text": "Eight"},
            {"version": "0.07", "text": "Seven"},
            {"version": "0.06", "text": "Six"},
        ),
        split=True,
        truncated=False,
    )
    # The spec's example: the game says "0.7", the changelog says "0.07".
    for installed in ("0.07", "0.7"):
        view = select_changelog(parsed, installed=installed, latest="0.10")
        assert [e["version"] for e in view["shown"]] == ["0.10", "0.09", "0.08"]
        assert [e["version"] for e in view["older"]] == ["0.07", "0.06"]
        assert view["notes"] == []


def test_select_first_entry_not_newer_than_installed() -> None:
    parsed = ParsedChangelog(
        entries=(
            {"version": "0.10", "text": "Ten"},
            {"version": "0.09", "text": "Nine"},
            {"version": "0.07", "text": "Seven"},
        ),
        split=True,
        truncated=False,
    )
    view = select_changelog(parsed, installed="0.08", latest="0.10")
    assert [e["version"] for e in view["shown"]] == ["0.10", "0.09"]
    assert [e["version"] for e in view["older"]] == ["0.07"]
    assert view["notes"] == []


def test_select_ascending_order_is_reversed() -> None:
    parsed = ParsedChangelog(
        entries=(
            {"version": "0.1", "text": "One"},
            {"version": "0.2", "text": "Two"},
            {"version": "0.3", "text": "Three"},
        ),
        split=True,
        truncated=False,
    )
    view = select_changelog(parsed, installed="0.1", latest="0.3")
    assert [e["version"] for e in view["shown"]] == ["0.3", "0.2"]
    assert [e["version"] for e in view["older"]] == ["0.1"]
    assert view["notes"] == []


def test_select_installed_missing_and_na_entry() -> None:
    parsed = ParsedChangelog(
        entries=(
            {"version": "0.3", "text": "N/A"},
            {"version": "0.2", "text": "Real changes"},
            {"version": "0.1", "text": "Start"},
        ),
        split=True,
        truncated=False,
    )
    view = select_changelog(parsed, installed="Demo", latest="0.3")
    assert [e["version"] for e in view["shown"]] == ["0.2"]
    assert [e["version"] for e in view["older"]] == ["0.3", "0.1"]
    assert view["notes"] == ["installed_missing"]


def test_select_wishlist_no_installed_version() -> None:
    parsed = ParsedChangelog(
        entries=(
            {"version": "0.3", "text": "TBA"},
            {"version": "0.2", "text": "Big update"},
            {"version": "0.1", "text": "First"},
        ),
        split=True,
        truncated=False,
    )
    view = select_changelog(parsed, installed="", latest="0.3")
    assert [e["version"] for e in view["shown"]] == ["0.2"]
    assert [e["version"] for e in view["older"]] == ["0.3", "0.1"]
    assert view["notes"] == []


def test_select_latest_missing_when_changelog_lags() -> None:
    parsed = ParsedChangelog(
        entries=(
            {"version": "wip.8642", "text": "Previous build"},
            {"version": "wip.8640", "text": "Older build"},
        ),
        split=True,
        truncated=False,
    )
    view = select_changelog(parsed, installed="wip.8642", latest="wip.8648")
    assert view["shown"] == []
    assert [e["version"] for e in view["older"]] == ["wip.8642", "wip.8640"]
    assert view["notes"] == ["latest_missing"]


def test_select_both_latest_and_installed_missing() -> None:
    parsed = ParsedChangelog(
        entries=(
            {"version": "0.3", "text": "Three"},
            {"version": "0.2", "text": "Two"},
        ),
        split=True,
        truncated=False,
    )
    view = select_changelog(parsed, installed="Demo", latest="0.4")
    assert [e["version"] for e in view["shown"]] == ["0.3"]
    assert [e["version"] for e in view["older"]] == ["0.2"]
    assert view["notes"] == ["latest_missing", "installed_missing"]


def test_select_duplicate_headings() -> None:
    parsed = ParsedChangelog(
        entries=(
            {"version": "0.10", "text": "Hotfix"},
            {"version": "0.10", "text": "Main release"},
            {"version": "0.09", "text": "Previous"},
            {"version": "0.09", "text": "Earlier 0.09"},
        ),
        split=True,
        truncated=False,
    )
    view = select_changelog(parsed, installed="0.09", latest="0.10")
    assert [(e["version"], e["text"]) for e in view["shown"]] == [
        ("0.10", "Hotfix"),
        ("0.10", "Main release"),
    ]
    assert len(view["older"]) == 2
    assert view["notes"] == []


def test_select_loose_episode_match_for_latest() -> None:
    parsed = ParsedChangelog(
        entries=(
            {"version": "Episode 2 - Part 3", "text": "Finale"},
            {"version": "Episode 2 - Part 2", "text": "Middle"},
        ),
        split=True,
        truncated=False,
    )
    view = select_changelog(parsed, installed="Ep.2 P2", latest="Ep.2 P3")
    assert [e["version"] for e in view["shown"]] == ["Episode 2 - Part 3"]
    assert [e["version"] for e in view["older"]] == ["Episode 2 - Part 2"]
    assert view["notes"] == []


def test_select_unsplit_notes() -> None:
    unsplit_missing = ParsedChangelog(
        entries=({"version": "", "text": "FIXES:\n- Fixed crash"},),
        split=False,
        truncated=False,
    )
    view = select_changelog(unsplit_missing, installed="0.1", latest="0.2")
    assert view["shown"] == [{"version": "", "text": "FIXES:\n- Fixed crash"}]
    assert view["older"] == []
    assert view["notes"] == ["unsplit"]

    unsplit_named = ParsedChangelog(
        entries=({"version": "", "text": "Changes in v0.2: fixed crash"},),
        split=False,
        truncated=False,
    )
    view_named = select_changelog(unsplit_named, installed="0.1", latest="0.2")
    assert view_named["notes"] == []


# --- Task 1.4: Plain text, sanitization, 200,000-char limit and speed ---


def test_plain_text_strips_urls_images_scripts_and_keeps_literal_markup() -> None:
    body = (
        "<b>v1.0</b><br>"
        'See <a href="https://evil.invalid/path">patch notes</a> for details.<br>'
        '<img src="https://evil.invalid/pic.png" alt="ignored alt">'
        "<script>alert(1)</script><style>body{color:red}</style>"
        "<noscript>hidden</noscript>"
        '<button type="button">Copy</button>'
        "Rendered &lt;b&gt;new&lt;/b&gt; &amp; &quot;quoted&quot;."
    )
    parsed = parse_changelog(_page("<b>Changelog:</b>" + _spoiler(body)))
    assert parsed is not None
    text = parsed.entries[0]["text"]
    assert "patch notes" in text
    assert "evil.invalid" not in text
    assert "ignored alt" not in text
    assert "alert(1)" not in text
    assert "color:red" not in text
    assert "hidden" not in text
    assert "Copy" not in text
    assert 'Rendered <b>new</b> & "quoted".' in text


def test_truncation_at_200k_and_nested_spoiler_performance() -> None:
    # Build a 200,000+ character changelog with 300 nested spoilers.
    chunk = "A" * 660
    nested = "<b>v0.0</b><br>Base release."
    for idx in range(1, 301):
        nested = f"<b>v0.{idx}</b><br>{chunk}<br>" + _spoiler(
            nested, title=f"Older {idx}"
        )
    html = _page("<b>Changelog:</b>" + _spoiler(nested))

    start = time.perf_counter()
    parsed = parse_changelog(html)
    elapsed = time.perf_counter() - start

    assert parsed is not None
    assert parsed.truncated is True
    total_chars = sum(len(e["version"]) + len(e["text"]) for e in parsed.entries)
    assert total_chars <= MAX_CHANGELOG_CHARS
    assert elapsed < 0.5, f"Parsing took {elapsed:.3f}s (limit 0.5s)"


# --- Layouts from real threads that the first version of the parser misread ---


def _versions(body: str) -> list[str]:
    parsed = parse_changelog(_page("<b>Changelog:</b>" + _spoiler(body)))
    assert parsed is not None
    return [entry["version"] for entry in parsed.entries]


@pytest.mark.parametrize(
    ("heading", "version"),
    [
        ("<b>v0.2</b>:", "v0.2"),  # the colon stands outside the bold
        ("v0.2", "v0.2"),
        ("21.7.2:", "21.7.2"),
        ("[Ver0.2] December 14, 2026", "[Ver0.2] December 14, 2026"),
        ("v0.67.1 bug fix:", "v0.67.1 bug fix"),
    ],
)
def test_clear_version_line_needs_no_bold_or_blank_line(
    heading: str, version: str
) -> None:
    body = f"<b>v0.3</b><br>- New<br>{heading}<br>- Old"
    assert _versions(body) == ["v0.3", version]


@pytest.mark.parametrize(
    "line",
    [
        "<b>Day 4 comes to a climax in this release.</b>",
        "<b>1.5 GB smaller download</b>",
        "0.8.5c works fine, but it missed a file",
        "Chapter 3",
    ],
)
def test_line_that_only_mentions_a_version_stays_in_its_entry(line: str) -> None:
    assert _versions(f"<b>v0.3</b><br>- New<br>{line}<br><b>v0.2</b>") == [
        "v0.3",
        "v0.2",
    ]


def test_nested_spoiler_title_stays_in_the_text() -> None:
    body = f"<b>v0.3</b><br>{_spoiler('- Crash', title='Bug fixes')}<b>v0.2</b><br>Old"
    parsed = parse_changelog(_page("<b>Changelog:</b>" + _spoiler(body)))
    assert parsed is not None
    assert parsed.entries[0] == {"version": "v0.3", "text": "Bug fixes\n- Crash"}


def test_text_on_the_label_line_and_pointer_only_changelogs() -> None:
    parsed = parse_changelog(
        _page("<b>Changelog:</b> Fixed the gallery<br>- Typos<br><b>OS:</b> Windows")
    )
    assert parsed is not None
    assert parsed.entries == ({"version": "", "text": "Fixed the gallery\n- Typos"},)
    # The label with its own spoiler wins over a line that only mentions one.
    both = _page("Changelog: see below<br><b>Changelog:</b>" + _spoiler("<b>v1.0</b>"))
    parsed_both = parse_changelog(both)
    assert parsed_both is not None
    assert [e["version"] for e in parsed_both.entries] == ["v1.0"]
    for text in ("N/A", '<a href="https://example.invalid/">Here</a>'):
        assert parse_changelog(_page(f"<b>Changelog:</b> {text}<br>")) is None


def _parsed(*versions: str) -> ParsedChangelog:
    return ParsedChangelog(
        entries=tuple({"version": v, "text": f"Text {v}"} for v in versions),
        split=True,
        truncated=False,
    )


@pytest.mark.parametrize(
    ("latest", "heading"),
    [
        ("Chapter 1 - 1.0", "v1.0 - Chapter 1, initial release."),
        ("Season 2 - 0.40 + DLC", "v0.40"),
        ("v21.0.0 wip.8648", "Changelog (wip.8648)"),
        ("Chapter 3", "Ch.3 v0.3"),
        ("1.0", "v1.0.0"),
    ],
)
def test_latest_version_is_found_under_another_spelling(
    latest: str, heading: str
) -> None:
    assert select_changelog(_parsed(heading), "", latest)["notes"] == []


@pytest.mark.parametrize(
    ("latest", "heading"),
    [
        ("Ep.2 P3", "Episode 2"),
        ("Season 2 v0.4", "Season 1 v0.4"),
        ("0.32", "v.0.20"),
        ("0.1", "v0.10"),
    ],
)
def test_other_versions_are_not_taken_for_the_latest(latest: str, heading: str) -> None:
    assert select_changelog(_parsed(heading), "", latest)["notes"] == ["latest_missing"]


def test_exact_installed_version_wins_over_an_earlier_lower_entry() -> None:
    view = select_changelog(_parsed("v0.6", "v0.5", "v0.5.2"), "0.5.2", "0.6")
    assert [e["version"] for e in view["older"]] == ["v0.5.2"]


def test_text_above_the_first_heading_is_not_the_newest_entry() -> None:
    parsed = ParsedChangelog(
        entries=(
            {"version": "", "text": "Full notes on the site"},
            {"version": "v0.3", "text": "New"},
            {"version": "v0.2", "text": "Old"},
        ),
        split=True,
        truncated=False,
    )
    view = select_changelog(parsed, "Demo", "0.3")
    assert [e["version"] for e in view["shown"]] == ["", "v0.3"]
    assert view["notes"] == ["installed_missing"]
