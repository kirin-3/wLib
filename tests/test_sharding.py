# SPDX-License-Identifier: GPL-3.0-or-later
import pytest

from sharding import parse_shard, shard_numbers


def test_every_test_is_in_exactly_one_part():
    files = [f"test_{i:02}.py" for i in range(40) for _ in range(i % 7 + 1)]
    for parts in range(1, 9):
        numbers = shard_numbers(files, parts)
        assert len(numbers) == len(files)
        assert set(numbers) == set(range(1, parts + 1))
        assert numbers == sorted(numbers)


def test_a_file_is_never_split():
    files = ["a.py"] * 3 + ["b.py"] * 50 + ["c.py"] * 3
    numbers = shard_numbers(files, 4)
    for name in ("a.py", "b.py", "c.py"):
        assert len({n for f, n in zip(files, numbers, strict=True) if f == name}) == 1


def test_parts_hold_about_the_same_number_of_tests():
    files = [f"test_{i:03}.py" for i in range(100) for _ in range(10)]
    numbers = shard_numbers(files, 4)
    assert [numbers.count(part) for part in (1, 2, 3, 4)] == [250] * 4


def test_no_tests():
    assert shard_numbers([], 4) == []


def test_parse_shard():
    assert parse_shard("1/1") == (1, 1)
    assert parse_shard("4/4") == (4, 4)


@pytest.mark.parametrize("value", ["", "2", "0/4", "5/4", "1/0", "-1/4", "a/b", "1/4 "])
def test_parse_shard_refuses_other_values(value: str):
    with pytest.raises(ValueError):
        _ = parse_shard(value)
