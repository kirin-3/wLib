# SPDX-License-Identifier: GPL-3.0-or-later
"""What the page is told about the error of a download (core/downloads/failures.py)."""

import json
from pathlib import Path

import pytest

from core.downloads import failures
from core.downloads.transfer import file_type_problem

# The page's part, with the same cases, is in ui/src/utils/updateDownloads.test.ts
# and downloadQueue.test.ts.
CASES = json.loads(
    (Path(__file__).parent / "fixtures" / "download_errors.json").read_text("utf-8")
)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["error"][:40])
def test_the_error_of_a_download_has_a_code_and_a_hint(case):
    assert failures.classify(case["error"]) == case["code"]
    assert failures.hint(case["error"]) == case["hint"]
    assert failures.file_type_detail(case["error"]) == case["detail"]


def test_a_refusal_gets_the_hint_of_its_error():
    refused = failures.with_hint({"success": False, "error": "file quota"})
    assert refused == {"success": False, "error": "file quota", "error_hint": "quota"}
    done = {"success": True, "job_id": "1"}
    assert failures.with_hint(done) is done


@pytest.mark.parametrize(
    ("name", "alone"),
    [
        ("Game.7z.001", False),
        ("Game", True),
        ("Game.apk", False),
        ("Game.apk", True),
        ("Game.html", True),
        ("Game.AppImage", True),
    ],
)
def test_why_a_file_type_is_refused_is_a_sentence_in_the_language(
    name, alone, in_language, monkeypatch
):
    from core.downloads import transfer

    monkeypatch.setattr(transfer, "any_single_file_suffix", _suffix)
    monkeypatch.setattr(transfer, "single_file_suffix", lambda _name: "")
    problem = file_type_problem(name, allow_single_file=alone)
    detail = failures.file_type_detail(problem)
    # An older wLib saved the English text alone.
    assert failures.file_type_detail("".join([*problem])) == detail
    shown = in_language()
    assert shown(detail) == f"⟦{detail}⟧"


def _suffix(name: str) -> str:
    return Path(name).suffix.lower()
