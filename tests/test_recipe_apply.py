# SPDX-License-Identifier: GPL-3.0-or-later
"""Applying, making and exporting install recipes (library-features 6.3 to 6.6)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
import zipfile
from pathlib import Path

import pytest

import core.game_mods as gm
from core import recipe_apply, recipes
from core.api import Api
from core.database import (
    add_game,
    add_game_launch_target,
    get_game,
    init_db,
    list_game_launch_targets,
    update_game,
    update_setting,
)
from core.host_platform import get_recipes_dir

RECIPE_ID = "0b6a9f4e-3c1d-4b8a-9e2f-6d5c4b3a2190"


def _write(root: Path, rel: str, text: str) -> Path:
    path = root.joinpath(*rel.split("/"))
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(text, encoding="utf-8")
    return path


def _zip(path: Path, files: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as bundle:
        for name, text in files.items():
            bundle.writestr(name, text)
    return path


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def env(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    init_db()
    library = tmp_path / "Library"
    root = library / "Game"
    _write(root, "Game.exe", "exe")
    _write(root, "www/data/System.json", "system")
    _write(root, "www/js/plugins.js", "game plugins")
    _write(root, "nw/Other.exe", "other exe")
    update_setting("library_folders", json.dumps([str(library)]))
    update_setting("library_folder", str(library))
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    update_setting("downloads_folder", str(downloads))
    game_id = add_game(
        title="Game",
        exe_path=str(root / "Game.exe"),
        f95_url="https://f95zone.to/threads/12345/",
    )
    _ = update_game(game_id, {"version": "1.0"})
    api = Api()
    running: list[int] = []
    monkeypatch.setattr(api, "get_running_games", lambda: list(running))
    return api, game_id, root, downloads, running


def _wait(api: Api, game_id: int, timeout: float = 10.0) -> dict[str, object]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = api.get_recipe_apply_status(game_id)
        if status["finished"] and not status["running"]:
            return status["result"]  # type: ignore[return-value]
        time.sleep(0.01)
    raise AssertionError("recipe job did not finish")


def _two_piece_recipe(downloads: Path, **changes: object) -> dict[str, object]:
    first = _zip(
        downloads / "Example_EN.zip",
        {"EN/www/js/plugins.js": "english plugins", "EN/readme.txt": "x"},
    )
    second = _zip(downloads / "Uncensor.zip", {"Wrapper/www/img/a.png": "uncensored"})
    data: dict[str, object] = {
        "kind": "wlib-recipe",
        "format": 1,
        "id": RECIPE_ID,
        "name": "English + uncensor",
        "game": {"title": "Game", "sources": ["f95:12345"], "versions": ["1.0"]},
        "requires": [
            {
                "path": "www/data/system.json",
                "sha256": hashlib.sha256(b"system").hexdigest(),
            }
        ],
        "pieces": [
            {
                "name": "Translation",
                "file": {
                    "name": first.name,
                    "size": first.stat().st_size,
                    "sha256": _sha(first),
                },
                "root": "EN/www",
                "target": "www",
            },
            {
                "name": "Uncensor",
                "file": {
                    "name": second.name,
                    "size": second.stat().st_size,
                    "sha256": _sha(second),
                },
                "root": "",
                "target": "",
            },
        ],
        "launch": {"run_japanese_locale": True, "launch_target": "nw/Other.exe"},
    }
    data.update(changes)
    return data


def _store(data: dict[str, object]) -> recipes.Recipe:
    return recipes.save_recipe(recipes.parse_recipe(data), replace=True)


def _game_snapshot(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for path in root.rglob("*"):
        rel = path.relative_to(root).as_posix()
        if path.is_file() and not rel.startswith(gm.MODS_DIR):
            result[rel] = path.read_text(encoding="utf-8")
    return result


def _staging_left(root: Path) -> list[str]:
    folder = root / gm.MODS_DIR / "staging"
    return sorted(os.listdir(folder)) if folder.is_dir() else []


def test_check_preview_and_apply_two_pieces(env):
    api, game_id, root, downloads, _running = env
    _store(_two_piece_recipe(downloads))

    assert api.check_recipe(game_id, RECIPE_ID)["success"]
    checked = _wait(api, game_id)
    assert (
        checked["success"] and checked["warnings"] == [] and checked["blocked"] is False
    )
    pieces = checked["pieces"]
    assert [p["status"] for p in pieces] == ["found", "found"]  # type: ignore[index]

    files = [p["path"] for p in pieces]  # type: ignore[index]
    assert api.apply_recipe(game_id, RECIPE_ID, {"step": "preview", "files": files})[
        "success"
    ]
    preview = _wait(api, game_id)
    assert preview["success"], preview
    rows = preview["pieces"]
    assert [row["name"] for row in rows] == ["Translation", "Uncensor"]  # type: ignore[index]
    assert rows[0]["replaced"] == 1 and rows[0]["target"] == "www"  # type: ignore[index]
    assert rows[1]["root"] == "Wrapper"  # type: ignore[index]
    assert [item["key"] for item in preview["launch"]] == [
        "run_japanese_locale",
        "launch_target",
    ]  # type: ignore[index]

    assert api.apply_recipe(
        game_id,
        RECIPE_ID,
        {
            "step": "apply",
            "launch": {"run_japanese_locale": True, "launch_target": False},
        },
    )["success"]
    applied = _wait(api, game_id)
    assert applied["success"], applied
    assert applied["launch_saved"] == ["run_japanese_locale"]
    assert (root / "www/js/plugins.js").read_text() == "english plugins"
    assert (root / "www/img/a.png").read_text() == "uncensored"
    mods = api.get_game_mods(game_id)["mods"]
    assert [(m["name"], m["enabled"]) for m in mods] == [
        ("Translation", True),
        ("Uncensor", True),
    ]  # type: ignore[index]
    assert mods[0]["recipe"] == {"id": RECIPE_ID, "name": "English + uncensor"}  # type: ignore[index]
    assert mods[0]["made_for"] == "1.0"  # type: ignore[index]
    game = get_game(game_id) or {}
    assert game["run_japanese_locale"] == 1
    assert game["exe_path"] == str(root / "Game.exe")
    assert _staging_left(root) == []


def test_launch_file_goes_to_the_version_that_the_recipe_is_for(env):
    api, game_id, root, downloads, _running = env
    old = root.parent / "0.9"
    _ = shutil.copytree(root, old, ignore=shutil.ignore_patterns(gm.MODS_DIR))
    for folder in (root, old):
        _ = (folder / "Loader.exe").write_text("loader")
    target = add_game_launch_target(
        game_id, "0.9", str(old / "Game.exe"), version="0.9", version_kind="installed"
    )
    assert target is not None
    data = _two_piece_recipe(downloads, launch={"launch_target": "Loader.exe"})
    _ = _store(data)
    names = [piece["file"]["name"] for piece in data["pieces"]]  # type: ignore[index,union-attr]
    files = [str(downloads / name) for name in names]

    def apply(target_id: int | None) -> None:
        kwargs = {} if target_id is None else {"target_id": target_id}
        choices = {"step": "preview", "files": files, "accept_warnings": True}
        assert api.apply_recipe(game_id, RECIPE_ID, choices, **kwargs)["success"]
        assert _wait(api, game_id)["success"]
        choices = {"step": "apply", "launch": {"launch_target": True}}
        assert api.apply_recipe(game_id, RECIPE_ID, choices, **kwargs)["success"]
        assert _wait(api, game_id)["launch_saved"] == ["exe_path"]

    apply(target["id"])

    assert (get_game(game_id) or {})["exe_path"] == str(root / "Game.exe")
    (version,) = list_game_launch_targets(game_id)
    assert version["exe_path"] == str(old / "Loader.exe")
    assert version["version"] == "0.9"

    apply(None)

    assert (get_game(game_id) or {})["exe_path"] == str(root / "Loader.exe")


def test_warnings_need_accepting_and_blocked_requires_stop(env):
    api, game_id, root, downloads, _running = env
    _ = update_game(game_id, {"version": "2.0"})
    _store(_two_piece_recipe(downloads))
    files = [str(downloads / "Example_EN.zip"), str(downloads / "Uncensor.zip")]
    assert api.apply_recipe(game_id, RECIPE_ID, {"step": "preview", "files": files})[
        "success"
    ]
    result = _wait(api, game_id)
    assert result["error_code"] == "recipe_warnings"
    assert api.apply_recipe(
        game_id, RECIPE_ID, {"step": "preview", "files": files, "accept_warnings": True}
    )["success"]
    assert _wait(api, game_id)["success"]
    assert api.apply_recipe(game_id, RECIPE_ID, {"step": "cancel"})["success"]
    assert _staging_left(root) == []

    _ = (root / "www/data/System.json").write_text("changed")
    assert api.apply_recipe(
        game_id, RECIPE_ID, {"step": "preview", "files": files, "accept_warnings": True}
    )["success"]
    blocked = _wait(api, game_id)
    assert blocked["error_code"] == "recipe_blocked"
    assert blocked["requires"] == [
        {"path": "www/data/system.json", "status": "different"}
    ]


def test_a_missing_root_stops_and_cleans_up(env):
    api, game_id, root, downloads, _running = env
    data = _two_piece_recipe(downloads)
    data["pieces"][1]["root"] = "NotThere"  # type: ignore[index]
    _store(data)
    before = _game_snapshot(root)
    files = [str(downloads / "Example_EN.zip"), str(downloads / "Uncensor.zip")]
    assert api.apply_recipe(game_id, RECIPE_ID, {"step": "preview", "files": files})[
        "success"
    ]
    result = _wait(api, game_id)
    assert result["success"] is False
    assert '"NotThere" is not in Uncensor.zip' in str(result["error"])
    assert _staging_left(root) == []
    assert _game_snapshot(root) == before


def test_a_wrong_file_is_refused_with_both_hashes(env, tmp_path):
    api, game_id, root, downloads, _running = env
    data = _two_piece_recipe(downloads)
    _store(data)
    other = _zip(tmp_path / "Uncensor.zip", {"x/www/img/a.png": "other"})
    files = [str(downloads / "Example_EN.zip"), str(other)]
    assert api.apply_recipe(game_id, RECIPE_ID, {"step": "preview", "files": files})[
        "success"
    ]
    result = _wait(api, game_id)
    assert result["success"] is False
    assert "Uncensor" in str(result["error"])
    assert _staging_left(root) == []


def test_a_failure_in_the_second_piece_leaves_the_game_as_before(env, monkeypatch):
    api, game_id, root, downloads, _running = env
    _store(_two_piece_recipe(downloads))
    before = _game_snapshot(root)
    files = [str(downloads / "Example_EN.zip"), str(downloads / "Uncensor.zip")]
    assert api.apply_recipe(game_id, RECIPE_ID, {"step": "preview", "files": files})[
        "success"
    ]
    assert _wait(api, game_id)["success"]

    real_add = recipe_apply.add_staged_mod
    calls: list[str] = []

    def failing_add(*args, **kwargs):
        calls.append(kwargs["name"])
        if len(calls) == 2:
            raise gm.ModError("disk full")
        return real_add(*args, **kwargs)

    monkeypatch.setattr(recipe_apply, "add_staged_mod", failing_add)
    assert api.apply_recipe(game_id, RECIPE_ID, {"step": "apply", "launch": {}})[
        "success"
    ]
    result = _wait(api, game_id)
    assert result == {"success": False, "error": "disk full"}
    assert api.get_game_mods(game_id)["mods"] == []
    assert _game_snapshot(root) == before
    assert _staging_left(root) == []


def test_a_failure_while_turning_on_undoes_the_added_mods(env, monkeypatch):
    api, game_id, root, downloads, _running = env
    _store(_two_piece_recipe(downloads))
    before = _game_snapshot(root)
    files = [str(downloads / "Example_EN.zip"), str(downloads / "Uncensor.zip")]
    assert api.apply_recipe(game_id, RECIPE_ID, {"step": "preview", "files": files})[
        "success"
    ]
    assert _wait(api, game_id)["success"]

    def failing_change(*_args, **_kwargs):
        raise gm.ModError("could not turn on")

    monkeypatch.setattr(recipe_apply, "change_mods", failing_change)
    assert api.apply_recipe(game_id, RECIPE_ID, {"step": "apply", "launch": {}})[
        "success"
    ]
    assert _wait(api, game_id)["success"] is False
    assert api.get_game_mods(game_id)["mods"] == []
    assert _game_snapshot(root) == before


def test_a_running_or_busy_game_is_refused(env):
    api, game_id, _root, downloads, running = env
    _store(_two_piece_recipe(downloads))
    files = [str(downloads / "Example_EN.zip"), str(downloads / "Uncensor.zip")]
    running.append(game_id)
    refused = api.apply_recipe(game_id, RECIPE_ID, {"step": "preview", "files": files})
    assert refused["error_code"] == "game_running"
    running.clear()
    with api._status_lock:  # pyright: ignore[reportPrivateUsage]
        api._uninstalling.add(game_id)  # pyright: ignore[reportPrivateUsage]
    try:
        assert (
            api.apply_recipe(game_id, RECIPE_ID, {"step": "preview", "files": files})[
                "error_code"
            ]
            == "game_busy"
        )
        assert api.check_recipe(game_id, RECIPE_ID)["error_code"] == "game_busy"
    finally:
        with api._status_lock:  # pyright: ignore[reportPrivateUsage]
            api._uninstalling.discard(game_id)  # pyright: ignore[reportPrivateUsage]
    _ = update_game(game_id, {"exe_path": ""})
    assert api.check_recipe(game_id, RECIPE_ID)["success"] is False


def test_make_export_delete_import_and_apply_round_trip(env, tmp_path):
    api, game_id, root, downloads, _running = env
    _store(_two_piece_recipe(downloads))
    files = [str(downloads / "Example_EN.zip"), str(downloads / "Uncensor.zip")]
    assert api.apply_recipe(game_id, RECIPE_ID, {"step": "preview", "files": files})[
        "success"
    ]
    assert _wait(api, game_id)["success"]
    assert api.apply_recipe(game_id, RECIPE_ID, {"step": "apply", "launch": {}})[
        "success"
    ]
    assert _wait(api, game_id)["success"]
    mod_ids = [m["id"] for m in api.get_game_mods(game_id)["mods"]]  # type: ignore[index]

    made = api.make_recipe_from_mods(
        game_id,
        {"mod_ids": mod_ids, "name": "My setup", "notes": "", "require_replaced": True},
    )
    assert made["success"], made
    recipe = made["recipe"]
    assert recipe["game"] == {
        "title": "Game",
        "sources": ["f95:12345"],
        "versions": ["1.0"],
    }  # type: ignore[index]
    assert [p["file"]["name"] for p in recipe["pieces"]] == [
        "Example_EN.zip",
        "Uncensor.zip",
    ]  # type: ignore[index]
    assert [p["root"] for p in recipe["pieces"]] == ["EN/www", "Wrapper"]  # type: ignore[index]
    # The replaced game file is required with the hash of the original.
    assert recipe["requires"] == [  # type: ignore[index]
        {
            "path": "www/js/plugins.js",
            "sha256": hashlib.sha256(b"game plugins").hexdigest(),
        }
    ]
    assert made["unhashed"] == []

    export_dir = tmp_path / "share"
    export_dir.mkdir()
    exported = api.export_recipe_file(recipe["id"], str(export_dir))  # type: ignore[index]
    assert exported["success"]
    text = Path(str(exported["path"])).read_text(encoding="utf-8")
    assert str(root) not in text and "Library" not in text
    assert Path(str(exported["path"])).name == "My setup.wlib-recipe.json"

    # Delete the mods and the recipe; import it again and apply it.
    for mod_id in reversed(mod_ids):
        assert api.remove_game_mod(game_id, mod_id)["success"]
        assert _wait(api, game_id)["success"]
    assert (root / "www/js/plugins.js").read_text() == "game plugins"
    assert api.delete_recipe(recipe["id"])["success"]  # type: ignore[index]
    assert api.list_recipes()["recipes"] == [] or all(
        r["id"] != recipe["id"]
        for r in api.list_recipes()["recipes"]  # type: ignore[index]
    )
    imported = api.import_recipe_file(str(exported["path"]))
    assert imported["success"], imported
    again = api.import_recipe_file(str(exported["path"]))
    assert again["error_code"] == "recipe_exists"
    assert api.import_recipe_file(str(exported["path"]), True)["success"]

    assert api.check_recipe(game_id, recipe["id"])["success"]  # type: ignore[index]
    checked = _wait(api, game_id)
    assert checked["blocked"] is False
    found = [p["path"] for p in checked["pieces"]]  # type: ignore[index]
    assert all(found)
    assert api.apply_recipe(game_id, recipe["id"], {"step": "preview", "files": found})[
        "success"
    ]  # type: ignore[index]
    assert _wait(api, game_id)["success"]
    assert api.apply_recipe(game_id, recipe["id"], {"step": "apply", "launch": {}})[
        "success"
    ]  # type: ignore[index]
    assert _wait(api, game_id)["success"]
    assert (root / "www/js/plugins.js").read_text() == "english plugins"
    assert (root / "www/img/a.png").read_text() == "uncensored"


def _apply_two_piece(api: Api, game_id: int, downloads: Path) -> list[str]:
    _store(_two_piece_recipe(downloads))
    files = [str(downloads / "Example_EN.zip"), str(downloads / "Uncensor.zip")]
    assert api.apply_recipe(game_id, RECIPE_ID, {"step": "preview", "files": files})[
        "success"
    ]
    assert _wait(api, game_id)["success"]
    assert api.apply_recipe(game_id, RECIPE_ID, {"step": "apply", "launch": {}})[
        "success"
    ]
    assert _wait(api, game_id)["success"]
    return [m["id"] for m in api.get_game_mods(game_id)["mods"]]  # type: ignore[index]


def _made(api: Api, game_id: int, mod_ids: list[str], name: str) -> dict[str, object]:
    return api.make_recipe_from_mods(
        game_id,
        {"mod_ids": mod_ids, "name": name, "notes": "", "require_replaced": False},
    )


def test_make_recipe_clips_long_game_details_and_lists_the_recipe(env):
    api, game_id, _root, downloads, _running = env
    mod_ids = _apply_two_piece(api, game_id, downloads)
    _ = update_game(game_id, {"title": "T" * 250, "version": "v" * 150})
    made = _made(api, game_id, mod_ids, "Long game")
    assert made["success"], made
    recipe = made["recipe"]
    assert recipe["game"]["title"] == "T" * recipes.MAX_NAME  # type: ignore[index]
    assert recipe["game"]["versions"] == []  # type: ignore[index]
    listed = api.list_recipes()["recipes"]
    assert any(r["id"] == recipe["id"] for r in listed)  # type: ignore[index,union-attr]


def test_make_recipe_refuses_what_the_list_could_not_read(env):
    api, game_id, _root, downloads, _running = env
    mod_ids = _apply_two_piece(api, game_id, downloads)
    assert api.update_game_mod(game_id, mod_ids[0], {"name": "N" * 250})["success"]
    before = sorted(os.listdir(get_recipes_dir()))
    made = _made(api, game_id, mod_ids, "Long mod name")
    assert made == {"success": False, "error": "The name of piece 1 is too long."}
    assert sorted(os.listdir(get_recipes_dir())) == before


@pytest.mark.skipif(sys.platform == "win32", reason="Needs case-sensitive paths")
@pytest.mark.parametrize("enabled", [False, True])
def test_make_recipe_requires_replaced_files_with_different_case(
    tmp_path: Path, enabled: bool
):
    from core.game_mods_staging import stage_folder

    init_db()
    root = tmp_path / "Game"
    original = _write(root, "www/JS/Plugins.js", "game plugins")
    original_hash = _sha(original)
    source = tmp_path / "Mod"
    _write(source, "www/js/plugins.js", "mod plugins")
    _write(source, "www/js/added.js", "new mod file")
    staged_id = stage_folder(str(root), str(source))
    mod = gm.add_staged_mod(
        str(root),
        1,
        staged_id,
        mod_root="",
        target="",
        name="Mod",
        made_for="1.0",
        source="Mod",
        added_at="now",
        enable=enabled,
    )
    state = gm.read_state(str(root))
    assert state.originals == (
        {"www/js/plugins.js": "www/JS/Plugins.js"} if enabled else {}
    )
    recipe = recipe_apply.make_recipe(
        str(root),
        [mod.id],
        name="My setup",
        notes="",
        title="Game",
        sources=[],
        version="1.0",
        require_replaced=True,
    )

    assert recipe.requires == [recipes.RequiredFile("www/js/plugins.js", original_hash)]


def test_list_recipes_hides_passwords(env, tmp_path):
    api, _game_id, _root, downloads, _running = env
    data = _two_piece_recipe(downloads)
    data["pieces"][0]["password"] = "secret"  # type: ignore[index]
    _store(data)
    listed = api.list_recipes()["recipes"][0]  # type: ignore[index]
    assert listed["pieces"][0]["has_password"] is True
    assert "secret" not in json.dumps(listed)


@pytest.mark.parametrize("target", ["", "nested"])
def test_make_recipe_preserves_staging_top_with_one_folder(tmp_path: Path, target: str):
    from core.game_mods_staging import stage_archive

    init_db()
    root = tmp_path / "Game"
    _write(root, "game/script.rpy", "game script")
    archive = _zip(tmp_path / "mod.zip", {"game/mod.rpy": "mod"})
    staged_id = stage_archive(str(root), str(archive))
    detection = gm.detect_mod_root(gm.staging_dir(str(root), staged_id), str(root))
    assert detection.best is not None
    assert (detection.best.root, detection.best.target) == ("", "")
    mod = gm.add_staged_mod(
        str(root),
        1,
        staged_id,
        mod_root=detection.best.root,
        target=target,
        name="Mod",
        made_for="1.0",
        source=archive.name,
        added_at="now",
        source_size=archive.stat().st_size,
        source_sha256=_sha(archive),
        enable=True,
    )
    assert mod.source_root == ""
    before = _game_snapshot(root)
    recipe = recipe_apply.make_recipe(
        str(root),
        [mod.id],
        name="My setup",
        notes="",
        title="Game",
        sources=[],
        version="1.0",
        require_replaced=False,
    )
    recipe = recipes.parse_recipe(recipes.recipe_to_json(recipe))
    _ = gm.remove_mod(str(root), 1, mod.id)
    staged = recipe_apply.stage_recipe(str(root), recipe, [str(archive)])
    _ = recipe_apply.apply_staged_recipe(
        str(root), 1, recipe, staged, made_for="1.0", added_at="now"
    )

    assert _game_snapshot(root) == before
    assert recipe.pieces[0].root == "game"
    assert recipe.pieces[0].target == gm.join_rel(target, "game")


def test_reloading_the_mods_tab_keeps_the_recipe_preview(env):
    """The Mods tab reloads (get_game_mods) after the preview job; that must
    not delete the staged recipe pieces (found in the real app run)."""
    api, game_id, root, downloads, _running = env
    _store(_two_piece_recipe(downloads))
    files = [str(downloads / "Example_EN.zip"), str(downloads / "Uncensor.zip")]
    assert api.apply_recipe(game_id, RECIPE_ID, {"step": "preview", "files": files})[
        "success"
    ]
    assert _wait(api, game_id)["success"]
    assert len(_staging_left(root)) == 2
    assert api.get_game_mods(game_id)["success"]
    assert len(_staging_left(root)) == 2
    assert api.apply_recipe(game_id, RECIPE_ID, {"step": "apply", "launch": {}})[
        "success"
    ]
    assert _wait(api, game_id)["success"]
    assert [m["name"] for m in api.get_game_mods(game_id)["mods"]] == [
        "Translation",
        "Uncensor",
    ]  # type: ignore[index]
    # After a cancelled preview, the next reload removes the pieces.
    assert api.apply_recipe(
        game_id, RECIPE_ID, {"step": "preview", "files": files, "accept_warnings": True}
    )["success"]
    assert _wait(api, game_id)["success"]
    with api._status_lock:  # pyright: ignore[reportPrivateUsage]
        _ = api._recipe_staged.pop(game_id)  # pyright: ignore[reportPrivateUsage]
    assert api.get_game_mods(game_id)["success"]
    assert _staging_left(root) == []


def _stored_mods(root: Path) -> list[dict[str, object]]:
    state = json.loads((root / gm.MODS_DIR / "state.json").read_text(encoding="utf-8"))
    return state["mods"]  # type: ignore[no-any-return]


def test_recipe_mods_record_the_picked_file_not_the_recipe(env):
    """A piece without a hash still gives its mod the file's SHA-256; a piece
    picked as a folder gives its mod no size and no hash (game-mods spec)."""
    api, game_id, root, downloads, _running = env
    data = _two_piece_recipe(downloads)
    pieces = data["pieces"]
    assert isinstance(pieces, list)
    # The first piece names no size or hash; the second is picked as a folder.
    pieces[0]["file"] = {"name": "Example_EN.zip"}
    folder = downloads / "Uncensor folder"
    _write(folder, "Wrapper/www/img/a.png", "uncensored")
    _store(data)
    files = [str(downloads / "Example_EN.zip"), str(folder)]

    assert api.apply_recipe(game_id, RECIPE_ID, {"step": "preview", "files": files})[
        "success"
    ]
    assert _wait(api, game_id)["success"]
    assert api.apply_recipe(game_id, RECIPE_ID, {"step": "apply", "launch": {}})[
        "success"
    ]
    assert _wait(api, game_id)["success"]

    stored = _stored_mods(root)
    archive = downloads / "Example_EN.zip"
    assert stored[0]["source"] == "Example_EN.zip"
    assert stored[0]["source_sha256"] == _sha(archive)
    assert stored[0]["source_size"] == archive.stat().st_size
    assert stored[1]["source"] == "Uncensor folder"
    assert "source_sha256" not in stored[1] and "source_size" not in stored[1]
    assert (root / "www/img/a.png").read_text() == "uncensored"
