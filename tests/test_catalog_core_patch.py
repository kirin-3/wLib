# SPDX-License-Identifier: GPL-3.0-or-later
"""Core patch format (core/catalog_format.py) and builder (catalog_server/core_patch.py)."""

import hashlib
import io
import lzma
import os
import random
import sqlite3

import pytest

from catalog_server import core_patch
from catalog_server.core_patch import (
    build_core_patch,
    keep_base,
    load_base,
    plan_ops,
    write_patch,
)
from core.catalog_format import (
    CORE_PATCH_MAX_OP,
    PATCH_OP_END,
    CorePatchError,
    apply_core_patch,
    core_patch_copy,
    core_patch_header,
    core_patch_literal,
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _encode(base: bytes, target: bytes, tmp_path) -> tuple[str, int]:
    path = str(tmp_path / "p.patch.xz")
    ops = plan_ops(base, target)
    _, _, decoded = write_patch(
        base, target, ops, path, base_sha256=_sha(base), target_sha256=_sha(target)
    )
    return path, decoded


def _apply(base: bytes, target: bytes, patch: bytes, decoded: int) -> bytes:
    out = io.BytesIO()
    _ = apply_core_patch(
        io.BytesIO(base),
        io.BytesIO(patch),
        out,
        base_size=len(base),
        base_sha256=_sha(base),
        target_size=len(target),
        target_sha256=_sha(target),
        decoded_size=decoded,
    )
    return out.getvalue()


def _roundtrip(base: bytes, target: bytes, tmp_path) -> bytes:
    path, decoded = _encode(base, target, tmp_path)
    with open(path, "rb") as handle:
        return _apply(base, target, handle.read(), decoded)


_WORDS_RNG = random.Random(1)
_WORDS = [
    bytes(
        _WORDS_RNG.choice(b"abcdefghijklmnopqrstuvwxyz")
        for _ in range(_WORDS_RNG.randint(2, 9))
    )
    for _ in range(400)
]


def _text(rng: random.Random, size: int) -> bytes:
    out = b" ".join(rng.choices(_WORDS, k=size // 3 + 1))
    return out[:size]


def test_roundtrip_with_deletions_insertions_and_truncation(tmp_path):
    rng = random.Random(4)
    base = _text(rng, 300_000)
    # Remove a run, insert new bytes, and cut the end off.
    target = (
        base[:50_000] + base[60_000:200_000] + b"NEW ROW " * 300 + base[210_000:250_000]
    )
    assert _roundtrip(base, target, tmp_path) == target


def test_roundtrip_to_an_empty_or_unrelated_target(tmp_path):
    rng = random.Random(5)
    base = _text(rng, 50_000)
    other = os.urandom(20_000)
    assert _roundtrip(base, other, tmp_path) == other
    assert _roundtrip(base, base, tmp_path) == base


def test_long_runs_are_split_into_bounded_instructions(tmp_path, monkeypatch):
    monkeypatch.setattr(core_patch, "CORE_PATCH_MAX_OP", 1000)
    import core.catalog_format as fmt

    monkeypatch.setattr(fmt, "CORE_PATCH_MAX_OP", 1000)
    base = bytes(range(256)) * 40
    target = base + os.urandom(5000)
    assert _roundtrip(base, target, tmp_path) == target


def _database(path, rows: int, *, skip: set[int] = frozenset(), extra: int = 0):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute("INSERT INTO meta VALUES ('schema_version', '1')")
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, title TEXT, body TEXT)")
    rng = random.Random(9)
    for index in range(rows + extra):
        body = _text(rng, 300).decode()
        if index not in skip:
            conn.execute(
                "INSERT INTO t VALUES (?, ?, ?)", (index, f"game {index}", body)
            )
    conn.commit()
    conn.close()


def _vacuumed(tmp_path, name, **kwargs) -> str:
    raw = str(tmp_path / f"{name}.raw.sqlite")
    _database(raw, 3000, **kwargs)
    out = str(tmp_path / f"{name}.sqlite")
    conn = sqlite3.connect(raw)
    conn.execute("VACUUM INTO ?", (out,))
    conn.close()
    return out


def test_roundtrip_of_a_compacted_database_with_removed_rows(tmp_path):
    base_path = _vacuumed(tmp_path, "base")
    target_path = _vacuumed(tmp_path, "target", skip=set(range(100, 400)), extra=50)
    base = open(base_path, "rb").read()
    target = open(target_path, "rb").read()
    assert len(target) < len(base)  # VACUUM dropped the freed pages
    assert _roundtrip(base, target, tmp_path) == target


def _hand_patch(base: bytes, target: bytes, body: bytes, *, end: bool = True) -> bytes:
    data = core_patch_header(len(base), len(target), _sha(base), _sha(target)) + body
    if end:
        data += PATCH_OP_END
    return lzma.compress(data, format=lzma.FORMAT_XZ)


def _decoded(patch: bytes) -> int:
    return len(lzma.decompress(patch))


def test_hand_written_patch_applies(tmp_path):
    base = b"0123456789" * 10
    target = base[10:30] + b"xyz"
    patch = _hand_patch(
        base, target, core_patch_copy(10, 20) + core_patch_literal(3) + b"xyz"
    )
    assert _apply(base, target, patch, _decoded(patch)) == target


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (core_patch_copy(95, 10), "outside"),  # past the base end
        (core_patch_copy(0, 0), "outside"),  # zero length
        (core_patch_copy(2**64 - 5, 10), "outside"),  # offset overflow
        (core_patch_copy(0, CORE_PATCH_MAX_OP + 1), "outside"),
        (core_patch_literal(50) + b"x" * 50, "outside"),  # past the target end
        (b"X", "unknown instruction"),
        (core_patch_literal(10) + b"short", "ends early"),
    ],
)
def test_bad_instructions_are_refused(body, message):
    base = b"0123456789" * 10
    target = base[:20]
    patch = _hand_patch(base, target, body, end=False)
    with pytest.raises(CorePatchError, match=message):
        _apply(base, target, patch, _decoded(patch))


def test_short_output_trailing_bytes_and_oversize_are_refused():
    base = b"0123456789" * 10
    target = base[:20]
    short = _hand_patch(base, target, core_patch_copy(0, 10))
    with pytest.raises(CorePatchError, match="wrong length"):
        _apply(base, target, short, _decoded(short))
    good = core_patch_header(len(base), 20, _sha(base), _sha(target))
    good += core_patch_copy(0, 20) + PATCH_OP_END
    trailing = lzma.compress(good + b"junk", format=lzma.FORMAT_XZ)
    with pytest.raises(CorePatchError, match="after its end"):
        _apply(base, target, trailing, _decoded(trailing))
    second_stream = lzma.compress(good, format=lzma.FORMAT_XZ) * 2
    with pytest.raises(CorePatchError, match="after its end"):
        _apply(base, target, second_stream, len(good))
    exact = lzma.compress(good, format=lzma.FORMAT_XZ)
    # The decoded stream may not exceed what the descriptor declares.
    with pytest.raises(CorePatchError, match="larger than declared"):
        _apply(base, target, exact, len(good) - 1)
    with pytest.raises(CorePatchError, match="wrong length"):
        _apply(base, target, exact, len(good) + 1)
    with pytest.raises(CorePatchError, match="decoded"):
        _apply(base, target, b"not xz at all" * 10, 100)


def test_patch_for_other_files_or_with_a_wrong_result_is_refused():
    base = b"0123456789" * 10
    target = base[:20]
    patch = _hand_patch(base, target, core_patch_copy(0, 20))
    with pytest.raises(CorePatchError, match="other catalog files"):
        _ = apply_core_patch(
            io.BytesIO(base),
            io.BytesIO(patch),
            io.BytesIO(),
            base_size=len(base),
            base_sha256="0" * 64,
            target_size=20,
            target_sha256=_sha(target),
            decoded_size=_decoded(patch),
        )
    # The header names the declared target, but the copies build other bytes.
    wrong = _hand_patch(base, target, core_patch_copy(1, 20))
    with pytest.raises(CorePatchError, match="checksum"):
        _apply(base, target, wrong, _decoded(wrong))


def test_unknown_format_is_refused():
    base = b"0123456789" * 10
    target = base[:20]
    data = bytearray(core_patch_header(len(base), 20, _sha(base), _sha(target)))
    data[7] = 2  # format 2
    patch = lzma.compress(bytes(data) + core_patch_copy(0, 20) + PATCH_OP_END)
    with pytest.raises(CorePatchError, match="not supported"):
        _apply(base, target, patch, _decoded(patch))


# Builder -----------------------------------------------------------------


def _kept_base(tmp_path, base_path: str, key="v1/snapshots/catalog-a.sqlite.xz"):
    work = str(tmp_path / "work")
    raw = str(tmp_path / "raw-copy.sqlite")
    with open(base_path, "rb") as source, open(raw, "wb") as copy:
        copy.write(source.read())
    keep_base(work, raw, key, "c" * 64, core_patch.file_sha256(base_path))
    return work, load_base(work)


def _build(tmp_path, base, live, target_path, full_size=10**9):
    return build_core_patch(
        base,
        live,
        target_path=target_path,
        target_core_sha256="d" * 64,
        target_sha256=core_patch.file_sha256(target_path),
        full_size=full_size,
        out_dir=str(tmp_path / "patches"),
    )


def test_builder_publishes_a_verified_patch(tmp_path):
    base_path = _vacuumed(tmp_path, "base")
    target_path = _vacuumed(tmp_path, "target", skip={5, 6, 7}, extra=20)
    _, base = _kept_base(tmp_path, base_path)
    patch = _build(
        tmp_path, base, ("v1/snapshots/catalog-a.sqlite.xz", "c" * 64), target_path
    )
    assert patch is not None
    assert patch.name == f"core-{patch.sha256}.patch.xz"
    assert patch.base_sha256 == core_patch.file_sha256(base_path)
    assert patch.target_size == os.path.getsize(target_path)
    with open(patch.path, "rb") as handle:
        data = handle.read()
    assert len(data) == patch.size and _sha(data) == patch.sha256
    rebuilt = _apply(
        open(base_path, "rb").read(),
        open(target_path, "rb").read(),
        data,
        patch.uncompressed_size,
    )
    assert rebuilt == open(target_path, "rb").read()


def test_builder_omits_a_patch_without_a_live_base(tmp_path, caplog):
    base_path = _vacuumed(tmp_path, "base")
    target_path = _vacuumed(tmp_path, "target", extra=5)
    _, base = _kept_base(tmp_path, base_path)
    caplog.set_level("INFO")
    assert _build(tmp_path, None, ("k", "c" * 64), target_path) is None
    # The kept base is not the snapshot the live manifest names.
    assert (
        _build(tmp_path, base, ("v1/snapshots/other.sqlite.xz", "c" * 64), target_path)
        is None
    )
    assert _build(tmp_path, base, None, target_path) is None
    assert "not the live core" in caplog.text
    assert (
        os.listdir(tmp_path / "patches") == []
        if (tmp_path / "patches").exists()
        else True
    )


def test_builder_omits_a_patch_for_a_changed_base_file(tmp_path):
    base_path = _vacuumed(tmp_path, "base")
    target_path = _vacuumed(tmp_path, "target", extra=5)
    work, base = _kept_base(tmp_path, base_path)
    with open(base.path, "r+b") as handle:
        handle.seek(5000)
        handle.write(b"\xff")
    assert (
        _build(tmp_path, base, (base.snapshot_key, base.core_sha256), target_path)
        is None
    )


def test_builder_omits_a_patch_that_saves_too_little(tmp_path):
    base_path = _vacuumed(tmp_path, "base")
    target_path = _vacuumed(tmp_path, "target", extra=5)
    _, base = _kept_base(tmp_path, base_path)
    live = (base.snapshot_key, base.core_sha256)
    assert _build(tmp_path, base, live, target_path, full_size=100) is None
    assert os.listdir(tmp_path / "patches") == []


def test_builder_omits_a_patch_across_unsupported_schemas(tmp_path):
    base_path = _vacuumed(tmp_path, "base")
    target_path = _vacuumed(tmp_path, "target", extra=5)
    conn = sqlite3.connect(target_path)
    conn.execute("UPDATE meta SET value = '2' WHERE key = 'schema_version'")
    conn.commit()
    conn.close()
    _, base = _kept_base(tmp_path, base_path)
    assert (
        _build(tmp_path, base, (base.snapshot_key, base.core_sha256), target_path)
        is None
    )


def test_builder_omits_a_patch_whose_replay_differs(tmp_path, monkeypatch):
    base_path = _vacuumed(tmp_path, "base")
    target_path = _vacuumed(tmp_path, "target", extra=5)
    _, base = _kept_base(tmp_path, base_path)
    real = core_patch.plan_ops

    def off_by_one(base_map, target_map, **kwargs):
        ops = real(base_map, target_map, **kwargs)
        start, end, at = next(op for op in ops if op[2] > 0)
        index = ops.index((start, end, at))
        ops[index] = (start, end, at - 1)
        return ops

    monkeypatch.setattr(core_patch, "plan_ops", off_by_one)
    assert (
        _build(tmp_path, base, (base.snapshot_key, base.core_sha256), target_path)
        is None
    )
    assert os.listdir(tmp_path / "patches") == []


def test_builder_gives_up_after_its_time_budget(tmp_path):
    base_path = _vacuumed(tmp_path, "base")
    target_path = _vacuumed(tmp_path, "target", extra=5)
    _, base = _kept_base(tmp_path, base_path)
    ticks = iter(range(0, 10**6, 1000))
    patch = build_core_patch(
        base,
        (base.snapshot_key, base.core_sha256),
        target_path=target_path,
        target_core_sha256="d" * 64,
        target_sha256=core_patch.file_sha256(target_path),
        full_size=10**9,
        out_dir=str(tmp_path / "patches"),
        budget=1.0,
        clock=lambda: float(next(ticks)),
    )
    assert patch is None


def test_kept_base_needs_its_record(tmp_path):
    base_path = _vacuumed(tmp_path, "base")
    work, base = _kept_base(tmp_path, base_path)
    assert base is not None and base.size == os.path.getsize(base_path)
    os.remove(os.path.join(work, "core-base", "core.json"))
    assert load_base(work) is None


def test_build_budget_includes_compression(tmp_path, monkeypatch):
    base_path = _vacuumed(tmp_path, "base")
    target_path = _vacuumed(tmp_path, "target", extra=5)
    _, base = _kept_base(tmp_path, base_path)
    now = 0
    real = core_patch.write_patch

    def slow_compression(*args, **kwargs):
        nonlocal now
        now = 2
        return real(*args, **kwargs)

    monkeypatch.setattr(core_patch, "write_patch", slow_compression)
    out = tmp_path / "patches"
    patch = build_core_patch(
        base,
        (base.snapshot_key, base.core_sha256),
        target_path=target_path,
        target_core_sha256="d" * 64,
        target_sha256=core_patch.file_sha256(target_path),
        full_size=10**9,
        out_dir=str(out),
        budget=1.0,
        clock=lambda: now,
    )
    assert patch is None
    assert not list(out.iterdir())
