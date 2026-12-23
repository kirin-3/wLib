# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path

import pytest

from core import database as db
from core import diagnostics, host_platform, library_backup
from core import rpgm_plugin_shelf as shelf
from core.rpgm_plugin_shelf import (
    GamePluginRecord,
    ShelfConflictError,
    ShelfUnavailableError,
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _entry(name: str, status: bool = True, **params: str) -> dict[str, object]:
    return {
        "name": name,
        "status": status,
        "description": "Test",
        "parameters": dict(params),
    }


# ── 2.1 Shelf store ──


def test_get_rpgm_plugins_dir_uses_data_dir(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    assert host_platform.get_rpgm_plugins_dir() == str(tmp_path / "rpgm-plugins")


def test_put_read_replace_and_delete_with_unused_file_cleanup(tmp_path: Path):
    sdir = str(tmp_path / "rpgm-plugins")
    assert shelf.load_shelf(sdir).plugins == []
    assert shelf.shelf_status(sdir) == {"available": True, "reason": "", "plugins": []}

    v1 = b"// FpsLimit v1\n"
    p1 = shelf.put_shelf_plugin(
        "FpsLimit", v1, description="Limit FPS", targets=("MZ",), shelf_dir=sdir
    )
    assert p1.sha256 == _sha(v1)
    assert p1.size == len(v1)
    assert p1.targets == ("MZ",)
    file_v1 = tmp_path / "rpgm-plugins" / "files" / f"{p1.sha256}.js"
    assert file_v1.read_bytes() == v1
    # Plugin name never becomes a path in files/
    assert not (tmp_path / "rpgm-plugins" / "files" / "FpsLimit.js").exists()

    # Same content under different case is idempotent (no conflict)
    same = shelf.put_shelf_plugin(
        "fpslimit", v1, description="Limit FPS", shelf_dir=sdir
    )
    assert same.sha256 == p1.sha256
    assert len(shelf.load_shelf(sdir).plugins) == 1

    # Different content with same name (case-insensitive) requires replace=True
    v2 = b"// FpsLimit v2\n"
    with pytest.raises(ShelfConflictError) as exc_info:
        _ = shelf.put_shelf_plugin("FPSLIMIT", v2, shelf_dir=sdir)
    assert exc_info.value.existing.sha256 == p1.sha256
    assert file_v1.exists()

    # Replace updates shelf copy and cleans up unused v1 hash file
    p2 = shelf.put_shelf_plugin(
        "FpsLimit",
        v2,
        description="Limit FPS v2",
        targets=("MV", "MZ"),
        replace=True,
        shelf_dir=sdir,
    )
    assert p2.sha256 == _sha(v2)
    file_v2 = tmp_path / "rpgm-plugins" / "files" / f"{p2.sha256}.js"
    assert file_v2.read_bytes() == v2
    assert not file_v1.exists()

    loaded_plugin, loaded_bytes = shelf.read_shelf_file("fpslimit", shelf_dir=sdir)
    assert loaded_plugin.name == "FpsLimit"
    assert loaded_bytes == v2

    # Another plugin sharing exact bytes keeps the file alive until both are deleted
    _ = shelf.put_shelf_plugin("AliasCopy", v2, shelf_dir=sdir)
    assert shelf.delete_shelf_plugin("FpsLimit", shelf_dir=sdir) is True
    assert file_v2.exists()
    assert shelf.delete_shelf_plugin("AliasCopy", shelf_dir=sdir) is True
    assert not file_v2.exists()
    assert shelf.delete_shelf_plugin("Missing", shelf_dir=sdir) is False


def test_atomic_write_leaves_shelf_intact_on_failure(tmp_path: Path, monkeypatch):
    sdir = str(tmp_path / "rpgm-plugins")
    v1 = b"// v1\n"
    _ = shelf.put_shelf_plugin("One", v1, shelf_dir=sdir)
    shelf_file = tmp_path / "rpgm-plugins" / "shelf.json"
    before = shelf_file.read_bytes()

    def fail_replace(_src: str, _dst: str) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", fail_replace)
    v2 = b"// v2\n"
    with pytest.raises(OSError, match="No space"):
        _ = shelf.put_shelf_plugin("Two", v2, shelf_dir=sdir)
    monkeypatch.undo()

    assert shelf_file.read_bytes() == before
    assert not (tmp_path / "rpgm-plugins" / "files" / f"{_sha(v2)}.js").exists()
    assert [
        p.name
        for p in (tmp_path / "rpgm-plugins").iterdir()
        if p.name.startswith(".wlib-")
    ] == []


def test_damaged_and_newer_format_refused_without_overwriting(tmp_path: Path):
    sdir = tmp_path / "rpgm-plugins"
    sdir.mkdir(parents=True)
    shelf_file = sdir / "shelf.json"

    for payload, match in (
        ("{not json", "damaged"),
        (json.dumps({"format": 99, "plugins": [], "games": {}}), "newer format"),
        (json.dumps({"format": 0, "plugins": [], "games": {}}), "unsupported format"),
        (json.dumps({"format": 1, "plugins": "bad", "games": {}}), "damaged"),
    ):
        shelf_file.write_text(payload, encoding="utf-8")
        before = shelf_file.read_bytes()
        with pytest.raises(ShelfUnavailableError, match=match):
            _ = shelf.load_shelf(str(sdir))
        status = shelf.shelf_status(str(sdir))
        assert status["available"] is False
        assert match in str(status["reason"])
        with pytest.raises(ShelfUnavailableError):
            _ = shelf.put_shelf_plugin("FpsLimit", b"// x", shelf_dir=str(sdir))
        with pytest.raises(ShelfUnavailableError):
            _ = shelf.delete_shelf_plugin("FpsLimit", shelf_dir=str(sdir))
        # Must not overwrite the damaged or newer file
        assert shelf_file.read_bytes() == before


def test_concurrent_shelf_writes_are_serialized(tmp_path: Path):
    sdir = str(tmp_path / "rpgm-plugins")
    errors: list[Exception] = []

    def worker(idx: int) -> None:
        try:
            _ = shelf.put_shelf_plugin(
                f"Plugin{idx}", f"// plugin {idx}\n".encode(), shelf_dir=sdir
            )
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(shelf.load_shelf(sdir).plugins) == 8


# ── 2.2 Per-game records by sync_uid ──


def test_game_records_save_dismiss_prune_and_sync_uid_identity(tmp_path: Path):
    sdir = str(tmp_path / "rpgm-plugins")
    data_a = b"// PluginA\n"
    data_b = b"// PluginB\n"
    _ = shelf.put_shelf_plugin("PluginA", data_a, shelf_dir=sdir)
    _ = shelf.put_shelf_plugin("PluginB", data_b, shelf_dir=sdir)

    rec_a = GamePluginRecord(
        "PluginA", _sha(data_a), True, _entry("PluginA", Limit="60")
    )
    rec_b = GamePluginRecord("PluginB", _sha(data_b), False, _entry("PluginB"))

    shelf.save_game_record("uid-game-1", rec_a, shelf_dir=sdir)
    shelf.save_game_record("uid-game-1", rec_b, shelf_dir=sdir)
    shelf.save_game_record("uid-gone-game", rec_a, shelf_dir=sdir)

    assert [r.name for r in shelf.get_game_records("uid-game-1", sdir)] == [
        "PluginA",
        "PluginB",
    ]

    # Updating saved entries preserves wrote_file and sha256
    updated = shelf.update_game_entries(
        "uid-game-1",
        {"plugina": _entry("PluginA", False, Limit="30")},
        shelf_dir=sdir,
        live_sync_uids={"uid-game-1"},
    )
    assert updated == 1
    # Gone game was pruned on that write
    assert shelf.get_game_records("uid-gone-game", sdir) == []
    recs = shelf.get_game_records("uid-game-1", sdir)
    assert recs[0].entry["status"] is False
    assert recs[0].entry["parameters"] == {"Limit": "30"}

    # Dismissing one name keeps the other record and keeps the shelf
    dropped = shelf.dismiss_game_records(
        "uid-game-1", names=["PluginB"], shelf_dir=sdir
    )
    assert dropped == 1
    assert [r.name for r in shelf.get_game_records("uid-game-1", sdir)] == ["PluginA"]
    assert shelf.get_shelf_plugin("PluginB", sdir) is not None

    # A reused DB row id that now belongs to another game has a different sync_uid
    db.init_db()
    gid1 = db.add_game("Original Game", exe_path=str(tmp_path / "g1" / "Game.exe"))
    g1 = db.get_game(gid1)
    assert g1 is not None
    uid1 = str(g1["sync_uid"])
    shelf.save_game_record(uid1, rec_a, shelf_dir=sdir)
    assert len(shelf.get_game_records(uid1, sdir)) == 1

    # Replace DB with a brand-new game that gets the same integer row id
    os.remove(db.DB_PATH)
    db.init_db()
    gid2 = db.add_game("Different Game", exe_path=str(tmp_path / "g2" / "Game.exe"))
    assert gid2 == gid1
    g2 = db.get_game(gid2)
    assert g2 is not None
    uid2 = str(g2["sync_uid"])
    assert uid2 != uid1
    assert shelf.get_game_records(uid2, sdir) == []
    assert uid2 in db.get_all_game_sync_uids()


# ── 2.3 Privacy: excluded from backup and diagnostics ──


def test_shelf_excluded_from_library_backup_and_diagnostics(tmp_path: Path):
    db.init_db()
    gid = db.add_game("Sample Game", exe_path=str(tmp_path / "game" / "Game.exe"))
    game = db.get_game(gid)
    assert game is not None
    uid = str(game["sync_uid"])

    secret_token = "UNIQUE_SHELF_SECRET_MARKER_98765"
    plugin_bytes = f"// {secret_token}\n".encode()
    plugin = shelf.put_shelf_plugin(
        "SecretShelfPlugin",
        plugin_bytes,
        description=f"Desc {secret_token}",
        targets=("MZ",),
    )
    shelf.save_game_record(
        uid,
        GamePluginRecord(
            "SecretShelfPlugin",
            plugin.sha256,
            True,
            _entry("SecretShelfPlugin", Token=secret_token),
        ),
    )

    backup_json = json.dumps(library_backup.build_library_backup())
    assert "SecretShelfPlugin" not in backup_json
    assert secret_token not in backup_json
    assert plugin.sha256 not in backup_json
    assert "rpgm-plugins" not in backup_json

    report_text = diagnostics.build_report(diagnostics.collect_basic("1.0.0", "1.0.0"))
    assert "SecretShelfPlugin" not in report_text
    assert secret_token not in report_text
    assert plugin.sha256 not in report_text
    assert "rpgm-plugins" not in report_text
