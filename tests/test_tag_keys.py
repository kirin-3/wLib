# SPDX-License-Identifier: GPL-3.0-or-later
import json
from pathlib import Path
from typing import cast

import pytest

from core.tag_keys import color_key, tag_key

CASES = cast(
    list[tuple[str, str]],
    json.loads((Path(__file__).parent / "tag_color_key_cases.json").read_text("utf-8"))[
        "keys"
    ],
)


@pytest.mark.parametrize(("name", "key"), CASES)
def test_color_key(name: str, key: str):
    assert color_key(name) == key


def test_color_key_of_a_non_string():
    assert color_key(None) == ""


def test_color_key_equals_tag_key_for_site_tags():
    for name in ("big tits", "big-tits", "2D game", "ai cg", "male protagonist"):
        assert color_key(name) == tag_key(name)
