# SPDX-License-Identifier: GPL-3.0-or-later
import os

import pytest

from core import database
from core.game_attachments import (
    AttachmentMissingError,
    UnsupportedAttachmentError,
    add_attachment,
    attachments_dir,
    list_attachments,
    prune_orphan_attachments,
    remove_attachment,
    remove_game_attachments,
    resolve_attachment,
)


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    target = tmp_path / "data"
    target.mkdir()
    monkeypatch.setenv("WLIB_DATA_DIR", str(target))
    monkeypatch.setattr(database, "DATA_DIR", str(target))
    return target


def _write_pdf(path, body=b"hello"):
    from pathlib import Path

    Path(path).write_bytes(b"%PDF-1.4\n" + body)


def test_attachments_dir_uses_data_dir(data_dir):
    folder = attachments_dir(42)
    assert folder == os.path.join(str(data_dir), "attachments", "42")
    assert folder.startswith(database.DATA_DIR)


def test_list_attachments_filters_and_sorts(data_dir):
    folder = attachments_dir(7)
    os.makedirs(folder, exist_ok=True)
    _write_pdf(os.path.join(folder, "b.pdf"), b"b" * 10)
    _write_pdf(os.path.join(folder, "A.pdf"), b"a" * 5)
    with open(os.path.join(folder, "notes.txt"), "w", encoding="utf-8") as handle:
        handle.write("not a pdf")
    with open(os.path.join(folder, ".hidden.pdf"), "wb") as handle:
        handle.write(b"%PDF-1.4 hidden")
    os.makedirs(os.path.join(folder, "folder.pdf"), exist_ok=True)

    listed = list_attachments(7)
    with open(os.path.join(folder, "guide.md"), "w") as handle:
        handle.write("guide")
    with open(os.path.join(folder, "other.exe"), "w") as handle:
        handle.write("ignored")
    listed = list_attachments(7)
    assert [item["name"] for item in listed] == [
        "A.pdf",
        "b.pdf",
        "guide.md",
        "notes.txt",
    ]
    assert all(set(item.keys()) == {"name", "size"} for item in listed)
    assert listed[0]["size"] == 5 + len(b"%PDF-1.4\n")

    assert list_attachments(9999) == []


def test_remove_game_attachments(data_dir):
    folder = attachments_dir(11)
    os.makedirs(folder, exist_ok=True)
    _write_pdf(os.path.join(folder, "guide.pdf"))
    remove_game_attachments(11)
    assert not os.path.exists(folder)
    # Missing folder is a no-op.
    remove_game_attachments(11)


def test_add_attachment_happy_path_and_original_untouched(tmp_path, data_dir):
    source = tmp_path / "guide.pdf"
    _write_pdf(source)
    result = add_attachment(3, str(source))
    assert result["name"] == "guide.pdf"
    stored = os.path.join(attachments_dir(3), "guide.pdf")
    assert os.path.isfile(stored)
    assert source.read_bytes().startswith(b"%PDF-")
    assert [item["name"] for item in list_attachments(3)] == ["guide.pdf"]
    assert not os.path.exists(os.path.join(attachments_dir(3), ".guide.pdf.part"))


@pytest.mark.skipif(os.name == "nt", reason="POSIX FIFOs need Linux")
def test_fifo_source_is_rejected_without_blocking(tmp_path, data_dir):
    import threading

    fifo = tmp_path / "guide.pdf"
    os.mkfifo(str(fifo))
    errors: list[str] = []

    def run() -> None:
        try:
            add_attachment(3, str(fifo))
        except UnsupportedAttachmentError as exc:
            errors.append(str(exc))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(2)
    assert not thread.is_alive()
    assert errors
    assert list_attachments(3) == []


def test_add_attachment_rejects_extension_and_signature(tmp_path, data_dir):
    for name in ("bad.exe", "bad.desktop", "bad.md"):
        source = tmp_path / name
        source.write_bytes(b"binary\x00data")
        with pytest.raises(UnsupportedAttachmentError):
            add_attachment(4, str(source))
    fake = tmp_path / "fake.pdf"
    fake.write_bytes(b"not a pdf")
    with pytest.raises(UnsupportedAttachmentError):
        add_attachment(4, str(fake))
    assert list_attachments(4) == []


def test_add_attachment_collision_picks_free_name(tmp_path, data_dir):
    first = tmp_path / "guide.pdf"
    _write_pdf(first, b"first")
    assert add_attachment(5, str(first))["name"] == "guide.pdf"
    second_dir = tmp_path / "other"
    second_dir.mkdir()
    second = second_dir / "guide.pdf"
    _write_pdf(second, b"second")
    result = add_attachment(5, str(second))
    assert result["name"] == "guide (2).pdf"
    assert sorted(item["name"] for item in list_attachments(5)) == [
        "guide (2).pdf",
        "guide.pdf",
    ]


def test_add_attachment_unreadable_source_leaves_nothing(tmp_path, data_dir):
    missing = tmp_path / "missing.pdf"
    with pytest.raises(OSError):
        add_attachment(6, str(missing))
    assert list_attachments(6) == []
    assert not os.path.exists(os.path.join(attachments_dir(6), ".missing.pdf.part"))


def test_resolve_and_remove_guards(data_dir):
    folder = attachments_dir(8)
    os.makedirs(folder, exist_ok=True)
    _write_pdf(os.path.join(folder, "ok.pdf"))
    assert resolve_attachment(8, "ok.pdf").endswith(os.path.join("8", "ok.pdf"))
    with pytest.raises(ValueError):
        resolve_attachment(8, "../wlib.db")
    with pytest.raises(ValueError):
        resolve_attachment(8, "a/b.pdf")
    with pytest.raises(ValueError):
        resolve_attachment(8, ".hidden.pdf")
    with pytest.raises(ValueError):
        resolve_attachment(8, "..")
    with pytest.raises(ValueError):
        resolve_attachment(8, "bad\x00.pdf")
    with pytest.raises(UnsupportedAttachmentError):
        resolve_attachment(8, "unsafe.desktop")
    with pytest.raises(AttachmentMissingError):
        resolve_attachment(8, "missing.pdf")
    # Successful remove deletes the file.
    remove_attachment(8, "ok.pdf")
    assert list_attachments(8) == []
    with pytest.raises(AttachmentMissingError):
        remove_attachment(8, "ok.pdf")


def test_prune_orphan_attachments(data_dir):
    base = os.path.join(str(data_dir), "attachments")
    os.makedirs(os.path.join(base, "1"), exist_ok=True)
    os.makedirs(os.path.join(base, "2"), exist_ok=True)
    os.makedirs(os.path.join(base, "notes"), exist_ok=True)
    with open(os.path.join(base, "loose.txt"), "w", encoding="utf-8") as handle:
        handle.write("keep")
    prune_orphan_attachments({1})
    assert os.path.isdir(os.path.join(base, "1"))
    assert not os.path.exists(os.path.join(base, "2"))
    assert os.path.isdir(os.path.join(base, "notes"))
    assert os.path.isfile(os.path.join(base, "loose.txt"))


def test_text_attachments_and_collision(tmp_path, data_dir):
    for name, content in (
        ("routes.txt", "日本語".encode("shift_jis")),
        ("empty.txt", b""),
        ("guide.md", b"# Guide"),
    ):
        source = tmp_path / name
        source.write_bytes(content)
        assert add_attachment(9, source)["name"] == name
    assert add_attachment(9, tmp_path / "guide.md")["name"] == "guide (2).md"


def _own_shot(game_id, number=1):
    from core.user_screenshots import add_images, list_files

    png = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + bytes([number]) * 64
    before = set(list_files(game_id))
    assert add_images(game_id, [("shot.png", png)]).refused == []
    [name] = set(list_files(game_id)) - before
    return name


def test_added_screenshots_go_with_the_attachments_of_a_removed_game(data_dir):
    from core.database import add_game, init_db
    from core.game_attachments import prune_orphan_attachments
    from core.user_screenshots import list_files

    init_db()
    gone, orphan, kept = (add_game(title, "") for title in ("A", "B", "C"))
    for game_id in (gone, orphan, kept):
        _own_shot(game_id)
    remove_game_attachments(gone)
    prune_orphan_attachments([kept])
    assert (list_files(gone), list_files(orphan)) == ([], [])
    assert len(list_files(kept)) == 1


def test_held_screenshots_come_back_into_a_game_that_has_some(data_dir):
    from core.database import add_game, init_db
    from core.game_attachments import (
        held_attachments_dir,
        hold_game_attachments,
        reclaim_held_attachments,
    )
    from core.user_screenshots import list_files

    init_db()
    uid = "ab" * 16
    old, new = add_game("Old", ""), add_game("New", "")
    first, second = _own_shot(old, 1), _own_shot(old, 2)
    assert hold_game_attachments(old, uid) is True
    assert list_files(old) == []
    third = _own_shot(new, 3)
    reclaim_held_attachments(new, uid)
    assert set(list_files(new)) == {first, second, third}
    assert os.listdir(attachments_dir(new)) == ["screenshots"]
    assert not os.path.exists(os.path.join(held_attachments_dir(), uid))
    # The same when a hold finds files that were held before.
    assert hold_game_attachments(new, uid) is True
    fourth = _own_shot(old, 4)
    assert hold_game_attachments(old, uid) is True
    reclaim_held_attachments(new, uid)
    assert set(list_files(new)) == {first, second, third, fourth}
