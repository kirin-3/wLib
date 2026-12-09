# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for F95 rating and review count parsing."""

import pytest

from core.f95_rating import (
    extract_f95_rating,
    extract_f95_review_count,
    parse_f95_rating_text_count,
    parse_f95_review_count,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1,234 reviews", 1234),
        ("1,234,567 reviews", 1234567),
        ("1 review", 1),
        ("12 votes", 12),
        ("1 vote", 1),
        ("0 reviews", 0),
        ("No reviews yet", 0),
        ("No reviews", 0),
        ("No votes yet", 0),
        ("No votes", 0),
        ("  120   REVIEWS  ", 120),
        ("42", None),
        ("1,23 reviews", None),
        ("01 reviews", None),
        ("many reviews", None),
        ("12 ratings", 12),
        ("1 rating", 1),
        ("No ratings yet", 0),
        ("1 ratings \u00b7 a score shows from 5 ratings", 1),
        ("0 ratings \u00b7 a score shows from 5 ratings", 0),
        ("4 ratings \u00b7 any other note", 4),
        ("1,23 ratings", None),
        ("4.7 out of 5", None),
        ("1 ratings extra", None),
        ("1 ratings \u00b7", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_f95_review_count(text, expected):
    assert parse_f95_review_count(text) == expected


@pytest.mark.parametrize(
    ("rating_text", "expected"),
    [
        ("4.6/5 (1,234 reviews)", 1234),
        ("4.6/5 (1 review)", 1),
        ("4.2/5 (12 votes)", 12),
        ("4.3/5", None),
        ("4.5/5 (No reviews yet)", None),
        ("4.5/5 (0 reviews)", None),
        ("4.5/5 (few)", None),
        ("4.5", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_f95_rating_text_count(rating_text, expected):
    assert parse_f95_rating_text_count(rating_text) == expected


def test_extract_f95_review_count_uses_count_helper():
    banner = (
        '<div class="f95rv-banner-ring" aria-label="4.6 out of 5"></div>'
        '<div class="f95rv-banner-count">1,234 reviews</div>'
    )
    assert extract_f95_review_count(banner) == 1234

    no_reviews = '<div class="f95rv-banner-count">No reviews yet</div>'
    assert extract_f95_review_count(no_reviews) == 0

    legacy = (
        '<div class="br-widget bratr-rating">'
        '<a data-rating-value="4" class="br-selected"></a>'
        '<span class="bratr-vote-content">12 votes</span>'
        "</div>"
    )
    assert extract_f95_review_count(legacy) == 12

    unreadable = '<div class="f95rv-banner-count">not a count</div>'
    assert extract_f95_review_count(unreadable) is None


# Thread 6165 on F95 (December 2026): fewer than 5 ratings, so no ring, no stars and no score.
UNDER_FIVE_BANNER = (
    '<div class="f95rv-banner "> <div class="f95rv-banner-side">'
    ' <span class="f95rv-rateStars" role="group" aria-label="Rate this game">'
    ' <a href="/threads/x.6165/reviews/write?stars=1" class="f95rv-rateStar"'
    ' title="Rate it 1\u2605" aria-label="Rate it 1\u2605"></a> </span>'
    ' <a href="/threads/x.6165/reviews/" class="f95rv-banner-count">'
    "1 ratings &middot; a score shows from 5 ratings</a> </div> </div>"
)

# Thread 25332 on F95 (December 2026): 5 or more ratings, the banner is as before.
RING_BANNER = (
    '<div class="f95rv-banner f95rv-banner--ring"> <div class="f95rv-banner-side">'
    ' <a href="/threads/x.25332/reviews/" class="f95rv-banner-count">1,873 reviews</a> </div>'
    ' <a href="/threads/x.25332/reviews/" class="f95rv-banner-ring" aria-label="4.7 out of 5">'
    ' <span class="f95rv-banner-ringValue">4.7</span> </a> </div>'
)


def test_banner_with_fewer_than_five_ratings_gives_a_count_and_no_rating():
    assert extract_f95_rating(UNDER_FIVE_BANNER) == (0.0, "")
    assert extract_f95_review_count(UNDER_FIVE_BANNER) == 1


def test_banner_with_a_ring_still_gives_the_rating_and_count():
    assert extract_f95_rating(RING_BANNER) == (4.7, "1,873 reviews")
    assert extract_f95_review_count(RING_BANNER) == 1873
