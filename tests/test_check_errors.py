# SPDX-License-Identifier: GPL-3.0-or-later
"""What the page is told about a failed update check (core/check_errors.py)."""

import json
from pathlib import Path

import pytest

from core.check_errors import error_fields, explained
from core.messages import msg

# The page's part, with the same cases, is in ui/src/utils/updateCheck.test.ts.
CASES = json.loads(
    (Path(__file__).parent / "fixtures" / "update_check_errors.json").read_text("utf-8")
)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["result"]["error"][:40])
def test_the_error_of_a_check_is_named(case):
    result = case["result"]
    fields = error_fields(result["error"], result["error_code"], result.get("site", ""))
    assert fields == case["fields"]
    # Results pass through more than one hand.
    if result["error"]:
        assert explained(explained(dict(result))) == {**result, **fields}


def test_a_result_without_an_error_stays_as_it_is():
    result = {"id": 1, "error": "", "error_code": ""}
    assert explained(result) is result


def test_the_reason_of_a_failed_run_stays_a_message():
    reason = msg("common.message.no_such_game")
    failed = msg("updates.message.update_check_failed", reason=reason)
    assert error_fields(failed)["error_reason"] is reason
    # Without a reason, the message is all there is to show.
    plain = msg("library.update_check.update_check_failed")
    assert error_fields(plain)["error_reason"] is plain
