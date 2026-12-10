# SPDX-License-Identifier: GPL-3.0-or-later
"""Install recipe parsing and storage (library-features task 6.2)."""

from __future__ import annotations

import copy
import json
import os

import pytest

from core import recipes
from core.host_platform import get_recipes_dir
from core.recipes import RecipeError, RecipeExists, parse_recipe, recipe_to_json

RECIPE_ID = "6f1c8d2e-1b2c-4d5e-8f90-123456789abc"
HASH = "ab" * 32


def _recipe(**changes: object) -> dict[str, object]:
    data: dict[str, object] = {
        "kind": "wlib-recipe",
        "format": 1,
        "id": RECIPE_ID,
        "name": "English translation 1.2",
        "notes": "Made with the patch from post 3.",
        "game": {
            "title": "Example Game",
            "sources": ["f95:12345", "DLsite:RJ01234567"],
            "versions": ["1.0", "1.0.1"],
        },
        "requires": [{"path": "www/data/System.json", "sha256": HASH}],
        "pieces": [
            {
                "name": "Translation",
                "file": {
                    "name": "Example_EN_1.2.zip",
                    "size": 1234567,
                    "sha256": HASH.upper(),
                },
                "page": "https://f95zone.to/threads/12345/",
                "password": "",
                "root": "Example_EN/www",
                "target": "www",
            }
        ],
        "launch": {"run_japanese_locale": False},
    }
    data.update(changes)
    return data


def _piece(**changes: object) -> dict[str, object]:
    piece = copy.deepcopy(_recipe()["pieces"])[0]  # type: ignore[index]
    piece.update(changes)
    return piece


def test_a_good_recipe_parses_and_round_trips():
    recipe = parse_recipe(json.dumps(_recipe()).encode())
    assert recipe.id == RECIPE_ID
    assert recipe.game.sources == ["f95:12345", "dlsite:rj01234567"]
    assert recipe.pieces[0].file.sha256 == HASH
    assert recipe.pieces[0].root == "Example_EN/www"
    assert recipe.launch.run_japanese_locale is False
    again = parse_recipe(recipe_to_json(recipe))
    assert again == recipe


def test_unknown_keys_are_ignored_and_not_stored():
    data = _recipe(extra={"run": "rm -rf /"})
    data["pieces"][0]["command"] = "evil"  # type: ignore[index]
    data["launch"] = {
        "run_japanese_locale": True,
        "command": "evil",
        "launch_target": "nw/Game.exe",
    }
    recipe = parse_recipe(data)
    stored = json.dumps(recipe_to_json(recipe))
    assert "evil" not in stored and "rm -rf" not in stored
    assert recipe.launch.launch_target == "nw/Game.exe"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"kind": "other"}, "not a wLib install recipe"),
        ({"format": 2}, "needs a newer wLib"),
        ({"format": "1"}, "format is not valid"),
        ({"id": "not-a-uuid"}, "ID is not valid"),
        ({"id": ""}, "ID is missing"),
        ({"name": ""}, "name is missing"),
        ({"pieces": []}, "no pieces"),
        ({"pieces": [_piece()] * 21}, "more than 20 pieces"),
        (
            {"requires": [{"path": f"f{i}.txt"} for i in range(201)]},
            "more than 200 files",
        ),
        ({"requires": [{"path": "../secret.txt"}]}, "must not leave"),
        ({"requires": [{"path": "/etc/passwd"}]}, "inside the game folder"),
        ({"requires": [{"path": "C:\\Windows\\win.ini"}]}, "inside the game folder"),
        ({"requires": [{"path": "www/a.txt", "sha256": "xyz"}]}, "not a SHA-256"),
        ({"pieces": [_piece(target="../../outside")]}, "must not leave"),
        ({"pieces": [_piece(root="D:/mods")]}, "inside the game folder"),
        ({"pieces": [_piece(page="file:///etc/passwd")]}, "http or https"),
        ({"pieces": [_piece(page="javascript:alert(1)")]}, "http or https"),
        ({"pieces": [_piece(file={"name": "../x.zip"})]}, "a name, not a path"),
        ({"pieces": [_piece(file={"name": "x.zip", "size": -1})]}, "size of piece 1"),
        ({"pieces": [_piece(file={})]}, "file name of piece 1 is missing"),
        ({"launch": {"launch_target": "../x.exe"}}, "must not leave"),
    ],
)
def test_bad_recipes_are_refused(changes, message):
    with pytest.raises(RecipeError, match=message):
        parse_recipe(_recipe(**changes))


def test_size_limit_and_bad_text():
    big = json.dumps(_recipe(notes="")).encode() + b" " * (256 * 1024)
    with pytest.raises(RecipeError, match="256 KB"):
        parse_recipe(big)
    with pytest.raises(RecipeError, match="not valid JSON"):
        parse_recipe(b"{nope")
    with pytest.raises(RecipeError, match="UTF-8"):
        parse_recipe(b"\xff\xfe\x00")


def test_paths_are_cleaned():
    recipe = parse_recipe(_recipe(pieces=[_piece(root="./A\\B//", target="")]))
    assert recipe.pieces[0].root == "A/B"
    assert recipe.pieces[0].target == ""


def test_store_list_import_replace_and_delete(tmp_path):
    source = tmp_path / "shared.wlib-recipe.json"
    _ = source.write_text(json.dumps(_recipe()), encoding="utf-8")
    recipe = recipes.import_recipe_file(str(source))
    stored = os.path.join(get_recipes_dir(), f"{RECIPE_ID}.json")
    assert os.path.isfile(stored)
    assert [r.id for r in recipes.list_recipes()] == [RECIPE_ID]

    # The same ID asks before it replaces.
    _ = source.write_text(json.dumps(_recipe(name="Newer")), encoding="utf-8")
    with pytest.raises(RecipeExists) as info:
        recipes.import_recipe_file(str(source))
    assert info.value.existing.name == recipe.name
    assert recipes.import_recipe_file(str(source), replace=True).name == "Newer"
    assert recipes.get_recipe(RECIPE_ID).name == "Newer"  # type: ignore[union-attr]

    # A damaged file is left out of the list.
    with open(
        os.path.join(get_recipes_dir(), "7f1c8d2e-1b2c-4d5e-8f90-123456789abc.json"),
        "w",
    ) as handle:
        _ = handle.write("{broken")
    assert [r.id for r in recipes.list_recipes()] == [RECIPE_ID]

    assert recipes.delete_recipe(RECIPE_ID)
    assert not recipes.delete_recipe(RECIPE_ID)
    assert not recipes.delete_recipe("../../etc")
    assert recipes.get_recipe("not-an-id") is None


def test_export_file_name():
    recipe = parse_recipe(_recipe(name='EN: "fix" / v1.2.'))
    assert recipes.export_file_name(recipe) == "EN fix  v1.2.wlib-recipe.json"


# ── 6.3 checks ──


def _game(tmp_path):
    root = tmp_path / "Game"
    (root / "www" / "data").mkdir(parents=True)
    _ = (root / "www" / "data" / "System.json").write_text("system")
    return root


def _sha(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode()).hexdigest()


def test_check_matches_sources_versions_and_required_files(tmp_path):
    root = _game(tmp_path)
    recipe = parse_recipe(
        _recipe(
            requires=[
                {"path": "WWW/Data/system.json", "sha256": _sha("system")},
                {"path": "www/data/Map001.json"},
            ]
        )
    )
    result = recipes.check_recipe_files(
        recipe,
        game_root=str(root),
        identities=["f95:12345"],
        version="1.0",
        search_dirs=[],
    )
    assert result["source_match"] and result["version_match"]
    assert result["warnings"] == []
    assert result["requires"] == [
        {"path": "WWW/Data/system.json", "status": "ok"},
        {"path": "www/data/Map001.json", "status": "missing"},
    ]
    assert result["blocked"] is True


def test_check_warns_about_source_and_version_and_a_changed_file(tmp_path):
    root = _game(tmp_path)
    recipe = parse_recipe(
        _recipe(requires=[{"path": "www/data/System.json", "sha256": _sha("other")}])
    )
    result = recipes.check_recipe_files(
        recipe,
        game_root=str(root),
        identities=["f95:999"],
        version="2.0",
        search_dirs=[],
    )
    assert not result["source_match"] and not result["version_match"]
    assert len(result["warnings"]) == 2
    assert result["requires"][0]["status"] == "different"
    assert result["blocked"] is True

    open_recipe = parse_recipe(
        _recipe(game={"sources": [], "versions": []}, requires=[])
    )
    result = recipes.check_recipe_files(
        open_recipe, game_root=str(root), identities=[], version="", search_dirs=[]
    )
    assert result["source_match"] and result["version_match"] and not result["blocked"]


def test_piece_files_are_found_by_name_size_and_hash(tmp_path):
    root = _game(tmp_path)
    downloads = tmp_path / "Downloads"
    staging = tmp_path / "wlib-downloads" / "job-1"
    staging.mkdir(parents=True)
    downloads.mkdir()
    wrong = downloads / "example_en_1.2.zip"
    _ = wrong.write_text("wrong")
    right = staging / "Example_EN_1.2.ZIP"
    _ = right.write_text("archive")
    piece = _piece(
        file={"name": "Example_EN_1.2.zip", "size": 7, "sha256": _sha("archive")}
    )
    recipe = parse_recipe(_recipe(pieces=[piece], requires=[]))
    result = recipes.check_recipe_files(
        recipe,
        game_root=str(root),
        identities=["f95:12345"],
        version="1.0",
        search_dirs=[str(downloads), str(tmp_path / "wlib-downloads")],
    )
    assert result["pieces"][0]["status"] == "found"
    assert result["pieces"][0]["path"] == str(right)

    # Same size, other content: not the piece.
    _ = right.write_text("archivX")
    result = recipes.check_recipe_files(
        recipe,
        game_root=str(root),
        identities=[],
        version="1.0",
        search_dirs=[str(tmp_path)],
    )
    assert result["pieces"][0]["status"] == "missing"
    problem = recipes.picked_file_problem(recipe.pieces[0], str(right))
    assert (
        "SHA-256" in problem
        and _sha("archivX") in problem
        and _sha("archive") in problem
    )
    assert "bytes" in recipes.picked_file_problem(recipe.pieces[0], str(wrong))


def test_a_piece_without_hash_matches_by_name_and_size(tmp_path):
    folder = tmp_path / "dl"
    folder.mkdir()
    _ = (folder / "Patch.7z").write_bytes(b"12345")
    recipe = parse_recipe(
        _recipe(pieces=[_piece(file={"name": "patch.7z", "size": 5})], requires=[])
    )
    assert recipes.find_piece_file(recipe.pieces[0], [str(folder)]) == str(
        folder / "Patch.7z"
    )
    recipe = parse_recipe(
        _recipe(pieces=[_piece(file={"name": "patch.7z", "size": 6})], requires=[])
    )
    assert recipes.find_piece_file(recipe.pieces[0], [str(folder)]) == ""
